"""Videos and recordings in the library of end_to_end.py: is the right one found, and the right moment in it?

    uv run --group eval python eval/end_to_end.py        # makes the library of photos and screenshots
    uv run --group eval python eval/speech.py whisper:turbo-fa --count 60    # fetches the talks
    uv run --group eval python eval/videos.py

Twelve videos show ten photos each while three talks are heard, eight sound files hold three talks each, and four videos
show screenshots. So it is known what is seen and said when. The index is a copy, in eval/data/videos/home.
"""

from __future__ import annotations

import argparse
import shutil
import time
from pathlib import Path

import av
import numpy as np
from PIL import Image, ImageOps

import scenes
from end_to_end import FRAME, LIBRARY, SCREEN_QUERIES, SCREENS
from memory_os import library
from memory_os.config import Paths
from memory_os.engine import Engine, default_models
from memory_os.search import service
from retrieval import load as load_photos
from speech import load as load_talks

HOME, FILES = scenes.OUT / "home", scenes.OUT / "files"
ASK = "اون ویدئویی که توش دربارهٔ {} حرف می‌زد"
RATE, MARGIN = 16_000, 10.0  # seconds before or after what was meant
# Written from the subtitles, mostly in other words.
TALKS = {
    4: "شکستن ساق پای اسب", 7: "حد ضرر به روش بنیادی", 8: "پارک کردن ماشین و رفتن به آبشار",
    10: "نت خوانی فا دیز", 11: "ارزش اضافی مارکس و اسنپ", 12: "شهر خطی نئوم عربستان",
    13: "انتقال پیام عصبی در آکسون", 16: "نخست‌وزیری که برای استقلال جشن نگرفت", 18: "مذاکره فرانکلین با لندن",
    19: "ماموریت امیرکبیر در ارزروم", 22: "خرس‌های درنده در روم باستان", 27: "پولدار شدن عامل‌ها و ژنتیک",
    29: "ازدواج فامیلی در خانواده‌های سلطنتی", 31: "فرستادن عکس از ماهواره به زمین", 32: "نقش برجسته بهرام دوم",
    33: "خطوط حامل در موسیقی", 36: "تنش‌زدایی در جنگ سرد", 38: "جراحی پلاستیک پاپای",
    39: "طول عمر زن‌های ژاپنی", 41: "رهبر شدن چائوشسکو", 43: "دیوار دژ یزدگرد و ساروج",
    49: "دیسک‌های ناسا برای موجودات فضایی", 50: "کتاب چک لیست", 51: "بی‌طرفی کانال سوئز",
    52: "قلعه‌ای که کتابخونه شده", 53: "آب از کجا به زمین اومده", 54: "جنگ بوئرها با بریتانیا",
    56: "مقایسه تلسکوپ هابل و جیمز وب", 57: "درس جغرافیا در لیبی", 58: "صف بنزین زمان کارتر",
}  # fmt: skip


def build() -> dict[str, dict]:
    """Kind of question -> what is meant -> (file, start, end)."""
    truth = {"photos": {}, "talks": {}, "screens": {}}
    talks = [audio for audio, _ in load_talks("youtube", 60)]
    FILES.mkdir(parents=True, exist_ok=True)

    def say(path: Path, numbers: range) -> np.ndarray:
        begin = 0.0
        for n in numbers:
            end = begin + len(talks[n]) / RATE
            truth["talks"][n] = (path.name, begin, end)
            begin = end
        return np.concatenate([talks[n] for n in numbers])

    for v, (film, shown) in enumerate(scenes.make().items()):
        path = FILES / f"clip{v:02}.mp4"
        for begin, end, photo in shown:
            truth["photos"][photo] = (path.name, begin, end)
        sound = say(path, range(3 * v, 3 * v + 3))
        if not path.exists():
            with av.open(str(film)) as source, av.open(str(path), "w") as out:
                picture = out.add_stream_from_template(source.streams.video[0])
                voice = add_voice(out, "aac")
                for packet in source.demux(video=0):
                    if packet.dts is not None:
                        packet.stream = picture
                        out.mux(packet)
                add_sound(out, voice, sound)
    for r in range(8):
        path = FILES / f"voice{r}.ogg"
        sound = say(path, range(36 + 3 * r, 39 + 3 * r))
        if not path.exists():
            with av.open(str(path), "w") as out:
                add_sound(out, add_voice(out, "libopus"), sound)
    names = list(SCREEN_QUERIES)
    for v in range(4):
        path, chosen = FILES / f"slides{v}.mp4", names[v::4]
        for i, name in enumerate(chosen):
            truth["screens"][name] = (path.name, 6.0 * i, 6.0 * i + 6)
        if not path.exists():
            with av.open(str(path), "w") as out:
                stream = out.add_stream("libx264", rate=10, options={"crf": "26"})
                context = stream.codec_context
                context.width, context.height, context.pix_fmt = 1280, 720, "yuv420p"
                for name in chosen:
                    with Image.open(SCREENS / f"{name}-18px.png") as picture:
                        slide = ImageOps.pad(picture.convert("RGB"), (1280, 720))
                    for _ in range(60):
                        out.mux(stream.encode(av.VideoFrame.from_image(slide)))
                out.mux(stream.encode(None))
    return truth


