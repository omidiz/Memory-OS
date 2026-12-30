"""Understand time in a query: "چند ماه پیش", "پارسال تابستون", "اسفند ۱۴۰۳", "last week".

Rules, not a language model: fast, offline and predictable. A month or season name counts as a date only when
something else says so (a year, "پارسال", the word "ماه"), because بهار, مهر or تیر are ordinary words too.
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

import jdatetime

from memory_os.text_fa import ZWNJ, fold


@dataclass(frozen=True)
class Period:
    start: date
    end: date  # inclusive


# Same length as the original, so a match can be cut out of the original text.
_SAME_LENGTH = str.maketrans(
    {
        **{chr(0x06F0 + d): str(d) for d in range(10)},
        **{chr(0x0660 + d): str(d) for d in range(10)},
        "ي": "ی", "ك": "ک", "آ": "ا", "أ": "ا", "إ": "ا", ZWNJ: " ",
    }
)  # fmt: skip

_MONTHS = [
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "ابان",
    "اذر",
    "دی",
    "بهمن",
    "اسفند",
]
_MONTH = {name: i for i, name in enumerate(_MONTHS, 1)}
_SEASON = {"بهار": 1, "تابستان": 4, "تابستون": 4, "پاییز": 7, "زمستان": 10, "زمستون": 10}
_NUMBER = {
    "یک": 1, "یه": 1, "دو": 2, "سه": 3, "چهار": 4, "پنج": 5, "شش": 6, "شیش": 6, "هفت": 7, "هشت": 8, "نه": 9, "ده": 10,
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
}  # fmt: skip
_UNIT_DAYS = {
    "روز": 1, "هفته": 7, "ماه": 30, "سال": 365,
    "day": 1, "week": 7, "month": 30, "year": 365,
}  # fmt: skip
_FEW = {
    1: (2, 14),
    7: (10, 60),
    30: (45, 365),
    365: (548, 2920),
}  # what "چند" may mean, in days ago

_AGO = r"(?:پیش|قبل)"
_LAST = r"(?:پیش|قبل|گذشته|قبلی)"
_UNIT = r"(روز|هفته|ماه|سال)"
_MONTH_RE = "(" + "|".join(_MONTHS) + ")"
_SEASON_RE = "(" + "|".join(_SEASON) + ")"
_JYEAR = r"(1[34]\d\d)"
_REL_YEAR = r"(امسال|پارسال|پیرارسال|سال (?:پیش|قبل|گذشته))"


def extract_period(query: str, today: date) -> tuple[Period | None, str]:
    """The period a query talks about, and the query without those words."""
    text = query.translate(_SAME_LENGTH).lower()
    for pattern, resolve in _RULES:
        for match in pattern.finditer(text):
            try:
                period = resolve(match, today)
            except ValueError:  # 31 Mehr, month 13, ...
                continue
            rest = f"{query[: match.start()]} {query[match.end() :]}"
            return period, " ".join(rest.split())
    return None, query


def jalali_months(year: int, first: int = 1, last: int = 12) -> Period:
    """Whole Jalali months ``first`` to ``last``."""
    start = jdatetime.date(year, first, 1).togregorian()
    after = jdatetime.date(year + 1, 1, 1) if last == 12 else jdatetime.date(year, last + 1, 1)
    return Period(start, after.togregorian() - timedelta(days=1))


def _this_jalali(today: date) -> jdatetime.date:
    return jdatetime.date.fromgregorian(date=today)


def _relative_year(word: str, today: date) -> int:
    back = {"امسال": 0, "پیرارسال": 2}.get(word, 1)
    return _this_jalali(today).year - back


def _full_date(match: re.Match, today: date) -> Period:
    year, month, day = (int(g) for g in match.groups())
    if year < 1500:
        found = jdatetime.date(year, month, day).togregorian()
    else:
        found = date(year, month, day)
    return Period(found, found)


def _day_month(match: re.Match, today: date) -> Period:
    day, month = int(match[1]), _MONTH[match[2]]
    if match[3]:
        found = jdatetime.date(int(match[3]), month, day).togregorian()
    else:  # the latest one that is not in the future
        year = _this_jalali(today).year
        found = jdatetime.date(year, month, day).togregorian()
        if found > today:
            found = jdatetime.date(year - 1, month, day).togregorian()
    return Period(found, found)


def _month(match: re.Match, today: date) -> Period:
    month = _MONTH[match[1]]
    return jalali_months(int(match[2]), month, month)


def _latest_month(match: re.Match, today: date) -> Period:
    now, month = _this_jalali(today), _MONTH[match[1]]
    return jalali_months(now.year if month <= now.month else now.year - 1, month, month)


def _part_of_relative_year(part: int, year: int) -> Callable[[re.Match, date], Period]:
    def resolve(match: re.Match, today: date) -> Period:
        name, jalali_year = match[part], _relative_year(match[year], today)
        if name in _MONTH:
            return jalali_months(jalali_year, _MONTH[name], _MONTH[name])
        return jalali_months(jalali_year, _SEASON[name], _SEASON[name] + 2)

    return resolve


def _season(match: re.Match, today: date) -> Period:
    first = _SEASON[match[1]]
    return jalali_months(int(match[2]), first, first + 2)


def _last_season(match: re.Match, today: date) -> Period:
    now, first = _this_jalali(today), _SEASON[match[1]]
    return jalali_months(now.year if first + 2 < now.month else now.year - 1, first, first + 2)


def _count_ago(match: re.Match, today: date) -> Period:
    count, unit = match[1], _UNIT_DAYS[match[2]]
    if count in ("چند", "few", "a few", "several"):
        near, far = _FEW[unit]
    else:
        number = int(count) if count.isdigit() else _NUMBER[count]
        if unit == 1:
            near = far = number
        else:  # "three months ago" is never exact
            near, far = int(unit * (number - 0.5)), int(unit * (number + 0.5))
        if far > 36500:
            raise ValueError(number)
    return Period(today - timedelta(days=far), today - timedelta(days=near))


def _days(first: int, last: int) -> Callable[[re.Match, date], Period]:
    return lambda _, today: Period(today - timedelta(days=first), today - timedelta(days=last))


def _week(back: int) -> Callable[[re.Match, date], Period]:
    def resolve(_: re.Match, today: date) -> Period:  # Persian weeks start on Saturday
        start = today - timedelta(days=(today.weekday() + 2) % 7 + 7 * back)
        return Period(start, start + timedelta(days=6))

    return resolve


def _jalali_month(back: int) -> Callable[[re.Match, date], Period]:
    def resolve(_: re.Match, today: date) -> Period:
        now = _this_jalali(today)
        year, month = (now.year, now.month - back) if now.month > back else (now.year - 1, 12)
        return jalali_months(year, month, month)

    return resolve


def _gregorian_year(match: re.Match, _: date) -> Period:
    return Period(date(int(match[1]), 1, 1), date(int(match[1]), 12, 31))


def _last_gregorian_month(_: re.Match, today: date) -> Period:
    year, month = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    return Period(date(year, month, 1), date(year, month, monthrange(year, month)[1]))


# The first rule that matches wins, so longer expressions come first.
_RULES: list[tuple[re.Pattern, Callable[[re.Match, date], Period]]] = [
    (re.compile(rf"(?<!\w)(?:{pattern})(?!\w)"), resolve)
    for pattern, resolve in [
        (r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", _full_date),
        (rf"(\d{{1,2}}) {_MONTH_RE}(?: ماه)?(?: (?:سال )?{_JYEAR})?", _day_month),
        (rf"{_MONTH_RE}(?: ماه)? (?:سال )?{_JYEAR}", _month),
        (rf"{_SEASON_RE} (?:سال )?{_JYEAR}", _season),
        (
            rf"(?:{_MONTH_RE[:-1]}|{_SEASON_RE[1:]})(?: ماه)? {_REL_YEAR}",
            _part_of_relative_year(1, 2),
        ),
        (
            rf"{_REL_YEAR} (?:{_MONTH_RE[:-1]}|{_SEASON_RE[1:]})(?: ماه)?",
            _part_of_relative_year(2, 1),
        ),
        (rf"{_SEASON_RE} {_LAST}", _last_season),
        (rf"{_MONTH_RE} ماه(?: {_LAST})?", _latest_month),
        (
            rf"(\d{{1,3}}|چند|{'|'.join(w for w in _NUMBER if not w.isascii())}) ?{_UNIT} {_AGO}",
            _count_ago,
        ),
        (
            r"(\d{1,3}|a few|few|several|an?|one|two|three|four|five|six) (day|week|month|year)s? ago",
            _count_ago,
        ),
        (r"امروز|today", _days(0, 0)),
        (r"دیروز|دیشب|yesterday", _days(1, 1)),
        (r"پریروز|پریشب", _days(2, 2)),
        (r"این هفته|this week", _week(0)),
        (rf"هفته(?:ٔ|ی| ی)? {_LAST}|last week", _week(1)),
        (r"این ماه", _jalali_month(0)),
        (rf"ماه {_LAST}", _jalali_month(1)),
        (r"last month", _last_gregorian_month),
        (
            r"last year",
            lambda _, today: Period(date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)),
        ),
        (_REL_YEAR, lambda match, today: jalali_months(_relative_year(match[1], today))),
        (rf"سال {_JYEAR}", lambda match, _: jalali_months(int(match[1]))),
        (r"(?:سال|in) ((?:19|20)\d\d)", _gregorian_year),
    ]
]

assert all(fold(name) == name for name in _MONTHS)
