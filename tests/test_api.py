import io
import shutil
import time
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from memory_os.api import create_app
from memory_os.ingest import browsers
from test_history import chrome
from test_media import SIZE, film

BASE = "http://127.0.0.1:8765"
OURS = {"origin": BASE}
DATA = Path(__file__).parent / "data"


def wait(client):
    while client.get("/api/status").json()["progress"]["running"]:
        time.sleep(0.02)


@pytest.fixture
def client(engine):
    client = TestClient(create_app(engine, "secret", 8765), base_url=BASE, follow_redirects=False)
    yield client
    engine.close()


@pytest.fixture
def signed_in(client, engine, pictures, draw):
    assert client.get("/?token=secret").status_code == 303
    draw(pictures / "2024-05-12 a.png", "قرمز", "رسید پرداخت")
    draw(pictures / "b.png", "سبز")
    assert (
        client.post("/api/folders", json={"path": str(pictures)}, headers=OURS).status_code == 204
    )
    while client.get("/api/status").json()["progress"]["running"]:
        time.sleep(0.02)
    return client


def test_nothing_without_the_token(client):
    for path in (
        "/",
        "/?token=wrong",
        "/api/status",
        "/api/search?q=x",
        "/api/assets/1/file",
        "/api/assets/1/pages/1",
        "/api/assets/1/frame?time=0",
        "/api/assets/1/moments",
    ):
        assert client.get(path).status_code == 401
    client.cookies.set("memory_os_8765", "wrong")
    assert client.get("/api/status").status_code == 401


def test_other_host_names_are_refused(client):
    client.get("/?token=secret")
    for host in ("evil.example", "evil.example:8765", "127.0.0.1", "127.0.0.1:80"):
        assert client.get("/api/status", headers={"host": host}).status_code == 421


def test_changes_need_our_origin(signed_in):
    for headers in (
        {},
        {"origin": "https://evil.example"},
        {"origin": "http://127.0.0.1:9999"},
        {"origin": "null"},
    ):
        assert signed_in.post("/api/index", headers=headers).status_code == 403
        assert signed_in.delete("/api/assets/1", headers=headers).status_code == 403


def test_the_cookie_is_hidden_from_scripts_and_other_sites(client):
    cookie = client.get("/?token=secret").headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_search_and_images(signed_in):
    [first, *_] = signed_in.get("/api/search", params={"q": "رسید"}).json()["items"]
    assert (
        first["name"] == "2024-05-12 a.png"
        and first["snippet"] == [["رسید", True], [" پرداخت", False]]
        and first["taken_at"].startswith("2024-05-12")
    )
    assert signed_in.get(f"/api/assets/{first['id']}/thumb").headers["content-type"] == "image/webp"
    response = signed_in.get(f"/api/assets/{first['id']}/file")
    assert (
        response.headers["content-type"] == "image/png"
        and response.headers["x-content-type-options"] == "nosniff"
    )
    assert len(signed_in.get(f"/api/assets/{first['id']}/similar").json()["items"]) == 1


def test_recent_and_date_filter(signed_in):
    assert len(signed_in.get("/api/search").json()["items"]) == 2
    items = signed_in.get("/api/search", params={"end": "2024-05-12"}).json()["items"]
    assert [i["name"] for i in items] == ["2024-05-12 a.png"]


def test_only_indexed_images_can_be_opened(signed_in):
    for path in (
        "/api/assets/999/file",
        "/api/assets/..%2f..%2fetc%2fpasswd/file",
        "/..%2f..%2fetc%2fpasswd",
    ):
        assert signed_in.get(path).status_code in (404, 422)


def test_forget(signed_in):
    [first, *_] = signed_in.get("/api/search", params={"q": "رسید"}).json()["items"]
    assert signed_in.delete(f"/api/assets/{first['id']}", headers=OURS).status_code == 204
    assert signed_in.get(f"/api/assets/{first['id']}/thumb").status_code == 404
    assert len(signed_in.get("/api/search").json()["items"]) == 1


