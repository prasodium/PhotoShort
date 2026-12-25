"""Read one image file: SHA-256, metadata, perceptual hash and sharpness in a single pass."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from photo_sorter.core import imaging, metadata
from photo_sorter.core.models import PhotoRecord


class UnreadableImageError(Exception):
    """The file has an image extension but cannot be decoded."""


def analyze_file(path: Path, root: Path, *, sharpness_side: int = 1024) -> PhotoRecord:
    """Analyse one image. Raises ``UnreadableImageError`` with a readable reason on failure.

    The file is read once into memory; the original is never modified.
    """
    try:
        stat = path.stat()
        data = path.read_bytes()
    except OSError as exc:
        raise UnreadableImageError(f"Cannot read file: {exc.strerror or exc}") from exc
    if not data:
        raise UnreadableImageError("File is empty (0 bytes)")

    record = PhotoRecord(
        path=str(path),
        rel_path=os.path.relpath(path, root),
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        sha256=hashlib.sha256(data).hexdigest(),
    )
    try:
        with imaging.open_bytes(data) as img:
            record.format = img.format or path.suffix.lstrip(".").upper()
            record.width, record.height = imaging.oriented_size(img)
            try:
                exif = img.getexif()
            except Exception:  # noqa: BLE001 - corrupt EXIF: keep the image, drop metadata
                exif = None
            small = imaging.decode_for_analysis(img)
    except Image.DecompressionBombError as exc:
        raise UnreadableImageError(f"Image too large to open safely: {exc}") from exc
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, EOFError) as exc:
        raise UnreadableImageError(f"Cannot decode image: {exc}") from exc

    time_info = metadata.best_time(exif, path.name, stat.st_mtime_ns)
    record.captured_at = time_info.value
    record.utc_offset = time_info.utc_offset
    record.time_source = time_info.source
    record.time_confidence = time_info.confidence

    gps = metadata.gps_from_exif(exif)
    record.gps_lat, record.gps_lon, record.gps_alt = gps.lat, gps.lon, gps.alt
    record.gps_source, record.gps_confidence = gps.source, gps.confidence
    record.camera_make, record.camera_model, record.software = metadata.camera_info(exif)

    hash_value, contrast = imaging.phash(small)
    record.phash = f"{hash_value:016x}"
    record.contrast = round(contrast, 2)
    record.sharpness = round(imaging.sharpness(small, sharpness_side), 2)
    return record
