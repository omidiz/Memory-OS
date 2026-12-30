"""SigLIP 2 (Apache-2.0) image and text encoders on ONNX Runtime, CPU only."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image
from tokenizers import CompiledTokenizer, Tokenizer

from memory_os.models.hub import fetch

MAX_TOKENS = 64  # the text encoder was trained with exactly this many
PAD, EOS = 0, 1


@dataclass(frozen=True)
class Variant:
    repo: str
    revision: str  # pinned, so everyone runs the files that were benchmarked
    size: int


VARIANTS = {
    "base-224": Variant(
        "onnx-community/siglip2-base-patch16-224-ONNX",
        "dedd1e35000301332db9d8d769b3c0f9d5af72ad",
        224,
    ),
    "large-256": Variant(
        "onnx-community/siglip2-large-patch16-256-ONNX",
        "c03fb63ddd5fe363212cbd08110f92a35250db6a",
        256,
    ),
    "so400m-224": Variant(
        "onnx-community/siglip2-so400m-patch14-224-ONNX",
        "550df64f1b9c56b2d1d4b82447e64a5fe2d7312b",
        224,
    ),
}
DEFAULT_VARIANT = "base-224"

# A Persian query is close to every picture with Persian writing on it, whatever the writing says, so screenshots
# crowd out photos. Subtracting half of what all queries of a language have in common removes that pull. These
# phrases stand for "any query"; their exact words matter little (docs/benchmarks.md).
CENTRE = 0.5
_TYPICAL = {
    "fa": """یک گربه|سگ در پارک|غذای خوشمزه روی میز|کوه و جنگل|ساحل دریا|خیابان شلوغ شهر|ماشین|ساختمان قدیمی
        |چند نفر دور هم|کودک در حال بازی|گل و گیاه|آسمان آبی|کتاب و دفتر|نمودار و جدول|صفحهٔ گوشی|پیام و گفتگو
        |رسید و فاکتور|نقشه|لباس|ورزش|اتاق و مبل|غروب آفتاب|حیوان وحشی|کامپیوتر""",
    "en": """a cat|a dog in the park|tasty food on a table|mountains and forest|the beach|a busy city street|a car
        |an old building|a group of people|a child playing|flowers and plants|blue sky|books and notes
        |a chart and a table|a phone screen|messages and chat|a receipt and an invoice|a map|clothes|sport
        |a room with a sofa|sunset|a wild animal|a computer""",
}
_PERSIAN = re.compile("[\u0600-\u06ff]")


CENTRES = Path(__file__).with_name("centres.npz")


def common_name(variant: Variant, precision: str, language: str) -> str:
    """Changes with anything the vector depends on, so a stale one is never used."""
    key = "|".join((variant.repo, variant.revision, precision, _TYPICAL[language]))
    return f"{language}-{hashlib.sha256(key.encode()).hexdigest()[:16]}"


class SiglipEmbedder:
    """Each encoder loads on first use: searching never loads the image encoder."""

    def __init__(
        self,
        variant: str = DEFAULT_VARIANT,
        vision: str = "q4",
        text: str = "q4f16",
        threads: int | None = None,
        centre: float = CENTRE,
    ):
        """``vision`` and ``text``: the precision of each encoder ("fp32", "q4", ...).

        The defaults keep the quality of fp32; the ready-made "int8" files do not (docs/benchmarks.md)."""
        self.variant = VARIANTS[variant]
        self.precision = {"vision": vision, "text": text}
        self.threads = threads
        self.centre = centre
        self._common: dict[str, np.ndarray] = {}
        # Only the image encoder decides what is stored, so the text encoder can change without re-indexing.
        self.model_id = f"siglip2-{variant}-{vision}"

    def _path(self, name: str) -> str:
        return fetch(self.variant.repo, name, self.variant.revision)

    def _file(self, part: str) -> str:
        precision = self.precision[part]
        return f"onnx/{part}_model{'' if precision == 'fp32' else f'_{precision}'}.onnx"

    def _session(self, part: str) -> ort.InferenceSession:
        options = ort.SessionOptions()
        options.log_severity_level = 3
        # Idle threads sleep instead of spinning: other programs, and the OCR models, need the CPU too.
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        if self.threads:
            options.intra_op_num_threads = self.threads
        return ort.InferenceSession(
            self._path(self._file(part)), options, providers=["CPUExecutionProvider"]
        )

    @cached_property
    def _vision(self) -> ort.InferenceSession:
        return self._session("vision")

    @cached_property
    def _text(self) -> ort.InferenceSession:
        return self._session("text")

    @cached_property
    def _tokenizer(self) -> CompiledTokenizer:
        return Tokenizer.from_file(self._path("tokenizer.json")).compile()

    def download(self) -> None:
        for name in ("tokenizer.json", self._file("vision"), self._file("text")):
            self._path(name)

    def _pixels(self, image: Image.Image) -> np.ndarray:
        side = self.variant.size
        rgb = image.convert("RGB").resize((side, side), Image.Resampling.BILINEAR)
        return (np.asarray(rgb, np.float32) / 127.5 - 1.0).transpose(2, 0, 1)

    def embed_images(self, images: Sequence[Image.Image]) -> np.ndarray:
        pixels = np.stack([self._pixels(image) for image in images])
        return _unit(self._vision.run(["pooler_output"], {"pixel_values": pixels})[0])

    def embed_text(self, text: str) -> np.ndarray:
        vector = self._encode([text])[0]
        if not self.centre:
            return vector
        language = "fa" if _PERSIAN.search(text) else "en"
        if language not in self._common:
            self._common[language] = self._load_common(language)
        return _unit(vector - self.centre * self._common[language])

    def _load_common(self, language: str) -> np.ndarray:
        """Computing it takes seconds, so the default model's is shipped (see eval/centres.py)."""
        name = common_name(self.variant, self.precision["text"], language)
        with np.load(CENTRES) as shipped:
            if name in shipped:
                return shipped[name]
        return self.compute_common(language)

    def compute_common(self, language: str) -> np.ndarray:
        return self._encode([phrase.strip() for phrase in _TYPICAL[language].split("|")]).mean(0)

    def _encode(self, texts: Sequence[str]) -> np.ndarray:
        # The model was trained on lower-cased text; tokenizer.json does not do it by itself.
        ids = [_fixed_length(self._tokenizer.encode(text.lower()).ids) for text in texts]
        return _unit(self._text.run(["pooler_output"], {"input_ids": np.array(ids, np.int64)})[0])


def _fixed_length(ids: list[int]) -> list[int]:
    """Exactly MAX_TOKENS ids: padded, or cut with the end marker kept."""
    if len(ids) > MAX_TOKENS:
        return [*ids[: MAX_TOKENS - 1], EOS]
    return ids + [PAD] * (MAX_TOKENS - len(ids))


def _unit(x: np.ndarray) -> np.ndarray:
    return (x / np.linalg.norm(x, axis=-1, keepdims=True)).astype(np.float32)
