"""Step 3 logic with synthetic embeddings: no model download needed."""

import hashlib
import io
from datetime import datetime, timedelta

import numpy as np
import pytest

from photo_sorter.core.cache import FeatureCache
from photo_sorter.core.evaluation import score
from photo_sorter.core.grouping import combined_distance, group_photos
from photo_sorter.core.models import (
    AnalysisResult,
    Confidence,
    GroupKind,
    PhotoRecord,
    TimeSource,
    VisualFeatures,
)
from photo_sorter.ml import registry
from photo_sorter.ml.pipeline import confirmed_duplicates
from photo_sorter.ml.zeroshot import ZeroShotClassifier

T0 = datetime(2025, 3, 14, 9, 0)
RNG = np.random.default_rng(0)
DIM = 32
SCENES = {name: RNG.normal(size=DIM) for name in "ABCDEFGH"}


def vec(scene: str, noise: float = 0.15) -> np.ndarray:
    v = SCENES[scene] / np.linalg.norm(SCENES[scene]) + RNG.normal(
        scale=noise / np.sqrt(DIM), size=DIM
    )
    return v / np.linalg.norm(v)


def rec(name, when=None, gps=None, source=TimeSource.EXIF_ORIGINAL, conf=Confidence.HIGH, **kw):
    lat, lon = gps if gps else (None, None)
    return PhotoRecord(
        path=f"/in/{name}", rel_path=name, size=100, mtime_ns=0, captured_at=when,
        time_source=source if when else TimeSource.NONE,
        time_confidence=conf if when else Confidence.NONE, gps_lat=lat, gps_lon=lon,
        width=4000, height=3000, format="JPEG", sha256=name, **kw,
    )  # fmt: skip


def feats(pairs, **kw):
    return {r.path: VisualFeatures(r.path, v, v, **kw) for r, v in pairs}


def test_combined_distance_drops_missing_terms(settings):
    a = rec("a", T0, (27.7, 85.3))
    b = rec("b", T0 + timedelta(hours=1), (27.7, 85.3))
    full, visual_only = combined_distance(a, b, 0.9, settings)
    assert not visual_only and full < 0.1
    c, d = rec("c"), rec("d")
    only_visual, visual_only = combined_distance(c, d, 0.9, settings)
    assert visual_only and only_visual == pytest.approx(0.1)
    wa = rec("wa", T0, source=TimeSource.FILENAME_WHATSAPP, conf=Confidence.LOW)
    distance, visual_only = combined_distance(a, wa, 0.9, settings)
    assert visual_only  # unreliable time dropped and no GPS on wa: only the visual term is left
    assert distance == pytest.approx(0.1)


def test_scene_change_after_break_splits_event(settings):
    morning = [rec(f"m{i}", T0 + timedelta(minutes=10 * i)) for i in range(4)]
    later = [rec(f"l{i}", T0 + timedelta(hours=2, minutes=10 * i)) for i in range(4)]
    f = feats([(r, vec("A")) for r in morning] + [(r, vec("B")) for r in later])
    result = group_photos(morning + later, [], settings, f)
    events = [g for g in result.groups if g.kind == GroupKind.EVENT]
    assert len(events) == 2
    assert "scene changed" in events[1].reason


def test_no_split_without_break(settings):
    photos = [rec(f"p{i}", T0 + timedelta(minutes=5 * i)) for i in range(8)]
    f = feats([(r, vec("A" if i < 4 else "B")) for i, r in enumerate(photos)])
    result = group_photos(photos, [], settings, f)
    assert len([g for g in result.groups if g.kind == GroupKind.EVENT]) == 1


