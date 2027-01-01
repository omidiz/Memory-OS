"""Starting Memory OS like any other program: an entry in the menu of the system, and one window for one person.

The entry is made on this computer, so the system does not warn about a program from an unknown maker.
"""

from __future__ import annotations

import json
import os
import plistlib
import shlex
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request
import webbrowser
from http.cookiejar import CookieJar
from importlib.resources import files
from pathlib import Path

from memory_os.config import Paths, default_paths

NAME = "Memory OS"
PROGRAM = "memory-os-app"  # has no terminal window; see pyproject.toml


def session_file(paths: Paths) -> Path:
    return paths.home / "session.json"


def remember_session(paths: Paths, url: str) -> None:
    """So that starting it twice opens the running one. The link is a key: only its owner may read the file."""
    file = session_file(paths)
    file.unlink(missing_ok=True)
    with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        json.dump({"url": url}, out)


def running(paths: Paths) -> str | None:
    """The link to the instance that already runs for this index."""
    try:
        url = json.loads(session_file(paths).read_text(encoding="utf-8"))["url"]
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(CookieJar())
        )
        with opener.open(url, timeout=3) as response:  # the link leads to the page, or to an error
            return url if response.status == 200 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def free_port(wanted: int) -> int:
    """``wanted``, or any other if another program has it."""
    for port in (wanted, 0):
        with socket.socket() as probe:
            if sys.platform != "win32":  # as the server does, or a restart would have to wait
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return probe.getsockname()[1]
    raise OSError("No free port")


def launch() -> None:
    """What the entry in the menu runs."""
    paths = default_paths()
    paths.create()
    if url := running(paths):
        webbrowser.open(url)
        return
    # There is no terminal to write to, and on Windows not even an output.
    log = (paths.home / "app.log").open("w", encoding="utf-8", errors="replace", buffering=1)
    sys.stdout = sys.stderr = log
    from memory_os.cli import serve

    serve(port=free_port(8765), host="127.0.0.1", open_browser=True)


def program() -> Path:
    """The installed command, beside the running one."""
    name = f"{PROGRAM}.exe" if sys.platform == "win32" else PROGRAM
    for folder in (Path(sys.argv[0]).resolve().parent, Path(sys.executable).parent):
        if (folder / name).is_file():
            return folder / name
    if found := shutil.which(PROGRAM):
        return Path(found)
    raise FileNotFoundError(f"{name} is not installed")


def shortcut() -> Path:
    """Where the entry in the menu is, or would be."""
    home = Path.home()
    if sys.platform == "win32":
        roaming = Path(os.environ.get("APPDATA", home / "AppData/Roaming"))
        return roaming / f"Microsoft/Windows/Start Menu/Programs/{NAME}.lnk"
    if sys.platform == "darwin":
        return home / f"Applications/{NAME}.app"
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
    return data / "applications/memory-os.desktop"


def add_shortcut() -> Path:
    place, target = shortcut(), program()
    remove_shortcut()
    place.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        # The paths travel in the environment, so nothing in them can be taken for a command.
        script = (
            "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:MEMORY_OS_LINK);"
            "$s.TargetPath = $env:MEMORY_OS_TARGET; $s.Save()"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, "MEMORY_OS_LINK": str(place), "MEMORY_OS_TARGET": str(target)},
            check=True,
        )
    elif sys.platform == "darwin":
        folder = place / "Contents/MacOS"
        folder.mkdir(parents=True)
        script = folder / PROGRAM
        script.write_text(f"#!/bin/sh\nexec {shlex.quote(str(target))}\n", encoding="utf-8")
        script.chmod(0o755)
        info = {
            "CFBundleName": NAME,
            "CFBundleIdentifier": "io.github.omidiz.memory-os",
            "CFBundleExecutable": PROGRAM,
            "CFBundlePackageType": "APPL",
            "LSUIElement": True,  # its window is in the browser
        }
        with (place / "Contents/Info.plist").open("wb") as out:
            plistlib.dump(info, out)
    else:
        command = str(target).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
        icon = files("memory_os") / "static/icon.svg"
        place.write_text(
            "[Desktop Entry]\nType=Application\n"
            f"Name={NAME}\nName[fa]=حافظه\nComment[fa]=جست‌وجو در فایل‌های خودت\n"
            f'Exec="{command}"\nIcon={icon}\nCategories=Utility;\nTerminal=false\n',
            encoding="utf-8",
        )
    return place


def remove_shortcut() -> bool:
    place = shortcut()
    if place.is_dir():
        shutil.rmtree(place)
    elif place.exists():
        place.unlink()
    else:
        return False
    return True
