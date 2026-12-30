"""OCR on the synthetic screenshots: Ketab OCR (our screenshot pipeline) against Tesseract.

    uv run --group eval python eval/ocr.py

Search needs the right words, in any order, so the scores are over words: recall (words of the truth that were
read) and precision (words read that are in the truth). CER is over all characters with the words sorted, which
makes it independent of reading order as well.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections import Counter, defaultdict

from PIL import Image

from memory_os.models.ocr import KetabOcr
from memory_os.text_fa import tokens
from screens import OUT


class Tesseract:
    engine_id = "tesseract-fas+eng"

    def read(self, image: Image.Image) -> str:
        # Tesseract expects about 300 dpi; screen text is far smaller, so give it a fair chance.
        image.convert("L").resize(
            (image.width * 2, image.height * 2), Image.Resampling.LANCZOS
        ).save("/tmp/ocr.png")
        env = {**os.environ, "OMP_THREAD_LIMIT": "1"}  # one thread each, like Ketab below
        command = ["tesseract", "/tmp/ocr.png", "-", "-l", "fas+eng", "--psm", "11"]
        return subprocess.run(command, capture_output=True, text=True, check=True, env=env).stdout


def distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (x != y))
    return row[-1]


def main() -> None:
    truth = json.loads((OUT / "truth.json").read_text(encoding="utf-8"))
    engines = [KetabOcr(threads=1)] + ([Tesseract()] if shutil.which("tesseract") else [])
    for engine in engines:
        totals: dict[str, Counter] = defaultdict(Counter)
        times = []
        for name, lines in truth.items():
            image = Image.open(OUT / name)
            start = time.perf_counter()
            read = engine.read(image)
            times.append(time.perf_counter() - start)
            want, got = Counter(tokens(" ".join(lines))), Counter(tokens(read))
            a, b = " ".join(sorted(want.elements())), " ".join(sorted(got.elements()))
            scores = Counter(
                hit=(want & got).total(),
                want=want.total(),
                got=got.total(),
                edits=distance(a, b),
                chars=len(a),
            )
            for group in (
                "all",
                name.split("-")[0].rstrip("0123456789"),
                name.rsplit("-", 1)[1][:-4],
            ):
                totals[group] += scores
        for group, t in totals.items():
            print(
                f"{engine.engine_id:18} {group:8} word recall {t['hit'] / t['want']:6.1%}  "
                f"precision {t['hit'] / max(t['got'], 1):6.1%}  CER {t['edits'] / t['chars']:6.1%}"
            )
        print(
            f"{engine.engine_id:18} median {1000 * sorted(times)[len(times) // 2]:.0f} ms per screenshot\n"
        )


if __name__ == "__main__":
    main()
