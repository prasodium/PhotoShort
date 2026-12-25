"""Build the openly licensed demo dataset from Wikimedia Commons.

Two modes:

    python scripts/fetch_demo_dataset.py discover   # choose files, write data/demo_dataset.json
    python scripts/fetch_demo_dataset.py build OUT  # download those files and build the scenario

``build`` writes a folder that looks like a real mixed photo folder (camera photos with
EXIF time and GPS, WhatsApp copies without metadata, undated downloads) plus
``labels.csv`` (the right answer for evaluation) and ``CREDITS.md`` (author, licence and
source of every image). Images are not stored in the repository.

Only CC0, public-domain, CC BY and CC BY-SA images are used. The build re-encodes each
image at most 1280 px wide and replaces its metadata with the scenario's date and place;
CREDITS.md records these changes, as the licences require.
"""

from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

USER_AGENT = "PhotoSorterDemoFetcher/0.1 (open-source demo dataset script)"
API = "https://commons.wikimedia.org/w/api.php"
LIST_FILE = Path(__file__).resolve().parents[1] / "data" / "demo_dataset.json"
PER_SCENE = 12
WIDTH = 1280
ALLOWED = re.compile(r"^(CC0|Public domain|CC BY(-SA)? \d\.\d)", re.I)

# label, Commons category, trip, first photo time, GPS (None = no GPS)
SCENES: list[tuple[str, str, str | None, str | None, tuple[float, float] | None]] = [
    ("Nepal: Swayambhunath", "Swayambhunath", "Nepal tour", "2025-03-14 09:00", (27.7149, 85.2904)),
    ("Nepal: Boudhanath", "Boudhanath", "Nepal tour", "2025-03-15 10:00", (27.7215, 85.3620)),
    ("Nepal: Phewa Lake", "Phewa Lake", "Nepal tour", "2025-03-17 08:00", (28.2153, 83.9455)),
    ("Nepal: Annapurna Base Camp", "Annapurna Base Camp", "Nepal tour", "2025-03-19 07:00",
     (28.5308, 83.8781)),
    ("Kolkata: Victoria Memorial", "Victoria Memorial, Kolkata", None, "2024-12-08 15:00",
     (22.5448, 88.3426)),
    ("Kolkata: Howrah Bridge", "Howrah Bridge", None, "2025-01-12 16:00", (22.5851, 88.3468)),
    ("Kolkata: Dakshineswar temple", "Dakshineswar Kali Temple", None, "2025-02-02 08:00",
     (22.6548, 88.3575)),
    ("Puri beach trip", "Puri Beach", "Puri trip", "2024-10-20 07:00", None),
    ("Food (undated downloads)", "Thali", None, None, None),
]  # fmt: skip

# What a person would expect as folder label and place: the honest target for evaluate.
# Annapurna Base Camp and Puri are kept even though the app cannot produce them (no town
# near the camp; no GPS at Puri), so the place score shows that limit instead of hiding it.
EXPECTED: dict[str, tuple[str, str]] = {
    "Nepal: Swayambhunath": ("Temple", "Kathmandu"),
    "Nepal: Boudhanath": ("Temple", "Kathmandu"),
    "Nepal: Phewa Lake": ("Nature", "Pokhara"),
    "Nepal: Annapurna Base Camp": ("Trek", "Annapurna"),
    "Kolkata: Victoria Memorial": ("Tour", "Kolkata"),
    "Kolkata: Howrah Bridge": ("Tour", "Kolkata"),
    "Kolkata: Dakshineswar temple": ("Temple", "Kolkata"),
    "Puri beach trip": ("Nature", "Puri"),
    "Food (undated downloads)": ("Food", ""),
}


def _get(url: str, retries: int = 6) -> bytes:
    delay = 2.0
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == retries - 1:
                raise
            wait = float(exc.headers.get("Retry-After") or delay)
            print(f"  server busy ({exc.code}), waiting {wait:.0f} s", file=sys.stderr)
            time.sleep(wait)
            delay *= 2
    raise RuntimeError("unreachable")


def _api(**params: str) -> dict:
    params.update(format="json", formatversion="2")
    time.sleep(1.0)  # be polite to Wikimedia
    return json.loads(_get(f"{API}?{urllib.parse.urlencode(params)}"))


