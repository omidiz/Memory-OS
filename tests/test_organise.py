import io
import shutil
import sqlite3
from datetime import date
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from memory_os import db, library
from memory_os.query_dates import Period
from memory_os.search import categories, duplicates
from memory_os.search.duplicates import close_pairs, fingerprint, same_text
from memory_os.search.service import Filter, recent, search, timeline


@pytest.fixture
def conn(engine, pictures):
    conn = engine.connect()
    library.add_folder(conn, engine.paths, pictures)
    yield conn
    conn.close()


def scene(seed: int, size=(640, 480)) -> Image.Image:
    """Big random shapes: a picture with a fingerprint of its own."""
    rng = np.random.default_rng(seed)
    image = Image.new("RGB", (640, 480), tuple(rng.integers(0, 255, 3).tolist()))
    draw = ImageDraw.Draw(image)
    for _ in range(8):
        x, y, w, h = rng.integers(0, 400, 4).tolist()
        draw.ellipse((x, y, x + w + 40, y + h + 40), fill=tuple(rng.integers(0, 255, 3).tolist()))
    return image.resize(size)


def names(conn, ids):
    sql = "SELECT path FROM locations WHERE asset_id = ? ORDER BY path"
    return [Path(conn.execute(sql, (i,)).fetchone()[0]).name for i in ids]


def test_fingerprints_survive_copying_but_tell_pictures_apart():
    original = scene(1)
    buffer = io.BytesIO()
    original.resize((200, 150)).save(buffer, "JPEG", quality=40)
    prints = np.array(
        [fingerprint(i) for i in (original, Image.open(buffer), scene(2), scene(3))], np.int64
    )
    assert close_pairs(prints).tolist() == [[0, 1]]


def test_close_pairs_across_blocks(monkeypatch):
    monkeypatch.setattr(duplicates, "BLOCK", 3)
    prints = np.random.default_rng(0).integers(-(2**63), 2**63 - 1, 10)
    prints[9] = prints[1] ^ 0b101
    assert close_pairs(prints, 2).tolist() == [[1, 9]]


def test_text_must_agree_to_the_last_digit():
    receipt = "رسید پرداخت مبلغ 250000 تومان فروشگاه رفاه".split()
    assert same_text(receipt, [*receipt[:-1], "رفاة"])
    assert not same_text(receipt, [w.replace("250000", "260000") for w in receipt])
    assert not same_text(receipt, [])
    assert not same_text(receipt, [*receipt, "خداحافظ"])
    assert same_text(["a"], ["xo", "7"])  # noise in a photo


def test_groups_of_copies(engine, conn, pictures):
    scene(1).save(pictures / "original.png")
    scene(1, (320, 240)).save(pictures / "small.png")
    scene(1).save(pictures / "sent.jpg", quality=50)
    scene(2).save(pictures / "other.png")
    shutil.copy(pictures / "other.png", pictures / "exact copy.png")  # already one asset
    engine.index()
    [group] = duplicates.groups(conn, engine.looks)
    found = names(conn, group)
    assert found[-1] == "small.png" and set(found) == {"original.png", "small.png", "sent.jpg"}
    library.forget_path(conn, engine.paths, pictures / "small.png")
    [group] = duplicates.groups(conn, engine.looks)
    assert set(names(conn, group)) == {"original.png", "sent.jpg"}


def test_screens_with_different_numbers_are_not_copies(engine, conn, pictures):
    for i, size in enumerate([(640, 480), (641, 480)]):
        scene(1, size).save(pictures / f"{i}.png")
        engine.ocr.texts[size] = f"رسید پرداخت مبلغ {i}50 تومان"
    engine.index()
    assert duplicates.groups(conn, engine.looks) == []


def test_images_from_older_indexes_get_a_fingerprint(engine, conn, pictures):
    scene(1).save(pictures / "a.png")
    engine.index()
    before = conn.execute("SELECT fingerprint FROM assets").fetchone()[0]
    conn.execute("UPDATE assets SET fingerprint = NULL")
    engine.index()
    after = conn.execute("SELECT fingerprint FROM assets").fetchone()[0]
    assert close_pairs(np.array([before, after], np.int64)).tolist() == [[0, 1]]
    assert engine.embedder.embedded == 1


def test_the_timeline_counts_persian_months(engine, conn, pictures, draw):
    draw(pictures / "2026-03-20 a.png")  # 29 Esfand 1404
    draw(pictures / "2026-03-21 b.png")  # 1 Farvardin 1405
    draw(pictures / "2026-04-20 c.png")  # 31 Farvardin
    (pictures / "2026-04-21 d.txt").write_text("متن", encoding="utf-8")
    engine.index()
    months = timeline(conn, Filter())
    assert [(m["year"], m["month"], m["count"]) for m in months] == [
        (1405, 2, 1),
        (1405, 1, 2),
        (1404, 12, 1),
    ]
    assert (months[1]["start"], months[1]["end"]) == (date(2026, 3, 21), date(2026, 4, 20))
    assert len(timeline(conn, Filter(kind="document"))) == 1
    first = months[1]
    assert names(conn, recent(conn, Filter(Period(first["start"], first["end"])), 10)) == [
        "2026-04-20 c.png",
        "2026-03-21 b.png",
    ]


def test_categories_and_corrections(engine, conn, pictures, draw, monkeypatch):
    prompts = {"nature": ["منظره سبز"], "food": ["غذای قرمز"], "-things": ["چیز آبی"]}
    monkeypatch.setattr(categories, "_PROMPTS", prompts)
    draw(pictures / "tree.png", "سبز")
    draw(pictures / "soup.png", "قرمز")
    draw(pictures / "pen.png", "آبی")
    draw(pictures / "paid.png", "آبی", "رسید پرداخت\nمبلغ ۲۵۰ تومان")
    engine.index()

    def members():
        found = engine.categories.members(conn, engine.looks)
        return {name: set(names(conn, ids)) for name, ids in found.items() if ids}

    assert members() == {"nature": {"tree.png"}, "food": {"soup.png"}, "receipt": {"paid.png"}}
    ids = {Path(r[0]).name: r[1] for r in conn.execute("SELECT path, asset_id FROM locations")}
    categories.correct(conn, ids["pen.png"], "food", True)
    categories.correct(conn, ids["soup.png"], "food", False)
    assert members()["food"] == {"pen.png"}
    only = Filter(assets=frozenset(engine.categories.members(conn, engine.looks)["receipt"]))
    assert names(conn, [h.asset_id for h in search(conn, engine, "رسید", only=only).hits]) == [
        "paid.png"
    ]
    assert names(conn, [h.asset_id for h in search(conn, engine, "سبز", only=only).hits]) == [
        "paid.png"
    ]
    assert recent(conn, Filter(assets=frozenset()), 10) == []
    library.forget_path(conn, engine.paths, pictures / "pen.png")
    assert "food" not in members()


def test_an_index_from_version_2_is_upgraded(tmp_path):
    old = sqlite3.connect(tmp_path / "a.db")
    old.executescript(
        (Path(__file__).parent / "data" / "schema_v3.sql").read_text(encoding="utf-8")
    )
    old.executescript(
        "DROP TABLE corrections; ALTER TABLE assets DROP COLUMN fingerprint; PRAGMA user_version = 2"
    )
    old.close()
    conn = db.connect(tmp_path / "a.db")
    assert conn.execute("SELECT fingerprint FROM assets").fetchall() == []
    assert conn.execute("SELECT * FROM corrections").fetchall() == []
