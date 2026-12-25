"""Zoomable full-size viewer. Arrow keys step through the photos of a duplicate set."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QKeyEvent, QPainter, QPixmap, QWheelEvent
from PySide6.QtWidgets import (
    QDialog,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from photo_sorter.core import imaging
from photo_sorter.ui.workers import pil_to_qimage


class ZoomView(QGraphicsView):
    def __init__(self) -> None:
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self._item = QGraphicsPixmapItem()
        self._item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.scene().addItem(self._item)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(Qt.GlobalColor.darkGray)

    def set_pixmap(self, pixmap: QPixmap) -> None:
        self._item.setPixmap(pixmap)
        self.scene().setSceneRect(self._item.boundingRect())
        self.fit()

    def fit(self) -> None:
        self.resetTransform()
        self.fitInView(self._item, Qt.AspectRatioMode.KeepAspectRatio)

    def actual_size(self) -> None:
        self.resetTransform()

    def wheelEvent(self, event: QWheelEvent) -> None:
        factor = 1.25 if event.angleDelta().y() > 0 else 0.8
        self.scale(factor, factor)


class ImageViewer(QDialog):
    def __init__(self, paths: list[str], index: int = 0, parent=None) -> None:
        super().__init__(parent)
        self.paths = paths
        self.index = index
        self.resize(1100, 800)
        self.view = ZoomView()
        self.caption = QLabel()
        self.caption.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        buttons = QHBoxLayout()
        for text, slot, tip in (
            ("Previous", lambda: self.step(-1), "Left arrow"),
            ("Next", lambda: self.step(1), "Right arrow"),
            ("Fit", self.view.fit, "F"),
            ("100%", self.view.actual_size, "1"),
        ):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(slot)
            buttons.addWidget(button)
        buttons.addStretch()
        buttons.addWidget(QLabel("Scroll to zoom, drag to pan"))

        layout = QVBoxLayout(self)
        layout.addWidget(self.caption)
        layout.addWidget(self.view, 1)
        layout.addLayout(buttons)
        self.show_current()

    def show_current(self) -> None:
        path = self.paths[self.index]
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            image = imaging.load_preview(path)
            self.view.set_pixmap(QPixmap.fromImage(pil_to_qimage(image)))
            text = (
                f"{self.index + 1} of {len(self.paths)}  ·  {path}  ·  {image.width}x{image.height}"
            )
        except Exception as exc:  # noqa: BLE001 - show the reason instead of crashing
            self.view.set_pixmap(QPixmap())
            text = f"Cannot open {path}: {exc}"
        finally:
            QGuiApplication.restoreOverrideCursor()
        self.caption.setText(text)
        self.setWindowTitle(Path(path).name)

    def step(self, delta: int) -> None:
        self.index = (self.index + delta) % len(self.paths)
        self.show_current()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.view.fit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Left:
            self.step(-1)
        elif key == Qt.Key.Key_Right:
            self.step(1)
        elif key == Qt.Key.Key_F:
            self.view.fit()
        elif key == Qt.Key.Key_1:
            self.view.actual_size()
        else:
            super().keyPressEvent(event)
