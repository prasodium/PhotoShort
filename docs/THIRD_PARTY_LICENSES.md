# Third-party licences

Checked against each package's metadata and project page at the pinned version.
This list grows as steps 3 and 4 add model libraries and weights.

| Component | Version | Licence | Use | Notes |
| --- | --- | --- | --- | --- |
| PySide6-Essentials (Qt for Python) | 6.12.1 | LGPL-3.0 | Desktop interface | Bundled as shared libraries, so users can replace them; compatible with the app's MIT licence. |
| Pillow | 13.0.0 | MIT-CMU (HPND) | Image decoding, EXIF | |
| pillow-heif | 1.9.0 | BSD-3-Clause | HEIC/HEIF decoding | Wheels bundle libheif (LGPL-3.0) and libde265 (LGPL-3.0) as shared libraries. |
| NumPy | 2.5.5 | BSD-3-Clause | Arrays, hash distances | |
| opencv-python-headless | 5.1.0.95 | Apache-2.0 | DCT for pHash, Laplacian sharpness | |
| Send2Trash | 2.2.0 | BSD-3-Clause | Move deleted duplicates to Trash / Recycle Bin | |
| platformdirs | 4.16.0 | MIT | Per-user settings, cache and log folders | |
| pytest (dev only) | 9.2.0 | MIT | Tests | Not shipped. |
| Ruff (dev only) | 0.17.8 | MIT | Lint and format | Not shipped. |
