"""Read PDF, Word and plain text files. The files come from anywhere, so sizes are limited."""

from __future__ import annotations

import re
import threading
import zipfile
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

import pypdfium2 as pdfium
import pypdfium2.raw as raw
from PIL import Image

from memory_os.ingest.pdf_text import page_text
from memory_os.models.base import OcrEngine
from memory_os.text_fa import tokens

PLAIN = {".md", ".markdown", ".txt"}
EXTENSIONS = {".pdf", ".docx"} | PLAIN
MAX_PAGES = 2000
MAX_TEXT_BYTES = 20_000_000
OCR_SCALE = 2.0  # 144 dpi
THUMB_SCALE = 1.0

PDFIUM = threading.RLock()  # PDFium must never run on two threads at once
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class DocumentError(Exception):
    """Shown to the person as the reason a file could not be read."""


class Interrupted(Exception):
    pass


@dataclass
class Document:
    pages: list[tuple[int | None, str]] = field(default_factory=list)  # (page number, text)
    page_count: int | None = None
    cover: Image.Image | None = None
    note: str | None = None  # what was left out


def read(path: Path, ocr: OcrEngine, should_stop: Callable[[], bool] = lambda: False) -> Document:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _pdf(path, ocr, should_stop)
    text = _docx(path) if suffix == ".docx" else read_plain(path)
    return Document([(None, text)])


def read_plain(path: Path) -> str:
    if path.stat().st_size > MAX_TEXT_BYTES:
        raise DocumentError("The file is too large")
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1256", "replace")  # what Persian Windows programs used to write
    if "\0" in text:
        raise DocumentError("This is not a text file")
    return text


def _docx(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > 5 * MAX_TEXT_BYTES:
                raise DocumentError("The document is too large")
            with archive.open(info) as file:
                root = ElementTree.fromstring(file.read(info.file_size + 1))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as error:
        raise DocumentError(
            "This is not a readable Word document (or it has a password)"
        ) from error
    lines = []
    for paragraph in root.iter(f"{_WORD}p"):
        text = ""
        for node in paragraph.iter():
            if node.tag == f"{_WORD}t":
                text += node.text or ""
            elif node.tag in (f"{_WORD}tab", f"{_WORD}br"):
                text += " "
        lines.append(text)
    return "\n".join(lines)


def _pdf(path: Path, ocr: OcrEngine, should_stop: Callable[[], bool]) -> Document:
    with open_pdf(path) as pdf:
        with PDFIUM:
            count = len(pdf)
        read_count = min(count, MAX_PAGES)
        layers = []
        for i in range(read_count):
            if should_stop():
                raise Interrupted
            with PDFIUM, closing(pdf[i]) as page:
                layers.append((page_text(page), _has_picture(page)))
        trusted = _is_reliable(pdf, [text for text, _ in layers], ocr)
        document = Document(page_count=count, cover=render(pdf, 0, THUMB_SCALE) if count else None)
        for i, (text, has_picture) in enumerate(layers):
            if should_stop():
                raise Interrupted
            if not trusted or (has_picture and len(tokens(text)) < 5):
                text = ocr.read(render(pdf, i, OCR_SCALE))
            document.pages.append((i + 1, text))
        if count > read_count:
            document.note = f"Only the first {read_count} of {count} pages were read"
        return document


class open_pdf:  # noqa: N801 - reads as a function
    def __init__(self, path: Path):
        with PDFIUM:
            try:
                self.pdf = pdfium.PdfDocument(path)
            except pdfium.PdfiumError as error:
                locked = (
                    raw.FPDF_GetLastError() == raw.FPDF_ERR_PASSWORD
                    or "password" in str(error).lower()
                )
                raise DocumentError(
                    "The PDF has a password" if locked else "The PDF is damaged"
                ) from error

    def __enter__(self) -> pdfium.PdfDocument:
        return self.pdf

    def __exit__(self, *_) -> None:
        with PDFIUM:
            self.pdf.close()


def render(pdf: pdfium.PdfDocument, index: int, scale: float) -> Image.Image:
    with PDFIUM, closing(pdf[index]) as page:
        largest = 4000 / max(page.get_size())  # a poster would otherwise fill the memory
        return page.render(scale=min(scale, largest)).to_pil().convert("RGB")


def page_image(path: Path, number: int) -> Image.Image | None:
    """One page to look at, or None if there is no such page. Counted from 1."""
    with open_pdf(path) as pdf:
        with PDFIUM:
            count = len(pdf)
        return render(pdf, number - 1, OCR_SCALE) if 1 <= number <= count else None


def _has_picture(page: pdfium.PdfPage) -> bool:
    return (
        next(iter(page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=2)), None) is not None
    )


_LONG_WORD = re.compile(r"[^\W\d]{3,}")


def _is_reliable(pdf: pdfium.PdfDocument, texts: list[str], ocr: OcrEngine) -> bool:
    """Some PDFs show one text and store another. Compare the fullest early page with what OCR sees on it."""
    fullest = max(range(min(10, len(texts))), key=lambda i: len(texts[i]), default=None)
    if fullest is None:
        return True
    stored = Counter(_LONG_WORD.findall(" ".join(tokens(texts[fullest]))))
    if stored.total() < 10:
        return True
    seen = Counter(_LONG_WORD.findall(" ".join(tokens(ocr.read(render(pdf, fullest, OCR_SCALE))))))
    if seen.total() < 10:
        return True  # OCR is the one that failed
    return (stored & seen).total() >= 0.5 * min(stored.total(), seen.total())
