"""Folder names. Step 2 uses dates and numbers; step 4 adds place and label.

Every name passes through ``safe_name`` so it is valid on Windows, macOS and Linux.
"""

from __future__ import annotations

import re
import unicodedata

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
