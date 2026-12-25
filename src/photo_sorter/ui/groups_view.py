"""Groups tab (step 2 preview) and the export and undo dialogs.

The full review app with rename, merge, split and move arrives in step 5.
"""

from __future__ import annotations

import html
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from photo_sorter.config.settings import ExportSettings
from photo_sorter.core.export import ExportError, ExportPlan, UndoPlan, plan_export
from photo_sorter.core.models import AnalysisResult, Group, GroupingResult, GroupKind
from photo_sorter.core.report import format_bytes
from photo_sorter.ui.image_viewer import ImageViewer
from photo_sorter.ui.workers import ThumbnailLoader

THUMB = 150
GROUP_ROLE = Qt.ItemDataRole.UserRole
PATH_ROLE = Qt.ItemDataRole.UserRole + 1
KIND_LABEL = {
    GroupKind.EVENT: "Event",
    GroupKind.OTHER: "Small occasions",
    GroupKind.SCREENSHOTS: "Screenshots",
    GroupKind.REVIEW: "Needs review",
}


def _dates(group: Group) -> str:
    if not group.start:
        return ""
    if group.end and group.end.date() != group.start.date():
        return f"{group.start:%Y-%m-%d} to {group.end:%Y-%m-%d}"
    return f"{group.start:%Y-%m-%d}"


class GroupsWidget(QWidget):
    export_requested = Signal()

    def __init__(self, thumbs: ThumbnailLoader, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.thumbs = thumbs
        self.grouping: GroupingResult | None = None
        self.analysis: AnalysisResult | None = None
        self._items: dict[str, QListWidgetItem] = {}

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Folder", "Photos", "Dates", "GPS"])
        self.tree.currentItemChanged.connect(self._on_group_changed)
        self.tree.setMinimumWidth(420)

        self.header = QLabel("Scan a folder to see how its photos would be grouped.")
        self.header.setWordWrap(True)
        self.header.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.grid = QListWidget()
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setIconSize(QSize(THUMB, THUMB))
        self.grid.setGridSize(QSize(THUMB + 24, THUMB + 44))
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setWordWrap(True)
        self.grid.itemDoubleClicked.connect(self._open_viewer)
        thumbs.ready.connect(self._on_thumb)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.addWidget(self.header)
        right_layout.addWidget(self.grid, 1)
        splitter = QSplitter()
        splitter.addWidget(self.tree)
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)

        self.status = QLabel()
        self.export_button = QPushButton("Export copies…")
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self.export_requested.emit)
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.export_button)

        layout = QVBoxLayout(self)
        layout.addWidget(splitter, 1)
        layout.addLayout(bottom)

    def set_data(self, analysis: AnalysisResult, grouping: GroupingResult) -> None:
        self.analysis, self.grouping = analysis, grouping
        self.tree.clear()
        trip_items: dict[str, QTreeWidgetItem] = {}
        for trip in grouping.trips:
            count = sum(len(grouping.group(g).paths) for g in trip.event_ids)
            item = QTreeWidgetItem(
                [trip.folder, str(count), f"{trip.start:%Y-%m-%d} to {trip.end:%Y-%m-%d}", ""]
            )
            item.setToolTip(0, trip.reason)
            item.setData(0, GROUP_ROLE, f"trip:{trip.id}")
            trip_items[trip.id] = item
        added_trips: set[str] = set()
        for group in grouping.groups:
            name = group.folder.split("/")[-1]
            gps = f"{group.gps_count}" if group.gps_count else ""
            item = QTreeWidgetItem([name, str(len(group.paths)), _dates(group), gps])
            item.setData(0, GROUP_ROLE, group.id)
            item.setToolTip(0, group.reason)
            if group.trip_id:
                parent = trip_items[group.trip_id]
                if group.trip_id not in added_trips:
                    self.tree.addTopLevelItem(parent)
                    added_trips.add(group.trip_id)
                parent.addChild(item)
                parent.setExpanded(True)
            else:
                self.tree.addTopLevelItem(item)
        for column in range(4):
            self.tree.resizeColumnToContents(column)
        events = sum(g.kind == GroupKind.EVENT for g in grouping.groups)
        review = sum(len(g.paths) for g in grouping.groups if g.kind == GroupKind.REVIEW)
        home = (
            f"home found near {grouping.home[0]:.3f}, {grouping.home[1]:.3f}"
            if grouping.home
            else "no home location found (not enough GPS), so no trips"
        )
        self.status.setText(
            f"{events} events, {len(grouping.trips)} trips, {review} photos need review; {home}. "
            "Place names from GeoNames (offline)."
        )
        self.export_button.setEnabled(bool(grouping.groups))
        if self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))

    def _on_group_changed(self, item: QTreeWidgetItem | None, _previous) -> None:
        self.grid.clear()
        self._items.clear()
        if item is None or self.grouping is None or self.analysis is None:
            return
        key = item.data(0, GROUP_ROLE)
        if key.startswith("trip:"):
            trip = next(t for t in self.grouping.trips if t.id == key[5:])
            self.header.setText(
                f"<b>{html.escape(trip.folder)}</b><br>{html.escape(trip.reason)}<br>"
                f"Name: {html.escape(trip.name_reason)}<br>"
                "Select an event inside the trip to see its photos."
            )
            return
        group = self.grouping.group(key)
        where = f"<br>Centre of GPS points: {group.lat:.4f}, {group.lon:.4f}" if group.lat else ""
        self.header.setText(
            f"<b>{html.escape(group.folder)}</b> · {KIND_LABEL[group.kind]} · "
            f"{len(group.paths)} photos · {_dates(group)}{where}<br>"
            f"Why together: {html.escape(group.reason)}<br>"
            + (f"Name: {html.escape(group.name_reason)}<br>" if group.name_reason else "")
            + "Hover a photo for its own reason; double-click to zoom."
        )
        records = self.analysis.record_by_path()
        for path in group.paths:
            record = records.get(path)
            assignment = self.grouping.assignments.get(path)
            name = Path(path).name
            item = QListWidgetItem(name if len(name) <= 22 else name[:20] + "…")
            item.setData(PATH_ROLE, path)
            tip = record.rel_path if record else path
            if assignment:
                tip += f"\n{assignment.reason}\nConfidence: {assignment.confidence:.2f}"
            item.setToolTip(tip)
            self.grid.addItem(item)
            self._items[path] = item
            self._set_icon(item, path)

    def _set_icon(self, item: QListWidgetItem, path: str) -> None:
        image = self.thumbs.get(path, THUMB)
        if image is not None and not image.isNull():
            item.setIcon(QIcon(QPixmap.fromImage(image)))

    def _on_thumb(self, path: str, side: int) -> None:
        item = self._items.get(path)
        if item is not None and side == THUMB:
            self._set_icon(item, path)

    def _open_viewer(self, item: QListWidgetItem) -> None:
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
