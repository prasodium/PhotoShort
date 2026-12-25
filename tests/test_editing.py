"""Step 5: review edits on a real grouping result (synthetic records, no files)."""

from datetime import timedelta

import pytest

from photo_sorter.core.editing import EditError, GroupEditor, load_session, save_session
from photo_sorter.core.grouping import group_photos
from photo_sorter.core.models import GroupKind

from .test_grouping import KATHMANDU, KOLKATA, POKHARA, T0, home_days, rec


@pytest.fixture
def trip_result(settings):
    photos = home_days()
    photos += [rec(f"k{i}.jpg", T0 + timedelta(hours=i), KATHMANDU) for i in range(3)]
    photos += [rec(f"p{i}.jpg", T0 + timedelta(hours=40 + i), POKHARA) for i in range(3)]
    photos += [rec(f"u{i}.jpg") for i in range(2)]  # undated: _Review
    result = group_photos(photos, [], settings)
    return result, {r.path: r for r in photos}


def by_folder(result, end):
    return next(g for g in result.groups if g.folder.endswith(end))


def test_rename_group_and_undo(trip_result):
    result, records = trip_result
    editor = GroupEditor(result, records)
    group = by_folder(result, "Kathmandu")
    editor.rename(group.id, "Swayambhu visit")
    assert group.folder == "2025-03_Nepal/Swayambhu visit"
    assert editor.undo() == 'Rename "2025-03-14_Kathmandu" to "Swayambhu visit"'
    assert by_folder(result, "Kathmandu").folder == "2025-03_Nepal/2025-03-14_Kathmandu"
    editor.redo()
    assert by_folder(result, "visit").folder == "2025-03_Nepal/Swayambhu visit"


def test_rename_trip_moves_its_events(trip_result):
    result, records = trip_result
    editor = GroupEditor(result, records)
    trip = result.trips[0]
    editor.rename(f"trip:{trip.id}", "Nepal 2025")
    assert all(result.group(g).folder.startswith("Nepal 2025/") for g in trip.event_ids)


@pytest.mark.parametrize("bad", ["", "a/b", "CON", "name.", 'a"b'])
def test_rename_refuses_invalid_names(trip_result, bad):
    result, records = trip_result
    with pytest.raises(EditError):
        GroupEditor(result, records).rename(result.groups[0].id, bad)


def test_rename_refuses_a_sibling_clash_in_any_case(trip_result):
    result, records = trip_result
    editor = GroupEditor(result, records)
    kathmandu, pokhara = by_folder(result, "Kathmandu"), by_folder(result, "Pokhara")
    with pytest.raises(EditError, match="already"):
        editor.rename(pokhara.id, "2025-03-14_KATHMANDU")
    assert not editor.edited
    editor.rename(kathmandu.id, "2025-03_Kolkata")  # fine inside the trip folder


def test_move_updates_dates_and_drops_empty_groups(trip_result):
    result, records = trip_result
    editor = GroupEditor(result, records)
    review = next(g for g in result.groups if g.kind == GroupKind.REVIEW)
    pokhara = by_folder(result, "Pokhara")
    moved = editor.move(list(review.paths), pokhara.id)
    assert moved == 2
    assert all(g.kind != GroupKind.REVIEW for g in result.groups)  # empty review removed
    assert result.assignments["/in/u0.jpg"].group_id == pokhara.id
    assert result.assignments["/in/u0.jpg"].confidence == 1.0
    editor.undo()
    assert any(g.kind == GroupKind.REVIEW for g in result.groups)


def test_moving_all_events_out_of_a_trip_removes_it(trip_result):
    result, records = trip_result
    editor = GroupEditor(result, records)
    kathmandu, pokhara = by_folder(result, "Kathmandu"), by_folder(result, "Pokhara")
    home = next(g for g in result.groups if not g.trip_id and g.kind != GroupKind.REVIEW)
    editor.move(kathmandu.paths + pokhara.paths, home.id)
    assert result.trips == []
    assert home.end.date() == (T0 + timedelta(hours=42)).date()


def test_merge_and_split(trip_result):
    result, records = trip_result
    editor = GroupEditor(result, records)
    kathmandu, pokhara = by_folder(result, "Kathmandu"), by_folder(result, "Pokhara")
    merged = editor.merge([kathmandu.id, pokhara.id])
    assert len(merged.paths) == 6 and pokhara not in result.groups
    assert merged.start == T0 and len(result.trips[0].event_ids) == 1
    part = editor.new_group(["/in/p0.jpg", "/in/p1.jpg"], "Phewa Lake")
    assert part.folder == "2025-03_Nepal/Phewa Lake" and part.trip_id == result.trips[0].id
    assert len(merged.paths) == 4
    assert result.assignments["/in/p0.jpg"].group_id == part.id
    with pytest.raises(EditError):
        editor.merge([merged.id])
    editor.undo()
    editor.undo()
    assert len(result.trips[0].event_ids) == 2


def test_new_group_at_top_level(trip_result):
    result, records = trip_result
    editor = GroupEditor(result, records)
    group = editor.new_group(["/in/k0.jpg", "/in/u0.jpg"], "Mixed", trip_key="")
    assert group.folder == "Mixed" and group.trip_id is None


def test_remove_paths_also_from_history(trip_result):
    result, records = trip_result
    editor = GroupEditor(result, records)
    pokhara = by_folder(result, "Pokhara")
    editor.move(["/in/k0.jpg"], pokhara.id)
    editor.remove_paths(["/in/k0.jpg"])
    assert "/in/k0.jpg" not in result.assignments
    editor.undo()  # must not bring the deleted photo back
    assert all("/in/k0.jpg" not in g.paths for g in result.groups)


def test_session_round_trip(trip_result, tmp_path, settings):
    result, records = trip_result
    editor = GroupEditor(result, records)
    editor.rename(by_folder(result, "Kathmandu").id, "Temples")
    session = tmp_path / "review.json"
    save_session(result, "/in", session)
    extra = rec("new.jpg", T0, KOLKATA)
    current = [r for p, r in records.items() if p != "/in/p2.jpg"] + [extra]
    loaded = load_session(session, "/in", current)
    folders = {g.folder for g in loaded.result.groups}
    assert "2025-03_Nepal/Temples" in folders
    assert loaded.missing == 1 and loaded.new == 1
    assert loaded.result.assignments["/in/new.jpg"].confidence == 0
    with pytest.raises(EditError, match="another folder"):
        load_session(session, "/elsewhere", current)


def test_unreliable_times_do_not_stretch_dates(trip_result):
    from photo_sorter.core.models import Confidence, TimeSource

    result, records = trip_result
    late = rec("late.jpg", T0 + timedelta(days=600), source=TimeSource.FILE_MTIME,
               conf=Confidence.VERY_LOW)  # fmt: skip
    records = {**records, late.path: late}
    review = next(g for g in result.groups if g.kind == GroupKind.REVIEW)
    review.paths.append(late.path)
    result.assignments[late.path] = result.assignments[review.paths[0]]
    editor = GroupEditor(result, records)
    kathmandu = by_folder(result, "Kathmandu")
    editor.move([late.path], kathmandu.id)
    assert kathmandu.end.date() == T0.date()
    assert kathmandu.paths[-1] == late.path  # undated photos sort last
