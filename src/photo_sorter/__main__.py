"""Entry point. With no arguments the desktop app opens; subcommands run headless.

photo-sorter                      open the app
photo-sorter scan FOLDER          step 1 without the interface (for benchmarks and CI)
photo-sorter export FOLDER OUT    group and copy (shows a dry run unless --yes)
photo-sorter undo OUT             remove the copies an export made (dry run unless --yes)
photo-sorter evaluate FOLDER LABELS.csv   compare grouping methods with hand labels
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


def _visual(analysis, settings, args):
    """Run step 3 unless disabled. Returns (features, label space), or (None, None)."""
    from dataclasses import replace

    from photo_sorter.core import paths

    if args.no_visual or not settings.visual.enabled:
        return None, None
    settings = replace(settings, visual=replace(settings.visual, device=args.device))
    from photo_sorter.ml.pipeline import run_visual_stage

    cache = None if args.no_cache else paths.feature_cache_file()
    visual, _ = run_visual_stage(analysis, settings, paths.models_dir(), cache, progress=_progress)
    print(file=sys.stderr)
    run = visual.run
    print(f"Visual features: {len(visual.features)} photos in {run.seconds:.1f} s on "
          f"{run.device} ({run.cache_hits} cached); {visual.vetoed_pairs} pHash matches "
          "rejected by embeddings.")  # fmt: skip
    analysis.duplicate_sets = visual.duplicate_sets
    return visual.features, visual.labels


def run_evaluate(args: argparse.Namespace) -> int:
    import csv

    from photo_sorter.core.evaluation import (
        TABLE_HEADER,
        predicted_labels,
        score,
        visual_only_grouping,
    )
    from photo_sorter.core.grouping import group_photos
    from photo_sorter.core.pipeline import analyze_folder

    settings = _settings()
    root = args.folder.resolve()
    with open(args.labels, newline="", encoding="utf-8") as handle:
        truth = {
            str((root / row["path"]).resolve()): row["event"] for row in csv.DictReader(handle)
        }
    analysis = analyze_folder(root, settings)
    analysis.records = [r for r in analysis.records if r.path in truth]
    paths_ = [r.path for r in analysis.records]
    labels = [truth[p] for p in paths_]
    print(f"{len(paths_)} labelled photos found of {len(truth)} in {args.labels}")
    time_gps = group_photos(analysis.records, analysis.duplicate_sets, settings)
    features, label_space = _visual(analysis, settings, args)
    print(TABLE_HEADER)
    print(score("Time and GPS only", labels, predicted_labels(time_gps, paths_)).row())
    if features:
        visual = visual_only_grouping(analysis.records, features, settings)
        print(score("Embeddings only", labels, predicted_labels(visual, paths_)).row())
        combined = group_photos(
            analysis.records, analysis.duplicate_sets, settings, features, label_space
        )
        print(score("Combined", labels, predicted_labels(combined, paths_)).row())
        print("\nFolder names (combined):")
        for group in combined.groups:
            print(f"  {group.folder:55} {len(group.paths):3}  {group.name_reason}")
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
    features, label_space = _visual(analysis, settings, args)
    grouping = group_photos(
        analysis.records, analysis.duplicate_sets, settings, features, label_space
    )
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
    evaluate = sub.add_parser("evaluate", help="compare grouping methods with hand labels")
    evaluate.add_argument("folder", type=Path)
    evaluate.add_argument("labels", type=Path, help="CSV with columns path,event")
    evaluate.add_argument("--no-cache", action="store_true", help="ignore the feature cache")
    for p in (export, evaluate):
        p.add_argument("--no-visual", action="store_true", help="time and GPS only (no AI)")
        p.add_argument("--device", default="auto", help="auto, cpu, cuda or mps")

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
    if args.command == "evaluate":
        return run_evaluate(args)
    from photo_sorter.demo import make_demo_folder

    print(make_demo_folder(args.folder).resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
