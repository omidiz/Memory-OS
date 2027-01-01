"""Turn pending files into searchable ones. Each is committed on its own, so stopping loses nothing."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from PIL import Image, ImageOps

from memory_os import library
from memory_os.config import Paths, worker_threads
from memory_os.db import transaction
from memory_os.ingest import chunks, documents, media
from memory_os.models.base import ImageEmbedder, OcrEngine, Segment, SpeechEngine, TextEmbedder
from memory_os.search.duplicates import fingerprint
from memory_os.text_fa import tokens

THUMB_SIDE = 480
TEXT_BATCH = 16
SCENE_BATCH = 8
SPOKEN = 350  # characters of speech in one part, about 25 seconds: short enough to lead to the right moment
PICTURE_SHARE = 0.3  # of the time that a video with sound takes, for the progress bar
SAME_TEXT = (
    0.8  # of the words on the screen, so that a slide is not read into the index again and again
)


@dataclass(frozen=True)
class Part:
    text: str
    page: int | None = None
    times: Sequence[float] | None = None  # of the lines
    spoken: bool = False


def process_pending(
    conn: sqlite3.Connection,
    paths: Paths,
    embedder: ImageEmbedder,
    ocr: OcrEngine,
    text_embedder: TextEmbedder,
    speech: SpeechEngine,
    on_progress: Callable[[float, int], None] = lambda done, total: None,
    should_stop: Callable[[], bool] = lambda: False,
    should_pause: Callable[[], bool] = lambda: False,
) -> int:
    """Newest first, since those are searched most, but videos and sound last, since they take so long. Before those
    come texts without a vector: pages from a browser, and everything after a change of the model.

    ``should_pause`` is asked only while a video or sound file is read: something quicker may be waiting. The next call
    goes on where this one stopped."""
    todo = conn.execute(
        """SELECT a.id, a.sha256, a.status, a.kind FROM assets a
           WHERE a.status = 'pending' OR (a.status = 'done' AND (
             (a.kind = 'image' AND a.id NOT IN (SELECT asset_id FROM embeddings WHERE model_id = ?1))
             OR (a.id IN (SELECT asset_id FROM scenes)
                 AND a.id NOT IN (SELECT asset_id FROM scenes WHERE model_id = ?1))))
           ORDER BY a.kind IN ('video', 'audio'), a.taken_at DESC""",
        (embedder.model_id,),
    ).fetchall()
    _add_fingerprints(conn, paths)
    texts = _parts_without_vector(conn, text_embedder)
    quick = [row for row in todo if row["kind"] not in ("video", "audio")]
    batches = [texts[i : i + TEXT_BATCH] for i in range(0, len(texts), TEXT_BATCH)]
    total, done = len(todo) + len(texts), 0
    # Outside the loop: a failed download is no fault of the files.
    for model in (embedder, ocr, text_embedder) if todo else (text_embedder,) if texts else ():
        model.download()
    for row in [*quick, *batches, *todo[len(quick) :]]:
        on_progress(done, total)
        if should_stop():
            return done
        if isinstance(row, list):
            _embed_texts(conn, text_embedder, row)
            done += len(row)
            continue
        done += 1
        try:
            if row["status"] == "done" and row["kind"] == "image":
                _embed_again(conn, embedder, row["id"])
            elif row["status"] == "done":
                _embed_scenes_again(conn, embedder, row["id"], should_stop)
            elif row["kind"] in ("video", "audio"):
                reader = _MediaReader(conn, paths, embedder, ocr, text_embedder, speech, row)
                reader.read(
                    lambda share, done=done: on_progress(done - 1 + share, total),
                    lambda: should_stop() or should_pause(),
                )
            elif row["kind"] == "document":
                _process_document(conn, paths, ocr, text_embedder, row, should_stop)
            else:
                _process_image(conn, paths, embedder, ocr, text_embedder, row)
        except FileNotFoundError:
            continue  # moved or deleted since the scan; the next scan sorts it out
        except documents.Interrupted:
            return done - 1
        except (sqlite3.Error, ModelUnavailable):
            raise
        except (documents.DocumentError, media.MediaError) as error:
            _fail(conn, row["id"], str(error))
        except Exception as error:  # one damaged file must not stop the rest
            _fail(conn, row["id"], f"{type(error).__name__}: {error}")
    on_progress(total, total)
    return total


def _embed_texts(
    conn: sqlite3.Connection, text_embedder: TextEmbedder, parts: list[sqlite3.Row]
) -> None:
    vectors = text_embedder.embed_passages([part["text"] for part in parts])
    with transaction(conn):
        # The part may have been forgotten in the meantime.
        conn.executemany(
            """INSERT OR REPLACE INTO part_vectors (part_id, model_id, vector)
               SELECT id, ?, ? FROM parts WHERE id = ?""",
            [
                (text_embedder.model_id, v.tobytes(), part["id"])
                for part, v in zip(parts, vectors, strict=True)
            ],
        )


class ModelUnavailable(Exception):
    """No fault of the files, so none of them counts as failed."""


def _add_fingerprints(conn: sqlite3.Connection, paths: Paths) -> None:
    """For images indexed before there were fingerprints. The thumbnail is as good as the picture."""
    rows = conn.execute(
        "SELECT id, sha256 FROM assets WHERE kind = 'image' AND status = 'done' AND fingerprint IS NULL"
    ).fetchall()
    for row in rows:
        with contextlib.suppress(OSError), Image.open(paths.thumb(row["sha256"])) as image:
            conn.execute(
                "UPDATE assets SET fingerprint = ? WHERE id = ?", (fingerprint(image), row["id"])
            )


def _fail(conn: sqlite3.Connection, asset_id: int, reason: str) -> None:
    with transaction(conn):
        for table in ("parts", "scenes", "reading"):  # of a video that was read in part
            conn.execute(f"DELETE FROM {table} WHERE asset_id = ?", (asset_id,))
        conn.execute(
            "UPDATE assets SET status = 'failed', error = ? WHERE id = ?", (reason, asset_id)
        )


def _parts_without_vector(
    conn: sqlite3.Connection, text_embedder: TextEmbedder
) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT p.id, p.text FROM parts p
           LEFT JOIN part_vectors v ON v.part_id = p.id AND v.model_id = ?
           WHERE v.id IS NULL ORDER BY p.id DESC""",
        (text_embedder.model_id,),
    ).fetchall()


