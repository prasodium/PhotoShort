# Step 2 notes: time and GPS grouping, safe export

## New modules

| Module | Purpose |
| --- | --- |
| `core/grouping.py` | Events from time gaps and GPS jumps; home detection; trips; small-event and review handling. Pure function, writes nothing. |
| `core/geo.py` | Haversine distance, grid cells, spherical centroid. |
| `core/nonphoto.py` | Screenshot detection from name, folder and screen shape. Documents, receipts and memes need the classifier (step 3). |
| `core/naming.py` | Placeholder folder names (`2025-03-14_Event-007`, `2025-03_Trip-01`) and Windows-safe name cleaning. Step 4 adds place and label. |
| `core/export.py` | Dry-run plan, copy without overwrite, manifest, resume, undo. |
| `ui/groups_view.py` | Groups tab, export preview dialog, undo confirmation. |

## Grouping rules (starting values, tune in step 6)

| Rule | Default | Setting |
| --- | --- | --- |
| Times trusted for grouping | high and medium confidence | `events.reliable_time` |
| New event after a gap of | 6 h | `events.gap_hours` |
| New event after moving | 25 km (from the last photo with GPS in the event) | `events.gap_km` |
| Smallest stand-alone event | 3 photos; smaller ones go to `YYYY-MM_Other` | `events.min_event_photos` |
| Home | 25 km grid cell with photos on the most different days, at least 3 | `trips.home_cell_km`, `trips.home_min_days` |
| Away from home | event centre more than 50 km from home | `trips.home_radius_km` |
| Trip | 2 or more consecutive events away (or without GPS between away events), gaps under 48 h | `trips.max_gap_hours` |

- Photos without a reliable time (WhatsApp name, modified time, none) join an event only
  through a dated duplicate of themselves. All others go to `_Review`. Step 3 attaches
  them by visual similarity, as the spec requires.
- Without a detectable home there are no trips; step 3 merges neighbouring events visually.
- Times are local wall-clock times. Trips across time zones can shift by a few hours.

## Export safety

| Rule | How |
| --- | --- |
| Never touch originals | Sources are opened read-only; `tests/test_export.py::test_originals_untouched`. |
| Never overwrite | Destinations are opened with mode `"xb"`; clashes get ` (2)`, compared case-insensitively. |
| Preserve EXIF and timestamps | Byte-for-byte copy plus `shutil.copystat`; each copy's SHA-256 checked against the scan. |
| Output separate from input | Same, nested or containing folders are refused. |
| Manifest | `photo_sorter_manifest.json` and `.csv` in the output folder: every input file, status, destination, reason, confidence; created folders; groups and trips. Saved every 50 files and on cancel. |
| Resume | Exporting again into the same folder reuses copies that are still present. |
| Undo | Removes only copies that are unchanged (size, modified time within 2 s for FAT/exFAT), then empty folders the export created. Edited copies and user files stay; the manifest keeps tracking what is left. |
| Exact duplicates | One copy per identical file by default (checkbox in the preview); the others are listed in the manifest. |

## Measured (Apple M2, 16 GB, battery, synthetic 3,000-file folder, 3.1 GB)

| Stage | Time |
| --- | --- |
| Scan and analysis, cold | 53 s |
| Grouping | under 0.1 s |
| Export with SHA-256 verification | 7.5 s |
| Undo | 0.7 s |
