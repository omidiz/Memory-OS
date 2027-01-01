import shutil
import sqlite3
import zipfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from memory_os import db, library
from memory_os.ingest import chunks, documents
from memory_os.ingest.pdf_text import _Letter, _lines
from memory_os.search.service import Filter, search, similar_to

DATA = Path(__file__).parent / "data"


@pytest.fixture
def conn(engine, pictures):
    conn = engine.connect()
    library.add_folder(conn, engine.paths, pictures)
    yield conn
    conn.close()


def docx(path: Path, *paragraphs: str) -> Path:
    namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="{namespace}"><w:body>{body}</w:body></w:document>',
        )
    return path


def scanned(path: Path, engine, *texts: str) -> Path:
    """A PDF of pictures. The OCR stand-in knows a page by its size."""
    pages = [Image.new("RGB", (300 + 10 * i, 400), "white") for i in range(len(texts))]
    pages[0].save(path, save_all=True, append_images=pages[1:], resolution=72)
    for page, text in zip(pages, texts, strict=True):
        engine.ocr.texts[(2 * page.width, 2 * page.height)] = text
    return path


def find(conn, engine, text, **options):
    found = []
    for hit in search(conn, engine, text, **options).hits:
        path = conn.execute(
            "SELECT path FROM locations WHERE asset_id = ?", (hit.asset_id,)
        ).fetchone()[0]
        page = conn.execute("SELECT page FROM parts WHERE id = ?", (hit.part_id,)).fetchone()
        found.append((Path(path).name, page and page[0]))
    return found


def test_every_kind_of_document_is_found_at_its_page(engine, conn, pictures):
    shutil.copy(DATA / "persian.pdf", pictures / "text.pdf")
    engine.ocr.texts.clear()
    scanned(pictures / "scan.pdf", engine, "صفحهٔ اول", "رسید داروخانه", "پایان")
    docx(pictures / "letter.docx", "سلام", "گزارش زمستان")
    (pictures / "note.md").write_text("# خرید\nنان و پنیر", encoding="utf-8")
    (pictures / "old.txt").write_bytes(
        "فهرست مهمان‌ها".replace("\u200c", " ").replace("ی", "ي").encode("cp1256")
    )
    engine.index()
    assert library.counts(conn) == {"pending": 0, "done": 5, "failed": 0, "pages": 0}
    assert find(conn, engine, "دوپامین سروتونین")[0] == ("text.pdf", 2)
    assert find(conn, engine, "قرارداد اجاره")[0] == ("text.pdf", 1)
    assert find(conn, engine, "داروخانه")[0] == ("scan.pdf", 2)
    assert find(conn, engine, "گزارش زمستان")[0] == ("letter.docx", None)
    assert find(conn, engine, "پنیر")[0] == ("note.md", None)
    assert find(conn, engine, "فهرست مهمان")[0] == ("old.txt", None)


def test_persian_pdf_text_is_in_reading_order():
    with documents.open_pdf(DATA / "persian.pdf") as pdf:
        text = documents.page_text(pdf[0])
    assert text.splitlines() == [
        "قرارداد اجاره",
        "تاریخ ۱۴۰۴/۰۸/۱۵ و مدل QC45 با قیمت ۲۵۰٬۰۰۰ تومان (تقریبی).",
    ]


def test_columns_are_read_from_the_right():
    def row(text, left, height):
        return [
            _Letter(c, left + 5 * i, left + 5 * i + 5, height, 10, i) for i, c in enumerate(text)
        ]

    assert _lines(row("باب", 0, 100) + row("راد", 200, 100)) == ["دار", "باب"]


def test_a_document_is_found_by_its_meaning(engine, conn, pictures, draw):
    (pictures / "pets.txt").write_text("غذای پیشی را فراموش نکن", encoding="utf-8")
    (pictures / "garage.txt").write_text("تعویض روغن ماشین", encoding="utf-8")
    engine.index()
    assert find(conn, engine, "گربه")[0] == ("pets.txt", None)
    assert not search(conn, engine, "گربه").hits[0].by_text