def _embed_again(conn: sqlite3.Connection, embedder: ImageEmbedder, asset_id: int) -> None:
    vector = embedder.embed_images([_open_image(conn, asset_id)])[0]
    conn.execute(
        "INSERT OR REPLACE INTO embeddings (asset_id, model_id, vector) SELECT id, ?, ? FROM assets WHERE id = ?",
        (embedder.model_id, vector.tobytes(), asset_id),
    )


def _process_image(
    conn: sqlite3.Connection,
    paths: Paths,
    embedder: ImageEmbedder,
    ocr: OcrEngine,
    text_embedder: TextEmbedder,
    row: sqlite3.Row,
) -> None:
    image = _open_image(conn, row["id"])
    vector = embedder.embed_images([image])[0]
    text = ocr.read(image).strip()
    facts = {"width": image.width, "height": image.height, "fingerprint": fingerprint(image)}
    _store(
        conn,
        paths,
        text_embedder,
        row,
        [Part(text)] if text else [],
        image,
        facts,
        (embedder.model_id, vector),
    )


def _process_document(
    conn: sqlite3.Connection,
    paths: Paths,
    ocr: OcrEngine,
    text_embedder: TextEmbedder,
    row: sqlite3.Row,
    should_stop: Callable[[], bool],
) -> None:
    document = documents.read(_file_of(conn, row["id"]), ocr, should_stop)
    parts = [Part(chunk, page) for page, text in document.pages for chunk in chunks.split(text)]
    facts = {"pages": document.page_count, "error": document.note}
    _store(conn, paths, text_embedder, row, parts, document.cover, facts)


def _store(
    conn: sqlite3.Connection,
    paths: Paths,
    text_embedder: TextEmbedder,
    row: sqlite3.Row,
    parts: list[Part],
    cover: Image.Image | None,
    facts: dict,
    look: tuple[str, object] | None = None,
) -> None:
    vectors = _embed_parts(text_embedder, parts)
    _save_cover(paths, row, cover)
    with transaction(conn):
        if not _finish(conn, paths, row, facts):
            return
        conn.execute("DELETE FROM parts WHERE asset_id = ?", (row["id"],))
        _add_parts(conn, text_embedder, row["id"], parts, vectors)
        if look:
            conn.execute(
                "INSERT OR REPLACE INTO embeddings (asset_id, model_id, vector) VALUES (?, ?, ?)",
                (row["id"], look[0], look[1].tobytes()),
            )


def _save_cover(paths: Paths, row: sqlite3.Row, cover: Image.Image | None) -> None:
    if cover is not None:
        thumb = paths.thumb(row["sha256"])
        thumb.parent.mkdir(parents=True, exist_ok=True)
        small = cover.copy()
        small.thumbnail((THUMB_SIDE, THUMB_SIDE))
        small.save(thumb, "WEBP", quality=80)


