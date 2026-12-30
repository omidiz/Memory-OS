import time

import pytest
from fastapi.testclient import TestClient

from memory_os.api import create_app

BASE = "http://127.0.0.1:8765"
OURS = {"origin": BASE}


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
    for path in ("/", "/?token=wrong", "/api/status", "/api/search?q=x", "/api/assets/1/file"):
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
