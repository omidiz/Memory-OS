"""Hybrid search. Three rankings are merged: words in the text, what the text means, and what an image or a scene
of a video looks like."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from typing import TYPE_CHECKING

import jdatetime
import numpy as np

from memory_os.query_dates import Period, jalali_months
from memory_os.search.fusion import by_rank
from memory_os.search.query import MIN_PREFIX, Query, matches, parse
from memory_os.text_fa import tokens

if TYPE_CHECKING:
    from memory_os.engine import Engine

CANDIDATES = 200  # per ranking
PARTS_PER_ASSET = (
    5  # a long document has many parts, and must not push the others out of the ranking
)
# Text with all the query's words outranks anything that merely seems right, but one shared word means little: the
# weight falls with the cube of the share of words found (docs/benchmarks.md has the comparison).
TEXT_WEIGHT = 3.0
# What a text means and what an image looks like are two answers to the same question, so an asset gets the better of
# the two, not the sum. The nearest text is always something, even when nothing in the library is about the query:
# (similarity, weight) points, with straight lines between them. An image weighs 1, so in doubt the two kinds alternate.
# The text inside an image needs a little more similarity, or stray words on screenshots get in among the photos.
MEANING_WEIGHT = {
    "document": ((0.82, 0.7), (0.85, 0.98), (0.90, 2.0)),
    "image": ((0.83, 0.0), (0.85, 0.98), (0.90, 2.0)),
}
for _kind in ("video", "audio", "page"):
    MEANING_WEIGHT[_kind] = MEANING_WEIGHT["document"]
KIND_BOOST = (
    2.0  # "the photo that ..." or "the note about ..." in the query; a preference, like the period
)
PAGE_SHARE = 0.8  # a page was only visited, a file was kept; not if the request asks for a page
PERIOD_BOOST = (
    1.5  # dates of copied files are unreliable, so a date in the query lifts results but hides none
)


@dataclass(frozen=True)
class Filter:
    """Chosen by the person, so it hides everything else. A period written in the query is just a preference."""

    period: Period | None = None
    kind: str | None = None  # "image", "document", "video", "audio" or "page"
    assets: frozenset[int] | None = None
    pages: bool = True  # whether pages from a browser may be among the results

    SQL = (
        "a.taken_at >= ? AND a.taken_at < ? AND a.kind LIKE ? AND (? OR a.kind != 'page')"
        " AND (? IS NULL OR a.id IN (SELECT value FROM json_each(?)))"
    )

    @property
    def values(self) -> tuple[str | int | None, ...]:
        assets = None if self.assets is None else json.dumps(sorted(self.assets))
        return (*bounds(self.period), self.kind or "%", self.pages, assets, assets or "[]")

    @property
    def files(self) -> Filter:
        """For looking around without a question, where thousands of pages would bury the files."""
        return replace(self, pages=self.pages and self.kind == "page")


@dataclass(frozen=True)
class Hit:
    asset_id: int
    score: float
    in_period: bool
    part_id: int | None = None  # the text that fits best
    by_text: bool = False
    matched: tuple[str, ...] = ()  # query keywords found in that text
    time: float | None = None  # seconds; the best moment of a video or sound file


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
        if query.kind:
            first = recent(conn, replace(only, kind=only.kind or query.kind), limit, query.period)
            ids = list(dict.fromkeys([*first, *ids]))[:limit]
        return Results(query, [Hit(i, 0.0, True) for i in ids])

    # Pages from a browser can outnumber the files by far, so they are ranked apart and cannot push a file down a ranking.
    meaning = engine.text_embedder.embed_query(query.description)
    texts = _rank_texts(conn, engine, query, meaning, replace(only, pages=False))
    if only.pages and only.kind in (None, "page"):
        texts |= _rank_texts(conn, engine, query, meaning, replace(only, kind="page"))
    look = engine.embedder.embed_text(query.description)
    looks, scene_of = _looks(conn, engine, look, only)
    alike = by_rank(dict.fromkeys(looks, 1.0))

    dated = ids_in(conn, Filter(query.period)) if query.period else set()
    preferred = ids_in(conn, Filter(kind=query.kind)) if query.kind else set()
    hits = []
    for asset in texts.keys() | alike.keys():
        text, by_look = texts.get(asset, _NO_TEXT), alike.get(asset, 0.0)
        score = text.by_words + max(text.by_meaning, by_look)
        score *= PERIOD_BOOST if asset in dated else 1
        score *= KIND_BOOST if asset in preferred else 1
        score *= PAGE_SHARE if text.is_page and query.kind != "page" else 1
        part = text.with_words
        if part is None and text.by_meaning > 0 and text.by_meaning >= by_look:
            part = text.with_meaning
        scene = scene_of.get(asset)
        if scene is not None and by_look > max(text.by_words, text.by_meaning):
            part = None  # a stray word that was said must not lead away from the scene
        elif part is not None:
            scene = None
        matched = text.matched if part is not None and part == text.with_words else ()
        hits.append(Hit(asset, score, asset in dated, part, bool(matched), matched, scene))
    hits = sorted(hits, key=lambda hit: (-hit.score, hit.asset_id))[:limit]
    return Results(query, [_with_time(conn, hit) for hit in hits])


@dataclass(frozen=True)
class _Text:
    """How well the text of an asset fits, by its words and by its meaning, and which parts of it do."""

    by_words: float = 0.0
    by_meaning: float = 0.0
    with_words: int | None = None
    with_meaning: int | None = None
    matched: tuple[str, ...] = ()
    is_page: bool = False


_NO_TEXT = _Text()


def _rank_texts(
    conn: sqlite3.Connection, engine: Engine, query: Query, meaning: np.ndarray, only: Filter
) -> dict[int, _Text]:
    parts = parts_in(conn, only)
    words = _by_words(conn, query.keywords, only)
    word_parts = _best_parts(words, parts)
    named = by_rank(
        {
            asset: TEXT_WEIGHT * (len(words[part]) / len(query.keywords)) ** 3
            for asset, part in word_parts.items()
        }
    )
    meanings = engine.meanings.nearest(conn, meaning, parts, CANDIDATES * PARTS_PER_ASSET)
    meaning_parts = _best_parts(meanings, parts)
    kinds = dict(map(tuple, conn.execute("SELECT id, kind FROM assets")))
    similar = by_rank(
        {a: _meaning_weight(meanings[p], kinds.get(a, "image")) for a, p in meaning_parts.items()}
    )
    return {
        asset: _Text(
            named.get(asset, 0.0),
            similar.get(asset, 0.0),
            word_parts.get(asset),
            meaning_parts.get(asset),
            tuple(words.get(word_parts.get(asset), ())),
            kinds.get(asset) == "page",
        )
        for asset in named.keys() | similar.keys()
    }


def _looks(
    conn: sqlite3.Connection,
    engine: Engine,
    vector: np.ndarray,
    only: Filter,
    limit: int = CANDIDATES,
) -> tuple[list[int], dict[int, float]]:
    """Images and videos, most similar first, and the time of the best scene of each video."""
    found = engine.looks.nearest(conn, vector, ids_in(conn, only), limit)
    scenes = {
        row["id"]: row
        for row in conn.execute(
            f"""SELECT s.id, s.asset_id, s.time FROM scenes s JOIN assets a ON a.id = s.asset_id
                WHERE {Filter.SQL} AND a.status = 'done'""",
            only.values,
        )
    }
    best = {}
    for scene, cosine in engine.scenes.nearest(
        conn, vector, scenes, limit * PARTS_PER_ASSET
    ).items():
        asset = scenes[scene]["asset_id"]
        if asset not in best:
            best[asset] = scenes[scene]["time"]
            found[asset] = cosine
    return sorted(found, key=lambda a: -found[a])[:limit], best


def _with_time(conn: sqlite3.Connection, hit: Hit) -> Hit:
    """The line with most of the keywords says when."""
    if hit.part_id is None:
        return hit
    row = conn.execute("SELECT text, times FROM parts WHERE id = ?", (hit.part_id,)).fetchone()
    if row is None or row["times"] is None:
        return hit
    times = json.loads(row["times"])
    lines = [tokens(line) for line in row["text"].splitlines()]
    found = [sum(any(matches(w, k) for w in line) for k in hit.matched) for line in lines]
    return replace(hit, time=times[found.index(max(found))])


def _meaning_weight(similarity: float, kind: str) -> float:
    return float(np.interp(similarity, *zip(*MEANING_WEIGHT[kind], strict=True)))


def similar_to(
    conn: sqlite3.Connection, engine: Engine, asset_id: int, limit: int = 60
) -> list[int]:
    """Images or videos that look alike, or documents, recordings or pages about the same things."""
    kind = conn.execute("SELECT kind FROM assets WHERE id = ?", (asset_id,)).fetchone()["kind"]
    only = Filter(kind=kind)
    source, model = {
        "image": ("SELECT vector FROM embeddings", engine.looks.model_id),
        "video": ("SELECT vector FROM scenes", engine.scenes.model_id),
    }.get(
        kind,
        (
            "SELECT v.vector, p.asset_id, v.model_id FROM part_vectors v JOIN parts p ON p.id = v.part_id",
            engine.meanings.model_id,
        ),
    )
    rows = conn.execute(
        f"{source} WHERE asset_id = ? AND model_id = ?", (asset_id, model)
    ).fetchall()
    if not rows:
        return []
    vector = np.mean([np.frombuffer(row["vector"], np.float32) for row in rows], axis=0)
    if kind in ("image", "video"):
        found, _ = _looks(conn, engine, vector, only, limit + 1)
    else:
        parts = parts_in(conn, only)
        found = _best_parts(
            engine.meanings.nearest(conn, vector, parts, (limit + 1) * PARTS_PER_ASSET), parts
        )
    return [asset for asset in found if asset != asset_id][:limit]


def _by_words(conn: sqlite3.Connection, keywords: list[str], only: Filter) -> dict[int, list[str]]:
    """Parts containing any keyword -> the keywords they contain, most keywords first."""
    if not keywords:
        return {}
    match = " OR ".join(f'"{k}"*' if len(k) >= MIN_PREFIX else f'"{k}"' for k in keywords)
    rows = conn.execute(
        f"""SELECT t.rowid AS id, t.body FROM part_text t JOIN parts p ON p.id = t.rowid
            JOIN assets a ON a.id = p.asset_id
            WHERE part_text MATCH ? AND {Filter.SQL} AND a.status = 'done' ORDER BY bm25(part_text) LIMIT ?""",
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
        f"""SELECT p.id, p.asset_id FROM parts p JOIN assets a ON a.id = p.asset_id
            WHERE {Filter.SQL} AND a.status = 'done'""",
        only.values,
    )
    return {row["id"]: row["asset_id"] for row in rows}


def recent(
    conn: sqlite3.Connection,
    only: Filter,
    limit: int,
    period: Period | None = None,
    offset: int = 0,
) -> list[int]:
    """Newest first. Pages only if they are asked for."""
    rows = conn.execute(
        f"""SELECT a.id FROM assets a WHERE {Filter.SQL} AND a.taken_at >= ? AND a.taken_at < ? AND a.status = 'done'
            ORDER BY a.taken_at DESC, a.id DESC LIMIT ? OFFSET ?""",
        (*only.files.values, *bounds(period), limit, offset),
    )
    return [row["id"] for row in rows]


def timeline(conn: sqlite3.Connection, only: Filter) -> list[dict]:
    """Months of the Persian calendar that have files, newest first."""
    months: dict[tuple[int, int], int] = {}
    rows = conn.execute(
        f"""SELECT substr(a.taken_at, 1, 10) AS day, count(*) AS n FROM assets a
            WHERE {Filter.SQL} AND a.status = 'done' GROUP BY day""",
        only.files.values,
    )
    for row in rows:
        day = jdatetime.date.fromgregorian(date=date.fromisoformat(row["day"]))
        months[day.year, day.month] = months.get((day.year, day.month), 0) + row["n"]
    result = []
    for (year, month), count in sorted(months.items(), reverse=True):
        period = jalali_months(year, month, month)
        result.append(
            {"year": year, "month": month, "start": period.start, "end": period.end, "count": count}
        )
    return result
