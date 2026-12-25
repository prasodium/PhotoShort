"""Safety rules for export and undo."""

import json
import os
import threading
from pathlib import Path

import pytest

from photo_sorter.core.export import (
    MANIFEST_JSON,
    ExportError,
    execute_export,
    execute_undo,
    plan_export,
    plan_undo,
    validate_output,
)
from photo_sorter.core.grouping import group_photos
from photo_sorter.core.pipeline import analyze_folder
from photo_sorter.demo import make_demo_folder


@pytest.fixture
def env(tmp_path, settings):
    root = make_demo_folder(tmp_path / "demo")
    analysis = analyze_folder(root, settings)
    grouping = group_photos(analysis.records, analysis.duplicate_sets, settings)
    return root, analysis, grouping, tmp_path / "out"


def snapshot(root: Path) -> dict:
    return {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}


def test_output_may_not_overlap_input(tmp_path):
    (tmp_path / "in").mkdir()
    for bad in (tmp_path / "in", tmp_path / "in" / "sorted", tmp_path):
        with pytest.raises(ExportError):
            validate_output(tmp_path / "in", bad)
    assert validate_output(tmp_path / "in", tmp_path / "out") == (tmp_path / "out").resolve()


def test_plan_is_a_dry_run(env, settings):
    _root, analysis, grouping, out = env
    plan = plan_export(analysis, grouping, out, settings.export)
    assert not out.exists()
    assert plan.to_copy and plan.total_bytes > 0


def test_manifest_covers_every_input_file(env, settings):
    root, analysis, grouping, out = env
    plan = plan_export(analysis, grouping, out, settings.export)
    execute_export(plan, grouping)
    manifest = json.loads((out / MANIFEST_JSON).read_text())
    sources = {e["rel_source"] for e in manifest["files"]}
    on_disk = {
        os.path.relpath(p, root) for p in root.rglob("*")
        if p.is_file() and not p.name.startswith(".")
    }  # fmt: skip
    assert sources == on_disk
    for e in manifest["files"]:
        assert e["reason"]
        if e["status"] == "copied":
            assert 0 <= e["confidence"] <= 1


def test_copies_are_identical_and_keep_timestamps(env, settings):
    _root, analysis, grouping, out = env
    plan = plan_export(analysis, grouping, out, settings.export)
    report = execute_export(plan, grouping)
    assert report.failed == []
    for entry in plan.entries:
        if entry.status == "copied":
            src, dst = Path(entry.source), out / entry.dest
            assert dst.read_bytes() == src.read_bytes()  # EXIF untouched
            assert abs(dst.stat().st_mtime - src.stat().st_mtime) < 2


def test_originals_untouched(env, settings):
    root, analysis, grouping, out = env
    before = snapshot(root)
    plan = plan_export(analysis, grouping, out, settings.export)
    execute_export(plan, grouping)
    execute_undo(plan_undo(out), confirmed=True)
    assert snapshot(root) == before


def test_never_overwrites_existing_files(env, settings):
    _root, analysis, grouping, out = env
    plan = plan_export(analysis, grouping, out, settings.export)
    first = plan.to_copy[0]
    blocker = out / first.dest
    blocker.parent.mkdir(parents=True)
    blocker.write_bytes(b"user file")
    plan = plan_export(analysis, grouping, out, settings.export)
    execute_export(plan, grouping)
    assert blocker.read_bytes() == b"user file"
    moved = next(e for e in plan.entries if e.source == first.source)
    assert moved.dest != first.dest and " (2)" in moved.dest


def test_file_appearing_after_planning_is_not_overwritten(env, settings):
    _root, analysis, grouping, out = env
    plan = plan_export(analysis, grouping, out, settings.export)
    target = out / plan.to_copy[0].dest
    target.parent.mkdir(parents=True)
    target.write_bytes(b"late arrival")
    execute_export(plan, grouping)
    assert target.read_bytes() == b"late arrival"


def test_case_insensitive_name_clash(tmp_path, settings, photo):
    # Same name in different case, same day: both land in one event folder.
    photo("in/A/IMG_1.JPG", seed=1)
    photo("in/B/img_1.jpg", seed=2)
    analysis = analyze_folder(tmp_path / "in", settings)
    grouping = group_photos(analysis.records, analysis.duplicate_sets, settings)
    plan = plan_export(analysis, grouping, tmp_path / "out", settings.export)
    names = [Path(e.dest).name.casefold() for e in plan.to_copy]
    assert len(names) == len(set(names))


def test_extra_exact_copies_skipped_but_recorded(env, settings):
    _root, analysis, grouping, out = env
    plan = plan_export(analysis, grouping, out, settings.export)
    skipped = [e for e in plan.entries if e.status == "skipped_duplicate"]
    assert len(skipped) == 2  # the demo has three byte-identical files
    assert all("Exact duplicate of" in e.reason for e in skipped)


def test_source_changed_since_scan_is_not_copied(env, settings):
    _root, analysis, grouping, out = env
    plan = plan_export(analysis, grouping, out, settings.export)
    victim = plan.to_copy[0]
    Path(victim.source).write_bytes(Path(victim.source).read_bytes() + b"x")
    report = execute_export(plan, grouping)
    assert victim.status == "failed"
    assert not (out / victim.dest).exists()
    assert report.failed


def test_cancel_then_resume(env, settings):
    _root, analysis, grouping, out = env
    plan = plan_export(analysis, grouping, out, settings.export)
    cancel = threading.Event()
    calls = []

    def progress(done, total, msg):
        calls.append(done)
        if done == 3:
            cancel.set()

    first = execute_export(plan, grouping, progress=progress, cancel=cancel)
    assert first.cancelled and first.copied == 3
    resumed = plan_export(analysis, grouping, out, settings.export)
    assert len(resumed.already_copied) == 3
    remaining = len(resumed.to_copy)
    second = execute_export(resumed, grouping)
    assert second.reused == 3
    assert second.copied == remaining
    assert not list(out.rglob("* (2).*"))  # resume did not create second copies


def test_undo_removes_only_app_files(env, settings):
    _root, analysis, grouping, out = env
    out.mkdir()
    keep_me = out / "my_notes.txt"
    keep_me.write_text("mine")
    plan = plan_export(analysis, grouping, out, settings.export)
    execute_export(plan, grouping)
    edited = out / plan.already_copied[0].dest
    edited.write_bytes(edited.read_bytes() + b"edited by user")
    undo = plan_undo(out)
    assert edited.relative_to(out).as_posix() in undo.changed
    with pytest.raises(ExportError):
        execute_undo(undo, confirmed=False)
    report = execute_undo(undo, confirmed=True)
    assert keep_me.read_text() == "mine"
    assert edited.exists()
    remaining = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert remaining == {"my_notes.txt", edited.relative_to(out).as_posix(), MANIFEST_JSON}
    assert report.kept


def test_undo_removes_created_root_when_empty(env, settings):
    _root, analysis, grouping, out = env
    plan = plan_export(analysis, grouping, out, settings.export)
    execute_export(plan, grouping)
    execute_undo(plan_undo(out), confirmed=True)
    assert not out.exists()


def test_refuses_output_from_another_input(env, settings, tmp_path, photo):
    _root, analysis, grouping, out = env
    execute_export(plan_export(analysis, grouping, out, settings.export), grouping)
    photo("other/a.jpg")
    other = analyze_folder(tmp_path / "other", settings)
    other_groups = group_photos(other.records, [], settings)
    with pytest.raises(ExportError):
        plan_export(other, other_groups, out, settings.export)
