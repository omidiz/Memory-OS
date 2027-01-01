"""One library of photos, screenshots and notes: does each kind of question still find its own kind of file?

    uv run --group eval python eval/end_to_end.py        # makes the photos and screenshots
    uv run --group eval python eval/text_retrieval.py    # makes the vectors of the notes
    uv run --group eval python eval/mixed.py

The notes are passages of Persian Wikipedia from MIRACL, and some short everyday ones. The nearest note is always something, so they are what could
push photos out of the results.
"""

from __future__ import annotations

import argparse
import atexit
import os
import shutil
from pathlib import Path

import numpy as np

from end_to_end import FRAME, LIBRARY, SCREEN_QUERIES
from memory_os.config import Paths
from memory_os.db import transaction
from memory_os.engine import Engine
from memory_os.models.e5 import E5Embedder
from memory_os.models.ocr import KetabOcr
from memory_os.models.siglip import SiglipEmbedder
from memory_os.models.whisper import WhisperEngine
from memory_os.search import service
from memory_os.text_fa import tokens
from notes import HELD_OUT, TUNING
from retrieval import load as load_photos
from text_retrieval import DATA as NOTES
from text_retrieval import load as load_notes

NOTE = "یادداشتی که درباره {} بود"
SETTINGS = {
    "no meaning": ((0.0, 0.0), (1.0, 0.0)),
    "equal": ((0.0, 1.0), (1.0, 1.0)),
    "strict": ((0.86, 0.0), (0.90, 3.0)),
}


def remember(function, key):
    """The rankings do not depend on the weights, so many settings can be tried quickly."""
    known = {}

    def call(*args):
        k = key(*args)
        if k not in known:
            known[k] = function(*args)
        return known[k]

    return call


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--questions", type=int, default=200)
    parser.add_argument("--extra", type=int, default=1000)
    parser.add_argument("--precision", default="q4f16")
    parser.add_argument("--similarities", action="store_true")
    args = parser.parse_args()

    home = LIBRARY.parent / f"mixed-{args.precision}-{os.getpid()}"
    atexit.register(shutil.rmtree, home, ignore_errors=True)
    home.mkdir()
    shutil.copy2(LIBRARY / "home" / "index.db", home)
    text_model = E5Embedder(precision=args.precision, threads=2)
    engine = Engine(
        Paths(home), SiglipEmbedder(threads=2), KetabOcr(2), text_model, WhisperEngine()
    )
    conn = engine.connect()
    passages, questions = load_notes(args.questions, args.extra)
    everyday = [*TUNING, *HELD_OUT]
    passages |= {text: text for text, _ in everyday}
    vectors = np.load(NOTES / f"{text_model.model_id}-{args.questions}-{args.extra}.npy")
    vectors = np.concatenate([vectors, text_model.embed_passages([text for text, _ in everyday])])
    note = {}
    with transaction(conn):
        for (key, text), vector in zip(passages.items(), vectors, strict=True):
            asset = conn.execute(
                """INSERT INTO assets (sha256, kind, status, taken_at, date_source)
                   VALUES (?, 'document', 'done', '2026-01-01T00:00:00', 'mtime')""",
                (key,),
            ).lastrowid
            part = conn.execute(
                "INSERT INTO parts (asset_id, text) VALUES (?, ?)", (asset, text)
            ).lastrowid
            conn.execute(
                "INSERT INTO part_text (rowid, body) VALUES (?, ?)", (part, " ".join(tokens(text)))
            )
            conn.execute(
                "INSERT INTO part_vectors (part_id, model_id, vector) VALUES (?, ?, ?)",
                (part, text_model.model_id, vector.tobytes()),
            )
            note[key] = asset

    ids = {
        Path(r["path"]).name: r["asset_id"]
        for r in conn.execute("SELECT path, asset_id FROM locations")
    }
    keys, captions = load_photos(150, "fa")
    first_caption = {i: caption for caption, i in reversed(captions)}
    sets = {
        "photos": [(FRAME.format(c), {ids[f"{keys[i]}.jpg"]}) for i, c in first_caption.items()],
        "photos, plain": [(c, {ids[f"{keys[i]}.jpg"]}) for i, c in first_caption.items()],
        "screenshots": [(q, {ids[f"{name}-18px.png"]}) for name, q in SCREEN_QUERIES.items()],
        "notes": [(q, {note[text]}) for text, q in TUNING],
        "notes, said": [(NOTE.format(q), {note[text]}) for text, q in TUNING],
        "held out": [(q, {note[text]}) for text, q in HELD_OUT],
        "held out, said": [(NOTE.format(q), {note[text]}) for text, q in HELD_OUT],
        "articles": [(q, {note[k] for k in right}) for q, right in questions],
    }
    engine.embedder.embed_text = remember(engine.embedder.embed_text, str)
    engine.text_embedder.embed_query = remember(engine.text_embedder.embed_query, str)
    for index in (engine.looks, engine.meanings):
        index.nearest = remember(
            index.nearest, lambda conn, vector, allowed, limit: vector.tobytes()
        )
    service._by_words = remember(service._by_words, lambda conn, words, only: tuple(words))
    service.ids_in = remember(service.ids_in, lambda conn, only: only)
    service.parts_in = remember(service.parts_in, lambda conn, only: only)

    def measure(name, meaning):
        service.MEANING_WEIGHT = meaning
        line = []
        for queries in sets.values():
            ranks = []
            for query, right in queries:
                hits = service.search(conn, engine, query, limit=100).hits
                ranks.append(
                    next((r for r, hit in enumerate(hits, 1) if hit.asset_id in right), np.inf)
                )
            r = np.array(ranks)
            line.append(" ".join(f"{(r <= k).mean():4.0%}" for k in (1, 3, 10)))
        print(f"{name:18} " + " | ".join(line), flush=True)

    print("Found within the first 1, 3 and 10:", ", ".join(sets))
    measure("now", service.MEANING_WEIGHT)
    for name, setting in SETTINGS.items():
        measure(name, dict.fromkeys(("image", "document"), setting))
    if args.similarities:
        for kind, queries in sets.items():
            descriptions = [service.parse(q, service.date.today()).description for q, _ in queries]
            for name, index, embed in (
                ("text", engine.meanings, engine.text_embedder.embed_query),
                ("looks", engine.looks, engine.embedder.embed_text),
            ):
                best = [max(index.nearest(conn, embed(d), None, 0).values()) for d in descriptions]
                print(
                    f"  most similar {name:5} for {kind:15} 5/25/50/75/95%:",
                    np.percentile(best, [5, 25, 50, 75, 95]).round(3),
                )


if __name__ == "__main__":
    main()
