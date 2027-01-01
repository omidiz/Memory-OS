import asyncio
import base64
import io
import json
from contextlib import closing
from datetime import datetime

import pytest
from mcp import Client
from PIL import Image

from memory_os import library
from memory_os.ingest import browsers
from memory_os.mcp_server import PAGE, create_server
from test_history import chrome
from test_media import SIZE, film


@pytest.fixture
def call(engine, pictures, draw):
    """call(tool, **arguments) -> the result, asked by a real client."""
    draw(pictures / "2024-05-12 paid.png", "قرمز", "رسید پرداخت\nمبلغ ۲۵۰ تومان")
    (pictures / "note.md").write_text("پیشی ما\n" + "میو " * PAGE, encoding="utf-8")
    film(pictures / "trip.mkv", [("سبز", 3), ("آبی", 3)], sound=6)
    engine.ocr.texts[SIZE] = "شیراز"
    engine.speech.sentences = [(4, 5, "خداحافظ دوستان")]
    conn = engine.connect()
    library.add_folder(conn, engine.paths, pictures)
    engine.index()
    before = list(conn.iterdump())

    def ask(tool, **arguments):
        async def run():
            async with Client(create_server(engine)) as client:
                return await client.call_tool(tool, arguments)

        return asyncio.run(run())

    yield ask
    assert list(conn.iterdump()) == before  # it can only look
    conn.close()


def texts(result):
    assert not result.is_error, result.content
    return [json.loads(block.text) for block in result.content]


def test_every_tool_is_marked_as_only_looking(engine):
    async def run():
        async with Client(create_server(engine)) as client:
            return (await client.list_tools()).tools

    tools = asyncio.run(run())
    assert {tool.name for tool in tools} == {"search_memory", "read_item", "view_item"}
    assert all(tool.annotations.read_only_hint for tool in tools)
    assert all(tool.description for tool in tools)


def test_searching(call, pictures):
    paid, *_ = texts(call("search_memory", query="رسید پرداخت"))
    assert (paid["kind"], paid["date"], paid["found_by"]) == ("image", "2024-05-12", "words")
    assert "رسید" in paid["text"]
    assert str(pictures) not in json.dumps(paid)
    [trip] = texts(call("search_memory", query="خداحافظ", kind="video"))
    assert trip["seconds"] == pytest.approx(4, abs=0.1)
    assert texts(call("search_memory", query="رسید", start="2030-01-01")) == []
    assert len(texts(call("search_memory", query="رسید", limit=1))) == 1
    assert call("search_memory", query="").is_error
    assert call("search_memory", query="x", limit=1000).is_error


def test_reading(call, pictures):
    [note] = texts(call("search_memory", query="گربه", kind="document"))
    [first] = texts(call("read_item", item_id=note["id"]))
    assert first["paths"] == [str(pictures / "note.md")]
    assert len(first["text"]) == PAGE
    [rest] = texts(call("read_item", item_id=note["id"], offset=first["next_offset"]))
    assert rest["text"]
    [trip] = texts(call("search_memory", query="خداحافظ", kind="video"))
    [trip] = texts(call("read_item", item_id=trip["id"]))
    assert trip["text"] == "[0] شیراز\n[4] خداحافظ دوستان"
    assert call("read_item", item_id=999).is_error


def test_seeing(call, pictures):
    def colour(result):
        [block] = result.content
        assert block.mime_type == "image/jpeg"
        return Image.open(io.BytesIO(base64.b64decode(block.data))).getpixel((20, 20))

    [trip] = texts(call("search_memory", query="خداحافظ", kind="video"))
    green, blue = (colour(call("view_item", item_id=trip["id"], seconds=s)) for s in (1, 5))
    assert green[1] > 150 > blue[1]
    [paid] = texts(call("search_memory", query="رسید", kind="image"))
    assert colour(call("view_item", item_id=paid["id"]))[0] > 150
    [note] = texts(call("search_memory", query="گربه", kind="document"))
    assert call("view_item", item_id=note["id"]).is_error


def test_pages_of_a_browser_only_if_allowed(engine, tmp_path, monkeypatch):
    address = "https://cats.example/food?key=secret"
    path = chrome(tmp_path / "History", [(address, "غذای گربه", datetime.now())])
    monkeypatch.setattr(browsers, "profiles", lambda: [browsers.Profile("Chrome", path)])
    with closing(engine.connect()) as conn:
        library.add_history(conn, path)
    engine.index()

    async def run(**options):
        async with Client(create_server(engine, **options)) as client:
            found = await client.call_tool("search_memory", {"query": "پیشی"})
            return found, await client.call_tool("read_item", {"item_id": 1})

    found, page = asyncio.run(run())
    assert texts(found) == []
    assert page.is_error
    found, page = asyncio.run(run(history=True))
    assert texts(found)[0]["address"] == "https://cats.example/food"
    assert texts(page)[0]["paths"] == ["https://cats.example/food"]
