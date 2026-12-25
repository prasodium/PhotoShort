"""Compare a grouping with hand labels: ARI, NMI, pairwise precision and recall, review share.

Photos in ``_Review`` count as singletons (each its own group), so sending a photo to
review never earns credit for being "together" with anything; the review share is reported
separately so that caution and accuracy can be weighed against each other.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from photo_sorter.config import Settings
from photo_sorter.core.models import (
    Assignment,
    Group,
    GroupingResult,
    GroupKind,
    PhotoRecord,
    VisualFeatures,
)


@dataclass
class Scores:
    method: str
    n: int
    ari: float
    nmi: float
    pair_precision: float
    pair_recall: float
    review_share: float

    @property
    def pair_f1(self) -> float:
        p, r = self.pair_precision, self.pair_recall
        return 2 * p * r / (p + r) if p + r else 0.0

    def row(self) -> str:
        return (
            f"| {self.method} | {self.n} | {self.ari:.3f} | {self.nmi:.3f} | "
            f"{self.pair_precision:.3f} | {self.pair_recall:.3f} | {self.pair_f1:.3f} | "
            f"{self.review_share:.1%} |"
        )


TABLE_HEADER = (
    "| Method | Photos | ARI | NMI | Pair precision | Pair recall | Pair F1 | To _Review |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- |"
)


def predicted_labels(grouping: GroupingResult, paths: Sequence[str]) -> list[str]:
    review = {g.id for g in grouping.groups if g.kind == GroupKind.REVIEW}
    out = []
    for path in paths:
        gid = grouping.assignments[path].group_id
        out.append(f"review:{path}" if gid in review else gid)
    return out


def score(method: str, truth: Sequence[str], predicted: Sequence[str]) -> Scores:
    from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score

    t = np.asarray(truth)
    p = np.asarray(predicted)
    same_t = t[:, None] == t[None, :]
    same_p = p[:, None] == p[None, :]
    upper = np.triu(np.ones_like(same_t, dtype=bool), k=1)
    tp = int((same_t & same_p & upper).sum())
    pred_pairs = int((same_p & upper).sum())
    true_pairs = int((same_t & upper).sum())
    review = sum(str(x).startswith("review:") for x in predicted)
    return Scores(
        method=method,
        n=len(t),
        ari=float(adjusted_rand_score(t, p)),
        nmi=float(normalized_mutual_info_score(t, p)),
        pair_precision=tp / pred_pairs if pred_pairs else 1.0,
        pair_recall=tp / true_pairs if true_pairs else 1.0,
        review_share=review / len(t) if len(t) else 0.0,
    )


def visual_only_grouping(
    records: Sequence[PhotoRecord], features: Mapping[str, VisualFeatures], settings: Settings
) -> GroupingResult:
    """Baseline that ignores time and GPS: HDBSCAN on 1 - cosine similarity of all photos."""
    from sklearn.cluster import HDBSCAN

    recs = [r for r in records if r.path in features]
    vecs = np.stack([features[r.path].scene for r in recs])
    dist = np.clip(1 - vecs @ vecs.T, 0, 2)
    labels = HDBSCAN(
        min_cluster_size=max(2, settings.grouping.cluster_min_size // 2), metric="precomputed"
    ).fit_predict(dist)
    result = GroupingResult()
    by_label: dict[int, list[str]] = {}
    for record, label in zip(recs, labels, strict=True):
        by_label.setdefault(int(label), []).append(record.path)
    for label, paths in sorted(by_label.items()):
        kind = GroupKind.REVIEW if label < 0 else GroupKind.VISUAL
        group = Group(id=f"V{label + 1:03d}", kind=kind, folder=f"visual_{label}", paths=paths)
        result.groups.append(group)
        for path in paths:
            result.assignments[path] = Assignment(path, group.id, "visual only", 0.5)
    return result


# --- hand labels, tuning split and parameter search (step 6) ---------------------------------


@dataclass(frozen=True)
class Truth:
    """One hand-labelled photo. ``label`` and ``place`` are optional columns."""

    event: str
    label: str = ""
    place: str = ""


def read_truth(csv_path: Path, root: Path) -> dict[str, Truth]:
    """Read ``path,event[,label][,place]``; paths are relative to ``root``. Rows without an
    event are skipped (an unfinished labelling template)."""
    import csv

    out: dict[str, Truth] = {}
    with open(csv_path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            event = (row.get("event") or "").strip()
            if not event:
                continue
            path = str((root / row["path"]).resolve())
            out[path] = Truth(
                event, (row.get("label") or "").strip(), (row.get("place") or "").strip()
            )
    return out


def split_by_event(
    truth: Mapping[str, Truth], tune_share: float = 0.5, seed: int = 0
) -> tuple[list[str], list[str]]:
    """Split photos into tuning and test sets by whole events, so no event is in both."""
    events = sorted({t.event for t in truth.values()})
    rng = np.random.default_rng(seed)
    rng.shuffle(events)
    n_tune = max(1, round(len(events) * tune_share)) if len(events) > 1 else len(events)
    tune_events = set(events[:n_tune])
    tune = sorted(p for p, t in truth.items() if t.event in tune_events)
    test = sorted(p for p, t in truth.items() if t.event not in tune_events)
    return tune, test


# The thresholds that matter most, from the step 2 and 3 experiments. Small on purpose:
# 81 combinations, so a few hundred labelled photos cannot overfit dozens of knobs.
TUNING_GRID: dict[str, tuple[float, ...]] = {
    "events.gap_hours": (3.0, 6.0, 12.0),
    "grouping.split_similarity": (0.45, 0.55, 0.65),
    "grouping.merge_event_similarity": (0.75, 0.80, 0.85),
    "grouping.attach_similarity": (0.65, 0.70, 0.75),
}


def with_params(settings: Settings, params: Mapping[str, float]) -> Settings:
    """Return ``settings`` with ``section.key`` values replaced."""
    from dataclasses import replace

    changes: dict[str, dict[str, float]] = {}
    for dotted, value in params.items():
        section, key = dotted.split(".")
        changes.setdefault(section, {})[key] = value
    return replace(
        settings,
        **{s: replace(getattr(settings, s), **kv) for s, kv in changes.items()},
    )


@dataclass
class TuneResult:
    params: dict[str, float]
    tune_scores: Scores
    tried: int

    def toml(self) -> str:
        sections: dict[str, list[str]] = {}
        for dotted, value in self.params.items():
            section, key = dotted.split(".")
            sections.setdefault(section, []).append(f"{key} = {value:g}")
        return "\n\n".join(f"[{s}]\n" + "\n".join(lines) for s, lines in sections.items())


def tune(
    records: Sequence[PhotoRecord],
    duplicate_sets: Sequence[Any],
    features: Mapping[str, VisualFeatures] | None,
    truth: Mapping[str, Truth],
    tune_paths: Sequence[str],
    settings: Settings,
    grid: Mapping[str, Sequence[float]] = TUNING_GRID,
) -> TuneResult:
    """Grid search on the tuning photos only; best ARI, ties broken by less review."""
    from itertools import product

    from photo_sorter.core.grouping import group_photos

    if not features:
        grid = {k: v for k, v in grid.items() if k.startswith("events.")}
    quick = with_params(settings, {})
    from dataclasses import replace

    quick = replace(quick, naming=replace(quick.naming, places=False, labels=False))
    keys = list(grid)
    labels = [truth[p].event for p in tune_paths]
    best: tuple[tuple[float, float], dict[str, float], Scores] | None = None
    tried = 0
    for values in product(*(grid[k] for k in keys)):
        params = dict(zip(keys, values, strict=True))
        result = group_photos(records, duplicate_sets, with_params(quick, params), features)
        scores = score("tune", labels, predicted_labels(result, tune_paths))
        tried += 1
        key = (scores.ari, -scores.review_share)
        if best is None or key > best[0]:
            best = (key, params, scores)
    assert best is not None
    return TuneResult(best[1], best[2], tried)


@dataclass
class NameScores:
    label_accuracy: float | None  # share of labelled photos whose folder label matches
    label_n: int
    place_accuracy: float | None
    place_n: int


def name_scores(
    grouping: GroupingResult, truth: Mapping[str, Truth], paths: Sequence[str]
) -> NameScores:
    """Folder label and place against the optional ``label`` and ``place`` columns.

    A photo counts only when its group has a name part of that kind or the truth says
    there is one; photos in ``_Review`` count as wrong (they get no name).
    """
    groups = {g.id: g for g in grouping.groups}
    trips = {t.id: t for t in grouping.trips}

    def norm(text: str | None) -> str:
        return (text or "").replace("-", " ").replace("_", " ").casefold().strip()

    label_hits = label_n = place_hits = place_n = 0
    for path in paths:
        t = truth[path]
        group = groups[grouping.assignments[path].group_id]
        places = {norm(group.place)}
        if group.trip_id and group.trip_id in trips:
            places.add(norm(trips[group.trip_id].place))
        if t.label:
            label_n += 1
            label_hits += norm(group.label) == norm(t.label)
        if t.place:
            place_n += 1
            place_hits += norm(t.place) in places
    return NameScores(
        label_hits / label_n if label_n else None, label_n,
        place_hits / place_n if place_n else None, place_n,
    )  # fmt: skip


def sample_for_labelling(
    records: Sequence[PhotoRecord], count: int = 250, seed: int = 0
) -> list[PhotoRecord]:
    """Pick photos to hand-label: whole runs of neighbours spread over the timeline.

    Labelling single random photos would leave almost no pairs from the same event, so the
    sample takes short runs of consecutive photos (by time) from evenly spaced points, plus
    a share of undated photos in proportion to how common they are.
    """
    dated = sorted((r for r in records if r.captured_at), key=lambda r: (r.captured_at, r.path))
    undated = [r for r in records if not r.captured_at]
    if len(records) <= count:
        return list(records)
    rng = np.random.default_rng(seed)
    n_undated = round(count * len(undated) / len(records))
    run = 8
    n_runs = max(1, (count - n_undated) // run)
    picked: list[PhotoRecord] = []
    if dated:
        starts = np.linspace(0, max(0, len(dated) - run), n_runs).astype(int)
        seen: set[str] = set()
        for start in starts:
            for r in dated[start : start + run]:
                if r.path not in seen:
                    seen.add(r.path)
                    picked.append(r)
    want_dated = count - min(n_undated, len(undated))
    if len(picked) < want_dated:  # runs overlapped: top up with evenly spaced others
        rest = [r for r in dated if r.path not in {p.path for p in picked}]
        need = min(want_dated - len(picked), len(rest))
        if need:
            picked.extend(rest[i] for i in np.linspace(0, len(rest) - 1, need).astype(int))
    if undated and n_undated:
        idx = rng.choice(len(undated), size=min(n_undated, len(undated)), replace=False)
        picked.extend(undated[i] for i in sorted(idx))
    return picked[:count]
