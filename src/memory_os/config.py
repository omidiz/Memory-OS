"""Where the index lives. Everything Memory OS writes is inside one private directory."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_data_path


@dataclass(frozen=True)
class Paths:
    home: Path

    @property
    def db(self) -> Path:
        return self.home / "index.db"

    @property
    def thumbs(self) -> Path:
        return self.home / "thumbs"

    def thumb(self, sha256: str) -> Path:
        return self.thumbs / sha256[:2] / f"{sha256}.webp"

    def create(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        self.home.chmod(0o700)  # the index holds the text of every screenshot
        self.thumbs.mkdir(exist_ok=True)


def default_paths() -> Paths:
    override = os.environ.get("MEMORY_OS_HOME")
    return Paths(
        Path(override).expanduser().resolve()
        if override
        else user_data_path("memory-os", appauthor=False)
    )


def worker_threads() -> int:
    """Indexing runs in the background: leave half of the CPU to the person using the computer."""
    return max(1, (os.cpu_count() or 2) // 2)