def test_a_wrong_folder_is_explained(signed_in):
    response = signed_in.post("/api/folders", json={"path": "/does/not/exist"}, headers=OURS)
    assert (response.status_code, response.json()["detail"]) == (400, "not_a_folder")


def test_documents(signed_in, pictures):
    shutil.copy(DATA / "persian.pdf", pictures / "c.pdf")
    (pictures / "d.md").write_bytes("<script>alert(1)</script> يادداشت".encode("cp1256"))
    signed_in.post("/api/index", headers=OURS)
    while signed_in.get("/api/status").json()["progress"]["running"]:
        time.sleep(0.02)
    [item, *_] = signed_in.get("/api/search", params={"q": "دوپامین"}).json()["items"]
    assert (item["name"], item["page"], item["pages"], item["thumb"]) == ("c.pdf", 2, 2, True)
    assert ["دوپامین", True] in item["snippet"]
    url = f"/api/assets/{item['id']}"
    assert signed_in.get(f"{url}/pages/2").headers["content-type"] == "image/webp"
    assert [signed_in.get(f"{url}/pages/{n}").status_code for n in (0, 3, -1)] == [404] * 3
    assert signed_in.get(f"{url}/file").headers["content-type"] == "application/pdf"

    items = signed_in.get("/api/search", params={"kind": "document"}).json()["items"]
    assert sorted(i["name"] for i in items) == ["c.pdf", "d.md"]
    [note] = [i for i in items if i["name"] == "d.md"]
    response = signed_in.get(f"/api/assets/{note['id']}/file")
    assert (
        response.headers["content-type"] == "text/plain; charset=utf-8"
        and "يادداشت" in response.text
    )
    assert signed_in.get(f"/api/assets/{note['id']}/pages/1").status_code == 404
    assert signed_in.get("/api/search", params={"kind": "x"}).status_code == 422


def test_timeline_duplicates_and_categories(signed_in, engine):
    months = signed_in.get("/api/timeline").json()
    assert {
        "year": 1403,
        "month": 2,
        "start": "2024-04-20",
        "end": "2024-05-20",
        "count": 1,
    } in months
    assert signed_in.get("/api/duplicates").json() == []
    [first, *_] = signed_in.get("/api/search", params={"q": "رسید"}).json()["items"]
    url = f"/api/assets/{first['id']}/categories"
    assert signed_in.put(f"{url}/food", params={"member": True}).status_code == 403  # no origin
    assert signed_in.put(f"{url}/food", params={"member": True}, headers=OURS).status_code == 204
    assert "food" in signed_in.get(url).json()
    items = signed_in.get("/api/search", params={"category": "food"}).json()["items"]
    assert [i["name"] for i in items] == ["2024-05-12 a.png"]
    assert signed_in.put(f"{url}/x", params={"member": True}, headers=OURS).status_code == 422
    assert signed_in.get("/api/search", params={"category": "x"}).status_code == 422


def test_more_results(signed_in):
    def page(**params):
        return [
            i["id"]
            for i in signed_in.get("/api/search", params={"limit": 1, **params}).json()["items"]
        ]

    for q in ("", "رسید"):
        first, second = page(q=q), page(q=q, offset=1)
        assert len(first) == len(second) == 1 and first != second
        assert page(q=q, offset=2) == []


