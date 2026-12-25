"""Metadata report: a summary plus a per-file CSV or JSON table.

Reports describe the user's own photos (dates, GPS, file paths). They are written only
where the user chooses and are listed in ``.gitignore``; never commit them.
"""

from __future__ import annotations

import csv
import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from photo_sorter.core.duplicates import label_by_path
from photo_sorter.core.models import AnalysisResult, Confidence, DuplicateKind, TimeSource

CSV_COLUMNS = (
    "rel_path", "format", "width", "height", "size", "captured_at", "utc_offset",
    "time_source", "time_confidence", "gps_lat", "gps_lon", "gps_alt", "gps_confidence",
    "camera_make", "camera_model", "software", "sha256", "phash", "sharpness",
    "duplicate_label",
)  # fmt: skip


@dataclass
class MetadataSummary:
    images: int
    unreadable: int
    videos: int
    unsupported: int
    with_gps: int
    time_sources: dict[str, int] = field(default_factory=dict)
    time_confidence: dict[str, int] = field(default_factory=dict)
    exact_sets: int = 0
    exact_files: int = 0
    similar_sets: int = 0
    similar_files: int = 0
    reclaimable_bytes: int = 0  # bytes freed if only the suggested copy of exact sets is kept
    seconds: float = 0.0
    cache_hits: int = 0

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


def summarize(result: AnalysisResult) -> MetadataSummary:
    records = result.records
    by_path = result.record_by_path()
    sources = Counter(r.time_source.value for r in records)
    confidences = Counter(r.time_confidence.value for r in records)
    summary = MetadataSummary(
        images=len(records),
        unreadable=len(result.unreadable),
        videos=len(result.videos),
        unsupported=len(result.unsupported),
        with_gps=sum(r.has_gps for r in records),
        time_sources={s.value: sources.get(s.value, 0) for s in TimeSource},
        time_confidence={c.value: confidences.get(c.value, 0) for c in Confidence},
        seconds=round(result.seconds, 2),
        cache_hits=result.cache_hits,
    )
    for dup in result.duplicate_sets:
        if dup.kind == DuplicateKind.EXACT:
            summary.exact_sets += 1
            summary.exact_files += len(dup.members)
            summary.reclaimable_bytes += sum(
                by_path[p].size for p in dup.paths if p != dup.suggested_best and p in by_path
            )
        else:
            summary.similar_sets += 1
            summary.similar_files += len(dup.members)
    return summary


def _rows(result: AnalysisResult) -> list[dict[str, Any]]:
    labels = label_by_path(result.duplicate_sets)
    rows = []
    for r in result.records:
        data = r.to_dict()
        data["duplicate_label"] = labels.get(r.path, "")
        rows.append({k: data.get(k, "") for k in CSV_COLUMNS})
    return rows


def write_csv(result: AnalysisResult, path: Path | str) -> None:
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(_rows(result))


def write_json(result: AnalysisResult, path: Path | str) -> None:
    payload = {
        "root": result.root,
        "summary": summarize(result).to_dict(),
        "files": _rows(result),
        "unreadable": [p.__dict__ for p in result.unreadable],
        "videos": [p.__dict__ for p in result.videos],
        "unsupported": [p.__dict__ for p in result.unsupported],
        "duplicate_sets": [
            {
                "id": s.id,
                "kind": s.kind.value,
                "suggested_best": s.suggested_best,
                "suggestion_reason": s.suggestion_reason,
                "max_phash_distance": s.max_distance,
                "members": [
                    {"path": m.path, "relation": m.relation.value, "label": m.label}
                    for m in s.members
                ],
            }
            for s in result.duplicate_sets
        ],
    }
    Path(path).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def format_bytes(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"  # pragma: no cover
