"""The only place in the app that removes original files. Rules enforced here:

* Only members of a duplicate set can be deleted, and only after explicit confirmation.
* Files go to the system Trash / Recycle Bin (send2trash), never permanent deletion.
* A file that changed since the scan (size or modified time) is left alone.
* If trashing fails, the file stays where it is and the failure is reported.
* Every attempt is appended to a JSON Lines log.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from send2trash import send2trash

from photo_sorter.core.models import DuplicateSet, PhotoRecord

log = logging.getLogger(__name__)

TrashFunction = Callable[[str], None]


class DeletionNotAllowedError(ValueError):
    """A path was selected that is not a member of any duplicate set."""


class DeletionNotConfirmedError(RuntimeError):
    """``execute_deletion`` was called without the user's confirmation."""


@dataclass(frozen=True)
class PlannedDeletion:
    path: str
    size: int
    set_id: str


@dataclass
class DeletionPlan:
    files: list[PlannedDeletion]
    fully_selected_sets: list[str]  # sets in which every copy is selected

    @property
    def count(self) -> int:
        return len(self.files)

    @property
    def total_bytes(self) -> int:
        return sum(f.size for f in self.files)

    @property
    def warnings(self) -> list[str]:
        return [
            f"{set_id}: every copy is selected. Nothing from this set would remain."
            for set_id in self.fully_selected_sets
        ]


@dataclass
class DeletionResult:
    trashed: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)  # (path, reason)


def plan_deletion(
    selected: Iterable[str],
    sets: Sequence[DuplicateSet],
    records: dict[str, PhotoRecord],
) -> DeletionPlan:
    """Check a selection and describe it. Raises if any path is not in a duplicate set."""
    set_of: dict[str, DuplicateSet] = {p: s for s in sets for p in s.paths}
    chosen = list(dict.fromkeys(selected))  # keep order, drop repeats
    outside = [p for p in chosen if p not in set_of]
    if outside:
        raise DeletionNotAllowedError(
            f"{len(outside)} selected file(s) are not in a duplicate set, for example {outside[0]}"
        )
    files = [
        PlannedDeletion(p, records[p].size if p in records else 0, set_of[p].id) for p in chosen
    ]
    chosen_set = set(chosen)
    fully = [s.id for s in sets if s.paths and all(p in chosen_set for p in s.paths)]
    return DeletionPlan(files, fully)


def _unchanged(path: Path, record: PhotoRecord | None) -> str | None:
    """Return a reason to skip the file, or None if it is safe to trash."""
    if not path.exists():
        return "file no longer exists"
    if record is None:
        return "no scan record for this file"
    stat = path.stat()
    if stat.st_size != record.size or stat.st_mtime_ns != record.mtime_ns:
        return "file changed since the scan; scan again before deleting"
    return None


def execute_deletion(
    plan: DeletionPlan,
    records: dict[str, PhotoRecord],
    log_path: Path | str,
    *,
    confirmed: bool,
    trash: TrashFunction = send2trash,
) -> DeletionResult:
    """Send the planned files to the Trash. ``confirmed`` must be True (set by the dialog)."""
    if not confirmed:
        raise DeletionNotConfirmedError("Deletion needs the user's confirmation")
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    result = DeletionResult()
    with log_path.open("a", encoding="utf-8") as log_file:
        for item in plan.files:
            path = Path(item.path)
            reason = _unchanged(path, records.get(item.path))
            if reason is None:
                try:
                    trash(str(path))
                except Exception as exc:  # noqa: BLE001 - report every failure, keep going
                    reason = f"could not move to Trash: {exc}"
            status = "trashed" if reason is None else "skipped"
            if reason is None:
                result.trashed.append(item.path)
            else:
                result.failed.append((item.path, reason))
                log.warning("Not deleted %s: %s", item.path, reason)
            entry = {
                "time": datetime.now().isoformat(timespec="seconds"),
                "action": "send_to_trash",
                "status": status,
                "path": item.path,
                "size": item.size,
                "set_id": item.set_id,
                "reason": reason,
            }
            log_file.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return result
