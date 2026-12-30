from datetime import date

import pytest

from memory_os.query_dates import extract_period
from memory_os.search.query import parse

TODAY = date(2026, 12, 30)  # Wednesday, 9 Dey 1405


@pytest.mark.parametrize(
    ("query", "start", "end"),
    [
        ("امروز", "2026-12-30", "2026-12-30"),
        ("دیروز", "2026-12-29", "2026-12-29"),
        ("پریروز", "2026-12-28", "2026-12-28"),
        ("این هفته", "2026-12-26", "2027-01-01"),
        ("هفتهٔ پیش", "2026-12-19", "2026-12-25"),
        ("هفته‌ی گذشته", "2026-12-19", "2026-12-25"),
        ("این ماه", "2026-12-22", "2027-01-20"),
        ("ماه پیش", "2026-11-22", "2026-12-21"),
        ("سه ماه پیش", "2026-09-16", "2026-10-16"),
        ("۳ روز پیش", "2026-12-27", "2026-12-27"),
        ("چند ماه پیش", "2025-12-30", "2026-11-15"),
        ("امسال", "2026-03-21", "2027-03-20"),
        ("پارسال", "2025-03-21", "2026-03-20"),
        ("پارسال تابستون", "2025-06-22", "2025-09-22"),
        ("تابستان پارسال", "2025-06-22", "2025-09-22"),
        ("مهر پارسال", "2025-09-23", "2025-10-22"),
        ("پارسال مهر ماه", "2025-09-23", "2025-10-22"),
        ("زمستان گذشته", "2025-12-22", "2026-03-20"),
        ("اسفند ۱۴۰۳", "2025-02-19", "2025-03-20"),
        ("آبان ۱۴۰۴", "2025-10-23", "2025-11-21"),
        ("مهر ماه", "2026-09-23", "2026-10-22"),
        ("اسفند ماه", "2026-02-20", "2026-03-20"),
        ("سال ۱۴۰۲", "2023-03-21", "2024-03-19"),
        ("سال 2024", "2024-01-01", "2024-12-31"),
        ("۱۲ مرداد ۱۴۰۳", "2024-08-02", "2024-08-02"),
        ("۱۲ مرداد", "2026-08-03", "2026-08-03"),
        ("۱۳ دی", "2026-01-03", "2026-01-03"),
        ("۱۴۰۴/۰۸/۱۵", "2025-11-06", "2025-11-06"),
        ("2025-03-04", "2025-03-04", "2025-03-04"),
        ("yesterday", "2026-12-29", "2026-12-29"),
        ("last month", "2026-11-01", "2026-11-30"),
        ("2 weeks ago", "2026-12-13", "2026-12-20"),
    ],
)
def test_periods(query, start, end):
    period, rest = extract_period(query, TODAY)
    assert (str(period.start), str(period.end)) == (start, end)
    assert rest == ""


@pytest.mark.parametrize(
    "query",
    [
        "گل‌های بهار",
        "مهر و محبت",
        "تیر و کمان",
        "ماه کامل در شب",
        "سال نو",
        "99/99/9999",
        "2025-13-45",
    ],
)
def test_ordinary_words_are_not_dates(query):
    assert extract_period(query, TODAY) == (None, query)


def test_an_impossible_day_falls_back_to_its_month():
    period, _ = extract_period("۳۱ مهر ۱۴۰۳", TODAY)
    assert (str(period.start), str(period.end)) == ("2024-09-22", "2024-10-21")


def test_the_example_from_the_project_brief():
    query = parse(
        "اون تصویری که چند ماه پیش ذخیره کرده بودم و درباره ارتباط نورون‌ها با یکدیگر بود رو پیدا کن",
        TODAY,
    )
    assert query.description == "ارتباط نورون‌ها با یکدیگر"
    assert query.keywords == ["ارتباط", "نورون", "یکدیگر"]
    assert query.period.start < date(2026, 9, 1) < query.period.end


def test_words_inside_the_description_are_kept():
    assert parse("تیر و کمان", TODAY).description == "تیر و کمان"


def test_a_query_of_only_frame_words_is_taken_literally():
    assert parse("پیدا کن", TODAY).description == "پیدا کن"


@pytest.mark.parametrize(
    ("text", "kind", "description"),
    [
        ("اون عکسی که گربه توش بود", "image", "گربه"),
        ("یادداشتی که درباره گربه بود", "document", "گربه"),
        ("سند خانه", "document", "سند خانه"),  # the word may also be what it is about
        ("گربه", None, "گربه"),
        ("عکس یا یادداشت گربه", None, "یا یادداشت گربه"),
    ],
)
def test_the_kind_of_file_in_the_request(text, kind, description):
    query = parse(text, TODAY)
    assert (query.kind, query.description) == (kind, description)
