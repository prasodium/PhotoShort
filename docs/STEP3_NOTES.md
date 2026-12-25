# Step 3 notes: embeddings and combined grouping

## Modules

| Module | Purpose |
| --- | --- |
| `ml/registry.py` | Pinned model files (revision, size, SHA-256); download once with progress, verify, then offline. |
| `ml/device.py` | CUDA, Apple MPS or CPU. |
| `ml/embedder.py` | SigLIP (image and text) and DINOv2 (image) embeddings, L2-normalised. |
| `ml/masking.py` | Person masks (DeepLabV3-MobileNetV3), neutral fill, optional people-only crop for clothing. |
| `ml/zeroshot.py` | Zero-shot classes from text prompts: document, receipt, meme, screenshot, photo. |
| `ml/features.py` | Batch runner with decode thread pool, progress, cancel, content-keyed feature cache. |
| `ml/pipeline.py` | Step-3 entry point; re-checks pHash near-duplicates with embeddings. |
| `core/grouping.py` | One staged pipeline for steps 2 and 3 (visual stages run when features exist). |
| `core/evaluation.py` | ARI, NMI, pairwise precision and recall, review share; embeddings-only baseline. |
| `scripts/fetch_demo_dataset.py` | Openly licensed demo set from Wikimedia Commons with ground-truth labels. |

`core` still imports neither `ml`, PyTorch nor Qt: it receives embeddings as NumPy arrays.

### Change from the suggested person masking

The spec suggests instance segmentation such as Mask R-CNN. Grouping needs person
pixels, not separate people, so semantic segmentation (DeepLabV3-MobileNetV3, person
class) is used: about 36 ms per photo on an M2 CPU, against well over 1 s for Mask R-CNN,
which alone would take most of the 15-minute budget for 3,000 photos.

## Combined distance and stages

`d = wv*(1-cos) + wt*(1-exp(-hours/T)) + wg*(1-exp(-km/D))` with `wv=0.3, wt=0.35, wg=0.35,
T=12 h, D=30 km`. Missing or unreliable time or GPS terms are dropped and the weights
rescaled; visual-only links must then clear a higher bar. Stages, in order: non-photos
out; time and GPS events; scene-change split; same-occasion merge; trips (away from home,
or visually similar and not at home); visual attachment of undated photos (mean of the 3
nearest photos at least 0.70 and 0.03 above the runner-up); HDBSCAN on the rest (clusters
with mean similarity under 0.72 are rejected); everything else to `_Review`.

## Experiments (demo set: 108 Commons photos, 9 scenes, labels from the scenario)

Numbers come from a small demo set and guided the starting thresholds. Step 6 repeats them
on the user's hand-labelled sample with separate tuning and test parts.

### Embedder and person masking

Nearest neighbour accuracy: share of photos whose most similar other photo is from the same
scene. Balanced accuracy: best single similarity threshold separating same and different
scenes.

| Embedder | Masking | Same scene (mean cos) | Different scenes | Nearest neighbour | Balanced accuracy |
| --- | --- | --- | --- | --- | --- |
| SigLIP base | off | 0.680 | 0.538 | 0.889 | 0.784 |
| SigLIP base | on | 0.677 | 0.537 | 0.880 | 0.786 |
| DINOv2 small | off | 0.328 | 0.084 | 0.843 | 0.766 |
| DINOv2 small | on | 0.329 | 0.081 | 0.833 | 0.764 |

SigLIP is the default: it separates scenes best and has a text encoder for labels.
Masking changed little here because people are small in these photos (24 of 108 had
enough people to mask). Its value has to be shown on people-heavy personal folders.

### Grouping methods

| Method | Photos | ARI | NMI | Pair precision | Pair recall | Pair F1 | To _Review |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Time and GPS only | 108 | 0.596 | 0.803 | 1.000 | 0.451 | 0.622 | 33.3% |
| Embeddings only | 108 | 0.432 | 0.751 | 0.952 | 0.303 | 0.460 | 20.4% |
| Combined | 108 | 0.822 | 0.895 | 1.000 | 0.721 | 0.838 | 13.9% |

Reproduce with `python scripts/fetch_demo_dataset.py build demo_real` and
`photo-sorter evaluate demo_real demo_real/labels.csv`.

### Attachment threshold sweep (24 undated WhatsApp-style copies)

| Similarity | Margin | Attached | Correct | Wrong |
| --- | --- | --- | --- | --- |
| 0.62 | 0.00 | 24 | 20 | 4 |
| 0.70 | 0.02 | 17 | 17 | 0 |
| 0.70 | 0.04 | 15 | 15 | 0 |
| 0.80 | 0.00 | 9 | 9 | 0 |

## Speed (Apple M2, 16 GB, measured)

| Stage | CPU only | Apple GPU (MPS) |
| --- | --- | --- |
| SigLIP embeddings, per 3,000 photos | 133 s | 67 s |
| DINOv2 embeddings, per 3,000 photos | 62 s | 32 s |
| Person masks, per 3,000 photos | 109 s | 44 s |
| Full run, 3,000 synthetic files (scan, masks, embeddings, grouping), cold | 382 s (6.4 min) | not measured |

The synthetic benchmark files contain no people, so the second (masked) embedding pass
rarely ran; a folder where most photos show people adds up to about 2 minutes.

## Known limits

- Non-photo detection is zero-shot and was checked only on the demo set; camera photos of
  plaques or menus stay in their event unless the classifier is at least 95% sure.
- Undated photos with no close look-alike go to `_Review` (food photos vary a lot, so 7 of
  12 did).
- Times are compared as local wall-clock times.
