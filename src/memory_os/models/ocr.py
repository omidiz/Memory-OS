"""Persian + English OCR for screenshots, built from the Ketab OCR parts (Apache-2.0).

Ketab OCR's own entry points target book pages: ``KetabOCR.read`` takes each row of the image as one line,
which glues together the columns, buttons and chat bubbles of a screenshot. Here the line finder's boxes are read
one by one instead, at a resolution high enough for interface text. These parts are not a public API, which is why
the package version is pinned exactly.
"""

from __future__ import annotations

from functools import cached_property

import numpy as np
from ketab_ocr import KetabOCR
from ketab_ocr.book.lines.detect import line_crop
from ketab_ocr.book.models.english import EnglishReader, looks_english
from ketab_ocr.book.models.text_lines import DBSettings, TextLineDetector
from PIL import Image

from memory_os.models.hub import fetch

REPO, REVISION = "iw4p/ketab-ocr", "0ba393d07de65852f465f76abdf794e17837456a"  # v1.8.1
READER = "v10"
FILES = {
    "reader": f"models/{READER}.onnx",
    "finder": "book/lines.onnx",
    "english": "book/english.onnx",
}

DETECT_LONG_SIDE = 1600  # PaddleOCR's default of 960 misses small text on a full-HD screenshot
MAX_SIDE = 4000  # larger photos are scaled down first
MIN_CONFIDENCE = 0.6  # textures read as letters score low


def _file(name: str) -> str:
    return fetch(REPO, name, REVISION)


class KetabOcr:
    engine_id = f"ketab-{READER}"

    def __init__(self, threads: int | None = None):
        self.threads = threads

    @cached_property
    def _reader(self) -> KetabOCR:
        return KetabOCR(_file(FILES["reader"]), threads=self.threads)

    @cached_property
    def _finder(self) -> TextLineDetector:
        settings = DBSettings(long_side=DETECT_LONG_SIDE)
        return TextLineDetector(_file(FILES["finder"]), settings, threads=self.threads)

    @cached_property
    def _english(self) -> EnglishReader:
        return EnglishReader(_file(FILES["english"]), threads=self.threads)

    def download(self) -> None:
        for name in FILES.values():
            _file(name)

    def read(self, image: Image.Image) -> str:
        if max(image.size) > MAX_SIDE:
            image = image.copy()
            image.thumbnail((MAX_SIDE, MAX_SIDE))
        gray = np.asarray(image.convert("L"))
        boxes = sorted(
            self._finder.detect(gray), key=lambda b: (b[1], -b[2])
        )  # top to bottom, right to left
        if not boxes:
            return ""
        crops = [line_crop(gray, box) for box in boxes]
        lines = []
        for crop, line in zip(crops, self._reader.recognize(crops, split=False), strict=True):
            text, confidence = line.text, line.confidence
            if looks_english(line.visual):
                english, english_confidence = self._english.read(crop)
                if english and english_confidence > confidence:
                    text, confidence = english, english_confidence
            if text and confidence >= MIN_CONFIDENCE:
                lines.append(text)
        return "\n".join(lines)
