"""Put everything a release needs into dist/, after `npm run build`:

python install/build.py https://github.com/omidiz/Memory-OS/releases/download/v0.1.0
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
DIST = HERE.parent / "dist"


def main(release: str) -> None:
    if not (HERE.parent / "src/memory_os/static/index.html").is_file():
        raise SystemExit("Build the web app first: cd web && npm ci && npm run build")
    for old in DIST.glob("*.whl"):
        old.unlink()
    subprocess.run(["uv", "build", "--wheel", "--out-dir", DIST], check=True)
    [wheel] = DIST.glob("*.whl")
    export = ["uv", "export", "--locked", "--no-default-groups", "--no-emit-project", "--no-hashes"]
    subprocess.run([*export, "--quiet", "--output-file", DIST / "constraints.txt"], check=True)
    for name in ("install.sh", "install.ps1"):
        script = (HERE / name).read_text(encoding="utf-8")
        script = script.replace("@RELEASE@", release).replace("@WHEEL@", wheel.name)
        (DIST / name).write_text(script, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main(*sys.argv[1:])
