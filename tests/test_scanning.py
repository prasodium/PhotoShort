from photo_sorter.core.cache import AnalysisCache
from photo_sorter.core.pipeline import analyze_folder
from photo_sorter.core.scanning import scan_folder
from photo_sorter.demo import make_demo_folder


def test_scan_sorts_files_by_kind(tmp_path):
    root = make_demo_folder(tmp_path / "demo")
    scan = scan_folder(root)
    names = {p.name for p in scan.images}
    assert "IMG_4521.heic" in names
    assert "temple.webp" in names
    assert "._IMG_0001.jpg" not in names  # macOS resource fork is hidden
    assert [p.name for p in scan.videos] == ["clip.mp4"]
    assert [p.name for p in scan.raw] == ["IMG_0001.dng"]
    assert scan.skipped_hidden >= 1


def test_scan_excludes_output_folder(tmp_path, photo):
    photo("a.jpg")
    out = tmp_path / "out"
    out.mkdir()
    photo("out/b.jpg", seed=2)
    scan = scan_folder(tmp_path, exclude=out)
    assert [p.name for p in scan.images] == ["a.jpg"]


def test_bad_files_are_reported_not_fatal(tmp_path, settings):
    root = make_demo_folder(tmp_path / "demo")
    result = analyze_folder(root, settings)
    unreadable = {p.rel_path.split("/")[-1].split("\\")[-1]: p.reason for p in result.unreadable}
    assert set(unreadable) == {"broken.jpg", "empty.jpg"}
    assert "empty" in unreadable["empty.jpg"]
    assert len(result.videos) == 1
    assert len(result.records) >= 27


def test_pipeline_never_modifies_inputs(tmp_path, settings):
    root = make_demo_folder(tmp_path / "demo")
    before = {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}
    analyze_folder(root, settings)
    after = {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}
    assert before == after


def test_second_run_uses_cache(tmp_path, settings):
    root = make_demo_folder(tmp_path / "demo")
    cache = AnalysisCache(tmp_path / "cache.sqlite3")
    first = analyze_folder(root, settings, cache=cache)
    second = analyze_folder(root, settings, cache=cache)
    assert first.cache_hits == 0
    assert second.cache_hits == len(first.records)
    assert [r.sha256 for r in second.records] == [r.sha256 for r in first.records]
    assert len(second.duplicate_sets) == len(first.duplicate_sets)


def test_cancel_stops_early(tmp_path, settings):
    import threading

    root = make_demo_folder(tmp_path / "demo")
    cancel = threading.Event()
    cancel.set()
    result = analyze_folder(root, settings, cancel=cancel)
    assert result.cancelled
    assert result.duplicate_sets == []