def test_videos_play_from_the_moment_that_was_found(signed_in, engine, pictures):
    film(pictures / "trip.mkv", [("قرمز", 4), ("آبی", 4)], sound=8)
    engine.ocr.texts[SIZE] = "شیراز"
    engine.speech.sentences = [(1, 2, "سلام"), (6, 7, "خداحافظ")]
    engine.index()
    [item] = signed_in.get("/api/search", params={"q": "خداحافظ", "kind": "video"}).json()["items"]
    assert (item["kind"], round(item["time"]), round(item["seconds"])) == ("video", 6, 8)
    assert ["خداحافظ", True] in item["snippet"]

    url = f"/api/assets/{item['id']}"
    moments = signed_in.get(f"{url}/moments").json()
    assert [round(t) for t in moments["scenes"]] == [0, 4]
    assert [(line["text"], line["spoken"]) for line in moments["lines"]] == [
        ("شیراز", False),
        ("سلام", True),
        ("خداحافظ", True),
    ]

    whole = (pictures / "trip.mkv").read_bytes()
    part = signed_in.get(f"{url}/file", headers={"range": "bytes=100-199"})
    assert (part.status_code, part.content) == (206, whole[100:200])
    assert part.headers["content-type"] == "video/webm"

    def colour(time):
        response = signed_in.get(f"{url}/frame", params={"time": time})
        assert response.headers["cache-control"] == "no-store"
        return Image.open(io.BytesIO(response.content)).convert("RGB").getpixel((50, 50))

    assert colour(1)[0] > 150 > colour(5)[0]
    assert signed_in.get(f"{url}/frame", params={"time": -1}).status_code == 422
    picture = signed_in.get("/api/search", params={"kind": "image"}).json()["items"][0]
    assert signed_in.get(f"/api/assets/{picture['id']}/frame?time=0").status_code == 404
    (pictures / "trip.mkv").write_bytes(b"damaged since")
    assert signed_in.get(f"{url}/frame", params={"time": 1}).status_code == 422


def test_switching_on_a_browser(client, engine, tmp_path, monkeypatch):
    now = datetime.now()
    path = chrome(
        tmp_path / "History",
        [("https://cats.example/a", "غذای گربه", now), ("https://cars.example/", "ماشین", now)],
    )
    monkeypatch.setattr(browsers, "profiles", lambda: [browsers.Profile("Chrome", path)])
    client.get("/?token=secret")
    [found] = client.get("/api/histories").json()["browsers"]
    assert found == {"path": str(path), "name": "Chrome", "on": False, "pages": 0, "error": None}

    def change(method, where, **body):
        return client.request(method, where, json=body, headers=OURS).status_code

    assert change("POST", "/api/histories", path=str(engine.paths.db)) == 400
    assert change("POST", "/api/histories", path=str(path)) == 204
    wait(client)
    status = client.get("/api/status").json()["counts"]
    assert (status["done"], status["pages"]) == (0, 2)
    page = client.get("/api/search", params={"q": "پیشی"}).json()["items"][0]
    assert (page["kind"], page["name"]) == ("page", "غذای گربه")
    assert client.get(f"/api/assets/{page['id']}/file").status_code == 404
    assert client.get("/api/search").json()["items"] == []
    assert len(client.get("/api/search", params={"kind": "page"}).json()["items"]) == 2
    assert change("POST", "/api/sites/forgotten", site="nothing") == 400
    assert change("POST", "/api/sites/forgotten", site="cats.example") == 204
    assert client.get("/api/histories").json()["forgotten"] == ["cats.example"]
    assert client.get("/api/status").json()["counts"]["pages"] == 1
    assert change("DELETE", "/api/sites/forgotten", site="cats.example") == 204
    wait(client)
    assert client.get("/api/status").json()["counts"]["pages"] == 2
    assert change("DELETE", "/api/histories", path=str(path)) == 204
    wait(client)
    assert client.get("/api/status").json()["counts"]["pages"] == 0


def test_stopping_from_the_page(client, engine):
    client.get("/?token=secret")
    assert client.post("/api/quit", headers=OURS).status_code == 501
    stopped = []
    app = create_app(engine, "secret", 8765, lambda: stopped.append(True))
    other = TestClient(app, base_url=BASE, follow_redirects=False)
    other.get("/?token=secret")
    assert other.post("/api/quit").status_code == 403
    assert not stopped
    assert other.post("/api/quit", headers=OURS).status_code == 204
    assert stopped
