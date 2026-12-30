"""Which copies are recognised, and what is wrongly taken for a copy?

    uv run --group eval python eval/retrieval.py     # makes the vectors of 3600 photos
    uv run --group eval python eval/duplicates.py different     # or photos, or screens

Copies: photos and screenshots after resizing, compression, cropping and brightening. Not copies: every pair of the 3600
different photos, and receipts and chats from one app that differ in an amount or in one message.
"""

from __future__ import annotations

import argparse
import html
import io
import os
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations

import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright

from memory_os.models.ocr import KetabOcr
from memory_os.models.siglip import SiglipEmbedder
from memory_os.search import duplicates
from memory_os.search.duplicates import close_pairs, fingerprint, same_text
from memory_os.text_fa import tokens
from retrieval import DATA


def jpeg(image, quality):
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "JPEG", quality=quality)
    return Image.open(buffer).convert("RGB")


def crop(image, share):
    w, h = image.size
    return image.crop((int(w * share), int(h * share), int(w * (1 - share)), int(h * (1 - share))))


COPIES = {
    "half size": lambda i: i.resize((i.width // 2, i.height // 2), Image.Resampling.LANCZOS),
    "JPEG 40": lambda i: jpeg(i, 40),
    "messenger": lambda i: jpeg(i.resize((int(i.width * 0.7), int(i.height * 0.7))), 60),
    "brighter": lambda i: i.point(lambda v: min(255, int(v * 1.15))),
    "cropped 2%": lambda i: crop(i, 0.02),
    "cropped 5%": lambda i: crop(i, 0.05),
}


def screens() -> list[Image.Image]:
    """Eight receipts and eight states of a chat, all from the same app."""
    pages = []
    for i in range(8):
        fields = {
            "مبلغ": f"{150 + 7 * i}٬۰۰۰ تومان", "شمارهٔ پیگیری": f"90123{4567 + 911 * i}",
            "تاریخ": f"1404/08/{10 + i}", "پذیرنده": "فروشگاه رفاه",
        }  # fmt: skip
        rows = "".join(
            f"<p style='display:flex;justify-content:space-between'><span>{k}</span><b>{v}</b></p>"
            for k, v in fields.items()
        )
        pages.append(f"<h2>رسید پرداخت</h2>{rows}")
    chat = "سلام خوبی|ممنون تو چطوری|فردا میای|آره حتما|ساعت چند|ده صبح خوبه|پس می‌بینمت|عالیه فعلا|خداحافظ".split(
        "|"
    )
    for i in range(8):
        shown = chat[: i + 2]
        pages.append(
            "".join(
                f"<p style='background:#fff;padding:8px;border-radius:9px'>{html.escape(t)}</p>"
                for t in shown
            )
        )
    images = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
        page = browser.new_page(viewport={"width": 420, "height": 640}, device_scale_factor=2)
        for body in pages:
            page.set_content(
                f"<html dir=rtl><body style=\"background:#eef;padding:16px;font:18px 'Vazirmatn'\">{body}</body></html>"
            )
            images.append(Image.open(io.BytesIO(page.screenshot())).convert("RGB"))
        browser.close()
    return images


def different_photos(paths) -> None:

    def load(path):
        with Image.open(path) as image:
            return fingerprint(image)

    with ThreadPoolExecutor(3) as pool:
        prints = np.array(list(pool.map(load, paths)), np.int64)
    folder = DATA / "vectors" / "siglip2-base-224-q4"
    vectors = np.stack([np.load(folder / f"{p.stem}.npy") for p in paths])
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    pairs = close_pairs(prints, 20)
    bits = np.bitwise_count(prints[pairs[:, 0]] ^ prints[pairs[:, 1]])
    cosine = (vectors[pairs[:, 0]] * vectors[pairs[:, 1]]).sum(1)
    print(
        f"{len(paths)} different photos, {len(paths) * (len(paths) - 1) // 2} pairs. Taken for copies:"
    )
    for max_bits in (12, 14, 16, 20):
        print(
            f"  up to {max_bits:2} bits:",
            "  ".join(
                f"cosine {c}: {((bits <= max_bits) & (cosine >= c)).sum()}"
                for c in (0, 0.88, 0.92, 0.95)
            ),
        )
    for k in np.argsort(-cosine)[:6]:
        print(
            f"    {paths[pairs[k, 0]].stem} {paths[pairs[k, 1]].stem} {bits[k]} bits, cosine {cosine[k]:.3f}"
        )


def copies_of(kind, images) -> None:
    model, ocr = SiglipEmbedder(threads=1), KetabOcr(1)
    prints_o, vectors_o = [fingerprint(i) for i in images], model.embed_images(images)
    texts_o = [tokens(ocr.read(i)) for i in images]
    for name, change in COPIES.items():
        copies = [change(i) for i in images]
        b = np.array(
            [
                int(np.bitwise_count(np.int64(fingerprint(c)) ^ np.int64(p)))
                for c, p in zip(copies, prints_o, strict=True)
            ]
        )
        c = (model.embed_images(copies) * vectors_o).sum(1)
        t = np.array(
            [same_text(tokens(ocr.read(i)), text) for i, text in zip(copies, texts_o, strict=True)]
        )
        ok = (b <= duplicates.MAX_BITS) & (c >= duplicates.MIN_COSINE) & t
        print(
            f"  {kind:8}{name:11} {ok.mean():4.0%}  bits {np.percentile(b, [50, 90]).round()}  cosine {np.percentile(c, 10):.3f}  text {t.mean():.0%}"
        )
    if kind == "screens":
        close = [
            (i, j)
            for i, j in combinations(range(len(images)), 2)
            if np.bitwise_count(np.int64(prints_o[i]) ^ np.int64(prints_o[j]))
            <= duplicates.MAX_BITS
        ]
        alike = [(i, j) for i, j in close if vectors_o[i] @ vectors_o[j] >= duplicates.MIN_COSINE]
        wrong = [(i, j) for i, j in alike if same_text(texts_o[i], texts_o[j])]
        print(
            f"  different screens of one app: {len(close)} pairs with close fingerprints, {len(alike)} that also look alike, {len(wrong)} with the same text {wrong}"
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("part", choices=["different", "photos", "screens"])
    part = parser.parse_args().part
    paths = sorted((DATA / "images").glob("*.jpg"))
    if part == "different":
        different_photos(paths)
    elif part == "photos":
        copies_of("photos", [Image.open(p).convert("RGB") for p in paths[:: len(paths) // 20][:20]])
    else:
        copies_of("screens", screens())


if __name__ == "__main__":
    main()
