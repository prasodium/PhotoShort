"""Background work: analysis, deletion and thumbnail loading off the interface thread."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QObject, QRunnable, QThread, QThreadPool, Signal
from PySide6.QtGui import QImage

from photo_sorter.config import Settings
from photo_sorter.core import imaging, paths
from photo_sorter.core.cache import AnalysisCache
from photo_sorter.core.deletion import DeletionPlan, execute_deletion
from photo_sorter.core.export import ExportPlan, execute_export
from photo_sorter.core.models import AnalysisResult, GroupingResult, PhotoRecord
from photo_sorter.core.pipeline import analyze_folder

log = logging.getLogger(__name__)


def pil_to_qimage(img: Image.Image) -> QImage:
    """Convert a Pillow image to a QImage that owns its pixel data."""
    rgba = img.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return qimg.copy()  # detach from the Python bytes buffer


class AnalysisWorker(QThread):
    """Runs step 1 on a folder. Cancel with ``cancel()``; cached results make it resumable."""

    progress = Signal(int, int, str)
    finished_ok = Signal(object)  # AnalysisResult
    failed = Signal(str)

    def __init__(self, root: Path, settings: Settings, use_cache: bool = True) -> None:
        super().__init__()
        self.root = root
        self.settings = settings
        self.use_cache = use_cache
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        cache = AnalysisCache(paths.analysis_cache_file()) if self.use_cache else None
        try:
            result: AnalysisResult = analyze_folder(
                self.root,
                self.settings,
                cache=cache,
                progress=self.progress.emit,
                cancel=self._cancel,
            )
            self.finished_ok.emit(result)
        except Exception as exc:  # report any failure to the window instead of crashing
            log.exception("Analysis failed")
            self.failed.emit(str(exc))
        finally:
            if cache:
                cache.close()


class DeletionWorker(QThread):
    finished_ok = Signal(object)  # DeletionResult
    failed = Signal(str)

    def __init__(self, plan: DeletionPlan, records: dict[str, PhotoRecord]) -> None:
        super().__init__()
        self.plan = plan
        self.records = records

    def run(self) -> None:
        try:
            result = execute_deletion(
                self.plan, self.records, paths.deletion_log_file(), confirmed=True
            )
            self.finished_ok.emit(result)
        except Exception as exc:  # shown to the user; the log has the traceback
            log.exception("Deletion failed")
            self.failed.emit(str(exc))


class _ThumbSignals(QObject):
    done = Signal(str, int, QImage)


class _ThumbTask(QRunnable):
    def __init__(self, path: str, side: int, signals: _ThumbSignals) -> None:
        super().__init__()
        self.path, self.side, self.signals = path, side, signals

    def run(self) -> None:
        try:
            qimg = pil_to_qimage(imaging.load_preview(self.path, self.side))
        except Exception:  # noqa: BLE001 - an unreadable thumbnail shows a placeholder
            qimg = QImage()
        self.signals.done.emit(self.path, self.side, qimg)


class ThumbnailLoader(QObject):
    """Loads thumbnails on a thread pool and keeps them in memory for the session."""

    ready = Signal(str, int)  # path, side

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._cache: dict[tuple[str, int], QImage] = {}
        self._pending: set[tuple[str, int]] = set()
        self._pool = QThreadPool(self)
        self._signals = _ThumbSignals()
        self._signals.done.connect(self._on_done)

    def get(self, path: str, side: int) -> QImage | None:
        """Return the thumbnail if loaded; otherwise start loading and return None."""
        key = (path, side)
        if key in self._cache:
            return self._cache[key]
        if key not in self._pending:
            self._pending.add(key)
            self._pool.start(_ThumbTask(path, side, self._signals))
        return None

    def _on_done(self, path: str, side: int, image: QImage) -> None:
        self._pending.discard((path, side))
        self._cache[(path, side)] = image
        self.ready.emit(path, side)

    def clear(self) -> None:
        self._cache.clear()


class ExportWorker(QThread):
    """Copies the planned files with progress and cancel."""

    progress = Signal(int, int, str)
    finished_ok = Signal(object)  # ExportReport
    failed = Signal(str)

    def __init__(self, plan: ExportPlan, grouping: GroupingResult, verify: bool) -> None:
        super().__init__()
        self.plan, self.grouping, self.verify = plan, grouping, verify
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            report = execute_export(
                self.plan, self.grouping, verify=self.verify,
                progress=self.progress.emit, cancel=self._cancel,
            )  # fmt: skip
            self.finished_ok.emit(report)
        except Exception as exc:  # shown to the user; the log has the traceback
            log.exception("Export failed")
            self.failed.emit(str(exc))


class VisualWorker(QThread):
    """Step 3: download models if needed, then compute embeddings and masks."""

    progress = Signal(int, int, str)
    finished_ok = Signal(object, object)  # VisualResult, VisionModels
    failed = Signal(str)

    def __init__(self, analysis: AnalysisResult, settings: Settings, models=None) -> None:
        super().__init__()
        self.analysis, self.settings, self.models = analysis, settings, models
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            from photo_sorter.ml.pipeline import run_visual_stage

            result, models = run_visual_stage(
                self.analysis, self.settings, paths.models_dir(), paths.feature_cache_file(),
                models=self.models, progress=self.progress.emit, cancel=self._cancel,
            )  # fmt: skip
            self.finished_ok.emit(result, models)
        except Exception as exc:  # shown to the user; grouping falls back to time and GPS
            log.exception("Visual analysis failed")
            self.failed.emit(str(exc))
