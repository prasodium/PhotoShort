"""Entry point. With no arguments the desktop app opens; subcommands run headless.

photo-sorter                      open the app
photo-sorter scan FOLDER          step 1 without the interface (for benchmarks and CI)
photo-sorter make-demo FOLDER     write the synthetic demo folder
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from photo_sorter import APP_NAME, __version__


def _settings():
    from photo_sorter.config import load_settings
    from photo_sorter.core import paths

    return load_settings(paths.config_file(), paths.labels_file())


def run_gui() -> int:
    from PySide6.QtWidgets import QApplication

    from photo_sorter.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    window = MainWindow(_settings())
    window.show()
    return app.exec()


def run_scan(args: argparse.Namespace) -> int:
    from photo_sorter.core import paths
    from photo_sorter.core.cache import AnalysisCache
    from photo_sorter.core.pipeline import analyze_folder
    from photo_sorter.core.report import format_bytes, summarize, write_csv, write_json

    cache = None if args.no_cache else AnalysisCache(args.cache or paths.analysis_cache_file())

    def progress(done: int, total: int, message: str) -> None:
        if total and (done == total or done % 100 == 0):
            print(f"\r{message} ({done}/{total})", end="", file=sys.stderr, flush=True)

    result = analyze_folder(args.folder, _settings(), cache=cache, progress=progress)
    print(file=sys.stderr)
    s = summarize(result)
    print(f"Photos: {s.images}  unreadable: {s.unreadable}  videos: {s.videos}  "
          f"unsupported: {s.unsupported}  with GPS: {s.with_gps}")  # fmt: skip
    print("Time sources: " + ", ".join(f"{k}={v}" for k, v in s.time_sources.items() if v))
    print(f"Exact sets: {s.exact_sets} ({s.exact_files} files, "
          f"{format_bytes(s.reclaimable_bytes)} in extra copies)  "
          f"similar sets: {s.similar_sets} ({s.similar_files} files)")  # fmt: skip
    print(f"Time: {result.seconds:.1f} s ({result.cache_hits} from cache)")
    if args.csv:
        write_csv(result, args.csv)
    if args.json:
        write_json(result, args.json)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="photo-sorter", description=f"{APP_NAME} {__version__}")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command")
    scan = sub.add_parser("scan", help="scan a folder without the interface")
    scan.add_argument("folder", type=Path)
    scan.add_argument("--csv", type=Path, help="write the per-file metadata report")
    scan.add_argument("--json", type=Path, help="write the full report with duplicate sets")
    scan.add_argument("--no-cache", action="store_true", help="ignore and do not fill the cache")
    scan.add_argument("--cache", type=Path, help="use this cache file instead of the default")
    demo = sub.add_parser("make-demo", help="write the synthetic demo folder")
    demo.add_argument("folder", type=Path)
    args = parser.parse_args(argv)

    from photo_sorter.core.paths import setup_logging

    setup_logging(logging.DEBUG if args.verbose else logging.INFO)
    if args.command is None:
        logging.getLogger().handlers[1].setLevel(logging.WARNING)  # quiet console for the app
        return run_gui()
    if args.command == "scan":
        logging.getLogger().handlers[1].setLevel(logging.WARNING)
        return run_scan(args)
    from photo_sorter.demo import make_demo_folder

    print(make_demo_folder(args.folder).resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
