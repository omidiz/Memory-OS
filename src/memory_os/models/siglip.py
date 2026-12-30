"""SigLIP 2 (Apache-2.0) image and text encoders on ONNX Runtime, CPU only."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property

import numpy as np
import onnxruntime as ort
from huggingface_hub import hf_hub_download
from PIL import Image
from tokenizers import CompiledTokenizer, Tokenizer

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


class SiglipEmbedder:
    """Each encoder loads on first use: searching never loads the image encoder."""

    def __init__(
        self,
        variant: str = DEFAULT_VARIANT,
        vision: str = "q4",
        text: str = "q4f16",
        threads: int | None = None,
    ):
        """``vision`` and ``text``: the precision of each encoder ("fp32", "q4", ...).

        The defaults keep the quality of fp32; the ready-made "int8" files do not (docs/benchmarks.md)."""
        self.variant = VARIANTS[variant]
        self.precision = {"vision": vision, "text": text}
        self.threads = threads
        # Only the image encoder decides what is stored, so the text encoder can change without re-indexing.
        self.model_id = f"siglip2-{variant}-{vision}"

    def _path(self, name: str) -> str:
        return hf_hub_download(self.variant.repo, name, revision=self.variant.revision)

    def _session(self, part: str) -> ort.InferenceSession:
        precision = self.precision[part]
        suffix = "" if precision == "fp32" else f"_{precision}"
        options = ort.SessionOptions()
        options.log_severity_level = 3
        # Idle threads sleep instead of spinning: other programs, and the OCR models, need the CPU too.
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        if self.threads:
            options.intra_op_num_threads = self.threads
        return ort.InferenceSession(
            self._path(f"onnx/{part}_model{suffix}.onnx"),
            options,
            providers=["CPUExecutionProvider"],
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
        """Fetch every file now, so that later runs work offline."""
        _ = self._vision, self._text, self._tokenizer

    def _pixels(self, image: Image.Image) -> np.ndarray:
        side = self.variant.size
        rgb = image.convert("RGB").resize((side, side), Image.Resampling.BILINEAR)
        return (np.asarray(rgb, np.float32) / 127.5 - 1.0).transpose(2, 0, 1)

    def embed_images(self, images: Sequence[Image.Image]) -> np.ndarray:
        pixels = np.stack([self._pixels(image) for image in images])
        return _unit(self._vision.run(["pooler_output"], {"pixel_values": pixels})[0])

    def embed_text(self, text: str) -> np.ndarray:
        # The model was trained on lower-cased text; tokenizer.json does not do it by itself.
        ids = _fixed_length(self._tokenizer.encode(text.lower()).ids)
        return _unit(
            self._text.run(["pooler_output"], {"input_ids": np.array([ids], np.int64)})[0]
        )[0]


def _fixed_length(ids: list[int]) -> list[int]:
    """Exactly MAX_TOKENS ids: padded, or cut with the end marker kept."""
    if len(ids) > MAX_TOKENS:
        return [*ids[: MAX_TOKENS - 1], EOS]
    return ids + [PAD] * (MAX_TOKENS - len(ids))


def _unit(x: np.ndarray) -> np.ndarray:
    return (x / np.linalg.norm(x, axis=-1, keepdims=True)).astype(np.float32)
