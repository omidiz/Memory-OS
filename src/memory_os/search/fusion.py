"""Merge rankings whose scores cannot be compared (keyword match, similarity of text, similarity of images)."""

from __future__ import annotations

from collections.abc import Mapping

K = 5  # small libraries: the first few results of a ranking matter most


def by_rank(weights: Mapping[int, float]) -> dict[int, float]:
    """Reciprocal Rank Fusion: ids, best first, with a weight each -> scores that can be added or compared."""
    return {id_: weight / (K + rank) for rank, (id_, weight) in enumerate(weights.items(), 1)}
