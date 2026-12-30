"""Turn pending files into searchable ones. Each is committed on its own, so stopping loses nothing."""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Callable
from pathlib import Path

from PIL import Image, ImageOps

from memory_os.config import Paths
from memory_os.db import transaction
from memory_os.ingest import chunks, documents
from memory_os.models.base import ImageEmbedder, OcrEngine, TextEmbedder
from memory_os.search.duplicates import fingerprint
from memory_os.text_fa import tokens

THUMB_SIDE = 480
TEXT_BATCH = 16


def process_pending(
    conn: sqlite3.Connection,
    paths: Paths,
    embedder: ImageEmbedder,
    ocr: OcrEngine,
    text_embedder: TextEmbedder,
    on_progress: Callable[[int, int], None] = lambda done, total: None,
    should_stop: Callable[[], bool] = lambda: False,
) -> int:
    """Newest first, since those are searched most. Also fills in vectors that another model made before."""
    todo = conn.execute(
        """SELECT a.id, a.sha256, a.status, a.kind FROM assets a
           LEFT JOIN embeddings e ON e.asset_id = a.id AND e.model_id = ?
           WHERE a.status = 'pending' OR (a.status = 'done' AND a.kind = 'image' AND e.asset_id IS NULL)
           ORDER BY a.taken_at DESC""",
        (embedder.model_id,),
    ).fetchall()
    _add_fingerprints(conn, paths)
    older = _parts_without_vector(conn, text_embedder)
    total = len(todo) + len(older)
    if total:  # outside the loop: a failed download is no fault of the files
        for model in (embedder, ocr, text_embedder):
            model.download()
    for done, row in enumerate(todo):
        on_progress(done, total)
        if should_stop():
            return done
        try:
            if row["status"] == "done":
                _embed_again(conn, embedder, row["id"])
            elif row["kind"] == "document":
                _process_document(conn, paths, ocr, text_embedder, row, should_stop)
            else:
                _process_image(conn, paths, embedder, ocr, text_embedder, row)
        except FileNotFoundError:
            continue  # moved or deleted since the scan; the next scan sorts it out
        except documents.Interrupted:
            return done
        except sqlite3.Error:
            raise
        except documents.DocumentError as error:
            _fail(conn, row["id"], str(error))
        except Exception as error:  # one damaged file must not stop the rest
            _fail(conn, row["id"], f"{type(error).__name__}: {error}")
    for start in range(0, len(older), TEXT_BATCH):
        on_progress(len(todo) + start, total)
        if should_stop():
            return len(todo) + start
        batch = older[start : start + TEXT_BATCH]
        vectors = text_embedder.embed_passages([row["text"] for row in batch])
        with transaction(conn):
            # The part may have been forgotten in the meantime.
            conn.executemany(
                """INSERT OR REPLACE INTO part_vectors (part_id, model_id, vector)
                   SELECT id, ?, ? FROM parts WHERE id = ?""",
                [
                    (text_embedder.model_id, v.tobytes(), r["id"])
                    for r, v in zip(batch, vectors, strict=True)
                ],
            )
    on_progress(total, total)
    return total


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
    conn.execute("UPDATE assets SET status = 'failed', error = ? WHERE id = ?", (reason, asset_id))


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
        [(None, text)] if text else [],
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
    parts = [(page, chunk) for page, text in document.pages for chunk in chunks.split(text)]
    facts = {"pages": document.page_count, "error": document.note}
    _store(conn, paths, text_embedder, row, parts, document.cover, facts)


def _store(
    conn: sqlite3.Connection,
    paths: Paths,
    text_embedder: TextEmbedder,
    row: sqlite3.Row,
    parts: list[tuple[int | None, str]],
    cover: Image.Image | None,
    facts: dict,
    look: tuple[str, object] | None = None,
) -> None:
    vectors = text_embedder.embed_passages([text for _, text in parts]) if parts else []
    thumb = paths.thumb(row["sha256"])
    if cover is not None:
        thumb.parent.mkdir(parents=True, exist_ok=True)
        small = cover.copy()
        small.thumbnail((THUMB_SIDE, THUMB_SIDE))
        small.save(thumb, "WEBP", quality=80)
    facts = {"error": None, **facts}
    with transaction(conn):
        columns = ", ".join(f"{name} = ?" for name in facts)
        changed = conn.execute(
            f"UPDATE assets SET status = 'done', {columns} WHERE id = ?",
            (*facts.values(), row["id"]),
        ).rowcount
        if not changed:  # forgotten while it was being read: leave nothing behind
            thumb.unlink(missing_ok=True)
            return
        conn.execute("DELETE FROM parts WHERE asset_id = ?", (row["id"],))
        for (page, text), vector in zip(parts, vectors, strict=True):
            part_id = conn.execute(
                "INSERT INTO parts (asset_id, page, text) VALUES (?, ?, ?)", (row["id"], page, text)
            ).lastrowid
            conn.execute(
                "INSERT INTO part_text (rowid, body) VALUES (?, ?)",
                (part_id, " ".join(tokens(text))),
            )
            conn.execute(
                "INSERT INTO part_vectors (part_id, model_id, vector) VALUES (?, ?, ?)",
                (part_id, text_embedder.model_id, vector.tobytes()),
            )
        if look:
            conn.execute(
                "INSERT OR REPLACE INTO embeddings (asset_id, model_id, vector) VALUES (?, ?, ?)",
                (row["id"], look[0], look[1].tobytes()),
            )


def _file_of(conn: sqlite3.Connection, asset_id: int) -> Path:
    for row in conn.execute(
        "SELECT path FROM locations WHERE asset_id = ?", (asset_id,)
    ).fetchall():
        if Path(row["path"]).is_file():
            return Path(row["path"])
    raise FileNotFoundError(asset_id)


def _open_image(conn: sqlite3.Connection, asset_id: int) -> Image.Image:
    with Image.open(_file_of(conn, asset_id)) as image:
        upright = ImageOps.exif_transpose(image)
        if upright.mode in ("RGBA", "LA", "P", "PA"):  # transparent parts become white, not black
            rgba = upright.convert("RGBA")
            upright = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba)
        return upright.convert("RGB")
