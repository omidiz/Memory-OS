"""Merge rankings whose scores cannot be compared (keyword match and image similarity)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

K = 60  # the usual constant of Reciprocal Rank Fusion


def fuse(rankings: Iterable[tuple[Iterable[int], Mapping[int, float] | float]]) -> dict[int, float]:
    """Reciprocal Rank Fusion. Each ranking is (ids best first, weight), the weight one number or one per id."""
    scores: dict[int, float] = {}
    for ids, weight in rankings:
        for rank, id_ in enumerate(ids, 1):
            w = weight if isinstance(weight, (int, float)) else weight[id_]
            scores[id_] = scores.get(id_, 0.0) + w / (K + rank)
    return scores
