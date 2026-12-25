"""Mask people so the background, not who is in the photo, drives scene similarity.

Uses DeepLabV3-MobileNetV3 semantic segmentation (person class) rather than Mask R-CNN
instance segmentation: we need person pixels, not separate people, and it is about 30x
faster on a CPU (about 36 ms per photo on an Apple M2), which keeps 3,000 photos well
inside the time budget.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

PERSON_CLASS = 15  # index in the 21 Pascal VOC labels the weights predict
NEUTRAL = (124, 116, 104)  # ImageNet mean colour: carries no scene information
_SIDE = 384
_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


@dataclass
class MaskResult:
    person_fraction: float  # share of pixels that are people
    masked: Image.Image | None  # None when masking is not needed or not useful
    clothing: Image.Image | None  # people only, background neutral (for the clothing signal)
    note: str


class PersonMasker:
    def __init__(
        self,
        weights: Path,
        device,
        *,
        min_person_fraction: float = 0.02,
        min_background_fraction: float = 0.3,
    ) -> None:
        import torch
        from torchvision.models.segmentation import deeplabv3_mobilenet_v3_large

        self.torch = torch
        self.device = device
        self.min_person = min_person_fraction
        self.min_background = min_background_fraction
        model = deeplabv3_mobilenet_v3_large(weights=None, weights_backbone=None, aux_loss=True)
        model.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True))
        self.model = model.eval().to(device)

    def person_masks(self, images: Sequence[Image.Image]) -> list[np.ndarray]:
        """Boolean person mask per image, at the image's own size."""
        batch = np.stack([
            (np.asarray(im.resize((_SIDE, _SIDE), Image.Resampling.BILINEAR), np.float32) / 255
             - _MEAN) / _STD
            for im in images
        ]).transpose(0, 3, 1, 2)  # fmt: skip
        with self.torch.inference_mode():
            tensor = self.torch.from_numpy(np.ascontiguousarray(batch)).to(self.device)
            labels = self.model(tensor)["out"].argmax(1).cpu().numpy()
        masks = []
        kernel = np.ones((7, 7), np.uint8)
        for im, lab in zip(images, labels, strict=True):
            small = cv2.dilate((lab == PERSON_CLASS).astype(np.uint8), kernel)  # cover edges
            full = cv2.resize(small, im.size, interpolation=cv2.INTER_NEAREST)
            masks.append(full.astype(bool))
        return masks

    def apply(self, images: Sequence[Image.Image], clothing: bool = False) -> list[MaskResult]:
        results = []
        for im, mask in zip(images, self.person_masks(images), strict=True):
            fraction = float(mask.mean())
            if fraction < self.min_person:
                results.append(MaskResult(fraction, None, None, "no people"))
                continue
            pixels = np.asarray(im).copy()
            people_only = None
            if clothing:
                ys, xs = np.nonzero(mask)
                crop = pixels[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1].copy()
                crop[~mask[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]] = NEUTRAL
                people_only = Image.fromarray(crop)
            if 1 - fraction < self.min_background:
                results.append(
                    MaskResult(fraction, None, people_only, "people fill the photo: kept unmasked")
                )
                continue
            pixels[mask] = NEUTRAL
            results.append(
                MaskResult(fraction, Image.fromarray(pixels), people_only, "people masked")
            )
        return results
