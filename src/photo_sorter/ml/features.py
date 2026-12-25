"""Compute visual features for every photo: embeddings, person masks, non-photo labels.

Decoding runs on a thread pool while the models run batch by batch. Results are cached
by file content (SHA-256), so a second run, or a run after cancelling, is fast.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from photo_sorter.config.settings import VisualSettings
from photo_sorter.core import imaging
from photo_sorter.core.cache import FeatureCache
from photo_sorter.core.models import PhotoRecord, VisualFeatures
from photo_sorter.ml import registry
from photo_sorter.ml.device import pick_device
from photo_sorter.ml.embedder import Dinov2Embedder, Embedder, SiglipEmbedder
from photo_sorter.ml.masking import PersonMasker
from photo_sorter.ml.zeroshot import NONPHOTO_PROMPTS, ZeroShotClassifier

log = logging.getLogger(__name__)

Progress = Callable[[int, int, str], None]
EMBEDDERS = {
    "siglip": (registry.SIGLIP, SiglipEmbedder),
    "dinov2": (registry.DINOV2, Dinov2Embedder),
}


@dataclass
class FeatureRun:
    features: dict[str, VisualFeatures]
    seconds: float
    cache_hits: int
    failed: list[tuple[str, str]]
    cancelled: bool
    device: str


class VisionModels:
    """Loads the models once; reuse across runs in one session."""

    def __init__(
        self, settings: VisualSettings, models_root: Path, progress: Progress | None = None
    ):
        spec, cls = EMBEDDERS[settings.embedder]
        self.device = pick_device(settings.device)
        folder = registry.ensure_model(models_root, spec, _bytes_progress(progress, spec.title))
        self.embedder: Embedder = cls(folder, self.device)
        self.masker: PersonMasker | None = None
        if settings.person_masking or settings.clothing_signal:
            seg = registry.PERSON_SEGMENTER
            seg_dir = registry.ensure_model(models_root, seg, _bytes_progress(progress, seg.title))
            self.masker = PersonMasker(
                seg_dir / seg.files[0].name, self.device,
                min_person_fraction=settings.min_person_fraction,
                min_background_fraction=settings.min_background_fraction,
            )  # fmt: skip
        self.classifier = (
            ZeroShotClassifier(self.embedder, NONPHOTO_PROMPTS) if self.embedder.has_text else None
        )


def _bytes_progress(progress: Progress | None, title: str) -> registry.DownloadProgress | None:
    if progress is None:
        return None
    return lambda done, total, _name: progress(done, total, f"Downloading {title} (first run only)")


def compute_features(
    records: Sequence[PhotoRecord],
    settings: VisualSettings,
    models: VisionModels,
    cache: FeatureCache | None = None,
    *,
    progress: Progress | None = None,
    cancel: threading.Event | None = None,
) -> FeatureRun:
    started = time.perf_counter()
    report = progress or (lambda done, total, msg: None)
    cancel = cancel or threading.Event()
    variant = FeatureCache.variant(
        models.embedder.name, settings.person_masking, settings.clothing_signal
    )
    features: dict[str, VisualFeatures] = {}
    cached = cache.get_many(sorted({r.sha256 for r in records}), variant) if cache else {}
    todo: list[PhotoRecord] = []
    for r in records:
        if r.sha256 in cached:
            scene, raw, clothing, meta = cached[r.sha256]
            features[r.path] = VisualFeatures(r.path, scene, raw, clothing=clothing, **meta)
        else:
            todo.append(r)
    hits = len(features)
    total = len(records)
    failed: list[tuple[str, str]] = []
    report(hits, total, f"{hits} photos from the feature cache")

    def load(record: PhotoRecord):
        try:
            return record, imaging.load_preview(record.path, settings.preview_side), None
        except Exception as exc:  # noqa: BLE001 - reported per file
            return record, None, str(exc)

    batch_size = max(1, settings.batch_size)
    done = hits
    cancelled = False
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as pool:
        for start in range(0, len(todo), batch_size):
            if cancel.is_set():
                cancelled = True
                break
            loaded = list(pool.map(load, todo[start : start + batch_size]))
            ok = [(r, im) for r, im, err in loaded if im is not None]
            failed += [(r.path, err) for r, im, err in loaded if im is None]
            if ok:
                rows = _process_batch(ok, settings, models)
                for record, feat in zip((r for r, _ in ok), rows, strict=True):
                    features[record.path] = feat
                if cache:
                    cache.put_many(variant, [
                        (r.sha256, f.scene, f.raw, f.clothing,
                         {"person_fraction": f.person_fraction, "masked": f.masked,
                          "nonphoto": f.nonphoto, "nonphoto_prob": f.nonphoto_prob})
                        for (r, _), f in zip(ok, rows, strict=True)
                    ])  # fmt: skip
            done += len(loaded)
            report(done, total, f"Understanding photos: {done} of {total}")
    return FeatureRun(
        features, time.perf_counter() - started, hits, failed, cancelled, str(models.device)
    )


def _process_batch(items, settings: VisualSettings, models: VisionModels) -> list[VisualFeatures]:
    images = [im for _, im in items]
    raw = models.embedder.embed_images(images)
    scene = raw.copy()
    fractions = [0.0] * len(images)
    masked_flags = [False] * len(images)
    clothing: list[np.ndarray | None] = [None] * len(images)
    if models.masker is not None:
        results = models.masker.apply(images, clothing=settings.clothing_signal)
        fractions = [r.person_fraction for r in results]
        if settings.person_masking:
            idx = [i for i, r in enumerate(results) if r.masked is not None]
            if idx:
                scene[idx] = models.embedder.embed_images([results[i].masked for i in idx])
                for i in idx:
                    masked_flags[i] = True
        if settings.clothing_signal:
            idx = [i for i, r in enumerate(results) if r.clothing is not None]
            if idx:
                vecs = models.embedder.embed_images([results[i].clothing for i in idx])
                for i, v in zip(idx, vecs, strict=True):
                    clothing[i] = v
    labels = models.classifier.predict(raw) if models.classifier else [("photo", 0.0)] * len(images)
    return [
        VisualFeatures(
            path=record.path,
            scene=scene[i],
            raw=raw[i],
            person_fraction=round(fractions[i], 4),
            masked=masked_flags[i],
            clothing=clothing[i],
            nonphoto=labels[i][0],
            nonphoto_prob=round(labels[i][1], 4),
        )
        for i, (record, _) in enumerate(items)
    ]
