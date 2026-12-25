"""Step 4: folder names from offline place lookup and zero-shot labels (synthetic data)."""

from dataclasses import replace
from datetime import datetime, timedelta

import numpy as np
import pytest

from photo_sorter.core import naming
from photo_sorter.core.grouping import group_photos
from photo_sorter.core.models import Confidence, GroupKind, LabelSpace, TimeSource, VisualFeatures
from photo_sorter.core.places import Place, common_place, gazetteer

from .test_grouping import KATHMANDU, KOLKATA, POKHARA, home_days, rec

T0 = datetime(2025, 3, 14, 9, 0)
ANNAPURNA_BASE_CAMP = (28.5308, 83.8781)  # no town within 15 km
MID_ATLANTIC = (30.0, -40.0)
DIM = 16
TEMPLE, FOOD = np.eye(DIM)[0], np.eye(DIM)[1]
LABELS = LabelSpace(names=("Temple", "Food"), vectors=np.stack([TEMPLE, FOOD]), scale=20.0)


def feats(records, vector):
    return {r.path: VisualFeatures(r.path, vector, vector) for r in records}


# --- gazetteer -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("point", "town", "country"),
    [
        (KATHMANDU, "Kathmandu", "Nepal"),
        (POKHARA, "Pokhara", "Nepal"),
        (KOLKATA, "Kolkata", "India"),
        ((48.8584, 2.2945), "Paris", "France"),  # the city, not one of its districts
    ],
)
def test_lookup_names_the_town(point, town, country):
    place = gazetteer().lookup(*point)
    assert place is not None and place.town == town and place.country == country


def test_lookup_never_invents_a_place():
    remote = gazetteer().lookup(*ANNAPURNA_BASE_CAMP)
    assert remote is not None and remote.town is None and remote.country == "Nepal"
    assert gazetteer().lookup(*MID_ATLANTIC) is None


def test_common_place_picks_the_level_most_photos_share():
    ktm = Place("Kathmandu", "Bagmati Province", "Nepal", "NP", 1.0)
    pkr = Place("Pokhara", "Gandaki Pradesh", "Nepal", "NP", 1.0)
    kol = Place("Kolkata", "West Bengal", "India", "IN", 1.0)
    assert common_place([ktm, ktm, ktm, None]).name == "Kathmandu"
    assert common_place([ktm, ktm, pkr, pkr]).name == "Nepal"
    assert common_place([ktm, kol]).name == "India-Nepal"
    assert common_place([None, None]).name is None


# --- name parts ----------------------------------------------------------------------------


def test_name_part_and_compose():
    assert naming.name_part("college event") == "College-Event"
    assert naming.name_part("IIT Delhi") == "IIT-Delhi"
    assert naming.name_part("Bagmati_Province / x") == "Bagmati-Province-X"
    assert naming.compose("2025-03", "Kathmandu", "Temple") == "2025-03_Kathmandu_Temple"
    assert naming.compose("2025-03", None, "Mountains") == "2025-03_Mountains"
    assert naming.compose("2025-03", "Kathmandu", None) == "2025-03_Kathmandu"
    assert naming.compose("2025-03", None, None) == "2025-03_Photos"
    assert naming.compose("2025-03", "CON", None) == "2025-03_CON"  # only a full name is reserved


def test_unique_is_case_insensitive():
    taken: set[str] = set()
    assert naming.unique("2025-03_Kolkata", taken) == "2025-03_Kolkata"
    assert naming.unique("2025-03_KOLKATA", taken) == "2025-03_KOLKATA-2"
    assert naming.unique("2025-03_Kolkata", taken) == "2025-03_Kolkata-3"


def test_label_needs_a_clear_winner():
    r = [rec("a", T0)]
    assert naming.choose_label(["/in/a"], feats(r, TEMPLE), LABELS, 0.4, 0.1)[0] == "Temple"
    mixed = (TEMPLE + FOOD) / np.linalg.norm(TEMPLE + FOOD)
    assert naming.choose_label(["/in/a"], feats(r, mixed), LABELS, 0.4, 0.1)[0] == "Other"
    assert naming.choose_label(["/in/a"], None, LABELS, 0.4, 0.1)[0] is None


