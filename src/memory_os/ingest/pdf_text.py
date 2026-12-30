"""The text layer of a PDF page, in reading order.

PDFium returns many Persian words with their letters reversed, and shuffles the parts of a line that mixes Persian with
numbers. The positions of the letters are right, though, so lines are rebuilt from those.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from statistics import median

import pypdfium2 as pdfium
import pypdfium2.raw as raw
from ketab_ocr.bidi import logical_from_visual

_RTL = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]")
# Gaps, in font sizes. How wide a space is depends on the font and on justification, so it is measured on each line;
# within words the gaps are clearly narrower.
TYPICAL_SPACE = 0.24
SPACES = (0.14, 1.0)
WORD_SHARE = 0.5  # of the line's typical space
COLUMN_GAP = 2.5


@dataclass(frozen=True)
class _Letter:
    char: str
    left: float
    right: float
    middle: float  # height of its centre
    size: float
    order: int  # place in the file


def page_text(page: pdfium.PdfPage) -> str:
    text_page = page.get_textpage()
    try:
        text = text_page.get_text_bounded().replace("\r\n", "\n")
        if not _RTL.search(text):
            return text  # PDFium is right about left-to-right text
        return "\n".join(_lines(_letters(text_page)))
    finally:
        text_page.close()


def _letters(text_page: pdfium.PdfTextPage) -> list[_Letter]:
    letters = []
    for i in range(text_page.count_chars()):
        code = raw.FPDFText_GetUnicode(text_page, i)
        if code <= 32 or raw.FPDFText_IsGenerated(text_page, i) == 1:
            continue  # spaces are often misplaced; they are found again from the gaps
        left, bottom, right, top = text_page.get_charbox(i, loose=True)
        size = raw.FPDFText_GetFontSize(text_page, i)
        if size <= 1:  # scaled by the page's matrix instead
            size = top - bottom
        if 0xD800 <= code <= 0xDFFF or not size:
            continue
        letters.append(_Letter(chr(code), left, right, (bottom + top) / 2, size, i))
    return letters


def _lines(letters: list[_Letter]) -> list[str]:
    rows: list[list[_Letter]] = []
    for letter in letters:  # neighbours in the file are nearly always on the same line
        for row in reversed(rows[-3:]):
            if abs(row[-1].middle - letter.middle) < 0.6 * max(row[-1].size, letter.size):
                row.append(letter)
                break
        else:
            rows.append([letter])
    return [logical_from_visual(visual) for row in rows for visual in _segments(row)]


def _segments(row: list[_Letter]) -> list[str]:
    """The row as printed, left to right, cut where a gap is wide enough to be between columns."""
    row = sorted(row, key=lambda x: ((x.left + x.right) / 2, x.order))
    gaps = [(b.left - a.right) / max(a.size, b.size) for a, b in zip(row, row[1:], strict=False)]
    spaces = [gap for gap in gaps if SPACES[0] < gap < SPACES[1]]
    word_gap = WORD_SHARE * (median(spaces) if len(spaces) >= 3 else TYPICAL_SPACE)
    segments, visual = [], row[0].char
    for gap, letter in zip(gaps, row[1:], strict=True):
        if gap > COLUMN_GAP:
            segments.append(visual)
            visual = ""
        elif gap > word_gap:
            visual += " "
        visual += letter.char
    return [*segments, visual][::-1]
