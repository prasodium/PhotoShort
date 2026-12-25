"""Safety rules for the only code path that removes originals."""

import json
import os
import shutil

import pytest

from photo_sorter.core.analysis import analyze_file
from photo_sorter.core.deletion import (
    DeletionNotAllowedError,
    DeletionNotConfirmedError,
    execute_deletion,
    plan_deletion,
)
from photo_sorter.core.duplicates import find_duplicates


@pytest.fixture
def dup_env(tmp_path, photo):
    a = photo("a.jpg", seed=1)
    b = tmp_path / "b.jpg"
    shutil.copy2(a, b)
    lone = photo("lone.jpg", seed=2)
    records = {str(p): analyze_file(p, tmp_path) for p in (a, b, lone)}
    sets = find_duplicates(list(records.values()))
    return a, b, lone, records, sets


def test_nothing_selected_by_default(dup_env):
    *_, records, sets = dup_env
    plan = plan_deletion([], sets, records)
    assert plan.count == 0


def test_only_duplicate_members_can_be_deleted(dup_env):
    _a, _b, lone, records, sets = dup_env
    with pytest.raises(DeletionNotAllowedError):
        plan_deletion([str(lone)], sets, records)


def test_plan_reports_count_size_and_full_set_warning(dup_env):
    a, b, _lone, records, sets = dup_env
    one = plan_deletion([str(b)], sets, records)
    assert one.count == 1
    assert one.total_bytes == records[str(b)].size
    assert one.warnings == []
    both = plan_deletion([str(a), str(b)], sets, records)
    assert both.fully_selected_sets == ["DUP-001"]
    assert "every copy" in both.warnings[0]


def test_requires_confirmation(dup_env, tmp_path):
    _a, b, _lone, records, sets = dup_env
    plan = plan_deletion([str(b)], sets, records)
    with pytest.raises(DeletionNotConfirmedError):
        execute_deletion(plan, records, tmp_path / "log.jsonl", confirmed=False)
    assert b.exists()


def test_sends_to_trash_and_logs(dup_env, tmp_path):
    _a, b, _lone, records, sets = dup_env
    trashed: list[str] = []
    plan = plan_deletion([str(b)], sets, records)
    log = tmp_path / "logs" / "deletions.jsonl"
    result = execute_deletion(plan, records, log, confirmed=True, trash=trashed.append)
    assert trashed == [str(b)]  # went through the trash function, nothing removed directly
    assert result.trashed == [str(b)]
    entry = json.loads(log.read_text().splitlines()[0])
    assert entry["status"] == "trashed"
    assert entry["set_id"] == "DUP-001"


def test_trash_failure_leaves_file_and_reports(dup_env, tmp_path):
    _a, b, _lone, records, sets = dup_env

    def failing(path: str) -> None:
        raise OSError("no Trash on this volume")

    plan = plan_deletion([str(b)], sets, records)
    result = execute_deletion(plan, records, tmp_path / "l.jsonl", confirmed=True, trash=failing)
    assert b.exists()
    assert result.trashed == []
    assert "no Trash" in result.failed[0][1]


def test_changed_file_is_skipped(dup_env, tmp_path):
    _a, b, _lone, records, sets = dup_env
    plan = plan_deletion([str(b)], sets, records)
    b.write_bytes(b.read_bytes() + b"edited")
    calls: list[str] = []
    result = execute_deletion(
        plan, records, tmp_path / "l.jsonl", confirmed=True, trash=calls.append
    )
    assert calls == []
    assert "changed since the scan" in result.failed[0][1]


@pytest.mark.skipif(
    os.environ.get("PHOTO_SORTER_TEST_TRASH") != "1",
    reason="touches the real Trash; set PHOTO_SORTER_TEST_TRASH=1 (CI does)",
)
def test_real_send2trash_moves_file(dup_env, tmp_path):
    """Uses the real system Trash. Skipped where no Trash exists (some CI Linux images)."""
    _a, b, _lone, records, sets = dup_env
    plan = plan_deletion([str(b)], sets, records)
    result = execute_deletion(plan, records, tmp_path / "l.jsonl", confirmed=True)
    if result.failed:
        pytest.skip(f"No usable Trash here: {result.failed[0][1]}")
    assert not b.exists()
