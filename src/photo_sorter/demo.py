"""Generate a synthetic demo folder that exercises every step-1 case.

All images are drawn procedurally, so the demo set has no licence restrictions (CC0).
It contains photos with and without EXIF time and GPS, WhatsApp and screenshot names,
exact copies, a resized copy, a burst, a rotated copy, flat documents, HEIC, WEBP, PNG
with transparency, GIF, a corrupt file, an empty file, a video, a RAW file and a hidden file.
"""

from __future__ import annotations

import os
import random
import shutil
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from photo_sorter.core.imaging import HEIF_AVAILABLE
from photo_sorter.core.metadata import (
    EXIF_IFD,
    GPS_IFD,
    TAG_DATETIME_ORIGINAL,
    TAG_MAKE,
    TAG_MODEL,
    TAG_OFFSET_TIME_ORIGINAL,
)

PLACES = {
    "kathmandu": (27.7172, 85.3240),
    "pokhara": (28.2096, 83.9856),
    "kolkata": (22.5726, 88.3639),
}


def scene(seed: int, size: tuple[int, int] = (1200, 900)) -> Image.Image:
    """A random but repeatable "photo": a smooth colour field with shapes and texture."""
    rng = random.Random(seed)
    grid = Image.new("RGB", (6, 5))
    grid.putdata([tuple(rng.randrange(256) for _ in range(3)) for _ in range(30)])
    img = grid.resize(size, Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(img)
    w, h = size
    for _ in range(rng.randint(6, 12)):
        x0, y0 = rng.randrange(w), rng.randrange(h)
        x1, y1 = x0 + rng.randint(w // 10, w // 3), y0 + rng.randint(h // 10, h // 3)
        colour = tuple(rng.randrange(256) for _ in range(3))
        if rng.random() < 0.5:
            draw.ellipse((x0, y0, x1, y1), fill=colour)
        else:
            draw.rectangle((x0, y0, x1, y1), fill=colour)
    noise = Image.effect_noise(size, 18).convert("RGB")
    return Image.blend(img, noise, 0.08)


def make_exif(
    when: datetime | None = None,
    gps: tuple[float, float] | None = None,
    *,
    offset: str | None = "+05:45",
    make: str = "DemoCam",
    model: str = "Model 1",
    orientation: int | None = None,
) -> Image.Exif:
    exif = Image.Exif()
    exif[TAG_MAKE] = make
    exif[TAG_MODEL] = model
    if orientation:
        exif[0x0112] = orientation
    if when:
        sub = exif.get_ifd(EXIF_IFD)
        sub[TAG_DATETIME_ORIGINAL] = when.strftime("%Y:%m:%d %H:%M:%S")
        if offset:
            sub[TAG_OFFSET_TIME_ORIGINAL] = offset
    if gps:
        lat, lon = gps
        g = exif.get_ifd(GPS_IFD)
        g[1] = "N" if lat >= 0 else "S"
        g[2] = _dms(abs(lat))
        g[3] = "E" if lon >= 0 else "W"
        g[4] = _dms(abs(lon))
    return exif


def _dms(value: float) -> tuple[float, float, float]:
    degrees = int(value)
    minutes_full = (value - degrees) * 60
    minutes = int(minutes_full)
    return (float(degrees), float(minutes), round((minutes_full - minutes) * 60, 4))


def save_photo(
    path: Path, img: Image.Image, exif: Image.Exif | None = None, quality: int = 90
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    kwargs: dict = {}
    if exif is not None:
        kwargs["exif"] = exif
    if path.suffix.lower() in {".jpg", ".jpeg"}:
        kwargs["quality"] = quality
    img.save(path, **kwargs)
    return path


def _set_mtime(path: Path, when: datetime) -> None:
    ts = when.timestamp()
    os.utime(path, (ts, ts))


def make_demo_folder(target: Path | str) -> Path:
    """Write the demo folder (about 45 files) and return its path."""
    root = Path(target)
    root.mkdir(parents=True, exist_ok=True)
    cam = root / "Camera"

    # Two days in Kathmandu, then Pokhara: dated, with GPS.
    seed = 100
    trip = [
        (datetime(2025, 3, 14, 9, 0), "kathmandu"),
        (datetime(2025, 3, 14, 11, 20), "kathmandu"),
        (datetime(2025, 3, 14, 15, 5), "kathmandu"),
        (datetime(2025, 3, 15, 10, 0), "kathmandu"),
        (datetime(2025, 3, 17, 7, 30), "pokhara"),
        (datetime(2025, 3, 17, 9, 45), "pokhara"),
        (datetime(2025, 3, 17, 16, 10), "pokhara"),
    ]
    for when, place in trip:
        seed += 1
        name = f"IMG_{when:%Y%m%d_%H%M%S}.jpg"
        save_photo(cam / name, scene(seed), make_exif(when, PLACES[place]))

    # Everyday photos at home in Kolkata on different days: lets the app find "home".
    for i, when in enumerate(
        [datetime(2025, 1, 5, 18), datetime(2025, 2, 9, 12), datetime(2025, 2, 23, 9),
         datetime(2025, 4, 6, 17), datetime(2025, 4, 20, 11)]
    ):  # fmt: skip
        save_photo(
            cam / f"IMG_{when:%Y%m%d_%H%M%S}.jpg",
            scene(200 + i),
            make_exif(when, PLACES["kolkata"]),
        )

    # College function in Kolkata: EXIF time, no GPS.
    for i, when in enumerate([datetime(2024, 11, 22, 17, m) for m in (0, 12, 30, 45)]):
        save_photo(cam / f"IMG_{when:%Y%m%d_%H%M%S}.jpg", scene(300 + i), make_exif(when))

    # A burst: three shots a second apart with small changes -> similar set.
    base = scene(500)
    for i in range(3):
        when = datetime(2024, 11, 22, 18, 0, i)
        shot = base.rotate(i * 0.6, resample=Image.Resampling.BICUBIC, fillcolor=(0, 0, 0))
        shot = ImageEnhance.Brightness(shot).enhance(1 + 0.03 * i)
        save_photo(cam / f"IMG_{when:%Y%m%d_%H%M%S}_BURST{i + 1:02d}.jpg", shot, make_exif(when))

    # Exact copies with new names in other folders -> exact set.
    original = cam / "IMG_20250314_090000.jpg"
    for folder in ("WhatsApp", "Downloads"):
        (root / folder).mkdir(exist_ok=True)
    shutil.copy2(original, root / "WhatsApp" / "IMG-20250320-WA0001.jpg")
    shutil.copy2(original, root / "Downloads" / "nepal_photo (1).jpg")

    # Resized and recompressed copy (WhatsApp strips EXIF) -> similar to the original.
    with Image.open(cam / "IMG_20250317_073000.jpg") as img:
        small = img.copy()
    small.thumbnail((800, 800))
    save_photo(root / "WhatsApp" / "IMG-20250318-WA0004.jpg", small, quality=70)

    # Pixels turned 90 degrees anticlockwise plus orientation 6, which turns them
    # upright again -> similar to the original.
    with Image.open(cam / "IMG_20250315_100000.jpg") as img:
        rotated = img.transpose(Image.Transpose.ROTATE_90)
    when = datetime(2025, 3, 15, 10, 0)
    save_photo(
        root / "Edited" / "IMG_20250315_100000_rotated.jpg",
        rotated,
        make_exif(when, PLACES["kathmandu"], orientation=6),
    )

    # WhatsApp files without EXIF: date only from the name, low confidence.
    save_photo(root / "WhatsApp" / "IMG-20250316-WA0003.jpg", scene(601), quality=75)
    save_photo(root / "WhatsApp" / "WhatsApp Image 2024-12-25 at 19.30.12.jpeg", scene(602))

    # Screenshots and flat documents.
    shots = root / "Screenshots"
    ui = Image.new("RGB", (1080, 2340), (245, 245, 245))
    d = ImageDraw.Draw(ui)
    for y in range(200, 2200, 180):
        d.rectangle((60, y, 1020, y + 120), fill=(220, 225, 235))
    save_photo(shots / "Screenshot_20250318-101500.png", ui)
    doc_a = Image.new("RGB", (1240, 1754), (255, 255, 255))
    ImageDraw.Draw(doc_a).rectangle((100, 100, 400, 130), fill=(30, 30, 30))
    doc_b = Image.new("RGB", (1240, 1754), (252, 252, 252))
    ImageDraw.Draw(doc_b).rectangle((100, 1500, 900, 1530), fill=(30, 30, 30))
    save_photo(root / "Downloads" / "receipt_scan.png", doc_a)
    save_photo(root / "Downloads" / "form_page.png", doc_b)  # flat: must not match receipt

    # Other formats.
    other = root / "Other formats"
    save_photo(other / "temple.webp", scene(700), make_exif(datetime(2025, 1, 26, 8, 0)))
    logo = Image.new("RGBA", (600, 600), (0, 0, 0, 0))
    ImageDraw.Draw(logo).ellipse((50, 50, 550, 550), fill=(200, 40, 40, 255))
    save_photo(other / "sticker_alpha.png", logo)
    save_photo(other / "animation.gif", scene(701, (400, 300)).convert("P"))
    if HEIF_AVAILABLE:
        save_photo(
            other / "IMG_4521.heic",
            scene(702),
            make_exif(datetime(2025, 2, 2, 12, 0), PLACES["kolkata"], make="Apple"),
        )

    # No date anywhere: falls back to the file's modified time.
    undated = save_photo(root / "Downloads" / "wallpaper.jpg", scene(800).filter(ImageFilter.BLUR))
    _set_mtime(undated, datetime(2023, 6, 1, 12, 0))

    # Problem files.
    problems = root / "Problems"
    problems.mkdir(exist_ok=True)
    (problems / "broken.jpg").write_bytes(b"\xff\xd8\xff\xe0 not really a jpeg" * 10)
    (problems / "empty.jpg").write_bytes(b"")
    (problems / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    (problems / "IMG_0001.dng").write_bytes(b"II*\x00fake raw")
    (problems / "notes.txt").write_text("not a photo", encoding="utf-8")
    (problems / "._IMG_0001.jpg").write_bytes(b"\x00\x05\x16\x07 resource fork")
    return root


def main() -> None:  # pragma: no cover - manual helper
    import sys

    target = Path(sys.argv[1] if len(sys.argv) > 1 else "demo_photos")
    print(f"Demo folder written to {make_demo_folder(target).resolve()}")


if __name__ == "__main__":  # pragma: no cover
    main()
