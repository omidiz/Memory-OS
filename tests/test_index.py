import shutil
import sqlite3

import pytest

from conftest import FakeEmbedder
from memory_os import library
from memory_os.ingest.scanner import scan
from memory_os.ingest.worker import process_pending


@pytest.fixture
def conn(engine):
    conn = engine.connect()
    yield conn
    conn.close()


def rows(conn, sql):
    return [tuple(r) for r in conn.execute(sql)]


def test_moving_a_file_keeps_its_entry(engine, conn, pictures, draw):
    a, b = pictures / "a", pictures / "b"
    picture = draw(b / "x.png")
    a.mkdir()
    library.add_folder(conn, engine.paths, a)
    library.add_folder(conn, engine.paths, b)
    engine.index()
    before = rows(conn, "SELECT id FROM assets")
    shutil.move(picture, a / "y.png")
    report = engine.index()
    assert (report.added, report.removed) == (0, 1)
    assert rows(conn, "SELECT id FROM assets") == before
    assert engine.embedder.embedded == 1


def test_copies_are_one_asset(engine, conn, pictures, draw):
    shutil.copy(draw(pictures / "x.png"), pictures / "copy.png")
    library.add_folder(conn, engine.paths, pictures)
    engine.index()
    assert rows(conn, "SELECT count(*), count(DISTINCT asset_id) FROM locations") == [(2, 1)]
    (pictures / "x.png").unlink()
    engine.index()
    assert library.counts(conn)["done"] == 1


def test_changed_and_deleted_files(engine, conn, pictures, draw):
    picture = draw(pictures / "x.png", "قرمز", "قدیمی")
    library.add_folder(conn, engine.paths, pictures)
    engine.index()
    draw(picture, "سبز", "جدید")
    engine.index()
    assert rows(conn, "SELECT text FROM parts") == [("جدید",)]
    picture.unlink()
    engine.index()
    assert rows(conn, "SELECT * FROM assets") == []
    assert not list(engine.paths.thumbs.rglob("*.webp"))


def test_a_missing_folder_does_not_empty_the_index(engine, conn, pictures, draw, tmp_path):
    draw(pictures / "x.png")
    library.add_folder(conn, engine.paths, pictures)
    engine.index()
    pictures.rename(tmp_path / "unplugged")
    report = engine.index()
    assert report.unreadable == [str(pictures)]
    assert library.counts(conn)["done"] == 1


def test_an_interrupted_run_continues(engine, conn, pictures, draw):
    for i in range(5):
        draw(pictures / f"{i}.png", text=str(i))
    library.add_folder(conn, engine.paths, pictures)
    scan(conn, engine.paths)
    calls = iter([False, False, True])
    process_pending(
        conn,
        engine.paths,
        engine.embedder,
        engine.ocr,
        engine.text_embedder,
        engine.speech,
        should_stop=lambda: next(calls),
    )
    assert library.counts(conn) == {"pending": 3, "done": 2, "failed": 0, "pages": 0}
    engine.index()
    assert library.counts(conn)["done"] == 5
    assert engine.embedder.embedded == 5


def test_a_damaged_file_does_not_stop_the_rest(engine, conn, pictures, draw):
    (pictures / "bad.png").write_bytes(b"not an image")
    draw(pictures / "good.png")
    library.add_folder(conn, engine.paths, pictures)
    engine.index()
    assert library.counts(conn) == {"pending": 0, "done": 1, "failed": 1, "pages": 0}


def test_a_new_model_re_embeds_without_reading_the_text_again(engine, conn, pictures, draw):
    draw(pictures / "x.png", text="متن")
    library.add_folder(conn, engine.paths, pictures)
    engine.index()
    engine.ocr.texts.clear()  # reading again would lose the text
    engine.embedder = FakeEmbedder("fake-2")
    engine.index()
    assert rows(conn, "SELECT model_id FROM embeddings ORDER BY 1") == [("fake-1",), ("fake-2",)]
    assert rows(conn, "SELECT text FROM parts") == [("متن",)]


def test_hidden_and_excluded_paths_are_skipped(engine, conn, pictures, draw):
    draw(pictures / ".cache" / "x.png")
    draw(pictures / "private" / "y.png")
    draw(pictures / "z.png")
    library.add_folder(conn, engine.paths, pictures)
    library.forget_path(conn, engine.paths, pictures / "private")
    engine.index()
    assert rows(conn, "SELECT path FROM locations") == [(str(pictures / "z.png"),)]


def test_forgetting_leaves_no_trace_of_the_content(engine, conn, pictures, draw):
    secret = draw(pictures / "s.png", "آبی", "گذرواژه: zebra-7781-مخفیانه")
    shutil.copy(secret, pictures / "copy.png")
    draw(pictures / "other.png", "سبز", "چیز دیگر")
    library.add_folder(conn, engine.paths, pictures)
    engine.index()
    vector = conn.execute(
        "SELECT vector FROM embeddings WHERE asset_id = (SELECT asset_id FROM locations WHERE path = ?)",
        (str(secret),),
    ).fetchone()[0]

    def stored():
        return b"".join(p.read_bytes() for p in engine.paths.home.rglob("*") if p.is_file())

    assert b"zebra" in stored() and vector in stored()
    assert library.forget_path(conn, engine.paths, secret) == 1
    data = stored()
    assert b"zebra" not in data and "مخفیانه".encode() not in data and vector not in data
    assert len(list(engine.paths.thumbs.rglob("*.webp"))) == 1
    assert secret.exists()
    engine.index()
    assert library.counts(conn)["done"] == 1  # neither it nor its copy comes back
    library.add_folder(conn, engine.paths, secret)
    engine.index()
    assert library.counts(conn)["done"] == 2


def test_purge(engine, conn, pictures, draw):
    draw(pictures / "x.png")
    library.add_folder(conn, engine.paths, pictures)
    engine.index()
    conn.close()
    library.purge(engine.paths)
    assert [p for p in engine.paths.home.rglob("*") if p.is_file()] == []


def test_the_index_cannot_watch_itself(engine, conn):
    with pytest.raises(ValueError):
        library.add_folder(conn, engine.paths, engine.paths.home.parent)


def test_an_index_from_a_newer_version_is_refused(engine, conn):
    conn.execute("PRAGMA user_version = 99")
    with pytest.raises(RuntimeError):
        engine.connect()
    assert sqlite3.connect(engine.paths.db).execute("SELECT count(*) FROM assets").fetchone() == (
        0,
    )


def test_a_failed_download_is_not_blamed_on_the_images(engine, conn, pictures, draw, monkeypatch):
    draw(pictures / "x.png")
    library.add_folder(conn, engine.paths, pictures)

    def offline():
        raise ConnectionError

    monkeypatch.setattr(engine.embedder, "download", offline)
    with pytest.raises(ConnectionError):
        engine.index()
    assert library.counts(conn) == {"pending": 1, "done": 0, "failed": 0, "pages": 0}
    monkeypatch.undo()
    engine.index()
    assert library.counts(conn)["done"] == 1


def test_forgetting_a_folder_includes_watched_folders_inside_it(engine, conn, pictures, draw):
    draw(pictures / "inner" / "x.png")
    library.add_folder(conn, engine.paths, pictures / "inner")
    engine.index()
    library.forget_path(conn, engine.paths, pictures)
    engine.index()
    assert library.folders(conn) == [] and rows(conn, "SELECT * FROM assets") == []
