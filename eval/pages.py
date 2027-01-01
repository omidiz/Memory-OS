"""Titles of real Persian news pages, as they would stand in the history of a browser.

    curl -L -o eval/data/pages/hamshahri.parquet https://huggingface.co/api/datasets/community-datasets/farsi_news/parquet/default/hamshahri/0.parquet
    curl -L -o eval/data/pages/radiofarda.parquet https://huggingface.co/api/datasets/community-datasets/farsi_news/parquet/default/radiofarda/0.parquet
    uv run --group eval --with pyarrow python eval/pages.py   # makes titles.json, which mixed.py reads

The questions were written by hand from a random sample of titles, in words that differ from the title where that is
natural, and before anything was measured.
"""

from __future__ import annotations

import json
from pathlib import Path

DATA = Path(__file__).parent / "data" / "pages"
# What somebody would say -> the beginning of the title.
QUESTIONS = {
    "چه موقع لباس سیاه بپوشیم": "ویژگی منحصربه‌فرد رنگ مشکی",
    "تور مجازی موزه لوور ابوظبی": "لوور ابوظبی و برگزاری تور",
    "تمیز بودن هوای تهران در فروردین": "تهران نخستین ماه سال را بدون هوای ناسالم",
    "ارزش هر سهم عدالت چقدره": "آخرین وضعیت آزادسازی سهام عدالت | ارزش واقعی",
    "بالا آمدن آب دریاچه ارومیه": "تراز دریاچه ارومیه",
    "تیم منتخب بوفون بدون مسی و رونالدو": "۱۱ بازیکن منتخب لوییجی بوفون",
    "پایین آمدن قیمت طلا": "طلا ارزان شد",
    "ساکت شدن زمین به خاطر کرونا": "وقوع پدیده‌ای بی‌سابقه؛ کرونا باعث سکوت",
    "سگ‌هایی که بیماری را بو می‌کشند": "سگ‌های بویاب پزشکی",
    "فایده‌های خوردن آب گرم": "آب را به این ۱۲ دلیل داغ",
    "پیدا شدن گنج کف دریا": "کشف گنجینه‌ای ارزشمند در اعماق",
    "کتابی که حتما باید خواند": "درباره کتابی که اگر نخواندید",
    "سود سپرده بانکی": "افتتاح سپرده بانکی با سود بالاتر",
    "سیاره‌ای شبیه زمین": "ناسا: کشف سیاره‌ای",
    "شلوغی جاده هراز": "فیلم | ترافیک در جاده‌های هراز",
    "نرخ تورم فروردین": "مرکز آمار ایران نرخ تورم فروردین‌ماه",
    "وام یک میلیونی برای یارانه بگیرها": "تمام خانوارهای یارانه بگیر",
    "علائم کرونا در بچه‌ها": "نشانه‌های کووید-۱۹ در کودکان",
    "مستند درباره مهاجران افغانستانی": "مستند «خانه»",
    "آیا خارش پوست از علائم کروناست": "کهیر و خارش پوست",
    "منفی شدن قیمت نفت": "چرا قیمت نفت منفی شد",
    "فروش آش و حلیم در ماه رمضان": "عرضه آش حلیم و کباب",
    "بوی بد دهان موقع روزه": "اینفوگرافیک | راهکارهایی برای مقابله با بوی بد دهان",
    "حقوق کارمندان سال ۹۹": "جزئیات فیش ‌حقوقی کارکنان",
    "درگذشت نویسنده کتاب کودک": "سوسن طاقدیس درگذشت",
    "سریال بچه‌ها دیو و ماه پیشونی": "سریال کودکانه در شبکه نمایش خانگی",
    "چرا سحری نباید شیرینی خورد": "چرا در وعده سحر نباید شیرینی",
    "فرار از زندان با پهپاد": "فیلم | ماجرای تلاش برای فرار از زندان شیراز",
    "قدیمی‌ترین تعزیه‌خوان تهران که فوت کرد": "کرونا جان قدیمی‌ترین مخالف‌خوان",
    "تانک جدید ساخت ایران": "ساخت نخستین سری تانک‌های ایرانی",
}


def load() -> list[tuple[str, str]]:
    """(address, title)"""
    return [tuple(row) for row in json.loads((DATA / "titles.json").read_text(encoding="utf-8"))]


def main() -> None:
    import pyarrow.parquet

    rows = [
        (row["link"], " ".join(row["title"].split()))
        for name in ("hamshahri", "radiofarda")
        for row in pyarrow.parquet.read_table(DATA / f"{name}.parquet").to_pylist()
    ]
    (DATA / "titles.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    titles = [title for _, title in rows]
    for question, start in QUESTIONS.items():
        found = sum(title.startswith(start) for title in titles)
        assert found >= 1, (question, start)
    print(len(rows), "pages")


if __name__ == "__main__":
    main()
