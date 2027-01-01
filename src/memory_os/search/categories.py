"""A few categories for browsing. They are worked out from the vectors when asked for, so nothing is stored but the
person's corrections, and better rules apply at once to everything."""

from __future__ import annotations

import sqlite3
from functools import cached_property
from typing import TYPE_CHECKING

import numpy as np

from memory_os.text_fa import tokens

if TYPE_CHECKING:
    from memory_os.models.base import ImageEmbedder
    from memory_os.search.vectors import VectorIndex

BY_LOOKS = ("people", "nature", "food", "chat")
CATEGORIES = (*BY_LOOKS, "receipt")
# What an image is closest to. The nameless groups are there to catch everything else.
_PROMPTS = {
    "people": ["a photo of a person", "a photo of people", "a portrait of a woman", "a portrait of a man",
               "a group of people posing", "children playing"],
    "nature": ["a photo of a landscape", "a photo of mountains", "a photo of a forest", "a photo of the sea",
               "a photo of flowers", "a photo of a sunset over a lake"],
    "food": ["a photo of food", "a photo of a meal on a plate", "a photo of a dessert", "a photo of a drink in a glass"],
    "chat": ["a screenshot of a chat conversation", "a screenshot of a messenger app with message bubbles"],
    "-receipts": ["a payment receipt", "a screenshot of a bank transfer receipt", "a photo of a shop receipt", "an invoice"],
    "-animals": ["a photo of an animal", "a photo of a dog", "a photo of a bird"],
    "-vehicles": ["a photo of a car", "a photo of a train", "a photo of an airplane", "a photo of a boat"],
    "-buildings": ["a photo of a building", "a photo of a city street", "a photo of a room interior", "a statue"],
    "-things": ["a photo of an object", "a photo of a machine", "a photo of a toy", "a sign", "a drawing"],
    "-text": ["a scanned document", "a page of text", "a screenshot of an article", "a photo of a book page"],
    "-screens": ["a screenshot of computer code", "a screenshot of settings", "a screenshot of a website"],
}  # fmt: skip
MARGIN = 0.015  # cosine by which the closest group must lead
# To the image model a receipt is any piece of paper or any form, but receipts say what they are.
_RECEIPT = tokens(
    "رسید پرداخت مبلغ پیگیری تراکنش واریز کارت پذیرنده فاکتور receipt total paid invoice amount"
)
RECEIPT_WORDS = 3


class Categories:
    def __init__(self, embedder: ImageEmbedder):
        self.embedder = embedder

    @cached_property
    def _prompts(self) -> tuple[np.ndarray, np.ndarray]:
        vectors = np.stack(
            [self.embedder.embed_text(p) for prompts in _PROMPTS.values() for p in prompts]
        )
        return vectors, np.repeat(np.arange(len(_PROMPTS)), [len(p) for p in _PROMPTS.values()])

    def load(self) -> None:
        """Read the prompts now rather than at the first use, which takes some seconds."""
        _ = self._prompts

    def by_looks(self, images: np.ndarray) -> list[str | None]:
        """The category of each image vector."""
        if not len(images):
            return []
        prompts, group = self._prompts
        similarity = images @ prompts.T
        # The mean of the best two prompts of a group: one lucky prompt is not enough.
        best = np.stack(
            [
                np.sort(similarity[:, group == g], axis=1)[:, -2:].mean(1)
                for g in range(len(_PROMPTS))
            ],
            axis=1,
        )
        first = best.argmax(1)
        lead = np.diff(np.sort(best, axis=1)[:, -2:], axis=1)[:, 0]
        names = list(_PROMPTS)
        return [
            names[f] if x >= MARGIN and names[f] in BY_LOOKS else None
            for f, x in zip(first, lead, strict=True)
        ]

    def members(self, conn: sqlite3.Connection, looks: VectorIndex) -> dict[str, set[int]]:
        """Category -> assets, with the person's corrections applied."""
        result: dict[str, set[int]] = {name: set() for name in CATEGORIES}
        ids, vectors = looks.everything(conn)
        for asset, name in zip(ids.tolist(), self.by_looks(vectors), strict=True):
            if name:
                result[name].add(asset)
        result["receipt"] = _receipts(conn)
        for row in conn.execute("SELECT asset_id, category, member FROM corrections"):
            if row["category"] in result:
                (result[row["category"]].add if row["member"] else result[row["category"]].discard)(
                    row["asset_id"]
                )
        return result


def _receipts(conn: sqlite3.Connection) -> set[int]:
    match = " OR ".join(f'"{word}"' for word in _RECEIPT)
    rows = conn.execute(
        """SELECT p.asset_id, t.body FROM part_text t JOIN parts p ON p.id = t.rowid
           JOIN assets a ON a.id = p.asset_id WHERE part_text MATCH ? AND a.kind != 'page'""",
        (match,),
    )
    words = set(_RECEIPT)
    return {
        row["asset_id"]
        for row in rows
        if len(words.intersection(row["body"].split())) >= RECEIPT_WORDS
    }


def correct(conn: sqlite3.Connection, asset_id: int, category: str, member: bool) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO corrections (asset_id, category, member) VALUES (?, ?, ?)",
        (asset_id, category, member),
    )
