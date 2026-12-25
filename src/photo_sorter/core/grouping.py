"""Grouping: place and time first, then visual similarity of the scene.

Stages (visual stages run only when ``features`` are given, from step 3 on):

1. Non-photos leave first: screenshots (name, folder, screen shape) and, with features,
   documents, receipts and memes from zero-shot classification.
2. Photos with a reliable capture time are split into events: a new event after a gap of
   ``gap_hours`` or a move of more than ``gap_km``.
3. Visual split: inside an event, a scene change (similarity of neighbouring windows below
   ``split_similarity``) after a break of ``split_min_gap_minutes`` starts a new event,
   unless GPS shows the same spot.
4. Visual merge: neighbouring events less than ``merge_event_max_gap_hours`` apart that
   look alike (``merge_event_similarity``) and are not far apart by GPS become one event.
5. Trips: neighbouring events chain into a trip when they are away from home (GPS) or,
   with features, look alike (``trip_similarity``) and are not at home. A trip is one
   top-level folder with its events as subfolders.
6. Events too small to stand alone (outside trips) go to a monthly "Other" folder.
7. Photos without a reliable time follow a dated duplicate. With features, they join an
   event only when visual similarity is high and clearly better than the runner-up (the
   time and GPS terms are dropped, so the bar is higher). The rest are clustered by the
   combined distance with HDBSCAN; HDBSCAN noise goes to ``_Review``.
8. Folder names from place (offline GPS lookup) and label (zero-shot): see ``naming``.

Times are local wall-clock times, because most photos carry no time zone.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import pairwise

import numpy as np

from photo_sorter.config import Settings
from photo_sorter.core import naming
from photo_sorter.core.geo import centroid, grid_cell, haversine_km
from photo_sorter.core.models import (
    Assignment,
    DuplicateSet,
    Group,
    GroupingResult,
    GroupKind,
    LabelSpace,
    PhotoRecord,
    TimeSource,
    Trip,
    VisualFeatures,
)
from photo_sorter.core.nonphoto import screenshot_reason

_NO_TIME_REASON = {
    TimeSource.FILENAME_WHATSAPP: "only a WhatsApp file-name date (often the sending date)",
    TimeSource.FILENAME_GENERIC: "only a date found in the file name",
    TimeSource.FILE_MTIME: "only the file's modified time (often the copy date)",
    TimeSource.NONE: "no date at all",
}
_SOURCE_TEXT = {
    TimeSource.EXIF_ORIGINAL: "EXIF capture time",
    TimeSource.EXIF_DIGITIZED: "EXIF digitised time",
    TimeSource.EXIF_DATETIME: "EXIF file time",
    TimeSource.FILENAME: "camera file name",
    TimeSource.FILENAME_SCREENSHOT: "screenshot file name",
}
_NONPHOTO_KIND = {
    "document": (GroupKind.DOCUMENTS, naming.DOCUMENTS_FOLDER, "Documents"),
    "receipt": (GroupKind.RECEIPTS, naming.RECEIPTS_FOLDER, "Receipts"),
    "meme": (GroupKind.MEMES, naming.MEMES_FOLDER, "Memes and forwarded images"),
    "screenshot": (GroupKind.SCREENSHOTS, naming.SCREENSHOTS_FOLDER, "Screenshots"),
}
_CAMERA_PHOTO_NONPHOTO_PROB = 0.95  # a real camera photo leaves its event only when this sure

Features = Mapping[str, VisualFeatures]


# --- helpers ------------------------------------------------------------------------------


def _hours(delta: timedelta) -> float:
    return delta.total_seconds() / 3600


def _unit_mean(vectors: Sequence[np.ndarray]) -> np.ndarray | None:
    if not vectors:
        return None
    mean = np.mean(np.stack(vectors), axis=0)
    norm = float(np.linalg.norm(mean))
    return mean / norm if norm > 0 else None


@dataclass
class _Event:
    records: list[PhotoRecord] = field(default_factory=list)
    split_reason: str = "first photo"
    notes: list[str] = field(default_factory=list)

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

    def look(self, features: Features | None) -> np.ndarray | None:
        if not features:
            return None
        return _unit_mean([features[r.path].scene for r in self.records if r.path in features])


def combined_distance(
    a: PhotoRecord,
    b: PhotoRecord,
    cosine: float | None,
    settings: Settings,
) -> tuple[float, bool]:
    """d = wv*(1-cos) + wt*(1-exp(-hours/T)) + wg*(1-exp(-km/D)), with missing terms dropped.

    Returns (distance, visual_only). A term is dropped when either photo lacks it or its
    time is not reliable; the remaining weights are rescaled to sum to one.
    """
    g = settings.grouping
    reliable = settings.events.reliable_time
    terms: list[tuple[float, float]] = []
    if cosine is not None:
        terms.append((g.w_visual, 1 - cosine))
    if (
        a.captured_at and b.captured_at
        and a.time_confidence.value in reliable and b.time_confidence.value in reliable
    ):  # fmt: skip
        hours = abs(_hours(a.captured_at - b.captured_at))
        terms.append((g.w_time, 1 - math.exp(-hours / g.time_scale_hours)))
    if a.has_gps and b.has_gps:
        km = haversine_km(a.gps_lat, a.gps_lon, b.gps_lat, b.gps_lon)  # type: ignore[arg-type]
        terms.append((g.w_gps, 1 - math.exp(-km / g.distance_scale_km)))
    total = sum(w for w, _ in terms)
    if total == 0:
        return 1.0, True
    distance = sum(w * v for w, v in terms) / total
    return distance, len(terms) == 1 and cosine is not None


# --- time and GPS -------------------------------------------------------------------------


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


# --- visual refinement of events ----------------------------------------------------------


def _cos(a: np.ndarray | None, b: np.ndarray | None) -> float | None:
    if a is None or b is None:
        return None
    return float(np.dot(a, b))


def event_similarity(
    a: _Event, b: _Event, features: Features | None, settings: Settings
) -> float | None:
    """Scene similarity of two events; optionally blended with clothing similarity.

    Clothing (people-only embeddings) gets a low weight, ``w_clothing``: it helps link
    photos of the same occasion, but the same outfit in two places must not merge them.
    """
    sim = _cos(a.look(features), b.look(features))
    if sim is None or not features or not settings.visual.clothing_signal:
        return sim

    def clothes(event: _Event) -> np.ndarray | None:
        vecs = [features[r.path].clothing for r in event.records
                if r.path in features and features[r.path].clothing is not None]  # fmt: skip
        return _unit_mean(vecs)

    cloth = _cos(clothes(a), clothes(b))
    if cloth is None:
        return sim
    w = settings.grouping.w_clothing
    return (1 - w) * sim + w * cloth


def split_by_scene(events: list[_Event], features: Features, settings: Settings) -> list[_Event]:
    """Split events where the scene changes after a break (see module docstring)."""
    g = settings.grouping
    out: list[_Event] = []
    for event in events:
        recs = event.records
        if len(recs) < 4:
            out.append(event)
            continue
        vecs = [features[r.path].scene if r.path in features else None for r in recs]
        cuts: list[tuple[int, float, float]] = []
        last_cut = 0
        for k in range(2, len(recs) - 1):
            if k - last_cut < 2:
                continue
            minutes = _hours(recs[k].captured_at - recs[k - 1].captured_at) * 60  # type: ignore[operator]
            if minutes < g.split_min_gap_minutes:
                continue
            left = _unit_mean([v for v in vecs[max(last_cut, k - 3) : k] if v is not None])
            right = _unit_mean([v for v in vecs[k : k + 3] if v is not None])
            sim = _cos(left, right)
            if sim is None or sim >= g.split_similarity:
                continue
            before = [p for p in (recs[i] for i in range(last_cut, k)) if p.has_gps]
            after = [p for p in recs[k : k + 3] if p.has_gps]
            if before and after:
                km = haversine_km(
                    before[-1].gps_lat,
                    before[-1].gps_lon,  # type: ignore[arg-type]
                    after[0].gps_lat,
                    after[0].gps_lon,
                )  # type: ignore[arg-type]
                if km < 1.0:
                    continue  # same spot by GPS: indoor/outdoor change, not a new occasion
            cuts.append((k, sim, minutes))
            last_cut = k
        if not cuts:
            out.append(event)
            continue
        bounds = [0] + [c[0] for c in cuts] + [len(recs)]
        for i in range(len(bounds) - 1):
            part = _Event(recs[bounds[i] : bounds[i + 1]], event.split_reason, list(event.notes))
            if i > 0:
                _, sim, minutes = cuts[i - 1]
                part.split_reason = (
                    f"scene changed (similarity {sim:.2f}) after a {minutes:.0f} min break"
                )
            out.append(part)
    return out


def merge_similar_neighbours(
    events: list[_Event], features: Features, settings: Settings
) -> list[_Event]:
    """Join neighbouring events that look alike, are close in time and not far apart."""
    g, ev = settings.grouping, settings.events
    if not events:
        return events
    out = [events[0]]
    for event in events[1:]:
        prev = out[-1]
        gap = _hours(event.start - prev.end)
        sim = event_similarity(prev, event, features, settings)
        far = False
        if prev.centre and event.centre:
            far = haversine_km(*prev.centre, *event.centre) > ev.gap_km
        if (
            gap <= g.merge_event_max_gap_hours
            and sim is not None
            and sim >= g.merge_event_similarity
            and not far
        ):
            prev.records.extend(event.records)
            prev.notes.append(
                f"joined with the photos {gap:.1f} h later: same scene (similarity {sim:.2f})"
            )
        else:
            out.append(event)
    return out


def _trip_links(
    events: list[_Event],
    home: tuple[float, float] | None,
    features: Features | None,
    settings: Settings,
) -> list[str | None]:
    """For each neighbour pair (i, i+1), the reason they belong to one trip, or None."""
    tr, g = settings.trips, settings.grouping

    def away(event: _Event) -> bool | None:
        if home is None or event.centre is None:
            return None
        return haversine_km(*home, *event.centre) > tr.home_radius_km

    links: list[str | None] = []
    for a, b in pairwise(events):
        gap = _hours(b.start - a.end)
        reason = None
        if gap <= tr.max_gap_hours and away(a) is not False and away(b) is not False:
            if away(a) and away(b):
                reason = f"both away from home, {gap:.0f} h apart"
            elif features:
                sim = event_similarity(a, b, features, settings)
                if sim is not None and sim >= g.trip_similarity:
                    reason = f"similar scenes (similarity {sim:.2f}), {gap:.0f} h apart"
            if reason is None and (away(a) or away(b)) and home is not None:
                # an event without GPS between away events belongs to the trip
                reason = f"between photos away from home, {gap:.0f} h apart"
        links.append(reason)
    return links


def _trip_runs(events: list[_Event], links: list[str | None]) -> list[list[int]]:
    """Chains of linked events. Events without GPS at either end of a chain, joined only
    because they sit next to an away event, are left out: nothing shows they were on the trip.
    """
    runs: list[list[int]] = []
    run = [0] if events else []
    for i, link in enumerate(links):
        if link:
            run.append(i + 1)
        else:
            runs.append(run)
            run = [i + 1]
    if run:
        runs.append(run)

    def weak(event_index: int, link_index: int) -> bool:
        link = links[link_index] or ""
        return events[event_index].centre is None and link.startswith("between")

    trips = []
    for chain in runs:
        while len(chain) >= 2 and weak(chain[-1], chain[-2]):
            chain.pop()
        while len(chain) >= 2 and weak(chain[0], chain[0]):
            chain.pop(0)
        if len(chain) >= 2:
            trips.append(chain)
    return trips


# --- main entry ---------------------------------------------------------------------------


def _photo_reason(record: PhotoRecord, settings: Settings) -> str:
    ev = settings.events
    source = _SOURCE_TEXT.get(record.time_source, record.time_source.value)
    where = " and place" if record.has_gps else ""
    return (
        f"Captured {record.captured_at:%Y-%m-%d %H:%M} ({source}); close in time{where} to "
        f"the other photos (under {ev.gap_hours:g} h apart, under {ev.gap_km:g} km)"
    )


def _describe_event(event: _Event) -> str:
    n, gps = len(event.records), len(event.points())
    text = f"{n} dated photo(s), {event.start:%Y-%m-%d %H:%M} to {event.end:%Y-%m-%d %H:%M}"
    text += f"; starts because: {event.split_reason}"
    if gps:
        text += f"; {gps} with GPS"
    for note in event.notes:
        text += f"; {note}"
    return text


def _nonphoto(
    record: PhotoRecord, features: Features | None, settings: Settings
) -> tuple[str, str] | None:
    reason = screenshot_reason(record)
    if reason:
        return "screenshot", reason
    if not features or record.path not in features:
        return None
    feat = features[record.path]
    if feat.nonphoto == "photo" or feat.nonphoto_prob < settings.visual.nonphoto_min_prob:
        return None
    camera = bool(record.camera_make or record.camera_model)
    if camera and feat.nonphoto_prob < _CAMERA_PHOTO_NONPHOTO_PROB:
        return None  # a camera shot of a plaque or menu stays with its trip
    return feat.nonphoto, f"looks like a {feat.nonphoto} (confidence {feat.nonphoto_prob:.2f})"


def group_photos(
    records: Sequence[PhotoRecord],
    duplicate_sets: Sequence[DuplicateSet],
    settings: Settings,
    features: Features | None = None,
    labels: LabelSpace | None = None,
) -> GroupingResult:
    """Group and name photos. Pure function: reads records and features, writes nothing.

    ``labels`` (from the visual stage) gives folder labels; without it names carry only
    date and place.
    """
    ev, tr = settings.events, settings.trips
    result = GroupingResult()
    assignments = result.assignments

    nonphotos: dict[str, list[tuple[PhotoRecord, str]]] = defaultdict(list)
    dated: list[PhotoRecord] = []
    undated: list[PhotoRecord] = []
    for record in records:
        np_kind = _nonphoto(record, features, settings)
        if np_kind:
            nonphotos[np_kind[0]].append((record, np_kind[1]))
        elif record.captured_at is not None and record.time_confidence.value in ev.reliable_time:
            dated.append(record)
        else:
            undated.append(record)
    dated.sort(key=lambda r: (r.captured_at, r.rel_path))

    events = split_events(dated, ev.gap_hours, ev.gap_km)
    if features:
        events = split_by_scene(events, features, settings)
        events = merge_similar_neighbours(events, features, settings)
    home = find_home(dated, tr.home_cell_km, tr.home_min_days)
    result.home = home
    links = _trip_links(events, home, features, settings)
    trip_runs = _trip_runs(events, links)
    trip_of = {i: t for t, run in enumerate(trip_runs) for i in run}

    trips: dict[int, Trip] = {}
    for t, run in enumerate(trip_runs):
        first, last = events[run[0]], events[run[-1]]
        days = (last.end.date() - first.start.date()).days + 1
        why = sorted({links[i].split(",")[0] for i in run[:-1] if links[i]})
        trips[t] = Trip(
            id=f"T{t + 1:02d}", folder=naming.trip_folder(first.start, t + 1), event_ids=[],
            start=first.start, end=last.end,
            reason=f"{len(run)} events over {days} day(s), linked because: " + "; ".join(why),
        )  # fmt: skip

    groups: list[Group] = []
    small: dict[tuple[int, int], list[_Event]] = defaultdict(list)
    number = 0
    for index, event in enumerate(events):
        trip = trips.get(trip_of[index]) if index in trip_of else None
        if trip is None and len(event.records) < ev.min_event_photos:
            small[(event.start.year, event.start.month)].append(event)
            continue
        number += 1
        folder = naming.event_folder(event.start, event.end, number)
        centre = event.centre
        group = Group(
            id="", kind=GroupKind.EVENT, folder=f"{trip.folder}/{folder}" if trip else folder,
            paths=[r.path for r in event.records], start=event.start, end=event.end,
            lat=centre[0] if centre else None, lon=centre[1] if centre else None,
            gps_count=len(event.points()), trip_id=trip.id if trip else None,
            reason=_describe_event(event),
        )  # fmt: skip
        groups.append(group)
        for r in event.records:
            assignments[r.path] = Assignment(
                r.path, "", _photo_reason(r, settings), r.time_confidence.score
            )

    for (year, month), month_events in sorted(small.items()):
        recs = [r for e in month_events for r in e.records]
        points = [p for e in month_events for p in e.points()]
        centre = centroid(points)
        group = Group(
            id="", kind=GroupKind.OTHER, folder=naming.other_folder(year, month),
            paths=[r.path for r in recs], start=recs[0].captured_at, end=recs[-1].captured_at,
            lat=centre[0] if centre else None, lon=centre[1] if centre else None,
            gps_count=len(points),
            reason=f"{len(month_events)} occasion(s) in {year}-{month:02d} with fewer than "
            f"{ev.min_event_photos} photos each",
        )  # fmt: skip
        groups.append(group)
        for r in recs:
            assignments[r.path] = Assignment(
                r.path, "", "Small occasion: fewer photos than an event needs",
                round(r.time_confidence.score * 0.8, 2),
            )  # fmt: skip
    groups.sort(key=lambda grp: (grp.start or datetime.max, grp.folder))

    # Undated photos: 1) follow a dated duplicate, 2) attach visually, 3) cluster, 4) review.
    group_of: dict[str, Group] = {p: grp for grp in groups for p in grp.paths}
    set_of = {p: s for s in duplicate_sets for p in s.paths}
    remaining: list[PhotoRecord] = []
    for record in undated:
        dup = set_of.get(record.path)
        targets = Counter(id(group_of[p]) for p in (dup.paths if dup else []) if p in group_of)
        if dup and targets:
            target = next(grp for grp in groups if id(grp) == targets.most_common(1)[0][0])
            target.paths.append(record.path)
            group_of[record.path] = target
            assignments[record.path] = Assignment(
                record.path, "", f"Duplicate ({dup.id}) of a dated photo in this group", 0.8
            )
        else:
            remaining.append(record)

    if features and remaining:
        remaining = _attach_visually(remaining, groups, group_of, features, assignments, settings)
        remaining = _cluster_undated(remaining, groups, features, assignments, settings)

    review = []
    for record in remaining:
        why = _NO_TIME_REASON.get(record.time_source, "time not reliable")
        extra = "; no close visual match" if features else ""
        review.append((record, f"No reliable capture time: {why}{extra}"))

    for kind_name in ("screenshot", "document", "receipt", "meme"):
        items = nonphotos.get(kind_name)
        if not items:
            continue
        kind, folder, title = _NONPHOTO_KIND[kind_name]
        groups.append(
            Group(id="", kind=kind, folder=folder, paths=[r.path for r, _ in items], reason=title)
        )
        for r, why in items:
            confidence = (
                features[r.path].nonphoto_prob
                if features and r.path in features and kind_name != "screenshot"
                else (0.9 if "name" in why or "folder" in why else 0.6)
            )
            assignments[r.path] = Assignment(r.path, "", f"{title}: {why}", round(confidence, 2))
    if review:
        groups.append(Group(
            id="", kind=GroupKind.REVIEW, folder=naming.REVIEW_FOLDER,
            paths=[r.path for r, _ in review], reason="Not enough evidence to place these photos",
        ))  # fmt: skip
        for r, why in review:
            assignments[r.path] = Assignment(r.path, "", why, 0.0)

    for n, group in enumerate(groups, start=1):
        group.id = f"G{n:03d}"
        for path in group.paths:
            assignments[path].group_id = group.id
        if group.trip_id:
            next(t for t in trips.values() if t.id == group.trip_id).event_ids.append(group.id)
    result.groups = groups
    result.trips = list(trips.values())
    naming.name_groups(result, records, settings, features, labels)
    return result


def _attach_visually(
    remaining: list[PhotoRecord],
    groups: list[Group],
    group_of: dict[str, Group],
    features: Features,
    assignments: dict[str, Assignment],
    settings: Settings,
) -> list[PhotoRecord]:
    """Attach undated photos to the event they most resemble, when clearly so."""
    g = settings.grouping
    candidates = [grp for grp in groups if grp.kind in (GroupKind.EVENT, GroupKind.OTHER)]
    if not candidates:
        return remaining
    members = [
        np.stack([features[p].scene for p in grp.paths if p in features]) for grp in candidates
    ]
    left = []
    for record in remaining:
        if record.path not in features:
            left.append(record)
            continue
        vec = features[record.path].scene
        scores = []
        for mat in members:
            sims = np.sort(mat @ vec)[::-1]
            scores.append(float(sims[: min(3, len(sims))].mean()))  # mean of 3 nearest
        order = np.argsort(scores)[::-1]
        best = scores[order[0]]
        second = scores[order[1]] if len(order) > 1 else -1.0
        # time and GPS terms are dropped here, so visual similarity alone must be high
        if best >= g.attach_similarity and best - second >= g.attach_margin:
            target = candidates[order[0]]
            target.paths.append(record.path)
            group_of[record.path] = target
            assignments[record.path] = Assignment(
                record.path, "",
                f"No reliable time; looks like this group's photos (similarity {best:.2f}, "
                f"next best group {second:.2f})",
                round(min(0.9, 0.5 + (best - g.attach_similarity) * 2 + (best - second)), 2),
            )  # fmt: skip
        else:
            left.append(record)
    return left


def _cluster_undated(
    remaining: list[PhotoRecord],
    groups: list[Group],
    features: Features,
    assignments: dict[str, Assignment],
    settings: Settings,
) -> list[PhotoRecord]:
    """HDBSCAN on the combined distance of the photos still unplaced. Noise is returned."""
    from sklearn.cluster import HDBSCAN

    g = settings.grouping
    recs = [r for r in remaining if r.path in features]
    if len(recs) < g.cluster_min_size:
        return remaining
    n = len(recs)
    vecs = np.stack([features[r.path].scene for r in recs])
    sims = np.clip(vecs @ vecs.T, -1.0, 1.0)
    dist = np.zeros((n, n))
    for i in range(n):
        for j in range(i + 1, n):
            d, visual_only = combined_distance(recs[i], recs[j], float(sims[i, j]), settings)
            if visual_only and sims[i, j] < g.attach_similarity - 0.1:
                d = 1.0  # visual-only links must be strong to count (spec: higher bar)
            dist[i, j] = dist[j, i] = d
    labels = HDBSCAN(
        min_cluster_size=g.cluster_min_size, metric="precomputed", allow_single_cluster=True
    ).fit_predict(dist)
    clusters: dict[int, list[int]] = defaultdict(list)
    for i, label in enumerate(labels):
        if label >= 0:
            clusters[label].append(i)
    placed: set[str] = set()
    for number, (_label, idx) in enumerate(sorted(clusters.items(), key=lambda kv: -len(kv[1])), 1):
        paths = [recs[i].path for i in idx]
        sub = sims[np.ix_(idx, idx)]
        mean_sim = float((sub.sum() - len(idx)) / max(1, len(idx) * (len(idx) - 1)))
        if mean_sim < g.cluster_min_similarity:
            continue  # a loose cluster is worse than review: leave these unplaced
        groups.append(Group(
            id="", kind=GroupKind.VISUAL, folder=naming.visual_folder(number), paths=paths,
            reason=f"{len(paths)} undated photos that look alike (mean similarity {mean_sim:.2f}); "
            "grouped by appearance with HDBSCAN",
        ))  # fmt: skip
        for i in idx:
            assignments[recs[i].path] = Assignment(
                recs[i].path, "", f"No reliable time; looks like the other photos here "
                f"(cluster mean similarity {mean_sim:.2f})", round(min(0.8, mean_sim), 2),
            )  # fmt: skip
        placed.update(paths)
    return [r for r in remaining if r.path not in placed]
