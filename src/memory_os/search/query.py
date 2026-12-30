"""Split a spoken-style request into what to look for and when it was.

"اون تصویری که چند ماه پیش ذخیره کرده بودم و درباره ارتباط نورون‌ها با یکدیگر بود رو پیدا کن"
-> "ارتباط نورون‌ها با یکدیگر", some months ago.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from memory_os.query_dates import Period, extract_period
from memory_os.text_fa import ZWNJ, fold, tokens

# Words about the request, not about the picture.
_FRAME = {
    fold(w)
    for w in """
    اون آن این یه یک همون همان که رو را بود بودم بوده بودش هست است توش داخلش توی درباره دربارهٔ درباره‌ی راجع راجب مورد
    عکس عکسی عکسو عکسم عکس‌های عکسای تصویر تصویری تصویرو تصاویر اسکرین‌شات اسکرین‌شاتی اسکرینشات اسکرینشاتی
    فایل فایلی ذخیره کرده کردم گرفته گرفتم دیده دیدم داشتم پیدا پیداش کن کنی بگرد دنبال نشون نشان بده لطفا لطفاً
    برام برایم من می‌خوام می‌خواهم موضوعش
    the a an that this photo picture image screenshot of i saved took saw about find show me please was where
    """.split()
}
# Too common to mean anything as keywords, but kept for the image model, which reads the sentence.
_STOP = _FRAME | {
    fold(w)
    for w in """
    و به از با در تا برای بر یا هم های ها چه چی شد شده می
    in on at with and or to for is are
    """.split()
}
_LINK = {"و", "از", "در", "به", "and", "from", "in", "on"}
_WORD = re.compile(rf"[\w{ZWNJ}ًٌٍَُِّْٔ]+")


@dataclass(frozen=True)
class Query:
    description: str  # for the image model
    keywords: list[str]  # folded, for the text in images
    period: Period | None


def parse(text: str, today: date) -> Query:
    period, rest = extract_period(text, today)
    words = [w for w in _WORD.findall(rest) if fold(w) not in _FRAME]
    while words and fold(words[0]) in _LINK:  # left over where the frame was cut off
        words.pop(0)
    while words and fold(words[-1]) in _LINK:
        words.pop()
    description = " ".join(words)
    if not description and period is None:
        description = text.strip()  # nothing but frame words: take them literally
    keywords = [t for t in dict.fromkeys(tokens(description)) if t not in _STOP]
    return Query(description, keywords, period)
