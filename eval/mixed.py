"""One library of photos, screenshots and notes: does each kind of question still find its own kind of file?

    uv run --group eval python eval/end_to_end.py        # makes the photos and screenshots
    uv run --group eval python eval/text_retrieval.py    # makes the vectors of the notes
    uv run --group eval python eval/mixed.py

The notes are passages of Persian Wikipedia from MIRACL. The nearest note is always something, so they are what could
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
from memory_os.search import service
from memory_os.text_fa import tokens
from retrieval import load as load_photos
from text_retrieval import DATA as NOTES
from text_retrieval import load as load_notes


class Remembered:
    """An embedder that keeps the vectors of queries, so that many settings can be tried."""

    def __init__(self, model):
        self.model, self.model_id, self.known = model, model.model_id, {}

    def _get(self, method, text):
        if text not in self.known:
            self.known[text] = method(text)
        return self.known[text]

    def embed_text(self, text):
        return self._get(self.model.embed_text, text)

    def embed_query(self, text):
        return self._get(self.model.embed_query, text)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--questions", type=int, default=200)
    parser.add_argument("--extra", type=int, default=1000)
    parser.add_argument("--precision", default="q4f16")
    parser.add_argument(
        "--try", dest="settings", nargs="*", default=[], help="low:high:weight of the meaning"
    )
    args = parser.parse_args()

    home = LIBRARY.parent / f"mixed-{args.precision}-{os.getpid()}"
    atexit.register(shutil.rmtree, home, ignore_errors=True)
    home.mkdir()
    shutil.copy2(LIBRARY / "home" / "index.db", home)
    text_model = E5Embedder(precision=args.precision, threads=2)
    engine = Engine(
        Paths(home), Remembered(SiglipEmbedder(threads=2)), KetabOcr(2), Remembered(text_model)
    )
    conn = engine.connect()
    passages, questions = load_notes(args.questions, args.extra)
    vectors = np.load(NOTES / f"{text_model.model_id}-{args.questions}-{args.extra}.npy")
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
        texts = conn.execute(
            """SELECT id, text FROM parts WHERE NOT EXISTS
               (SELECT 1 FROM part_vectors WHERE part_id = parts.id AND model_id = ?)""",
            (text_model.model_id,),
        ).fetchall()
        for row, vector in zip(
            texts, text_model.embed_passages([r["text"] for r in texts]), strict=True
        ):
            conn.execute(
                "INSERT INTO part_vectors (part_id, model_id, vector) VALUES (?, ?, ?)",
                (row["id"], text_model.model_id, vector.tobytes()),
            )

    ids = {
        Path(r["path"]).name: r["asset_id"]
        for r in conn.execute("SELECT path, asset_id FROM locations")
    }
    keys, captions = load_photos(150, "fa")
    first_caption = {i: caption for caption, i in reversed(captions)}
    sets = {
        "photos": [(FRAME.format(c), {ids[f"{keys[i]}.jpg"]}) for i, c in first_caption.items()],
        "screenshots": [(q, {ids[f"{name}-18px.png"]}) for name, q in SCREEN_QUERIES.items()],
        "notes": [(q, {note[k] for k in right}) for q, right in questions],
    }
    low, high = service.MEANING_RANGE
    settings = [f"{low}:{high}:{service.MEANING_WEIGHT}", *args.settings]
    for i, setting in enumerate(settings):
        low, high, weight = map(float, setting.split(":"))
        service.MEANING_RANGE, service.MEANING_WEIGHT = (low, high), weight
        line = []
        for kind, queries in sets.items():
            ranks = []
            for query, right in queries:
                hits = service.search(conn, engine, query, limit=100).hits
                ranks.append(
                    next((r for r, hit in enumerate(hits, 1) if hit.asset_id in right), np.inf)
                )
            r = np.array(ranks)
            line.append(
                f"{kind} R@1 {(r <= 1).mean():.0%} R@5 {(r <= 5).mean():.0%} R@10 {(r <= 10).mean():.0%}"
            )
        print(f"{'now ' if i == 0 else ''}{setting:16}  " + " | ".join(line), flush=True)
        if i == 0:
            for kind, queries in sets.items():
                best = []
                for query, _ in queries:
                    vector = engine.text_embedder.embed_query(
                        service.parse(query, service.date.today()).description
                    )
                    best.append(float((vectors @ vector).max()))
                print(
                    f"  most similar note, {kind}: percentiles 5/50/95 {np.percentile(best, [5, 50, 95]).round(3)}"
                )


if __name__ == "__main__":
    main()
