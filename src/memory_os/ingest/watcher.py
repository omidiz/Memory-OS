"""Notice changes in the watched folders. What changed is left to the scanner: events only say when to look."""

from __future__ import annotations

import contextlib
import os
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer
from watchdog.observers.api import ObservedWatch

from memory_os.ingest.scanner import EXTENSIONS

QUIET = (
    3.0  # seconds without changes before looking, so that files are not read while being written
)
LONGEST_WAIT = 60.0  # but a folder that never rests is still read now and then
RESCAN = 3600.0  # network drives and full watch lists give no events


class Watcher(FileSystemEventHandler):
    def __init__(self, on_change: Callable[[], None]):
        self.on_change = on_change
        self.unwatched: list[str] = []  # folders that are only read every RESCAN seconds
        self._watches: dict[Path, ObservedWatch] = {}
        self._changed, self._stop = threading.Event(), threading.Event()
        self._last = 0.0
        self._observer = Observer()
        self._observer.daemon = True
        self._thread = threading.Thread(target=self._run, name="watcher", daemon=True)

    def start(self) -> None:
        self._observer.start()
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        self._changed.set()
        self._observer.stop()
        for thread in (self._observer, self._thread):
            thread.join(timeout=5)

    def sync(self, folders: Iterable[Path]) -> None:
        """Watch exactly these folders. Those that failed before are tried again."""
        folders = set(folders)
        wanted = {
            f
            for f in folders
            if not any(f != other and f.is_relative_to(other) for other in folders)
        }
        for folder in [f for f in self._watches if f not in wanted or not f.is_dir()]:
            with contextlib.suppress(Exception):  # it may be gone already
                self._observer.unschedule(self._watches[folder])
            del self._watches[folder]
        self.unwatched = []
        for folder in wanted - self._watches.keys():
            if not folder.is_dir():  # not every system reports this
                self.unwatched.append(str(folder))
                continue
            try:
                self._watches[folder] = self._observer.schedule(self, str(folder), recursive=True)
            except OSError:  # for example, the system's limit on watches is reached
                self.unwatched.append(str(folder))

    def on_any_event(self, event: FileSystemEvent) -> None:
        # "opened" and the like are left out, or our own reading would start the next round.
        if event.event_type not in ("created", "modified", "moved", "deleted"):
            return
        if event.is_directory and event.event_type == "modified":
            return
        paths = [Path(os.fsdecode(p)) for p in (event.src_path, event.dest_path) if p]
        if event.is_directory or any(
            p.suffix.lower() in EXTENSIONS and not p.name.startswith(".") for p in paths
        ):
            self._last = time.monotonic()
            self._changed.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._changed.wait(RESCAN):
                start = time.monotonic()
                while (now := time.monotonic()) - self._last < QUIET and now - start < LONGEST_WAIT:
                    if self._stop.wait(QUIET / 10):
                        return
                self._changed.clear()
            if not self._stop.is_set():
                self.on_change()
