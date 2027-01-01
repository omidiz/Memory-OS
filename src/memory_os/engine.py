"""One place that ties the index, the models and background indexing together, for the CLI and the web app."""

from __future__ import annotations

import contextlib
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from memory_os import db, library
from memory_os.config import Paths, worker_threads
from memory_os.ingest.scanner import ScanReport, read_histories, scan
from memory_os.ingest.watcher import Watcher
from memory_os.ingest.worker import process_pending
from memory_os.models.base import ImageEmbedder, OcrEngine, SpeechEngine, TextEmbedder
from memory_os.search.categories import Categories
from memory_os.search.vectors import VectorIndex

HISTORY_PAUSE = 600.0  # seconds; every look at a browser copies its whole history


def default_models() -> tuple[ImageEmbedder, OcrEngine, TextEmbedder, SpeechEngine]:
    from memory_os.models.e5 import E5Embedder
    from memory_os.models.ocr import KetabOcr  # imported late: `memory-os --help` should be instant
    from memory_os.models.siglip import SiglipEmbedder
    from memory_os.models.whisper import WhisperEngine

    threads = worker_threads()
    return (
        SiglipEmbedder(threads=threads),
        KetabOcr(threads=threads),
        E5Embedder(threads=threads),
        WhisperEngine(threads=threads),
    )


@dataclass
class Progress:
    running: bool = False
    done: float = 0  # a long video counts bit by bit
    total: int = 0
    error: str | None = None


class Engine:
    def __init__(
        self,
        paths: Paths,
        embedder: ImageEmbedder,
        ocr: OcrEngine,
        text_embedder: TextEmbedder,
        speech: SpeechEngine,
    ):
        paths.create()
        self.paths = paths
        self.embedder = embedder
        self.ocr = ocr
        self.text_embedder = text_embedder
        self.speech = speech
        self.looks = VectorIndex(embedder.model_id)
        self.scenes = VectorIndex(embedder.model_id, "scenes", "id")
        self.meanings = VectorIndex(text_embedder.model_id, "part_vectors", "part_id")
        self.categories = Categories(embedder)
        self.progress = Progress()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._again = False
        self._history_due = 0.0
        self._thread: threading.Thread | None = None
        self.watcher: Watcher | None = None

    def connect(self) -> sqlite3.Connection:
        return db.connect(self.paths.db)

    def index(
        self, on_progress: Callable[[float, int], None] = lambda done, total: None
    ) -> ScanReport:
        conn = self.connect()
        try:
            if self.watcher:  # before reading, so that no change falls between the two
                self.watcher.sync(library.folders(conn))
            report = scan(conn, self.paths)
            if time.monotonic() >= self._history_due:
                self._history_due = time.monotonic() + HISTORY_PAUSE
                read_histories(conn, self.paths)
            process_pending(
                conn,
                self.paths,
                self.embedder,
                self.ocr,
                self.text_embedder,
                self.speech,
                on_progress,
                self._stop.is_set,
                lambda: self._again,
            )
            return report
        finally:
            conn.close()

    def warm_up(self) -> None:
        """Load the models for queries in the background, or the first search would wait seconds for it."""

        def load() -> None:
            with contextlib.suppress(Exception):  # the first search will report the problem
                self.embedder.embed_text("تصویر")
                self.text_embedder.embed_query("متن")
                self.categories.load()

        threading.Thread(target=load, name="warm-up", daemon=True).start()

    def watch(self) -> None:
        """Index now, and again whenever files change."""
        self.watcher = Watcher(lambda: self.index_in_background(files_only=True))
        self.watcher.start()
        self.index_in_background()

    def index_in_background(self, files_only: bool = False) -> None:
        """Start indexing, or make the current run look again when it is finished. ``files_only`` lets the histories of
        browsers wait if they were read a moment ago."""
        with self._lock:
            if not files_only:
                self._history_due = 0.0
            if self.progress.running:
                self._again = True
                return
            self.progress = Progress(running=True)
            self._thread = threading.Thread(target=self._run, name="indexer", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        def report(done: float, total: int) -> None:
            self.progress.done, self.progress.total = done, total

        while True:
            try:
                self.index(report)
            except Exception as error:  # shown in the web app; the next run starts afresh
                self.progress.error = f"{type(error).__name__}: {error}"
            with self._lock:
                if not self._again or self._stop.is_set():
                    self.progress.running = False
                    self.speech.release()
                    return
                self._again = False

    def close(self) -> None:
        self._stop.set()
        if self.watcher:
            self.watcher.close()
        if self._thread:
            self._thread.join(timeout=30)
