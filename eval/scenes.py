"""How many frames of a video must be kept so that every view in it can be found?

    uv run --group eval python eval/scenes.py

Twelve videos are made from the photos of Crossmodal-3600: each shows ten photos for 2 to 20 seconds with slow zooms,
drifting and the shake of a hand. So it is known what is seen when.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

import av
import numpy as np
from PIL import Image

from memory_os.ingest import media
from retrieval import DATA as PHOTOS

OUT = Path(__file__).parent / "data" / "videos"
SIZE, RATE = (640, 360), 10


def make(count: int = 12, views: int = 10) -> dict[Path, list[tuple[float, float, str]]]:
    """Video -> (start, end, photo)."""
    truth = OUT / "truth.json"
    if not truth.exists():
        OUT.mkdir(parents=True, exist_ok=True)
        rng = np.random.default_rng(7)
        photos = [p for p in sorted((PHOTOS / "images").glob("*.jpg"))]
        chosen = rng.permutation(len(photos))[: count * views].reshape(count, views)
        made = {}
        for v, row in enumerate(chosen):
            path, shown, time = OUT / f"video{v:02}.mp4", [], 0.0
            with av.open(str(path), "w") as container:
                stream = container.add_stream(
                    "libx264", rate=RATE, options={"preset": "ultrafast", "crf": "26"}
                )
                context = stream.codec_context
                context.width, context.height, context.pix_fmt = *SIZE, "yuv420p"
                for i in row:
                    length = float(rng.choice([2, 4, 6, 10, 20]))
                    photo = Image.open(photos[i]).convert("RGB")
                    drift, zoom, shake = (
                        rng.uniform(-0.1, 0.1, 2),
                        rng.uniform(0, 0.25),
                        np.zeros(2),
                    )
                    for k in range(int(length * RATE)):
                        t = k / (length * RATE)
                        shake = 0.8 * shake + rng.normal(0, 0.003, 2)
                        scale = 0.95 - zoom * t
                        w, h = photo.width * scale, photo.height * scale
                        if w / h > SIZE[0] / SIZE[1]:
                            w = h * SIZE[0] / SIZE[1]
                        else:
                            h = w * SIZE[1] / SIZE[0]
                        x, y = np.array([photo.width - w, photo.height - h]) * np.clip(
                            0.5 + drift * t + shake, 0, 1
                        )
                        view = photo.resize(
                            SIZE, Image.Resampling.BILINEAR, box=(x, y, x + w, y + h)
                        )
                        container.mux(stream.encode(av.VideoFrame.from_image(view)))
                    shown.append((time, time + length, photos[i].stem))
                    time += length
                container.mux(stream.encode(None))
            made[path.name] = shown
        truth.write_text(json.dumps(made), encoding="utf-8")
    return {
        OUT / name: [tuple(x) for x in shown]
        for name, shown in json.loads(truth.read_text()).items()
    }


def main() -> None:
    videos = make()
    seconds = sum(shown[-1][1] for shown in videos.values())
    every_second = {}
    with settings(CHANGE_BITS=-1):  # every frame that is looked at counts as different
        for path in videos:
            every_second[path] = [scene.time for scene in media.Media(path).scenes()]
    views = sum(map(len, videos.values()))
    print(f"{len(videos)} videos, {seconds / 60:.0f} minutes, {views} views")

    def report(name, choose):
        total = found = 0
        for path, shown in videos.items():
            times = choose(path)
            total += len(times)
            found += sum(any(a <= t < b for t in times) for a, b, _ in shown)
        print(
            f"{name:34} {total / seconds * 60:5.1f} frames per minute   {found / views:6.1%} of the views seen"
        )

    for step in (2, 5, 10):
        report(f"every {step} seconds", lambda path, s=step: every_second[path][::s])
    for bits, colour in ((12, 0.10), (16, 0.12), (20, 0.15), (24, 0.15), (28, 0.2)):
        with settings(CHANGE_BITS=bits, CHANGE_COLOUR=colour):
            report(
                f"on change: {bits} bits or colour {colour}",
                lambda path: [scene.time for scene in media.Media(path).scenes()],
            )


@contextlib.contextmanager
def settings(**values):
    before = {name: getattr(media, name) for name in values}
    try:
        for name, value in values.items():
            setattr(media, name, value)
        yield
    finally:
        for name, value in before.items():
            setattr(media, name, value)


if __name__ == "__main__":
    main()
