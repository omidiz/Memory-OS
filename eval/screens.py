"""Synthetic Persian screenshots with known text. All content is invented; nothing personal is involved.

    uv run --group eval python eval/screens.py      # writes eval/data/screens/*.png and truth.json

Set CHROMIUM to use an installed browser instead of Playwright's own.
"""

from __future__ import annotations

import html
import json
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(__file__).parent / "data" / "screens"
FONTS = ["Vazirmatn", "DejaVu Sans", "FreeFarsi"]

CHATS = [
    [
        "سلام، فایل ارائهٔ فردا رو فرستادی؟",
        "آره، همین الان ایمیلش کردم.",
        "عالیه، جلسه ساعت ۱۰:۳۰ شروع می‌شه.",
    ],
    [
        "آدرس دندان‌پزشکی رو داری؟",
        "خیابان ولیعصر، کوچهٔ بهار، پلاک ۴۲، طبقهٔ سوم",
        "ممنون، سه‌شنبه نوبت دارم.",
    ],
    ["بلیت قطار مشهد گرفتم", "شمارهٔ رزرو ۷۸۳۴۵۱ است", "حرکت جمعه ۲۰ دی ساعت ۱۸:۴۵"],
    [
        "دستور قرمه‌سبزی مامان رو بفرست",
        "یک کیلو سبزی، نیم کیلو گوشت و لوبیا قرمز",
        "لیموعمانی یادت نره!",
    ],
]
ARTICLES = [
    (
        "نورون‌ها چگونه با یکدیگر ارتباط برقرار می‌کنند",
        [
            "پیام عصبی در محل سیناپس از یک نورون به نورون دیگر منتقل می‌شود.",
            "انتقال‌دهنده‌های عصبی مانند دوپامین و سروتونین در این فرایند نقش دارند.",
        ],
    ),
    (
        "راهنمای نگهداری از گیاهان آپارتمانی",
        [
            "بیشتر گیاهان آپارتمانی به نور غیرمستقیم و آبیاری منظم نیاز دارند.",
            "زرد شدن برگ‌ها معمولاً نشانهٔ آبیاری بیش از حد است.",
        ],
    ),
    (
        "تاریخچهٔ پل خواجو در اصفهان",
        [
            "پل خواجو در دورهٔ صفویه و به دستور شاه عباس دوم ساخته شد.",
            "این پل علاوه بر گذرگاه، نقش سد و تفرجگاه را نیز داشته است.",
        ],
    ),
    (
        "چرا خواب کافی برای حافظه مهم است",
        [
            "در خواب عمیق، خاطرات کوتاه‌مدت به حافظهٔ بلندمدت منتقل می‌شوند.",
            "کم‌خوابی مزمن تمرکز و یادگیری را کاهش می‌دهد.",
        ],
    ),
]
FORMS = [
    (
        "تنظیمات شبکه",
        [
            ("نام شبکه", "Home-WiFi-5G"),
            ("وضعیت", "متصل"),
            ("نشانی IP", "192.168.1.24"),
            ("رمزنگاری", "WPA3"),
        ],
    ),
    (
        "رسید پرداخت",
        [
            ("مبلغ", "۲۵۰٬۰۰۰ تومان"),
            ("شمارهٔ پیگیری", "۹۰۱۲۳۴۵۶۷"),
            ("تاریخ", "۱۴۰۴/۰۸/۱۵"),
            ("پذیرنده", "کتاب‌فروشی چشمه"),
        ],
    ),
    (
        "مشخصات سفارش",
        [
            ("کالا", "هدفون بی‌سیم مدل QC45"),
            ("تعداد", "۱"),
            ("وضعیت ارسال", "تحویل پست شد"),
            ("شهر مقصد", "شیراز"),
        ],
    ),
    (
        "پیش‌بینی هوا",
        [
            ("تهران", "نیمه‌ابری ۱۲ درجه"),
            ("تبریز", "برفی ۲- درجه"),
            ("اهواز", "آفتابی ۲۳ درجه"),
            ("رشت", "بارانی ۱۰ درجه"),
        ],
    ),
]
CODE = [
    [
        "def load_model(path):",
        "    model = torch.load(path)",
        "    return model.eval()",
        "RuntimeError: CUDA out of memory",
    ],
    ["docker compose up -d", "Error: port 5432 already in use", "sudo systemctl stop postgresql"],
    [
        "SELECT name, price FROM products",
        "WHERE stock > 0 ORDER BY price;",
        "42 rows returned in 18 ms",
    ],
    [
        "git rebase origin/main",
        "CONFLICT (content): Merge conflict",
        "Automatic merge failed; fix conflicts",
    ],
]


def line(text: str, style: str = "") -> str:
    return f'<div class="t" style="{style}">{html.escape(text)}</div>'


def bodies() -> list[tuple[str, str, bool]]:
    """(name, html, dark) for every screenshot."""
    out = []
    for i, chat in enumerate(CHATS):
        for dark in (False, True):
            colours = ("#2b5278", "#182533") if dark else ("#d9fdd3", "#ffffff")
            rows = "".join(
                f'<div style="display:flex;justify-content:{"flex-start" if k % 2 else "flex-end"};margin:10px">'
                f'<div style="background:{colours[k % 2]};padding:8px 14px;border-radius:14px">{line(text)}</div></div>'
                for k, text in enumerate(chat)
            )
            out.append((f"chat{i}-{'dark' if dark else 'light'}", rows, dark))
    for i, (title, paragraphs) in enumerate(ARTICLES):
        body = line(title, "font-size:1.7em;font-weight:bold;margin-bottom:14px") + "".join(
            line(p, "margin:10px 0") for p in paragraphs
        )
        side = '<div style="width:200px;height:260px;background:linear-gradient(#7aa,#357);margin:20px"></div>'
        out.append(
            (
                f"article{i}",
                f'<div style="display:flex">{side}<div style="margin:20px">{body}</div></div>',
                False,
            )
        )
    for i, (title, fields) in enumerate(FORMS):
        rows = "".join(
            '<div style="display:flex;justify-content:space-between;border-bottom:1px solid #8884;padding:9px 24px">'
            f"{line(k, 'opacity:.75')}{line(v)}</div>"
            for k, v in fields
        )
        out.append(
            (f"form{i}", line(title, "font-size:1.3em;padding:16px 24px") + rows, i % 2 == 1)
        )
    for i, code in enumerate(CODE):
        rows = "".join(line(c, "font-family:DejaVu Sans Mono;white-space:pre") for c in code)
        out.append((f"code{i}", f'<div dir="ltr" style="padding:20px">{rows}</div>', i % 2 == 0))
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    truth = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
        page = browser.new_page(viewport={"width": 900, "height": 420})
        for n, (name, body, dark) in enumerate(bodies()):
            for size in (13, 18):
                font = FONTS[n % len(FONTS)]
                page.set_content(
                    f'<html dir="rtl"><body style="margin:0;font:{size}px/1.7 \'{font}\';'
                    f'background:{"#0e1621" if dark else "#f4f5f7"};color:{"#eee" if dark else "#1a1a1a"}">{body}</body></html>'
                )
                file = f"{name}-{size}px.png"
                page.screenshot(path=OUT / file)
                truth[file] = page.eval_on_selector_all(".t", "els => els.map(e => e.textContent)")
        browser.close()
    (OUT / "truth.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"{len(truth)} screenshots in {OUT}")


if __name__ == "__main__":
    main()
