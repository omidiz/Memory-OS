"""Persian question -> passage retrieval on MIRACL (Apache-2.0; passages from Persian Wikipedia).

    uv run --group eval python eval/text_retrieval.py --models small:q4f16

Each question is searched among every passage that people judged for any of the questions, right or wrong, plus
random ones. Judged wrong passages are on the same topic, which makes them hard to tell apart.
"""

from __future__ import annotations

import argparse
import gzip
import json
import resource
import sqlite3
import time
from pathlib import Path

import numpy as np
from huggingface_hub import hf_hub_download

from memory_os.models.e5 import E5Embedder
from memory_os.search.fusion import fuse
from memory_os.search.query import _STOP, MIN_PREFIX, matches
from memory_os.text_fa import tokens

DATA = Path(__file__).parent / "data" / "miracl"


def load(questions: int, extra: int) -> tuple[dict[str, str], list[tuple[str, set[str]]]]:
    """Passages by id, and (question, ids of the right passages)."""
    cache = DATA / f"{questions}-{extra}.json"
    if not cache.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        name = "miracl-v1.0-fa/{}/{}.miracl-v1.0-fa-dev.tsv"
        topics, judged = (
            hf_hub_download("miracl/miracl", name.format(kind, kind), repo_type="dataset")
            for kind in ("topics", "qrels")
        )
        rng = np.random.default_rng(0)
        rows = [line.split("\t") for line in Path(topics).read_text(encoding="utf-8").splitlines()]
        chosen = {rows[i][0]: rows[i][1] for i in rng.permutation(len(rows))[:questions]}
        right: dict[str, list[str]] = {q: [] for q in chosen}
        wanted = set()
        for line in Path(judged).read_text(encoding="utf-8").splitlines():
            q, _, passage, relevant = line.split()
            if q in chosen:
                wanted.add(passage)
                if relevant == "1":
                    right[q].append(passage)
        passages = {}
        for part in range(5):
            path = hf_hub_download(
                "miracl/miracl-corpus",
                f"miracl-corpus-v1.0-fa/docs-{part}.jsonl.gz",
                repo_type="dataset",
            )
            with gzip.open(path, "rt", encoding="utf-8") as file:
                for i, line in enumerate(file):
                    pick = i % (2_200_000 // extra) == 0
                    if pick or json.loads(line)["docid"] in wanted:
                        d = json.loads(line)
                        passages[d["docid"]] = f"{d['title']}\n{d['text']}"
        pairs = [(text, right[q]) for q, text in chosen.items() if right[q]]
        cache.write_text(json.dumps([passages, pairs], ensure_ascii=False), encoding="utf-8")
    passages, pairs = json.loads(cache.read_text(encoding="utf-8"))
    return passages, [(q, set(ids)) for q, ids in pairs]


def keyword_rankings(
    passages: list[str], questions: list[str]
) -> list[tuple[list[int], dict[int, float]]]:
    """The app's keyword search: BM25 order, then most words first, with the share of words found."""
    db = sqlite3.connect(":memory:")
    db.execute("CREATE VIRTUAL TABLE t USING fts5 (body)")
    bodies = [tokens(p) for p in passages]
    db.executemany("INSERT INTO t (rowid, body) VALUES (?, ?)", enumerate(map(" ".join, bodies)))
    result = []
    for question in questions:
        words = [w for w in dict.fromkeys(tokens(question)) if w not in _STOP]
        match = " OR ".join(f'"{w}"*' if len(w) >= MIN_PREFIX else f'"{w}"' for w in words)
        sql = "SELECT rowid FROM t WHERE t MATCH ? ORDER BY bm25(t) LIMIT 200"
        found = [r[0] for r in db.execute(sql, (match,))] if words else []
        share = {
            i: sum(any(matches(b, w) for b in bodies[i]) for w in words) / len(words) for i in found
        }
        result.append((found, share))
    return result


def report(name: str, rankings: list[list[int]], right: list[set[int]], extra: str = "") -> None:
    ranks = np.array(
        [
            next((r for r, i in enumerate(ids, 1) if i in ok), np.inf)
            for ids, ok in zip(rankings, right, strict=True)
        ]
    )
    scores = "  ".join(f"R@{k} {(ranks <= k).mean():6.1%}" for k in (1, 5, 10))
    print(f"{name:34} {scores}  MRR {(1 / ranks).mean():.3f}  {extra}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", nargs="*", default=["small:q4f16"], help="variant:precision")
    parser.add_argument("--questions", type=int, default=200)
    parser.add_argument("--extra", type=int, default=1000)
    parser.add_argument("--threads", type=int, default=2)
    args = parser.parse_args()
    passages, pairs = load(args.questions, args.extra)
    index = {id_: i for i, id_ in enumerate(passages)}
    texts, questions = list(passages.values()), [q for q, _ in pairs]
    right = [{index[i] for i in ids if i in index} for _, ids in pairs]
    print(
        f"{len(questions)} questions, {len(texts)} passages, median {int(np.median([len(t) for t in texts]))} characters"
    )
    keywords = keyword_rankings(texts, questions)
    by_words = [sorted(found, key=lambda i, s=share: -s[i]) for found, share in keywords]
    report("keywords, BM25", [found for found, _ in keywords], right)
    report("keywords, most words first (app)", by_words, right)
    for spec in args.models:
        model = E5Embedder(*spec.split(":"), threads=args.threads)
        cache = DATA / f"{model.model_id}-{args.questions}-{args.extra}.npy"
        speed = ""
        if not cache.exists():
            model.embed_query("گرم کردن")
            start = time.perf_counter()
            np.save(cache, model.embed_passages(texts))
            speed = f"{1000 * (time.perf_counter() - start) / len(texts):.0f} ms per passage, "
        matrix, times, near = np.load(cache), [], []
        for question in questions:
            start = time.perf_counter()
            vector = model.embed_query(question)
            times.append(1000 * (time.perf_counter() - start))
            near.append(np.argsort(-(matrix @ vector))[:200].tolist())
        speed += f"{np.median(times):.0f} ms per question, {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024} MB peak"
        report(f"{model.model_id}", near, right, speed)
        for power, weight in ((3, 3.0), (3, 1.0), (1, 1.0)):
            mixed = []
            for ids, order, (_, share) in zip(near, by_words, keywords, strict=True):
                scores = fuse(
                    [(order, {i: weight * s**power for i, s in share.items()}), (ids, 1.0)]
                )
                mixed.append(sorted(scores, key=lambda i, s=scores: -s[i]))
            report(f"  + words, {weight:g} x share^{power}", mixed, right)
        plain = fuse  # equal weights, BM25 order: the textbook hybrid
        report(
            "  + BM25, equal weights",
            [
                sorted(s := plain([(k, 1.0), (n, 1.0)]), key=lambda i, s=s: -s[i])
                for (k, _), n in zip(keywords, near, strict=True)
            ],
            right,
        )


if __name__ == "__main__":
    main()
