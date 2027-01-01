"""Split a spoken-style request into what to look for and when it was.

"اون تصویری که چند ماه پیش ذخیره کرده بودم و درباره ارتباط نورون‌ها با یکدیگر بود رو پیدا کن"
-> "ارتباط نورون‌ها با یکدیگر", some months ago.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from memory_os.query_dates import Period, extract_period
from memory_os.text_fa import ZWNJ, fold, tokens

# Words about the request, not about the picture or document.
_FRAME = {
    fold(w)
    for w in """
    اون آن این یه یک همون همان که رو را بود بودم بوده بودش هست است توش داخلش توی درباره دربارهٔ درباره‌ی راجع راجب مورد
    عکس عکسی عکسو عکسم عکس‌های عکسای تصویرهای تصویر تصویری تصویرو تصاویر اسکرین‌شات اسکرین‌شاتی اسکرینشات اسکرینشاتی
    فایل فایلی سندی سندها سندهای یادداشتی یادداشت‌ها یادداشت‌های متنی pdf پی‌دی‌اف ذخیره کرده کردم گرفته گرفتم دیده دیدم داشتم پیدا پیداش کن کنی بگرد دنبال نشون نشان بده لطفا لطفاً
    برام برایم من می‌خوام می‌خواهم موضوعش
    ویدئو ویدیو ویدئویی ویدیویی ویدئوی ویدیوی ویدئوها ویدیوها ویدئوهای ویدیوهای فیلمی فیلمو کلیپی video
    ویس ویسی ویسو صوتی حرف میزد می‌زد میزدن می‌زدن می‌زدیم می‌گفت میگفت می‌گفتن می‌گفتند صحبت می‌کرد میکرد می‌کردن می‌کردند
    سایتی وبسایتی وب‌سایتی وبسایت وب‌سایت صفحه‌ای لینکی لینکش website webpage
    the a an that this photo picture image screenshot of i saved took saw about find show me please was where
    """.split()
}
_KINDS = {
    "image": """عکس عکسی عکسو عکسم عکس‌های عکسای تصویر تصویری تصویرو تصاویر تصویرهای اسکرین‌شات اسکرین‌شاتی اسکرینشات اسکرینشاتی
        photo picture image screenshot""",
    "document": "سند سندی سندها سندهای یادداشت یادداشتی یادداشتم یادداشت‌ها یادداشت‌های متن متنی نوشته جزوه pdf پی‌دی‌اف document note",
    "video": "ویدئو ویدیو ویدئویی ویدیویی ویدئوی ویدیوی ویدئوها ویدیوها ویدئوهای ویدیوهای فیلمی فیلمو کلیپی video",
    "audio": "ویس ویسی ویسو صوتی",
    "page": "سایتی وبسایتی وب‌سایتی وبسایت وب‌سایت صفحه‌ای لینکی لینکش website webpage",
}
# These say what is looked for only at the beginning: "فیلم تولد", but not "بلیت فیلم".
_LEADING = {
    fold(word): kind
    for word, kind in {
        "فیلم": "video",
        "کلیپ": "video",
        "پادکست": "audio",
        "سایت": "page",
        "لینک": "page",
    }.items()
}
_KIND_OF = {fold(word): kind for kind, words in _KINDS.items() for word in words.split()}
# Too common to mean anything as keywords, but kept for the image model, which reads the sentence.
_STOP = _FRAME | {
    fold(w)
    for w in """
    و به از با در تا برای بر یا هم های ها چه چی شد شده می
    in on at with and or to for is are
    """.split()
}
SNIPPET, SNIPPET_BEFORE = 240, 60  # characters
MIN_PREFIX = 3  # shorter keywords must match a whole word
_LINK = {"و", "از", "در", "به", "and", "from", "in", "on"}
_WORD = re.compile(rf"[\w{ZWNJ}ًٌٍَُِّْٔ]+")


@dataclass(frozen=True)
class Query:
    description: str  # for the image model
    keywords: list[str]  # folded, for the text in images
    period: Period | None
    kind: str | None = (
        None  # "image", "document", "video", "audio" or "page", if the request names one
    )


def parse(text: str, today: date) -> Query:
    period, rest = extract_period(text, today)
    words = _WORD.findall(rest)
    kinds = {_KIND_OF[fold(w)] for w in words if fold(w) in _KIND_OF}
    words = [w for w in words if fold(w) not in _FRAME]
    if len(words) > 1 and not kinds and fold(words[0]) in _LEADING:
        kinds = {_LEADING[fold(words.pop(0))]}
    while words and fold(words[0]) in _LINK:  # left over where the frame was cut off
        words.pop(0)
    while words and fold(words[-1]) in _LINK:
        words.pop()
    description = " ".join(words)
    if not description and period is None:
        description = text.strip()  # nothing but frame words: take them literally
    keywords = [t for t in dict.fromkeys(tokens(description)) if t not in _STOP]
    return Query(description, keywords, period, kinds.pop() if len(kinds) == 1 else None)


def matches(word: str, keyword: str) -> bool:
    """Whether a folded word counts as a keyword: equal, or starting with it unless it is very short."""
    return word == keyword or (len(keyword) >= MIN_PREFIX and word.startswith(keyword))


def snippet(text: str, keywords: Iterable[str]) -> list[tuple[str, bool]]:
    """The line of ``text`` with most keywords, in pieces: (piece, is a match)."""

    def pieces(line: str) -> list[tuple[str, bool]]:
        found = []
        for piece in re.split(f"({_WORD.pattern})", line):
            hit = any(matches(word, k) for word in tokens(piece) for k in keywords)
            if found and found[-1][1] == hit:
                found[-1] = (found[-1][0] + piece, hit)
            elif piece:
                found.append((piece, hit))
        return found

    keywords = list(keywords)
    lines = [pieces(line) for line in text.splitlines()]
    return _shorten(max(lines, key=lambda line: sum(hit for _, hit in line), default=[]))


def _shorten(line: list[tuple[str, bool]]) -> list[tuple[str, bool]]:
    """Lines of documents are whole paragraphs: start a little before the first match, and stop after a while."""
    if line and not line[0][1] and len(line) > 1 and len(line[0][0]) > SNIPPET_BEFORE:
        start = line[0][0].find(" ", len(line[0][0]) - SNIPPET_BEFORE)
        line = [("…" + line[0][0][start:] if start >= 0 else line[0][0], False), *line[1:]]
    short, left = [], SNIPPET
    for piece, hit in line:
        if len(piece) >= left:
            return [*short, (piece[:left].rsplit(" ", 1)[0] + "…", hit)]
        short.append((piece, hit))
        left -= len(piece)
    return short
