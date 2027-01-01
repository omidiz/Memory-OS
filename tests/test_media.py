from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import av
import numpy as np
import pytest
from PIL import Image

from conftest import COLOURS, FakeEmbedder
from memory_os import db, library
from memory_os.ingest import media
from memory_os.ingest.scanner import scan
from memory_os.ingest.worker import process_pending
from memory_os.search.query import parse
from memory_os.search.service import Filter, recent, search, similar_to

RATE = 16_000
SIZE = (160, 96)


def film(path: Path, views: list[tuple[str, float]] = (), sound: float = 0, **metadata) -> Path:
    """Plain colours, each for some seconds. The sound gets louder all the time, so FakeSpeech knows where it is."""
    with av.open(str(path), "w") as out:
        out.metadata.update(metadata)
        picture = out.add_stream("mpeg4", rate=10) if views else None
        speaker = out.add_stream("pcm_s16le", rate=RATE, layout="mono") if sound else None
        if picture:
            picture.codec_context.width, picture.codec_context.height = SIZE
            picture.codec_context.pix_fmt = "yuv420p"
            for name, seconds in views:
                frame = Image.new("RGB", SIZE, COLOURS[name])
                for _ in range(int(seconds * 10)):
                    out.mux(picture.encode(av.VideoFrame.from_image(frame)))
            out.mux(picture.encode(None))
        if speaker:
            loud = np.arange(int(sound * RATE)) / RATE / 1000
            for start in range(0, len(loud), RATE):
                samples = (loud[start : start + RATE] * 32767).round().astype(np.int16)
                frame = av.AudioFrame.from_ndarray(samples[None], format="s16", layout="mono")
                frame.sample_rate, frame.pts = RATE, start
                out.mux(speaker.encode(frame))
            out.mux(speaker.encode(None))
    return path


@pytest.fixture
def conn(engine):
    conn = engine.connect()
    yield conn
    conn.close()


@pytest.fixture
def folder(engine, conn, pictures):
    library.add_folder(conn, engine.paths, pictures)
    return pictures