def test_similar_neighbouring_events_merge(settings):
    first = [rec(f"a{i}", T0 + timedelta(minutes=10 * i)) for i in range(3)]
    second = [rec(f"b{i}", T0 + timedelta(hours=8, minutes=10 * i)) for i in range(3)]
    f = feats([(r, vec("A", 0.05)) for r in first + second])
    result = group_photos(first + second, [], settings, f)
    events = [g for g in result.groups if g.kind == GroupKind.EVENT]
    assert len(events) == 1 and "joined" in events[0].reason
    plain = group_photos(first + second, [], settings)  # without features: two events
    assert len([g for g in plain.groups if g.kind == GroupKind.EVENT]) == 2


def test_far_apart_events_do_not_merge_even_if_similar(settings):
    first = [rec(f"a{i}", T0 + timedelta(minutes=10 * i), (27.7, 85.3)) for i in range(3)]
    second = [rec(f"b{i}", T0 + timedelta(hours=8, minutes=i), (28.2, 83.9)) for i in range(3)]
    f = feats([(r, vec("A", 0.05)) for r in first + second])
    result = group_photos(first + second, [], settings, f)
    assert len([g for g in result.groups if g.kind == GroupKind.EVENT]) == 2


def test_visual_trip_without_gps(settings):
    day1 = [rec(f"d1_{i}", T0 + timedelta(minutes=20 * i)) for i in range(4)]
    day2 = [rec(f"d2_{i}", T0 + timedelta(hours=24, minutes=20 * i)) for i in range(4)]
    f = feats([(r, vec("C", 0.1)) for r in day1 + day2])
    result = group_photos(day1 + day2, [], settings, f)
    assert len(result.trips) == 1
    assert "similar scenes" in result.trips[0].reason


def test_undated_photo_attaches_only_when_clearly_similar(settings):
    a = [rec(f"a{i}", T0 + timedelta(minutes=10 * i)) for i in range(4)]
    b = [rec(f"b{i}", T0 + timedelta(days=5, minutes=10 * i)) for i in range(4)]
    clear = rec(
        "IMG-20250320-WA0001.jpg", T0, source=TimeSource.FILENAME_WHATSAPP, conf=Confidence.LOW
    )
    unclear = rec("download.jpg")
    pairs = [(r, vec("A", 0.1)) for r in a] + [(r, vec("B", 0.1)) for r in b]
    mix = SCENES["A"] / np.linalg.norm(SCENES["A"]) + SCENES["B"] / np.linalg.norm(SCENES["B"])
    pairs += [(clear, vec("A", 0.1)), (unclear, mix / np.linalg.norm(mix))]
    result = group_photos([r for r, _ in pairs], [], settings, feats(pairs))
    assert result.assignments[clear.path].group_id == result.assignments[a[0].path].group_id
    assert "looks like" in result.assignments[clear.path].reason
    review = next(g for g in result.groups if g.kind == GroupKind.REVIEW)
    assert unclear.path in review.paths


def test_undated_lookalikes_cluster_and_loose_ones_go_to_review(settings):
    food = [rec(f"food{i}.jpg") for i in range(6)]
    loose = [rec(f"misc{i}.jpg") for i in range(5)]
    pairs = [(r, vec("D", 0.1)) for r in food] + [
        (r, vec(s, 0.1)) for r, s in zip(loose, "EFGHA", strict=True)
    ]
    result = group_photos([r for r, _ in pairs], [], settings, feats(pairs))
    (cluster,) = [g for g in result.groups if g.kind == GroupKind.VISUAL]
    assert sorted(cluster.paths) == sorted(r.path for r in food)
    review = next(g for g in result.groups if g.kind == GroupKind.REVIEW)
    assert set(review.paths) == {r.path for r in loose}


def test_nonphoto_folders_respect_camera_photos(settings):
    doc = rec("scan.jpg")
    plaque = rec("IMG_1.jpg", T0, camera_make="Canon")
    f = {
        doc.path: VisualFeatures(
            doc.path, vec("A"), vec("A"), nonphoto="document", nonphoto_prob=0.9
        ),
        plaque.path: VisualFeatures(
            plaque.path, vec("B"), vec("B"), nonphoto="document", nonphoto_prob=0.87
        ),
    }
    result = group_photos([doc, plaque], [], settings, f)
    docs = next(g for g in result.groups if g.kind == GroupKind.DOCUMENTS)
    assert docs.paths == [doc.path]
    assert plaque.path not in docs.paths


