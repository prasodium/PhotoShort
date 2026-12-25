"""Duplicate review: sets side by side, a suggested copy to keep, and safe deletion.

Nothing is selected by default. Exact duplicates and similar photos (bursts, resized or
edited copies) are listed separately, because similar photos may be different shots.
"""

from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from photo_sorter.core.deletion import DeletionPlan, DeletionResult, plan_deletion
from photo_sorter.core.models import DuplicateKind, DuplicateSet, PhotoRecord
from photo_sorter.core.report import format_bytes
from photo_sorter.ui.image_viewer import ImageViewer
from photo_sorter.ui.workers import DeletionWorker, ThumbnailLoader

THUMB = 260
EXACT_COLOUR = QColor("#b3261e")
SIMILAR_COLOUR = QColor("#1f5fa8")
KIND_TEXT = {
    DuplicateKind.EXACT: "Exact duplicates: the files are byte-for-byte identical.",
    DuplicateKind.SIMILAR: (
        "Similar photos: resized, recompressed or edited copies, or burst shots. "
        "They can differ (expressions, framing), so compare before deleting."
    ),
}
SET_ROLE = Qt.ItemDataRole.UserRole


def _badge(pixmap: QPixmap, text: str, colour: QColor) -> QPixmap:
    """Draw the duplicate label in the top-left corner of a thumbnail."""
    result = QPixmap(pixmap)
    painter = QPainter(result)
    font = QFont()
    font.setBold(True)
    font.setPointSize(10)
    painter.setFont(font)
    metrics = painter.fontMetrics()
    w, h = metrics.horizontalAdvance(text) + 12, metrics.height() + 6
    painter.fillRect(4, 4, w, h, colour)
    painter.setPen(Qt.GlobalColor.white)
    painter.drawText(4, 4, w, h, Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    return result


def _wrappable(text: str) -> str:
    """Escape for HTML and allow line breaks after _ - . / in long file names."""
    escaped = html.escape(text)
    for char in "_-./\\":
        escaped = escaped.replace(char, char + "&#8203;")
    return escaped


class PhotoCard(QFrame):
    """One member of a set: thumbnail with label, details and a delete checkbox."""

    toggled = Signal(str, bool)
    open_viewer = Signal(str)

    def __init__(
        self,
        record: PhotoRecord,
        label: str,
        relation: DuplicateKind,
        is_best: bool,
        selected: bool,
        trashed: bool,
        thumbs: ThumbnailLoader,
    ) -> None:
        super().__init__()
        self.record, self.label, self.relation, self.thumbs = record, label, relation, thumbs
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setFixedWidth(THUMB + 24)

        self.image = QLabel("Loading…")
        self.image.setFixedSize(THUMB, THUMB)
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setStyleSheet("background:#2b2b2b; color:#ccc;")
        self.image.setToolTip("Double-click to zoom")
        self.image.mouseDoubleClickEvent = lambda _e: self.open_viewer.emit(record.path)

        best = QLabel("Suggested copy to keep" if is_best else "")
        best.setStyleSheet("color:#1b7f3b; font-weight:bold;")

        path = Path(record.rel_path)
        when = record.captured_at.strftime("%Y-%m-%d %H:%M:%S") if record.captured_at else "unknown"
        rows = [
            ("File", path.name),
            ("Folder", str(path.parent) if str(path.parent) != "." else "(top level)"),
            ("Size", format_bytes(record.size)),
            ("Resolution", f"{record.width} x {record.height}"),
            ("Captured", f"{when} ({record.time_confidence.value} confidence)"),
            ("Sharpness", f"{record.sharpness:.0f}"),
        ]
        details = QLabel(
            "<table>"
            + "".join(
                f"<tr><td valign=top><b>{k}</b>&nbsp;</td><td>{_wrappable(v)}</td></tr>"
                for k, v in rows
            )
            + "</table>"
        )
        details.setWordWrap(True)
        details.setToolTip(record.path)
        details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.checkbox = QCheckBox("Delete this copy")
        self.checkbox.setChecked(selected)
        self.checkbox.toggled.connect(lambda on: self.toggled.emit(record.path, on))
        zoom = QPushButton("Zoom")
        zoom.clicked.connect(lambda: self.open_viewer.emit(record.path))

        bottom = QHBoxLayout()
        bottom.addWidget(self.checkbox)
        bottom.addStretch()
        bottom.addWidget(zoom)

        layout = QVBoxLayout(self)
        layout.addWidget(self.image)
        layout.addWidget(best)
        layout.addWidget(details)
        layout.addStretch()
        layout.addLayout(bottom)

        if trashed:
            self.checkbox.setChecked(False)
            self.checkbox.setEnabled(False)
            self.checkbox.setText("Moved to Trash")
            self.setEnabled(False)
        thumbs.ready.connect(self._on_thumb)
        self._show_thumb()

    def _show_thumb(self) -> None:
        image = self.thumbs.get(self.record.path, THUMB)
        if image is None:
            return
        if image.isNull():
            self.image.setText("Preview unavailable")
            return
        colour = EXACT_COLOUR if self.relation == DuplicateKind.EXACT else SIMILAR_COLOUR
        self.image.setPixmap(_badge(QPixmap.fromImage(image), self.label, colour))

    def _on_thumb(self, path: str, side: int) -> None:
        if path == self.record.path and side == THUMB:
            self._show_thumb()


class ConfirmDeletionDialog(QDialog):
    """Lists every chosen file with count and total size; warns about fully selected sets."""

    def __init__(self, plan: DeletionPlan, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Move files to Trash?")
        self.resize(720, 460)
        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                f"<b>{plan.count} file(s), {format_bytes(plan.total_bytes)} in total</b>, "
                "will be moved to the Trash (Recycle Bin on Windows). "
                "You can restore them from there. Nothing is erased permanently."
            )
        )
        for warning in plan.warnings:
            label = QLabel(f"Warning: {warning}")
            label.setStyleSheet("color:#b3261e; font-weight:bold;")
            layout.addWidget(label)
        listing = QLabel(
            "<br>".join(
                f"{f.set_id} &nbsp; {f.path} &nbsp; ({format_bytes(f.size)})" for f in plan.files
            )
        )
        listing.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        listing.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        scroll = QScrollArea()
        scroll.setWidget(listing)
        scroll.setWidgetResizable(True)
        layout.addWidget(scroll, 1)
        buttons = QDialogButtonBox()
        self.confirm_button = buttons.addButton(
            f"Move {plan.count} file(s) to Trash", QDialogButtonBox.ButtonRole.AcceptRole
        )
        cancel = buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        cancel.setDefault(True)  # Enter cancels; deleting needs a deliberate click
        cancel.setFocus()
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class DuplicateReviewWidget(QWidget):
    deleted = Signal(object)  # DeletionResult

    def __init__(self, thumbs: ThumbnailLoader, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.thumbs = thumbs
        self.sets: list[DuplicateSet] = []
        self.records: dict[str, PhotoRecord] = {}
        self.selected: set[str] = set()
        self.trashed: set[str] = set()
        self._worker: DeletionWorker | None = None
        self._current: DuplicateSet | None = None

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Set", "Files", "Size"])
        self.tree.setRootIsDecorated(True)
        self.tree.currentItemChanged.connect(self._on_set_changed)
        self.tree.setMinimumWidth(280)

        self.header = QLabel("Scan a folder to find duplicates.")
        self.header.setWordWrap(True)
        self.cards_box = QWidget()
        self.cards_layout = QHBoxLayout(self.cards_box)
        self.cards_layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        scroll = QScrollArea()
        scroll.setWidget(self.cards_box)
        scroll.setWidgetResizable(True)

        self.keep_best = QPushButton("Select all but the suggested copy")
        self.keep_best.setToolTip(
            "Selects the other copies in this set only. Review before deleting."
        )
        self.keep_best.clicked.connect(self._select_all_but_best)
        set_bar = QHBoxLayout()
        set_bar.addWidget(self.header, 1)
        set_bar.addWidget(self.keep_best)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.addLayout(set_bar)
        right_layout.addWidget(scroll, 1)

        splitter = QSplitter()
        splitter.addWidget(self.tree)
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)

        self.selection_label = QLabel()
        clear = QPushButton("Clear selection")
        clear.clicked.connect(self.clear_selection)
        self.delete_button = QPushButton("Delete selected…")
        self.delete_button.clicked.connect(self._delete_selected)
        bottom = QHBoxLayout()
        bottom.addWidget(self.selection_label, 1)
        bottom.addWidget(clear)
        bottom.addWidget(self.delete_button)

        layout = QVBoxLayout(self)
        layout.addWidget(splitter, 1)
        layout.addLayout(bottom)
        self._update_selection_label()

    # --- data ---------------------------------------------------------------------------

    def set_data(self, sets: list[DuplicateSet], records: dict[str, PhotoRecord]) -> None:
        self.sets, self.records = sets, records
        self.selected.clear()
        self.trashed.clear()
        self.tree.clear()
        for kind, title in (
            (DuplicateKind.EXACT, "Exact duplicates"),
            (DuplicateKind.SIMILAR, "Similar photos (bursts, near-duplicates)"),
        ):
            group = [s for s in sets if s.kind == kind]
            parent = QTreeWidgetItem([f"{title} ({len(group)})"])
            parent.setFlags(parent.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            colour = EXACT_COLOUR if kind == DuplicateKind.EXACT else SIMILAR_COLOUR
            parent.setForeground(0, colour)
            self.tree.addTopLevelItem(parent)
            for dup in group:
                size = sum(records[p].size for p in dup.paths if p in records)
                item = QTreeWidgetItem([dup.id, str(len(dup.members)), format_bytes(size)])
                item.setData(0, SET_ROLE, dup.id)
                parent.addChild(item)
            parent.setExpanded(True)
        self.tree.resizeColumnToContents(0)
        first = self._first_set_item()
        if first is not None:
            self.tree.setCurrentItem(first)
        else:
            self._show_set(None)
        self._update_selection_label()

    def _first_set_item(self) -> QTreeWidgetItem | None:
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            if top.childCount():
                return top.child(0)
        return None

    def _on_set_changed(self, item: QTreeWidgetItem | None, _previous) -> None:
        set_id = item.data(0, SET_ROLE) if item else None
        self._show_set(next((s for s in self.sets if s.id == set_id), None))

    def _show_set(self, dup: DuplicateSet | None) -> None:
        self._current = dup
        while self.cards_layout.count():
            widget = self.cards_layout.takeAt(0).widget()
            if widget:
                widget.hide()  # deleteLater waits for the event loop; hide now
                widget.setParent(None)
                widget.deleteLater()
        self.keep_best.setEnabled(dup is not None)
        if dup is None:
            self.header.setText(
                "No duplicates found." if not self.sets else "Choose a set on the left."
            )
            return
        self.header.setText(
            f"<b>{dup.id}</b> · {len(dup.members)} files · {KIND_TEXT[dup.kind]}<br>"
            f"Suggested copy to keep: {dup.suggestion_reason}. "
            "Nothing is selected unless you tick it."
        )
        for member in dup.members:
            record = self.records.get(member.path)
            if record is None:
                continue
            card = PhotoCard(
                record, member.label, member.relation, member.path == dup.suggested_best,
                member.path in self.selected, member.path in self.trashed, self.thumbs,
            )  # fmt: skip
            card.toggled.connect(self._on_toggled)
            card.open_viewer.connect(self._open_viewer)
            self.cards_layout.addWidget(card)

    # --- selection ----------------------------------------------------------------------

    def _on_toggled(self, path: str, on: bool) -> None:
        (self.selected.add if on else self.selected.discard)(path)
        self._update_selection_label()

    def _select_all_but_best(self) -> None:
        if self._current is None:
            return
        for path in self._current.paths:
            if path != self._current.suggested_best and path not in self.trashed:
                self.selected.add(path)
        self._show_set(self._current)
        self._update_selection_label()

    def clear_selection(self) -> None:
        self.selected.clear()
        self._show_set(self._current)
        self._update_selection_label()

    def _update_selection_label(self) -> None:
        size = sum(self.records[p].size for p in self.selected if p in self.records)
        self.selection_label.setText(
            f"{len(self.selected)} file(s) selected for deletion ({format_bytes(size)})"
        )
        self.delete_button.setEnabled(bool(self.selected) and self._worker is None)

    def _open_viewer(self, path: str) -> None:
        if self._current is None:
            return
        paths = self._current.paths
        ImageViewer(paths, paths.index(path), self).exec()

    # --- deletion -----------------------------------------------------------------------

    def _delete_selected(self) -> None:
        plan = plan_deletion(sorted(self.selected), self.sets, self.records)
        dialog = ConfirmDeletionDialog(plan, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._worker = DeletionWorker(plan, self.records)
        self._worker.finished_ok.connect(self._on_deleted)
        self._worker.failed.connect(lambda msg: QMessageBox.critical(self, "Deletion failed", msg))
        self._worker.finished.connect(self._on_worker_done)
        self.delete_button.setEnabled(False)
        self._worker.start()

    def _on_worker_done(self) -> None:
        self._worker = None
        self._update_selection_label()

    def _on_deleted(self, result: DeletionResult) -> None:
        self.trashed.update(result.trashed)
        self.selected.difference_update(result.trashed)
        message = f"{len(result.trashed)} file(s) moved to the Trash."
        if result.failed:
            lines = "\n".join(f"{p}: {reason}" for p, reason in result.failed[:20])
            message += f"\n\n{len(result.failed)} file(s) were left in place:\n{lines}"
            QMessageBox.warning(self, "Some files were not deleted", message)
        else:
            QMessageBox.information(self, "Done", message)
        self._show_set(self._current)
        self._update_selection_label()
        self.deleted.emit(result)

    def sizeHint(self) -> QSize:
        return QSize(1100, 700)
