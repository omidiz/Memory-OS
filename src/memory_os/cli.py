"""The `memory-os` command."""

from __future__ import annotations

import secrets
import sys
import webbrowser
from pathlib import Path
from typing import Annotated

import typer

from memory_os import db, library
from memory_os.config import default_paths
from memory_os.engine import Engine, default_models

app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Search your images, documents, videos and recordings, in Persian, on your own computer.",
)
ADD_ERRORS = {
    "not_a_folder": "this is not a folder",
    "own_data": "this folder holds Memory OS's own index",
}
PathArg = Annotated[Path, typer.Argument(help="A file or folder")]


def _connect():
    paths = default_paths()
    paths.create()
    return paths, db.connect(paths.db)


@app.command()
def add(path: PathArg) -> None:
    """Watch a folder. Run `index` (or `serve`) afterwards."""
    paths, conn = _connect()
    try:
        library.add_folder(conn, paths, path)
    except ValueError as error:
        raise typer.BadParameter(ADD_ERRORS[error.args[0]]) from error
    typer.echo(f"Added {path.expanduser().resolve()}")


@app.command()
def index() -> None:
    """Read new and changed files. Safe to interrupt: it continues where it stopped."""
    engine = Engine(default_paths(), *default_models())

    def show(done: float, total: int) -> None:
        if total:
            typer.echo(f"\r{done:.1f}/{total} files", nl=done == total, err=True)

    try:
        report = engine.index(show)
    except KeyboardInterrupt:
        typer.echo("\nStopped. Run `memory-os index` to continue.", err=True)
        raise typer.Exit(130) from None
    typer.echo(f"{report.added} new, {report.removed} removed")
    for path in report.unreadable:
        typer.echo(f"Could not read {path}; what was indexed there is kept", err=True)
    failed = library.counts(engine.connect())["failed"]
    if failed:
        typer.echo(f"{failed} files could not be processed (see `memory-os status`)", err=True)


@app.command()
def search(query: list[str], limit: int = 10) -> None:
    """Find files, for example: memory-os search "رسید پرداخت ماه پیش" """
    from memory_os.search import service

    engine = Engine(default_paths(), *default_models())
    conn = engine.connect()
    results = service.search(conn, engine, " ".join(query), limit=limit)
    if results.query.period:
        typer.echo(
            f"Preferring {results.query.period.start} to {results.query.period.end}", err=True
        )
    for hit in results.hits:
        row = conn.execute(
            """SELECT a.taken_at, l.path, (SELECT page FROM parts WHERE id = ?) AS page
               FROM assets a JOIN locations l ON l.asset_id = a.id WHERE a.id = ?""",
            (hit.part_id, hit.asset_id),
        ).fetchone()
        why = "text" if hit.by_text else "meaning" if hit.part_id else "looks"
        page = f" (page {row['page']})" if row["page"] else ""
        time = (
            f" (at {int(hit.time) // 60}:{int(hit.time) % 60:02})" if hit.time is not None else ""
        )
        typer.echo(f"{row['taken_at'][:10]}  {why:7}  {row['path']}{page}{time}")


@app.command()
def serve(
    port: int = 8765,
    host: Annotated[str, typer.Option(help="Only change this inside a container")] = "127.0.0.1",
    open_browser: Annotated[bool, typer.Option("--open/--no-open")] = True,
) -> None:
    """Open the web app and keep the index up to date."""
    import uvicorn

    from memory_os.api import create_app

    engine = Engine(default_paths(), *default_models())
    token = secrets.token_urlsafe(32)
    url = f"http://127.0.0.1:{port}/?token={token}"
    typer.echo(f"Memory OS is at {url}\nThe link is private to this run. Press Ctrl+C to stop.")
    engine.warm_up()
    engine.watch()
    if open_browser:
        webbrowser.open(url)
    try:
        # No access log: it would write every search to the terminal.
        uvicorn.run(
            create_app(engine, token, port),
            host=host,
            port=port,
            log_level="warning",
            access_log=False,
        )
    finally:
        engine.close()


@app.command()
def mcp() -> None:
    """Let an AI assistant search your index (Model Context Protocol, over stdin and stdout). The assistant starts this
    itself. What it reads is sent to wherever the assistant runs."""
    from memory_os.mcp_server import create_server

    engine = Engine(default_paths(), *default_models())
    engine.warm_up()
    create_server(engine).run()


@app.command()
def status() -> None:
    """Show the folders, the counts and the files that failed."""
    paths, conn = _connect()
    typer.echo(f"Index: {paths.db}")
    for folder in library.folders(conn):
        typer.echo(f"Folder: {folder}")
    typer.echo("  ".join(f"{name}: {n}" for name, n in library.counts(conn).items()))
    for row in conn.execute(
        "SELECT a.error, l.path FROM assets a JOIN locations l ON l.asset_id = a.id WHERE a.status = 'failed'"
    ):
        typer.echo(f"Failed: {row['path']} ({row['error']})")


@app.command()
def forget(path: PathArg) -> None:
    """Erase a file or folder from the index and never read it again. The file itself is kept."""
    paths, conn = _connect()
    typer.echo(f"Forgot {library.forget_path(conn, paths, path)} files")


@app.command()
def purge(yes: Annotated[bool, typer.Option("--yes", help="Do not ask")] = False) -> None:
    """Delete the whole index. Your own files are kept."""
    paths = default_paths()
    if not yes:
        typer.confirm(f"Delete the index in {paths.home}?", abort=True)
    library.purge(paths)
    typer.echo("Index deleted")


@app.command()
def download() -> None:
    """Fetch the models now (about 1.5 GB), so that everything afterwards works offline."""
    for model in default_models():
        model.download()
    typer.echo("Models are ready")


if sys.platform == "win32":  # the default Windows code page cannot print Persian
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
