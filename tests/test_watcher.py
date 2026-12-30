import shutil
import time

import pytest

from memory_os import library
from memory_os.ingest import watcher


@pytest.fixture
def watched(engine, pictures, monkeypatch):
    monkeypatch.setattr(watcher, "QUIET", 0.2)
    conn = engine.connect()
    library.add_folder(conn, engine.paths, pictures)
    engine.watch()
    eventually(lambda: not engine.progress.running)
    yield conn
    engine.close()
    conn.close()


def eventually(condition):
    deadline = time.monotonic() + 15
    while not condition():
        assert time.monotonic() < deadline, "nothing happened"
        time.sleep(0.02)


def paths(conn):
    rows = conn.execute(
        "SELECT path FROM locations l JOIN assets a ON a.id = l.asset_id WHERE a.status = 'done'"
    )
    return {row["path"] for row in rows}


def test_new_changed_and_deleted_files_are_noticed(engine, watched, pictures):
    note = pictures / "new folder" / "note.txt"
    note.parent.mkdir()
    note.write_text("گربه", encoding="utf-8")
    eventually(lambda: paths(watched) == {str(note)})
    note.write_text("ماشین جدید", encoding="utf-8")
    eventually(lambda: [r[0] for r in watched.execute("SELECT text FROM parts")] == ["ماشین جدید"])
    shutil.move(note, pictures / "moved.txt")
    eventually(lambda: paths(watched) == {str(pictures / "moved.txt")})
    (pictures / "moved.txt").unlink()
    eventually(lambda: paths(watched) == set())


def test_reading_files_does_not_start_another_round(engine, watched, pictures, monkeypatch):
    (pictures / "a.txt").write_text("گربه", encoding="utf-8")
    eventually(lambda: paths(watched))
    eventually(lambda: not engine.progress.running)
    time.sleep(0.6)
    rounds = []
    engine.watcher.on_change = lambda: rounds.append(1)
    engine.index()
    (pictures / "a.txt").read_text(encoding="utf-8")
    (pictures / "movie.part").write_bytes(b"not one of ours")
    time.sleep(1)
    assert not rounds


def test_folders_added_later_are_watched_too(engine, watched, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    library.add_folder(watched, engine.paths, other)
    engine.index_in_background()
    eventually(lambda: other in engine.watcher._watches)
    eventually(lambda: not engine.progress.running)
    (other / "b.txt").write_text("بیمه", encoding="utf-8")
    eventually(lambda: paths(watched) == {str(other / "b.txt")})


def test_without_events_folders_are_read_from_time_to_time(engine, pictures, monkeypatch):
    monkeypatch.setattr(watcher, "RESCAN", 0.2)
    monkeypatch.setattr(engine, "index", lambda report: rounds.append(1))
    rounds = []
    engine.watch()
    eventually(lambda: len(rounds) > 2)
    engine.close()


def test_a_missing_folder_is_tried_again(engine, tmp_path):
    seen = watcher.Watcher(lambda: None)
    seen.start()
    folder = tmp_path / "drive"
    seen.sync([folder])
    assert seen.unwatched == [str(folder)]
    folder.mkdir()
    seen.sync([folder])
    assert seen.unwatched == [] and list(seen._watches) == [folder]
    seen.close()
