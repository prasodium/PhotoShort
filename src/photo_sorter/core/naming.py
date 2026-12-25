"""Folder names: ``YYYY-MM_Place_Label``.

Grouping first gives each group a numbered placeholder name (``event_folder`` and so on);
``name_groups`` then replaces it with place and label:

* Place comes from the GPS of the group's own photos, looked up offline in the bundled
  GeoNames gazetteer (``places``). Photos without GPS share their group's place. A group
  with no GPS gets no place: it is left out of the name, never guessed.
* Label comes from zero-shot classification of the group's mean embedding against the
  editable ``labels.txt``. "Other" when no label is clearly ahead.

Top-level folders use the month (``2025-03_Kathmandu_Temple``); events inside a trip use
the day (``2025-03_Nepal_Trek/2025-03-14_Kathmandu_Temple``). Names that clash among
siblings get ``-2``, ``-3`` (compared case-insensitively, as Windows and macOS do).
Every name passes through ``safe_name`` so it is valid on Windows, macOS and Linux.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from photo_sorter.config import Settings
    from photo_sorter.core.models import (
        Group,
        GroupingResult,
        LabelSpace,
        PhotoRecord,
        VisualFeatures,
    )

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}  # fmt: skip
MAX_NAME = 120

REVIEW_FOLDER = "_Review"
SCREENSHOTS_FOLDER = "_Screenshots"
DOCUMENTS_FOLDER = "_Documents"
RECEIPTS_FOLDER = "_Receipts"
MEMES_FOLDER = "_Memes"


def safe_name(name: str, fallback: str = "Untitled") -> str:
    """Make a single path component safe on every major file system."""
    name = unicodedata.normalize("NFC", name)
    name = _INVALID.sub("_", name)
    name = re.sub(r"\s+", " ", name).strip().rstrip(". ")
    if not name:
        name = fallback
    if name.split(".")[0].upper() in _RESERVED:
        name = f"_{name}"
    return name[:MAX_NAME].rstrip(". ") or fallback


def event_folder(start, end, number: int) -> str:
    """``2025-03-14_Event-007`` or ``2025-03-14_to_03-16_Event-007`` for multi-day events."""
    if end is not None and end.date() != start.date():
        span = f"{start:%Y-%m-%d}_to_{end:%m-%d}"
    else:
        span = f"{start:%Y-%m-%d}"
    return safe_name(f"{span}_Event-{number:03d}")


def trip_folder(start, number: int) -> str:
    return safe_name(f"{start:%Y-%m}_Trip-{number:02d}")


def other_folder(year: int, month: int) -> str:
    return safe_name(f"{year:04d}-{month:02d}_Other")


def visual_folder(number: int) -> str:
    """Undated photos grouped by appearance."""
    return safe_name(f"Undated_Similar-{number:02d}")


# --- step 4: place and label ---------------------------------------------------------------

OTHER_LABEL = "Other"
MISC_LABEL = "Misc"  # the monthly folder of occasions too small to stand alone
TRIP_LABEL = "Trip"  # a trip whose events have different labels
TRIP_LABEL_SHARE = 0.6  # share of a trip's photos whose event label becomes the trip label
NO_NAME = "Photos"  # neither place nor label known
MAX_PLACE = 40


def name_part(text: str) -> str:
    """One field of a folder name: words joined by hyphens, lowercase words capitalised.

    ``"college event"`` gives ``College-Event``; ``"IIT Delhi"`` keeps its capitals. The
    underscore is reserved for separating the fields.
    """
    text = unicodedata.normalize("NFC", text)
    words = re.split(r"[\s_\-/\\]+", text)
    cleaned = []
    for word in words:
        word = "".join(ch for ch in word if ch.isalnum() or ch in "'.&")
        word = word.strip(".'&")
        if word:
            cleaned.append(word[:1].upper() + word[1:] if word.islower() else word)
    return "-".join(cleaned)


def compose(prefix: str, place: str | None, label: str | None) -> str:
    """``prefix_Place_Label`` with missing parts left out, or ``prefix_Photos``."""
    parts = [prefix]
    if place:
        parts.append(name_part(place)[:MAX_PLACE].rstrip("-"))
    if label:
        parts.append(name_part(label))
    if len(parts) == 1:
        parts.append(NO_NAME)
    return safe_name("_".join(p for p in parts if p))


def unique(name: str, taken: set[str]) -> str:
    """``name``, or ``name-2``, ``name-3``... if a sibling already has it (case-insensitive)."""
    candidate, n = name, 1
    while candidate.casefold() in taken:
        n += 1
        candidate = f"{name}-{n}"
    taken.add(candidate.casefold())
    return candidate


def choose_label(
    paths: Sequence[str],
    features: Mapping[str, VisualFeatures] | None,
    labels: LabelSpace | None,
    min_prob: float,
    min_margin: float,
) -> tuple[str | None, str]:
    """Zero-shot label for a group from the mean of its photos' raw embeddings."""
    if labels is None or not features:
        return None, "no label (visual similarity is off)"
    vecs = [features[p].raw for p in paths if p in features]
    if not vecs:
        return None, "no label (no photo has visual features)"
    mean = np.mean(np.stack(vecs), axis=0)
    mean = mean / (np.linalg.norm(mean) or 1.0)
    logits = labels.vectors @ mean * labels.scale
    probs = np.exp(logits - logits.max())
    probs /= probs.sum()
    order = np.argsort(probs)[::-1]
    best, prob = labels.names[order[0]], float(probs[order[0]])
    second = (labels.names[order[1]], float(probs[order[1]])) if len(order) > 1 else ("", 0.0)
    detail = f"{best} {prob:.2f}" + (f", next {second[0]} {second[1]:.2f}" if second[0] else "")
    if prob >= min_prob and prob - second[1] >= min_margin:
        return best, f"label {detail}"
    return OTHER_LABEL, f"label Other (no clear match: {detail})"


