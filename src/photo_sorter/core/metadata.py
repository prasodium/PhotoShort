"""Capture time and GPS, each recorded with its source and a confidence level.

Order of preference for time:
1. EXIF DateTimeOriginal (high), DateTimeDigitized (high), IFD0 DateTime (medium:
   editors rewrite it).
2. A date in the file name. Camera-style names and screenshots are medium; WhatsApp
   names are low because they usually carry the sending date; a bare date is low.
3. The file's modified time (very low: it is often the copy or download time).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from photo_sorter.core.models import Confidence, GpsSource, TimeSource

# EXIF tag numbers (Pillow exposes them by number).
EXIF_IFD = 0x8769
GPS_IFD = 0x8825
TAG_MAKE = 0x010F
TAG_MODEL = 0x0110
TAG_SOFTWARE = 0x0131
TAG_DATETIME = 0x0132
TAG_DATETIME_ORIGINAL = 0x9003
TAG_DATETIME_DIGITIZED = 0x9004
TAG_OFFSET_TIME = 0x9010
TAG_OFFSET_TIME_ORIGINAL = 0x9011
TAG_OFFSET_TIME_DIGITIZED = 0x9012
GPS_LAT_REF, GPS_LAT, GPS_LON_REF, GPS_LON, GPS_ALT_REF, GPS_ALT = 1, 2, 3, 4, 5, 6

MIN_YEAR = 1990  # earlier "dates" are almost always unset camera clocks


@dataclass(frozen=True)
class TimeInfo:
    value: datetime | None
    source: TimeSource
    confidence: Confidence
    utc_offset: str | None = None


@dataclass(frozen=True)
class GpsInfo:
    lat: float | None
    lon: float | None
    alt: float | None
    source: GpsSource
    confidence: Confidence


NO_TIME = TimeInfo(None, TimeSource.NONE, Confidence.NONE)
NO_GPS = GpsInfo(None, None, None, GpsSource.NONE, Confidence.NONE)


def is_plausible(value: datetime, now: datetime | None = None) -> bool:
    """Reject dates before 1990 (unset camera clocks such as 1970) and dates in the future."""
    now = now or datetime.now()
    return value.year >= MIN_YEAR and value <= now + timedelta(days=1)


def _clean_text(value: Any) -> str:
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    return str(value).replace("\x00", "").strip() if value is not None else ""


def parse_exif_datetime(value: Any) -> datetime | None:
    """Parse "YYYY:MM:DD HH:MM:SS" (and common variants). Returns None if invalid."""
    text = _clean_text(value)
    if not text or text.startswith("0000"):
        return None
    text = text[:19]
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return parsed if is_plausible(parsed) else None
    return None


_OFFSET_RE = re.compile(r"^[+-]\d{2}:\d{2}$")


def _offset(value: Any) -> str | None:
    text = _clean_text(value)
    return text if _OFFSET_RE.match(text) else None


def time_from_exif(exif: Any) -> TimeInfo:
    """Read the capture time from a Pillow ``Image.Exif`` object (or any mapping)."""
    if not exif:
        return NO_TIME
    sub = _get_ifd(exif, EXIF_IFD)
    candidates = (
        (sub.get(TAG_DATETIME_ORIGINAL), sub.get(TAG_OFFSET_TIME_ORIGINAL),
         TimeSource.EXIF_ORIGINAL, Confidence.HIGH),
        (sub.get(TAG_DATETIME_DIGITIZED), sub.get(TAG_OFFSET_TIME_DIGITIZED),
         TimeSource.EXIF_DIGITIZED, Confidence.HIGH),
        (exif.get(TAG_DATETIME), sub.get(TAG_OFFSET_TIME),
         TimeSource.EXIF_DATETIME, Confidence.MEDIUM),
    )  # fmt: skip
    for raw, raw_offset, source, confidence in candidates:
        parsed = parse_exif_datetime(raw)
        if parsed is not None:
            return TimeInfo(parsed, source, confidence, _offset(raw_offset))
    return NO_TIME


# --- File names -------------------------------------------------------------------------

_D = r"(?P<y>(?:19|20)\d{2})"
_FILENAME_PATTERNS: tuple[tuple[re.Pattern[str], TimeSource, Confidence], ...] = (
    # WhatsApp: IMG-20250314-WA0007.jpg (date only, usually the sending date)
    (re.compile(_D + r"(?P<m>\d{2})(?P<d>\d{2})-WA\d+", re.I),
     TimeSource.FILENAME_WHATSAPP, Confidence.LOW),
    # WhatsApp desktop export: "WhatsApp Image 2025-03-14 at 10.15.00"
    (re.compile(r"WhatsApp Image " + _D + r"-(?P<m>\d{2})-(?P<d>\d{2}) at "
                r"(?P<H>\d{1,2})[.:](?P<M>\d{2})[.:](?P<S>\d{2})", re.I),
     TimeSource.FILENAME_WHATSAPP, Confidence.LOW),
    # Screenshots: Screenshot_20250314-101500, "Screenshot 2025-03-14 at 10.15.00"
    (re.compile(r"Screen ?shot[\s_-]*" + _D + r"[-_.]?(?P<m>\d{2})[-_.]?(?P<d>\d{2})"
                r"(?:[\s_-]*(?:at\s*)?(?P<H>\d{1,2})[.\-_:]?(?P<M>\d{2})[.\-_:]?(?P<S>\d{2}))?",
                re.I),
     TimeSource.FILENAME_SCREENSHOT, Confidence.MEDIUM),
    # Camera apps: IMG_20250314_101500, PXL_20250314_101500123, 20250314_101500
    (re.compile(r"(?<!\d)" + _D + r"(?P<m>\d{2})(?P<d>\d{2})[_-]"
                r"(?P<H>\d{2})(?P<M>\d{2})(?P<S>\d{2})"),
     TimeSource.FILENAME, Confidence.MEDIUM),
    # Separated date, optional time: 2025-03-14, 2025_03_14 10.15.00
    (re.compile(r"(?<!\d)" + _D + r"[-_.](?P<m>\d{2})[-_.](?P<d>\d{2})(?!\d)"
                r"(?:[\s_T-]+(?P<H>\d{2})[.\-_:]?(?P<M>\d{2})[.\-_:]?(?P<S>\d{2}))?"),
     TimeSource.FILENAME_GENERIC, Confidence.LOW),
    # Compact date only: 20250314
    (re.compile(r"(?<!\d)" + _D + r"(?P<m>\d{2})(?P<d>\d{2})(?!\d)"),
     TimeSource.FILENAME_GENERIC, Confidence.LOW),
)  # fmt: skip


def time_from_filename(name: str, now: datetime | None = None) -> TimeInfo:
    """Find a date in a file name. Returns ``NO_TIME`` when none is plausible."""
    for pattern, source, confidence in _FILENAME_PATTERNS:
        for match in pattern.finditer(name):
            g = match.groupdict()
            try:
                value = datetime(
                    int(g["y"]), int(g["m"]), int(g["d"]),
                    int(g.get("H") or 0), int(g.get("M") or 0), int(g.get("S") or 0),
                )  # fmt: skip
            except ValueError:
                continue
            if is_plausible(value, now):
                return TimeInfo(value, source, confidence)
    return NO_TIME


def time_from_mtime(mtime_ns: int) -> TimeInfo:
    value = datetime.fromtimestamp(mtime_ns / 1e9)
    if not is_plausible(value):
        return NO_TIME
    return TimeInfo(value.replace(microsecond=0), TimeSource.FILE_MTIME, Confidence.VERY_LOW)


def best_time(exif: Any, name: str, mtime_ns: int) -> TimeInfo:
    """Apply the fallback order: EXIF, then file name, then modified time."""
    for info in (time_from_exif(exif), time_from_filename(name)):
        if info.value is not None:
            return info
    return time_from_mtime(mtime_ns)


# --- GPS --------------------------------------------------------------------------------


def _get_ifd(exif: Any, tag: int) -> dict[int, Any]:
    getter = getattr(exif, "get_ifd", None)
    if getter is not None:
        try:
            return dict(getter(tag))
        except (KeyError, TypeError, ValueError):
            return {}
    value = exif.get(tag) if hasattr(exif, "get") else None
    return dict(value) if isinstance(value, dict) else {}


def _to_float(value: Any) -> float:
    if isinstance(value, tuple) and len(value) == 2:  # (numerator, denominator)
        num, den = value
        return float(num) / float(den) if den else math.nan
    return float(value)


def _dms_to_degrees(dms: Any, ref: Any) -> float | None:
    try:
        parts = [_to_float(v) for v in dms]
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if not parts or any(math.isnan(p) for p in parts):
        return None
    parts += [0.0] * (3 - len(parts))
    degrees = parts[0] + parts[1] / 60 + parts[2] / 3600
    if _clean_text(ref).upper() in {"S", "W"}:
        degrees = -degrees
    return degrees


def gps_from_exif(exif: Any) -> GpsInfo:
    """Read latitude, longitude and altitude. Rejects (0, 0) and out-of-range values."""
    if not exif:
        return NO_GPS
    gps = _get_ifd(exif, GPS_IFD)
    if GPS_LAT not in gps or GPS_LON not in gps:
        return NO_GPS
    lat = _dms_to_degrees(gps[GPS_LAT], gps.get(GPS_LAT_REF, "N"))
    lon = _dms_to_degrees(gps[GPS_LON], gps.get(GPS_LON_REF, "E"))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return NO_GPS
    if abs(lat) < 1e-6 and abs(lon) < 1e-6:  # "Null Island": GPS was not fixed
        return NO_GPS
    alt = None
    if GPS_ALT in gps:
        try:
            alt = _to_float(gps[GPS_ALT])
            if math.isnan(alt):
                alt = None
            elif gps.get(GPS_ALT_REF) in (1, b"\x01"):
                alt = -alt
        except (TypeError, ValueError):
            alt = None
    return GpsInfo(round(lat, 7), round(lon, 7), alt, GpsSource.EXIF, Confidence.HIGH)


def camera_info(exif: Any) -> tuple[str, str, str]:
    """Return (make, model, software) as clean strings."""
    if not exif:
        return "", "", ""
    return (
        _clean_text(exif.get(TAG_MAKE)),
        _clean_text(exif.get(TAG_MODEL)),
        _clean_text(exif.get(TAG_SOFTWARE)),
    )