def test_scores_perfect_and_review_share():
    s = score("x", ["a", "a", "b"], ["1", "1", "2"])
    assert s.ari == pytest.approx(1.0) and s.pair_precision == 1.0 and s.pair_recall == 1.0
    s2 = score("y", ["a", "a", "b"], ["review:p1", "review:p2", "2"])
    assert s2.review_share == pytest.approx(2 / 3) and s2.pair_recall == 0.0


def test_feature_cache_roundtrip(tmp_path):
    cache = FeatureCache(tmp_path / "f.sqlite3")
    variant = FeatureCache.variant("m", True, False)
    v = vec("A")
    cache.put_many(
        variant,
        [
            (
                "sha1",
                v,
                v,
                None,
                {"person_fraction": 0.1, "masked": True, "nonphoto": "photo", "nonphoto_prob": 0.5},
            )
        ],
    )
    got = cache.get_many(["sha1", "missing"], variant)
    assert set(got) == {"sha1"}
    assert np.allclose(got["sha1"][0], v, atol=1e-3)
    assert cache.get_many(["sha1"], FeatureCache.variant("m", False, False)) == {}


def test_model_download_verifies_checksum(tmp_path):
    payload = b"weights" * 100
    good = registry.ModelSpec("m", "t", "MIT", "src", (
        registry.ModelFile(
            "w.bin", "https://x/w.bin", len(payload), hashlib.sha256(payload).hexdigest()
        ),
    ))  # fmt: skip
    bad = registry.ModelSpec("n", "t", "MIT", "src", (
        registry.ModelFile("w.bin", "https://x/w.bin", len(payload), "0" * 64),
    ))  # fmt: skip
    seen = []
    folder = registry.ensure_model(
        tmp_path, good, lambda d, t, n: seen.append(d), opener=lambda req: io.BytesIO(payload)
    )
    assert (folder / "w.bin").read_bytes() == payload and seen[-1] == len(payload)
    assert registry.is_installed(tmp_path, good)
    with pytest.raises(registry.ModelDownloadError):
        registry.ensure_model(tmp_path, bad, opener=lambda req: io.BytesIO(payload))
    assert not any((tmp_path / "n").iterdir())  # nothing kept from a bad download


class FakeTextEmbedder:
    name, has_text, logit_scale = "fake", True, 10.0

    def embed_texts(self, texts):
        return np.stack([vec("A" if "document" in t or "page" in t else "B", 0.0) for t in texts])


def test_zero_shot_picks_closest_class():
    clf = ZeroShotClassifier(FakeTextEmbedder(), {"document": ["a document"], "photo": ["a beach"]})
    preds = clf.predict(np.stack([vec("A", 0.05), vec("B", 0.05)]))
    assert [p[0] for p in preds] == ["document", "photo"]


def test_embeddings_veto_phash_collisions(settings, tmp_path, photo):
    from PIL import Image

    from photo_sorter.core.analysis import analyze_file
    from photo_sorter.demo import save_photo

    big = photo("big.jpg", seed=5, size=(1200, 900))
    with Image.open(big) as img:
        small = img.copy()
    small.thumbnail((600, 600))
    small_path = save_photo(tmp_path / "small.jpg", small)
    records = [analyze_file(p, tmp_path) for p in (big, small_path)]
    analysis = AnalysisResult(root=str(tmp_path), records=records)
    agree = feats([(records[0], vec("A", 0.0)), (records[1], vec("A", 0.0))])
    differ = feats([(records[0], vec("A", 0.0)), (records[1], vec("B", 0.0))])
    assert len(confirmed_duplicates(analysis, agree, settings)[0]) == 1
    sets, vetoed = confirmed_duplicates(analysis, differ, settings)
    assert sets == [] and vetoed == 1
