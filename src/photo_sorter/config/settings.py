"""Load settings: packaged defaults merged with an optional per-user TOML file."""

from __future__ import annotations

import logging
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScanSettings:
    skip_hidden: bool = True
    follow_symlinks: bool = False


@dataclass(frozen=True)
class AnalysisSettings:
    workers: int = 0
    max_image_pixels: int = 250_000_000


@dataclass(frozen=True)
class DuplicateSettings:
    phash_max_distance: int = 6
    min_phash_contrast: float = 8.0
    sharpness_max_side: int = 1024


@dataclass(frozen=True)
class EventSettings:
    gap_hours: float = 6.0
    gap_km: float = 25.0
    min_event_photos: int = 3
    reliable_time: tuple[str, ...] = ("high", "medium")

    def __post_init__(self) -> None:
        object.__setattr__(self, "reliable_time", tuple(self.reliable_time))


@dataclass(frozen=True)
class TripSettings:
    max_gap_hours: float = 48.0
    home_cell_km: float = 25.0
    home_min_days: int = 3
    home_radius_km: float = 50.0


@dataclass(frozen=True)
class ExportSettings:
    skip_extra_exact_copies: bool = True
    verify_copies: bool = True


@dataclass(frozen=True)
class VisualSettings:
    enabled: bool = True
    embedder: str = "siglip"
    device: str = "auto"
    batch_size: int = 16
    preview_side: int = 512
    person_masking: bool = True
    min_person_fraction: float = 0.02
    min_background_fraction: float = 0.3
    clothing_signal: bool = False
    nonphoto_min_prob: float = 0.75


@dataclass(frozen=True)
class GroupingSettings:
    w_visual: float = 0.3
    w_time: float = 0.35
    w_gps: float = 0.35
    time_scale_hours: float = 12.0
    distance_scale_km: float = 30.0
    split_similarity: float = 0.55
    split_min_gap_minutes: float = 30.0
    merge_event_similarity: float = 0.80
    merge_event_max_gap_hours: float = 12.0
    trip_similarity: float = 0.70
    attach_similarity: float = 0.70
    attach_margin: float = 0.03
    cluster_min_size: int = 5
    cluster_min_similarity: float = 0.72
    duplicate_confirm_similarity: float = 0.80
    w_clothing: float = 0.15


@dataclass(frozen=True)
class NamingSettings:
    places: bool = True
    labels: bool = True
    label_min_prob: float = 0.40
    label_min_margin: float = 0.10
    town_radius_km: float = 15.0
    region_radius_km: float = 150.0


@dataclass(frozen=True)
class LabelSpec:
    """A folder label and the text prompts that describe it to the zero-shot model."""

    name: str
    prompts: tuple[str, ...]


@dataclass(frozen=True)
class Settings:
    scan: ScanSettings = field(default_factory=ScanSettings)
    analysis: AnalysisSettings = field(default_factory=AnalysisSettings)
    duplicates: DuplicateSettings = field(default_factory=DuplicateSettings)
    events: EventSettings = field(default_factory=EventSettings)
    trips: TripSettings = field(default_factory=TripSettings)
    export: ExportSettings = field(default_factory=ExportSettings)
    visual: VisualSettings = field(default_factory=VisualSettings)
    grouping: GroupingSettings = field(default_factory=GroupingSettings)
    naming: NamingSettings = field(default_factory=NamingSettings)
    labels: tuple[LabelSpec, ...] = ()


_SECTIONS = {
    "scan": ScanSettings,
    "analysis": AnalysisSettings,
    "duplicates": DuplicateSettings,
    "events": EventSettings,
    "trips": TripSettings,
    "export": ExportSettings,
    "visual": VisualSettings,
    "grouping": GroupingSettings,
    "naming": NamingSettings,
}


def _read_default_toml() -> dict[str, Any]:
    text = resources.files("photo_sorter.config").joinpath("default_config.toml").read_text("utf-8")
    return tomllib.loads(text)


def parse_label(line: str) -> LabelSpec | None:
    """``Label: prompt; prompt`` or a bare ``label`` (prompt "a photo of a label")."""
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    name, _, rest = line.partition(":")
    name = name.strip()
    prompts = tuple(p.strip() for p in rest.split(";") if p.strip())
    if not name:
        return None
    return LabelSpec(name, prompts or (f"a photo of {name}",))


def read_labels(path: Path | None = None) -> tuple[LabelSpec, ...]:
    """Read the label list: one label per line, ``#`` starts a comment."""
    if path is not None and path.is_file():
        text = path.read_text("utf-8")
    else:
        text = resources.files("photo_sorter.config").joinpath("labels.txt").read_text("utf-8")
    specs = [parse_label(line) for line in text.splitlines()]
    seen: set[str] = set()
    unique = []
    for spec in specs:
        if spec and spec.name.casefold() not in seen:
            seen.add(spec.name.casefold())
            unique.append(spec)
    return tuple(unique)


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = {k: dict(v) if isinstance(v, dict) else v for k, v in base.items()}
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key].update(value)
        else:
            merged[key] = value
    return merged


def load_settings(user_config: Path | None = None, user_labels: Path | None = None) -> Settings:
    """Return settings from the packaged defaults, overridden by ``user_config`` if it exists.

    Unknown keys are logged and ignored so an old config file never stops the app.
    """
    data = _read_default_toml()
    if user_config is not None and user_config.is_file():
        try:
            data = _merge(data, tomllib.loads(user_config.read_text("utf-8")))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            log.warning("Ignoring unreadable config %s: %s", user_config, exc)

    sections: dict[str, Any] = {}
    for name, cls in _SECTIONS.items():
        values = data.get(name, {})
        known = set(cls.__dataclass_fields__)
        unknown = set(values) - known
        if unknown:
            log.warning("Unknown keys in [%s] ignored: %s", name, ", ".join(sorted(unknown)))
        sections[name] = cls(**{k: v for k, v in values.items() if k in known})
    return Settings(**sections, labels=read_labels(user_labels))
