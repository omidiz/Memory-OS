"""Exhaustive vector search with NumPy.

Exact, and quick enough for one person's pictures: 100,000 images take 300 MB and tens of milliseconds. No SQLite
extension is involved, because many Python builds on macOS cannot load any.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Collection

import numpy as np

BATCH = 4096


class VectorIndex:
    """The vectors of one model in memory. Every search first picks up rows added since the last one.

    Rows of forgotten images may linger here until the program ends, so callers say which images still count."""

    def __init__(self, model_id: str):
        self.model_id = model_id
        self._lock = threading.Lock()
        self._reset()

    def _reset(self) -> None:
        self._last = 0
        self._ids = np.empty(0, np.int64)
        self._matrix = np.empty((0, 0), np.float32)

    def _refresh(self, conn: sqlite3.Connection) -> tuple[np.ndarray, np.ndarray]:
        with self._lock:
            newest = conn.execute(
                "SELECT seq FROM sqlite_sequence WHERE name = 'embeddings'"
            ).fetchone()
            if (newest[0] if newest else 0) < self._last:  # the index was deleted and made anew
                self._reset()
            ids, parts = [self._ids], [self._matrix] if len(self._ids) else []
            rows = conn.execute(
                "SELECT id, asset_id, vector FROM embeddings WHERE model_id = ? AND id > ? ORDER BY id",
                (self.model_id, self._last),
            )
            while batch := rows.fetchmany(BATCH):
                ids.append(np.array([row["asset_id"] for row in batch], np.int64))
                joined = np.frombuffer(b"".join(row["vector"] for row in batch), np.float32)
                parts.append(joined.reshape(len(batch), -1))
                self._last = batch[-1]["id"]
            if len(ids) > 1:
                self._ids, self._matrix = np.concatenate(ids), np.concatenate(parts)
            return self._ids, self._matrix

    def nearest(
        self, conn: sqlite3.Connection, vector: np.ndarray, allowed: Collection[int], limit: int
    ) -> list[int]:
        """Asset ids, most similar first."""
        ids, matrix = self._refresh(conn)
        rows = np.flatnonzero(np.isin(ids, np.fromiter(allowed, np.int64, len(allowed))))
        if not len(rows):
            return []
        scores = (matrix @ vector)[rows]
        best = np.argsort(-scores, kind="stable")[:limit]
        return ids[rows[best]].tolist()
