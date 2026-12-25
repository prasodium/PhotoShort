# Step 1 notes: scan, metadata, duplicates

## Changes from the suggested layout

- `src/photo_sorter/demo.py`: synthetic demo-folder generator, used by the tests,
  by CI and by *Help → Create demo folder*. It lives in the package so users can try the
  app without their own photos. Its images are generated in code (no licence issues).
- `core/analysis.py` (one-pass per-file analysis), `core/imaging.py` (decode, pHash,
  sharpness), `core/cache.py`, `core/pipeline.py`, `core/report.py`, `core/deletion.py`
  and `core/paths.py` split the `core` responsibilities into small, testable modules.
- `tests/test_architecture.py` enforces "core and ml never import ui or Qt", because
  Ruff cannot ban an import for one folder only.

## Decisions and assumptions

| Topic | Decision |
| --- | --- |
| Time fallback | EXIF DateTimeOriginal / Digitized (high) → IFD0 DateTime (medium) → camera or screenshot file name (medium) → WhatsApp file name (low) → other date in name (low) → file modified time (very low). |
| Implausible dates | Before 1990 or more than a day in the future are rejected (unset camera clocks). |
| GPS | EXIF only; (0, 0) is rejected as "no fix". |
| Exact duplicates | Same SHA-256. |
| Near-duplicates | pHash (DCT, 64 bits) Hamming distance ≤ 6, computed after EXIF rotation so rotated copies match. Embedding confirmation is a hook (`confirm_pair`) wired up in step 3. |
| Flat images | Grey-level std of the 32x32 pHash input below 8 → matched only exactly, because blank documents and solid colours collide. |
| Set membership | Connected components (single link). A long burst can chain into one set; that is intended for bursts. |
| Suggested copy | Highest resolution → sharpest → most complete metadata → largest file → name and folder that look original (not "(1)", WhatsApp, Downloads) → oldest. |
| Deletion | Only duplicate-set members; explicit confirmation; `send2trash` only; files changed since the scan are skipped; every attempt logged to `deletions.jsonl` in the user log folder. |
| Formats | JPG/JPEG/JFIF, PNG, HEIC/HEIF, WEBP, AVIF, TIFF, BMP, GIF. RAW (DNG, CR2, NEF, ARW and others) are listed as unsupported for now. |
| Concurrency | Thread pool (Pillow and OpenCV release the GIL), bounded queue, SQLite cache written in batches so cancel → scan again resumes. |