def test_one_result_for_a_document_with_many_fitting_pages(engine, conn, pictures):
    scanned(pictures / "a.pdf", engine, "بیمه", "بیمه شخص ثالث", "بیمه")
    (pictures / "b.txt").write_text("بیمه", encoding="utf-8")
    engine.index()
    assert find(conn, engine, "بیمه شخص ثالث") == [("a.pdf", 2), ("b.txt", None)]


def test_filter_by_kind(engine, conn, pictures, draw):
    draw(pictures / "x.png", text="بیمه")
    (pictures / "y.txt").write_text("بیمه", encoding="utf-8")
    engine.index()
    assert find(conn, engine, "بیمه", only=Filter(kind="image")) == [("x.png", None)]
    assert find(conn, engine, "بیمه", only=Filter(kind="document")) == [("y.txt", None)]


def test_the_kind_named_in_the_request_comes_first(engine, conn, pictures, draw):
    draw(pictures / "x.png", text="بیمه")
    (pictures / "y.txt").write_text("بیمه", encoding="utf-8")
    engine.index()
    assert [name for name, _ in find(conn, engine, "یادداشت‌های امروز")] == ["y.txt", "x.png"]
    assert [name for name, _ in find(conn, engine, "عکس‌های امروز")] == ["x.png", "y.txt"]
    assert [name for name, _ in find(conn, engine, "عکس بیمه")] == ["x.png", "y.txt"]
    assert [name for name, _ in find(conn, engine, "یادداشتی درباره بیمه")] == ["y.txt", "x.png"]


def test_similar_documents(engine, conn, pictures):
    for name, text in {"a": "گربه", "b": "پیشی", "c": "ماشین"}.items():
        (pictures / f"{name}.txt").write_text(text, encoding="utf-8")
    engine.index()
    ids = {Path(r[0]).stem: r[1] for r in conn.execute("SELECT path, asset_id FROM locations")}
    assert similar_to(conn, engine, ids["a"])[0] == ids["b"]


def test_unreadable_documents_say_why(engine, conn, pictures):
    shutil.copy(DATA / "locked.pdf", pictures)
    (pictures / "bad.pdf").write_bytes(b"%PDF-1.4 nothing")
    (pictures / "bad.docx").write_bytes(b"PK")
    (pictures / "bad.txt").write_bytes(b"\x00\x01\x02")
    (pictures / "good.txt").write_text("خوب", encoding="utf-8")
    engine.index()
    reasons = {
        Path(r["path"]).name: r["error"]
        for r in conn.execute(
            "SELECT path, error FROM assets a JOIN locations l ON l.asset_id = a.id"
        )
    }
    assert (
        reasons["good.txt"] is None
        and "password" in reasons["locked.pdf"]
        and "damaged" in reasons["bad.pdf"]
    )
    assert "Word" in reasons["bad.docx"] and "text file" in reasons["bad.txt"]


def test_only_the_first_pages_of_a_huge_document_are_read(engine, conn, pictures, monkeypatch):
    monkeypatch.setattr(documents, "MAX_PAGES", 2)
    scanned(pictures / "a.pdf", engine, "یک", "دو", "سه")
    engine.index()
    assert [tuple(r) for r in conn.execute("SELECT text FROM parts ORDER BY page")] == [
        ("یک",),
        ("دو",),
    ]
    status, pages, error = conn.execute("SELECT status, pages, error FROM assets").fetchone()
    assert status == "done" and pages == 3 and "first 2 of 3" in error


def test_a_text_layer_that_differs_from_the_page_is_not_trusted(
    engine, conn, pictures, monkeypatch
):
    monkeypatch.setattr(
        documents, "page_text", lambda page: " ".join(f"نادرست{c}" for c in "ابپتجچحخدذرز")
    )
    scanned(pictures / "a.pdf", engine, " ".join(f"درست{c}" for c in "ابپتجچحخدذرز"))
    engine.index()
    assert conn.execute("SELECT text FROM parts").fetchone()[0].startswith("درست")


