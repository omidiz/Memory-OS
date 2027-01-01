import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from memory_os import db, library
from memory_os.ingest import browsers
from memory_os.ingest.scanner import read_histories
from memory_os.search import categories, service

NOW = datetime.now().replace(microsecond=0)


def microseconds(time, start):
    return int((datetime.fromtimestamp(time.timestamp()).astimezone().timestamp()) * 1e6) + int(
        (datetime(1970, 1, 1) - start).total_seconds() * 1e6
    )


def chrome(path, pages):
    """pages: (address, title, when)"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DROP TABLE IF EXISTS urls")
        conn.execute(
            "CREATE TABLE urls (id INTEGER PRIMARY KEY, url, title, last_visit_time, hidden DEFAULT 0)"
        )
        conn.executemany(
            "INSERT INTO urls (url, title, last_visit_time) VALUES (?, ?, ?)",
            [(u, t, microseconds(when, datetime(1601, 1, 1))) for u, t, when in pages],
        )
    return path


def firefox(path, pages):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DROP TABLE IF EXISTS moz_places")
        conn.execute("CREATE TABLE moz_places (url, title, last_visit_date, hidden DEFAULT 0)")
        conn.executemany(
            "INSERT INTO moz_places (url, title, last_visit_date) VALUES (?, ?, ?)",
            [(u, t, microseconds(when, datetime(1970, 1, 1))) for u, t, when in pages],
        )
    return path


def safari(path, pages):
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE history_items (id INTEGER PRIMARY KEY, url)")
        conn.execute("CREATE TABLE history_visits (history_item, title, visit_time)")
        for i, (url, title, when) in enumerate(pages):
            conn.execute("INSERT INTO history_items VALUES (?, ?)", (i, url))
            seconds = microseconds(when, datetime(2001, 1, 1)) / 1e6
            conn.execute("INSERT INTO history_visits VALUES (?, ?, ?)", (i, title, seconds))
    return path


PAGES = [
    ("https://cats.example.com/food?utm_source=mail&id=7#top", "(3) غذای گربه", NOW),
    ("https://www.news.example/بیمه", "بیمه خودرو", NOW - timedelta(days=100)),
    ("http://localhost:8000/", "برنامهٔ خودم", NOW),
    ("chrome://settings", "تنظیمات", NOW),
    ("https://empty.example/", "", NOW),
]


@pytest.fixture
def browser(tmp_path, monkeypatch):
    """Chrome and Firefox of a person, wherever this system keeps them."""
    chromes, foxes = tmp_path / "chrome", tmp_path / "firefox"
    monkeypatch.setattr(browsers, "_chromium", lambda home: [("Chrome", chromes)])
    monkeypatch.setattr(browsers, "_firefox", lambda home: [foxes])
    monkeypatch.setattr(browsers.Path, "home", lambda: tmp_path)  # no Safari there
    return chrome(chromes / "Default/History", PAGES), foxes / "a.default/places.sqlite"


@pytest.fixture
def conn(engine):
    with closing(engine.connect()) as conn:
        yield conn


def urls(conn):
    return {row["path"] for row in conn.execute("SELECT path FROM locations")}


CATS, NEWS = "https://cats.example.com/food?id=7", "https://www.news.example/بیمه"


@pytest.mark.parametrize(
    ("make", "name"), [(chrome, "History"), (firefox, "places.sqlite"), (safari, "History.db")]
)
def test_reading_each_browser(tmp_path, make, name):
    private = tmp_path / "private"
    (private / f"{browsers.COPY}old").mkdir(parents=True)
    visits = browsers.read(make(tmp_path / name, PAGES), private)
    assert {url: (v.title, v.time) for url, v in visits.items()} == {
        CATS: ("غذای گربه", NOW),
        NEWS: ("بیمه خودرو", NOW - timedelta(days=100)),
    }
    assert list(private.iterdir()) == []  # no copy stays behind


def test_reading_while_the_browser_is_writing(tmp_path):
    path = chrome(tmp_path / "History", PAGES[:1])
    with closing(sqlite3.connect(path, isolation_level=None)) as writer:
        writer.execute("PRAGMA journal_mode = WAL")
        writer.execute("UPDATE urls SET title = 'تازه'")  # still in the log
        writer.execute("BEGIN EXCLUSIVE")
        assert [v.title for v in browsers.read(path, tmp_path).values()] == ["تازه"]


def test_nothing_is_read_unless_switched_on(engine, conn, browser):
    engine.index()
    assert urls(conn) == set()
    [found] = library.histories(conn)
    assert (found["name"], found["on"]) == ("Chrome", False)
    with pytest.raises(ValueError, match="not_a_history"):
        library.add_history(conn, engine.paths.db)


def test_finding_a_page(engine, conn, browser, pictures, draw):
    draw(pictures / "a.png", "قرمز")
    library.add_folder(conn, engine.paths, pictures)
    library.add_history(conn, browser[0])
    engine.index()
    assert urls(conn) - {str(pictures / "a.png")} == {CATS, NEWS}
    hit = service.search(conn, engine, "پیشی").hits[0]
    page = library.describe(conn, hit.asset_id)
    assert (page["kind"], page["name"], page["paths"]) == ("page", "غذای گربه", [CATS])
    assert page["taken_at"] == NOW.isoformat()
    assert service.search(conn, engine, "cats").hits[0].by_text  # from the address
    assert service.search(conn, engine, "سایتی که درباره گربه بود").query.kind == "page"
    # Pages do not get in between the files while looking around, and only files are counted.
    assert len(service.recent(conn, service.Filter(), 10)) == 1
    assert len(service.recent(conn, service.Filter(kind="page"), 10)) == 2
    assert sum(m["count"] for m in service.timeline(conn, service.Filter())) == 1
    assert library.counts(conn)["done"] == 1
    assert len(service.similar_to(conn, engine, hit.asset_id)) == 1
    only_pages = service.search(conn, engine, "پیشی", only=service.Filter(kind="page")).hits
    assert only_pages[0].asset_id == hit.asset_id
    assert 1 not in {h.asset_id for h in only_pages}
    only_files = service.Filter(pages=False)
    assert {h.asset_id for h in service.search(conn, engine, "پیشی", only=only_files).hits} == {1}


def test_a_page_is_no_receipt(engine, conn, browser):
    chrome(browser[0], [("https://a.example/", " ".join(categories._RECEIPT), NOW)])
    library.add_history(conn, browser[0])
    engine.index()
    assert urls(conn)
    assert categories._receipts(conn) == set()


def test_deleting_in_the_browser(engine, conn, browser):
    path, _ = browser
    other = ("https://other.example/", "چیز دیگر", NOW)
    chrome(path, [*PAGES, other])
    library.add_history(conn, path)
    read_histories(conn, engine.paths)
    chrome(path, [other])  # one deleted by the person, one dropped for its age
    read_histories(conn, engine.paths)
    assert urls(conn) == {NEWS, other[0]}
    path.write_bytes(b"damaged")
    read_histories(conn, engine.paths)
    assert urls(conn) == {NEWS, other[0]}
    assert library.histories(conn)[0]["error"]
    path.unlink()
    chrome(path, [])  # everything cleared
    read_histories(conn, engine.paths)
    assert urls(conn) == set()
    assert conn.execute("SELECT count(*) FROM part_text").fetchone()[0] == 0


def test_a_page_that_changes(engine, conn, browser):
    path, _ = browser
    library.add_history(conn, path)
    engine.index()
    before = engine.text_embedder.embedded
    later = NOW + timedelta(minutes=5)
    chrome(path, [(CATS, "(4) غذای گربه", later), (CATS + "&page=2", "غذای گربه", NOW), PAGES[1]])
    read_histories(conn, engine.paths)
    engine.index()
    assert engine.text_embedder.embedded == before  # the same page under two addresses
    page = library.describe(conn, service.search(conn, engine, "پیشی").hits[0].asset_id)
    assert page["paths"] == [CATS, CATS + "&page=2"]
    assert page["taken_at"] == later.isoformat()
    chrome(path, [(CATS, "ماشین", later), PAGES[1]])
    read_histories(conn, engine.paths)
    assert [
        library.describe(conn, i)["name"]
        for i in service.recent(conn, service.Filter(kind="page"), 9)
    ] == [
        "ماشین",
        "بیمه خودرو",
    ]


def test_two_browsers(engine, conn, browser):
    path, fox = browser
    firefox(fox, [(CATS, "غذای گربه", NOW - timedelta(days=1))])
    for history in browser:
        library.add_history(conn, history)
    read_histories(conn, engine.paths)
    assert {b["name"]: b["pages"] for b in library.histories(conn)} == {"Chrome": 2, "Firefox": 0}
    library.remove_history(conn, engine.paths, path)
    assert urls(conn) == set()
    read_histories(conn, engine.paths)
    assert urls(conn) == {CATS}  # still known from the other one
    library.add_history(conn, path)
    read_histories(conn, engine.paths)
    chrome(path, [PAGES[1]])
    read_histories(conn, engine.paths)
    assert urls(conn) == {CATS, NEWS}


def test_forgetting_a_page(engine, conn, browser):
    path, _ = browser
    library.add_history(conn, path)
    engine.index()
    cats = service.search(conn, engine, "پیشی").hits[0].asset_id
    library.forget_assets(conn, engine.paths, [cats])
    chrome(path, [*PAGES, (CATS + "&again=1", "غذای گربه", NOW), (CATS, "عنوان تازه", NOW)])
    read_histories(conn, engine.paths)
    assert urls(conn) == {NEWS}
    assert "cats.example" not in "".join(library.excluded(conn))


def test_forgetting_a_site(engine, conn, browser):
    path, _ = browser
    chrome(path, [*PAGES, ("https://notexample.com/", "سایت دیگر", NOW)])
    library.add_history(conn, path)
    read_histories(conn, engine.paths)
    assert library.forget_site(conn, engine.paths, "https://www.Example.com/x") == 1
    read_histories(conn, engine.paths)
    assert urls(conn) == {NEWS, "https://notexample.com/"}
    assert library.forgotten_sites(conn) == ["example.com"]
    assert library.allow_site(conn, "example.com")
    read_histories(conn, engine.paths)
    assert CATS in urls(conn)
    for bad in ("", "com", "two words.com"):
        with pytest.raises(ValueError, match="not_a_site"):
            library.forget_site(conn, engine.paths, bad)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://a.example/x?fbclid=1&q=%D8%B3", "https://a.example/x?q=%D8%B3"),
        ("https://a.example/x?q=a+b", "https://a.example/x?q=a+b"),
        ("https://me:secret@a.example/", "https://a.example/"),
        ("https://a.example/#/inbox", "https://a.example/#/inbox"),
        ("https://a.example/#part", "https://a.example/"),
        ("http://127.0.0.1:8765/?token=abc", None),
        ("http://[::1]/", None),
        ("http://[broken/", None),
        ("javascript:alert(1)", None),
        ("file:///home/me/a.pdf", None),
    ],
)
def test_addresses(url, expected):
    assert browsers.clean(url) == expected


def test_words_of_an_address():
    url = "https://www.example.com/recipes/ghormeh-sabzi/%D8%BA%D8%B0%D8%A7/a81f3c.html?q=1"
    assert browsers.words_of(url) == "example.com recipes ghormeh sabzi غذا"


def test_where_browsers_keep_their_history(tmp_path, monkeypatch):
    monkeypatch.setattr(browsers.sys, "platform", "linux")
    config = tmp_path / ".config"
    for name in ("Default", "Profile 1", "System Profile"):
        chrome(config / "google-chrome" / name / "History", [])
    chrome(config / "opera/History", [])
    firefox(tmp_path / ".mozilla/firefox/x.default/places.sqlite", [])
    assert [p.name for p in browsers.profiles(tmp_path)] == [
        "Chrome",
        "Chrome, Profile 1",
        "Opera",
        "Firefox",
    ]


def test_an_index_from_version_4_is_upgraded(tmp_path):
    path = tmp_path / "a.db"
    schema = (Path(__file__).parent / "data/schema_v4.sql").read_text(encoding="utf-8")
    with closing(sqlite3.connect(path)) as old, old:
        old.executescript(schema)
        old.execute(
            """INSERT INTO assets (id, sha256, kind, status, taken_at, date_source, seconds)
               VALUES (7, 'x', 'audio', 'done', '2026-01-01T00:00:00', 'mtime', 12.5)"""
        )
        old.execute("INSERT INTO locations VALUES ('/a.ogg', 7, 1, 1)")
        old.execute(
            "INSERT INTO parts (asset_id, text, times, spoken) VALUES (7, 'سلام', '[0]', 1)"
        )
        old.execute("INSERT INTO corrections VALUES (7, 'food', 1)")
    with closing(db.connect(path)) as conn, closing(db.connect(tmp_path / "new.db")) as new:
        shape = "SELECT type, name, tbl_name FROM sqlite_master ORDER BY 1, 2"
        assert [*map(tuple, conn.execute(shape))] == [*map(tuple, new.execute(shape))]
        item = library.describe(conn, 7)
        assert (item["seconds"], item["text"], item["paths"]) == (12.5, "سلام", ["/a.ogg"])
        assert conn.execute("SELECT count(*) FROM corrections").fetchone()[0] == 1
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_many_pages_do_not_bury_a_file(engine, conn, browser, pictures):
    (pictures / "note.md").write_text("نگهداری پیشی", encoding="utf-8")
    library.add_folder(conn, engine.paths, pictures)
    chrome(browser[0], [(f"https://a.example/{i}", f"گربه شماره {i}", NOW) for i in range(1100)])
    library.add_history(conn, browser[0])
    engine.index()
    hits = service.search(conn, engine, "گربه").hits  # all mean the same, only pages have the word
    assert "note.md" in [library.describe(conn, h.asset_id)["name"] for h in hits]
