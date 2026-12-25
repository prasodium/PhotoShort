"""Walk a folder and sort files into images, videos and everything else."""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

IMAGE_EXTENSIONS = frozenset(
    {
        ".jpg", ".jpeg", ".jpe", ".jfif",
        ".png",
        ".heic", ".heif", ".hif",
        ".webp",
        ".avif",
        ".tif", ".tiff",
        ".bmp",
        ".gif",
    }
)  # fmt: skip

VIDEO_EXTENSIONS = frozenset(
    {
        ".mp4", ".m4v", ".mov", ".avi", ".mkv", ".webm", ".3gp", ".3g2",
        ".mts", ".m2ts", ".wmv", ".flv", ".mpg", ".mpeg", ".hevc",
    }
)  # fmt: skip

# Recognised so they are reported clearly instead of as "unknown".
RAW_EXTENSIONS = frozenset(
    {".dng", ".cr2", ".cr3", ".nef", ".arw", ".orf", ".rw2", ".raf", ".srw", ".pef"}
)

# Files that are never photos and not worth reporting.
_IGNORED_NAMES = frozenset({"thumbs.db", "desktop.ini", ".ds_store"})


@dataclass
class ScanResult:
    root: Path
    images: list[Path] = field(default_factory=list)
    videos: list[Path] = field(default_factory=list)
    raw: list[Path] = field(default_factory=list)
    other: list[Path] = field(default_factory=list)
    skipped_hidden: int = 0
    errors: list[tuple[Path, str]] = field(default_factory=list)


def _is_hidden(name: str) -> bool:
    # "._IMG.jpg" files are macOS resource forks on non-Apple disks, not photos.
    return name.startswith(".")


def _walk(
    root: Path, follow_symlinks: bool, result: ScanResult, skip_hidden: bool
) -> Iterator[Path]:
    def on_error(exc: OSError) -> None:
        log.warning("Cannot read folder %s: %s", exc.filename, exc.strerror)
        result.errors.append((Path(exc.filename or root), exc.strerror or str(exc)))

    for dirpath, dirnames, filenames in os.walk(
        root, onerror=on_error, followlinks=follow_symlinks
    ):
        if skip_hidden:
            kept = [d for d in dirnames if not _is_hidden(d)]
            result.skipped_hidden += len(dirnames) - len(kept)
            dirnames[:] = kept
        dirnames.sort()
        for name in sorted(filenames):
            if name.lower() in _IGNORED_NAMES:
                continue
            if skip_hidden and _is_hidden(name):
                result.skipped_hidden += 1
                continue
            path = Path(dirpath, name)
            if not follow_symlinks and path.is_symlink():
                continue
            yield path


def scan_folder(
    root: Path | str,
    *,
    skip_hidden: bool = True,
    follow_symlinks: bool = False,
    exclude: Path | str | None = None,
) -> ScanResult:
    """List every file under ``root`` by kind. Reads names only, never file contents.

    ``exclude`` is a folder to leave out, such as an output folder placed inside the input.
    """
    root = Path(root).resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"Not a folder: {root}")
    excluded = Path(exclude).resolve() if exclude else None
    result = ScanResult(root=root)
    for path in _walk(root, follow_symlinks, result, skip_hidden):
        if excluded and path.resolve().is_relative_to(excluded):
            continue
        ext = path.suffix.lower()
        if ext in IMAGE_EXTENSIONS:
            result.images.append(path)
        elif ext in VIDEO_EXTENSIONS:
            result.videos.append(path)
        elif ext in RAW_EXTENSIONS:
            result.raw.append(path)
        else:
            result.other.append(path)
    log.info(
        "Scanned %s: %d images, %d videos, %d raw, %d other, %d hidden skipped",
        root, len(result.images), len(result.videos), len(result.raw), len(result.other),
        result.skipped_hidden,
    )  # fmt: skip
    return result
