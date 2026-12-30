"""Cut text into parts short enough for one subject each, at paragraph or sentence ends."""

from __future__ import annotations

import re

SIZE = 700  # characters
_SENTENCE = re.compile(r"(?<=[.!?؟؛:])\s+")


def split(text: str) -> list[str]:
    chunks, current = [], ""
    for piece in _pieces(text):
        if current and len(current) + len(piece) + 1 > SIZE:
            chunks.append(current)
            current = ""
        current = f"{current}\n{piece}" if current else piece
    return [*chunks, current] if current else chunks


def _pieces(text: str) -> list[str]:
    """Lines, or sentences of long lines, or words of long sentences: none longer than SIZE."""
    pieces = []
    for line in filter(None, (line.strip() for line in text.splitlines())):
        if len(line) <= SIZE:
            pieces.append(line)
            continue
        current = ""
        for sentence in _SENTENCE.split(line):
            for word in [sentence] if len(sentence) <= SIZE else sentence.split():
                word = word[:SIZE]
                if current and len(current) + len(word) + 1 > SIZE:
                    pieces.append(current)
                    current = ""
                current = f"{current} {word}" if current else word
        pieces.append(current)
    return pieces
