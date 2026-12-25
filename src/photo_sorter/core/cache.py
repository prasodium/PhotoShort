"""SQLite cache of per-file analysis, so a second run (or a resumed run) is fast.

An entry is valid only while the file's path, size and modified time are unchanged and
the analysis version matches. The cache holds metadata and hashes, never pixels.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from photo_sorter.core.models import PhotoRecord

# Bump when the analysis output changes, so old entries are recomputed.
ANALYSIS_VERSION = 1


class AnalysisCache:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS analysis ("
            " path TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER,"
            " version INTEGER, data TEXT)"
        )
        self._conn.commit()

    def get(self, path: str, size: int, mtime_ns: int) -> PhotoRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM analysis WHERE path=? AND size=? AND mtime_ns=? AND version=?",
                (path, size, mtime_ns, ANALYSIS_VERSION),
            ).fetchone()
        if row is None:
            return None
        try:
            return PhotoRecord.from_dict(json.loads(row[0]))
        except (ValueError, TypeError, KeyError):
            return None

    def put_many(self, records: list[PhotoRecord]) -> None:
        if not records:
            return
        rows = [
            (r.path, r.size, r.mtime_ns, ANALYSIS_VERSION, json.dumps(r.to_dict())) for r in records
        ]
        with self._lock:
            self._conn.executemany("INSERT OR REPLACE INTO analysis VALUES (?,?,?,?,?)", rows)
            self._conn.commit()

    def clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM analysis")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
