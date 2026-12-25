"""Zero-shot classification: compare image embeddings with text prompts (SigLIP only)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np

from photo_sorter.config import LabelSpec
from photo_sorter.core.models import LabelSpace
from photo_sorter.ml.embedder import Embedder

# Non-photo classes get their own folders. "photo" absorbs everything else.
NONPHOTO_PROMPTS: dict[str, list[str]] = {
    "document": [
        "a scanned document with printed text",
        "a photo of a page of a document",
        "a form or certificate on paper",
    ],
    "receipt": [
        "a photo of a shop receipt",
        "a printed bill or invoice",
    ],
    "meme": [
        "an internet meme with a caption",
        "a cartoon or comic with text",
        "a forwarded greeting image with text",
    ],
    "screenshot": [
        "a screenshot of a phone screen",
        "a screenshot of a chat conversation",
        "a screenshot of a website",
    ],
    "photo": [
        "a photo of a place",
        "a photo of people",
        "a landscape photo",
        "a photo of food",
        "a photo of a building",
        "a photo taken outdoors",
        "a photo taken indoors",
    ],
}


class ZeroShotClassifier:
    """Average the prompts of each class, then a softmax over classes."""

    def __init__(self, embedder: Embedder, classes: Mapping[str, Sequence[str]]) -> None:
        if not embedder.has_text:
            raise ValueError(f"{embedder.name} cannot do zero-shot classification")
        self.names = list(classes)
        centroids = []
        for name in self.names:
            vectors = embedder.embed_texts(list(classes[name]))
            mean = vectors.mean(axis=0)
            centroids.append(mean / np.linalg.norm(mean))
        self.text = np.stack(centroids)
        self.scale = float(getattr(embedder, "logit_scale", 100.0))

    def probabilities(self, image_vectors: np.ndarray) -> np.ndarray:
        logits = image_vectors @ self.text.T * self.scale
        logits -= logits.max(axis=1, keepdims=True)
        exp = np.exp(logits)
        return exp / exp.sum(axis=1, keepdims=True)

    def predict(self, image_vectors: np.ndarray) -> list[tuple[str, float]]:
        probs = self.probabilities(image_vectors)
        best = probs.argmax(axis=1)
        return [(self.names[i], float(probs[row, i])) for row, i in enumerate(best)]


def build_label_space(embedder: Embedder, labels: Sequence[LabelSpec]) -> LabelSpace | None:
    """Embed the folder-label prompts once. None if the model has no text encoder."""
    if not embedder.has_text or not labels:
        return None
    vectors = []
    for spec in labels:
        mean = embedder.embed_texts(list(spec.prompts)).mean(axis=0)
        vectors.append(mean / np.linalg.norm(mean))
    return LabelSpace(
        names=tuple(spec.name for spec in labels),
        vectors=np.stack(vectors).astype(np.float32),
        scale=float(getattr(embedder, "logit_scale", 100.0)),
    )
