"""Review edits (step 5): rename, merge, split, move, with undo and saved sessions.

``GroupEditor`` changes a ``GroupingResult`` in place. Every edit records a snapshot first,
so ``undo`` and ``redo`` are exact. Nothing here touches files: the export copies photos
into whatever folders the edited result describes.

A session file stores the edited groups by photo path. Opening it on a later scan keeps
the groups of photos still present; photos that are new since go to ``_Review``.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from photo_sorter import __version__
from photo_sorter.core import naming
from photo_sorter.core.geo import centroid
from photo_sorter.core.models import (
    Assignment,
    Group,
    GroupingResult,
    GroupKind,
    PhotoRecord,
    Trip,
)

SESSION_FORMAT = 1


class EditError(ValueError):
    """An edit that cannot be made; the message says why, for the user."""


@dataclass
class _Snapshot:
    groups: list[Group]
    trips: list[Trip]
    assignments: dict[str, Assignment]
    description: str


@dataclass
class GroupEditor:
    result: GroupingResult
    records: Mapping[str, PhotoRecord]
    reliable_time: tuple[str, ...] = ("high", "medium")  # as settings.events.reliable_time
    history: list[_Snapshot] = field(default_factory=list)
    future: list[_Snapshot] = field(default_factory=list)

    # --- history ---------------------------------------------------------------------------

    @property
    def edited(self) -> bool:
        return bool(self.history)

    def _snapshot(self, description: str) -> _Snapshot:
        r = self.result
        return _Snapshot(
            copy.deepcopy(r.groups), copy.deepcopy(r.trips), copy.deepcopy(r.assignments),
            description,
        )  # fmt: skip

    def _restore(self, snap: _Snapshot) -> None:
        self.result.groups, self.result.trips = snap.groups, snap.trips
        self.result.assignments = snap.assignments

    def _begin(self, description: str) -> None:
        self.history.append(self._snapshot(description))
        self.future.clear()

    def undo(self) -> str | None:
        """Undo the last edit; returns its description, or None if there is none."""
        if not self.history:
            return None
        snap = self.history.pop()
        self.future.append(self._snapshot(snap.description))
        self._restore(snap)
        return snap.description

    def redo(self) -> str | None:
        if not self.future:
            return None
        snap = self.future.pop()
        self.history.append(self._snapshot(snap.description))
        self._restore(snap)
        return snap.description

    def undo_text(self) -> str | None:
        return self.history[-1].description if self.history else None

    def redo_text(self) -> str | None:
        return self.future[-1].description if self.future else None

    # --- lookups ---------------------------------------------------------------------------

    def group(self, group_id: str) -> Group:
        for group in self.result.groups:
            if group.id == group_id:
                return group
        raise EditError(f"There is no group {group_id}.")

    def trip(self, trip_id: str) -> Trip:
        for trip in self.result.trips:
            if trip.id == trip_id:
                return trip
        raise EditError(f"There is no trip {trip_id}.")

    def group_of(self, path: str) -> Group:
        assignment = self.result.assignments.get(path)
        if assignment is None:
            raise EditError(f"{path} is not in any group.")
        return self.group(assignment.group_id)

    def _siblings(self, parent: str | None, exclude: object = None) -> set[str]:
        """Folder names already used next to a group or trip (case-insensitive)."""
        names = set()
        for trip in self.result.trips:
            if parent is None and trip is not exclude:
                names.add(trip.folder.casefold())
        for group in self.result.groups:
            if group is exclude:
                continue
            head, _, tail = group.folder.rpartition("/")
            if (head or None) == parent:
                names.add(tail.casefold())
        return names

    def _parent_folder(self, group: Group) -> str | None:
        return self.trip(group.trip_id).folder if group.trip_id else None

    def _next_group_id(self) -> str:
        numbers = [int(g.id[1:]) for g in self.result.groups if g.id[1:].isdigit()]
        return f"G{max(numbers, default=0) + 1:03d}"

    def _refresh(self, group: Group) -> None:
        """Recompute dates and GPS summary after the photos of a group changed."""
        recs = [self.records[p] for p in group.paths if p in self.records]
        times = sorted(
            r.captured_at
            for r in recs
            if r.captured_at is not None and r.time_confidence.value in self.reliable_time
        )  # an mtime or WhatsApp date must not stretch a folder's dates
        group.start = times[0] if times else None
        group.end = times[-1] if times else None
        points = [(r.gps_lat, r.gps_lon) for r in recs if r.has_gps]
        centre = centroid(points)
        group.lat, group.lon = centre if centre else (None, None)
        group.gps_count = len(points)
        group.paths.sort(key=lambda p: (self._time_key(p), p))

    def _time_key(self, path: str) -> datetime:
        record = self.records.get(path)
        if record and record.captured_at and record.time_confidence.value in self.reliable_time:
            return record.captured_at
        return datetime.max

    def _drop_empty(self) -> None:
        self.result.groups = [g for g in self.result.groups if g.paths]
        alive = {g.id for g in self.result.groups}
        for trip in self.result.trips:
            trip.event_ids = [e for e in trip.event_ids if e in alive]
        self.result.trips = [t for t in self.result.trips if t.event_ids]
        for trip in self.result.trips:
            members = [self.group(e) for e in trip.event_ids]
            starts = [g.start for g in members if g.start]
            ends = [g.end for g in members if g.end]
            if starts:
                trip.start, trip.end = min(starts), max(ends)

    def _assign(self, paths: Iterable[str], group: Group, reason: str) -> None:
        for path in paths:
            self.result.assignments[path] = Assignment(path, group.id, reason, 1.0)

    @staticmethod
    def _clean_name(name: str) -> str:
        name = name.strip()
        if not name:
            raise EditError("A folder name cannot be empty.")
        if "/" in name or "\\" in name:
            raise EditError("A folder name cannot contain / or \\.")
        clean = naming.safe_name(name)
        if clean != name:
            raise EditError(f'"{name}" is not a valid folder name on every system. Try "{clean}".')
        return clean

    # --- edits -----------------------------------------------------------------------------

    def rename(self, key: str, new_name: str) -> None:
        """Rename a group (``G001``) or a trip (``trip:T01``); trip events move with it."""
        new_name = self._clean_name(new_name)
        if key.startswith("trip:"):
            trip = self.trip(key[5:])
            if new_name.casefold() in self._siblings(None, exclude=trip):
                raise EditError(f'There is already a folder named "{new_name}".')
            self._begin(f'Rename "{trip.folder}" to "{new_name}"')
            for event_id in trip.event_ids:
                group = self.group(event_id)
                group.folder = f"{new_name}/{group.folder.rpartition('/')[2]}"
            trip.folder = new_name
            trip.name_reason = "Renamed by you"
            return
        group = self.group(key)
        parent = self._parent_folder(group)
        if new_name.casefold() in self._siblings(parent, exclude=group):
            raise EditError(f'There is already a folder named "{new_name}" here.')
        old = group.folder.rpartition("/")[2]
        self._begin(f'Rename "{old}" to "{new_name}"')
        group.folder = f"{parent}/{new_name}" if parent else new_name
        group.name_reason = "Renamed by you"

    def move(self, paths: Sequence[str], target_id: str) -> int:
        """Move photos into another group. Returns how many actually moved."""
        target = self.group(target_id)
        moving = [p for p in dict.fromkeys(paths) if self.group_of(p) is not target]
        if not moving:
            return 0
        names = f"{len(moving)} photo(s)" if len(moving) > 1 else Path(moving[0]).name
        self._begin(f'Move {names} to "{target.folder}"')
        sources = {id(g): g for g in (self.group_of(p) for p in moving)}
        moving_set = set(moving)
        for source in sources.values():
            source.paths = [p for p in source.paths if p not in moving_set]
            self._refresh(source)
        target.paths.extend(moving)
        self._refresh(target)
        self._assign(moving, target, "Moved here by you")
        self._drop_empty()
        return len(moving)

    def merge(self, group_ids: Sequence[str], into: str | None = None) -> Group:
        """Merge groups into ``into`` (default: the first). The others disappear."""
        ids = list(dict.fromkeys(group_ids))
        if len(ids) < 2:
            raise EditError("Select at least two folders to merge.")
        target = self.group(into or ids[0])
        others = [self.group(g) for g in ids if g != target.id]
        self._begin(f'Merge {len(others) + 1} folders into "{target.folder}"')
        for other in others:
            target.paths.extend(other.paths)
            self._assign(other.paths, target, f'Merged by you from "{other.folder}"')
            other.paths = []
        if target.kind == GroupKind.REVIEW:
            target.kind = GroupKind.EVENT
        self._refresh(target)
        target.reason = f"{target.reason}; merged by you with {len(others)} other folder(s)"
        self._drop_empty()
        return target

    def new_group(
        self, paths: Sequence[str], name: str | None = None, trip_key: str | None = None
    ) -> Group:
        """Make a new folder from photos of any groups (a split when they share one).

        Without ``trip_key`` the new folder sits next to the first photo's group: inside its
        trip if it has one.
        """
        paths = list(dict.fromkeys(paths))
        if not paths:
            raise EditError("Select the photos for the new folder first.")
        source = self.group_of(paths[0])
        trip_id = trip_key[5:] if trip_key else source.trip_id
        if trip_key == "":
            trip_id = None
        parent = self.trip(trip_id).folder if trip_id else None
        if name is None:
            base = source.folder.rpartition("/")[2]
            name = naming.unique(f"{base}_part", self._siblings(parent))
        name = self._clean_name(name)
        if name.casefold() in self._siblings(parent):
            raise EditError(f'There is already a folder named "{name}" here.')
        self._begin(f'New folder "{name}" with {len(paths)} photo(s)')
        group = Group(
            id=self._next_group_id(), kind=GroupKind.EVENT,
            folder=f"{parent}/{name}" if parent else name, trip_id=trip_id,
            reason="Made by you during review", name_reason="Named by you",
        )  # fmt: skip
        moving = set(paths)
        for old in {id(g): g for g in (self.group_of(p) for p in paths)}.values():
            old.paths = [p for p in old.paths if p not in moving]
            self._refresh(old)
        group.paths = paths
        self._refresh(group)
        index = self.result.groups.index(source) + 1
        self.result.groups.insert(index, group)
        if trip_id:
            self.trip(trip_id).event_ids.append(group.id)
        self._assign(paths, group, "Put in this new folder by you")
        self._drop_empty()
        return group

    def remove_paths(self, paths: Iterable[str]) -> None:
        """Forget photos that no longer exist (for example sent to the Trash). Not undoable
        on its own: the snapshots also forget them, so undo never brings a deleted file back.
        """
        gone = set(paths)
        if not gone:
            return
        for snap in [*self.history, *self.future]:
            for group in snap.groups:
                group.paths = [p for p in group.paths if p not in gone]
            snap.groups = [g for g in snap.groups if g.paths]
            for path in gone:
                snap.assignments.pop(path, None)
        for group in self.result.groups:
            group.paths = [p for p in group.paths if p not in gone]
            self._refresh(group)
        for path in gone:
            self.result.assignments.pop(path, None)
        self._drop_empty()


# --- sessions --------------------------------------------------------------------------------


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, GroupKind):
        return value.value
    raise TypeError(f"cannot store {type(value).__name__}")


def save_session(result: GroupingResult, input_root: str, path: Path) -> None:
    """Write the (edited) grouping to a JSON file. Holds paths and folder names only."""
    data = {
        "format": SESSION_FORMAT,
        "app_version": __version__,
        "saved": datetime.now().isoformat(timespec="seconds"),
        "input_root": input_root,
        "home": result.home,
        "trips": [asdict(t) for t in result.trips],
        "groups": [asdict(g) for g in result.groups],
        "assignments": {p: asdict(a) for p, a in result.assignments.items()},
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, default=_jsonable, indent=1), "utf-8")
    tmp.replace(path)


def _when(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


@dataclass
class LoadedSession:
    result: GroupingResult
    missing: int  # photos in the session that are no longer in the folder
    new: int  # photos in the folder that the session does not know (put in _Review)


def load_session(path: Path, input_root: str, records: Sequence[PhotoRecord]) -> LoadedSession:
    """Read a session saved for the same input folder and fit it to the current scan."""
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise EditError(f"Cannot read the review file: {exc}") from exc
    if data.get("format") != SESSION_FORMAT:
        raise EditError("This review file was saved by an incompatible version.")
    if Path(data.get("input_root", "")).resolve() != Path(input_root).resolve():
        raise EditError(f"This review was saved for another folder:\n{data.get('input_root')}")
    present = {r.path for r in records}
    result = GroupingResult(home=tuple(data["home"]) if data.get("home") else None)
    known: set[str] = set()
    for raw in data["groups"]:
        paths = [p for p in raw["paths"] if p in present]
        known.update(raw["paths"])
        if not paths:
            continue
        result.groups.append(Group(
            id=raw["id"], kind=GroupKind(raw["kind"]), folder=raw["folder"], paths=paths,
            start=_when(raw["start"]), end=_when(raw["end"]), lat=raw["lat"], lon=raw["lon"],
            gps_count=raw["gps_count"], trip_id=raw["trip_id"], reason=raw["reason"],
            place=raw.get("place"), label=raw.get("label"),
            name_reason=raw.get("name_reason", ""),
        ))  # fmt: skip
    for raw in data["trips"]:
        result.trips.append(Trip(
            id=raw["id"], folder=raw["folder"], event_ids=raw["event_ids"],
            start=_when(raw["start"]), end=_when(raw["end"]), reason=raw["reason"],
            place=raw.get("place"), label=raw.get("label"),
            name_reason=raw.get("name_reason", ""),
        ))  # fmt: skip
    for p, raw in data["assignments"].items():
        if p in present:
            result.assignments[p] = Assignment(**raw)
    new = [r.path for r in records if r.path not in known]
    if new:
        review = next((g for g in result.groups if g.kind == GroupKind.REVIEW), None)
        if review is None:
            numbers = [int(g.id[1:]) for g in result.groups if g.id[1:].isdigit()]
            review = Group(
                id=f"G{max(numbers, default=0) + 1:03d}", kind=GroupKind.REVIEW,
                folder=naming.REVIEW_FOLDER, reason="Not enough evidence to place these photos",
            )  # fmt: skip
            result.groups.append(review)
        review.paths.extend(new)
        for p in new:
            result.assignments[p] = Assignment(p, review.id, "New since the review was saved", 0)
    editor = GroupEditor(result, {r.path: r for r in records})
    editor._drop_empty()
    missing = len(known - present)
    return LoadedSession(result, missing, len(new))