def add_voice(out, codec: str):
    return out.add_stream(codec, rate=48_000 if codec == "libopus" else RATE, layout="mono")


def add_sound(out, stream, sound: np.ndarray) -> None:
    resampler = av.AudioResampler(
        format="fltp", layout="mono", rate=stream.codec_context.sample_rate
    )
    for start in range(0, len(sound), RATE):
        frame = av.AudioFrame.from_ndarray(
            sound[None, start : start + RATE], format="flt", layout="mono"
        )
        frame.sample_rate, frame.pts = RATE, start
        for part in resampler.resample(frame):
            out.mux(stream.encode(part))
    out.mux(stream.encode(None))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--show", action="store_true", help="questions that are not answered at once"
    )
    args = parser.parse_args()
    truth = build()
    if not HOME.exists():
        HOME.mkdir()
        shutil.copy2(LIBRARY / "home" / "index.db", HOME)
        shutil.copytree(LIBRARY / "home" / "thumbs", HOME / "thumbs")
    engine = Engine(Paths(HOME), *default_models())
    conn = engine.connect()
    library.add_folder(conn, engine.paths, FILES)
    start = time.perf_counter()
    if engine.index().added:
        length = conn.execute("SELECT sum(seconds) FROM assets").fetchone()[0]
        spent = time.perf_counter() - start
        print(
            f"read {length / 60:.0f} minutes in {spent / 60:.1f}, {spent / length:.2f} x real time"
        )
    print(library.counts(conn))

    keys, captions = load_photos(3600, "fa")
    first = {keys[i]: caption for caption, i in reversed(captions)}
    seen = {p: where for p, where in truth["photos"].items() if p not in keys[:150]}
    old = [(FRAME.format(first[k]), f"{k}.jpg") for k in keys[:150]]
    sets = {
        "seen in a video": [(f"ویدئوی {first[p]}", *where) for p, where in seen.items()],
        "seen, kind not said": [(first[p], *where) for p, where in seen.items()],
        "said": [(ASK.format(q), *truth["talks"][n]) for n, q in TALKS.items()],
        "said, kind not said": [(q, *truth["talks"][n]) for n, q in TALKS.items()],
        "written on a slide": [(f"ویدئویی که توش {q} بود", *truth["screens"][n]) for n, q in SCREEN_QUERIES.items() if "عکس" not in q and "تصویر" not in q and "اسکرین" not in q],
        "photos as before": [(q, name, 0, 0) for q, name in old],
        "screenshots as before": [(q, f"{n}-18px.png", 0, 0) for n, q in SCREEN_QUERIES.items()],
    }  # fmt: skip
    ids = {Path(r[0]).name: r[1] for r in conn.execute("SELECT path, asset_id FROM locations")}
    for kind, questions in sets.items():
        ranks, on_time = [], []
        for question, name, begin, end in questions:
            hits = service.search(conn, engine, question, limit=400).hits
            rank = next((i for i, h in enumerate(hits, 1) if h.asset_id == ids[name]), np.inf)
            ranks.append(rank)
            hit = hits[int(rank) - 1] if rank < np.inf else None
            if hit and hit.time is not None:
                on_time.append(begin - MARGIN <= hit.time <= end + MARGIN)
            if args.show and (rank > 1 or (hit.time is not None and not on_time[-1])) and end:
                print(f"  rank {rank}, {hit and hit.time} for {begin:.0f}-{end:.0f}: {question}")
        r = np.array(ranks)
        moment = f"right moment {np.mean(on_time):.0%}" if on_time else ""
        print(
            f"{kind:24} n={len(r):3}  R@1 {(r <= 1).mean():.0%}  R@5 {(r <= 5).mean():.0%}  R@10 {(r <= 10).mean():.0%}  {moment}"
        )


if __name__ == "__main__":
    main()
