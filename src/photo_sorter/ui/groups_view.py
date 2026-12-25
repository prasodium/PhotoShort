"""Groups tab: the review app (step 5), plus the export and undo dialogs.

Review edits go through ``core.editing.GroupEditor``: rename (F2), merge folders, a new
folder from selected photos (split), move photos (drag onto a folder, or Move to...), all
with undo and redo. Photos the app was unsure about are tinted and can be shown alone.
Nothing here touches files; the export copies into the edited folders.
"""

from __future__ import annotations

import html
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QMimeData, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from photo_sorter.config.settings import ExportSettings
from photo_sorter.core.editing import EditError, GroupEditor, load_session, save_session
from photo_sorter.core.export import ExportError, ExportPlan, UndoPlan, plan_export
from photo_sorter.core.models import AnalysisResult, Group, GroupingResult, GroupKind
from photo_sorter.core.report import format_bytes
from photo_sorter.ui.image_viewer import ImageViewer
from photo_sorter.ui.workers import ThumbnailLoader

THUMB = 150
GROUP_ROLE = Qt.ItemDataRole.UserRole
PATH_ROLE = Qt.ItemDataRole.UserRole + 1
PATHS_MIME = "application/x-photo-sorter-paths"
LOW_CONFIDENCE = 0.5  # photos below this are tinted as "check me"
CHECK_TINT = QColor(255, 224, 150)
KIND_LABEL = {
    GroupKind.EVENT: "Event",
    GroupKind.OTHER: "Small occasions",
    GroupKind.VISUAL: "Undated, similar look",
    GroupKind.SCREENSHOTS: "Screenshots",
    GroupKind.DOCUMENTS: "Documents",
    GroupKind.RECEIPTS: "Receipts",
    GroupKind.MEMES: "Memes",
    GroupKind.REVIEW: "Needs review",
}


def _dates(group: Group) -> str:
    if not group.start:
        return ""
    if group.end and group.end.date() != group.start.date():
        return f"{group.start:%Y-%m-%d} to {group.end:%Y-%m-%d}"
    return f"{group.start:%Y-%m-%d}"


