"""Persian speech to text: are the words that people search for heard, and how long does it take?

    uv run --group eval python eval/speech.py whisper:turbo --set youtube

youtube   30-second clips of talks and interviews with uploaded subtitles, which are not always exact
          (pourmand1376/asr-farsi-youtube-chunked-30-seconds, Apache-2.0)
fleurs    read sentences (google/fleurs, CC BY 4.0). The Persian fine-tune has been trained on FLEURS.
silence   silence, noise, tones and a synthetic tune: every word found there is invented
"""

from __future__ import annotations

import argparse
import io
import json
import resource
import tarfile
import time
import unicodedata
import urllib.request
from collections import Counter
from pathlib import Path

import av
import numpy as np
from huggingface_hub import HfFileSystem, hf_hub_download, hf_hub_url

from memory_os.search.query import _STOP, matches
from memory_os.text_fa import tokens

DATA = Path(__file__).parent / "data" / "speech"
RATE = 16_000


def decode(data: bytes) -> np.ndarray:
    with av.open(io.BytesIO(data)) as container:
        resampler = av.AudioResampler(format="flt", layout="mono", rate=RATE)
        frames = [r.to_ndarray() for f in container.decode(audio=0) for r in resampler.resample(f)]
        frames += [r.to_ndarray() for r in resampler.resample(None)]
    return np.concatenate(frames, axis=1)[0]


def youtube(count: int) -> list[tuple[bytes, str]]:
    import pyarrow.parquet as pq

    name = "datasets/pourmand1376/asr-farsi-youtube-chunked-30-seconds/data/test-00000-of-00004.parquet"
    with HfFileSystem().open(name) as file:
        table = pq.ParquetFile(file).read_row_group(0)
    rows = table.to_pylist()
    chosen = np.random.default_rng(0).permutation(len(rows))
    clips = [(rows[i]["audio"]["bytes"], rows[i]["transcription"]) for i in chosen]
    return [(a, t) for a, t in clips if len(tokens(t)) >= 25][:count]


def fleurs(count: int) -> list[tuple[bytes, str]]:
    path = hf_hub_download("google/fleurs", "data/fa_ir/test.tsv", repo_type="dataset")
    texts = {
        f[1]: f[2]
        for f in (line.split("\t") for line in Path(path).read_text(encoding="utf-8").splitlines())
    }
    url = hf_hub_url("google/fleurs", "data/fa_ir/audio/test.tar.gz", repo_type="dataset")
    clips = []
    response = urllib.request.urlopen(url, timeout=60)
    with response, tarfile.open(fileobj=response, mode="r|gz") as tar:
        for member in tar:
            name = Path(member.name).name
            if member.isfile() and name in texts:
                clips.append((tar.extractfile(member).read(), texts[name]))
                if len(clips) == count:
                    break
    return clips


