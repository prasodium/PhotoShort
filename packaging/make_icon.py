"""Draw the app icon (three stacked photos dropping into a folder).

Writes the Windows and macOS icons to packaging/icons/ and the 256 px PNG used by the app
window and the Linux menu entry to src/photo_sorter/ui/icon.png.

    python packaging/make_icon.py

The icon is drawn in code so its source is in the repository; no third-party artwork.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parent / "icons"
APP_ICON = Path(__file__).resolve().parents[1] / "src" / "photo_sorter" / "ui" / "icon.png"
S = 1024


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((40, 40, S - 40, S - 40), radius=220, fill=(34, 61, 92, 255))

    def photo(angle: float, dx: int, dy: int, sky, ground) -> None:
        card = Image.new("RGBA", (520, 400), (0, 0, 0, 0))
        c = ImageDraw.Draw(card)
        c.rounded_rectangle((0, 0, 519, 399), radius=28, fill=(250, 248, 242, 255))
        c.rounded_rectangle((26, 26, 493, 373), radius=14, fill=sky)
        c.polygon([(26, 373), (170, 200), (270, 300), (360, 170), (493, 373)], fill=ground)
        c.ellipse((380, 60, 450, 130), fill=(255, 214, 102, 255))
        card = card.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
        shadow = Image.new("RGBA", card.size, (0, 0, 0, 0))
        shadow.paste((0, 0, 0, 90), mask=card.split()[3])
        shadow = shadow.filter(ImageFilter.GaussianBlur(14))
        x, y = (S - card.width) // 2 + dx, (S - card.height) // 2 + dy
        img.alpha_composite(shadow, (x + 8, y + 16))
        img.alpha_composite(card, (x, y))

    photo(14, -70, -150, (120, 180, 220, 255), (70, 140, 90, 255))
    photo(-10, 70, -170, (240, 170, 120, 255), (150, 95, 70, 255))
    photo(2, 0, -110, (100, 160, 230, 255), (60, 120, 160, 255))
    # folder front
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((170, 560, 854, 880), radius=48, fill=(244, 180, 60, 255))
    d.rounded_rectangle((170, 600, 854, 880), radius=48, fill=(252, 198, 80, 255))
    d.rounded_rectangle((300, 680, 724, 720), radius=20, fill=(228, 160, 40, 255))
    return img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    icon = draw()
    icon.save(OUT / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    icon.save(OUT / "icon.icns")
    icon.resize((256, 256), Image.Resampling.LANCZOS).save(APP_ICON)
    print("wrote icon.ico, icon.icns and", APP_ICON)


if __name__ == "__main__":
    main()
