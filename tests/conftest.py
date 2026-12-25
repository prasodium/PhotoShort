"""Shared fixtures. All test images are generated; no real photos are used."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from photo_sorter.config import load_settings
from photo_sorter.demo import make_exif, save_photo, scene


@pytest.fixture
def settings():
    return load_settings()


@pytest.fixture
def photo(tmp_path: Path):
    """Factory: photo(name, seed=1, when=None, gps=None, size=(640, 480)) -> Path."""

    def make(
        name: str,
        seed: int = 1,
        when: datetime | None = None,
        gps: tuple[float, float] | None = None,
        size: tuple[int, int] = (640, 480),
        exif: bool = True,
    ) -> Path:
        path = tmp_path / name
        exif_data = make_exif(when, gps) if exif and (when or gps) else None
        return save_photo(path, scene(seed, size), exif_data)

    return make
