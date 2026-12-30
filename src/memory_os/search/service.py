"""Hybrid search: words read inside the images plus similarity between the description and the picture."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from memory_os.models.base import ImageEmbedder
from memory_os.query_dates import Period
from memory_os.search.fusion import fuse
from memory_os.search.query import Query, parse

CANDIDATES = 200  # per ranking
TEXT_WEIGHT = 1.5  # all the words being there says more than looking similar
PERIOD_BOOST = (
    1.5  # dates of copied files are unreliable, so a date in the query lifts results but hides none
)
MIN_PREFIX = 3  # shorter words must match exactly


@dataclass(frozen=True)
class Hit:
    asset_id: int
    score: float
    by_text: bool
    by_image: bool
    in_period: bool
    matched: tuple[str, ...] = ()  # query keywords found in the text


@dataclass(frozen=True)
class Results:
    query: Query
    hits: list[Hit]


def search(
    conn: sqlite3.Connection,
    embedder: ImageEmbedder,
    text: str,
    *,
    today: date | None = None,
    only: Period | None = None,
    limit: int = 60,
) -> Results:
    """``only`` is a hard filter, chosen by the user; a period written in the query is just a preference."""
    query = parse(text, today or date.today())
    matched = _by_text(conn, query.keywords, only)
    similar = (
        _by_vector(conn, embedder.model_id, embedder.embed_text(query.description).tobytes(), only)
        if query.description
        else []
    )
    if not query.description and query.period:  # only a time: everything from then, newest first
        ids = _ids_in(conn, query.period, only, limit)
        return Results(query, [Hit(i, 0.0, False, False, True) for i in ids])
    coverage = {
        id_: TEXT_WEIGHT * len(words) / len(query.keywords) for id_, words in matched.items()
    }
    scores = fuse([(matched, coverage), (similar, 1.0)])
    dated = _in_period(conn, scores, query.period)
    for id_ in dated:
        scores[id_] *= PERIOD_BOOST
    looks = set(similar)
    hits = [
        Hit(id_, score, id_ in matched, id_ in looks, id_ in dated, tuple(matched.get(id_, ())))
        for id_, score in sorted(scores.items(), key=lambda item: -item[1])[:limit]
    ]
    return Results(query, hits)


def similar_to(
    conn: sqlite3.Connection, model_id: str, asset_id: int, limit: int = 60
) -> list[int]:
    row = conn.execute(
        "SELECT vector FROM embeddings WHERE asset_id = ? AND model_id = ?", (asset_id, model_id)
    ).fetchone()
    if row is None:
        return []
    return [i for i in _by_vector(conn, model_id, row["vector"], None, limit + 1) if i != asset_id][
        :limit
    ]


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
        found[row["id"]] = [
            k
            for k in keywords
            if any(w == k or (len(k) >= MIN_PREFIX and w.startswith(k)) for w in words)
        ]
    return dict(sorted(found.items(), key=lambda item: -len(item[1])))


def _by_vector(
    conn: sqlite3.Connection,
    model_id: str,
    vector: bytes,
    only: Period | None,
    limit: int = CANDIDATES,
) -> list[int]:
    rows = conn.execute(
        f"""SELECT e.asset_id FROM embeddings e JOIN assets a ON a.id = e.asset_id
            WHERE e.model_id = ? AND {_FILTER} ORDER BY vec_distance_cosine(e.vector, ?) LIMIT ?""",
        (model_id, *bounds(only), vector, limit),
    )
    return [row["asset_id"] for row in rows]


_FILTER = "a.taken_at >= ? AND a.taken_at < ?"


def bounds(period: Period | None) -> tuple[str, str]:
    """``taken_at`` is ISO text, so dates compare as strings; "T~" sorts after every time of that day."""
    return (period.start.isoformat(), f"{period.end.isoformat()}T~") if period else ("", "~")


def _in_period(conn: sqlite3.Connection, ids: dict[int, float], period: Period | None) -> set[int]:
    if period is None:
        return set()
    rows = conn.execute(f"SELECT a.id FROM assets a WHERE {_FILTER}", bounds(period))
    return {row["id"] for row in rows} & ids.keys()


def _ids_in(conn: sqlite3.Connection, period: Period, only: Period | None, limit: int) -> list[int]:
    rows = conn.execute(
        f"""SELECT a.id FROM assets a WHERE {_FILTER} AND {_FILTER} AND a.status = 'done'
            ORDER BY a.taken_at DESC LIMIT ?""",
        (*bounds(period), *bounds(only), limit),
    )
    return [row["id"] for row in rows]
