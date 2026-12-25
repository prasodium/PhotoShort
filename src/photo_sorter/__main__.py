"""Entry point. With no arguments the desktop app opens; subcommands run headless.

photo-sorter                      open the app
photo-sorter scan FOLDER          step 1 without the interface (for benchmarks and CI)
photo-sorter export FOLDER OUT    group and copy (shows a dry run unless --yes)
photo-sorter undo OUT             remove the copies an export made (dry run unless --yes)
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


def _progress(done: int, total: int, message: str) -> None:
    if total and (done == total or done % 100 == 0):
        print(f"\r{message} ({done}/{total})", end="", file=sys.stderr, flush=True)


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
    result = analyze_folder(args.folder, _settings(), cache=cache, progress=_progress)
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


def run_export(args: argparse.Namespace) -> int:
    from dataclasses import replace

    from photo_sorter.core import paths
    from photo_sorter.core.cache import AnalysisCache
    from photo_sorter.core.export import ExportError, execute_export, plan_export
    from photo_sorter.core.grouping import group_photos
    from photo_sorter.core.pipeline import analyze_folder
    from photo_sorter.core.report import format_bytes

    settings = _settings()
    cache = None if args.no_cache else AnalysisCache(paths.analysis_cache_file())
    analysis = analyze_folder(args.folder, settings, cache=cache)
    grouping = group_photos(analysis.records, analysis.duplicate_sets, settings)
    export_settings = settings.export
    if args.keep_exact_copies:
        export_settings = replace(export_settings, skip_extra_exact_copies=False)
    try:
        plan = plan_export(analysis, grouping, args.output, export_settings)
    except ExportError as exc:
        print(f"Cannot export: {exc}", file=sys.stderr)
        return 2
    print(f"{len(analysis.records)} photos -> {len(grouping.groups)} folders "
          f"({len(grouping.trips)} trips). Plan for {plan.output_root}:")  # fmt: skip
    for folder, count in plan.folders().items():
        print(f"  {folder}  ({count})")
    print(f"{len(plan.to_copy)} files to copy ({format_bytes(plan.total_bytes)}), "
          f"{len(plan.already_copied)} already copied.")  # fmt: skip
    if not args.yes:
        print("Dry run only. Add --yes to copy.")
        return 0
    report = execute_export(
        plan, grouping, verify=settings.export.verify_copies, progress=_progress
    )
    print(file=sys.stderr)
    print(f"Copied {report.copied} files ({format_bytes(report.bytes_copied)}) in "
          f"{report.seconds:.1f} s; {len(report.failed)} failed.")  # fmt: skip
    print(f"Manifest: {report.manifest_path}")
    for path, why in report.failed[:20]:
        print(f"  not copied: {path}: {why}")
    return 1 if report.failed else 0


def run_undo(args: argparse.Namespace) -> int:
    from photo_sorter.core.export import ExportError, execute_undo, plan_undo

    try:
        plan = plan_undo(args.output)
    except ExportError as exc:
        print(exc, file=sys.stderr)
        return 2
    print(f"{len(plan.files)} copies to remove, {len(plan.changed)} changed copies kept, "
          f"{plan.missing} already gone.")  # fmt: skip
    if not args.yes:
        print("Dry run only. Add --yes to remove them.")
        return 0
    report = execute_undo(plan, confirmed=True)
    print(f"Removed {report.removed} files and {report.removed_dirs} folders; "
          f"kept {len(report.kept)}.")  # fmt: skip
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

    export = sub.add_parser("export", help="group a folder and copy it into OUTPUT")
    export.add_argument("folder", type=Path)
    export.add_argument("output", type=Path)
    export.add_argument("--yes", action="store_true", help="copy (default is a dry run)")
    export.add_argument("--keep-exact-copies", action="store_true", help="copy every exact copy")
    export.add_argument("--no-cache", action="store_true", help="ignore the analysis cache")

    undo = sub.add_parser("undo", help="remove the copies an export made")
    undo.add_argument("output", type=Path)
    undo.add_argument("--yes", action="store_true", help="remove (default is a dry run)")

    demo = sub.add_parser("make-demo", help="write the synthetic demo folder")
    demo.add_argument("folder", type=Path)
    args = parser.parse_args(argv)

    from photo_sorter.core.paths import setup_logging

    setup_logging(logging.DEBUG if args.verbose else logging.INFO)
    logging.getLogger().handlers[1].setLevel(logging.WARNING)  # keep the console quiet
    if args.command is None:
        return run_gui()
    if args.command == "scan":
        return run_scan(args)
    if args.command == "export":
        return run_export(args)
    if args.command == "undo":
        return run_undo(args)
    from photo_sorter.demo import make_demo_folder

    print(make_demo_folder(args.folder).resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
