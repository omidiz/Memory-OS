"""Persian text out of PDFs: PDFium as it is, our rebuilt lines, and OCR of the rendered page.

    uv run --group eval python eval/pdf_text.py

Synthetic pages have known text. For articles of Persian Wikipedia (CC BY-SA) the reference is OCR, so
the numbers there compare the two ways to read the text layer, not the OCR.
"""

from __future__ import annotations

import io
import os
import time
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageFilter
from playwright.sync_api import sync_playwright

from memory_os.ingest import pdf_text
from memory_os.models.ocr import KetabOcr
from memory_os.text_fa import tokens
from screens import ARTICLES, FONTS

OUT = Path(__file__).parent / "data" / "pdf"
WIKIPEDIA = ["نورون", "پل_خواجو", "قرمه‌سبزی"]
MIXED = "نمونهٔ می‌خواهم و کتاب‌ها، تاریخ ۱۴۰۴/۰۸/۱۵ و مدل QC45 با قیمت ۲۵۰٬۰۰۰ تومان (تقریبی)."


def recall(want: str, got: str) -> float:
    a, b = Counter(tokens(want)), Counter(tokens(got))
    return (a & b).total() / a.total()


def make() -> dict[Path, list[str]]:
    OUT.mkdir(parents=True, exist_ok=True)
    pages = [[title, *paragraphs, MIXED] for title, paragraphs in ARTICLES]
    body = "".join(
        f"<div style='page-break-after:always'><h1>{p[0]}</h1>{''.join(f'<p>{x}</p>' for x in p[1:])}</div>"
        for p in pages
    )
    made = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
        page = browser.new_page()
        for font in FONTS:
            for size in (11, 16):
                page.set_content(
                    f"<html dir=rtl><body style=\"font:{size}px '{font}'\">{body}</body></html>"
                )
                path = OUT / f"{font.split()[0]}-{size}.pdf"
                page.pdf(path=path)
                made[path] = ["\n".join(p) for p in pages]
        browser.close()
    return made


def wikipedia() -> list[Path]:
    paths = []
    for title in WIKIPEDIA:
        path = OUT / f"wikipedia-{title}.pdf"
        if not path.exists():
            url = "https://fa.wikipedia.org/api/rest_v1/page/pdf/" + urllib.parse.quote(title)
            request = urllib.request.Request(url, headers={"User-Agent": "memory-os-eval"})
            try:
                path.write_bytes(urllib.request.urlopen(request, timeout=30).read())
            except OSError as error:
                print(f"skipped {title}: {error}")
                continue
        paths.append(path)
    return paths


def scan(page: pdfium.PdfPage) -> Image.Image:
    """The page as an office scanner would leave it: 200 dpi, slightly turned, soft, noisy, JPEG."""
    image = page.render(scale=200 / 72).to_pil().convert("L").rotate(0.4, fillcolor=255)
    noise = np.random.default_rng(0).normal(0, 8, (image.height, image.width))
    pixels = np.asarray(image.filter(ImageFilter.GaussianBlur(0.7)), np.float32) * 0.9 + 15 + noise
    buffer = io.BytesIO()
    Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8)).save(buffer, "JPEG", quality=60)
    return Image.open(buffer)


def main() -> None:
    ocr = KetabOcr(threads=2)
    scores: dict[str, list[float]] = {
        "PDFium": [],
        "rebuilt": [],
        "OCR of the page": [],
        "OCR of a scan": [],
    }
    by_gap = {gap: [] for gap in (0.35, 0.4, 0.45, 0.5, 0.55, 0.6)}
    chosen = pdf_text.WORD_SHARE
    for path, truth in make().items():
        document = pdfium.PdfDocument(path)
        for i, want in enumerate(truth):
            page = document[i]
            scores["PDFium"].append(recall(want, page.get_textpage().get_text_bounded()))
            scores["rebuilt"].append(recall(want, pdf_text.page_text(page)))
            for gap, values in by_gap.items():
                pdf_text.WORD_SHARE = gap
                values.append(recall(want, pdf_text.page_text(page)))
            pdf_text.WORD_SHARE = chosen
            if i == 0:
                scores["OCR of the page"].append(
                    recall(want, ocr.read(page.render(scale=2).to_pil()))
                )
                scores["OCR of a scan"].append(recall(want, ocr.read(scan(page))))
    print("Synthetic pages, words read correctly")
    for name, values in scores.items():
        print(f"  {name:18} mean {np.mean(values):6.1%}  worst {min(values):6.1%}  n={len(values)}")
    print(
        "  share of a space that ends a word:",
        "  ".join(f"{g}: {np.mean(v):.1%}" for g, v in by_gap.items()),
    )
    for path in wikipedia():
        document = pdfium.PdfDocument(path)
        page = document[min(1, len(document) - 1)]
        reference = ocr.read(page.render(scale=2).to_pil())
        start = time.perf_counter()
        ours = pdf_text.page_text(page)
        ms = 1000 * (time.perf_counter() - start)
        plain = page.get_textpage().get_text_bounded()
        print(
            f"  {path.stem}: agrees with OCR: PDFium {recall(plain, reference):.0%}, rebuilt {recall(ours, reference):.0%} ({ms:.0f} ms, {len(document)} pages)"
        )


if __name__ == "__main__":
    main()
