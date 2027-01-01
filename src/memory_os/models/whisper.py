"""Whisper large-v3-turbo on CTranslate2, CPU only: speech to text with times.

The default is givia's version for Persian (CC BY 4.0), trained on everyday speech as well; docs/benchmarks.md compares
it with others. It still understands English, and the language is recognised anew every 30 seconds.
"""

from __future__ import annotations

import json
import zlib
from dataclasses import dataclass
from functools import cached_property

import ctranslate2
import numpy as np
from tokenizers import CompiledTokenizer, Tokenizer

from memory_os.models.base import Segment
from memory_os.models.hub import fetch

RATE = 16_000
WINDOW = 30 * RATE
QUIET = 1e-3  # nothing louder than this is silence, which needs no model
HOP, FFT = 160, 400


@dataclass(frozen=True)
class Variant:
    repo: str
    revision: str


VARIANTS = {
    "small": Variant("Systran/faster-whisper-small", "536b0662742c02347bc0e980a01041f333bce120"),
    "turbo": Variant(
        "deepdml/faster-whisper-large-v3-turbo-ct2", "4df90f75321148c3a29a9e2351b7ddf8f5b115a8"
    ),
    "turbo-fa": Variant(
        "Abol0pati/whisper-large-v3-turbo-persian-ct2", "88ba02d39520c5aa3c4bf1c1b179dd1b5ab91afe"
    ),
}


class WhisperEngine:
    def __init__(
        self,
        variant: str = "turbo-fa",
        threads: int | None = None,
        language: str | None = None,
    ):
        self.variant = VARIANTS[variant]
        self.engine_id = f"whisper-{variant}"
        self.threads = threads or 0
        self.language = language

    def _path(self, name: str) -> str:
        return fetch(self.variant.repo, name, self.variant.revision)

    def download(self) -> None:
        for name in ("config.json", "model.bin", "tokenizer.json", self._vocabulary):
            self._path(name)

    def release(self) -> None:
        """Give back 1 GB of memory; the next call loads the model again."""
        self.__dict__.pop("_model", None)

    @property
    def _vocabulary(self) -> str:
        return "vocabulary.txt" if self.variant is VARIANTS["small"] else "vocabulary.json"

    @cached_property
    def _model(self) -> ctranslate2.models.Whisper:
        self.download()
        folder = self._path("model.bin").rsplit("model.bin", 1)[0]
        return ctranslate2.models.Whisper(
            folder, device="cpu", compute_type="int8", intra_threads=self.threads
        )

    @cached_property
    def _tokenizer(self) -> tuple[CompiledTokenizer, dict[str, int]]:
        path = self._path("tokenizer.json")
        with open(path, encoding="utf-8") as file:
            special = {t["content"]: t["id"] for t in json.load(file)["added_tokens"]}
        return Tokenizer.from_file(path).compile(), special

    def listen(self, sound: np.ndarray) -> tuple[list[Segment], float]:
        """What is said in the first 30 seconds of mono sound at 16 kHz, and how many seconds that covers.

        A sentence that is cut off at the end is left for the next call, so it may cover less than 30 seconds."""
        sound = sound[:WINDOW]
        if len(sound) < RATE // 2 or np.abs(sound).max() < QUIET:
            return [], len(sound) / RATE
        return self._window(sound)

    def _window(self, chunk: np.ndarray) -> tuple[list[Segment], float]:
        tokenizer, special = self._tokenizer
        mel = log_mel(np.pad(chunk, (0, WINDOW - len(chunk))), self._model.n_mels)
        encoded = self._model.encode(ctranslate2.StorageView.from_array(mel[None]), to_cpu=True)
        language = self.language or self._model.detect_language(encoded)[0][0][0].strip("<|>")
        prompt = [
            special["<|startoftranscript|>"],
            special[f"<|{language}|>"],
            special["<|transcribe|>"],
        ]
        [result] = self._model.generate(
            encoded, [prompt], beam_size=1, return_scores=True, return_no_speech_prob=True,
            max_length=448,
        )  # fmt: skip
        ids = result.sequences_ids[0]
        zero, length = special["<|notimestamps|>"] + 1, len(chunk) / RATE
        # Silence and music make Whisper invent text; these are the checks its authors use.
        if result.no_speech_prob > 0.6 and result.scores[0] < -1.0:
            return [], length
        segments, start, words, closed = [], 0.0, [], 0.0
        for id_ in ids:
            if id_ < zero:
                words.append(id_)
                continue
            time = (id_ - zero) * 0.02
            if words:
                segments.append((start, min(time, length), words))
                closed, words = time, []
            start = time
        if len(chunk) < WINDOW or not segments:
            closed = length
            if words:
                segments.append((start, length, words))
        elif words:  # cut off by the end of the window
            closed = start
        closed = closed if closed >= 1 else length  # always get ahead
        kept = []
        for begin, end, tokens in segments:
            text = tokenizer.decode(tokens).strip()
            data = text.encode()
            if text and len(data) / len(zlib.compress(data)) < 2.4:  # the same words over and over
                kept.append(Segment(begin, end, text))
        return kept, min(closed, length)


def log_mel(audio: np.ndarray, bins: int) -> np.ndarray:
    padded = np.pad(audio, FFT // 2, mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(padded, FFT)[::HOP][:-1]
    window = np.hanning(FFT + 1)[:-1].astype(np.float32)
    power = np.abs(np.fft.rfft(frames * window, axis=1)).astype(np.float32) ** 2
    log = np.log10(np.maximum(_filters(bins) @ power.T, 1e-10))
    return ((np.maximum(log, log.max() - 8.0) + 4.0) / 4.0).astype(np.float32)


def _filters(bins: int) -> np.ndarray:
    """Triangles on Slaney's mel scale: linear below 1 kHz, logarithmic above."""
    step, corner, ratio = 200 / 3, 1000.0, np.log(6.4) / 27

    def hertz(mel):
        return np.where(
            mel < corner / step, mel * step, corner * np.exp(ratio * (mel - corner / step))
        )

    top = corner / step + np.log(RATE / 2 / corner) / ratio
    edges = hertz(np.linspace(0, top, bins + 2))
    frequencies = np.fft.rfftfreq(FFT, 1 / RATE)
    slopes = edges[:, None] - frequencies
    down, up = -slopes[:-2] / np.diff(edges)[:-1, None], slopes[2:] / np.diff(edges)[1:, None]
    return (np.maximum(0, np.minimum(down, up)) * (2 / (edges[2:] - edges[:-2]))[:, None]).astype(
        np.float32
    )
