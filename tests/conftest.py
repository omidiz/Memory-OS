"""Light stand-ins for the models, so the tests need no download."""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from memory_os.config import Paths
from memory_os.engine import Engine

COLOURS = {"قرمز": (220, 20, 20), "سبز": (20, 200, 20), "آبی": (20, 20, 220)}


class FakeEmbedder:
    """The "meaning" of a picture is its average colour."""

    def __init__(self, model_id: str = "fake-1"):
        self.model_id = model_id
        self.embedded = 0

    def download(self):
        pass

    def embed_images(self, images):
        self.embedded += len(images)
        return np.stack(
            [_unit(np.asarray(i.convert("RGB"), np.float32).mean((0, 1))) for i in images]
        )

    def embed_text(self, text):
        for name, colour in COLOURS.items():
            if name in text:
                return _unit(np.array(colour, np.float32))
        return _unit(np.ones(3, np.float32))


class FakeOcr:
    """Reads the text a test registered for an image of a certain size."""

    engine_id = "fake"

    def __init__(self):
        self.texts: dict[tuple[int, int], str] = {}

    def download(self):
        pass

    def read(self, image):
        return self.texts.get(image.size, "")


class FakeTextEmbedder:
    """The "meaning" of a text is the topics it mentions, under any of their names."""

    TOPICS = (("گربه", "پیشی", "cat"), ("خودرو", "ماشین", "car"), ("بیمه", "insurance"))

    def __init__(self, model_id: str = "fake-text-1"):
        self.model_id = model_id
        self.embedded = 0

    def download(self):
        pass

    def embed_passages(self, texts):
        self.embedded += len(texts)
        return np.stack([self._vector(t) for t in texts])

    def embed_query(self, text):
        return self._vector(text) * np.array([1, 1, 1, 0], np.float32)  # no topic: like nothing

    def _vector(self, text):
        topics = [float(any(name in text for name in names)) for names in self.TOPICS]
        return _unit(np.array([*topics, 0.0 if any(topics) else 1.0], np.float32))


def _unit(v):
    return (v / np.linalg.norm(v)).astype(np.float32)


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    return Engine(Paths(tmp_path / "home"), FakeEmbedder(), FakeOcr(), FakeTextEmbedder())


@pytest.fixture
def pictures(tmp_path: Path) -> Path:
    folder = tmp_path / "pictures"
    folder.mkdir()
    return folder


@pytest.fixture
def draw(engine: Engine):
    """draw(path, colour, text): every picture gets its own size, which is how FakeOcr knows it."""

    def make(path: Path, colour: str = "قرمز", text: str = "", **save) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        size = (64 + int(hashlib.sha256(path.name.encode()).hexdigest()[:3], 16) % 900, 40)
        Image.new("RGB", size, COLOURS[colour]).save(path, **save)
        engine.ocr.texts[size] = text
        return path

    return make
