"""Persian text -> image retrieval on Crossmodal-3600 (images and captions: CC BY 4.0).

    uv run --group eval python eval/retrieval.py --models base-224:fp32:q4 --images 3600

Every Persian caption is a query; its own image is the only correct answer.
"""

from __future__ import annotations

import argparse
import json
import resource
import tarfile
import time
import urllib.request
import zipfile
from datetime import date
from pathlib import Path

import numpy as np
from PIL import Image

from memory_os.models.siglip import SiglipEmbedder
from memory_os.search.query import parse

DATA = Path(__file__).parent / "data" / "xm3600"
CAPTIONS = "https://google.github.io/crossmodal-3600/web-data/captions.zip"
IMAGES = "https://open-images-dataset.s3.amazonaws.com/crossmodal-3600/images.tgz"


def fetch() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    if not (DATA / "captions.jsonl").exists():
        archive, _ = urllib.request.urlretrieve(CAPTIONS)
        zipfile.ZipFile(archive).extract("captions.jsonl", DATA)
    if not (DATA / "images").exists():
        archive, _ = urllib.request.urlretrieve(IMAGES)
        with tarfile.open(archive) as tar:
            tar.extractall(DATA / "images", filter="data")


def load(limit: int, lang: str) -> tuple[list[str], list[tuple[str, int]]]:
    """Image keys (a fixed random sample) and (caption, image index) pairs."""
    rows = [json.loads(line) for line in (DATA / "captions.jsonl").open(encoding="utf-8")]
    order = np.random.default_rng(0).permutation(len(rows))[:limit]
    rows = [rows[i] for i in order]
    return [r["image/key"] for r in rows], [
        (caption, i) for i, r in enumerate(rows) for caption in r[lang]["caption"]
    ]


def image_vectors(model: SiglipEmbedder, keys: list[str]) -> tuple[np.ndarray, float]:
    """Vectors are cached per image so an interrupted run continues; also returns ms per image."""
    cache = DATA / "vectors" / model.model_id
    cache.mkdir(parents=True, exist_ok=True)
    spent, count = 0.0, 0
    for key in keys:
        path = cache / f"{key}.npy"
        if path.exists():
            continue
        with Image.open(DATA / "images" / f"{key}.jpg") as image:
            image.load()
            start = time.perf_counter()
            vector = model.embed_images([image])[0]
        if count:  # the first call includes loading the model
            spent += time.perf_counter() - start
        count += 1
        np.save(path, vector)
    ms = 1000 * spent / (count - 1) if count > 1 else float("nan")
    return np.stack([np.load(cache / f"{key}.npy") for key in keys]), ms


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--models", nargs="+", default=["base-224:fp32:fp32"], help="variant:vision:text"
    )
    parser.add_argument("--images", type=int, default=3600)
    parser.add_argument("--langs", nargs="+", default=["fa"])
    parser.add_argument("--threads", type=int)
    parser.add_argument("--max-queries", type=int, default=2000)
    parser.add_argument(
        "--centre", type=float, default=0.0, help="0 measures the model alone; the app uses 0.5"
    )
    parser.add_argument(
        "--frame",
        choices=["raw", "parsed"],
        help="wrap each Persian caption in an everyday request, and search with it as it is or after our query parsing",
    )
    args = parser.parse_args()
    fetch()
    for spec in args.models:
        model = SiglipEmbedder(*spec.split(":"), threads=args.threads, centre=args.centre)
        keys, _ = load(args.images, "fa")
        vectors, image_ms = image_vectors(model, keys)
        for lang in args.langs:
            _, pairs = load(args.images, lang)
            pick = np.random.default_rng(1).permutation(len(pairs))[: args.max_queries]
            model.embed_text("warm up")
            ranks, times = [], []
            for caption, target in (pairs[i] for i in pick):
                if args.frame:
                    caption = (
                        f"اون عکسی که چند ماه پیش ذخیره کرده بودم و دربارهٔ {caption} بود رو پیدا کن"
                    )
                if args.frame == "parsed":
                    caption = parse(caption, date.today()).description
                start = time.perf_counter()
                query = model.embed_text(caption)
                times.append(1000 * (time.perf_counter() - start))
                scores = vectors @ query
                ranks.append(int((scores > scores[target]).sum()) + 1)
            r = np.array(ranks)
            print(
                json.dumps(
                    {
                        "model": spec,
                        "lang": lang,
                        "frame": args.frame,
                        "centre": args.centre,
                        "images": len(keys),
                        "queries": len(r),
                        **{f"R@{k}": round(100 * float((r <= k).mean()), 1) for k in (1, 5, 10)},
                        "MRR": round(float((1 / r).mean()), 3),
                        "image_ms": round(image_ms, 1),
                        "text_ms_p50": round(float(np.percentile(times, 50)), 1),
                        "text_ms_p95": round(float(np.percentile(times, 95)), 1),
                        "dim": int(vectors.shape[1]),
                        "peak_rss_mb": round(
                            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
                        ),
                    }
                ),
                flush=True,
            )


if __name__ == "__main__":
    main()
