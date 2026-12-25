"""Plain data types shared by the pipeline and the interface."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


class Confidence(StrEnum):
    """How far a metadata value can be trusted."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    VERY_LOW = "very_low"
    NONE = "none"

    @property
    def score(self) -> float:
        return _CONFIDENCE_SCORE[self]


_CONFIDENCE_SCORE = {
    Confidence.HIGH: 0.95,
    Confidence.MEDIUM: 0.7,
    Confidence.LOW: 0.4,
    Confidence.VERY_LOW: 0.15,
    Confidence.NONE: 0.0,
}


class TimeSource(StrEnum):
    """Where a capture time came from, best first."""

    EXIF_ORIGINAL = "exif_original"  # DateTimeOriginal: when the shutter fired
    EXIF_DIGITIZED = "exif_digitized"  # DateTimeDigitized
    EXIF_DATETIME = "exif_datetime"  # IFD0 DateTime: may be the last edit time
    FILENAME = "filename"  # camera-style name such as IMG_20250314_101500
    FILENAME_SCREENSHOT = "filename_screenshot"
    FILENAME_WHATSAPP = "filename_whatsapp"  # often the sending date, not the capture date
    FILENAME_GENERIC = "filename_generic"  # a bare date somewhere in the name
    FILE_MTIME = "file_mtime"  # file system time: often the copy or download time
    NONE = "none"


class GpsSource(StrEnum):
    EXIF = "exif"
    NONE = "none"


class DuplicateKind(StrEnum):
    EXACT = "exact"  # byte-identical files
    SIMILAR = "similar"  # near-duplicates: resized, recompressed, edited or burst shots


@dataclass
class PhotoRecord:
    """Everything step 1 learns about one readable image file."""

    path: str
    rel_path: str
    size: int
    mtime_ns: int
    format: str = ""
    width: int = 0
    height: int = 0
    sha256: str = ""
    captured_at: datetime | None = None
    utc_offset: str | None = None  # "+05:45" when the camera recorded it
    time_source: TimeSource = TimeSource.NONE
    time_confidence: Confidence = Confidence.NONE
    gps_lat: float | None = None
    gps_lon: float | None = None
    gps_alt: float | None = None
    gps_source: GpsSource = GpsSource.NONE
    gps_confidence: Confidence = Confidence.NONE
    camera_make: str = ""
    camera_model: str = ""
    software: str = ""
    phash: str = ""  # 16 hex digits = 64 bits
    contrast: float = 0.0  # grey std at 32x32; flat images (documents, solid colours) are low
    sharpness: float = 0.0  # variance of the Laplacian; compare only within a duplicate set

    @property
    def has_gps(self) -> bool:
        return self.gps_lat is not None and self.gps_lon is not None

    @property
    def pixels(self) -> int:
        return self.width * self.height

    @property
    def metadata_completeness(self) -> int:
        """Count of useful metadata fields, for picking the best copy."""
        return sum(
            (
                self.time_source in _EXIF_TIME_SOURCES,
                self.has_gps,
                bool(self.camera_make or self.camera_model),
                self.utc_offset is not None,
            )
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["captured_at"] = self.captured_at.isoformat() if self.captured_at else None
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PhotoRecord:
        data = dict(data)
        if data.get("captured_at"):
            data["captured_at"] = datetime.fromisoformat(data["captured_at"])
        data["time_source"] = TimeSource(data.get("time_source", "none"))
        data["time_confidence"] = Confidence(data.get("time_confidence", "none"))
        data["gps_source"] = GpsSource(data.get("gps_source", "none"))
        data["gps_confidence"] = Confidence(data.get("gps_confidence", "none"))
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in data.items() if k in known})


_EXIF_TIME_SOURCES = {TimeSource.EXIF_ORIGINAL, TimeSource.EXIF_DIGITIZED, TimeSource.EXIF_DATETIME}


@dataclass(frozen=True)
class FileProblem:
    """A file that was found but not processed, with the reason."""

    path: str
    rel_path: str
    reason: str


