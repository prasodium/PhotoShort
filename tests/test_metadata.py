from datetime import datetime

import pytest
from PIL import Image

from photo_sorter.core import metadata
from photo_sorter.core.analysis import analyze_file
from photo_sorter.core.models import Confidence, GpsSource, TimeSource

NOW = datetime(2026, 1, 1)


@pytest.mark.parametrize(
    ("name", "expected", "source", "confidence"),
    [
        ("IMG_20250314_101500.jpg", datetime(2025, 3, 14, 10, 15), TimeSource.FILENAME,
         Confidence.MEDIUM),
        ("PXL_20250314_101500123.jpg", datetime(2025, 3, 14, 10, 15), TimeSource.FILENAME,
         Confidence.MEDIUM),
        ("20250314_101500.heic", datetime(2025, 3, 14, 10, 15), TimeSource.FILENAME,
         Confidence.MEDIUM),
        ("IMG-20250314-WA0007.jpg", datetime(2025, 3, 14), TimeSource.FILENAME_WHATSAPP,
         Confidence.LOW),
        ("WhatsApp Image 2025-03-14 at 10.15.00.jpeg", datetime(2025, 3, 14, 10, 15),
         TimeSource.FILENAME_WHATSAPP, Confidence.LOW),
        ("Screenshot_20250314-101500.png", datetime(2025, 3, 14, 10, 15),
         TimeSource.FILENAME_SCREENSHOT, Confidence.MEDIUM),
        ("Screenshot 2025-03-14 at 10.15.00.png", datetime(2025, 3, 14, 10, 15),
         TimeSource.FILENAME_SCREENSHOT, Confidence.MEDIUM),
        ("holiday 2024-12-25.jpg", datetime(2024, 12, 25), TimeSource.FILENAME_GENERIC,
         Confidence.LOW),
    ],
)  # fmt: skip
def test_time_from_filename(name, expected, source, confidence):
    info = metadata.time_from_filename(name, now=NOW)
    assert info.value == expected
    assert info.source == source
    assert info.confidence == confidence


@pytest.mark.parametrize(
    "name",
    ["IMG_4521.jpg", "IMG_20251399_101500.jpg", "IMG_19700101_000000.jpg",
     "IMG_20991231_000000.jpg", "DSC00042.JPG"],
)  # fmt: skip
def test_filename_without_plausible_date(name):
    assert metadata.time_from_filename(name, now=NOW).value is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2025:03:14 10:15:00", datetime(2025, 3, 14, 10, 15)),
        (b"2025:03:14 10:15:00\x00", datetime(2025, 3, 14, 10, 15)),
        ("0000:00:00 00:00:00", None),
        ("1970:01:01 00:00:00", None),
        ("garbage", None),
        (None, None),
    ],
)
def test_parse_exif_datetime(raw, expected):
    assert metadata.parse_exif_datetime(raw) == expected


def test_exif_time_and_gps_are_read(photo, tmp_path):
    when = datetime(2025, 3, 14, 9, 30)
    path = photo("IMG_4521.jpg", when=when, gps=(27.7172, 85.3240))
    record = analyze_file(path, tmp_path)
    assert record.captured_at == when
    assert record.time_source == TimeSource.EXIF_ORIGINAL
    assert record.time_confidence == Confidence.HIGH
    assert record.utc_offset == "+05:45"
    assert record.gps_lat == pytest.approx(27.7172, abs=1e-4)
    assert record.gps_lon == pytest.approx(85.3240, abs=1e-4)
    assert record.gps_source == GpsSource.EXIF


def test_southern_and_western_coordinates_are_negative(photo, tmp_path):
    path = photo("rio.jpg", gps=(-22.9068, -43.1729))
    record = analyze_file(path, tmp_path)
    assert record.gps_lat == pytest.approx(-22.9068, abs=1e-4)
    assert record.gps_lon == pytest.approx(-43.1729, abs=1e-4)


def test_null_island_gps_is_rejected():
    exif = Image.Exif()
    gps = exif.get_ifd(metadata.GPS_IFD)
    gps.update({1: "N", 2: (0.0, 0.0, 0.0), 3: "E", 4: (0.0, 0.0, 0.0)})
    assert metadata.gps_from_exif(exif).lat is None


def test_exif_beats_filename(photo, tmp_path):
    when = datetime(2025, 3, 14, 9, 30)
    path = photo("IMG-20250320-WA0001.jpg", when=when)
    assert analyze_file(path, tmp_path).captured_at == when


def test_whatsapp_name_used_when_no_exif(photo, tmp_path):
    record = analyze_file(photo("IMG-20250316-WA0003.jpg"), tmp_path)
    assert record.captured_at == datetime(2025, 3, 16)
    assert record.time_source == TimeSource.FILENAME_WHATSAPP
    assert record.time_confidence == Confidence.LOW


def test_falls_back_to_modified_time(photo, tmp_path):
    import os

    path = photo("wallpaper.jpg")
    ts = datetime(2023, 6, 1, 12, 0).timestamp()
    os.utime(path, (ts, ts))
    record = analyze_file(path, tmp_path)
    assert record.captured_at == datetime(2023, 6, 1, 12, 0)
    assert record.time_source == TimeSource.FILE_MTIME
    assert record.time_confidence == Confidence.VERY_LOW


def test_orientation_swaps_reported_size(tmp_path):
    from photo_sorter.demo import make_exif, save_photo, scene

    path = save_photo(tmp_path / "turned.jpg", scene(3, (800, 600)), make_exif(orientation=6))
    record = analyze_file(path, tmp_path)
    assert (record.width, record.height) == (600, 800)
