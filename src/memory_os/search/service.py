"""Hybrid search: words read inside the images plus similarity between the description and the picture."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

import numpy as np

from memory_os.models.base import ImageEmbedder
from memory_os.query_dates import Period
from memory_os.search.fusion import fuse
from memory_os.search.query import MIN_PREFIX, Query, matches, parse
from memory_os.search.vectors import VectorIndex

CANDIDATES = 200  # per ranking
# An image with all the query's words outranks any that merely looks right, but one shared word means little: the
# weight falls with the cube of the share of words found (docs/benchmarks.md has the comparison).
TEXT_WEIGHT = 3.0
PERIOD_BOOST = (
    1.5  # dates of copied files are unreliable, so a date in the query lifts results but hides none
)


@dataclass(frozen=True)
class Hit:
    asset_id: int
    score: float
    by_text: bool
    in_period: bool
    matched: tuple[str, ...] = ()  # query keywords found in the text


@dataclass(frozen=True)
class Results:
    query: Query
    hits: list[Hit]


def search(
    conn: sqlite3.Connection,
    vectors: VectorIndex,
    embedder: ImageEmbedder,
    text: str,
    *,
    today: date | None = None,
    only: Period | None = None,
    limit: int = 60,
) -> Results:
    """``only`` is a hard filter, chosen by the user; a period written in the query is just a preference."""
    query = parse(text, today or date.today())
    if not query.description:  # only a time: everything from then, newest first
        return Results(
            query, [Hit(i, 0.0, False, True) for i in recent(conn, [query.period, only], limit)]
        )
    matched = _by_text(conn, query.keywords, only)
    similar = vectors.nearest(
        conn, embedder.embed_text(query.description), ids_in(conn, only), CANDIDATES
    )
    coverage = {
        i: TEXT_WEIGHT * (len(words) / len(query.keywords)) ** 3 for i, words in matched.items()
    }
    scores = fuse([(matched, coverage), (similar, 1.0)])
    dated = scores.keys() & ids_in(conn, query.period) if query.period else set()
    for id_ in dated:
        scores[id_] *= PERIOD_BOOST
    best = sorted(scores.items(), key=lambda item: -item[1])[:limit]
    hits = [
        Hit(id_, score, id_ in matched, id_ in dated, tuple(matched.get(id_, ())))
        for id_, score in best
    ]
    return Results(query, hits)


def similar_to(
    conn: sqlite3.Connection, vectors: VectorIndex, asset_id: int, limit: int = 60
) -> list[int]:
    row = conn.execute(
        "SELECT vector FROM embeddings WHERE asset_id = ? AND model_id = ?",
        (asset_id, vectors.model_id),
    ).fetchone()
    if row is None:
        return []
    vector = np.frombuffer(row["vector"], np.float32)
    return vectors.nearest(conn, vector, ids_in(conn, None) - {asset_id}, limit)


def _by_text(
    conn: sqlite3.Connection, keywords: list[str], only: Period | None
) -> dict[int, list[str]]:
    """Images containing any keyword -> the keywords they contain, most keywords first."""
    if not keywords:
        return {}
    match = " OR ".join(f'"{k}"*' if len(k) >= MIN_PREFIX else f'"{k}"' for k in keywords)
    rows = conn.execute(
        f"""SELECT t.rowid AS id, t.body FROM asset_text t JOIN assets a ON a.id = t.rowid
            WHERE asset_text MATCH ? AND {_FILTER} ORDER BY bm25(asset_text) LIMIT ?""",
        (match, *bounds(only), CANDIDATES),
    ).fetchall()
    found = {}
    for row in rows:
        words = row["body"].split()
        found[row["id"]] = [k for k in keywords if any(matches(w, k) for w in words)]
    return dict(sorted(found.items(), key=lambda item: -len(item[1])))


_FILTER = "a.taken_at >= ? AND a.taken_at < ?"


def bounds(period: Period | None) -> tuple[str, str]:
    """``taken_at`` is ISO text, so dates compare as strings; "T~" sorts after every time of that day."""
    return (period.start.isoformat(), f"{period.end.isoformat()}T~") if period else ("", "~")


def ids_in(conn: sqlite3.Connection, period: Period | None) -> set[int]:
    rows = conn.execute(
        f"SELECT a.id FROM assets a WHERE {_FILTER} AND a.status = 'done'", bounds(period)
    )
    return {row["id"] for row in rows}


def recent(conn: sqlite3.Connection, periods: Iterable[Period | None], limit: int) -> list[int]:
    """Newest first, inside all the given periods."""
    limits = [bounds(period) for period in periods]
    rows = conn.execute(
        """SELECT id FROM assets WHERE taken_at >= ? AND taken_at < ? AND status = 'done'
           ORDER BY taken_at DESC LIMIT ?""",
        (max(start for start, _ in limits), min(end for _, end in limits), limit),
    )
    return [row["id"] for row in rows]
