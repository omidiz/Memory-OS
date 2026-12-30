"""What the rest of the app needs from a model. Tests plug in light fakes."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

import numpy as np
from PIL import Image


class ImageEmbedder(Protocol):
    model_id: str  # stored with every vector; vectors of different models are never compared

    def download(self) -> None:
        """Fetch missing model files. After this everything works offline."""
        ...

    def embed_images(self, images: Sequence[Image.Image]) -> np.ndarray:
        """L2-normalised float32 array of shape (n, dim)."""
        ...

    def embed_text(self, text: str) -> np.ndarray:
        """L2-normalised float32 vector in the same space as the images."""
        ...


class OcrEngine(Protocol):
    engine_id: str

    def download(self) -> None:
        """Fetch missing model files. After this everything works offline."""
        ...

    def read(self, image: Image.Image) -> str:
        """All text in the image, one line of text per line; empty when there is none."""
        ...


class TextEmbedder(Protocol):
    model_id: str

    def download(self) -> None: ...

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray:
        """L2-normalised float32 array of shape (n, dim)."""
        ...

    def embed_query(self, text: str) -> np.ndarray:
        """L2-normalised float32 vector in the same space as the passages."""
        ...
