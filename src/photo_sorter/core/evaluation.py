"""Compare a grouping with hand labels: ARI, NMI, pairwise precision and recall, review share.

Photos in ``_Review`` count as singletons (each its own group), so sending a photo to
review never earns credit for being "together" with anything; the review share is reported
separately so that caution and accuracy can be weighed against each other.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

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
