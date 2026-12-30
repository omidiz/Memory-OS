"""Hybrid search. Three rankings are merged: words in the text, what the text means, and what an image looks like."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

import numpy as np

from memory_os.query_dates import Period
from memory_os.search.fusion import fuse
from memory_os.search.query import MIN_PREFIX, Query, matches, parse

if TYPE_CHECKING:
    from memory_os.engine import Engine

CANDIDATES = 200  # per ranking
PARTS_PER_ASSET = (
    5  # a long document has many parts, and must not push the others out of the ranking
)
# Text with all the query's words outranks anything that merely seems right, but one shared word means little: the
# weight falls with the cube of the share of words found (docs/benchmarks.md has the comparison).
TEXT_WEIGHT = 3.0
# The nearest text is always something, even when nothing in the library is about the query. Its weight therefore
# grows from 0 to MEANING_WEIGHT between these similarities.
MEANING_WEIGHT = 3.0
MEANING_RANGE = (0.86, 0.90)
PERIOD_BOOST = (
    1.5  # dates of copied files are unreliable, so a date in the query lifts results but hides none
)


@dataclass(frozen=True)
class Filter:
    """Chosen by the person, so it hides everything else. A period written in the query is just a preference."""

    period: Period | None = None
    kind: str | None = None  # "image" or "document"

    SQL = "a.taken_at >= ? AND a.taken_at < ? AND a.kind LIKE ?"

    @property
    def values(self) -> tuple[str, str, str]:
        return (*bounds(self.period), self.kind or "%")


@dataclass(frozen=True)
class Hit:
    asset_id: int
    score: float
    in_period: bool
    part_id: int | None = None  # the text that fits best
    by_text: bool = False
    matched: tuple[str, ...] = ()  # query keywords found in that text


@dataclass(frozen=True)
class Results:
    query: Query
    hits: list[Hit]


def search(
    conn: sqlite3.Connection,
    engine: Engine,
    text: str,
    *,
    today: date | None = None,
    only: Filter = Filter(),  # noqa: B008 - immutable
    limit: int = 60,
) -> Results:
    query = parse(text, today or date.today())
    if not query.description:  # only a time: everything from then, newest first
        ids = recent(conn, only, limit, query.period)
        return Results(query, [Hit(i, 0.0, True) for i in ids])

    parts = parts_in(conn, only)
    words = _by_words(conn, query.keywords, only)
    word_parts = _best_parts(words, parts)
    coverage = {
        asset: TEXT_WEIGHT * (len(words[part]) / len(query.keywords)) ** 3
        for asset, part in word_parts.items()
    }
    meanings = engine.meanings.nearest(
        conn,
        engine.text_embedder.embed_query(query.description),
        parts,
        CANDIDATES * PARTS_PER_ASSET,
    )
    meaning_parts = _best_parts(meanings, parts)
    low, high = MEANING_RANGE
    confidence = {
        asset: MEANING_WEIGHT * min(1.0, max(0.0, (meanings[part] - low) / (high - low)))
        for asset, part in meaning_parts.items()
    }
    looks = engine.looks.nearest(
        conn, engine.embedder.embed_text(query.description), ids_in(conn, only), CANDIDATES
    )

    scores = fuse([(word_parts, coverage), (meaning_parts, confidence), (looks, 1.0)])
    dated = scores.keys() & ids_in(conn, Filter(query.period)) if query.period else set()
    for asset in dated:
        scores[asset] *= PERIOD_BOOST
    best = sorted((item for item in scores.items() if item[1] > 0), key=lambda item: -item[1])[
        :limit
    ]
    hits = []
    for asset, score in best:
        part = word_parts.get(asset)
        if part is None and confidence.get(asset):
            part = meaning_parts[asset]
        hits.append(
            Hit(asset, score, asset in dated, part, asset in word_parts, tuple(words.get(part, ())))
        )
    return Results(query, hits)


def similar_to(
    conn: sqlite3.Connection, engine: Engine, asset_id: int, limit: int = 60
) -> list[int]:
    """Images that look alike, or documents about the same things."""
    kind = conn.execute("SELECT kind FROM assets WHERE id = ?", (asset_id,)).fetchone()["kind"]
    only = Filter(kind=kind)
    if kind == "image":
        rows = conn.execute(
            "SELECT vector FROM embeddings WHERE asset_id = ? AND model_id = ?",
            (asset_id, engine.looks.model_id),
        ).fetchall()
        allowed = ids_in(conn, only) - {asset_id}
    else:
        rows = conn.execute(
            """SELECT v.vector FROM part_vectors v JOIN parts p ON p.id = v.part_id
               WHERE p.asset_id = ? AND v.model_id = ?""",
            (asset_id, engine.meanings.model_id),
        ).fetchall()
        allowed = {part: asset for part, asset in parts_in(conn, only).items() if asset != asset_id}
    if not rows:
        return []
    vector = np.mean([np.frombuffer(row["vector"], np.float32) for row in rows], axis=0)
    if kind == "image":
        return list(engine.looks.nearest(conn, vector, allowed, limit))
    return list(
        _best_parts(
            engine.meanings.nearest(conn, vector, allowed, limit * PARTS_PER_ASSET), allowed
        )
    )[:limit]


def _by_words(conn: sqlite3.Connection, keywords: list[str], only: Filter) -> dict[int, list[str]]:
    """Parts containing any keyword -> the keywords they contain, most keywords first."""
    if not keywords:
        return {}
    match = " OR ".join(f'"{k}"*' if len(k) >= MIN_PREFIX else f'"{k}"' for k in keywords)
    rows = conn.execute(
        f"""SELECT t.rowid AS id, t.body FROM part_text t JOIN parts p ON p.id = t.rowid
            JOIN assets a ON a.id = p.asset_id
            WHERE part_text MATCH ? AND {Filter.SQL} ORDER BY bm25(part_text) LIMIT ?""",
        (match, *only.values, CANDIDATES * PARTS_PER_ASSET),
    ).fetchall()
    found = {}
    for row in rows:
        words = set(row["body"].split())
        found[row["id"]] = [k for k in keywords if any(matches(w, k) for w in words)]
    return dict(sorted(found.items(), key=lambda item: -len(item[1])))


def _best_parts(ranked: Iterable[int], asset_of: Mapping[int, int]) -> dict[int, int]:
    """Asset -> its best part, in the order of the parts."""
    best: dict[int, int] = {}
    for part in ranked:
        best.setdefault(asset_of[part], part)
    return dict(list(best.items())[:CANDIDATES])


def bounds(period: Period | None) -> tuple[str, str]:
    """``taken_at`` is ISO text, so dates compare as strings; "T~" sorts after every time of that day."""
    return (period.start.isoformat(), f"{period.end.isoformat()}T~") if period else ("", "~")


def ids_in(conn: sqlite3.Connection, only: Filter) -> set[int]:
    rows = conn.execute(
        f"SELECT a.id FROM assets a WHERE {Filter.SQL} AND a.status = 'done'", only.values
    )
    return {row["id"] for row in rows}


def parts_in(conn: sqlite3.Connection, only: Filter) -> dict[int, int]:
    """Part -> asset."""
    rows = conn.execute(
        f"SELECT p.id, p.asset_id FROM parts p JOIN assets a ON a.id = p.asset_id WHERE {Filter.SQL}",
        only.values,
    )
    return {row["id"]: row["asset_id"] for row in rows}


def recent(
    conn: sqlite3.Connection, only: Filter, limit: int, period: Period | None = None
) -> list[int]:
    """Newest first."""
    rows = conn.execute(
        f"""SELECT a.id FROM assets a WHERE {Filter.SQL} AND a.taken_at >= ? AND a.taken_at < ? AND a.status = 'done'
            ORDER BY a.taken_at DESC LIMIT ?""",
        (*only.values, *bounds(period), limit),
    )
    return [row["id"] for row in rows]
