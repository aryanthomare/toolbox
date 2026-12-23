import io
import re

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from toolbox.app import Settings, create_app
from toolbox.models import PartFields

PASSWORD, TOKEN = "correct horse", "agent-token-123"
AGENT = {"Authorization": f"Bearer {TOKEN}"}


def png():
    out = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def app(tmp_path):
    return create_app(Settings(data=tmp_path / "library", password=PASSWORD, token=TOKEN))


@pytest.fixture
def anon(app):
    with TestClient(app, base_url="https://testserver") as client:
        yield client


@pytest.fixture
def web(app, anon):
    client = TestClient(app, base_url="https://testserver")
    assert client.post("/api/login", json={"password": PASSWORD}).status_code == 204
    return client


@pytest.mark.parametrize("missing", ["TOOLBOX_DATA", "TOOLBOX_PASSWORD", "TOOLBOX_TOKEN"])
def test_missing_secret_stops_start(monkeypatch, tmp_path, missing):
    for name in ("TOOLBOX_DATA", "TOOLBOX_PASSWORD", "TOOLBOX_TOKEN"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv(missing, "")
    with pytest.raises(SystemExit, match=missing):
        Settings.from_env()


def test_settings_defaults(monkeypatch, tmp_path):
    for name in ("TOOLBOX_DATA", "TOOLBOX_PASSWORD", "TOOLBOX_TOKEN"):
        monkeypatch.setenv(name, str(tmp_path))
    for name in ("TOOLBOX_HOST", "TOOLBOX_PORT", "TOOLBOX_URL"):
        monkeypatch.setenv(name, "")
    settings = Settings.from_env()
    assert (settings.host, settings.port, settings.url) == ("127.0.0.1", 8765, "http://127.0.0.1:8765")


def test_every_api_route_needs_login(app, anon):
    routes = [
        (method, path)
        for path, methods in app.openapi()["paths"].items()
        for method in methods
        if path.startswith("/api") and path != "/api/login"
    ]
    assert len(routes) >= 10
    for method, path in routes:
        assert anon.request(method, path).status_code == 401, (method, path)
    for path in ("/docs", "/openapi.json", "/anything", "//api/parts"):
        assert anon.get(path).status_code == 401, path


def test_password_and_token_work(anon, web):
    assert anon.get("/api/parts", headers=AGENT).json() == []
    assert web.get("/api/parts").json() == []
    cookie = web.cookies.jar.__iter__().__next__()
    assert cookie.secure and cookie.has_nonstandard_attr("httponly")
    web.post("/api/logout")
    assert web.get("/api/parts").status_code == 401


def test_wrong_password_and_token_fail(anon):
    assert anon.post("/api/login", json={"password": "wrong é"}).status_code == 401
    for value in ("Bearer nope", "Bearer ", TOKEN, "Bearer é".encode()):
        assert anon.get("/api/parts", headers={"Authorization": value}).status_code == 401


def test_agent_cannot_delete(anon, web):
    web.post("/api/parts", json={"name": "Servo"})
    assert anon.delete("/api/parts/servo", headers=AGENT).status_code == 403
    assert web.get("/api/parts/servo").status_code == 200
    assert web.delete("/api/parts/servo").status_code == 204
    assert web.get("/api/parts/servo").status_code == 404


def test_photo_too_large(web):
    web.post("/api/parts", json={"name": "Servo"})
    big = b"x" * (20 * 1024 * 1024 + 1)
    assert web.post("/api/parts/servo/photos", files={"file": big}).status_code == 413
    # far over the limit is refused from the declared length, before the body is stored
    assert web.post("/api/parts/servo/photos", content=b"", headers={"Content-Length": "9999999999"}).status_code == 413
    assert web.post("/api/parts/servo/photos", content=iter([b"x"])).status_code == 411


def test_photo_name_must_belong_to_part(web):
    web.post("/api/parts", json={"name": "Servo"})
    assert web.get("/api/parts/servo/photos/other.jpg").status_code == 404
    assert web.get("/api/parts/servo/photos/..%2Fpart.json").status_code == 404


def test_part_lifecycle(web):
    assert web.post("/api/parts", json={"name": "Servo", "quantity": 2, "location": "B2"}).status_code == 201
    assert web.patch("/api/parts/servo", json={"category": "Motors"}).json()["category"] == "Motors"
    assert web.post("/api/parts/servo/quantity", json={"delta": -1}).json()["quantity"] == 1
    part = web.post("/api/parts/servo/photos", files={"file": png()}).json()
    photo = web.get(f"/api/parts/servo/photos/{part['photos'][0]}")
    assert photo.headers["content-type"] == "image/jpeg"
    assert photo.content.startswith(b"\xff\xd8")
    assert web.delete(f"/api/parts/servo/photos/{part['photos'][0]}").json()["photos"] == []
    assert [p["id"] for p in web.get("/api/parts", params={"text": "servo", "category": "motors"}).json()] == ["servo"]
    assert web.get("/api/parts", params={"unidentified": True}).json() == []
    assert web.delete("/api/parts/servo").status_code == 204


def test_errors_are_readable(app, web):
    web.post("/api/parts", json={"name": "Servo"})
    for response in (
        web.post("/api/parts/servo/quantity", json={"delta": -5}),
        web.patch("/api/parts/servo", json={"quantity": -1}),
        web.post("/api/parts", json={"datasheet_url": "javascript:x"}),
        web.post("/api/parts/servo/photos", files={"file": b"text"}),
    ):
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)
    (app.state.library.folder("servo") / "part.json").write_text("{")
    assert web.get("/api/parts/servo").status_code == 409
    status = web.get("/api/status").json()
    assert status == {"backup": "no_remote", "damaged": ["servo"], "onshape": False}


def test_page_loads_without_login(app, anon):
    app.state.library.add(PartFields(name="Secret gadget"))
    page = anon.get("/")
    assert page.status_code == 200
    assert "<title>Toolbox</title>" in page.text
    assert "Secret gadget" not in page.text
    for name in ("app.js", "style.css", "model-viewer.min.js"):
        assert anon.get(f"/static/{name}").status_code == 200, name
    assert anon.get("/static/../app.py").status_code in (401, 404)


def test_security_header(anon):
    policy = anon.get("/").headers["content-security-policy"]
    assert "default-src 'self'" in policy
    assert "script-src 'self' 'wasm-unsafe-eval'" in policy
    assert "frame-ancestors 'none'" in policy


def test_no_external_scripts(anon):
    for path in ("/", "/static/app.js", "/static/style.css"):
        assert not re.search(r"""(src|href|url|import|fetch)\W{0,3}(https?:)?//""", anon.get(path).text), path
