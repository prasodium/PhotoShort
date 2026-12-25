from datetime import datetime, timedelta

from photo_sorter.core.geo import haversine_km
from photo_sorter.core.grouping import find_home, group_photos, split_events
from photo_sorter.core.models import (
    Confidence,
    DuplicateKind,
    DuplicateMember,
    DuplicateSet,
    GroupKind,
    PhotoRecord,
    TimeSource,
)

KOLKATA = (22.5726, 88.3639)
KATHMANDU = (27.7172, 85.3240)
POKHARA = (28.2096, 83.9856)
T0 = datetime(2025, 3, 14, 9, 0)


def rec(name, when=None, gps=None, source=TimeSource.EXIF_ORIGINAL, conf=Confidence.HIGH, **kw):
    lat, lon = gps if gps else (None, None)
    return PhotoRecord(
        path=f"/in/{name}", rel_path=name, size=100, mtime_ns=0, captured_at=when,
        time_source=source if when else TimeSource.NONE,
        time_confidence=conf if when else Confidence.NONE,
        gps_lat=lat, gps_lon=lon, format=kw.pop("format", "JPEG"),
        width=kw.pop("width", 4000), height=kw.pop("height", 3000), sha256=name, **kw,
    )  # fmt: skip


def home_days():
    """Photos at home on five different days, so a home is detected."""
    return [rec(f"home{i}.jpg", datetime(2025, 1, 1 + i * 7, 12), KOLKATA) for i in range(5)]


def test_haversine_known_distance():
    assert 140 < haversine_km(*KATHMANDU, *POKHARA) < 150


def test_split_on_time_gap():
    photos = [rec("a", T0), rec("b", T0 + timedelta(hours=2)), rec("c", T0 + timedelta(hours=9))]
    events = split_events(photos, gap_hours=6, gap_km=25)
    assert [len(e.records) for e in events] == [2, 1]
    assert "h after" in events[1].split_reason


def test_split_on_distance_even_without_time_gap():
    photos = [
        rec("a", T0, KATHMANDU),
        rec("b", T0 + timedelta(minutes=30)),  # no GPS: does not reset the last location
        rec("c", T0 + timedelta(hours=1), POKHARA),
    ]
    events = split_events(photos, gap_hours=6, gap_km=25)
    assert [len(e.records) for e in events] == [2, 1]
    assert "km" in events[1].split_reason


def test_home_needs_enough_days():
    assert find_home(home_days(), cell_km=25, min_days=3) is not None
    assert find_home(home_days()[:2], cell_km=25, min_days=3) is None


def test_trip_merges_events_away_from_home(settings):
    trip = [rec(f"k{i}.jpg", T0 + timedelta(hours=i), KATHMANDU) for i in range(3)]
    trip += [rec(f"p{i}.jpg", T0 + timedelta(hours=40 + i), POKHARA) for i in range(3)]
    result = group_photos(home_days() + trip, [], settings)
    assert len(result.trips) == 1
    trip_obj = result.trips[0]
    assert len(trip_obj.event_ids) == 2
    folders = [result.group(g).folder for g in trip_obj.event_ids]
    assert all(f.startswith(trip_obj.folder + "/") for f in folders)


def test_no_trip_without_home(settings):
    trip = [rec(f"k{i}.jpg", T0 + timedelta(hours=i), KATHMANDU) for i in range(3)]
    trip += [rec(f"p{i}.jpg", T0 + timedelta(hours=40 + i), POKHARA) for i in range(3)]
    result = group_photos(trip, [], settings)
    assert result.trips == []
    assert len([g for g in result.groups if g.kind == GroupKind.EVENT]) == 2


def test_small_events_go_to_monthly_other(settings):
    photos = [rec("lone.jpg", T0)] + [
        rec(f"e{i}.jpg", T0 + timedelta(days=3, minutes=i)) for i in range(3)
    ]
    result = group_photos(photos, [], settings)
    other = [g for g in result.groups if g.kind == GroupKind.OTHER]
    assert len(other) == 1 and other[0].folder == "2025-03_Other"
    assert other[0].paths == ["/in/lone.jpg"]


def test_unreliable_time_goes_to_review(settings):
    wa = rec(
        "IMG-20250316-WA0003.jpg", T0, source=TimeSource.FILENAME_WHATSAPP, conf=Confidence.LOW
    )
    mtime = rec("x.jpg", T0, source=TimeSource.FILE_MTIME, conf=Confidence.VERY_LOW)
    none = rec("y.jpg")
    result = group_photos([wa, mtime, none], [], settings)
    (review,) = [g for g in result.groups if g.kind == GroupKind.REVIEW]
    assert set(review.paths) == {wa.path, mtime.path, none.path}
    assert "WhatsApp" in result.assignments[wa.path].reason
    assert result.assignments[none.path].confidence == 0.0


def test_undated_duplicate_follows_dated_copy(settings):
    dated = [rec(f"e{i}.jpg", T0 + timedelta(minutes=i)) for i in range(3)]
    copy = rec("IMG-20250320-WA0001.jpg")
    dup = DuplicateSet(
        "DUP-001", DuplicateKind.SIMILAR,
        [DuplicateMember(dated[0].path, DuplicateKind.SIMILAR, "DUP-001 similar"),
         DuplicateMember(copy.path, DuplicateKind.SIMILAR, "DUP-001 similar")],
        dated[0].path, "highest resolution",
    )  # fmt: skip
    result = group_photos([*dated, copy], [dup], settings)
    target = result.assignments[dated[0].path].group_id
    assert result.assignments[copy.path].group_id == target
    assert "DUP-001" in result.assignments[copy.path].reason


def test_screenshots_are_separated(settings):
    by_name = rec("Screenshot_20250318-101500.png", T0, format="PNG")
    by_shape = rec("IMG_0001.png", format="PNG", width=1170, height=2532)
    camera = rec("photo.jpg", T0)
    result = group_photos([by_name, by_shape, camera], [], settings)
    (shots,) = [g for g in result.groups if g.kind == GroupKind.SCREENSHOTS]
    assert set(shots.paths) == {by_name.path, by_shape.path}


def test_every_photo_assigned_exactly_once(settings):
    photos = home_days() + [rec(f"x{i}.jpg", T0 + timedelta(hours=i * 5)) for i in range(10)]
    photos += [rec("nodate.jpg")]
    result = group_photos(photos, [], settings)
    placed = [p for g in result.groups for p in g.paths]
    assert sorted(placed) == sorted(r.path for r in photos)
    assert set(result.assignments) == {r.path for r in photos}
    assert all(result.assignments[p].group_id == g.id for g in result.groups for p in g.paths)