@dataclass
class DuplicateMember:
    path: str
    relation: DuplicateKind  # exact if byte-identical to another member, else similar
    label: str  # for example "DUP-004 exact"


@dataclass
class DuplicateSet:
    """A group of matching photos. Nothing in it is selected for deletion by default."""

    id: str  # "DUP-001"
    kind: DuplicateKind  # exact only if every member is byte-identical
    members: list[DuplicateMember]
    suggested_best: str  # path of the suggested copy to keep
    suggestion_reason: str
    max_distance: int = 0  # largest pHash distance to the suggested copy

    @property
    def paths(self) -> list[str]:
        return [m.path for m in self.members]


@dataclass
class AnalysisResult:
    """Output of scanning and reading every file in a folder."""

    root: str
    records: list[PhotoRecord] = field(default_factory=list)
    unreadable: list[FileProblem] = field(default_factory=list)
    videos: list[FileProblem] = field(default_factory=list)
    unsupported: list[FileProblem] = field(default_factory=list)
    duplicate_sets: list[DuplicateSet] = field(default_factory=list)
    seconds: float = 0.0
    cache_hits: int = 0
    cancelled: bool = False

    def record_by_path(self) -> dict[str, PhotoRecord]:
        return {r.path: r for r in self.records}


class GroupKind(StrEnum):
    EVENT = "event"  # one occasion: photos close in time and place
    OTHER = "other"  # monthly folder for events too small to stand alone
    VISUAL = "visual"  # undated photos that look alike (HDBSCAN cluster)
    SCREENSHOTS = "screenshots"
    DOCUMENTS = "documents"
    RECEIPTS = "receipts"
    MEMES = "memes"
    REVIEW = "review"  # not enough evidence to place the photo


@dataclass
class Assignment:
    """Why a photo is in its group, and how sure the app is."""

    path: str
    group_id: str
    reason: str
    confidence: float


@dataclass
class Group:
    id: str  # "G001"
    kind: GroupKind
    folder: str  # output path relative to the export root, "/"-separated
    paths: list[str] = field(default_factory=list)
    start: datetime | None = None
    end: datetime | None = None
    lat: float | None = None  # centroid of the photos with GPS
    lon: float | None = None
    gps_count: int = 0
    trip_id: str | None = None
    reason: str = ""  # why these photos are together
    place: str | None = None  # from GPS (step 4); None when unknown, never guessed
    label: str | None = None  # zero-shot label (step 4); "Other" when unsure
    name_reason: str = ""  # how the place and label were chosen


@dataclass
class Trip:
    """Consecutive events away from home: one top-level folder, events as subfolders."""

    id: str  # "T01"
    folder: str
    event_ids: list[str]
    start: datetime
    end: datetime
    reason: str = ""
    place: str | None = None
    label: str | None = None
    name_reason: str = ""


@dataclass
class GroupingResult:
    groups: list[Group] = field(default_factory=list)
    trips: list[Trip] = field(default_factory=list)
    assignments: dict[str, Assignment] = field(default_factory=dict)
    home: tuple[float, float] | None = None

    def group(self, group_id: str) -> Group:
        return next(g for g in self.groups if g.id == group_id)


@dataclass
class VisualFeatures:
    """Per-photo output of the vision models (step 3)."""

    path: str
    scene: Any  # np.ndarray: unit vector used for grouping (people masked when useful)
    raw: Any  # np.ndarray: unit vector of the unmasked photo
    person_fraction: float = 0.0
    masked: bool = False
    clothing: Any = None  # np.ndarray or None: people-only embedding (optional signal)
    nonphoto: str = "photo"  # photo, document, receipt, meme or screenshot
    nonphoto_prob: float = 0.0


@dataclass(frozen=True)
class LabelSpace:
    """Folder labels as text embeddings (step 4), computed in ``ml`` and used in ``core``.

    ``vectors`` holds one unit vector per label (the mean of its prompts), in the same
    space as ``VisualFeatures.raw``.
    """

    names: tuple[str, ...]
    vectors: Any  # np.ndarray, shape (labels, dim)
    scale: float = 100.0  # softmax temperature (the model's logit scale)
