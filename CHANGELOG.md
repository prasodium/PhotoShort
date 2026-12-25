# Changelog

All notable changes are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-25

First release.

### Added

- Scan a folder of mixed photos (JPEG, HEIC, PNG, WEBP, AVIF, GIF, TIFF, BMP):
  - capture time from EXIF, file names or file dates, each with a confidence level
  - GPS, camera, size, perceptual hash and sharpness
  - a report of unreadable, video and RAW files
- Duplicate review:
  - exact copies by SHA-256 and similar photos by perceptual hash, confirmed by
    embeddings
  - a suggested copy to keep
  - deletion only of photos you select and confirm, to the system Trash, with a log
- Grouping by time and GPS into events and trips, refined by visual similarity:
  - SigLIP embeddings with people masked out
  - scene-change splits and same-occasion merges
  - visual placement of undated photos, HDBSCAN clusters for the rest, and `_Review`
    for photos without enough evidence
- Screenshots, documents, receipts and memes separated into their own folders.
- Folder names `YYYY-MM_Place_Label`:
  - places from a bundled GeoNames snapshot, looked up offline and never guessed
  - labels from zero-shot classification against an editable `labels.txt`
- Review app: rename, merge, split and move, with undo and redo, highlighted doubtful
  photos, and saved review sessions.
- Safe export:
  - a dry-run preview, exclusive-create copies and SHA-256 verification
  - EXIF and timestamps preserved
  - a manifest, resume after an interruption, and an undo that removes only unchanged
    copies the app made
- Command line: `scan`, `export`, `undo`, `label-template`, `evaluate` (with `--tune`)
  and `make-demo`.
- Installers for macOS (`.dmg`), Windows (setup `.exe` and `.zip`) and Linux (`.tar.gz`).

[Unreleased]: https://github.com/prasodium/PhotoShort/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/prasodium/PhotoShort/releases/tag/v0.1.0
