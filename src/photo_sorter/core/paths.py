"""Standard per-user folders for settings, cache and logs on each operating system."""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

from platformdirs import user_cache_path, user_config_path, user_log_path

from photo_sorter import APP_ID


def config_dir() -> Path:
    return user_config_path(APP_ID, appauthor=False)


def cache_dir() -> Path:
    return user_cache_path(APP_ID, appauthor=False)


def log_dir() -> Path:
    return user_log_path(APP_ID, appauthor=False)


def config_file() -> Path:
    return config_dir() / "config.toml"


def labels_file() -> Path:
    return config_dir() / "labels.txt"


def analysis_cache_file() -> Path:
    return cache_dir() / "analysis.sqlite3"


def feature_cache_file() -> Path:
    return cache_dir() / "features.sqlite3"


def models_dir() -> Path:
    return cache_dir() / "models"


def deletion_log_file() -> Path:
    return log_dir() / "deletions.jsonl"


def setup_logging(level: int = logging.INFO) -> Path:
    """Log to a rotating file in the user log folder and to stderr. Returns the log path."""
    directory = log_dir()
    directory.mkdir(parents=True, exist_ok=True)
    log_file = directory / "photo_sorter.log"
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file_handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    stream = logging.StreamHandler()
    stream.setFormatter(formatter)
    root = logging.getLogger()
    root.setLevel(level)
    root.handlers[:] = [file_handler, stream]
    return log_file