def test_stopping_inside_a_document_loses_nothing(engine, conn, pictures):
    scanned(pictures / "a.pdf", engine, "یک", "دو")
    calls = iter([False, False, False, True, True])
    engine._stop.is_set = lambda: next(calls)
    engine.index()
    assert (
        library.counts(conn)["pending"] == 1 and not conn.execute("SELECT * FROM parts").fetchall()
    )
    engine._stop.is_set = lambda: False
    engine.index()
    assert library.counts(conn)["done"] == 1


def test_forgetting_a_document_erases_every_page(engine, conn, pictures):
    scan = scanned(pictures / "a.pdf", engine, "zebra گربه", "yak ماشین")
    engine.index()
    vectors = [r[0] for r in conn.execute("SELECT vector FROM part_vectors")]

    def stored():
        return b"".join(p.read_bytes() for p in engine.paths.home.rglob("*") if p.is_file())

    assert len(vectors) == 2 and all(v in stored() for v in [b"zebra", b"yak", *vectors])
    library.forget_path(conn, engine.paths, scan)
    assert not any(v in stored() for v in [b"zebra", b"yak", *vectors])
    assert not list(engine.paths.thumbs.rglob("*.webp"))


def test_chunks():
    assert chunks.split(" \n\n") == []
    text = "\n".join(f"جمله {i}. " * 30 for i in range(9)) + "\n" + "x" * 5000
    parts = chunks.split(text)
    assert all(0 < len(p) <= chunks.SIZE for p in parts)
    assert sum(p.count("جمله") for p in parts) == 270


def test_an_index_from_version_1_is_upgraded(tmp_path):
    path = tmp_path / "index.db"
    old = sqlite3.connect(path)
    old.executescript((DATA / "schema_v1.sql").read_text(encoding="utf-8"))
    vector = np.ones(3, np.float32).tobytes()
    for id_, text in ((3, "رسید پرداخت"), (8, "")):
        old.execute(
            """INSERT INTO assets (id, sha256, status, taken_at, date_source, ocr_text)
               VALUES (?, ?, 'done', '2026-01-01T00:00:00', 'mtime', ?)""",
            (id_, str(id_), text),
        )
        old.execute("INSERT INTO asset_text (rowid, body) VALUES (?, ?)", (id_, text))
        old.execute(
            "INSERT INTO embeddings (asset_id, model_id, vector) VALUES (?, 'm', ?)", (id_, vector)
        )
    old.execute("PRAGMA user_version = 1")
    old.commit()
    old.close()

    run = db._run
    with pytest.MonkeyPatch.context() as patch:

        def interrupted(conn, script):
            run(conn, script)
            raise KeyboardInterrupt

        patch.setattr(db, "_run", interrupted)
        with pytest.raises(KeyboardInterrupt):
            db.connect(path)
    assert sqlite3.connect(path).execute("SELECT count(ocr_text) FROM assets").fetchone() == (2,)

    conn, new = db.connect(path), db.connect(tmp_path / "new.db")
    assert [tuple(r) for r in conn.execute("SELECT id, kind, status FROM assets")] == [
        (3, "image", "done"),
        (8, "image", "done"),
    ]
    assert [tuple(r) for r in conn.execute("SELECT asset_id, page, text FROM parts")] == [
        (3, None, "رسید پرداخت")
    ]
    assert len(conn.execute("SELECT * FROM part_text WHERE part_text MATCH 'رسید'").fetchall()) == 1
    assert len(conn.execute("SELECT * FROM embeddings").fetchall()) == 2
    names = "SELECT type, name FROM sqlite_master ORDER BY 1, 2"
    assert [tuple(r) for r in conn.execute(names)] == [tuple(r) for r in new.execute(names)]
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
