"""Distances on the Earth's surface."""

from __future__ import annotations

import math

EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def grid_cell(lat: float, lon: float, cell_km: float) -> tuple[int, int]:
    """Roughly square grid cell of about ``cell_km`` per side (narrower longitude near poles)."""
    lat_step = cell_km / 111.0
    lon_step = cell_km / (111.0 * max(0.1, math.cos(math.radians(lat))))
    return (math.floor(lat / lat_step), math.floor(lon / lon_step))


def centroid(points: list[tuple[float, float]]) -> tuple[float, float] | None:
    """Mean position via 3D unit vectors (safe across the 180th meridian)."""
    if not points:
        return None
    x = y = z = 0.0
    for lat, lon in points:
        la, lo = math.radians(lat), math.radians(lon)
        x += math.cos(la) * math.cos(lo)
        y += math.cos(la) * math.sin(lo)
        z += math.sin(la)
    n = len(points)
    x, y, z = x / n, y / n, z / n
    return (
        round(math.degrees(math.atan2(z, math.hypot(x, y))), 6),
        round(math.degrees(math.atan2(y, x)), 6),
    )