def _finish(conn: sqlite3.Connection, paths: Paths, row: sqlite3.Row, facts: dict) -> bool:
    """Mark as done, or leave nothing behind if the file was forgotten while it was being read."""
    facts = {"error": None, **facts}
    columns = ", ".join(f"{name} = ?" for name in facts)
    changed = conn.execute(
        f"UPDATE assets SET status = 'done', {columns} WHERE id = ?", (*facts.values(), row["id"])
    ).rowcount
    if not changed:
        paths.thumb(row["sha256"]).unlink(missing_ok=True)
    return bool(changed)


def _embed_parts(text_embedder: TextEmbedder, parts: list[Part]) -> Sequence:
    return text_embedder.embed_passages([part.text for part in parts]) if parts else []


def _add_parts(
    conn: sqlite3.Connection,
    text_embedder: TextEmbedder,
    asset_id: int,
    parts: list[Part],
    vectors: Sequence,
) -> None:
    for part, vector in zip(parts, vectors, strict=True):
        times = json.dumps([round(t, 2) for t in part.times]) if part.times else None
        part_id = conn.execute(
            "INSERT INTO parts (asset_id, page, text, times, spoken) VALUES (?, ?, ?, ?, ?)",
            (asset_id, part.page, part.text, times, part.spoken),
        ).lastrowid
        conn.execute(
            "INSERT INTO part_text (rowid, body) VALUES (?, ?)",
            (part_id, " ".join(tokens(part.text))),
        )
        conn.execute(
            "INSERT INTO part_vectors (part_id, model_id, vector) VALUES (?, ?, ?)",
            (part_id, text_embedder.model_id, vector.tobytes()),
        )


def _embed_scenes_again(
    conn: sqlite3.Connection,
    embedder: ImageEmbedder,
    asset_id: int,
    should_stop: Callable[[], bool],
) -> None:
    file = media.Media(_file_of(conn, asset_id))
    rows = conn.execute("SELECT DISTINCT time FROM scenes WHERE asset_id = ?", (asset_id,))
    vectors = []
    for row in rows.fetchall():
        if should_stop():
            raise documents.Interrupted
        image = file.frame(row["time"])
        if image:
            vectors.append((row["time"], embedder.embed_images([image])[0]))
    with transaction(conn):
        conn.executemany(
            "INSERT INTO scenes (asset_id, time, model_id, vector) SELECT id, ?, ?, ? FROM assets WHERE id = ?",
            [(time, embedder.model_id, v.tobytes(), asset_id) for time, v in vectors],
        )


