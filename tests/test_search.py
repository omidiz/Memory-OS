from datetime import date

import pytest

from memory_os import library
from memory_os.query_dates import Period
from memory_os.search.fusion import fuse
from memory_os.search.service import search, similar_to

TODAY = date(2026, 12, 30)


@pytest.fixture
def conn(engine, pictures, draw):
    draw(pictures / "2026-09-01 receipt.png", "قرمز", "رسید پرداخت\nمبلغ ۲۵۰٬۰۰۰ تومان")
    draw(pictures / "2024-02-01 receipt.png", "آبی", "رسید پرداخت بانک")
    draw(pictures / "2026-12-29 forest.png", "سبز")
    draw(pictures / "2025-07-10 neurons.png", "آبی", "ارتباط نورون‌ها در مغز")
    conn = engine.connect()
    library.add_folder(conn, engine.paths, pictures)
    engine.index()
    yield conn
    conn.close()


def names(conn, ids):
    return [
        conn.execute("SELECT path FROM locations WHERE asset_id = ?", (i,))
        .fetchone()[0]
        .rsplit("/")[-1]
        .rsplit("\\")[-1][:-4]
        for i in ids
    ]


def find(conn, engine, text, **options):
    results = search(conn, engine.vectors, engine.embedder, text, today=TODAY, **options)
    return names(conn, [h.asset_id for h in results.hits]), results


def test_words_in_the_image_win(conn, engine):
    found, results = find(conn, engine, "نورون")
    assert found[0] == "2025-07-10 neurons"
    assert results.hits[0].by_text and results.hits[0].matched == ("نورون",)


def test_arabic_keyboard_and_digits(conn, engine):
    assert find(conn, engine, "رسيد 250")[0][0] == "2026-09-01 receipt"


def test_appearance_is_found_without_any_text(conn, engine):
    found, results = find(conn, engine, "منظره سبز")
    assert found[0] == "2026-12-29 forest"
    assert not results.hits[0].by_text


def test_a_period_in_the_query_prefers_but_does_not_hide(conn, engine):
    found, _ = find(conn, engine, "رسید پرداخت چند سال پیش")
    assert found[0] == "2024-02-01 receipt"
    assert "2026-09-01 receipt" in found


def test_the_date_filter_hides(conn, engine):
    only = Period(date(2026, 9, 1), date(2026, 9, 1))
    assert find(conn, engine, "رسید", only=only)[0] == ["2026-09-01 receipt"]


def test_only_a_period(conn, engine):
    assert find(conn, engine, "عکس‌های دیروز")[0][0] == "2026-12-29 forest"
    assert find(conn, engine, "دیروز")[0] == ["2026-12-29 forest"]


def test_query_syntax_cannot_break_the_keyword_index(conn, engine):
    for text in ['"', "NEAR(", "رسید AND OR NOT *", "body:x", "-", "🙂"]:
        find(conn, engine, text)


def test_similar(conn, engine):
    [neurons] = [
        r[0] for r in conn.execute("SELECT asset_id FROM locations WHERE path LIKE '%neurons%'")
    ]
    found = names(conn, similar_to(conn, engine.vectors, neurons))
    assert found[0] == "2024-02-01 receipt" and "2025-07-10 neurons" not in found


def test_fusion_rewards_agreement():
    scores = fuse([([1, 2, 3], 1.0), ([3, 4], {3: 1.0, 4: 1.0})])
    assert max(scores, key=scores.get) == 3


def test_new_and_forgotten_images_while_running(conn, engine, pictures, draw):
    assert "2026-12-29 forest" in find(conn, engine, "سبز")[0]
    draw(pictures / "2026-12-30 garden.png", "سبز")
    engine.index()
    assert "2026-12-30 garden" in find(conn, engine, "سبز")[0]
    library.forget_path(conn, engine.paths, pictures / "2026-12-30 garden.png")
    draw(pictures / "2026-12-30 sea.png", "آبی")  # must not be taken for the forgotten one
    engine.index()
    assert find(conn, engine, "سبز")[0][0] == "2026-12-29 forest"
    assert find(conn, engine, "سبز")[0][-1] != "2026-12-29 forest"


def test_one_shared_word_does_not_beat_a_similar_picture(conn, engine):
    found, _ = find(conn, engine, "چمن سبز پهناور کنار رودخانه بانک")  # "بانک" is on a receipt
    assert found[0] == "2026-12-29 forest"
