from types import SimpleNamespace

import numpy as np
import pytest

from memory_os.models import whisper
from memory_os.models.whisper import RATE, WhisperEngine, log_mel

ZERO = 100  # the token of 0.00 seconds
SPECIAL = {"<|startoftranscript|>": 90, "<|fa|>": 91, "<|transcribe|>": 92, "<|notimestamps|>": 99}
WORDS = {1: "سلام", 2: "به", 3: "همه", 4: "دا" * 200}


def at(seconds: float) -> int:
    return ZERO + round(seconds / 0.02)


@pytest.fixture
def engine():
    """Answers with the tokens in `engine.says`."""
    engine = WhisperEngine()

    def generate(*_, **__):
        return [
            SimpleNamespace(sequences_ids=[engine.says], scores=[engine.score], no_speech_prob=0.9)
        ]

    engine.score = -0.2
    engine.__dict__["_model"] = SimpleNamespace(
        n_mels=128,
        encode=lambda features, to_cpu: None,
        detect_language=lambda encoded: [[("<|fa|>", 0.9)]],
        generate=generate,
    )
    decoder = SimpleNamespace(decode=lambda ids: " ".join(WORDS[i] for i in ids))
    engine.__dict__["_tokenizer"] = (decoder, SPECIAL)
    return engine


def noise(seconds: float) -> np.ndarray:
    return np.random.default_rng(0).normal(0, 0.1, int(seconds * RATE)).astype(np.float32)


def test_sentences_with_their_times(engine):
    engine.says = [at(0), 1, at(2), at(4), 2, 3, at(6)]
    segments, seconds = engine.listen(noise(10))
    assert [(s.start, s.end, s.text) for s in segments] == [(0, 2, "سلام"), (4, 6, "به همه")]
    assert seconds == 10


def test_a_sentence_cut_off_by_the_window_waits_for_the_next_one(engine):
    engine.says = [at(0), 1, at(20), at(26), 2, 3]
    segments, seconds = engine.listen(noise(45))
    assert ([s.text for s in segments], seconds) == (["سلام"], 26)
    segments, seconds = engine.listen(noise(12))  # but at the end of the file it is all there is
    assert ([s.text for s in segments], seconds) == (["سلام", "به همه"], 12)


def test_it_always_gets_ahead(engine):
    for engine.says in ([], [at(0)], [at(0), 1], [at(0), 1, at(0.4), at(0.4), 2]):
        assert engine.listen(noise(45))[1] >= 1


def test_nothing_is_invented(engine):
    engine.says = [at(0), 4, at(9)]  # a loop
    assert engine.listen(noise(10)) == ([], 10)
    engine.says, engine.score = [at(0), 1, at(9)], -1.5
    assert engine.listen(noise(10)) == ([], 10)
    engine.score = -0.2
    assert engine.listen(np.zeros(40 * RATE, np.float32)) == ([], 30)


def test_the_spectrogram(monkeypatch):
    time = np.arange(30 * RATE) / RATE
    low, high = (log_mel(np.sin(2 * np.pi * f * time).astype(np.float32), 128) for f in (440, 4000))
    assert low.shape == (128, 3000)
    assert low.max() - low.min() == pytest.approx(2, abs=0.01)
    assert low.mean(axis=1).argmax() < high.mean(axis=1).argmax()
    # Slaney's scale is linear up to 1 kHz, 15 steps of 66.7 Hz, and 128 bins reach 8 kHz.
    peak = whisper._filters(128)[:, round(440 / (RATE / whisper.FFT))].argmax()
    assert abs(low.mean(axis=1).argmax() - peak) <= 1
