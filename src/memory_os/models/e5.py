"""Multilingual E5 (MIT): vectors for the meaning of text, on ONNX Runtime, CPU only."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property

import numpy as np
import onnxruntime as ort
from tokenizers import CompiledTokenizer, Tokenizer

from memory_os.models.hub import fetch

MAX_TOKENS = 512
PAD, EOS = 1, 2
BATCH = 8


@dataclass(frozen=True)
class Variant:
    repo: str
    revision: str


VARIANTS = {
    "small": Variant("Xenova/multilingual-e5-small", "761b726dd34fb83930e26aab4e9ac3899aa1fa78"),
    "base": Variant("Xenova/multilingual-e5-base", "1ec9243030a27d1a115d5c340572074c125b58b2"),
}


class E5Embedder:
    def __init__(
        self, variant: str = "small", precision: str = "q4f16", threads: int | None = None
    ):
        self.variant = VARIANTS[variant]
        self.threads = threads
        self._file = f"onnx/model{'' if precision == 'fp32' else f'_{precision}'}.onnx"
        self.model_id = f"e5-{variant}-{precision}"

    def _path(self, name: str) -> str:
        return fetch(self.variant.repo, name, self.variant.revision)

    def download(self) -> None:
        for name in ("tokenizer.json", self._file):
            self._path(name)

    @cached_property
    def _session(self) -> ort.InferenceSession:
        options = ort.SessionOptions()
        options.log_severity_level = 3
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        if self.threads:
            options.intra_op_num_threads = self.threads
        return ort.InferenceSession(
            self._path(self._file), options, providers=["CPUExecutionProvider"]
        )

    @cached_property
    def _tokenizer(self) -> CompiledTokenizer:
        return Tokenizer.from_file(self._path("tokenizer.json")).compile()

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray:
        """L2-normalised float32 array of shape (n, dim)."""
        return self._embed([f"passage: {text}" for text in texts])

    def embed_query(self, text: str) -> np.ndarray:
        return self._embed([f"query: {text}"])[0]

    def _embed(self, texts: list[str]) -> np.ndarray:
        ids = [self._ids(text) for text in texts]
        order = sorted(
            range(len(ids)), key=lambda i: len(ids[i])
        )  # similar lengths together: less padding
        vectors: list[np.ndarray] = [np.empty(0)] * len(ids)
        names = {i.name for i in self._session.get_inputs()}
        for start in range(0, len(order), BATCH):
            chosen = order[start : start + BATCH]
            width = max(len(ids[i]) for i in chosen)
            batch = np.array([ids[i] + [PAD] * (width - len(ids[i])) for i in chosen], np.int64)
            mask = (batch != PAD).astype(np.int64)
            feeds = {
                "input_ids": batch,
                "attention_mask": mask,
                "token_type_ids": np.zeros_like(batch),
            }
            hidden = self._session.run(
                ["last_hidden_state"], {k: v for k, v in feeds.items() if k in names}
            )[0]
            mean = (hidden * mask[..., None]).sum(1) / mask.sum(1, keepdims=True)
            unit = mean / np.linalg.norm(mean, axis=1, keepdims=True)
            for i, vector in zip(chosen, unit.astype(np.float32), strict=True):
                vectors[i] = vector
        return np.stack(vectors)

    def _ids(self, text: str) -> list[int]:
        ids = [i for i in self._tokenizer.encode(text).ids if i != PAD]
        return ids if len(ids) <= MAX_TOKENS else [*ids[: MAX_TOKENS - 1], EOS]
