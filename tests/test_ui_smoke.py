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
def window(app, tmp_path, settings, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))  # keep QSettings away from the real profile
    from photo_sorter.ui.main_window import MainWindow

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
