"""Build the offline gazetteer used for place names: src/photo_sorter/data/places.tsv.gz

Source: GeoNames (https://www.geonames.org), licence CC BY 4.0.
  cities1000.zip       every populated place with at least 1,000 people
  admin1CodesASCII.txt names of states, provinces and regions
  countryInfo.txt      country names

Run this by hand to refresh the snapshot; the app itself never downloads place data.

    python scripts/build_places.py [--cache DIR]

``--cache`` keeps the downloaded files so a rerun does not fetch them again.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import sys
import urllib.request
import zipfile
from datetime import date
from pathlib import Path

BASE = "https://download.geonames.org/export/dump/"
OUT = Path(__file__).resolve().parents[1] / "src" / "photo_sorter" / "data"
# Sections of a city, and abandoned, destroyed or historical places.
SKIP_FEATURES = {"PPLX", "PPLQ", "PPLW", "PPLH", "PPLCH"}
USER_AGENT = "PhotoSorterGazetteerBuilder/0.1 (open-source script)"


CACHE: Path | None = None


def fetch(name: str) -> bytes:
    cached = CACHE / name if CACHE else None
    if cached and cached.is_file():
        return cached.read_bytes()
    req = urllib.request.Request(BASE + name, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    if cached:
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(data)
    return data


def main() -> None:
    global CACHE
    if len(sys.argv) == 3 and sys.argv[1] == "--cache":
        CACHE = Path(sys.argv[2])
    OUT.mkdir(parents=True, exist_ok=True)
    countries = {}
    for line in fetch("countryInfo.txt").decode("utf-8").splitlines():
        if line and not line.startswith("#"):
            parts = line.split("\t")
            countries[parts[0]] = parts[4]
    admin1 = {}
    for line in fetch("admin1CodesASCII.txt").decode("utf-8").splitlines():
        code, _name, ascii_name, *_ = line.split("\t")
        admin1[code] = ascii_name

    archive = zipfile.ZipFile(io.BytesIO(fetch("cities1000.zip")))
    rows = []
    with archive.open("cities1000.txt") as handle:
        for raw in io.TextIOWrapper(handle, encoding="utf-8"):
            p = raw.rstrip("\n").split("\t")
            # Columns: ASCII name (safe in folder names on every OS), latitude, longitude,
            # country, admin1 name, population, feature code.
            cc, a1, feature = p[8], p[10], p[7]
            if feature in SKIP_FEATURES or not p[2]:
                continue
            rows.append((
                p[2], round(float(p[4]), 4), round(float(p[5]), 4), cc,
                admin1.get(f"{cc}.{a1}", ""), int(p[14] or 0), p[7],
            ))  # fmt: skip
    rows.sort(key=lambda r: (r[3], r[1]))

    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter="\t", lineterminator="\n")
    writer.writerow(["name", "lat", "lon", "cc", "admin1", "population", "feature"])
    writer.writerows(rows)
    data = gzip.compress(buffer.getvalue().encode("utf-8"), compresslevel=9, mtime=0)
    (OUT / "places.tsv.gz").write_bytes(data)
    (OUT / "countries.json").write_text(
        json.dumps(dict(sorted(countries.items())), ensure_ascii=False, indent=0) + "\n", "utf-8"
    )
    meta = {
        "source": "GeoNames cities1000, admin1CodesASCII, countryInfo",
        "licence": "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)",
        "attribution": "Place names: GeoNames (https://www.geonames.org)",
        "built": date.today().isoformat(),
        "places": len(rows),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    (OUT / "places_meta.json").write_text(json.dumps(meta, indent=2) + "\n", "utf-8")
    print(json.dumps(meta, indent=2), file=sys.stderr)


if __name__ == "__main__":
    main()
