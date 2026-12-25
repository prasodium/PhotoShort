"""Step 1 pipeline: scan, analyse every image in parallel, then find duplicates.

Works without any interface: progress is reported through a callback and cancellation
through a ``threading.Event``. Results are cached as they arrive, so a cancelled run
resumes where it stopped.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path

from photo_sorter.config import Settings
from photo_sorter.core import imaging
from photo_sorter.core.analysis import UnreadableImageError, analyze_file
from photo_sorter.core.cache import AnalysisCache
from photo_sorter.core.duplicates import find_duplicates
from photo_sorter.core.models import AnalysisResult, FileProblem, PhotoRecord
from photo_sorter.core.scanning import scan_folder

log = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str], None]  # (done, total, message)
_CACHE_BATCH = 64


def _problem(path: Path, root: Path, reason: str) -> FileProblem:
    return FileProblem(str(path), os.path.relpath(path, root), reason)


def analyze_folder(
    root: Path | str,
    settings: Settings,
    *,
    cache: AnalysisCache | None = None,
    progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
    exclude: Path | str | None = None,
) -> AnalysisResult:
    """Run step 1 on ``root``. Never modifies, moves or deletes any file."""
    started = time.perf_counter()
    report = progress or (lambda done, total, msg: None)
    cancel = cancel or threading.Event()
    imaging.configure(settings.analysis.max_image_pixels)

    report(0, 0, "Scanning folders")
    scan = scan_folder(
        root,
        skip_hidden=settings.scan.skip_hidden,
        follow_symlinks=settings.scan.follow_symlinks,
        exclude=exclude,
    )
    root_path = scan.root
    result = AnalysisResult(root=str(root_path))
    result.videos = [_problem(p, root_path, "Video: skipped") for p in scan.videos]
    result.unsupported = [_problem(p, root_path, "RAW format not supported yet") for p in scan.raw]
    result.unsupported += [_problem(p, root_path, "Not an image") for p in scan.other]
    result.unreadable = [_problem(p, root_path, f"Folder unreadable: {e}") for p, e in scan.errors]

    total = len(scan.images)
    todo: list[Path] = []
    for path in scan.images:
        try:
            stat = path.stat()
        except OSError as exc:
            result.unreadable.append(_problem(path, root_path, f"Cannot read file: {exc.strerror}"))
            continue
        cached = cache.get(str(path), stat.st_size, stat.st_mtime_ns) if cache else None
        if cached is not None:
            cached.rel_path = os.path.relpath(path, root_path)
            result.records.append(cached)
        else:
            todo.append(path)
    result.cache_hits = len(result.records)
    done = total - len(todo)  # cache hits plus files that could not even be opened
    report(done, total, f"{result.cache_hits} files from cache")

    workers = settings.analysis.workers or min(32, (os.cpu_count() or 4))
    pending_cache: list[PhotoRecord] = []
    side = settings.duplicates.sharpness_max_side
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="analyse") as pool:
        futures: dict[Future[PhotoRecord], Path] = {}
        queue = iter(todo)

        def submit_next() -> None:
            path = next(queue, None)
            if path is not None:
                futures[pool.submit(analyze_file, path, root_path, sharpness_side=side)] = path

        for _ in range(workers * 2):  # bounded queue keeps memory flat
            submit_next()
        while futures:
            finished, _ = wait(futures, timeout=0.2, return_when=FIRST_COMPLETED)
            for future in finished:
                path = futures.pop(future)
                try:
                    record = future.result()
                    result.records.append(record)
                    pending_cache.append(record)
                except UnreadableImageError as exc:
                    result.unreadable.append(_problem(path, root_path, str(exc)))
                except Exception as exc:  # one bad file must not stop the run
                    log.exception("Unexpected error analysing %s", path)
                    result.unreadable.append(_problem(path, root_path, f"Unexpected error: {exc}"))
                done += 1
                if not cancel.is_set():
                    submit_next()
            if cache and len(pending_cache) >= _CACHE_BATCH:
                cache.put_many(pending_cache)
                pending_cache.clear()
            if finished:
                report(done, total, f"Reading {done} of {total}")
            if cancel.is_set() and not result.cancelled:
                result.cancelled = True
                for future in list(futures):
                    if future.cancel():
                        futures.pop(future)
    if cache:
        cache.put_many(pending_cache)

    result.records.sort(key=lambda r: r.rel_path)
    result.unreadable.sort(key=lambda p: p.rel_path)
    if not result.cancelled:
        report(total, total, "Finding duplicates")
        result.duplicate_sets = find_duplicates(
            result.records,
            max_distance=settings.duplicates.phash_max_distance,
            min_contrast=settings.duplicates.min_phash_contrast,
        )
    result.seconds = time.perf_counter() - started
    log.info(
        "Analysed %d images in %.1f s (%d from cache, %d unreadable, %d duplicate sets)",
        len(result.records), result.seconds, result.cache_hits, len(result.unreadable),
        len(result.duplicate_sets),
    )  # fmt: skip
    return result