def silence(count: int) -> list[tuple[np.ndarray, str]]:
    rng, t = np.random.default_rng(0), np.arange(30 * RATE) / RATE
    noise = rng.standard_normal(len(t))
    notes = 220 * 2 ** (rng.choice([0, 3, 5, 7, 10, 12], 60).repeat(RATE // 2) / 12)
    tune = sum(np.sin(2 * np.pi * np.cumsum(notes * k) / RATE) / k for k in (1, 2, 3)) * np.exp(
        -3 * (t % 0.5)
    )
    beat = noise * np.exp(-30 * (t % 0.5))
    sounds = [
        t * 0,
        0.002 * noise,
        0.1 * noise,
        0.2 * np.sin(2 * np.pi * 440 * t),
        0.2 * tune,
        0.2 * tune + 0.1 * beat,
    ]
    return [(s.astype(np.float32), "") for s in sounds][:count]


def load(name: str, count: int) -> list[tuple[np.ndarray, str]]:
    if name == "silence":
        return silence(count)
    folder = DATA / f"{name}-{count}"
    if not folder.exists():
        clips = {"youtube": youtube, "fleurs": fleurs}[name](count)
        folder.mkdir(parents=True)
        for i, (audio, _) in enumerate(clips):
            np.save(folder / f"{i}.npy", decode(audio))
        (folder / "texts.json").write_text(
            json.dumps([t for _, t in clips], ensure_ascii=False), encoding="utf-8"
        )
    texts = json.loads((folder / "texts.json").read_text(encoding="utf-8"))
    return [(np.load(folder / f"{i}.npy"), t) for i, t in enumerate(texts)]


class Omnilingual:
    """Meta's Omnilingual ASR, 300M, CTC (Apache-2.0): one pass, a letter or nothing every 20 ms."""

    def __init__(self, threads: int):
        import onnxruntime as ort

        repo = "csukuangfj/sherpa-onnx-omnilingual-asr-1600-languages-300M-ctc-int8-2025-11-12"
        lines = Path(hf_hub_download(repo, "tokens.txt")).read_text(encoding="utf-8").splitlines()
        self.letters = {int(line.rsplit(" ", 1)[1]): line.rsplit(" ", 1)[0] for line in lines}
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        self.session = ort.InferenceSession(hf_hub_download(repo, "model.int8.onnx"), options)

    def text(self, audio: np.ndarray) -> str:
        x = (audio - audio.mean()) / (audio.std() + 1e-5)
        [logits] = self.session.run(
            None, {self.session.get_inputs()[0].name: x[None].astype(np.float32)}
        )[:1]
        best = logits[0].argmax(-1)
        kept = [
            int(i)
            for i, before in zip(best, [-1, *best[:-1]], strict=True)
            if i != before and i != 0
        ]
        return "".join(self.letters[i] or " " for i in kept).replace("▁", " ")


class Whisper:
    def __init__(self, variant: str, threads: int):
        from memory_os.models.whisper import WhisperEngine

        self.engine = WhisperEngine(variant, threads, language="fa")

    def text(self, audio: np.ndarray) -> str:
        said, position = [], 0.0
        while position < len(audio) / RATE - 0.5:
            segments, seconds = self.engine.listen(audio[int(position * RATE) :])
            said += [s.text for s in segments]
            position += seconds
        return " ".join(said)


def words(text: str) -> list[str]:
    return [w for w in tokens(unicodedata.normalize("NFKC", text)) if w not in _STOP and len(w) > 1]


def errors(want: list[str], got: list[str]) -> int:
    row = list(range(len(got) + 1))
    for i, a in enumerate(want, 1):
        before, row[0] = row[0], i
        for j, b in enumerate(got, 1):
            before, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, before + (a != b))
    return row[-1]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "model", help="whisper:small, whisper:turbo, whisper:turbo-fa or omnilingual"
    )
    parser.add_argument("--set", default="youtube", choices=["youtube", "fleurs", "silence"])
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--show", type=int, default=0)
    args = parser.parse_args()
    clips = load(args.set, args.count)
    kind, _, variant = args.model.partition(":")
    model = Whisper(variant, args.threads) if kind == "whisper" else Omnilingual(args.threads)
    model.text(np.zeros(RATE, np.float32))
    transcripts, found = [], []
    recall, precision, wrong, total, spent, length = [], [], 0, 0, 0.0, 0.0
    for i, (audio, want) in enumerate(clips):
        start = time.perf_counter()
        got = model.text(audio)
        spent += time.perf_counter() - start
        length += len(audio) / RATE
        if i < args.show or args.set == "silence":
            print(f"  want: {want[:300]}\n  got:  {got[:300]}")
        transcripts.append(got)
        if want:
            heard = words(got)
            found.append(np.mean([any(matches(w, k) for w in heard) for k in set(words(want))]))
            a, b = Counter(words(want)), Counter(words(got))
            recall.append((a & b).total() / max(1, a.total()))
            precision.append((a & b).total() / max(1, b.total()))
            x, y = tokens(want), tokens(got)
            wrong, total = wrong + errors(x, y), total + len(x)
    DATA.mkdir(parents=True, exist_ok=True)
    out = DATA / f"heard-{args.model.replace(':', '-')}-{args.set}-{args.count}.json"
    out.write_text(json.dumps(transcripts, ensure_ascii=False), encoding="utf-8")
    if recall:
        print(f"search would find {np.mean(found):.1%} of the words; exactly the same:", end=" ")
        print(
            f"{args.model:18} {args.set:8} content words: recall {np.mean(recall):.1%} precision {np.mean(precision):.1%}  WER {wrong / total:.1%}",
            end="  ",
        )
    print(
        f"{args.model}: {spent / length:.2f} x real time, {length:.0f} s of sound, {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024} MB peak"
    )


if __name__ == "__main__":
    main()
