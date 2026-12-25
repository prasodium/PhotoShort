"""Image decoding, perceptual hashing, sharpness and thumbnails (Pillow, OpenCV, NumPy)."""

from __future__ import annotations

import io
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

try:  # HEIC/HEIF support (iPhone photos)
    from pillow_heif import register_heif_opener

    register_heif_opener()
    HEIF_AVAILABLE = True
except ImportError:  # pragma: no cover - only without the optional wheel
    HEIF_AVAILABLE = False

ANALYSIS_SIDE = 1024  # decode at roughly this size for hashing and sharpness


def configure(max_image_pixels: int) -> None:
    """Raise Pillow's decompression-bomb limit so large panoramas still open."""
    Image.MAX_IMAGE_PIXELS = max_image_pixels


def oriented_size(img: Image.Image) -> tuple[int, int]:
    """Width and height as displayed, after applying the EXIF orientation."""
    width, height = img.size
    try:
        orientation = img.getexif().get(0x0112, 1)
    except Exception:  # noqa: BLE001 - broken EXIF must not stop the scan
        orientation = 1
    return (height, width) if orientation in (5, 6, 7, 8) else (width, height)


def to_rgb(img: Image.Image) -> Image.Image:
    """Flatten transparency onto white and convert to RGB (first frame of animations)."""
    if getattr(img, "is_animated", False):
        img.seek(0)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return img.convert("RGB")


def decode_for_analysis(img: Image.Image, side: int = ANALYSIS_SIDE) -> Image.Image:
    """Decode a reduced, upright RGB copy. JPEG uses fast DCT scaling (``draft``)."""
    if img.format == "JPEG":
        img.draft("RGB", (side, side))
    upright = ImageOps.exif_transpose(img)
    if upright is None:  # pragma: no cover - Pillow returns None only with in_place=True
        upright = img
    rgb = to_rgb(upright)
    rgb.thumbnail((side, side), Image.Resampling.LANCZOS)
    return rgb


def phash(img: Image.Image) -> tuple[int, float]:
    """64-bit DCT perceptual hash and the contrast (grey std) of the 32x32 input.

    Same algorithm as the common pHash: 32x32 greyscale, 2D DCT, top-left 8x8 block,
    each bit = coefficient above the block median. A low contrast means a flat image
    whose hash is not meaningful.
    """
    small = img.convert("L").resize((32, 32), Image.Resampling.LANCZOS)
    pixels = np.asarray(small, dtype=np.float32)
    block = cv2.dct(pixels)[:8, :8]
    bits = (block > np.median(block)).flatten()
    value = 0
    for bit in bits:
        value = (value << 1) | int(bit)
    return value, float(pixels.std())


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def sharpness(img: Image.Image, max_side: int = ANALYSIS_SIDE) -> float:
    """Variance of the Laplacian on a greyscale copy no larger than ``max_side``."""
    grey = img.convert("L")
    if max(grey.size) > max_side:
        grey = grey.copy()
        grey.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return float(cv2.Laplacian(np.asarray(grey), cv2.CV_64F).var())


def open_bytes(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


def load_preview(path: Path | str, max_side: int | None = None) -> Image.Image:
    """Load an upright RGB image for display, optionally reduced to ``max_side``."""
    with Image.open(path) as img:
        if max_side and img.format == "JPEG":
            img.draft("RGB", (max_side, max_side))
        upright = ImageOps.exif_transpose(img) or img
        rgb = to_rgb(upright)
        if max_side:
            rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        rgb.load()
        return rgb