def _plain(value: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", value or "")).strip()


def discover() -> None:
    """Pick PER_SCENE eligible JPEGs per category (sorted by title) and save the list."""
    chosen = []
    for label, category, *_ in SCENES:
        result = _api(
            action="query", generator="categorymembers", gcmtitle=f"Category:{category}",
            gcmtype="file", gcmlimit="200", prop="imageinfo",
            iiprop="url|size|mime|extmetadata", iiurlwidth=str(WIDTH),
            iiextmetadatafilter="LicenseShortName|LicenseUrl|Artist|Credit",
        )  # fmt: skip
        pages = sorted(result.get("query", {}).get("pages", []), key=lambda p: p["title"])
        picked = 0
        for page in pages:
            info = page["imageinfo"][0]
            meta = info.get("extmetadata", {})
            licence = meta.get("LicenseShortName", {}).get("value", "")
            if info["mime"] != "image/jpeg" or info["width"] < WIDTH or not ALLOWED.match(licence):
                continue
            chosen.append({
                "scene": label,
                "title": page["title"],
                "page_url": info["descriptionurl"],
                "thumb_url": info["thumburl"],
                "licence": licence,
                "licence_url": meta.get("LicenseUrl", {}).get("value", ""),
                "author": _plain(meta.get("Artist", {}).get("value", "")) or "unknown",
            })  # fmt: skip
            picked += 1
            if picked == PER_SCENE:
                break
        print(f"{label}: {picked} images")
    LIST_FILE.parent.mkdir(exist_ok=True)
    LIST_FILE.write_text(json.dumps(chosen, indent=2, ensure_ascii=False) + "\n", "utf-8")
    print(f"Wrote {len(chosen)} entries to {LIST_FILE}")


def build(out: Path) -> None:
    """Download the listed images and lay them out as a realistic mixed folder."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from PIL import Image

    from photo_sorter.demo import make_exif

    entries = json.loads(LIST_FILE.read_text("utf-8"))
    raw = out / ".download_cache"
    raw.mkdir(parents=True, exist_ok=True)
    scenes = {s[0]: s for s in SCENES}
    labels, credits = [], []
    by_scene: dict[str, list[dict]] = {}
    for entry in entries:
        by_scene.setdefault(entry["scene"], []).append(entry)

    for label, items in by_scene.items():
        _, _, trip, start_text, gps = scenes[label]
        start = datetime.strptime(start_text, "%Y-%m-%d %H:%M") if start_text else None
        for i, entry in enumerate(items):
            cache = raw / (hashlib.sha1(entry["thumb_url"].encode()).hexdigest() + ".jpg")
            if not cache.exists():
                print(f"downloading {entry['title']}", file=sys.stderr)
                cache.write_bytes(_get(entry["thumb_url"]))
                time.sleep(0.5)
            with Image.open(io.BytesIO(cache.read_bytes())) as img:
                img = img.convert("RGB")
            img.thumbnail((WIDTH, WIDTH))

            when = None
            if start is not None:
                when = start + timedelta(minutes=25 * i)
                if label == "Puri beach trip" and i >= len(items) // 2:
                    when += timedelta(hours=22)  # second day of the trip
            whatsapp = start is not None and i % 4 == 3  # every 4th photo lost its metadata
            if start is None:
                rel = f"Downloads/food_{i + 1:02d}.jpg"
                img.save(out / _mk(out, rel), quality=90)
            elif whatsapp:
                sent = when + timedelta(days=2)
                rel = f"WhatsApp/IMG-{sent:%Y%m%d}-WA{len(labels):04d}.jpg"
                small = img.copy()
                small.thumbnail((1600, 1600))
                small.save(out / _mk(out, rel), quality=75)
            else:
                rel = f"Camera/IMG_{when:%Y%m%d_%H%M%S}.jpg"
                img.save(out / _mk(out, rel), quality=92, exif=make_exif(when, gps, offset=None))
            expected_label, expected_place = EXPECTED[label]
            labels.append({
                "path": rel, "event": label, "trip": trip or "",
                "label": expected_label, "place": expected_place,
            })  # fmt: skip
            credits.append((rel, entry))

    with open(out / "labels.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["path", "event", "trip", "label", "place"])
        writer.writeheader()
        writer.writerows(labels)
    lines = [
        "# Demo dataset credits", "",
        "Images from Wikimedia Commons. Changes: resized to at most 1280 px, re-encoded as "
        "JPEG, original metadata removed and replaced with a made-up date and place for "
        "the demo scenario; some files renamed like WhatsApp copies.", "",
        "| File | Original | Author | Licence |", "| --- | --- | --- | --- |",
    ]  # fmt: skip
    for rel, e in credits:
        author = e["author"].replace("|", "/").replace("\n", " ")
        lines.append(
            f"| {rel} | [{e['title']}]({e['page_url']}) | {author} | "
            f"[{e['licence']}]({e['licence_url']}) |"
        )
    (out / "CREDITS.md").write_text("\n".join(lines) + "\n", "utf-8")
    print(f"Built {len(labels)} photos in {out}")


def _mk(out: Path, rel: str) -> str:
    (out / rel).parent.mkdir(parents=True, exist_ok=True)
    return rel


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "discover":
        discover()
    elif len(sys.argv) == 3 and sys.argv[1] == "build":
        build(Path(sys.argv[2]))
    else:
        print(__doc__)
        sys.exit(2)
