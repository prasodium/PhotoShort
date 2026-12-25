"""Pinned model weights: download once with progress and SHA-256 check, then work offline.

Every file is fetched from a fixed revision and verified before use. Nothing about the
user's photos is sent anywhere; the only network traffic is these downloads.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

DownloadProgress = Callable[[int, int, str], None]  # (bytes done, bytes total, file name)


@dataclass(frozen=True)
class ModelFile:
    name: str
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class ModelSpec:
    id: str  # folder name in the model cache
    title: str
    licence: str
    source: str
    files: tuple[ModelFile, ...]

    @property
    def total_bytes(self) -> int:
        return sum(f.size for f in self.files)


def _hf(repo: str, rev: str, files: list[tuple[str, int, str]]) -> tuple[ModelFile, ...]:
    base = f"https://huggingface.co/{repo}/resolve/{rev}"
    return tuple(ModelFile(n, f"{base}/{n}", size, sha) for n, size, sha in files)


SIGLIP = ModelSpec(
    id="siglip-base-patch16-224",
    title="SigLIP base (image and text encoder)",
    licence="Apache-2.0",
    source="https://huggingface.co/google/siglip-base-patch16-224",
    files=_hf("google/siglip-base-patch16-224", "7fd15f0689c79d79e38b1c2e2e2370a7bf2761ed", [
        ("config.json", 432, "cd85b3d28829722820bcb89a2cfbb4160e55fd359249a3044da724166a8d9688"),
        ("model.safetensors", 812672320,
         "2c63cb7d1f2e95ba501893cbb8faeb4ea9a3af295498d35097126228659c2af8"),
        ("preprocessor_config.json", 368,
         "d11ccb80f15d358a11bdb070e92e2d889005874b7db15823d5f10d9b2533b14a"),
        ("special_tokens_map.json", 409,
         "2b6a1ff67a27e0df9ac0c7d93250fc0d87431c7b366b3d5669217104f9088a26"),
        ("spiece.model", 798330,
         "1e5036bed065526c3c212dfbe288752391797c4bb1a284aa18c9a0b23fcaf8ec"),
        ("tokenizer.json", 2399357,
         "c6e405cb7c670d56636a9402c81023a55bc6c3c53d89cf02b92f5c5005bfe920"),
        ("tokenizer_config.json", 711,
         "d6423dae508cc3a129d22ea443841c111832a1a73125b8f25ea8736951698bcb"),
    ]),
)  # fmt: skip

DINOV2 = ModelSpec(
    id="dinov2-small",
    title="DINOv2 small (image encoder, for comparison)",
    licence="Apache-2.0",
    source="https://huggingface.co/facebook/dinov2-small",
    files=_hf("facebook/dinov2-small", "ed25f3a31f01632728cabb09d1542f84ab7b0056", [
        ("config.json", 547, "1809f83e3bdb1609a501a610ad4a742f4fd8ae44d72ca4aa0df52d1f2ac8628d"),
        ("model.safetensors", 88249960,
         "ae1e99fcefd534ed978cdeb8326f08030c96e28b7a81ffcbc98a857c84d14be1"),
        ("preprocessor_config.json", 436,
         "14e780d86fa1861f8751f868d7f45425b5feb55c38ca26f152ca5097ab30f828"),
    ]),
)  # fmt: skip

PERSON_SEGMENTER = ModelSpec(
    id="deeplabv3-mobilenet-v3-large",
    title="DeepLabV3 MobileNetV3 (person masks)",
    licence="BSD-3-Clause (torchvision); trained on COCO (annotations CC BY 4.0)",
    source="https://pytorch.org/vision/stable/models/deeplabv3.html",
    files=(
        ModelFile(
            "deeplabv3_mobilenet_v3_large-fc3c493d.pth",
            "https://download.pytorch.org/models/deeplabv3_mobilenet_v3_large-fc3c493d.pth",
            44356159,
            "fc3c493d68e89cc31ef488c803d5d7dd2f3190fb570598faa49fef69be8e5e70",
        ),
    ),
)

MODELS = {spec.id: spec for spec in (SIGLIP, DINOV2, PERSON_SEGMENTER)}


class ModelDownloadError(RuntimeError):
    pass


def model_dir(root: Path, spec: ModelSpec) -> Path:
    return root / spec.id


def is_installed(root: Path, spec: ModelSpec) -> bool:
    folder = model_dir(root, spec)
    return all((folder / f.name).is_file() and (folder / f.name).stat().st_size == f.size
               for f in spec.files)  # fmt: skip


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_model(
    root: Path,
    spec: ModelSpec,
    progress: DownloadProgress | None = None,
    opener: Callable[[str], object] | None = None,
) -> Path:
    """Return the model folder, downloading and verifying missing files first."""
    folder = model_dir(root, spec)
    folder.mkdir(parents=True, exist_ok=True)
    total = spec.total_bytes
    done = 0
    downloaded = False
    for file in spec.files:
        target = folder / file.name
        if target.is_file() and target.stat().st_size == file.size:
            done += file.size
            continue
        downloaded = True
        partial = target.with_suffix(target.suffix + ".part")
        log.info("Downloading %s from %s", file.name, file.url)
        request = urllib.request.Request(file.url, headers={"User-Agent": "PhotoSorter"})
        try:
            with (opener or urllib.request.urlopen)(request) as resp, open(partial, "wb") as out:
                while chunk := resp.read(1 << 20):
                    out.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total, file.name)
        except OSError as exc:
            partial.unlink(missing_ok=True)
            raise ModelDownloadError(f"Could not download {file.name}: {exc}") from exc
        actual = _sha256(partial)
        if actual != file.sha256:
            partial.unlink(missing_ok=True)
            raise ModelDownloadError(
                f"Checksum mismatch for {file.name}: expected {file.sha256[:12]}…, "
                f"got {actual[:12]}…. The download was discarded."
            )
        shutil.move(partial, target)
    if progress and downloaded:
        progress(total, total, "")
    return folder