# --- whole grouping ------------------------------------------------------------------------


def test_event_named_by_place_and_label(settings):
    photos = [rec(f"k{i}.jpg", T0 + timedelta(minutes=i), KATHMANDU) for i in range(3)]
    photos.append(rec("k_nogps.jpg", T0 + timedelta(minutes=5)))  # takes the event's place
    result = group_photos(photos, [], settings, feats(photos, TEMPLE), LABELS)
    (group,) = result.groups
    assert group.folder == "2025-03_Kathmandu_Temple"
    assert "Kathmandu" in group.name_reason and "Temple" in group.name_reason


def test_without_gps_the_place_is_left_out(settings):
    photos = [rec(f"x{i}.jpg", T0 + timedelta(minutes=i)) for i in range(3)]
    result = group_photos(photos, [], settings, feats(photos, FOOD), LABELS)
    assert result.groups[0].folder == "2025-03_Food"
    assert result.groups[0].place is None
    plain = group_photos(photos, [], settings)  # no visual stage: no label either
    assert plain.groups[0].folder == "2025-03_Photos"


def test_trip_folder_and_event_subfolders(settings):
    trip = [rec(f"k{i}.jpg", T0 + timedelta(hours=i), KATHMANDU) for i in range(3)]
    trip += [rec(f"p{i}.jpg", T0 + timedelta(hours=40 + i), POKHARA) for i in range(3)]
    result = group_photos(home_days() + trip, [], settings)
    (trip_obj,) = result.trips
    assert trip_obj.folder == "2025-03_Nepal"
    subfolders = sorted(result.group(g).folder for g in trip_obj.event_ids)
    assert subfolders == ["2025-03_Nepal/2025-03-14_Kathmandu", "2025-03_Nepal/2025-03-16_Pokhara"]


def test_clashing_names_get_a_suffix(settings):
    morning = [rec(f"a{i}.jpg", T0 + timedelta(minutes=i), KOLKATA) for i in range(3)]
    evening = [rec(f"b{i}.jpg", T0 + timedelta(hours=10, minutes=i), KOLKATA) for i in range(3)]
    result = group_photos(morning + evening, [], settings)
    assert sorted(g.folder for g in result.groups) == ["2025-03_Kolkata", "2025-03_Kolkata-2"]


def test_places_can_be_turned_off(settings):
    settings = replace(settings, naming=replace(settings.naming, places=False))
    photos = [rec(f"k{i}.jpg", T0 + timedelta(minutes=i), KATHMANDU) for i in range(3)]
    assert group_photos(photos, [], settings).groups[0].folder == "2025-03_Photos"


def test_undated_clusters_and_fixed_folders(settings):
    undated = [
        rec(f"u{i}.jpg", T0, source=TimeSource.FILE_MTIME, conf=Confidence.VERY_LOW)
        for i in range(6)
    ]
    shot = rec("Screenshot_20250314-101010.png", T0, format="PNG")
    result = group_photos([*undated, shot], [], settings, feats(undated, FOOD), LABELS)
    folders = {g.kind: g.folder for g in result.groups}
    assert folders[GroupKind.VISUAL] == "Undated_Food"
    assert folders[GroupKind.SCREENSHOTS] == naming.SCREENSHOTS_FOLDER


def test_trip_label_comes_from_its_events(settings):
    temple = [rec(f"k{i}.jpg", T0 + timedelta(hours=i), KATHMANDU) for i in range(4)]
    lake = [rec(f"p{i}.jpg", T0 + timedelta(hours=40 + i), POKHARA) for i in range(3)]
    f = {**feats(temple, TEMPLE), **feats(lake, FOOD)}
    result = group_photos(home_days() + temple + lake, [], settings, f, LABELS)
    assert result.trips[0].folder == "2025-03_Nepal_Trip"  # 4 of 7 photos: not enough
    f = {**feats(temple, TEMPLE), **feats(lake, TEMPLE)}
    result = group_photos(home_days() + temple + lake, [], settings, f, LABELS)
    assert result.trips[0].folder == "2025-03_Nepal_Temple"
