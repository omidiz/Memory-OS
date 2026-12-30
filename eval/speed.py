"""Time and memory of each step on an idle machine: uv run --group eval python eval/speed.py --threads 2"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time

import numpy as np
import psutil
from PIL import Image

from memory_os.models.e5 import E5Embedder
from memory_os.models.ocr import KetabOcr
from memory_os.models.siglip import SiglipEmbedder
from retrieval import DATA
from screens import OUT

QUERIES = ["گربه روی مبل", "رسید پرداخت", "غروب آفتاب کنار دریا", "نمودار فروش", "چند نفر در پارک"]


def timed(make, work, items) -> str:
    base = psutil.Process().memory_info().rss
    model = make()
    start = time.perf_counter()
    work(model, items[0])
    first = time.perf_counter() - start
    times = []
    for item in items:
        start = time.perf_counter()
        work(model, item)
        times.append(1000 * (time.perf_counter() - start))
    memory = (psutil.Process().memory_info().rss - base) / 1e6
    return (
        f"p50 {np.percentile(times, 50):6.0f} ms  p95 {np.percentile(times, 95):6.0f} ms  "
        f"first {first:4.1f} s  memory {memory:5.0f} MB"
    )


def photos():
    return [Image.open(p).convert("RGB") for p in sorted((DATA / "images").glob("*.jpg"))[:12]]


def screens():
    return [Image.open(p).convert("RGB") for p in sorted(OUT.glob("*.png"))[:12]]


def steps(n: int) -> dict:
    def image(precision):
        return lambda: timed(
            lambda: SiglipEmbedder(vision=precision, threads=n),
            lambda m, x: m.embed_images([x]),
            photos(),
        )

    def query(precision):
        return lambda: timed(
            lambda: SiglipEmbedder(text=precision, threads=n, centre=0),
            lambda m, x: m.embed_text(x),
            QUERIES * 3,
        )

    def ocr(images):
        return lambda: timed(lambda: KetabOcr(n), lambda m, x: m.read(x), images())

    def vectors():
        matrix = np.random.default_rng(0).standard_normal((100_000, 768), np.float32)
        return timed(lambda: None, lambda _, q: np.argsort(-(matrix @ q))[:200], list(matrix[:20]))

    def text(precision):
        passage = (
            "پیام عصبی در محل سیناپس از یک نورون به نورون دیگر منتقل می‌شود. " * 10
        )  # one part of a document
        return lambda: timed(
            lambda: E5Embedder(precision=precision, threads=n),
            lambda m, x: m.embed_passages([x]),
            [passage] * 20,
        )

    return {
        "text vector, q4f16": text("q4f16"),
        "text vector, int8": text("int8"),
        "text vector, fp32": text("fp32"),
        "image vector, q4": image("q4"),
        "image vector, fp32": image("fp32"),
        "query vector, q4f16": query("q4f16"),
        "query vector, q4": query("q4"),
        "query vector, fp32": query("fp32"),
        "OCR, photo": ocr(photos),
        "OCR, screenshot 900x420": ocr(screens),
        "OCR, screenshot 1920x1080": ocr(lambda: [x.resize((1920, 1080)) for x in screens()[:6]]),
        "search in 100,000 vectors": vectors,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--only")
    args = parser.parse_args()
    if args.only:
        print(steps(args.threads)[args.only]())
        return
    print(f"{args.threads} threads")
    for name in steps(args.threads):  # each in a fresh process, for honest memory
        command = [sys.executable, __file__, "--threads", str(args.threads), "--only", name]
        result = subprocess.run(command, stdout=subprocess.PIPE, text=True, check=True)
        print(f"{name:28} {result.stdout.strip()}", flush=True)


if __name__ == "__main__":
    main()
