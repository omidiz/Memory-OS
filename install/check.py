"""Start the installed program the way its entry in the menu does, and stop it again. Needs no model.

uv run --no-project python install/check.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path


def entry() -> list[str]:
    """What a click on the entry starts."""
    home = Path.home()
    if sys.platform == "win32":
        link = Path(os.environ["APPDATA"], "Microsoft/Windows/Start Menu/Programs/Memory OS.lnk")
        assert link.is_file(), link
        return ["cmd", "/c", "start", "/wait", "", str(link)]
    if sys.platform == "darwin":
        script = home / "Applications/Memory OS.app/Contents/MacOS/memory-os-app"
        subprocess.run(["plutil", "-lint", script.parents[1] / "Info.plist"], check=True)
        return [str(script)]
    lines = (home / ".local/share/applications/memory-os.desktop").read_text("utf-8").splitlines()
    return [next(x for x in lines if x.startswith("Exec=")).removeprefix("Exec=").strip('"')]


def main() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        home = Path(name)
        env = {**os.environ, "MEMORY_OS_HOME": name, "HF_HUB_OFFLINE": "1", "BROWSER": "true"}
        program = subprocess.Popen(entry(), env=env)
        try:
            session = home / "session.json"
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
            for _ in range(120):
                time.sleep(0.5)
                try:
                    url = json.loads(session.read_text("utf-8"))["url"]
                    page = opener.open(url, timeout=5).read().decode()
                    break
                except (OSError, ValueError):
                    continue
            else:
                raise SystemExit("It did not start")
            assert 'id="root"' in page
            base = url.partition("/?")[0]
            status = json.load(opener.open(f"{base}/api/status"))
            assert status["can_quit"], status
            print("It runs at", base)
            # A second start finds the first one and ends at once.
            assert subprocess.run(entry(), env=env, timeout=60).returncode == 0
            quit_ = urllib.request.Request(f"{base}/api/quit", b"", {"Origin": base})
            assert opener.open(quit_).status == 204
            program.wait(60)
            assert not session.exists()
            print("It stopped")
        finally:
            if (home / "app.log").is_file():
                print((home / "app.log").read_text("utf-8"))
            if program.poll() is None:
                program.kill()


if __name__ == "__main__":
    main()