class _MediaReader:
    """Reads one video or sound file. What it has found is kept in the index every few seconds together with how far it
    got, but shows up in searches only when the whole file is done."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        paths: Paths,
        embedder: ImageEmbedder,
        ocr: OcrEngine,
        text_embedder: TextEmbedder,
        speech: SpeechEngine,
        row: sqlite3.Row,
    ):
        self.conn, self.paths, self.row = conn, paths, row
        self.embedder, self.ocr, self.text_embedder = embedder, ocr, text_embedder
        self.speech = speech

    def read(self, on_progress: Callable[[float], None], should_stop: Callable[[], bool]) -> None:
        file = media.Media(_file_of(self.conn, self.row["id"]), worker_threads())
        self.conn.execute(
            "INSERT OR IGNORE INTO reading (asset_id) SELECT id FROM assets WHERE id = ?",
            (self.row["id"],),
        )
        so_far = self.conn.execute(
            "SELECT picture, sound FROM reading WHERE asset_id = ?", (self.row["id"],)
        ).fetchone()
        if so_far is None:
            raise FileNotFoundError(self.row["id"])
        length = max(1.0, min(file.seconds or media.LIMIT, media.LIMIT))
        pictures = file.has_picture and self.row["kind"] == "video"
        share = 0.0 if not pictures else PICTURE_SHARE if file.has_sound else 1.0
        if pictures:
            for time in self._look(file, so_far["picture"]):
                on_progress(share * min(1.0, time / length))
                if should_stop():
                    raise documents.Interrupted
        if file.has_sound:
            for time in self._listen(file, so_far["sound"], should_stop):
                on_progress(share + (1 - share) * min(1.0, time / length))
        cover = self._cover(file) if pictures else None
        _save_cover(self.paths, self.row, cover)
        facts = {
            "seconds": file.seconds,
            "width": cover.width if cover else None,
            "height": cover.height if cover else None,
            "error": "Only the first 4 hours were read"
            if (file.seconds or 0) > media.LIMIT
            else None,
        }
        with transaction(self.conn):
            if _finish(self.conn, self.paths, self.row, facts):
                self.conn.execute("DELETE FROM reading WHERE asset_id = ?", (self.row["id"],))

    def _look(self, file: media.Media, begin: float):
        if begin >= media.LIMIT:  # finished before
            return
        shown: set[str] = set()
        scenes = file.scenes(begin)
        while batch := list(islice(scenes, SCENE_BATCH)):
            vectors = self.embedder.embed_images([scene.image for scene in batch])
            parts = []
            for scene in batch:
                text = self.ocr.read(scene.image).strip()
                words = set(tokens(text))
                if words and len(words & shown) < SAME_TEXT * len(words):
                    parts.append(Part(text, times=[scene.time] * len(text.splitlines())))
                shown = words
            with self._saved(parts, picture=batch[-1].time + media.STEP):
                self.conn.executemany(
                    "INSERT OR REPLACE INTO scenes (asset_id, time, model_id, vector) VALUES (?, ?, ?, ?)",
                    [
                        (self.row["id"], scene.time, self.embedder.model_id, vector.tobytes())
                        for scene, vector in zip(batch, vectors, strict=True)
                    ],
                )
            yield batch[-1].time
        with self._saved([], picture=media.LIMIT):
            pass

    def _listen(self, file: media.Media, begin: float, should_stop: Callable[[], bool]):
        if begin >= media.LIMIT:
            return
        try:
            self.speech.download()
        except Exception as error:
            raise ModelUnavailable(f"The speech model could not be fetched: {error}") from error
        said: list[Segment] = []
        with file.sound(begin) as sound:
            time = begin
            while len(window := sound.window(time)):
                segments, seconds = self.speech.listen(window)
                for s in segments:
                    if said and sum(len(x.text) + 1 for x in said) + len(s.text) > SPOKEN:
                        self._keep_speech(said, said[-1].end)
                        said = []
                    said.append(Segment(time + s.start, time + s.end, s.text))
                time += seconds
                stop = should_stop()
                if stop or not said:
                    self._keep_speech(said, time)
                if stop:
                    raise documents.Interrupted
                yield time
        self._keep_speech(said, media.LIMIT)

    def _keep_speech(self, said: list[Segment], until: float) -> None:
        lines = [(s.start, " ".join(s.text.split())) for s in said]
        text = "\n".join(line for _, line in lines)
        parts = [Part(text, times=[t for t, _ in lines], spoken=True)] if lines else []
        with self._saved(parts, sound=until):
            pass

    @contextlib.contextmanager
    def _saved(self, parts: list[Part], **until: float):
        vectors = _embed_parts(self.text_embedder, parts)
        [(column, value)] = until.items()
        with transaction(self.conn):
            known = self.conn.execute(
                f"UPDATE reading SET {column} = ? WHERE asset_id = ?", (value, self.row["id"])
            ).rowcount
            if not known:  # forgotten in the meantime
                raise FileNotFoundError(self.row["id"])
            _add_parts(self.conn, self.text_embedder, self.row["id"], parts, vectors)
            yield

    def _cover(self, file: media.Media) -> Image.Image | None:
        """The view that lasts longest, unless there is nothing to see in it."""
        times = [
            r["time"]
            for r in self.conn.execute(
                "SELECT DISTINCT time FROM scenes WHERE asset_id = ? ORDER BY time",
                (self.row["id"],),
            )
        ]
        lasts = {t: end - t for t, end in zip(times, [*times[1:], file.seconds or 0], strict=True)}
        best = None
        for time in sorted(times, key=lambda t: -lasts[t])[:5]:
            image = file.frame(time)
            if image is None:
                continue
            low, high = image.convert("L").resize((32, 32)).getextrema()
            if high - low > 40:
                return image
            best = best or image
        return best


def _file_of(conn: sqlite3.Connection, asset_id: int) -> Path:
    path = library.file_of(conn, asset_id)
    if path is None:
        raise FileNotFoundError(asset_id)
    return path


def _open_image(conn: sqlite3.Connection, asset_id: int) -> Image.Image:
    return open_image(_file_of(conn, asset_id))


def open_image(path: Path) -> Image.Image:
    """Upright and without transparency."""
    with Image.open(path) as image:
        upright = ImageOps.exif_transpose(image)
        if upright.mode in ("RGBA", "LA", "P", "PA"):  # transparent parts become white, not black
            rgba = upright.convert("RGBA")
            upright = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba)
        return upright.convert("RGB")
