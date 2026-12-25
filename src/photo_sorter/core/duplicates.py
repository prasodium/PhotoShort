"""Find exact duplicates (SHA-256) and near-duplicates or bursts (perceptual hash).

Sets are connected components: two files join when they are byte-identical or when their
pHash differs by at most ``phash_max_distance`` bits. Flat images (low contrast, such as
blank documents) are matched only exactly, because their pHashes collide too easily.

From step 3 on, near-duplicate pairs can be confirmed with embedding similarity through
the ``confirm_pair`` hook; until then pHash alone decides.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

from photo_sorter.core.models import DuplicateKind, DuplicateMember, DuplicateSet, PhotoRecord

PairCheck = Callable[[PhotoRecord, PhotoRecord], bool]


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def near_pairs(
    hashes: Sequence[int], max_distance: int, block: int = 1024
) -> list[tuple[int, int, int]]:
    """All index pairs (i < j) whose 64-bit hashes differ by at most ``max_distance`` bits.

    Vectorised in blocks, so 3,000 photos take well under a second.
    """
    if len(hashes) < 2:
        return []
    values = np.array(hashes, dtype=np.uint64)
    pairs: list[tuple[int, int, int]] = []
    for start in range(0, len(values), block):
        rows = values[start : start + block]
        dist = np.bitwise_count(rows[:, None] ^ values[None, :])
        ii, jj = np.nonzero(dist <= max_distance)
        for i, j in zip(ii.tolist(), jj.tolist(), strict=True):
            gi = start + i
            if gi < j:
                pairs.append((gi, j, int(dist[i, j])))
    return pairs


_COPY_NAME = re.compile(r"(\(\d+\)|\bcopy\b|-WA\d+|whatsapp)", re.I)
_SECONDARY_FOLDERS = ("whatsapp", "download", "telegram", "sent", "received", "backup")


def copy_penalty(rel_path: str) -> int:
    """Higher for paths that look like a copy rather than the original file."""
    parts = Path(rel_path).parts
    folders = " ".join(parts[:-1]).lower()
    penalty = 1 if _COPY_NAME.search(parts[-1]) else 0
    penalty += sum(1 for word in _SECONDARY_FOLDERS if word in folders)
    return penalty


def _best_copy(members: list[PhotoRecord]) -> tuple[PhotoRecord, str]:
    """Pick the copy to suggest keeping, and explain the deciding criterion."""

    def key(r: PhotoRecord) -> tuple:
        return (
            r.pixels, r.sharpness, r.metadata_completeness, r.size,
            -copy_penalty(r.rel_path), -r.mtime_ns, -len(r.path),
        )  # fmt: skip

    ranked = sorted(members, key=key, reverse=True)
    best, runner_up = ranked[0], ranked[1]
    if best.pixels != runner_up.pixels:
        reason = f"highest resolution ({best.width}x{best.height})"
    elif best.sharpness != runner_up.sharpness:
        reason = f"same resolution, sharpest (score {best.sharpness:.0f})"
    elif best.metadata_completeness != runner_up.metadata_completeness:
        reason = "same resolution and sharpness, most complete metadata"
    elif best.size != runner_up.size:
        reason = "same image quality, largest file"
    elif copy_penalty(best.rel_path) != copy_penalty(runner_up.rel_path):
        reason = "identical copies: name and folder look like the original"
    else:
        reason = "identical copies: oldest file, shortest path"
    return best, reason


def find_duplicates(
    records: Sequence[PhotoRecord],
    *,
    max_distance: int = 6,
    min_contrast: float = 8.0,
    confirm_pair: PairCheck | None = None,
) -> list[DuplicateSet]:
    """Group matching photos into labelled sets. Selects nothing for deletion."""
    by_sha: dict[str, list[int]] = defaultdict(list)
    for index, record in enumerate(records):
        by_sha[record.sha256].append(index)

    # One representative per identical-content group, so exact copies are compared once.
    groups = list(by_sha.values())
    uf = _UnionFind(len(groups))
    hashable = [
        g for g, members in enumerate(groups)
        if records[members[0]].phash and records[members[0]].contrast >= min_contrast
    ]  # fmt: skip
    hashes = [int(records[groups[g][0]].phash, 16) for g in hashable]
    for a, b, _dist in near_pairs(hashes, max_distance):
        ga, gb = hashable[a], hashable[b]
        ra, rb = records[groups[ga][0]], records[groups[gb][0]]
        if confirm_pair is not None and not confirm_pair(ra, rb):
            continue
        uf.union(ga, gb)

    components: dict[int, list[int]] = defaultdict(list)
    for g in range(len(groups)):
        components[uf.find(g)].append(g)

    raw_sets: list[tuple[DuplicateKind, list[int], list[int]]] = []
    for group_ids in components.values():
        indices = [i for g in group_ids for i in groups[g]]
        if len(indices) < 2:
            continue
        kind = DuplicateKind.EXACT if len(group_ids) == 1 else DuplicateKind.SIMILAR
        raw_sets.append((kind, group_ids, indices))

    # Stable, readable order: exact sets first, then by first file path.
    raw_sets.sort(
        key=lambda s: (s[0] != DuplicateKind.EXACT, min(records[i].rel_path for i in s[2]))
    )

    result: list[DuplicateSet] = []
    for number, (kind, _group_ids, indices) in enumerate(raw_sets, start=1):
        set_id = f"DUP-{number:03d}"
        members_records = sorted((records[i] for i in indices), key=lambda r: r.rel_path)
        best, reason = _best_copy(members_records)
        best_hash = int(best.phash, 16) if best.phash else 0
        members = []
        for r in members_records:
            relation = DuplicateKind.EXACT if len(by_sha[r.sha256]) > 1 else DuplicateKind.SIMILAR
            members.append(DuplicateMember(r.path, relation, f"{set_id} {relation.value}"))
        max_dist = max(
            ((int(r.phash, 16) ^ best_hash).bit_count() for r in members_records if r.phash),
            default=0,
        )
        result.append(DuplicateSet(set_id, kind, members, best.path, reason, max_dist))
    return result


def label_by_path(sets: Sequence[DuplicateSet]) -> dict[str, str]:
    """Map each file in any set to its label, such as ``DUP-002 similar``."""
    return {m.path: m.label for s in sets for m in s.members}
