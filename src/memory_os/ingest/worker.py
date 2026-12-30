"""Turn pending images into searchable ones. Each image is committed on its own, so stopping loses nothing."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

from PIL import Image, ImageOps

from memory_os.config import Paths
from memory_os.db import transaction
from memory_os.models.base import ImageEmbedder, OcrEngine
from memory_os.text_fa import tokens

THUMB_SIDE = 480


def process_pending(
    conn: sqlite3.Connection,
    paths: Paths,
    embedder: ImageEmbedder,
    ocr: OcrEngine,
    on_progress: Callable[[int, int], None] = lambda done, total: None,
    should_stop: Callable[[], bool] = lambda: False,
) -> int:
    """Newest first, since those are searched most. Also re-embeds images indexed with another model."""
    todo = conn.execute(
        """SELECT a.id, a.sha256, a.status FROM assets a
           LEFT JOIN embeddings e ON e.asset_id = a.id AND e.model_id = ?
           WHERE a.status = 'pending' OR (a.status = 'done' AND e.asset_id IS NULL)
           ORDER BY a.taken_at DESC""",
        (embedder.model_id,),
    ).fetchall()
    if todo:  # outside the loop: a failed download is no fault of the images
        embedder.download()
        ocr.download()
    for done, row in enumerate(todo):
        on_progress(done, len(todo))
        if should_stop():
            return done
        try:
            _process(conn, paths, embedder, ocr, row)
        except FileNotFoundError:
            continue  # moved or deleted since the scan; the next scan sorts it out
        except sqlite3.Error:
            raise
        except Exception as error:  # one damaged file must not stop the rest
            conn.execute(
                "UPDATE assets SET status = 'failed', error = ? WHERE id = ?",
                (f"{type(error).__name__}: {error}", row["id"]),
            )
    on_progress(len(todo), len(todo))
    return len(todo)


def _process(
    conn: sqlite3.Connection,
    paths: Paths,
    embedder: ImageEmbedder,
    ocr: OcrEngine,
    row: sqlite3.Row,
) -> None:
    image = _open(conn, row["id"])
    vector = embedder.embed_images([image])[0]
    is_new = row["status"] == "pending"
    if is_new:
        text = ocr.read(image)
        thumb = paths.thumb(row["sha256"])
        thumb.parent.mkdir(parents=True, exist_ok=True)
        small = image.copy()
        small.thumbnail((THUMB_SIDE, THUMB_SIDE))
        small.save(thumb, "WEBP", quality=80)
    with transaction(conn):
        if not conn.execute("SELECT 1 FROM assets WHERE id = ?", (row["id"],)).fetchone():
            if is_new:  # forgotten while it was being read: leave nothing behind
                thumb.unlink(missing_ok=True)
            return
        conn.execute(
            "INSERT OR REPLACE INTO embeddings (asset_id, model_id, vector) VALUES (?, ?, ?)",
            (row["id"], embedder.model_id, vector.tobytes()),
        )
        if is_new:
            conn.execute("DELETE FROM asset_text WHERE rowid = ?", (row["id"],))
            conn.execute(
                "INSERT INTO asset_text (rowid, body) VALUES (?, ?)",
                (row["id"], " ".join(tokens(text))),
            )
            conn.execute(
                "UPDATE assets SET status = 'done', error = NULL, width = ?, height = ?, ocr_text = ? WHERE id = ?",
                (image.width, image.height, text, row["id"]),
            )


def _open(conn: sqlite3.Connection, asset_id: int) -> Image.Image:
    for row in conn.execute(
        "SELECT path FROM locations WHERE asset_id = ?", (asset_id,)
    ).fetchall():
        if Path(row["path"]).is_file():
            with Image.open(row["path"]) as image:
                upright = ImageOps.exif_transpose(image)
                if upright.mode in (
                    "RGBA",
                    "LA",
                    "P",
                    "PA",
                ):  # transparent parts become white, not black
                    rgba = upright.convert("RGBA")
                    upright = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba)
                return upright.convert("RGB")
    raise FileNotFoundError(asset_id)
