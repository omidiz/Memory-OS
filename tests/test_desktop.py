import os
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from memory_os import desktop
from memory_os.config import Paths


@pytest.fixture
def paths(tmp_path):
    paths = Paths(tmp_path / "home")
    paths.create()
    return paths


def test_the_running_instance_is_found(paths):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/?token=right" else 401)
            self.end_headers()

        def log_message(self, *_):
            pass

    assert desktop.running(paths) is None
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/?token="
    desktop.remember_session(paths, url + "right")
    assert desktop.running(paths) == url + "right"
    if os.name == "posix":
        assert desktop.session_file(paths).stat().st_mode & 0o777 == 0o600
    desktop.remember_session(paths, url + "wrong")
    assert desktop.running(paths) is None
    desktop.remember_session(paths, url + "right")
    server.shutdown()
    server.server_close()
    assert desktop.running(paths) is None
    desktop.session_file(paths).write_text("damaged")
    assert desktop.running(paths) is None


def test_another_port_if_the_usual_one_is_taken():
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        taken = other.getsockname()[1]
        assert desktop.free_port(taken) not in (0, taken)
    assert desktop.free_port(taken) == taken


@pytest.mark.skipif(sys.platform == "win32", reason="CI installs the real thing on Windows")
@pytest.mark.parametrize("system", ["linux", "darwin"])
def test_the_entry_in_the_menu(tmp_path, monkeypatch, system):
    target = tmp_path / 'it\'s 100% "mine"' / "memory-os-app"
    target.parent.mkdir()
    target.write_text("#!/bin/sh\necho started\n")
    target.chmod(0o755)
    monkeypatch.setattr(desktop.sys, "platform", system)
    monkeypatch.setattr(desktop.sys, "argv", [str(target.parent / "memory-os")])
    monkeypatch.setattr(desktop.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    place = desktop.add_shortcut()
    assert place == desktop.add_shortcut()  # twice does no harm
    assert place.is_relative_to(tmp_path)
    if system == "darwin":
        script = place / "Contents/MacOS/memory-os-app"
        assert subprocess.run([script], capture_output=True, text=True).stdout == "started\n"
    else:
        command = next(x for x in place.read_text(encoding="utf-8").splitlines() if "Exec" in x)
        quoted = command.removeprefix('Exec="').removesuffix('"')
        assert Path(quoted.replace('\\"', '"').replace("%%", "%")) == target
    assert desktop.remove_shortcut()
    assert not place.exists()
    assert not desktop.remove_shortcut()