class PhotoGrid(QListWidget):
    """Thumbnail grid; selected photos can be dragged onto a folder in the tree."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setIconSize(QSize(THUMB, THUMB))
        self.setGridSize(QSize(THUMB + 24, THUMB + 44))
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setWordWrap(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)  # after setMovement, which turns dragging off
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    def mimeTypes(self) -> list[str]:
        return [PATHS_MIME]

    def mimeData(self, items) -> QMimeData:
        data = QMimeData()
        data.setData(PATHS_MIME, "\n".join(i.data(PATH_ROLE) for i in items).encode("utf-8"))
        return data

    def selected_paths(self) -> list[str]:
        return [i.data(PATH_ROLE) for i in self.selectedItems()]


class FolderTree(QTreeWidget):
    """Folder tree that accepts photos dropped from the grid."""

    photos_dropped = Signal(list, str)  # paths, group id

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setHeaderLabels(["Folder", "Photos", "Dates", "GPS", "To check"])
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    def _target(self, pos: QPoint) -> str | None:
        item = self.itemAt(pos)
        key = item.data(0, GROUP_ROLE) if item else None
        return key if key and not key.startswith("trip:") else None

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasFormat(PATHS_MIME):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        ok = event.mimeData().hasFormat(PATHS_MIME) and self._target(event.position().toPoint())
        if ok:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        target = self._target(event.position().toPoint())
        if not target or not event.mimeData().hasFormat(PATHS_MIME):
            event.ignore()
            return
        raw = bytes(event.mimeData().data(PATHS_MIME)).decode("utf-8")
        event.acceptProposedAction()
        self.photos_dropped.emit([p for p in raw.split("\n") if p], target)


class GroupsWidget(QWidget):
    export_requested = Signal()
    edited = Signal()

    def __init__(self, thumbs: ThumbnailLoader, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.thumbs = thumbs
        self.grouping: GroupingResult | None = None
        self.analysis: AnalysisResult | None = None
        self.editor: GroupEditor | None = None
        self._reliable_time: tuple[str, ...] = ("high", "medium")
        self._saved_depth: int | None = 0  # undo depth at the last save; None = never matches
        self._items: dict[str, QListWidgetItem] = {}

        self.tree = FolderTree()
        self.tree.currentItemChanged.connect(self._on_group_changed)
        self.tree.itemSelectionChanged.connect(self._update_actions)
        self.tree.photos_dropped.connect(self._on_dropped)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        self.tree.setMinimumWidth(440)

        self.header = QLabel("Scan a folder to see how its photos would be grouped.")
        self.header.setWordWrap(True)
        self.header.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.grid = PhotoGrid()
        self.grid.itemDoubleClicked.connect(self._open_viewer)
        self.grid.itemSelectionChanged.connect(self._update_actions)
        self.grid.customContextMenuRequested.connect(self._grid_menu)
        thumbs.ready.connect(self._on_thumb)

        self.rename_action = self._action("Rename…", self.rename_selected, "F2")
        self.merge_action = self._action("Merge folders", self.merge_selected, "Ctrl+M")
        self.split_action = self._action(
            "New folder from photos…", self.new_from_selection, "Ctrl+N"
        )
        self.move_action = self._action("Move photos to…", self.move_selection, "Ctrl+Shift+M")
        self.undo_action = self._action("Undo", self.undo, QKeySequence.StandardKey.Undo)
        self.redo_action = self._action("Redo", self.redo, QKeySequence.StandardKey.Redo)
        self.check_only = QCheckBox("Only photos to check")
        self.check_only.setToolTip(
            f"Show only photos the app was unsure about (confidence under {LOW_CONFIDENCE})"
        )
        self.check_only.toggled.connect(lambda _on: self._show_current())
        toolbar = QHBoxLayout()
        for action in (
            self.rename_action, self.merge_action, self.split_action, self.move_action,
            self.undo_action, self.redo_action,
        ):  # fmt: skip
            button = QToolButton()
            button.setDefaultAction(action)
            toolbar.addWidget(button)
        toolbar.addStretch(1)
        toolbar.addWidget(self.check_only)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.addWidget(self.header)
        right_layout.addWidget(self.grid, 1)
        splitter = QSplitter()
        splitter.addWidget(self.tree)
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.export_button = QPushButton("Export copies…")
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self.export_requested.emit)
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.export_button)

        layout = QVBoxLayout(self)
        layout.addLayout(toolbar)
        layout.addWidget(splitter, 1)
        layout.addLayout(bottom)
        self._update_actions()

    def _action(self, text: str, slot, shortcut) -> QAction:
        action = QAction(text, self)
        action.setShortcut(QKeySequence(shortcut))
        action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        action.triggered.connect(slot)
        self.addAction(action)
        return action

    # --- data --------------------------------------------------------------------------------

    def set_data(
        self,
        analysis: AnalysisResult,
        grouping: GroupingResult,
        reliable_time: tuple[str, ...] = ("high", "medium"),
    ) -> None:
        self.analysis, self.grouping = analysis, grouping
        self._reliable_time = reliable_time
        self.editor = GroupEditor(grouping, analysis.record_by_path(), reliable_time)
        self._saved_depth = 0
        self._rebuild()

    @property
    def is_edited(self) -> bool:
        return bool(self.editor and self.editor.edited)

    @property
    def saved(self) -> bool:
        """True when the edits on screen are the ones last saved."""
        return self.editor is None or len(self.editor.history) == self._saved_depth

    def remove_paths(self, paths) -> None:
        """Photos sent to the Trash: drop them but keep the review edits."""
        if self.editor:
            self.editor.remove_paths(paths)
            self._rebuild()

    def _to_check(self, paths) -> int:
        assert self.grouping is not None
        a = self.grouping.assignments
        return sum(1 for p in paths if p in a and a[p].confidence < LOW_CONFIDENCE)

    def _rebuild(self, select: str | None = None) -> None:
        grouping = self.grouping
        if grouping is None:
            return
        current = self.tree.currentItem()
        select = select or (current.data(0, GROUP_ROLE) if current else None)
        self.tree.blockSignals(True)
        self.tree.clear()
        trip_items: dict[str, QTreeWidgetItem] = {}
        for trip in grouping.trips:
            paths = [p for g in trip.event_ids for p in grouping.group(g).paths]
            item = QTreeWidgetItem([
                trip.folder, str(len(paths)), f"{trip.start:%Y-%m-%d} to {trip.end:%Y-%m-%d}",
                "", str(self._to_check(paths) or ""),
            ])  # fmt: skip
            item.setToolTip(0, f"{trip.reason}\nName: {trip.name_reason}")
            item.setData(0, GROUP_ROLE, f"trip:{trip.id}")
            trip_items[trip.id] = item
        added: set[str] = set()
        selected_item = None
        for group in grouping.groups:
            name = group.folder.split("/")[-1]
            gps = f"{group.gps_count}" if group.gps_count else ""
            check = self._to_check(group.paths)
            item = QTreeWidgetItem(
                [name, str(len(group.paths)), _dates(group), gps, str(check or "")]
            )
            item.setData(0, GROUP_ROLE, group.id)
            item.setToolTip(0, f"{group.reason}\nName: {group.name_reason}".strip())
            if group.trip_id and group.trip_id in trip_items:
                parent = trip_items[group.trip_id]
                if group.trip_id not in added:
                    self.tree.addTopLevelItem(parent)
                    added.add(group.trip_id)
                parent.addChild(item)
                parent.setExpanded(True)
            else:
                self.tree.addTopLevelItem(item)
            if group.id == select:
                selected_item = item
        for trip_id, item in trip_items.items():
            if select == f"trip:{trip_id}":
                selected_item = item
        for column in range(5):
            self.tree.resizeColumnToContents(column)
        self.tree.blockSignals(False)
        if selected_item is None and self.tree.topLevelItemCount():
            selected_item = self.tree.topLevelItem(0)
        if selected_item is not None:
            self.tree.setCurrentItem(selected_item)
        else:
            self._show_current()
        self._update_status()
        self._update_actions()

    def _update_status(self, message: str = "") -> None:
        grouping = self.grouping
        if grouping is None:
            return
        events = sum(g.kind == GroupKind.EVENT for g in grouping.groups)
        review = sum(len(g.paths) for g in grouping.groups if g.kind == GroupKind.REVIEW)
        check = self._to_check(grouping.assignments)
        home = (
            f"home found near {grouping.home[0]:.3f}, {grouping.home[1]:.3f}"
            if grouping.home
            else "no home location found (not enough GPS), so no trips"
        )
        edits = f" {len(self.editor.history)} edit(s)." if self.is_edited else ""
        text = (
            f"{events} events, {len(grouping.trips)} trips, {review} photos need review, "
            f"{check} to check; {home}. Place names from GeoNames (offline).{edits}"
        )
        self.status.setText(f"<b>{html.escape(message)}</b><br>{text}" if message else text)
        self.export_button.setEnabled(bool(grouping.groups))

    # --- selection helpers ---------------------------------------------------------------------

    def _selected_keys(self) -> list[str]:
        return [i.data(0, GROUP_ROLE) for i in self.tree.selectedItems()]

    def _selected_groups(self) -> list[str]:
        return [k for k in self._selected_keys() if not k.startswith("trip:")]

    def _update_actions(self) -> None:
        has = self.editor is not None
        keys = self._selected_keys() if has else []
        photos = self.grid.selected_paths() if has else []
        self.rename_action.setEnabled(len(keys) == 1)
        self.merge_action.setEnabled(len(self._selected_groups()) >= 2 if has else False)
        self.split_action.setEnabled(bool(photos))
        self.move_action.setEnabled(bool(photos))
        undo = self.editor.undo_text() if has else None
        redo = self.editor.redo_text() if has else None
        self.undo_action.setEnabled(bool(undo))
        self.undo_action.setToolTip(f"Undo: {undo}" if undo else "Nothing to undo")
        self.redo_action.setEnabled(bool(redo))
        self.redo_action.setToolTip(f"Redo: {redo}" if redo else "Nothing to redo")

    def _folder_name(self, key: str) -> str:
        assert self.editor is not None
        if key.startswith("trip:"):
            return self.editor.trip(key[5:]).folder
        return self.editor.group(key).folder.rpartition("/")[2]

    def _after_edit(self, message: str, select: str | None = None, *, new: bool = True) -> None:
        """Refresh after a change. ``new`` is False for undo and redo."""
        saved = self._saved_depth
        if new and self.editor and saved is not None and len(self.editor.history) <= saved:
            self._saved_depth = None  # the saved state was in the redo list, now cleared
        self._rebuild(select)
        self._update_status(message)
        self.edited.emit()

    def _fail(self, exc: EditError) -> None:
        QMessageBox.warning(self, "Cannot do that", str(exc))

    # --- edits ---------------------------------------------------------------------------------

    def rename_selected(self) -> None:
        keys = self._selected_keys()
        if self.editor is None or len(keys) != 1:
            return
        key, name = keys[0], self._folder_name(keys[0])
        while True:
            name, ok = QInputDialog.getText(self, "Rename folder", "New folder name:", text=name)
            if not ok or name == self._folder_name(key):
                return
            try:
                self.editor.rename(key, name)
            except EditError as exc:
                self._fail(exc)
                continue
            self._after_edit(f'Renamed to "{name}"', key)
            return

    def merge_selected(self) -> None:
        ids = self._selected_groups()
        if self.editor is None or len(ids) < 2:
            return
        current = self.tree.currentItem()
        into = current.data(0, GROUP_ROLE) if current else None
        into = into if into in ids else ids[0]
        try:
            target = self.editor.merge(ids, into=into)
        except EditError as exc:
            self._fail(exc)
            return
        self._after_edit(f'Merged {len(ids)} folders into "{target.folder}"', target.id)

    def new_from_selection(self) -> None:
        paths = self.grid.selected_paths()
        if self.editor is None or not paths:
            return
        source = self.editor.group_of(paths[0])
        name = f"{source.folder.rpartition('/')[2]}_part"
        while True:
            name, ok = QInputDialog.getText(
                self, "New folder", f"Name for a new folder with {len(paths)} photo(s):", text=name
            )
            if not ok:
                return
            try:
                group = self.editor.new_group(paths, name)
            except EditError as exc:
                self._fail(exc)
                continue
            self._after_edit(f'New folder "{group.folder}"', group.id)
            return

    def move_selection(self) -> None:
        paths = self.grid.selected_paths()
        if self.editor is None or self.grouping is None or not paths:
            return
        groups = self.grouping.groups
        names = [g.folder for g in groups]
        current = self.editor.group_of(paths[0]).folder
        name, ok = QInputDialog.getItem(
            self, "Move photos", f"Move {len(paths)} photo(s) to:", names,
            names.index(current) if current in names else 0, False,
        )  # fmt: skip
        if ok:
            self._move(paths, groups[names.index(name)].id)

    def _on_dropped(self, paths: list[str], group_id: str) -> None:
        self._move(paths, group_id)

    def _move(self, paths: list[str], group_id: str) -> None:
        if self.editor is None:
            return
        keep = self.tree.currentItem().data(0, GROUP_ROLE) if self.tree.currentItem() else None
        try:
            moved = self.editor.move(paths, group_id)
        except EditError as exc:
            self._fail(exc)
            return
        if moved:
            target = self.editor.group(group_id).folder
            alive = keep and any(g.id == keep for g in self.editor.result.groups)
            self._after_edit(f'Moved {moved} photo(s) to "{target}"', keep if alive else group_id)

    def undo(self) -> None:
        if self.editor and (text := self.editor.undo()):
            self._after_edit(f"Undone: {text}", new=False)

    def redo(self) -> None:
        if self.editor and (text := self.editor.redo()):
            self._after_edit(f"Redone: {text}", new=False)

    # --- sessions ------------------------------------------------------------------------------

    def save_review(self) -> None:
        if self.grouping is None or self.analysis is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save review", "photo_sorter_review.json", "Review (*.json)"
        )
        if not path:
            return
        try:
            save_session(self.grouping, self.analysis.root, Path(path))
        except OSError as exc:
            QMessageBox.warning(self, "Cannot save", str(exc))
            return
        self._saved_depth = len(self.editor.history) if self.editor else 0
        self._update_status(f"Review saved to {path}")

    def open_review(self) -> None:
        if self.analysis is None:
            return
        if self.is_edited:
            answer = QMessageBox.question(
                self, "Open review?", "Opening a saved review replaces your current edits.",
                QMessageBox.StandardButton.Open | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )  # fmt: skip
            if answer != QMessageBox.StandardButton.Open:
                return
        path, _ = QFileDialog.getOpenFileName(self, "Open review", "", "Review (*.json)")
        if not path:
            return
        try:
            loaded = load_session(Path(path), self.analysis.root, self.analysis.records)
        except EditError as exc:
            self._fail(exc)
            return
        self.set_data(self.analysis, loaded.result, self._reliable_time)
        notes = []
        if loaded.missing:
            notes.append(f"{loaded.missing} photo(s) are no longer in the folder")
        if loaded.new:
            notes.append(f"{loaded.new} new photo(s) were put in _Review")
        self._update_status("Review opened" + (": " + "; ".join(notes) if notes else ""))
        self.edited.emit()

    # --- menus ---------------------------------------------------------------------------------

    def _tree_menu(self, pos: QPoint) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        if not item.isSelected():
            self.tree.setCurrentItem(item)
        menu = QMenu(self)
        menu.addAction(self.rename_action)
        menu.addAction(self.merge_action)
        key = item.data(0, GROUP_ROLE)
        photos = self.grid.selected_paths()
        if photos and not key.startswith("trip:"):
            here = QAction(f"Move {len(photos)} selected photo(s) here", menu)
            here.triggered.connect(lambda: self._move(photos, key))
            menu.addAction(here)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _grid_menu(self, pos: QPoint) -> None:
        if not self.grid.selected_paths():
            return
        menu = QMenu(self)
        menu.addAction(self.move_action)
        menu.addAction(self.split_action)
        view = QAction("Open", menu)
        view.triggered.connect(lambda: self._open_viewer(self.grid.currentItem()))
        menu.addAction(view)
        menu.exec(self.grid.viewport().mapToGlobal(pos))

    # --- photos --------------------------------------------------------------------------------

    def _on_group_changed(self, _item: QTreeWidgetItem | None, _previous) -> None:
        self._show_current()

    def _show_current(self) -> None:
        self.grid.clear()
        self._items.clear()
        item = self.tree.currentItem()
        if item is None or self.grouping is None or self.analysis is None:
            self._update_actions()
            return
        key = item.data(0, GROUP_ROLE)
        if key.startswith("trip:"):
            trip = next(t for t in self.grouping.trips if t.id == key[5:])
            self.header.setText(
                f"<b>{html.escape(trip.folder)}</b><br>{html.escape(trip.reason)}<br>"
                f"Name: {html.escape(trip.name_reason)}<br>"
                "Select an event inside the trip to see its photos."
            )
            self._update_actions()
            return
        group = self.grouping.group(key)
        where = f"<br>Centre of GPS points: {group.lat:.4f}, {group.lon:.4f}" if group.lat else ""
        self.header.setText(
            f"<b>{html.escape(group.folder)}</b> · {KIND_LABEL.get(group.kind, group.kind)} · "
            f"{len(group.paths)} photos{' · ' + _dates(group) if group.start else ''}{where}<br>"
            f"Why together: {html.escape(group.reason)}<br>"
            + (f"Name: {html.escape(group.name_reason)}<br>" if group.name_reason else "")
            + "Hover a photo for its reason; tinted photos are ones to check. Drag photos onto "
            "a folder to move them; double-click to zoom."
        )
        records = self.analysis.record_by_path()
        for path in group.paths:
            record = records.get(path)
            assignment = self.grouping.assignments.get(path)
            low = assignment is not None and assignment.confidence < LOW_CONFIDENCE
            if self.check_only.isChecked() and not low:
                continue
            name = Path(path).name
            item = QListWidgetItem(name if len(name) <= 22 else name[:20] + "…")
            item.setData(PATH_ROLE, path)
            tip = record.rel_path if record else path
            if assignment:
                tip += f"\n{assignment.reason}\nConfidence: {assignment.confidence:.2f}"
            item.setToolTip(tip)
            if low:
                item.setBackground(QBrush(CHECK_TINT))
            self.grid.addItem(item)
            self._items[path] = item
            self._set_icon(item, path)
        self._update_actions()

    def _set_icon(self, item: QListWidgetItem, path: str) -> None:
        image = self.thumbs.get(path, THUMB)
        if image is not None and not image.isNull():
            item.setIcon(QIcon(QPixmap.fromImage(image)))

    def _on_thumb(self, path: str, side: int) -> None:
        item = self._items.get(path)
        if item is not None and side == THUMB:
            self._set_icon(item, path)

    def _open_viewer(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        paths = [self.grid.item(i).data(PATH_ROLE) for i in range(self.grid.count())]
        ImageViewer(paths, paths.index(item.data(PATH_ROLE)), self).exec()


class ExportDialog(QDialog):
    """Dry run: shows exactly what will be written before anything is copied."""

    def __init__(
        self,
        analysis: AnalysisResult,
        grouping: GroupingResult,
        settings: ExportSettings,
        default_folder: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.analysis, self.grouping, self.settings = analysis, grouping, settings
        self.plan: ExportPlan | None = None
        self.setWindowTitle("Export copies: preview")
        self.resize(820, 600)

        self.folder = QLineEdit(default_folder)
        self.folder.setPlaceholderText("Choose a new or empty folder for the sorted copies")
        self.folder.editingFinished.connect(self.refresh)
        browse = QPushButton("Choose…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(QLabel("Output folder:"))
        row.addWidget(self.folder, 1)
        row.addWidget(browse)

        self.skip_dups = QCheckBox("Copy only one file from each set of exact duplicates")
        self.skip_dups.setChecked(settings.skip_extra_exact_copies)
        self.skip_dups.toggled.connect(self.refresh)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.folders = QListWidget()

        buttons = QDialogButtonBox()
        self.go = buttons.addButton("Copy", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(row)
        layout.addWidget(self.skip_dups)
        layout.addWidget(self.summary)
        layout.addWidget(QLabel("Folders that will be created or filled:"))
        layout.addWidget(self.folders, 1)
        layout.addWidget(
            QLabel(
                "Originals are only read: nothing is moved, renamed or changed. Existing files "
                "are never overwritten. A manifest is saved in the output folder, and "
                "File → Undo an export removes exactly the copies made."
            )
        )
        layout.addWidget(buttons)
        self.refresh()

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Output folder", self.folder.text())
        if folder:
            self.folder.setText(folder)
            self.refresh()

    def export_settings(self) -> ExportSettings:
        return replace(self.settings, skip_extra_exact_copies=self.skip_dups.isChecked())

    def refresh(self) -> None:
        self.plan = None
        self.folders.clear()
        self.go.setEnabled(False)
        text = self.folder.text().strip()
        if not text:
            self.summary.setText("Choose an output folder to see the preview.")
            return
        try:
            plan = plan_export(self.analysis, self.grouping, Path(text), self.export_settings())
        except (ExportError, OSError) as exc:
            self.summary.setText(
                f"<span style='color:#b3261e'><b>{html.escape(str(exc))}</b></span>"
            )
            return
        self.plan = plan
        counts: dict[str, int] = {}
        for e in plan.entries:
            counts[e.status] = counts.get(e.status, 0) + 1
        lines = [
            f"<b>{len(plan.to_copy)} files ({format_bytes(plan.total_bytes)}) will be copied</b>"
            f" into {len(plan.folders())} folders."
        ]
        if plan.already_copied:
            lines.append(
                f"{len(plan.already_copied)} files were copied by an earlier run and are kept."
            )
        if counts.get("skipped_duplicate"):
            lines.append(f"{counts['skipped_duplicate']} extra exact copies will not be copied.")
        not_copied = sum(counts.get(k, 0) for k in ("unreadable", "video", "unsupported"))
        if not_copied:
            lines.append(
                f"{not_copied} unreadable, video or unsupported files are listed in the "
                "manifest only."
            )
        self.summary.setText("<br>".join(lines))
        for folder, n in plan.folders().items():
            self.folders.addItem(f"{folder}    ({n})")
        self.go.setText(f"Copy {len(plan.to_copy)} files")
        self.go.setEnabled(bool(plan.to_copy))


def confirm_undo(plan: UndoPlan, parent: QWidget) -> bool:
    lines = [
        f"Remove {len(plan.files)} copies ({format_bytes(plan.total_bytes)}) made by the export "
        f"in:\n{plan.output_root}",
        "",
        "Only files the app created and that are unchanged are removed; folders are removed "
        "only if empty. Your original photos are not touched.",
    ]
    if plan.changed:
        lines.append(f"\n{len(plan.changed)} copies were changed after export and will be kept.")
    if plan.missing:
        lines.append(f"{plan.missing} copies are already gone.")
    answer = QMessageBox.question(
        parent,
        "Undo export?",
        "\n".join(lines),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Cancel,
    )
    return answer == QMessageBox.StandardButton.Yes
