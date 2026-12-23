import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from toolbox.app import Settings, create_app

TEAM, AUD, SITE = "my-team", "aud-tag", "https://toolbox.example"
KEY, OTHER_KEY = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))


@pytest.fixture
def app(tmp_path, monkeypatch):
    jwk = {**json.loads(RSAAlgorithm.to_jwk(KEY.public_key())), "kid": "k1", "use": "sig", "alg": "RS256"}
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", lambda self: {"keys": [jwk]})
    return create_app(Settings(data=tmp_path / "library", token="agent-token", access_team=TEAM, access_aud=AUD))


@pytest.fixture
def site(app):
    """Requests as the tunnel delivers them: from this computer, for the public address."""
    with TestClient(app, base_url=SITE, client=("127.0.0.1", 50000)) as client:
        yield client


def login(key=KEY, kid="k1", **changes):
    now = int(time.time())
    claims = {"aud": [AUD], "iss": f"https://{TEAM}.cloudflareaccess.com", "email": "me@example.com"}
    claims = {**claims, "iat": now, "nbf": now, "exp": now + 60, **changes}
    claims = {name: value for name, value in claims.items() if value is not None}
    return {"Cf-Access-Jwt-Assertion": jwt.encode(claims, key, "RS256", headers={"kid": kid})}


def test_google_login_opens_everything(site):
    assert "<title>Toolbox</title>" in site.get("/", headers=login()).text
    assert site.post("/api/parts", json={"name": "Servo"}, headers=login()).status_code == 201
    assert site.delete("/api/parts/servo", headers=login()).status_code == 204


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Cf-Access-Jwt-Assertion": "nonsense"},
        {"Cf-Access-Authenticated-User-Email": "me@example.com"},
        login(key=OTHER_KEY),
        login(kid="unknown"),
        login(aud=["another-app"]),
        login(iss="https://another-team.cloudflareaccess.com"),
        login(exp=int(time.time()) - 60),
        login(exp=None),
        login(email=None, common_name="agent.access"),  # an agent's service token is not a person
        login(email=""),
    ],
)
def test_bad_login_is_refused(site, headers):
    for path in ("/", "/api/parts", "/static/app.js"):
        assert site.get(path, headers=headers).status_code == 401


def test_unsigned_login_is_refused(site):
    claims = {"aud": AUD, "iss": f"https://{TEAM}.cloudflareaccess.com", "email": "me@example.com", "exp": 9999999999}
    token = jwt.encode(claims, None, "none", headers={"kid": "k1"})
    assert site.get("/api/parts", headers={"Cf-Access-Jwt-Assertion": token}).status_code == 401


def test_cloudflare_keys_unavailable(site, monkeypatch):
    def fail(self):
        raise jwt.PyJWKClientConnectionError("offline")

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", fail)
    assert site.get("/api/parts", headers=login()).status_code == 503


def test_without_cloudflare_settings_only_this_computer_gets_in(tmp_path, local):
    app = create_app(Settings(data=tmp_path / "library", token="agent-token"))

    def status(address, client, **headers):
        return TestClient(app, base_url=address, client=(client, 1)).get("/api/parts", headers=headers).status_code

    for address in ("http://localhost:8765", "http://127.0.0.1:8765", "http://[::1]:8765"):
        assert status(address, "127.0.0.1") == 200
    assert status(SITE, "127.0.0.1") == 401  # a tunnel, or another site's name pointed at this computer
    assert status(SITE, "127.0.0.1", **login()) == 401
    assert status("http://localhost:8765", "192.168.1.9") == 401  # another computer claiming to be this one
    assert status("http://localhost:8765", "127.0.0.1", **{"Cf-Connecting-Ip": "203.0.113.5"}) == 401


def test_wifi_opens_the_library_but_not_the_agent_or_deleting(tmp_path):
    def phone(wifi, address="http://192.168.1.5:8765", client="192.168.1.9"):
        app = create_app(Settings(data=tmp_path / "library", token="agent-token", wifi=wifi))
        return TestClient(app, base_url=address, client=(client, 1))

    assert phone(False).get("/api/parts").status_code == 401
    web = phone(True)
    assert web.post("/api/parts", json={"name": "Servo"}).status_code == 201
    assert web.delete("/api/parts/servo").status_code == 403
    assert web.get("/api/agent/chats").status_code == 403
    assert web.get("/api/status").json()["agent"] is False
    assert web.post("/mcp/").status_code == 401
    assert web.post("/api/parts", json={}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert web.get("/api/parts", headers={"Cf-Connecting-Ip": "203.0.113.5"}).status_code == 401
    assert phone(True, client="8.8.8.8").get("/api/parts").status_code == 401
    assert phone(True, address="http://evil.example:8765").get("/api/parts").status_code == 401  # a name pointed here
    assert phone(True, address=SITE, client="127.0.0.1").get("/api/parts").status_code == 401  # a tunnel


def test_wifi_setting(monkeypatch, tmp_path):
    monkeypatch.setenv("TOOLBOX_DATA", str(tmp_path))
    monkeypatch.setenv("TOOLBOX_TOKEN", "t")
    monkeypatch.delenv("TOOLBOX_HOST", raising=False)
    monkeypatch.delenv("TOOLBOX_URL", raising=False)
    for value, host in (("", "127.0.0.1"), ("0", "127.0.0.1"), ("1", "0.0.0.0")):
        monkeypatch.setenv("TOOLBOX_WIFI", value)
        settings = Settings.from_env()
        assert (settings.wifi, settings.host, settings.url) == (value == "1", host, "http://127.0.0.1:8765")


def test_other_websites_cannot_make_changes(site, app, local):
    photo = {"file": b"x"}
    site.post("/api/parts", json={"name": "Servo"}, headers=login())
    here = local(app)
    for origin in ("https://evil.example", "null"):
        assert site.post("/api/parts/servo/photos", files=photo, headers={**login(), "Origin": origin}).status_code == 403
        assert here.post("/api/parts/servo/photos", files=photo, headers={"Origin": origin}).status_code == 403
    own = {"delta": 1}
    assert site.post("/api/parts/servo/quantity", json=own, headers={**login(), "Origin": SITE}).status_code == 200
    assert here.post("/api/parts/servo/quantity", json=own, headers={"Origin": "http://localhost:8765"}).status_code == 200


def test_token_works_and_wrong_token_fails(site):
    assert site.get("/api/parts", headers={"Authorization": "Bearer agent-token"}).json() == []
    for value in ("Bearer nope", "Bearer ", "agent-token", "Bearer é".encode()):
        assert site.get("/api/parts", headers={"Authorization": value}).status_code == 401


def test_agent_stays_an_agent_on_this_computer(app, local, site):
    here = local(app)
    here.post("/api/parts", json={"name": "Servo"})
    assert here.delete("/api/parts/servo", headers={"Authorization": "Bearer agent-token"}).status_code == 403


def test_half_filled_settings_stop_start(monkeypatch, tmp_path):
    monkeypatch.setenv("TOOLBOX_DATA", str(tmp_path))
    monkeypatch.setenv("TOOLBOX_TOKEN", "t")
    monkeypatch.setenv("TOOLBOX_ACCESS_TEAM", "https://my-team.cloudflareaccess.com")
    monkeypatch.setenv("TOOLBOX_ACCESS_AUD", "")
    with pytest.raises(SystemExit, match="TOOLBOX_ACCESS_AUD"):
        Settings.from_env()
    monkeypatch.setenv("TOOLBOX_ACCESS_AUD", AUD)
    assert Settings.from_env().access_team == TEAM
