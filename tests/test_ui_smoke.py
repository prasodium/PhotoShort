"""Offscreen checks that the window builds and the duplicate screen behaves safely."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from photo_sorter.core.pipeline import analyze_folder  # noqa: E402
from photo_sorter.demo import make_demo_folder  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(app, tmp_path, settings):
    from dataclasses import replace

    from PySide6.QtCore import QSettings

    from photo_sorter.ui.main_window import MainWindow

    # Keep app preferences in the temp folder, never in the real user profile.
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    settings = replace(settings, visual=replace(settings.visual, enabled=False))
    win = MainWindow(settings)
    result = analyze_folder(make_demo_folder(tmp_path / "demo"), settings)
    win._on_result(result)
    yield win, result
    win.close()


def test_window_shows_results(window):
    win, result = window
    assert win.record_model.rowCount() == len(result.records)
    assert win.problem_model.rowCount() == (
        len(result.unreadable) + len(result.videos) + len(result.unsupported)
    )
    assert "Exact duplicate sets" in win.summary.toHtml()


def test_duplicates_start_unselected(window):
    win, result = window
    review = win.duplicates
    assert review.selected == set()
    assert not review.delete_button.isEnabled()
    assert review.cards_layout.count() == len(result.duplicate_sets[0].members)


def test_select_all_but_best_keeps_suggested_copy(window):
    win, result = window
    review = win.duplicates
    review._select_all_but_best()
    dup = result.duplicate_sets[0]
    assert dup.suggested_best not in review.selected
    assert review.selected == set(dup.paths) - {dup.suggested_best}
    assert review.delete_button.isEnabled()
    review.clear_selection()
    assert review.selected == set()


def test_groups_tab_and_export_preview(window, tmp_path, settings):
    from photo_sorter.ui.groups_view import ExportDialog

    win, result = window
    assert win.grouping is not None
    assert win.groups.tree.topLevelItemCount() > 0
    assert win.export_action.isEnabled()
    dialog = ExportDialog(result, win.grouping, settings.export, str(tmp_path / "out"), win)
    assert dialog.plan is not None and dialog.go.isEnabled()
    assert not (tmp_path / "out").exists()  # preview writes nothing
    dialog.folder.setText(result.root)  # the input folder is refused
    dialog.refresh()
    assert dialog.plan is None and not dialog.go.isEnabled()


def test_review_edits_move_rename_undo(window, monkeypatch, tmp_path):
    from PySide6.QtCore import QMimeData
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    from photo_sorter.ui.groups_view import GROUP_ROLE, PATHS_MIME

    win, _result = window
    groups = win.groups
    tree = groups.tree
    events = [g for g in win.grouping.groups if g.kind.value == "event"]
    source, target = events[0], events[-1]
    assert source is not target

    def item_for(group_id):
        for i in range(tree.topLevelItemCount()):
            top = tree.topLevelItem(i)
            for it in [top, *(top.child(j) for j in range(top.childCount()))]:
                if it.data(0, GROUP_ROLE) == group_id:
                    return it
        raise AssertionError(group_id)

    # The grid offers selected photos as a drag of their paths.
    tree.setCurrentItem(item_for(source.id))
    groups.grid.item(0).setSelected(True)
    mime = groups.grid.mimeData(groups.grid.selectedItems())
    assert isinstance(mime, QMimeData) and mime.hasFormat(PATHS_MIME)
    path = bytes(mime.data(PATHS_MIME)).decode()

    # Dropping on a folder moves the photo (the drop handler emits this signal).
    tree.photos_dropped.emit([path], target.id)
    assert win.grouping.assignments[path].group_id == target.id
    assert groups.is_edited and groups.undo_action.isEnabled()

    # Rename through the dialog; the UI and the export grouping follow.
    tree.setCurrentItem(item_for(target.id))
    tree.clearSelection()
    item_for(target.id).setSelected(True)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("My trip", True))
    groups.rename_selected()
    assert win.grouping.group(target.id).folder.endswith("My trip")

    groups.undo()
    groups.undo()
    assert win.grouping.assignments[path].group_id != target.id
    assert not groups.is_edited and groups.redo_action.isEnabled()

    # Save the review; then closing must not ask again.
    groups.redo()
    monkeypatch.setattr(
        "photo_sorter.ui.groups_view.QFileDialog.getSaveFileName",
        lambda *a, **k: (str(tmp_path / "review.json"), ""),
    )
    groups.save_review()
    assert (tmp_path / "review.json").is_file() and groups.saved
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a) or 0)
    win.close()
    assert asked == []
