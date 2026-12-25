"""Separate non-photos. Step 2 detects screenshots from metadata and file names only.

Documents, receipts and memes need image understanding and are added with the
zero-shot classifier in step 3.
"""

from __future__ import annotations

import re
from pathlib import Path

from photo_sorter.core.models import PhotoRecord, TimeSource

_SCREENSHOT_NAME = re.compile(r"screen[\s_-]?shot|screenshot|screen[\s_-]?capture|scrnshot", re.I)
_SCREEN_FORMATS = {"PNG", "WEBP"}
_TALL_SCREEN = 1.9  # phone screens are 19.5:9 to 20:9; camera photos are 4:3 or 16:9


def screenshot_reason(record: PhotoRecord) -> str | None:
    """Return why the file looks like a screenshot, or None if it does not."""
    name = Path(record.rel_path).name
    folder = str(Path(record.rel_path).parent)
    if record.time_source == TimeSource.FILENAME_SCREENSHOT or _SCREENSHOT_NAME.search(name):
        return "file name says screenshot"
    if _SCREENSHOT_NAME.search(folder):
        return "in a screenshots folder"
    if record.format in _SCREEN_FORMATS and not (record.camera_make or record.camera_model):
        long_side, short_side = max(record.width, record.height), min(record.width, record.height)
        if short_side and long_side / short_side >= _TALL_SCREEN:
            return "PNG/WEBP with a phone-screen shape and no camera data"
    return None
