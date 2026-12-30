"""Nearly identical images: the same picture resized, compressed again or slightly cropped.

A fingerprint of the coarse shapes finds candidates quickly, but two receipts from one app have almost the same shapes.
So the image model must agree too, and so must the text, to the last digit.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Sequence
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image

if TYPE_CHECKING:
    from memory_os.search.vectors import VectorIndex

MAX_BITS = 14  # of 64 may differ
MIN_COSINE = 0.92
MIN_SAME_WORDS = 0.7
MIN_LIKENESS = 0.5
FEW_WORDS = 4  # fewer are often letters that OCR sees in leaves and fences
BLOCK = 1024

_N = 32
_DCT = np.cos(np.pi / _N * (np.arange(_N) + 0.5) * np.arange(8)[:, None])


def fingerprint(image: Image.Image) -> int:
    """pHash: the signs of the 64 lowest frequencies. Signed, as SQLite has no unsigned integers."""
    grey = np.asarray(image.convert("L").resize((_N, _N), Image.Resampling.BOX), np.float64)
    low = (_DCT @ grey @ _DCT.T).ravel()
    bits = low > np.median(low[1:])
    return int.from_bytes(np.packbits(bits).tobytes(), "big", signed=True)


def close_pairs(prints: np.ndarray, max_bits: int = MAX_BITS) -> np.ndarray:
    """Pairs of positions (i < j) in an int64 array whose fingerprints differ in few bits."""
    found = [np.empty((0, 2), np.int64)]
    for start in range(0, len(prints), BLOCK):
        block = prints[start : start + BLOCK]
        i, j = np.nonzero(np.bitwise_count(block[:, None] ^ prints[None, start:]) <= max_bits)
        keep = i < j
        found.append(np.stack([i[keep] + start, j[keep] + start], axis=1))
    return np.concatenate(found)


def same_text(a: Sequence[str], b: Sequence[str]) -> bool:
    """Folded words of two images. OCR reads a small copy a little differently, but digits must all agree."""
    if max(len(a), len(b)) < FEW_WORDS:
        return True
    x, y = Counter(a), Counter(b)
    if (x & y).total() < MIN_SAME_WORDS * (x | y).total():
        return False
    only_x, only_y = " ".join(sorted((x - y).elements())), " ".join(sorted((y - x).elements()))
    if any(c.isdigit() for c in only_x + only_y):
        return False
    # Misread words have a counterpart that looks much like them; one more message in a chat has none.
    return SequenceMatcher(None, only_x, only_y).ratio() >= MIN_LIKENESS


def groups(conn: sqlite3.Connection, looks: VectorIndex) -> list[list[int]]:
    """Groups of nearly identical images, the largest picture of each first. Everyone in a group matches that one."""
    rows = {
        row["id"]: row
        for row in conn.execute(
            """SELECT a.id, a.fingerprint, a.width * a.height AS pixels, coalesce(t.body, '') AS words
               FROM assets a LEFT JOIN parts p ON p.asset_id = a.id LEFT JOIN part_text t ON t.rowid = p.id
               WHERE a.kind = 'image' AND a.status = 'done' AND a.fingerprint IS NOT NULL"""
        )
    }
    owners, matrix = looks.everything(conn)
    at = {id_: i for i, id_ in enumerate(owners.tolist()) if id_ in rows}
    ids = sorted(at, key=lambda id_: (-rows[id_]["pixels"], id_))
    pairs = close_pairs(np.array([rows[id_]["fingerprint"] for id_ in ids], np.int64))
    if not len(pairs):
        return []
    place = np.array([at[id_] for id_ in ids])
    cosine = np.einsum("ij,ij->i", matrix[place[pairs[:, 0]]], matrix[place[pairs[:, 1]]])
    leader: dict[int, int] = {}
    found: dict[int, list[int]] = {}
    for first, second in pairs[
        cosine >= MIN_COSINE
    ].tolist():  # in order, so the largest picture leads
        a, b = ids[first], ids[second]
        if a in leader or b in leader:
            continue
        if same_text(rows[a]["words"].split(), rows[b]["words"].split()):
            leader[b] = a
            found.setdefault(a, [a]).append(b)
    return sorted(found.values(), key=lambda group: (-len(group), group[0]))
