<div align="center">

# Photo Sorter

**Sort thousands of mixed photos into folders by trip, event and place, on your own computer.**

Photo Sorter copies a messy photo folder into folders like `2025-03_Nepal_Trip/2025-03-14_Kathmandu_Temple`.
It groups photos by when and where they were taken, then by what they show. Nothing is uploaded, and your
originals are never moved, renamed or changed.

[![CI](https://github.com/prasodium/PhotoShort/actions/workflows/ci.yml/badge.svg)](https://github.com/prasodium/PhotoShort/actions/workflows/ci.yml)
![Python 3.11 to 3.13](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-3776AB)
![Platforms](https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-555)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-2ea44f)](LICENSE)

<img src="docs/images/groups.png" alt="The Groups tab: a trip folder with day folders inside, the photos of one day, and why they were grouped and named" width="900">

</div>

<details>
<summary><b>Contents</b></summary>

- [At a glance](#at-a-glance)
- [What it does](#what-it-does)
- [Safety rules](#safety-rules)
- [Install](#install)
- [Use the app](#use-the-app)
  - [1. Scan](#1-scan)
  - [2. Review duplicates](#2-review-duplicates)
  - [3. Check and fix the groups](#3-check-and-fix-the-groups)
  - [4. Export copies](#4-export-copies)
- [Command line](#command-line)
- [How grouping works](#how-grouping-works)
  - [Pipeline](#pipeline)
  - [Grouping stages](#grouping-stages)
  - [Folder names](#folder-names)
- [Results](#results)
  - [Accuracy on the demo set](#accuracy-on-the-demo-set)
  - [Speed](#speed)
  - [Measure it on your own photos](#measure-it-on-your-own-photos)
- [Settings](#settings)
- [Architecture](#architecture)
- [Privacy](#privacy)
- [Limits](#limits)
- [Development](#development)
- [Licences and credits](#licences-and-credits)

</details>

## At a glance

| | |
| --- | --- |
| **Input** | A folder of mixed photos: phone, camera, WhatsApp, downloads, screenshots. JPEG, HEIC, PNG, WEBP, AVIF, GIF, TIFF and BMP are read; videos and RAW files are listed but not grouped. |
| **Output** | Copies in `YYYY-MM_Place_Label` folders, one per trip, event or place, plus `_Review` for photos without enough evidence. |
| **Grouping** | Capture time and GPS first, then visual similarity of the scene (SigLIP embeddings with people masked out). |
| **Names** | Place from GPS, looked up offline in a bundled GeoNames list. Label from zero-shot classification against a list you can edit. |
| **Duplicates** | Exact copies by SHA-256 and similar photos by perceptual hash, with a suggested copy to keep. Deletion only of what you select and confirm, to the Trash. |
| **Review** | Rename, merge, split and move folders and photos, with undo. Doubtful photos are highlighted. Save your review and continue later. |
| **Safety** | Originals are only read. Dry run before every copy, a manifest of every file, and an undo that removes only the copies the app made. |
| **Privacy** | Runs offline. No face recognition and no names of people. The only download is the model weights, once, with your consent. |
| **Speed** | 3,000 photos in 6.4 minutes on a laptop CPU (Apple M2, GPU not used), 53 s of which is reading the files. A second run uses the cache. |
| **Platforms** | Windows, macOS and Linux; Python 3.11 to 3.13; PySide6 desktop app and a command line. |

## What it does

1. **Scans** the folder: capture date (EXIF, then file name patterns, then file date, each with a
   confidence level), GPS, camera, size, and a perceptual hash. Unreadable files are reported, not fatal.
2. **Finds duplicates**: exact copies and similar photos (resized, recompressed, WhatsApp copies,
   bursts), and suggests the best copy to keep by resolution, sharpness and metadata.
3. **Groups** photos into events by time and place, splits an event when the scene changes, merges
   events that are the same occasion, and chains events away from home into trips. Photos without a
   reliable date join the event they clearly look like, form their own "undated" groups, or go to
   `_Review`.
4. **Separates non-photos**: screenshots, documents, receipts and memes get their own folders.
5. **Names** every folder by month, place and label.
6. **Lets you review** and fix everything before anything is written.
7. **Copies** into the output folder, verifies every copy, and writes a manifest.

## Safety rules

These are enforced in code and covered by tests:

- Originals are opened read-only. Nothing is moved, renamed or modified.
- The output folder must not be inside the input folder, or the other way round.
- An existing file is never overwritten. A clash gets a new name, and copies are created with
  exclusive-create so a race cannot overwrite either.
- Every export starts as a dry run that lists each folder and file count.
- EXIF and file timestamps are preserved, and every copy is checked against the original's SHA-256.
- A manifest (`photo_sorter_manifest.json` and `.csv`) records every copy. **Undo** removes only files
  the app created and that are unchanged since, then empty folders it created.
- The only way to delete an original is Duplicate review. Nothing is preselected, you tick each
  file, confirm in a dialog whose default button is Cancel, and files go to the system Trash or Recycle
  Bin (never erased). Every deletion is logged. A file that changed since the scan is skipped.

## Install

Installers for Windows, macOS and Linux are attached to each
[release](https://github.com/prasodium/PhotoShort/releases). To run from source:

```bash
git clone https://github.com/prasodium/PhotoShort.git
cd PhotoShort
python3.12 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e .
photo-sorter                       # opens the app
```

On Linux without a GPU, install the CPU build of PyTorch first to save about 2 GB:
`pip install torch==2.16.0 torchvision==0.29.2 --index-url https://download.pytorch.org/whl/cpu`.

The first time visual similarity is used, the app asks before downloading the model weights
(about 900 MB). They are checked against pinned SHA-256 values and kept in your user cache folder.
Without them the app still groups by time and place.

## Use the app

### 1. Scan

Choose a folder and press **Scan**. The Summary tab shows what was found. Metadata lists every photo
with its date source and confidence, and Skipped and unreadable lists files that were not used and why.
A second scan of the same folder reads from a cache and takes about a second.

### 2. Review duplicates

<img src="docs/images/duplicates.png" alt="Duplicate review: two near-identical photos side by side, one marked as the suggested copy to keep" width="800">

Each set shows its photos side by side with resolution, size, date and sharpness, and marks the
suggested copy to keep. Nothing is selected until you tick it. **Select all but the suggested copy**
is a shortcut. Deleting sends the selected files to the Trash after a confirmation.

### 3. Check and fix the groups

The Groups tab shows the folders that would be created. Click a folder to see its photos, why they
are together, and how its name was chosen. Hover a photo for its own reason and confidence.

| To | Do |
| --- | --- |
| Rename a folder or trip | Select it, then F2 |
| Merge folders | Select two or more, then Ctrl+M |
| Split | Select photos, then Ctrl+N (new folder from photos) |
| Move photos | Drag them onto a folder, or Ctrl+Shift+M |
| Undo or redo | Ctrl+Z or Ctrl+Shift+Z |
| Find doubtful photos | Tinted photos; tick **Only photos to check** |
| Keep your work | File, then Save review (Ctrl+S). Open review restores it after a new scan |

### 4. Export copies

<img src="docs/images/export.png" alt="Export preview listing the folders that will be created and how many files go in each" width="700">

**Export copies** opens a preview of every folder and how many files go into it. Nothing is written
until you press **Copy**. An interrupted export resumes where it stopped. File, then **Undo an export**,
removes exactly the copies made.

## Command line

Every step also runs without the window, which is how CI tests it:

```bash
photo-sorter scan FOLDER [--csv report.csv] [--json report.json]
photo-sorter export FOLDER OUTPUT              # dry run: shows the plan
photo-sorter export FOLDER OUTPUT --yes        # copy
photo-sorter undo OUTPUT [--yes]               # remove the copies an export made
photo-sorter label-template FOLDER labels.csv  # pick photos to label by hand
photo-sorter evaluate FOLDER labels.csv [--tune] [--report report.md]
photo-sorter make-demo FOLDER                  # synthetic test folder
```

`--no-visual` groups by time and place only. `--device cpu|cuda|mps` chooses where the models run.

## How grouping works

### Pipeline

```mermaid
flowchart LR
    A[Photo folder] --> B[Scan<br/>EXIF, file names, GPS,<br/>hashes, sharpness]
    B --> C[Duplicates<br/>SHA-256 and pHash]
    B --> D[Visual features<br/>SigLIP with people masked,<br/>zero-shot non-photo check]
    D --> C
    C --> E[Grouping<br/>time, place, scene]
    D --> E
    E --> F[Names<br/>GeoNames place,<br/>zero-shot label]
    F --> G[Review<br/>rename, merge,<br/>split, move]
    G --> H[Dry run]
    H --> I[Copy, verify,<br/>manifest]
```

Analysis results and embeddings are cached by file content, so a second run skips the slow parts.

### Grouping stages

```mermaid
flowchart TD
    P[Photos] --> N{Screenshot, document,<br/>receipt or meme?}
    N -- yes --> NF[_Screenshots, _Documents,<br/>_Receipts, _Memes]
    N -- no --> T{Reliable<br/>capture time?}
    T -- yes --> E1[Events: new event after a<br/>6 h gap or a 25 km move]
    E1 --> E2[Split where the scene<br/>changes after a break]
    E2 --> E3[Merge neighbours that<br/>look like one occasion]
    E3 --> TR[Trips: events away from<br/>home, or visually chained]
    TR --> SM[Events under 3 photos:<br/>monthly Misc folder]
    T -- no --> U1{Duplicate of a<br/>dated photo?}
    U1 -- yes --> J[Join that photo's event]
    U1 -- no --> U2{Clearly looks like<br/>one event?}
    U2 -- yes --> J
    U2 -- no --> U3{Part of a tight<br/>HDBSCAN cluster?}
    U3 -- yes --> UG[Undated_Label folder]
    U3 -- no --> R[_Review]
```

- **Home** is the 25 km grid cell with photos on the most distinct days (at least 3). Trips are runs of
  events away from it.
- **Visual similarity** uses SigLIP embeddings. People are masked out before embedding (DeepLabV3), so
  two photos match on the place, not on who is standing in front of it.
- **A WhatsApp file-name date** is often the day the photo was sent, so it is not trusted as a capture
  time. Such photos are placed by duplicates or by how they look.
- **Combined distance** for undated clustering:
  `d = 0.3 * (1 - cosine) + 0.35 * (1 - exp(-hours / 12)) + 0.35 * (1 - exp(-km / 30))`. Missing time or
  GPS terms are dropped, and the bar for a visual-only match is higher.
- Every photo records why it is where it is and a confidence, shown in the app and in the manifest.

### Folder names

| Case | Example |
| --- | --- |
| Event | `2025-01_Kolkata_Tour` |
| Trip, with events by day | `2025-03_Nepal_Trip/2025-03-17_Pokhara_Nature` |
| No GPS, so no place | `2025-03_Food` |
| No clear label | `2025-02_Bali_Other` |
| Several small occasions in a month | `2025-04_Kolkata_Misc` |
| Undated photos that look alike | `Undated_Food` |
| Not enough evidence | `_Review` |

- The **place** is the most specific one that most of a group's GPS photos share: a town (60% of
  photos), else a region or country (75%), else both countries. With no GPS it is left out. It is never
  guessed.
- The **label** is the best match in `labels.txt` when it is clearly ahead (probability at least 0.40 and
  0.10 above the next), otherwise "Other".
- A trip takes the label its events share, or "Trip" when they differ.

## Results

### Accuracy on the demo set

The demo set is 108 photos from Wikimedia Commons in 9 hand-labelled scenes: a Nepal trip (four
places over six days), three Kolkata outings, a Puri beach trip without GPS, and undated food
downloads. A quarter of the photos are WhatsApp copies with their metadata stripped. Rebuild it with
`python scripts/fetch_demo_dataset.py build DIR`.

| Method | ARI | NMI | Pair precision | Pair recall | Pair F1 | To `_Review` |
| --- | --- | --- | --- | --- | --- | --- |
| Time and GPS only | 0.596 | 0.803 | 1.000 | 0.451 | 0.622 | 33.3% |
| Embeddings only | 0.432 | 0.751 | 0.952 | 0.303 | 0.460 | 20.4% |
| **Combined** | **0.822** | **0.895** | **1.000** | **0.721** | **0.838** | **13.9%** |

Photos in `_Review` count as wrong for recall, so caution has a visible cost. Folder labels match the
expected label for 72.2% of photos and places for 58.3%. The place misses are honest ones: Puri has
no GPS, Annapurna Base Camp has no town nearby (the folder says Gandaki Pradesh), and Dakshineswar
temple is 1.8 km from the town of Bali.

Tuning the four main thresholds on half of the scenes and testing on the other half raised the test
ARI from 0.707 to 0.748. That is too small a set to change the defaults, which is why the next section
exists.

### Speed

Measured on 3,000 synthetic files (3.1 GB: 1,500 12-megapixel JPEGs, 600 HEIC, 600 WhatsApp JPEGs,
300 PNG screenshots) on an Apple M2 laptop with 16 GB, models on the CPU:

| Stage | Time |
| --- | --- |
| Scan and duplicates, first run | 53 s |
| Scan and duplicates, cached | 0.1 s |
| Visual features (SigLIP, people masks, zero-shot) | 321 s |
| Grouping and naming | 1.5 s |
| Export with SHA-256 verification | 7.5 s |
| **Total, first run** | **6.4 min** (target: under 15) |

On the Apple GPU (MPS), SigLIP takes 67 s instead of 133 s and the people masks 44 s instead of 109 s.
Peak memory during the scan was about 2 GB.

### Measure it on your own photos

```bash
photo-sorter label-template ~/Pictures/Mixed labels.csv --count 250
# fill the "event" column (and optionally "label" and "place"), then:
photo-sorter evaluate ~/Pictures/Mixed labels.csv --tune --report report.md
```

The template picks short runs of neighbouring photos spread over your timeline, so there are pairs
to score. `--tune` splits the events into a tuning half and a test half, searches 81 combinations of
the main thresholds on the tuning half only, and reports both default and tuned scores on the test
half. It prints the tuned values as TOML for your config file. Your labels and report stay on your
computer.

## Settings

Defaults are in [`default_config.toml`](src/photo_sorter/config/default_config.toml), with a comment on
every value. To override some, create `config.toml` in your user config folder and add only the keys
you want to change:

| System | Folder |
| --- | --- |
| Windows | `%LOCALAPPDATA%\PhotoSorter\` |
| macOS | `~/Library/Application Support/PhotoSorter/` |
| Linux | `~/.config/PhotoSorter/` |

```toml
[events]
gap_hours = 4          # split events at shorter breaks

[naming]
places = false         # dates and labels only
```

Folder labels come from `labels.txt` in the same folder, one per line, as `Label: prompt; prompt`. For
example `Wedding: a wedding ceremony; a bride and groom`. A bare word works too. The default list is
[`labels.txt`](src/photo_sorter/config/labels.txt).

## Architecture

```mermaid
flowchart TB
    subgraph ui ["ui: PySide6 windows and workers"]
        MW[main_window] --> GV[groups_view]
        MW --> DR[duplicate_review]
    end
    subgraph ml ["ml: PyTorch models"]
        EM[embedder] --> FE[features]
        MA[masking] --> FE
        ZS[zeroshot] --> FE
    end
    subgraph core ["core: pure Python, no Qt, no PyTorch"]
        SC[scanning, metadata,<br/>analysis, cache] --> DU[duplicates]
        DU --> GR[grouping]
        GR --> NA[naming, places]
        NA --> ED[editing]
        ED --> EX[export, deletion]
    end
    ui --> ml
    ui --> core
    ml --> core
```

- `core` never imports `ml` or `ui`, and `ml` never imports `ui`. A test checks this.
- Grouping is a pure function of records and features, so it is tested with synthetic data and no
  model download.
- Long work runs in Qt worker threads with progress and cancel. The window never blocks.
- Logs go to the user log folder. Model weights are pinned to a revision and a SHA-256.

| Path | What |
| --- | --- |
| `src/photo_sorter/core/` | Scanning, metadata, duplicates, grouping, naming, editing, export, evaluation |
| `src/photo_sorter/ml/` | Embedders, people masks, zero-shot classifier, model registry |
| `src/photo_sorter/ui/` | Main window, duplicate review, groups review, workers |
| `src/photo_sorter/config/` | Default settings and labels |
| `src/photo_sorter/data/` | GeoNames place snapshot |
| `scripts/` | Rebuild the place list and the demo dataset |
| `docs/` | Notes for each build step, licences, screenshots |

## Privacy

- No network access while sorting. The model weights are downloaded once, after you agree. The demo
  and place-list scripts download only when you run them.
- No face recognition, no face clustering and no names of people. People are detected only to mask
  them out of the scene comparison.
- Caches, logs and review files stay in your user folders. Reports and manifests contain file paths,
  dates and GPS: treat them as private.
- The repository contains no personal photos, metadata or thumbnails. The screenshots use
  Commons photos.

## Limits

- The place is the nearest notable town, not the landmark or neighbourhood.
- Labels depend on the prompts in `labels.txt` and are only tuned on the demo set.
- Photos without a reliable date and without a clear visual match go to `_Review`, by design.
- Time zones are ignored: times are local wall-clock times, as most cameras store them.
- Videos and RAW files are listed in the manifest but not grouped or copied.
- The accuracy figures come from a 108-photo demo set. Measure on your own photos before trusting the
  defaults.

## Development

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check .
pytest                                   # about 140 tests, no network, no model download
PHOTO_SORTER_TEST_MODELS=1 pytest        # also run the real models (needs the weights)
pytest --cov=photo_sorter                # coverage (about 81%)
```

To build the installer for your own system (a `.dmg`, a Windows setup `.exe` and `.zip`, or a Linux
`.tar.gz`), run:

```bash
pip install -r packaging/requirements.txt
python packaging/build.py --smoke-test     # output in dist/release/
```

CI runs lint, then the tests and a headless scan, export and undo of the demo folder on Windows, macOS
and Linux. Pushing a `vX.Y.Z` tag runs the Release workflow: it builds and smoke-tests the installers on
all three systems and publishes them with notes from [CHANGELOG.md](CHANGELOG.md). See
[CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) and the
[code of conduct](CODE_OF_CONDUCT.md). The [development notes](docs/README.md) record the design decisions and experiments of each build step.

## Licences and credits

Photo Sorter is released under the [MIT licence](LICENSE).

- **Libraries:** all MIT, BSD, Apache-2.0, HPND or LGPL (PySide6, used as a shared library).
  See [THIRD_PARTY_LICENSES.md](docs/THIRD_PARTY_LICENSES.md).
- **Models:** SigLIP and DINOv2 are Apache-2.0. The DeepLabV3 code is BSD-3-Clause, trained on COCO.
- **Place names:** [GeoNames](https://www.geonames.org), CC BY 4.0.
- **Demo photos and screenshots:** Wikimedia Commons authors, under CC BY, CC BY-SA and CC0. See
  [docs/images/CREDITS.md](docs/images/CREDITS.md).
