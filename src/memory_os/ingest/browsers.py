"""Read the history of browsers on this computer: titles, addresses and when they were visited last.

Nothing is fetched from the network, and only the browsers that a person has switched on are read. A browser keeps its
database locked, so a copy is read, which lies inside Memory OS's own private folder for that moment.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

COPY = "history-"  # prefix of the folder of a copy
COPY_ATTEMPTS = 3
# Chrome forgets by itself after 90 days. What is missing before that has been deleted by a person.
KEPT_BY_BROWSERS = timedelta(days=80)
_TRACKING = re.compile(
    r"utm_\w+|gclid|fbclid|msclkid|yclid|igshid|mc_[ce]id|ref_src", re.IGNORECASE
)
_COUNT = re.compile(r"^\(\d+\+?\)\s*")  # "(3) Inbox" and "(4) Inbox" are one page
_OWN = re.compile(r"localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|\[?::1\]?", re.IGNORECASE)


@dataclass(frozen=True)
class Profile:
    name: str  # "Firefox", or "Chrome, Profile 1"
    path: Path  # of the database


@dataclass(frozen=True)
class Visit:
    url: str
    title: str
    time: datetime  # local, the last one

    @property
    def site(self) -> str:
        return site_of(self.url)

    @property
    def sha256(self) -> str:
        """Pages of one site with the same title count as one: a mailbox has a new address for every view."""
        return hashed(f"page\n{self.site}\n{self.title}")


def hashed(text: str) -> str:
    return hashlib.sha256(text.encode(errors="replace")).hexdigest()


def site_of(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def profiles(home: Path | None = None) -> list[Profile]:
    """Every history on this computer, whether switched on or not."""
    home = home or Path.home()
    found: list[Profile] = []
    for name, folder in _chromium(home):
        for path in sorted([*folder.glob("History"), *folder.glob("*/History")]):
            profile = path.parent.name
            plain = path.parent == folder or profile == "Default"
            if path.is_file() and profile not in ("System Profile", "Guest Profile"):
                found.append(Profile(name if plain else f"{name}, {profile}", path))
    for folder in _firefox(home):
        paths = sorted(folder.glob("*/places.sqlite"), key=lambda p: -p.stat().st_mtime)
        for i, path in enumerate(paths):
            found.append(Profile("Firefox" if i == 0 else f"Firefox, {path.parent.name}", path))
    if sys.platform == "darwin" and (safari := home / "Library/Safari/History.db").exists():
        found.append(Profile("Safari", safari))
    return found


def _chromium(home: Path) -> Iterator[tuple[str, Path]]:
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
        roaming = Path(os.environ.get("APPDATA", home / "AppData/Roaming"))
        yield "Chrome", local / "Google/Chrome/User Data"
        yield "Edge", local / "Microsoft/Edge/User Data"
        yield "Brave", local / "BraveSoftware/Brave-Browser/User Data"
        yield "Vivaldi", local / "Vivaldi/User Data"
        yield "Chromium", local / "Chromium/User Data"
        yield "Opera", roaming / "Opera Software/Opera Stable"
    elif sys.platform == "darwin":
        support = home / "Library/Application Support"
        yield "Chrome", support / "Google/Chrome"
        yield "Edge", support / "Microsoft Edge"
        yield "Brave", support / "BraveSoftware/Brave-Browser"
        yield "Vivaldi", support / "Vivaldi"
        yield "Chromium", support / "Chromium"
        yield "Arc", support / "Arc/User Data"
        yield "Opera", support / "com.operasoftware.Opera"
    else:
        names = {
            "Chrome": ("google-chrome", "com.google.Chrome"),
            "Edge": ("microsoft-edge", "com.microsoft.Edge"),
            "Brave": ("BraveSoftware/Brave-Browser", "com.brave.Browser"),
            "Vivaldi": ("vivaldi", "com.vivaldi.Vivaldi"),
            "Chromium": ("chromium", "org.chromium.Chromium"),
            "Opera": ("opera", "com.opera.Opera"),
        }
        for name, (folder, flatpak) in names.items():
            yield name, home / ".config" / folder
            yield name, home / ".var/app" / flatpak / "config" / folder
        yield "Chromium", home / "snap/chromium/common/chromium"


def _firefox(home: Path) -> list[Path]:
    if sys.platform == "win32":
        return [
            Path(os.environ.get("APPDATA", home / "AppData/Roaming")) / "Mozilla/Firefox/Profiles"
        ]
    if sys.platform == "darwin":
        return [home / "Library/Application Support/Firefox/Profiles"]
    return [
        home / ".mozilla/firefox",
        home / ".config/mozilla/firefox",
        home / "snap/firefox/common/.mozilla/firefox",
        home / ".var/app/org.mozilla.firefox/.mozilla/firefox",
    ]


# Name of the file -> the question, and the moment from which it counts microseconds.
_CHROMIUM_START, _UNIX, _APPLE = datetime(1601, 1, 1), datetime(1970, 1, 1), datetime(2001, 1, 1)
_QUESTIONS = {
    "History": (
        "SELECT url, title, last_visit_time FROM urls WHERE hidden = 0 AND last_visit_time > 0",
        _CHROMIUM_START,
    ),
    "places.sqlite": (
        "SELECT url, title, last_visit_date FROM moz_places WHERE hidden = 0 AND last_visit_date > 0",
        _UNIX,
    ),
    "History.db": (
        """SELECT i.url, v.title, v.visit_time * 1000000 FROM history_visits v
           JOIN history_items i ON i.id = v.history_item ORDER BY v.visit_time""",
        _APPLE,
    ),
}


def read(path: Path, private: Path) -> dict[str, Visit]:
    """Address -> its last visit. ``private`` is the folder for the copy. Raises OSError or sqlite3.Error."""
    question, start = _QUESTIONS[path.name]
    for left in private.glob(f"{COPY}*"):  # from a run that was killed
        shutil.rmtree(left, ignore_errors=True)
    with tempfile.TemporaryDirectory(prefix=COPY, dir=private, ignore_cleanup_errors=True) as name:
        copy = _copy(path, Path(name))
        with closing(sqlite3.connect(copy)) as conn:
            rows = conn.execute(question).fetchall()
    visits: dict[str, Visit] = {}
    for url, title, microseconds in rows:
        url, title = clean(url), _COUNT.sub("", " ".join((title or "").split()))
        if url is None or not title or title == url:
            continue
        try:
            time = _local(start + timedelta(microseconds=microseconds))
        except (OverflowError, OSError, ValueError):  # no real date
            continue
        if url not in visits or visits[url].time <= time:
            visits[url] = Visit(url, title, time)
    return visits


def _copy(path: Path, folder: Path) -> Path:
    """Copy a database that its browser may be writing to."""
    files = [path.with_name(path.name + ending) for ending in ("", "-wal", "-journal")]

    def state() -> list[tuple[int, int] | None]:
        found = []
        for file in files:
            try:
                stat = file.stat()
                found.append((stat.st_size, stat.st_mtime_ns))
            except FileNotFoundError:
                found.append(None)
        return found

    for _ in range(COPY_ATTEMPTS):
        before = state()
        for file, there in zip(files, before, strict=True):
            (folder / file.name).unlink(missing_ok=True)
            if there or file == path:
                shutil.copyfile(file, folder / file.name)
        if state() == before:  # otherwise the parts may not belong together
            return folder / path.name
    raise OSError("The browser is writing to its history")


def _local(utc: datetime) -> datetime:
    """Like the other dates in the index: local, without a zone, in whole seconds."""
    return datetime.fromtimestamp(int((utc - _UNIX).total_seconds()))


def clean(url: str) -> str | None:
    """Without what only serves tracking, or None if it is no page of the web."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not host or _OWN.fullmatch(host):
        return None
    query = parts.query
    if _TRACKING.search(query):
        pairs = parse_qsl(query, keep_blank_values=True)
        query = urlencode([(k, v) for k, v in pairs if not _TRACKING.fullmatch(k)])
    fragment = (
        parts.fragment if parts.fragment.startswith(("!", "/")) else ""
    )  # an address, not a place in the page
    return urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, query, fragment))


def words_of(url: str) -> str:
    """The readable part of an address: "example.com/recipes/ghormeh-sabzi" -> "example.com recipes ghormeh sabzi"."""
    path = unquote(urlsplit(url).path, errors="replace")
    words = [w for w in re.split(r"[/\-_.+\s]+", path) if w and not _noise(w)]
    return " ".join([site_of(url), *words])[:200]


def _noise(word: str) -> bool:
    return (
        word in ("html", "htm", "php", "aspx", "index")
        or len(word) > 30
        or (any(c.isdigit() for c in word) and not word.isdigit())
    )
