"""Offline reverse geocoding from a bundled GeoNames snapshot (CC BY 4.0).

No network access: the gazetteer ships with the app (``photo_sorter/data``). For a point
it returns the town people would name, the state or region, and the country. A place is
never invented: far from any populated place only the region or country is given, and
in the open sea nothing.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

import numpy as np

TOWN_RADIUS_KM = 15.0  # beyond this, name the region instead of a town
REGION_RADIUS_KM = 150.0  # beyond this from any place, give no name at all
_EARTH_KM = 6371.0088


@dataclass(frozen=True)
class Place:
    town: str | None  # None when no populated place is close enough
    region: str  # admin1: state, province or region ("" if unknown)
    country: str
    country_code: str
    distance_km: float  # to the chosen town, or to the nearest place if no town


class Gazetteer:
    def __init__(self) -> None:
        from sklearn.neighbors import BallTree

        data = resources.files("photo_sorter.data")
        rows = list(
            csv.DictReader(
                io.StringIO(gzip.decompress(data.joinpath("places.tsv.gz").read_bytes()).decode()),
                delimiter="\t",
            )
        )
        self.countries: dict[str, str] = json.loads(data.joinpath("countries.json").read_text())
        self.names = [r["name"] for r in rows]
        self.regions = [r["admin1"] for r in rows]
        self.codes = [r["cc"] for r in rows]
        self.population = np.array([int(r["population"]) for r in rows], dtype=np.int64)
        coords = np.radians(np.array([[float(r["lat"]), float(r["lon"])] for r in rows]))
        self.tree = BallTree(coords, metric="haversine")

    def lookup_many(
        self,
        points: Sequence[tuple[float, float]],
        *,
        town_radius_km: float = TOWN_RADIUS_KM,
        region_radius_km: float = REGION_RADIUS_KM,
        k: int = 64,
    ) -> list[Place | None]:
        """Look up many points at once (a few hundred microseconds each).

        ``k`` neighbours are considered so that, in a dense city, the city itself is among
        them and wins over its districts.
        """
        if not points:
            return []
        query = np.radians(np.asarray(points, dtype=np.float64))
        dist, idx = self.tree.query(query, k=min(k, len(self.names)))
        return [
            self._choose(d * _EARTH_KM, i, town_radius_km, region_radius_km)
            for d, i in zip(dist, idx, strict=True)
        ]

    def lookup(self, lat: float, lon: float) -> Place | None:
        return self.lookup_many([(lat, lon)])[0]

    def _choose(
        self, dist_km: np.ndarray, idx: np.ndarray, town_radius: float, region_radius: float
    ) -> Place | None:
        nearest = int(idx[0])
        if dist_km[0] > region_radius:
            return None
        cc = self.codes[nearest]
        country = self.countries.get(cc, cc)
        near = [(float(d), int(i)) for d, i in zip(dist_km, idx, strict=True) if d <= town_radius]
        if not near:
            return Place(None, self.regions[nearest], country, cc, float(dist_km[0]))
        # The town people would name: bigger places win unless much farther away.
        d, i = max(near, key=lambda di: math.log10(self.population[di[1]] + 10) - di[0] / 5)
        return Place(self.names[i], self.regions[i], self.countries.get(self.codes[i], cc),
                     self.codes[i], d)  # fmt: skip


@lru_cache(maxsize=1)
def gazetteer() -> Gazetteer:
    """Load once per process (about half a second)."""
    return Gazetteer()


@dataclass(frozen=True)
class PlaceName:
    name: str | None  # what goes in the folder name, or None
    level: str  # town, region, country, countries or none
    reason: str


# Share of the photos with GPS that must agree before a place is used at each level.
MIN_SHARE = {"town": 0.6, "region": 0.75, "country": 0.75}


def common_place(places: Sequence[Place | None]) -> PlaceName:
    """The most specific place that most photos with GPS share (see ``MIN_SHARE``).

    A trip through Kathmandu and Pokhara is named "Nepal", not after the province that
    holds half of it. Photos in two countries give both; three or more give none, rather
    than a name that fits only part of the group.
    """
    known = [p for p in places if p is not None]
    if not known:
        return PlaceName(None, "none", "no photo has GPS")
    n = len(known)
    for level, key in (
        ("town", lambda p: p.town),
        ("region", lambda p: p.region),
        ("country", lambda p: p.country),
    ):
        values = Counter(key(p) for p in known if key(p))
        if values:
            value, count = values.most_common(1)[0]
            if count / n >= MIN_SHARE[level]:
                return PlaceName(value, level, f"{level} of {count} of {n} photos with GPS")
    countries = Counter(p.country for p in known)
    if len(countries) == 2:
        names = sorted(countries)
        return PlaceName("-".join(names), "countries", f"photos in {' and '.join(names)}")
    return PlaceName(None, "none", f"photos spread over {len(countries)} countries")
