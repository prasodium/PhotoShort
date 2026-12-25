"""Safe export: plan (dry run), copy, write a manifest, and undo.

Safety rules enforced here:

* Originals are only read. Export copies; it never moves, renames or modifies a source.
* A destination file is created with exclusive mode (``open(..., "xb")``), so an existing
  file is never overwritten, even if one appears between planning and copying.
  Name clashes get " (2)", " (3)" and so on, compared case-insensitively.
* Copies keep the original bytes (so EXIF is untouched) and timestamps (``copystat``).
  Each copy's SHA-256 is checked against the scan; a mismatch removes the copy.
* The output folder may not be the input folder or nested inside it (or the reverse).
* The manifest lists every input file (copied or not, with reason and confidence) and
  every file and folder the export created. It is saved during the copy, so undo works
  even after a cancel or crash. Undo removes only files the app created and that are
  unchanged, and only folders the app created that are empty.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import os
import shutil
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from photo_sorter import APP_NAME, __version__
from photo_sorter.config.settings import ExportSettings
from photo_sorter.core.models import AnalysisResult, DuplicateKind, GroupingResult

log = logging.getLogger(__name__)

MANIFEST_JSON = "photo_sorter_manifest.json"
MANIFEST_CSV = "photo_sorter_manifest.csv"
MANIFEST_VERSION = 1
_CHUNK = 1024 * 1024
_SAVE_EVERY = 50  # files between manifest saves during a copy
_MTIME_SLACK_NS = 2_000_000_000  # FAT/exFAT store modified times in 2-second steps

ProgressCallback = Callable[[int, int, str], None]


class ExportError(ValueError):
    """The export cannot be planned or run safely."""


@dataclass
class ManifestEntry:
    source: str
    rel_source: str
    status: str  # planned, copied, failed, skipped_duplicate, unreadable, video, unsupported
    dest: str | None = None  # relative to the output root, "/"-separated
    group_id: str = ""
    folder: str = ""
    reason: str = ""
    confidence: float = 0.0
    size: int = 0
    sha256: str = ""
    mtime_ns: int = 0


@dataclass
class ExportPlan:
    input_root: str
    output_root: str
    entries: list[ManifestEntry]
    previous_dirs: list[str] = field(default_factory=list)  # created by an earlier run

    @property
    def to_copy(self) -> list[ManifestEntry]:
        return [e for e in self.entries if e.status == "planned"]

    @property
    def already_copied(self) -> list[ManifestEntry]:
        return [e for e in self.entries if e.status == "copied"]

    @property
    def total_bytes(self) -> int:
        return sum(e.size for e in self.to_copy)

    def folders(self) -> dict[str, int]:
        """Destination folder → number of files that will be in it."""
        counts: dict[str, int] = {}
        for e in self.entries:
            if e.dest and e.status in ("planned", "copied"):
                folder = str(PurePosixPath(e.dest).parent)
                counts[folder] = counts.get(folder, 0) + 1
        return dict(sorted(counts.items()))


@dataclass
class ExportReport:
    copied: int = 0
    reused: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)
    bytes_copied: int = 0
    seconds: float = 0.0
    cancelled: bool = False
    manifest_path: str = ""


# --- planning -----------------------------------------------------------------------------


def validate_output(input_root: Path | str, output_root: Path | str) -> Path:
    """Return the resolved output folder, or raise if it overlaps the input folder."""
    src = Path(input_root).resolve()
    out = Path(output_root).resolve()
    if out == src:
        raise ExportError("The output folder must be different from the photo folder.")
    if out.is_relative_to(src):
        raise ExportError("The output folder cannot be inside the photo folder.")
    if src.is_relative_to(out):
        raise ExportError("The photo folder cannot be inside the output folder.")
    if out.exists() and not out.is_dir():
        raise ExportError(f"{out} exists and is not a folder.")
    return out


def _key(name: str) -> str:
    """Comparison key for names on case-insensitive or Unicode-normalising file systems."""
    return unicodedata.normalize("NFC", name).casefold()


def _free_name(folder_key: str, name: str, taken: dict[str, set[str]]) -> str:
    stem, suffix = os.path.splitext(name)
    used = taken.setdefault(folder_key, set())
    candidate, n = name, 1
    while _key(candidate) in used:
        n += 1
        candidate = f"{stem} ({n}){suffix}"
    used.add(_key(candidate))
    return candidate


def read_manifest(output_root: Path | str) -> dict[str, Any] | None:
    path = Path(output_root) / MANIFEST_JSON
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ExportError(f"Cannot read the existing manifest {path}: {exc}") from exc


def plan_export(
    analysis: AnalysisResult,
    grouping: GroupingResult,
    output_root: Path | str,
    settings: ExportSettings,
) -> ExportPlan:
    """Decide where every file goes. Reads the disk to avoid name clashes; writes nothing."""
    out = validate_output(analysis.root, output_root)
    records = analysis.record_by_path()

    # Resume: files an earlier run already copied (still present, same size) are reused.
    previous = read_manifest(out) if out.exists() else None
    if previous and Path(previous.get("input_root", "")).resolve() != Path(analysis.root).resolve():
        raise ExportError(
            "This output folder holds an export of a different photo folder. Choose another."
        )
    reused: dict[str, str] = {}
    previous_dirs: list[str] = []
    if previous:
        previous_dirs = list(previous.get("created_dirs", []))
        for entry in previous.get("files", []):
            dest = entry.get("dest")
            if entry.get("status") == "copied" and dest and entry.get("source") in records:
                target = out / dest
                if target.is_file() and target.stat().st_size == records[entry["source"]].size:
                    reused[entry["source"]] = dest

    # Which exact copies to leave out: keep one file per identical content.
    skip_reason: dict[str, str] = {}
    if settings.skip_extra_exact_copies:
        for dup in analysis.duplicate_sets:
            by_sha: dict[str, list[str]] = {}
            for member in dup.members:
                if member.relation == DuplicateKind.EXACT and member.path in records:
                    by_sha.setdefault(records[member.path].sha256, []).append(member.path)
            for paths in by_sha.values():
                keep = dup.suggested_best if dup.suggested_best in paths else paths[0]
                keep = next((p for p in paths if p in reused), keep)
                for path in paths:
                    if path != keep:
                        skip_reason[path] = (
                            f"Exact duplicate of {records[keep].rel_path} ({dup.id}); "
                            "one copy exported"
                        )

    taken: dict[str, set[str]] = {}
    for dest in reused.values():
        folder, name = str(PurePosixPath(dest).parent), PurePosixPath(dest).name
        taken.setdefault(_key(folder), set()).add(_key(name))

    entries: list[ManifestEntry] = []
    group_by_id = {g.id: g for g in grouping.groups}
    ordered = sorted(
        records.values(),
        key=lambda r: (group_by_id[grouping.assignments[r.path].group_id].folder, r.rel_path),
    )
    for record in ordered:
        assignment = grouping.assignments[record.path]
        group = group_by_id[assignment.group_id]
        entry = ManifestEntry(
            source=record.path, rel_source=record.rel_path, status="planned",
            group_id=group.id, folder=group.folder, reason=assignment.reason,
            confidence=assignment.confidence, size=record.size, sha256=record.sha256,
            mtime_ns=record.mtime_ns,
        )  # fmt: skip
        if record.path in skip_reason:
            entry.status, entry.reason = "skipped_duplicate", skip_reason[record.path]
        elif record.path in reused:
            entry.status, entry.dest = "copied", reused[record.path]
        else:
            folder_key = _key(group.folder)
            if folder_key not in taken:
                existing = out / group.folder
                taken[folder_key] = (
                    {_key(n) for n in os.listdir(existing)} if existing.is_dir() else set()
                )
            name = _free_name(folder_key, Path(record.path).name, taken)
            entry.dest = f"{group.folder}/{name}"
        entries.append(entry)

    for kind, problems in (
        ("unreadable", analysis.unreadable),
        ("video", analysis.videos),
        ("unsupported", analysis.unsupported),
    ):
        for p in problems:
            entries.append(ManifestEntry(p.path, p.rel_path, kind, reason=p.reason))
    return ExportPlan(str(analysis.root), str(out), entries, previous_dirs)


# --- copying ------------------------------------------------------------------------------


def _ensure_dir(path: Path, root: Path, created: list[str]) -> None:
    """mkdir -p, recording each folder this call creates (relative to root)."""
    missing = []
    current = path
    while not current.exists():
        missing.append(current)
        current = current.parent
    for folder in reversed(missing):
        folder.mkdir()
        created.append(folder.relative_to(root).as_posix() if folder != root else ".")


def _copy_one(src: Path, dst: Path, expected_sha: str, verify: bool) -> Path:
    """Copy to ``dst`` without ever overwriting. Returns the path actually written."""
    stem, suffix = dst.stem, dst.suffix
    n = 1
    while True:
        try:
            handle = open(dst, "xb")  # noqa: SIM115 - closed below; "x" never overwrites
            break
        except FileExistsError:  # appeared after planning: pick the next free name
            n += 1
            dst = dst.with_name(f"{stem} ({n}){suffix}")
    try:
        digest = hashlib.sha256()
        with handle, open(src, "rb") as source:
            while chunk := source.read(_CHUNK):
                digest.update(chunk)
                handle.write(chunk)
        if verify and expected_sha and digest.hexdigest() != expected_sha:
            raise ExportError("the original changed since the scan; scan again")
        shutil.copystat(src, dst)
    except BaseException:
        dst.unlink(missing_ok=True)  # remove only the file this call created
        raise
    return dst


def _write_manifest(plan: ExportPlan, created_dirs: list[str], grouping: GroupingResult) -> Path:
    out = Path(plan.output_root)
    payload = {
        "app": APP_NAME,
        "app_version": __version__,
        "manifest_version": MANIFEST_VERSION,
        "written": datetime.now().isoformat(timespec="seconds"),
        "input_root": plan.input_root,
        "output_root": plan.output_root,
        "created_dirs": sorted(set(plan.previous_dirs) | set(created_dirs)),
        "groups": [
            {
                "id": g.id,
                "kind": g.kind.value,
                "folder": g.folder,
                "count": len(g.paths),
                "start": g.start.isoformat() if g.start else None,
                "end": g.end.isoformat() if g.end else None,
                "lat": g.lat,
                "lon": g.lon,
                "trip_id": g.trip_id,
                "reason": g.reason,
            }
            for g in grouping.groups
        ],
        "trips": [
            {"id": t.id, "folder": t.folder, "events": t.event_ids, "reason": t.reason}
            for t in grouping.trips
        ],
        "files": [asdict(e) for e in plan.entries],
    }
    path = out / MANIFEST_JSON
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)  # the manifest is the app's own file, so replacing it is safe
    with open(out / MANIFEST_CSV, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["source", "status", "dest", "group", "folder", "reason", "confidence"])
        for e in plan.entries:
            writer.writerow(
                [e.rel_source, e.status, e.dest or "", e.group_id, e.folder, e.reason, e.confidence]
            )
    return path


def execute_export(
    plan: ExportPlan,
    grouping: GroupingResult,
    *,
    verify: bool = True,
    progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> ExportReport:
    """Copy the planned files. Safe to cancel; running the same plan again resumes."""
    started = time.perf_counter()
    report = ExportReport()
    progress = progress or (lambda done, total, message: None)
    cancel = cancel or threading.Event()
    out = Path(plan.output_root)
    created_dirs: list[str] = []
    root_existed = out.exists()
    out.mkdir(parents=True, exist_ok=True)
    if not root_existed:
        created_dirs.append(".")  # undo may remove the root once it is empty
    todo = plan.to_copy
    report.reused = len(plan.already_copied)
    try:
        for index, entry in enumerate(todo, start=1):
            if cancel.is_set():
                report.cancelled = True
                break
            assert entry.dest is not None
            dst = out / entry.dest
            try:
                _ensure_dir(dst.parent, out, created_dirs)
                written = _copy_one(Path(entry.source), dst, entry.sha256, verify)
                entry.dest = written.relative_to(out).as_posix()
                entry.status = "copied"
                report.copied += 1
                report.bytes_copied += entry.size
            except Exception as exc:  # noqa: BLE001 - recorded per file; the export continues
                entry.status = "failed"
                entry.reason = f"Not copied: {exc}"
                report.failed.append((entry.source, str(exc)))
                log.warning("Copy failed for %s: %s", entry.source, exc)
            if index % _SAVE_EVERY == 0:
                _write_manifest(plan, created_dirs, grouping)
            progress(index, len(todo), f"Copying {index} of {len(todo)}")
    finally:
        report.manifest_path = str(_write_manifest(plan, created_dirs, grouping))
    report.seconds = time.perf_counter() - started
    return report


# --- undo ---------------------------------------------------------------------------------


@dataclass
class UndoPlan:
    output_root: str
    files: list[str]  # relative paths of unchanged copies to remove
    changed: list[str]  # copies edited since export: kept
    missing: int
    total_bytes: int


@dataclass
class UndoReport:
    removed: int = 0
    kept: list[tuple[str, str]] = field(default_factory=list)
    removed_dirs: int = 0


def _inside(root: Path, rel: str) -> Path:
    path = (root / rel).resolve()
    if not path.is_relative_to(root):
        raise ExportError(f"Manifest entry points outside the output folder: {rel}")
    return path


def plan_undo(output_root: Path | str) -> UndoPlan:
    root = Path(output_root).resolve()
    manifest = read_manifest(root)
    if manifest is None:
        raise ExportError(f"No {MANIFEST_JSON} in {root}: nothing to undo.")
    files, changed, missing, total = [], [], 0, 0
    for entry in manifest.get("files", []):
        if entry.get("status") != "copied" or not entry.get("dest"):
            continue
        path = _inside(root, entry["dest"])
        if not path.is_file():
            missing += 1
            continue
        stat = path.stat()
        mtime_moved = abs(stat.st_mtime_ns - int(entry.get("mtime_ns") or 0)) > _MTIME_SLACK_NS
        if stat.st_size != entry.get("size") or mtime_moved:
            changed.append(entry["dest"])
        else:
            files.append(entry["dest"])
            total += stat.st_size
    return UndoPlan(str(root), files, changed, missing, total)


def execute_undo(plan: UndoPlan, *, confirmed: bool) -> UndoReport:
    """Remove the export's unchanged copies, then its empty folders, then the manifest."""
    if not confirmed:
        raise ExportError("Undo needs the user's confirmation")
    root = Path(plan.output_root)
    manifest = read_manifest(root) or {}
    report = UndoReport()
    for rel in plan.files:
        try:
            _inside(root, rel).unlink()
            report.removed += 1
        except OSError as exc:
            report.kept.append((rel, str(exc)))
    report.kept += [(rel, "changed after export") for rel in plan.changed]
    kept = {rel for rel, _ in report.kept}
    if kept:  # keep tracking what is left, so a later undo can finish the job
        manifest["files"] = [e for e in manifest.get("files", []) if e.get("dest") in kept]
        tmp = root / (MANIFEST_JSON + ".tmp")
        tmp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, root / MANIFEST_JSON)
        (root / MANIFEST_CSV).unlink(missing_ok=True)
    else:
        for name in (MANIFEST_JSON, MANIFEST_CSV):
            (root / name).unlink(missing_ok=True)
    dirs = sorted(manifest.get("created_dirs", []), key=lambda d: d.count("/"), reverse=True)
    for rel in dirs:
        if rel == ".":
            continue
        try:
            _inside(root, rel).rmdir()  # only succeeds when empty
            report.removed_dirs += 1
        except OSError:
            pass
    if "." in dirs:
        try:
            root.rmdir()
            report.removed_dirs += 1
        except OSError:
            pass
    return report
