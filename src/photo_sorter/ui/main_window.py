"""Main window: choose a folder, scan it, read the metadata report and review duplicates."""

from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSettings, QSortFilterProxyModel, Qt
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableView,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from photo_sorter import APP_ID, APP_NAME, __version__
from photo_sorter.config import Settings
from photo_sorter.core import paths
from photo_sorter.core.duplicates import label_by_path
from photo_sorter.core.models import AnalysisResult, FileProblem, PhotoRecord
from photo_sorter.core.report import format_bytes, summarize, write_csv, write_json
from photo_sorter.ui.duplicate_review import DuplicateReviewWidget
from photo_sorter.ui.workers import AnalysisWorker, ThumbnailLoader

TIME_SOURCE_TEXT = {
    "exif_original": "EXIF capture time",
    "exif_digitized": "EXIF digitised time",
    "exif_datetime": "EXIF file time (may be an edit time)",
    "filename": "Camera-style file name",
    "filename_screenshot": "Screenshot file name",
    "filename_whatsapp": "WhatsApp file name (often the sending date)",
    "filename_generic": "Date found in file name",
    "file_mtime": "File modified time (often the copy date)",
    "none": "No date",
}


class RecordTableModel(QAbstractTableModel):
    COLUMNS = (
        "File", "Folder", "Captured", "Time source", "Confidence", "GPS", "Resolution",
        "Size", "Duplicate",
    )  # fmt: skip

    def __init__(self) -> None:
        super().__init__()
        self.records: list[PhotoRecord] = []
        self.labels: dict[str, str] = {}

    def set_records(self, records: list[PhotoRecord], labels: dict[str, str]) -> None:
        self.beginResetModel()
        self.records, self.labels = records, labels
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self.records)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self.COLUMNS)

    def headerData(self, section: int, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.COLUMNS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        r = self.records[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.ToolTipRole:
            return r.path
        if role == Qt.ItemDataRole.UserRole:  # sort keys
            return (
                r.rel_path, r.rel_path, r.captured_at.isoformat() if r.captured_at else "",
                r.time_source.value, r.time_confidence.score, int(r.has_gps), r.pixels, r.size,
                self.labels.get(r.path, ""),
            )[col]  # fmt: skip
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        path = Path(r.rel_path)
        if col == 0:
            return path.name
        if col == 1:
            return "" if str(path.parent) == "." else str(path.parent)
        if col == 2:
            return r.captured_at.strftime("%Y-%m-%d %H:%M") if r.captured_at else ""
        if col == 3:
            return TIME_SOURCE_TEXT.get(r.time_source.value, r.time_source.value)
        if col == 4:
            return r.time_confidence.value.replace("_", " ")
        if col == 5:
            return f"{r.gps_lat:.4f}, {r.gps_lon:.4f}" if r.has_gps else ""
        if col == 6:
            return f"{r.width} x {r.height}"
        if col == 7:
            return format_bytes(r.size)
        return self.labels.get(r.path, "")


class ProblemTableModel(QAbstractTableModel):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[tuple[str, FileProblem]] = []

    def set_rows(self, rows: list[tuple[str, FileProblem]]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else 3

    def headerData(self, section: int, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return ("Kind", "File", "Reason")[section]
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        kind, problem = self.rows[index.row()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return problem.path
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.UserRole):
            return (kind, problem.rel_path, problem.reason)[index.column()]
        return None


def _table(model: QAbstractTableModel) -> QTableView:
    proxy = QSortFilterProxyModel()
    proxy.setSourceModel(model)
    proxy.setSortRole(Qt.ItemDataRole.UserRole)
    view = QTableView()
    view.setModel(proxy)
    view.setSortingEnabled(True)
    view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
    view.setAlternatingRowColors(True)
    view.verticalHeader().setVisible(False)
    view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    view.horizontalHeader().setStretchLastSection(True)
    view._proxy = proxy  # keep a reference
    return view


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self.settings = settings
        self.result: AnalysisResult | None = None
        self.worker: AnalysisWorker | None = None
        self.qsettings = QSettings(APP_ID, APP_ID)
        self.thumbs = ThumbnailLoader(self)
        self.setWindowTitle(APP_NAME)
        self.resize(1280, 820)

        self.folder_edit = QLineEdit(self.qsettings.value("last_folder", "", str))
        self.folder_edit.setPlaceholderText("Choose a folder of photos")
        self.folder_edit.setReadOnly(True)
        choose = QPushButton("Choose folder…")
        choose.clicked.connect(self.choose_folder)
        self.scan_button = QPushButton("Scan")
        self.scan_button.setDefault(True)
        self.scan_button.clicked.connect(self.start_scan)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_scan)
        top = QHBoxLayout()
        top.addWidget(QLabel("Folder:"))
        top.addWidget(self.folder_edit, 1)
        top.addWidget(choose)
        top.addWidget(self.scan_button)
        top.addWidget(self.cancel_button)

        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.setFormat("Ready")
        self.progress.setValue(0)

        self.summary = QTextBrowser()
        self.summary.setOpenExternalLinks(False)
        self.summary.setHtml(self._welcome_html())
        self.record_model = RecordTableModel()
        self.record_view = _table(self.record_model)
        self.problem_model = ProblemTableModel()
        self.problem_view = _table(self.problem_model)
        self.duplicates = DuplicateReviewWidget(self.thumbs)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.summary, "Summary")
        self.tabs.addTab(self.record_view, "Metadata")
        self.tabs.addTab(self.problem_view, "Skipped and unreadable")
        self.tabs.addTab(self.duplicates, "Duplicates")

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.addLayout(top)
        layout.addWidget(self.progress)
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(central)
        self._build_menu()
        self.statusBar().showMessage("Originals are never moved, renamed or modified.")

    # --- menu ---------------------------------------------------------------------------

    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        open_action = QAction("Choose folder…", self, shortcut=QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self.choose_folder)
        self.save_csv = QAction("Save metadata report (CSV)…", self)
        self.save_csv.triggered.connect(lambda: self.save_report("csv"))
        self.save_json = QAction("Save full report (JSON)…", self)
        self.save_json.triggered.connect(lambda: self.save_report("json"))
        rescan = QAction("Scan again without cache", self)
        rescan.triggered.connect(lambda: self.start_scan(use_cache=False))
        quit_action = QAction("Quit", self, shortcut=QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        for action in (
            open_action,
            None,
            self.save_csv,
            self.save_json,
            None,
            rescan,
            None,
            quit_action,
        ):
            if action is None:
                file_menu.addSeparator()
            else:
                file_menu.addAction(action)
        self.save_csv.setEnabled(False)
        self.save_json.setEnabled(False)

        help_menu = self.menuBar().addMenu("&Help")
        demo = QAction("Create demo folder…", self)
        demo.triggered.connect(self.create_demo)
        about = QAction(f"About {APP_NAME}", self)
        about.triggered.connect(self.show_about)
        help_menu.addAction(demo)
        help_menu.addAction(about)

    # --- actions ------------------------------------------------------------------------

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Choose a folder of photos", self.folder_edit.text()
        )
        if folder:
            self.folder_edit.setText(folder)
            self.qsettings.setValue("last_folder", folder)

    def start_scan(self, use_cache: bool = True) -> None:
        folder = self.folder_edit.text()
        if not folder or not Path(folder).is_dir():
            self.choose_folder()
            folder = self.folder_edit.text()
            if not folder:
                return
        self.thumbs.clear()
        self.worker = AnalysisWorker(Path(folder), self.settings, use_cache=use_cache)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished_ok.connect(self._on_result)
        self.worker.failed.connect(self._on_failed)
        self.worker.finished.connect(self._on_worker_finished)
        self.scan_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.progress.setRange(0, 0)
        self.progress.setFormat("Scanning…")
        self.worker.start()

    def cancel_scan(self) -> None:
        if self.worker:
            self.worker.cancel()
            self.cancel_button.setEnabled(False)
            self.progress.setFormat("Cancelling… (finished files are cached; scan again to resume)")

    def _on_progress(self, done: int, total: int, message: str) -> None:
        if total <= 0:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, total)
            self.progress.setValue(done)
        self.progress.setFormat(f"{message}  (%p%)" if total else message)

    def _on_result(self, result: AnalysisResult) -> None:
        self.result = result
        records = result.record_by_path()
        labels = label_by_path(result.duplicate_sets)
        self.record_model.set_records(result.records, labels)
        self.record_view.resizeColumnsToContents()
        self.record_view.sortByColumn(1, Qt.SortOrder.AscendingOrder)
        problems = (
            [("Unreadable", p) for p in result.unreadable]
            + [("Video (skipped)", p) for p in result.videos]
            + [("Unsupported", p) for p in result.unsupported]
        )
        self.problem_model.set_rows(problems)
        self.problem_view.resizeColumnsToContents()
        self.duplicates.set_data(result.duplicate_sets, records)
        self.summary.setHtml(self._summary_html(result))
        self.save_csv.setEnabled(True)
        self.save_json.setEnabled(True)
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        state = "Cancelled" if result.cancelled else "Done"
        self.progress.setFormat(
            f"{state}: {len(result.records)} photos in {result.seconds:.1f} s "
            f"({result.cache_hits} from cache)"
        )

    def _on_failed(self, message: str) -> None:
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setFormat("Failed")
        QMessageBox.critical(self, "Scan failed", message)

    def _on_worker_finished(self) -> None:
        self.scan_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.worker = None

    def save_report(self, kind: str) -> None:
        if not self.result:
            return
        default = str(Path.home() / f"metadata_report.{kind}")
        target, _ = QFileDialog.getSaveFileName(self, "Save report", default, f"*.{kind}")
        if not target:
            return
        try:
            (write_csv if kind == "csv" else write_json)(self.result, target)
        except OSError as exc:
            QMessageBox.critical(self, "Could not save", str(exc))
            return
        self.statusBar().showMessage(f"Report saved to {target}", 8000)

    def create_demo(self) -> None:
        from photo_sorter.demo import make_demo_folder

        parent = QFileDialog.getExistingDirectory(self, "Where should the demo folder go?")
        if not parent:
            return
        target = Path(parent) / "photo_sorter_demo"
        if target.exists():
            QMessageBox.warning(
                self, "Already exists", f"{target} already exists. Choose another place."
            )
            return
        make_demo_folder(target)
        self.folder_edit.setText(str(target))
        self.statusBar().showMessage(f"Demo folder created at {target}. Press Scan.", 10000)

    def show_about(self) -> None:
        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"<b>{APP_NAME} {__version__}</b><br>Sorts photos into trips and events, fully "
            "offline. No photo or metadata leaves this computer.<br><br>"
            f"Settings file: {html.escape(str(paths.config_file()))}<br>"
            f"Label list: {html.escape(str(paths.labels_file()))}<br>"
            f"Cache: {html.escape(str(paths.cache_dir()))}<br>"
            f"Logs: {html.escape(str(paths.log_dir()))}<br><br>MIT licence.",
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.worker:
            self.worker.cancel()
            self.worker.wait(5000)
        event.accept()

    # --- HTML ---------------------------------------------------------------------------

    @staticmethod
    def _welcome_html() -> str:
        return (
            f"<h2>{APP_NAME}</h2><p>Choose a folder and press <b>Scan</b>. Step 1 reads every "
            "photo's date and location, reports files it cannot read, and finds exact "
            "duplicates and similar photos for you to review.</p>"
            "<p>Your original files are never moved, renamed or changed. Duplicates are only "
            "removed if you select them and confirm, and they go to the Trash.</p>"
            "<p>No photos? Use <i>Help → Create demo folder</i>.</p>"
        )

    @staticmethod
    def _summary_html(result: AnalysisResult) -> str:
        s = summarize(result)
        n = max(s.images, 1)

        def pct(x: int) -> str:
            return f"{x} ({100 * x / n:.0f}%)"

        source_rows = "".join(
            f"<tr><td>{TIME_SOURCE_TEXT[k]}</td><td align=right>{pct(v)}</td></tr>"
            for k, v in s.time_sources.items()
            if v
        )
        conf_rows = "".join(
            f"<tr><td>{k.replace('_', ' ')}</td><td align=right>{pct(v)}</td></tr>"
            for k, v in s.time_confidence.items()
            if v
        )
        cancelled = (
            "<p><b>The scan was cancelled. Scan again to resume.</b></p>"
            if result.cancelled
            else ""
        )

        def rows(items: list[tuple[str, str]]) -> str:
            cells = "".join(f"<tr><td>{k}</td><td align=right>{v}</td></tr>" for k, v in items)
            return f"<table cellpadding=4>{cells}</table>"

        overview = rows(
            [
                ("Photos read", f"<b>{s.images}</b>"),
                ("Unreadable files", str(s.unreadable)),
                ("Videos (skipped)", str(s.videos)),
                ("Other unsupported files", str(s.unsupported)),
                ("Photos with GPS", pct(s.with_gps)),
                ("Time taken", f"{s.seconds:.1f} s ({s.cache_hits} from cache)"),
            ]
        )
        duplicates = rows(
            [
                ("Exact duplicate sets", f"{s.exact_sets} ({s.exact_files} files)"),
                ("Similar photo sets", f"{s.similar_sets} ({s.similar_files} files)"),
                ("Space used by extra exact copies", format_bytes(s.reclaimable_bytes)),
            ]
        )
        return (
            f"<h2>{html.escape(result.root)}</h2>{cancelled}{overview}"
            f"<h3>Where capture times came from</h3><table cellpadding=4>{source_rows}</table>"
            f"<h3>How reliable the times are</h3><table cellpadding=4>{conf_rows}</table>"
            f"<h3>Duplicates</h3>{duplicates}"
            "<p>Open the <b>Duplicates</b> tab to review them. "
            "Nothing is selected for deletion.</p>"
        )