def rows(conn: sqlite3.Connection, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_a_video_is_found_by_what_is_seen_and_said_and_when(engine, conn, folder):
    film(folder / "trip.mkv", [("قرمز", 6), ("سبز", 6), ("آبی", 6)], sound=18)
    engine.ocr.texts[SIZE] = "خوش آمدید به شیراز"
    engine.speech.sentences = [
        (1, 3, "سلام به همه"),
        (9, 12, "این خودرو تازه است"),
        (14, 16, "خداحافظ دوستان"),
    ]
    engine.index()
    row = conn.execute("SELECT * FROM assets").fetchone()
    assert (row["kind"], row["status"], row["error"]) == ("video", "done", None)
    assert (row["width"], row["height"], round(row["seconds"])) == (*SIZE, 18)
    assert engine.paths.thumb(row["sha256"]).is_file()
    assert rows(conn, "reading") == 0

    [hit] = search(conn, engine, "چیزی سبز").hits
    assert hit.part_id is None
    assert hit.time == pytest.approx(6, abs=1)
    [hit] = search(conn, engine, "خداحافظ").hits
    assert hit.by_text
    assert hit.time == pytest.approx(14, abs=0.1)
    [hit] = search(conn, engine, "ماشین").hits  # never said in this word
    assert not hit.by_text
    assert hit.part_id is not None
    [hit] = search(conn, engine, "شیراز").hits
    assert hit.time == 0
    # The same words on the screen are kept once.
    assert conn.execute("SELECT count(*) FROM parts WHERE NOT spoken").fetchone()[0] == 1


def test_a_stray_word_does_not_lead_away_from_the_scene(engine, conn, folder):
    film(folder / "a.mkv", [("قرمز", 6), ("سبز", 6)], sound=12)
    engine.speech.sentences = [(1, 3, "یک روز خوب در خانه")]
    engine.index()
    [hit] = search(conn, engine, "دیوار سبز بلند خانه قدیمی کنار باغ").hits
    assert (hit.part_id, hit.by_text) == (None, False)
    assert hit.time == pytest.approx(6, abs=1)
    [hit] = search(conn, engine, "روز خوب خانه").hits
    assert hit.time == pytest.approx(1, abs=0.1)


def test_a_recording_is_found_and_filtered(engine, conn, folder, draw):
    film(folder / "voice.wav", sound=65)
    draw(folder / "x.png", text="بیمه")
    engine.speech.sentences = [(40, 42, "شماره بیمه را بفرست")]
    engine.index()
    assert engine.speech.heard == pytest.approx(65, abs=0.1)
    [voice] = recent(conn, Filter(kind="audio"), 10)
    [hit] = search(conn, engine, "بیمه", only=Filter(kind="audio")).hits
    assert (hit.asset_id, hit.time) == (voice, pytest.approx(40, abs=0.1))
    assert search(conn, engine, "ویسی که دربارهٔ بیمه بود").hits[0].asset_id == voice
    assert search(conn, engine, "عکس بیمه").hits[0].asset_id != voice
    assert similar_to(conn, engine, voice) == []


def test_videos_that_look_alike(engine, conn, folder, draw):
    for name, colour in (("a", "قرمز"), ("b", "سبز"), ("c", "قرمز")):
        film(folder / f"{name}.mkv", [(colour, 2 + ord(name) % 5)])
    draw(folder / "x.png", "قرمز")
    engine.index()
    ids = {Path(r[0]).stem: r[1] for r in conn.execute("SELECT path, asset_id FROM locations")}
    assert similar_to(conn, engine, ids["a"]) == [ids["c"], ids["b"]]
    assert search(conn, engine, "ویدئوی قرمز").hits[0].asset_id in (ids["a"], ids["c"])


@pytest.mark.parametrize("after", range(1, 9))
def test_a_long_video_goes_on_where_it_stopped(engine, conn, folder, after):
    colours = ["قرمز", "سبز", "آبی"] * 4
    film(folder / "long.mkv", [(c, 3) for c in colours], sound=36)
    engine.speech.sentences = [(t, t + 2, f"جمله {t} " + "دراز " * 20) for t in range(0, 36, 3)]
    scan(conn, engine.paths)

    def run(pause):
        process_pending(
            conn, engine.paths, engine.embedder, engine.ocr, engine.text_embedder, engine.speech, should_pause=pause
        )  # fmt: skip

    calls = iter([False] * (after - 1))
    run(lambda: next(calls, True))
    if library.counts(conn)["pending"]:
        assert search(conn, engine, "جمله").hits == []  # nothing half-read is shown
        assert search(conn, engine, "سبز").hits == []
        for _ in range(20):  # every run gets a little further even if it is always interrupted
            run(lambda: True)
    assert library.counts(conn)["done"] == 1
    said = [
        line
        for row in conn.execute("SELECT text FROM parts ORDER BY id")
        for line in row["text"].splitlines()
    ]
    assert [line.split()[1] for line in said] == [str(t) for t in range(0, 36, 3)]
    times = [r["time"] for r in conn.execute("SELECT time FROM scenes ORDER BY time")]
    assert 12 <= len(times) <= 16  # one more wherever it was interrupted within a view
    assert all(any(abs(t - 3 * i) <= 1 for t in times) for i in range(12))


def test_pictures_do_not_wait_for_a_long_video(engine, conn, folder, draw):
    film(folder / "new.wav", sound=60)
    draw(folder / "old.png")
    conn.execute("SELECT 1")
    scan(conn, engine.paths)
    conn.execute("UPDATE assets SET taken_at = '2000-01-01T00:00:00' WHERE kind = 'image'")
    listen, seen = engine.speech.listen, []

    def listening(sound):
        seen.append(library.counts(conn)["done"])
        return listen(sound)

    engine.speech.listen = listening
    engine.index()
    assert seen[0] == 1


def test_forgetting_a_video_leaves_nothing(engine, conn, folder):
    film(folder / "a.mkv", [("سبز", 3)], sound=3)
    engine.speech.sentences = [(1, 2, "رازِ‌پنهان")]
    engine.index()
    assert rows(conn, "scenes") == 1
    library.forget_path(conn, engine.paths, folder / "a.mkv")
    for table in ("assets", "parts", "part_vectors", "scenes", "reading"):
        assert rows(conn, table) == 0
    assert "پنهان".encode() not in engine.paths.db.read_bytes()
    assert not list(engine.paths.thumbs.rglob("*.webp"))


def test_a_video_forgotten_while_it_is_read(engine, conn, folder):
    film(folder / "a.mkv", [("سبز", 3)], sound=40)
    film(folder / "b.wav", sound=2)
    other = engine.connect()

    def listen(sound):
        library.forget_path(other, engine.paths, folder / "a.mkv")
        return [], len(sound) / RATE

    engine.speech.listen = listen
    engine.index()
    other.close()
    assert library.counts(conn) == {"pending": 0, "done": 1, "failed": 0, "pages": 0}
    assert rows(conn, "scenes") == 0
    assert not list(engine.paths.thumbs.rglob("*.webp"))


def test_files_that_are_damaged_silent_or_empty(engine, conn, folder):
    (folder / "bad.mp4").write_bytes(b"not a video" * 100)
    whole = film(folder / "whole.mkv", [("آبی", 4)], sound=4).read_bytes()
    (folder / "cut.mkv").write_bytes(whole[: len(whole) // 2])
    film(folder / "silent.mkv", [("سبز", 2)])
    film(folder / "only_sound.mkv", sound=2)
    engine.index()
    status = {
        Path(r["path"]).name: (r["status"], r["error"])
        for r in conn.execute(
            "SELECT path, status, error FROM assets JOIN locations ON asset_id = id"
        )
    }
    assert status.pop("bad.mp4")[0] == "failed"
    assert set(status.values()) == {("done", None)}


def test_a_missing_speech_model_blames_no_file(engine, conn, folder):
    film(folder / "a.wav", sound=2)

    def offline():
        raise OSError("no network")

    engine.speech.download = offline
    with pytest.raises(Exception, match="speech model"):
        engine.index()
    assert library.counts(conn)["pending"] == 1


def test_only_the_beginning_of_a_very_long_file_is_read(engine, conn, folder, monkeypatch):
    monkeypatch.setattr(media, "LIMIT", 5)
    film(folder / "a.mkv", [("قرمز", 5), ("سبز", 5)], sound=10)
    engine.index()
    assert engine.speech.heard <= 6
    assert "first" in conn.execute("SELECT error FROM assets").fetchone()[0]
    assert rows(conn, "scenes") == 1


def test_a_new_image_model_looks_at_the_scenes_again(engine, conn, folder):
    film(folder / "a.mkv", [("قرمز", 3), ("سبز", 3)], sound=3)
    engine.index()
    engine.embedder = FakeEmbedder("fake-2")
    engine.speech.heard = 0
    engine.index()
    found = conn.execute(
        "SELECT count(*), min(time), max(time) FROM scenes WHERE model_id = 'fake-2'"
    )
    assert tuple(found.fetchone())[0] == 2
    assert engine.speech.heard == 0
    engine.index()
    assert rows(conn, "scenes") == 4


def test_the_date_inside_a_video(engine, conn, folder):
    film(folder / "a.mp4", [("قرمز", 1)], creation_time="2021-06-15T12:00:00.000000Z")
    engine.index()
    row = conn.execute("SELECT taken_at, date_source FROM assets").fetchone()
    assert row["taken_at"][:10] in ("2021-06-15", "2021-06-16")
    assert row["date_source"] == "exif"


def test_sound_with_a_gap_keeps_its_times(tmp_path):
    path = tmp_path / "gap.mkv"
    with av.open(str(path), "w") as out:
        stream = out.add_stream("pcm_s16le", rate=RATE, layout="mono")
        for start in (0, 10):
            samples = np.full((1, RATE), 3277 * (1 + start // 10), np.int16)
            frame = av.AudioFrame.from_ndarray(samples, format="s16", layout="mono")
            frame.sample_rate, frame.pts = RATE, start * RATE
            out.mux(stream.encode(frame))
        out.mux(stream.encode(None))
    with media.Media(path).sound() as sound:
        whole = sound.window(0)
        assert len(whole) == pytest.approx(11 * RATE, abs=200)
        assert whole[5 * RATE] == 0
        assert whole[int(10.5 * RATE)] == pytest.approx(0.2, abs=0.01)
        assert len(sound.window(10.5)) == pytest.approx(RATE / 2, abs=200)


@pytest.mark.parametrize(
    ("text", "kind", "description"),
    [
        ("ویدئویی که توش دربارهٔ بازار حرف می‌زد", "video", "بازار"),
        ("فیلم تولد پارسا", "video", "تولد پارسا"),
        ("رسید بلیت فیلم", None, "رسید بلیت فیلم"),
        ("ویس مامان دربارهٔ خرید", "audio", "مامان خرید"),
        ("یادداشت فیلم پدرخوانده", "document", "یادداشت فیلم پدرخوانده"),
    ],
)
def test_words_for_videos_and_recordings(text, kind, description):
    query = parse(text, date(2026, 1, 1))
    assert (query.kind, query.description) == (kind, description)


def test_an_index_from_version_3_is_upgraded(tmp_path):
    path = tmp_path / "a.db"
    old = sqlite3.connect(path)
    old.executescript(
        (Path(__file__).parent / "data" / "schema_v3.sql").read_text(encoding="utf-8")
    )
    for i in (4, 9):
        old.execute(
            """INSERT INTO assets (id, sha256, kind, status, pages, taken_at, date_source)
               VALUES (?, ?, 'document', 'done', 2, '2026-01-01T00:00:00', 'mtime')""",
            (i, str(i)),
        )
        old.execute("INSERT INTO locations VALUES (?, ?, 1, 1)", (f"/{i}.txt", i))
        old.execute("INSERT INTO parts (id, asset_id, page, text) VALUES (?, ?, 1, 'متن')", (i, i))
        old.execute("INSERT INTO part_text (rowid, body) VALUES (?, 'متن')", (i,))
        old.execute(
            "INSERT INTO part_vectors (part_id, model_id, vector) VALUES (?, 'm', x'00')", (i,)
        )
        old.execute(
            "INSERT INTO embeddings (asset_id, model_id, vector) VALUES (?, 'm', x'00')", (i,)
        )
        old.execute("INSERT INTO corrections VALUES (?, 'food', 1)", (i,))
    old.execute("PRAGMA user_version = 3")
    old.commit()
    old.close()

    conn = db.connect(path)
    new = db.connect(tmp_path / "new.db")
    shape = "SELECT type, name, tbl_name FROM sqlite_master ORDER BY 1, 2"
    assert [*map(tuple, conn.execute(shape))] == [*map(tuple, new.execute(shape))]
    for table in (
        "assets",
        "locations",
        "parts",
        "part_text",
        "part_vectors",
        "embeddings",
        "corrections",
    ):
        assert rows(conn, table) == 2, table
        assert rows(new, table) == 0
    new.close()
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn.execute(
        "INSERT INTO assets (sha256, kind, taken_at, date_source) VALUES ('x', 'video', '', 'mtime')"
    )
    conn.execute("DELETE FROM assets WHERE id = 4")
    for table in ("locations", "parts", "part_text", "part_vectors", "embeddings", "corrections"):
        assert rows(conn, table) == 1, table
    conn.close()


def test_a_playlist_in_disguise_opens_nothing_else(tmp_path):
    other = film(tmp_path / "other.wav", sound=1)
    (tmp_path / "a.mp4").write_text(
        f"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\n{other}\n#EXT-X-ENDLIST\n"
    )
    (tmp_path / "b.mkv").write_text(f"ffconcat version 1.0\nfile '{other}'\n")
    for name in ("a.mp4", "b.mkv"):
        with pytest.raises((OSError, ValueError)):
            media.Media(tmp_path / name)
