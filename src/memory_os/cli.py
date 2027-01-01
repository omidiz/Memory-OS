"""The `memory-os` command."""

from __future__ import annotations

import secrets
import sys
import webbrowser
from pathlib import Path
from typing import Annotated

import typer

from memory_os import db, desktop, library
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
def browsers(
    on: Annotated[str, typer.Option(help="Name of a browser whose history may be read")] = "",
    off: Annotated[str, typer.Option(help="Name of a browser to erase from the index")] = "",
) -> None:
    """List the browsers on this computer, and choose whose history can be searched. None is read unless you say so."""
    paths, conn = _connect()
    for name, switch_on in ((on, True), (off, False)):
        if not name:
            continue
        found = [b for b in library.histories(conn) if b["name"].lower() == name.lower()]
        if not found:
            raise typer.BadParameter(f"no browser is called {name}; run `memory-os browsers`")
        for browser in found:
            if switch_on:
                library.add_history(conn, Path(browser["path"]))
            else:
                library.remove_history(conn, paths, Path(browser["path"]))
    for browser in library.histories(conn):
        state = f"on, {browser['pages']} pages" if browser["on"] else "off"
        typer.echo(f"{browser['name']}: {state}  ({browser['path']})")
        if browser["error"]:
            typer.echo(f"  could not be read: {browser['error']}", err=True)
    if on:
        typer.echo("Run `index` (or `serve`) to read it")


@app.command()
def index() -> None:
    """Read new and changed files. Safe to interrupt: it continues where it stopped."""
    engine = Engine(default_paths(), *default_models())

    def show(done: float, total: int) -> None:
        if total:
            typer.echo(f"\r{done:.1f}/{total} items", nl=done == total, err=True)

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

    def quit_() -> None:
        server.should_exit = True

    # No access log: it would write every search to the terminal.
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(engine, token, port, quit_),
            host=host,
            port=port,
            log_level="warning",
            access_log=False,
        )
    )
    desktop.remember_session(engine.paths, url)
    engine.warm_up()
    engine.watch()
    if open_browser:
        webbrowser.open(url)
    try:
        server.run()
    finally:
        desktop.session_file(engine.paths).unlink(missing_ok=True)
        engine.close()


@app.command()
def shortcut(
    remove: Annotated[bool, typer.Option("--remove", help="Take it away again")] = False,
) -> None:
    """Put Memory OS in the menu of your system, so that it starts without a terminal."""
    if remove:
        typer.echo("Removed" if desktop.remove_shortcut() else "There was none")
    else:
        typer.echo(f"Added {desktop.add_shortcut()}")


@app.command()
def mcp(
    with_history: Annotated[
        bool, typer.Option("--with-history", help="Let it search pages from your browsers too")
    ] = False,
) -> None:
    """Let an AI assistant search your index (Model Context Protocol, over stdin and stdout). The assistant starts this
    itself. What it reads is sent to wherever the assistant runs."""
    from memory_os.mcp_server import create_server

    engine = Engine(default_paths(), *default_models())
    engine.warm_up()
    create_server(engine, with_history).run()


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
def forget_site(
    site: Annotated[str, typer.Argument(help="For example: example.com")],
    undo: Annotated[bool, typer.Option("--undo", help="Allow it again")] = False,
) -> None:
    """Erase all pages of a site that came from a browser, and never remember one again."""
    paths, conn = _connect()
    try:
        if undo:
            typer.echo(
                "Allowed again" if library.allow_site(conn, site) else "It was not forgotten"
            )
        else:
            typer.echo(f"Forgot {library.forget_site(conn, paths, site)} pages")
    except ValueError as error:
        raise typer.BadParameter("this is not the address of a site") from error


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
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:  # a program without a terminal has none
            stream.reconfigure(encoding="utf-8")
