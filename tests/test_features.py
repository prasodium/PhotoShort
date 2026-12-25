"""Feature pipeline with fake models (always runs) and the real models (opt-in)."""

import os
import threading
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from photo_sorter.core.cache import FeatureCache
from photo_sorter.core.pipeline import analyze_folder
from photo_sorter.ml.features import compute_features
from photo_sorter.ml.masking import NEUTRAL, PersonMasker


class FakeEmbedder:
    name = "fake"
    has_text = False

    def __init__(self):
        self.calls = 0

    def embed_images(self, images):
        self.calls += len(images)
        rows = [np.asarray(im.resize((4, 4)), np.float32).ravel() + 1 for im in images]
        v = np.stack(rows)
        return (v / np.linalg.norm(v, axis=1, keepdims=True)).astype(np.float32)


def fake_masker(fraction_by_size):
    """A PersonMasker whose 'segmentation' marks the left part of the image as a person."""
    masker = object.__new__(PersonMasker)
    masker.min_person, masker.min_background = 0.02, 0.3

    def person_masks(images):
        out = []
        for im in images:
            mask = np.zeros((im.height, im.width), bool)
            mask[:, : int(im.width * fraction_by_size(im))] = True
            out.append(mask)
        return out

    masker.person_masks = person_masks
    return masker


def test_masker_rules():
    im = Image.new("RGB", (100, 50), (10, 200, 30))
    none, some, most = (fake_masker(lambda _im, f=f: f).apply([im], clothing=True)[0]
                        for f in (0.0, 0.4, 0.9))  # fmt: skip
    assert none.masked is None and none.note == "no people"
    assert some.masked is not None and some.masked.getpixel((0, 0)) == NEUTRAL
    assert some.masked.getpixel((99, 0)) == (10, 200, 30)  # background kept
    assert some.clothing is not None and some.clothing.width == 40
    assert most.masked is None and "kept unmasked" in most.note


def test_compute_features_with_cache_and_cancel(photo, tmp_path, settings):
    for i in range(5):
        photo(f"p{i}.jpg", seed=i, when=datetime(2025, 3, 14, 9, i))
    analysis = analyze_folder(tmp_path, settings)
    visual = replace(settings.visual, batch_size=2)
    embedder = FakeEmbedder()
    models = SimpleNamespace(
        embedder=embedder, masker=fake_masker(lambda _im: 0.4), classifier=None, device="cpu"
    )
    cache = FeatureCache(tmp_path / "f.sqlite3")
    seen = []
    run = compute_features(analysis.records, visual, models, cache,
                           progress=lambda d, t, m: seen.append(d))  # fmt: skip
    assert len(run.features) == 5 and run.cache_hits == 0 and not run.failed
    assert all(f.masked and f.person_fraction == pytest.approx(0.4, abs=0.01)
               for f in run.features.values())  # fmt: skip
    assert seen[-1] == 5 and embedder.calls == 10  # raw + masked
    again = compute_features(analysis.records, visual, models, cache)
    assert again.cache_hits == 5 and embedder.calls == 10  # nothing recomputed
    np.testing.assert_allclose(
        again.features[analysis.records[0].path].scene,
        run.features[analysis.records[0].path].scene, atol=1e-3,
    )  # fmt: skip
    cache.close()
    stop = threading.Event()
    stop.set()
    cancelled = compute_features(analysis.records, visual, models, None, cancel=stop)
    assert cancelled.cancelled and not cancelled.features


@pytest.mark.skipif(
    os.environ.get("PHOTO_SORTER_TEST_MODELS") != "1",
    reason="needs the model weights (about 900 MB); set PHOTO_SORTER_TEST_MODELS=1",
)
def test_real_models_end_to_end(photo, tmp_path, settings):
    """SigLIP, DeepLab and zero-shot on generated images, then labels for naming."""
    from photo_sorter.core import paths
    from photo_sorter.ml.pipeline import run_visual_stage

    for i in range(4):
        photo(f"p{i}.jpg", seed=i % 2, when=datetime(2025, 3, 14, 9, i))
    analysis = analyze_folder(tmp_path, settings)
    visual, models = run_visual_stage(analysis, settings, paths.models_dir(), None)
    assert len(visual.features) == 4
    vec = next(iter(visual.features.values())).raw
    assert vec.shape[0] > 100 and abs(float(np.linalg.norm(vec)) - 1) < 1e-3
    assert visual.labels is not None and len(visual.labels.names) == len(settings.labels)
    assert models.embedder.has_text
