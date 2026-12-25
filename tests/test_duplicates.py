import shutil
from datetime import datetime

from PIL import Image

from photo_sorter.core.analysis import analyze_file
from photo_sorter.core.duplicates import copy_penalty, find_duplicates, near_pairs
from photo_sorter.core.models import DuplicateKind
from photo_sorter.demo import save_photo


def _records(tmp_path, paths):
    return [analyze_file(p, tmp_path) for p in paths]


def test_exact_copies_form_an_exact_set(tmp_path, photo):
    a = photo("Camera/IMG_20250101_100000.jpg", seed=1, when=datetime(2025, 1, 1, 10))
    b = tmp_path / "WhatsApp" / "IMG-20250102-WA0001.jpg"
    b.parent.mkdir()
    shutil.copy2(a, b)
    other = photo("Camera/other.jpg", seed=2)
    sets = find_duplicates(_records(tmp_path, [a, b, other]))
    assert len(sets) == 1
    dup = sets[0]
    assert dup.id == "DUP-001"
    assert dup.kind == DuplicateKind.EXACT
    assert {m.label for m in dup.members} == {"DUP-001 exact"}
    assert dup.suggested_best == str(a)  # camera folder beats WhatsApp copy


def test_resized_copy_is_similar_and_larger_is_suggested(tmp_path, photo):
    big = photo("big.jpg", seed=5, size=(1600, 1200))
    with Image.open(big) as img:
        small = img.copy()
    small.thumbnail((640, 640))
    small_path = save_photo(tmp_path / "small.jpg", small, quality=60)
    sets = find_duplicates(_records(tmp_path, [big, small_path]))
    assert len(sets) == 1
    assert sets[0].kind == DuplicateKind.SIMILAR
    assert sets[0].suggested_best == str(big)
    assert "resolution" in sets[0].suggestion_reason


def test_different_photos_are_not_grouped(tmp_path, photo):
    paths = [photo(f"p{i}.jpg", seed=i) for i in range(12)]
    assert find_duplicates(_records(tmp_path, paths)) == []


def test_flat_images_match_only_exactly(tmp_path):
    a = Image.new("RGB", (800, 1100), "white")
    b = Image.new("RGB", (800, 1100), (250, 250, 250))
    pa = save_photo(tmp_path / "a.png", a)
    pb = save_photo(tmp_path / "b.png", b)
    assert find_duplicates(_records(tmp_path, [pa, pb])) == []


def test_mixed_set_labels_exact_and_similar_members(tmp_path, photo):
    a = photo("a.jpg", seed=9, size=(1200, 900))
    b = tmp_path / "a_copy.jpg"
    shutil.copy2(a, b)
    with Image.open(a) as img:
        small = img.copy()
    small.thumbnail((600, 600))
    c = save_photo(tmp_path / "c.jpg", small)
    (dup,) = find_duplicates(_records(tmp_path, [a, b, c]))
    assert dup.kind == DuplicateKind.SIMILAR
    labels = {m.path: m.label for m in dup.members}
    assert labels[str(a)] == labels[str(b)] == "DUP-001 exact"
    assert labels[str(c)] == "DUP-001 similar"


def test_confirm_hook_can_veto_pairs(tmp_path, photo):
    big = photo("big.jpg", seed=5, size=(1200, 900))
    with Image.open(big) as img:
        small = img.copy()
    small.thumbnail((600, 600))
    small_path = save_photo(tmp_path / "small.jpg", small)
    sets = find_duplicates(_records(tmp_path, [big, small_path]), confirm_pair=lambda a, b: False)
    assert sets == []


def test_near_pairs_threshold():
    pairs = near_pairs([0b0, 0b111111, 0b1111111], max_distance=6)
    assert (0, 1, 6) in pairs
    assert (1, 2, 1) in pairs
    assert all(p[:2] != (0, 2) for p in pairs)


def test_copy_penalty():
    assert copy_penalty("Camera/IMG_1.jpg") == 0
    assert copy_penalty("WhatsApp/Media/IMG-20250101-WA0001.jpg") > 0
    assert copy_penalty("Downloads/photo (1).jpg") > 0
