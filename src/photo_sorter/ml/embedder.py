"""Image (and text) embeddings from pretrained encoders. Vectors are L2-normalised."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from PIL import Image

log = logging.getLogger(__name__)


def _normalise(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return (vectors / np.maximum(norms, 1e-12)).astype(np.float32)


class Embedder:
    """Base class: ``embed_images`` returns an (n, dim) float32 array of unit vectors."""

    name: str
    has_text = False

    def embed_images(self, images: Sequence[Image.Image]) -> np.ndarray:
        raise NotImplementedError

    def embed_texts(self, texts: Sequence[str]) -> np.ndarray:
        raise NotImplementedError(f"{self.name} has no text encoder")


class SiglipEmbedder(Embedder):
    """SigLIP: image and text in one space, so it also drives zero-shot labels."""

    name = "siglip-base-patch16-224"
    has_text = True

    def __init__(self, folder: Path, device) -> None:
        import torch
        from transformers import AutoModel, AutoProcessor

        self.torch = torch
        self.device = device
        self.model = AutoModel.from_pretrained(folder, local_files_only=True).eval().to(device)
        self.processor = AutoProcessor.from_pretrained(folder, local_files_only=True)
        self.logit_scale = float(self.model.logit_scale.exp().item())
        self.logit_bias = float(self.model.logit_bias.item())

    def embed_images(self, images: Sequence[Image.Image]) -> np.ndarray:
        with self.torch.inference_mode():
            inputs = self.processor(images=list(images), return_tensors="pt").to(self.device)
            out = self.model.get_image_features(**inputs)
            out = getattr(out, "pooler_output", out)
            return _normalise(out.float().cpu().numpy())

    def embed_texts(self, texts: Sequence[str]) -> np.ndarray:
        with self.torch.inference_mode():
            # SigLIP was trained with fixed-length padding; other padding hurts accuracy.
            inputs = self.processor(
                text=list(texts), padding="max_length", max_length=64, return_tensors="pt"
            ).to(self.device)
            out = self.model.get_text_features(**inputs)
            out = getattr(out, "pooler_output", out)
            return _normalise(out.float().cpu().numpy())


class Dinov2Embedder(Embedder):
    """DINOv2: self-supervised image features, strong on visual layout. No text encoder."""

    name = "dinov2-small"

    def __init__(self, folder: Path, device) -> None:
        import torch
        from transformers import AutoImageProcessor, AutoModel

        self.torch = torch
        self.device = device
        self.model = AutoModel.from_pretrained(folder, local_files_only=True).eval().to(device)
        self.processor = AutoImageProcessor.from_pretrained(folder, local_files_only=True)

    def embed_images(self, images: Sequence[Image.Image]) -> np.ndarray:
        with self.torch.inference_mode():
            inputs = self.processor(images=list(images), return_tensors="pt").to(self.device)
            out = self.model(**inputs)
            # CLS token plus mean of patch tokens, the usual DINOv2 image descriptor
            tokens = out.last_hidden_state
            feats = self.torch.cat([tokens[:, 0], tokens[:, 1:].mean(dim=1)], dim=1)
            return _normalise(feats.float().cpu().numpy())
