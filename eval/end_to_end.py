"""The whole pipeline: index screenshots among photos, then search with everyday Persian requests.

    uv run --group eval python eval/screens.py
    uv run --group eval python eval/end_to_end.py --photos 150

Compares the hybrid ranking with each of its halves. The index stays in eval/data/library, so
`MEMORY_OS_HOME=eval/data/library/home memory-os serve` opens it in the web app.
"""

from __future__ import annotations

import argparse
import shutil
import time
from pathlib import Path

import numpy as np

from memory_os import library
from memory_os.config import Paths
from memory_os.engine import Engine
from memory_os.models.e5 import E5Embedder
from memory_os.models.ocr import KetabOcr
from memory_os.models.siglip import CENTRE, SiglipEmbedder
from memory_os.models.whisper import WhisperEngine
from memory_os.search import service
from retrieval import DATA as PHOTOS
from retrieval import fetch, load
from screens import OUT as SCREENS

LIBRARY = Path(__file__).parent / "data" / "library"
FRAME = "اون عکسی که دربارهٔ {} بود رو پیدا کن"
# Written from memory of what the screenshot was about; half avoid the exact words on the screen.
SCREEN_QUERIES = {
    "chat0-light": "چتی که پرسید فایل ارائه رو فرستادی",
    "chat1-dark": "آدرس دندانپزشکی خیابون ولیعصر",
    "chat2-light": "شماره رزرو بلیط قطار مشهد",
    "chat3-dark": "دستور پخت قرمه سبزی",
    "article0": "اون تصویری که درباره ارتباط نورون‌ها با یکدیگر بود رو پیدا کن",
    "article1": "مقاله نگهداری گل و گیاه خونگی",
    "article2": "مطلبی که راجع به پل تاریخی اصفهان خوندم",
    "article3": "تاثیر خواب روی حافظه",
    "form0": "تنظیمات وای فای و آی پی",
    "form1": "رسید خرید از کتابفروشی",
    "form2": "سفارش هدفون بی سیم",
    "form3": "اسکرین‌شات وضعیت آب و هوا",
    "code0": "ارور پر شدن حافظه CUDA",
    "code1": "خطای پورت 5432 docker",
    "code2": "کوئری SELECT محصولات",
    "code3": "merge conflict گیت",
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--photos", type=int, default=150)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--centre", type=float, default=CENTRE)
    args = parser.parse_args()
    fetch()
    files = LIBRARY / "files"
    files.mkdir(parents=True, exist_ok=True)
    keys, captions = load(args.photos, "fa")
    for key in keys:
        shutil.copy2(PHOTOS / "images" / f"{key}.jpg", files)
    for path in SCREENS.glob("*-18px.png"):
        shutil.copy2(path, files)

    engine = Engine(
        Paths(LIBRARY / "home"),
        SiglipEmbedder(threads=args.threads, centre=args.centre),
        KetabOcr(args.threads),
        E5Embedder(threads=args.threads),
        WhisperEngine(threads=args.threads),
    )
    conn = engine.connect()
    library.add_folder(conn, engine.paths, files)
    start = time.perf_counter()
    report = engine.index()
    if report.added:
        print(
            f"indexed {report.added} images, {(time.perf_counter() - start) / report.added:.2f} s each"
        )
    print(library.counts(conn))

    first_caption = {i: caption for caption, i in reversed(captions)}
    sets = {
        "screenshots": [(q, f"{name}-18px.png") for name, q in SCREEN_QUERIES.items()],
        "photos": [(FRAME.format(c), f"{keys[i]}.jpg") for i, c in first_caption.items()],
    }
    ids = {
        Path(r["path"]).name: r["asset_id"]
        for r in conn.execute("SELECT path, asset_id FROM locations")
    }
    engine.embedder.embed_text("warm up")
    times = []
    for kind, queries in sets.items():
        ranks: dict[str, list[float]] = {"hybrid": [], "text only": [], "image only": []}
        for query, name in queries:
            begin = time.perf_counter()
            hits = service.search(conn, engine, query, limit=400).hits
            times.append(time.perf_counter() - begin)
            parsed, everything = service.parse(query, service.date.today()), service.Filter()
            asset_of = service.parts_in(conn, everything)
            order = {
                "hybrid": [h.asset_id for h in hits],
                "text only": list(
                    service._best_parts(
                        service._by_words(conn, parsed.keywords, everything), asset_of
                    )
                ),
                "image only": list(
                    engine.looks.nearest(
                        conn,
                        engine.embedder.embed_text(parsed.description),
                        service.ids_in(conn, everything),
                        400,
                    )
                ),
            }
            for mode, found in order.items():
                ranks[mode].append(found.index(ids[name]) + 1 if ids[name] in found else np.inf)
            if kind == "screenshots" and ranks["hybrid"][-1] > 3:
                print(f"  rank {ranks['hybrid'][-1]}: {query}")
        for mode, r in ranks.items():
            r = np.array(r)
            print(
                f"{kind:12} {mode:10} n={len(r)}  R@1 {(r <= 1).mean():.0%}  R@5 {(r <= 5).mean():.0%}  "
                f"R@10 {(r <= 10).mean():.0%}  MRR {(1 / r).mean():.3f}"
            )
    print(
        f"search p50 {1000 * np.percentile(times, 50):.0f} ms, p95 {1000 * np.percentile(times, 95):.0f} ms"
    )


if __name__ == "__main__":
    main()
