"""Step 2 grouping: events from time gaps and GPS distance, trips from time away from home.

1. Screenshots go to their own folder.
2. Photos with a reliable capture time are sorted by time. A new event starts after a gap
   of ``gap_hours`` or when the photographer moved more than ``gap_km`` from the last
   photo with GPS in the current event.
3. "Home" is the grid cell photographed on the most different days. Consecutive events
   away from home, less than ``max_gap_hours`` apart, form a trip: one top-level folder
   with the events as subfolders. Without a home there are no trips (step 3 adds visual
   merging).
4. Events too small to stand alone (outside trips) go to a monthly "Other" folder.
5. A photo without a reliable time joins an event only through a duplicate of it that
   has one. Everything else goes to ``_Review``; step 3 attaches photos by appearance.

Times are compared as local wall-clock times, because most photos carry no time zone.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from photo_sorter.config import Settings
from photo_sorter.core import naming
from photo_sorter.core.geo import centroid, grid_cell, haversine_km
from photo_sorter.core.models import (
    Assignment,
    DuplicateSet,
    Group,
    GroupingResult,
    GroupKind,
    PhotoRecord,
    TimeSource,
    Trip,
)
from photo_sorter.core.nonphoto import screenshot_reason

_NO_TIME_REASON = {
    TimeSource.FILENAME_WHATSAPP: "only a WhatsApp file-name date (often the sending date)",
    TimeSource.FILENAME_GENERIC: "only a date found in the file name",
    TimeSource.FILE_MTIME: "only the file's modified time (often the copy date)",
    TimeSource.NONE: "no date at all",
}


@dataclass
class _Event:
    records: list[PhotoRecord] = field(default_factory=list)
    split_reason: str = "first photo"

    @property
    def start(self) -> datetime:
        return self.records[0].captured_at  # type: ignore[return-value]

    @property
    def end(self) -> datetime:
        return self.records[-1].captured_at  # type: ignore[return-value]

    def points(self) -> list[tuple[float, float]]:
        return [(r.gps_lat, r.gps_lon) for r in self.records if r.has_gps]  # type: ignore[misc]

    @property
    def centre(self) -> tuple[float, float] | None:
        return centroid(self.points())


def _hours(delta: timedelta) -> float:
    return delta.total_seconds() / 3600


def split_events(records: Sequence[PhotoRecord], gap_hours: float, gap_km: float) -> list[_Event]:
    """Split time-sorted photos into events on time gaps and GPS jumps."""
    events: list[_Event] = []
    current: _Event | None = None
    last_gps: tuple[float, float] | None = None
    previous: PhotoRecord | None = None
    for record in records:
        reason = None
        if previous is None:
            reason = "first photo"
        else:
            gap = _hours(record.captured_at - previous.captured_at)  # type: ignore[operator]
            if gap > gap_hours:
                when = f"{gap / 24:.0f} days" if gap >= 48 else f"{gap:.1f} h"
                reason = f"{when} after the previous photo"
            elif record.has_gps and last_gps is not None:
                km = haversine_km(*last_gps, record.gps_lat, record.gps_lon)  # type: ignore[arg-type]
                if km > gap_km:
                    reason = f"{km:.0f} km from the previous location"
        if reason is not None:
            current = _Event(split_reason=reason)
            events.append(current)
            last_gps = None
        assert current is not None
        current.records.append(record)
        if record.has_gps:
            last_gps = (record.gps_lat, record.gps_lon)  # type: ignore[assignment]
        previous = record
    return events


def find_home(
    records: Sequence[PhotoRecord], cell_km: float, min_days: int
) -> tuple[float, float] | None:
    """The place photographed on the most different days, if it has at least ``min_days``."""
    days: dict[tuple[int, int], set] = defaultdict(set)
    points: dict[tuple[int, int], list[tuple[float, float]]] = defaultdict(list)
    for r in records:
        if r.has_gps and r.captured_at is not None:
            cell = grid_cell(r.gps_lat, r.gps_lon, cell_km)  # type: ignore[arg-type]
            days[cell].add(r.captured_at.date())
            points[cell].append((r.gps_lat, r.gps_lon))  # type: ignore[arg-type]
    if not days:
        return None
    best = max(days, key=lambda c: (len(days[c]), len(points[c])))
    if len(days[best]) < min_days:
        return None
    return centroid(points[best])


def _trips(
    events: list[_Event], home: tuple[float, float] | None, max_gap_hours: float, radius_km: float
) -> list[list[int]]:
    """Runs of event indices that form trips (at least two events, at least one away)."""
    if home is None:
        return []

    def away(event: _Event) -> bool | None:
        centre = event.centre
        if centre is None:
            return None  # unknown: may belong to a trip if surrounded by away events
        return haversine_km(*home, *centre) > radius_km

    runs: list[list[int]] = []
    run: list[int] = []
    for index, event in enumerate(events):
        state = away(event)
        if run:
            gap = _hours(event.start - events[run[-1]].end)
            if gap <= max_gap_hours and state is not False:
                run.append(index)
                continue
            runs.append(run)
            run = []
        if state:
            run = [index]
    if run:
        runs.append(run)
    trips = []
    for candidate in runs:
        while candidate and away(events[candidate[-1]]) is None:  # trailing unknowns stay out
            candidate.pop()
        if len(candidate) >= 2:
            trips.append(candidate)
    return trips


def _describe_event(event: _Event) -> str:
    n = len(event.records)
    gps = len(event.points())
    text = f"{n} dated photo(s), {event.start:%Y-%m-%d %H:%M} to {event.end:%Y-%m-%d %H:%M}"
    text += f"; starts because: {event.split_reason}"
    if gps:
        text += f"; {gps} with GPS"
    return text


_SOURCE_TEXT = {
    TimeSource.EXIF_ORIGINAL: "EXIF capture time",
    TimeSource.EXIF_DIGITIZED: "EXIF digitised time",
    TimeSource.EXIF_DATETIME: "EXIF file time",
    TimeSource.FILENAME: "camera file name",
    TimeSource.FILENAME_SCREENSHOT: "screenshot file name",
}


def _photo_reason(record: PhotoRecord, gap_hours: float, gap_km: float) -> str:
    source = _SOURCE_TEXT.get(record.time_source, record.time_source.value)
    where = " and place" if record.has_gps else ""
    return (
        f"Captured {record.captured_at:%Y-%m-%d %H:%M} ({source}); close in time{where} to "
        f"the other photos (under {gap_hours:g} h apart, under {gap_km:g} km)"
    )


def group_photos(
    records: Sequence[PhotoRecord],
    duplicate_sets: Sequence[DuplicateSet],
    settings: Settings,
) -> GroupingResult:
    """Group photos by time and place. Pure function: reads records, writes nothing."""
    ev, tr = settings.events, settings.trips
    result = GroupingResult()
    assignments = result.assignments

    screenshots: list[tuple[PhotoRecord, str]] = []
    dated: list[PhotoRecord] = []
    undated: list[PhotoRecord] = []
    for record in records:
        reason = screenshot_reason(record)
        if reason:
            screenshots.append((record, reason))
        elif record.captured_at is not None and record.time_confidence.value in ev.reliable_time:
            dated.append(record)
        else:
            undated.append(record)
    dated.sort(key=lambda r: (r.captured_at, r.rel_path))

    events = split_events(dated, ev.gap_hours, ev.gap_km)
    home = find_home(dated, tr.home_cell_km, tr.home_min_days)
    result.home = home
    trip_runs = _trips(events, home, tr.max_gap_hours, tr.home_radius_km)
    trip_of: dict[int, int] = {i: t for t, run in enumerate(trip_runs) for i in run}

    # Build trips and events in time order.
    trip_objs: dict[int, Trip] = {}
    for t, run in enumerate(trip_runs, start=1):
        first, last = events[run[0]], events[run[-1]]
        days = (last.end.date() - first.start.date()).days + 1
        trip_objs[t - 1] = Trip(
            id=f"T{t:02d}",
            folder=naming.trip_folder(first.start, t),
            event_ids=[],
            start=first.start,
            end=last.end,
            reason=f"{len(run)} events over {days} day(s), away from home "
            f"(more than {tr.home_radius_km:.0f} km), gaps under {tr.max_gap_hours:.0f} h",
        )

    groups: list[Group] = []
    small: dict[tuple[int, int], list[_Event]] = defaultdict(list)
    event_number = 0
    for index, event in enumerate(events):
        in_trip = index in trip_of
        if not in_trip and len(event.records) < ev.min_event_photos:
            small[(event.start.year, event.start.month)].append(event)
            continue
        event_number += 1
        folder = naming.event_folder(event.start, event.end, event_number)
        trip = trip_objs.get(trip_of[index]) if in_trip else None
        centre = event.centre
        group = Group(
            id="",
            kind=GroupKind.EVENT,
            folder=f"{trip.folder}/{folder}" if trip else folder,
            paths=[r.path for r in event.records],
            start=event.start,
            end=event.end,
            lat=centre[0] if centre else None,
            lon=centre[1] if centre else None,
            gps_count=len(event.points()),
            trip_id=trip.id if trip else None,
            reason=_describe_event(event),
        )
        groups.append(group)
        for r in event.records:
            assignments[r.path] = Assignment(
                r.path, "", _photo_reason(r, ev.gap_hours, ev.gap_km), r.time_confidence.score
            )

    for (year, month), month_events in sorted(small.items()):
        recs = [r for e in month_events for r in e.records]
        points = [p for e in month_events for p in e.points()]
        centre = centroid(points)
        group = Group(
            id="",
            kind=GroupKind.OTHER,
            folder=naming.other_folder(year, month),
            paths=[r.path for r in recs],
            start=recs[0].captured_at,
            end=recs[-1].captured_at,
            lat=centre[0] if centre else None,
            lon=centre[1] if centre else None,
            gps_count=len(points),
            reason=f"{len(month_events)} occasion(s) in {year}-{month:02d} with fewer than "
            f"{ev.min_event_photos} photos each",
        )
        groups.append(group)
        for r in recs:
            assignments[r.path] = Assignment(
                r.path, "", "Small occasion: fewer photos than an event needs",
                round(r.time_confidence.score * 0.8, 2),
            )  # fmt: skip

    groups.sort(key=lambda g: (g.start or datetime.max, g.folder))

    # Photos without a reliable time: follow a dated duplicate, else review.
    folder_of_path = {p: g for g in groups for p in g.paths}
    review: list[tuple[PhotoRecord, str]] = []
    set_of: dict[str, DuplicateSet] = {p: s for s in duplicate_sets for p in s.paths}
    for record in undated:
        dup = set_of.get(record.path)
        targets = Counter(
            id(folder_of_path[p]) for p in (dup.paths if dup else []) if p in folder_of_path
        )
        if targets:
            target_id = targets.most_common(1)[0][0]
            group = next(g for g in groups if id(g) == target_id)
            group.paths.append(record.path)
            folder_of_path[record.path] = group
            assignments[record.path] = Assignment(
                record.path, "", f"Duplicate ({dup.id}) of a dated photo in this group", 0.8
            )
        else:
            why = _NO_TIME_REASON.get(record.time_source, "time not reliable")
            review.append((record, f"No reliable capture time: {why}"))

    if screenshots:
        group = Group(
            id="", kind=GroupKind.SCREENSHOTS, folder=naming.SCREENSHOTS_FOLDER,
            paths=[r.path for r, _ in screenshots], reason="Screenshots",
        )  # fmt: skip
        groups.append(group)
        for r, why in screenshots:
            confidence = 0.9 if "name" in why or "folder" in why else 0.6
            assignments[r.path] = Assignment(r.path, "", f"Screenshot: {why}", confidence)
    if review:
        group = Group(
            id="", kind=GroupKind.REVIEW, folder=naming.REVIEW_FOLDER,
            paths=[r.path for r, _ in review],
            reason="Not enough evidence to place these photos",
        )  # fmt: skip
        groups.append(group)
        for r, why in review:
            assignments[r.path] = Assignment(r.path, "", why, 0.0)

    for number, group in enumerate(groups, start=1):
        group.id = f"G{number:03d}"
        for path in group.paths:
            assignments[path].group_id = group.id
        if group.trip_id:
            trip = next(t for t in trip_objs.values() if t.id == group.trip_id)
            trip.event_ids.append(group.id)
    result.groups = groups
    result.trips = list(trip_objs.values())
    return result
