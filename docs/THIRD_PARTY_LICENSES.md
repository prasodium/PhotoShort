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
| PyTorch | 2.16.0 | BSD-3-Clause | Running the vision models | CPU, CUDA or Apple MPS. |
| torchvision | 0.29.2 | BSD-3-Clause | Person segmentation model code | |
| transformers | 5.27.1 | Apache-2.0 | SigLIP and DINOv2 model code | |
| sentencepiece | 0.2.3 | Apache-2.0 | SigLIP text tokenizer | |
| protobuf | 7.37.1 | BSD-3-Clause | Needed by the SigLIP tokenizer | |
| scikit-learn | 1.10.0 | BSD-3-Clause | HDBSCAN clustering, ARI and NMI | Brings SciPy (BSD-3-Clause) and joblib (BSD-3-Clause). |
| pytest (dev only) | 9.2.0 | MIT | Tests | Not shipped. |
| PyInstaller (build only) | 6.22.3 | GPL-2.0-or-later with bootloader exception | Freezes the app for the installers | Its bootloader is part of the built app; the bootloader exception allows distributing it under any licence. |
| Inno Setup (build only) | 6 | Inno Setup licence (free, permissive) | Windows installer | Installed in the Release workflow; not shipped. |
| pytest-cov (dev only) | 7.1.0 | MIT | Test coverage | Brings coverage (Apache-2.0). Not shipped. |
| Ruff (dev only) | 0.17.8 | MIT | Lint and format | Not shipped. |

## Model weights

Downloaded on first use from pinned revisions and checked against the SHA-256 values in
`src/photo_sorter/ml/registry.py`. They are not bundled in the repository or installers.

| Model | Licence | Size | Use |
| --- | --- | --- | --- |
| [google/siglip-base-patch16-224](https://huggingface.co/google/siglip-base-patch16-224) | Apache-2.0 | 815 MB | Scene embeddings, zero-shot non-photo and folder labels (default) |
| [facebook/dinov2-small](https://huggingface.co/facebook/dinov2-small) | Apache-2.0 | 88 MB | Comparison embedder (`visual.embedder = "dinov2"`) |
| [torchvision DeepLabV3-MobileNetV3-Large](https://pytorch.org/vision/stable/models/deeplabv3.html) | BSD-3-Clause code; trained on COCO (annotations CC BY 4.0) | 44 MB | Person masks |

## Place names

`src/photo_sorter/data/places.tsv.gz` is a snapshot of [GeoNames](https://www.geonames.org)
(`cities1000`, `admin1CodesASCII`, `countryInfo`), licensed
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Attribution: "Place names:
GeoNames (https://www.geonames.org)". The snapshot is trimmed to name, coordinates,
country, region, population and feature code; `scripts/build_places.py` rebuilds it and
`places_meta.json` records the date and SHA-256. It ships with the app, so place lookup
needs no network. The app shows the attribution in the Groups tab.

The pure-Python `reverse_geocoder` package was considered and not used: it is LGPL, its
data snapshot is from 2015, and it starts worker processes, which complicates installers.

## Demo dataset

108 photos from Wikimedia Commons under CC BY, CC BY-SA and CC0 licences. The list with
author, licence and source of every file is `scripts/demo_dataset.json`; the build script
writes a full `CREDITS.md` next to the images. Images are not stored in the repository.
