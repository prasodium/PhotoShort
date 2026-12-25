"""Pick the compute device: CUDA GPU, Apple GPU (MPS), else CPU."""

from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")  # unsupported ops run on CPU


def pick_device(preference: str = "auto"):
    """Return a ``torch.device``. ``preference`` is auto, cpu, cuda or mps."""
    import torch

    if preference != "auto":
        return torch.device(preference)
    if torch.cuda.is_available():
        return torch.device("cuda")
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return torch.device("mps")
    torch.set_num_threads(max(1, os.cpu_count() or 1))
    return torch.device("cpu")
