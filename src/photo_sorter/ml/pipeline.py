"""Step 3 runner: features for every photo, then duplicates confirmed by embeddings.

Kept in ``ml`` because it loads the models; ``core`` stays free of PyTorch.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from photo_sorter.config import Settings
from photo_sorter.core.cache import FeatureCache
from photo_sorter.core.duplicates import find_duplicates
from photo_sorter.core.models import (
    AnalysisResult,
    DuplicateSet,
    LabelSpace,
    PhotoRecord,
    VisualFeatures,
)
from photo_sorter.ml.features import FeatureRun, Progress, VisionModels, compute_features
from photo_sorter.ml.zeroshot import build_label_space


@dataclass
class VisualResult:
    features: dict[str, VisualFeatures]
    duplicate_sets: list[DuplicateSet]
    run: FeatureRun
    vetoed_pairs: int
    labels: LabelSpace | None = None  # folder labels for naming; None without a text model


def confirmed_duplicates(
    analysis: AnalysisResult, features: dict[str, VisualFeatures], settings: Settings
) -> tuple[list[DuplicateSet], int]:
    """Re-run near-duplicate detection, dropping pHash matches that do not look alike."""
    threshold = settings.grouping.duplicate_confirm_similarity
    vetoed = 0

    def confirm(a: PhotoRecord, b: PhotoRecord) -> bool:
        nonlocal vetoed
        fa, fb = features.get(a.path), features.get(b.path)
        if fa is None or fb is None:
            return True
        ok = float(np.dot(fa.raw, fb.raw)) >= threshold
        vetoed += not ok
        return ok

    sets = find_duplicates(
        analysis.records,
        max_distance=settings.duplicates.phash_max_distance,
        min_contrast=settings.duplicates.min_phash_contrast,
        confirm_pair=confirm,
    )
    return sets, vetoed


def run_visual_stage(
    analysis: AnalysisResult,
    settings: Settings,
    models_root: Path,
    cache_path: Path | None,
    *,
    models: VisionModels | None = None,
    progress: Progress | None = None,
    cancel: threading.Event | None = None,
) -> tuple[VisualResult, VisionModels]:
    models = models or VisionModels(settings.visual, models_root, progress)
    cache = FeatureCache(cache_path) if cache_path else None
    try:
        run = compute_features(
            analysis.records, settings.visual, models, cache, progress=progress, cancel=cancel
        )
    finally:
        if cache:
            cache.close()
    sets, vetoed = confirmed_duplicates(analysis, run.features, settings)
    labels = build_label_space(models.embedder, settings.labels) if settings.naming.labels else None
    return VisualResult(run.features, sets, run, vetoed, labels), models