def _trip_label(members: Sequence[Group]) -> tuple[str | None, str]:
    """The label of the trip's events when most of its photos share it, else "Trip".

    A mean embedding of a whole trip is pulled toward whatever was photographed most, so
    the trip is labelled by its events instead.
    """
    counts: dict[str, int] = defaultdict(int)
    for group in members:
        if group.label:
            counts[group.label] += len(group.paths)
    if not counts:
        return None, "no label (visual similarity is off)"
    total = sum(len(g.paths) for g in members)
    label, count = max(counts.items(), key=lambda kv: kv[1])
    if label != OTHER_LABEL and count / total >= TRIP_LABEL_SHARE:
        return label, f"label {label} (events with {count} of {total} photos)"
    return TRIP_LABEL, f"label Trip (events differ: {', '.join(sorted(counts))})"


def name_groups(
    result: GroupingResult,
    records: Sequence[PhotoRecord],
    settings: Settings,
    features: Mapping[str, VisualFeatures] | None = None,
    labels: LabelSpace | None = None,
) -> None:
    """Replace the placeholder folder names of ``result`` with place and label, in place."""
    from photo_sorter.core.models import GroupKind
    from photo_sorter.core.places import common_place, gazetteer

    cfg = settings.naming
    by_path = {r.path: r for r in records}
    place_of: dict[str, object] = {}
    if cfg.places:
        with_gps = [r for r in records if r.has_gps]
        if with_gps:
            found = gazetteer().lookup_many(
                [(r.gps_lat, r.gps_lon) for r in with_gps],
                town_radius_km=cfg.town_radius_km,
                region_radius_km=cfg.region_radius_km,
            )
            place_of = {r.path: p for r, p in zip(with_gps, found, strict=True)}

    def place_for(paths: Sequence[str]) -> tuple[str | None, str]:
        if not cfg.places:
            return None, "places off"
        gps = [place_of[p] for p in paths if p in place_of]
        if not gps:
            return None, "no place (no photo here has GPS)"
        found = common_place(gps)  # type: ignore[arg-type]
        if found.name is None:
            return None, f"no place ({found.reason})"
        return found.name, f"place {found.name} ({found.reason})"

    def label_for(paths: Sequence[str]) -> tuple[str | None, str]:
        if not cfg.labels:
            return None, "labels off"
        return choose_label(paths, features, labels, cfg.label_min_prob, cfg.label_min_margin)

    trip_groups: dict[str, list[Group]] = defaultdict(list)
    for group in result.groups:
        if group.trip_id:
            trip_groups[group.trip_id].append(group)

    top_taken: set[str] = set()
    fixed = {
        GroupKind.SCREENSHOTS, GroupKind.DOCUMENTS, GroupKind.RECEIPTS,
        GroupKind.MEMES, GroupKind.REVIEW,
    }  # fmt: skip
    for group in result.groups:
        if group.kind in fixed:
            top_taken.add(group.folder.casefold())

    for trip in sorted(result.trips, key=lambda t: t.start):
        members = trip_groups.get(trip.id, [])
        paths = [p for g in members for p in g.paths]
        for group in members:
            group.place, place_why = place_for(group.paths)
            group.label, label_why = label_for(group.paths)
            group.name_reason = f"{place_why}; {label_why}"
        trip.place, place_why = place_for(paths)
        trip.label, label_why = _trip_label(members)
        trip.name_reason = f"{place_why}; {label_why}"
        trip.folder = unique(compose(f"{trip.start:%Y-%m}", trip.place, trip.label), top_taken)
        sub_taken: set[str] = set()
        for group in sorted(members, key=lambda g: (g.start, g.folder)):
            name = compose(f"{group.start:%Y-%m-%d}", group.place, group.label)
            group.folder = f"{trip.folder}/{unique(name, sub_taken)}"

    undated = 0
    for group in result.groups:
        if group.trip_id or group.kind in fixed:
            continue
        group.place, place_why = place_for(group.paths)
        if group.kind == GroupKind.OTHER:
            group.label, label_why = MISC_LABEL, "several small occasions in this month"
        else:
            group.label, label_why = label_for(group.paths)
        group.name_reason = f"{place_why}; {label_why}"
        if group.kind == GroupKind.VISUAL:
            undated += 1
            prefix = "Undated"
            if not group.place and not group.label:
                group.label = f"Similar-{undated:02d}"
        else:
            start = group.start or min(by_path[p].captured_at for p in group.paths)
            prefix = f"{start:%Y-%m}"
        group.folder = unique(compose(prefix, group.place, group.label), top_taken)
