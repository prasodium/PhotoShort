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


FEATURE_VERSION = 1


class FeatureCache:
    """Embeddings keyed by file content (SHA-256) and model settings, stored as float16."""

    def __init__(self, db_path: Path | str) -> None:
        if str(db_path) != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS features ("
            " sha TEXT, variant TEXT, scene BLOB, raw BLOB, clothing BLOB, meta TEXT,"
            " PRIMARY KEY (sha, variant))"
        )
        self._conn.commit()

    @staticmethod
    def variant(model: str, masking: bool, clothing: bool) -> str:
        return f"v{FEATURE_VERSION}:{model}:mask={int(masking)}:cloth={int(clothing)}"

    def get_many(self, shas: list[str], variant: str) -> dict[str, tuple]:
        import numpy as np

        found: dict[str, tuple] = {}
        with self._lock:
            for start in range(0, len(shas), 500):
                chunk = shas[start : start + 500]
                marks = ",".join("?" * len(chunk))
                rows = self._conn.execute(
                    f"SELECT sha, scene, raw, clothing, meta FROM features "
                    f"WHERE variant=? AND sha IN ({marks})",
                    [variant, *chunk],
                ).fetchall()
                for sha, scene, raw, clothing, meta in rows:
                    found[sha] = (
                        np.frombuffer(scene, np.float16).astype(np.float32),
                        np.frombuffer(raw, np.float16).astype(np.float32),
                        np.frombuffer(clothing, np.float16).astype(np.float32)
                        if clothing
                        else None,
                        json.loads(meta),
                    )
        return found

    def put_many(self, variant: str, rows: list[tuple]) -> None:
        """rows: (sha, scene, raw, clothing or None, meta dict)."""
        import numpy as np

        data = [
            (sha, variant, np.asarray(s, np.float16).tobytes(), np.asarray(r, np.float16).tobytes(),
             None if c is None else np.asarray(c, np.float16).tobytes(), json.dumps(meta))
            for sha, s, r, c, meta in rows
        ]  # fmt: skip
        with self._lock:
            self._conn.executemany("INSERT OR REPLACE INTO features VALUES (?,?,?,?,?,?)", data)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
