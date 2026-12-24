import base64
import io
import json
import subprocess
import sys

import pytest
from build123d import Box, Pos, export_step, import_step
from fastapi.testclient import TestClient
from PIL import Image

from toolbox.app import Settings, create_app
from toolbox.cad import check_details, inspect_step
from toolbox.models import CadDetails

TOKEN = "agent-token-123"


@pytest.fixture
def http(tmp_path):
    app = create_app(Settings(data=tmp_path / "library", token=TOKEN, url="https://mac.example"))
    with TestClient(app, base_url="https://testserver") as client:
        yield client


@pytest.fixture
def rpc(http):
    def send(method, **params):
        response = http.post(
            "/mcp/",
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            headers={"Accept": "application/json, text/event-stream", "Authorization": f"Bearer {TOKEN}"},
        )
        assert response.status_code == 200, response.text
        return response.json()["result"]

    return send


@pytest.fixture
def call(rpc):
    def run(tool, /, **arguments):
        result = rpc("tools/call", name=tool, arguments=arguments)
        assert not result.get("isError"), result
        return json.loads(result["content"][0]["text"])

    return run


def test_mcp_needs_token(http, local):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    accept = {"Accept": "application/json, text/event-stream"}
    assert http.post("/mcp/", json=body, headers=accept).status_code == 401
    http = local(http.app)
    assert http.get("/api/parts").status_code == 200
    assert http.post("/mcp/", json=body, headers=accept).status_code == 401
    assert http.post("/mcp", json=body, headers=accept).status_code == 401


def test_agents_at_home_get_the_address_they_used(http, local):
    """They have no Cloudflare pass, so the public address would refuse their uploads."""

    def upload_command(client):
        params = {"name": "add_part", "arguments": {"name": "Servo"}}
        reply = client.post(
            "/mcp/",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
            headers={"Accept": "application/json, text/event-stream", "Authorization": f"Bearer {TOKEN}"},
        )
        return json.loads(reply.json()["result"]["content"][0]["text"])["files"]["upload_model"]

    here = upload_command(local(http.app))
    assert "http://localhost:8765/api/parts/servo/model" in here and "CF-Access" not in here
    home = upload_command(TestClient(http.app, base_url="http://192.168.1.5:8765", client=("192.168.1.9", 1)))
    assert "http://192.168.1.5:8765/api/parts/servo-2/model" in home and "CF-Access" not in home
    assert "https://mac.example/api/parts/servo-3/model" in upload_command(http)


def test_tool_list(rpc):
    assert {t["name"] for t in rpc("tools/list")["tools"]} == {
        "search_parts", "get_part", "get_photo", "add_part", "update_part", "adjust_quantity", "set_cad_details",
        "upload_to_onshape", "research_guide",
    }  # fmt: skip


def test_research_guide_is_the_skill_file(rpc):
    guide = rpc("tools/call", name="research_guide", arguments={})["content"][0]["text"]
    assert "# Research a part" in guide
    assert not guide.startswith("---")  # the header is only for skill loaders
    assert "research_guide" in rpc("initialize", protocolVersion="2025-06-18", capabilities={},
                                   clientInfo={"name": "t", "version": "1"})["instructions"]  # fmt: skip


@pytest.mark.parametrize("from_maker", [False, True])
def test_example_scripts_in_the_guide_work(rpc, tmp_path, from_maker):
    """Runs the guide's examples, so the instructions can't drift from what the server accepts."""
    guide = rpc("tools/call", name="research_guide", arguments={})["content"][0]["text"]
    script, maker = (block.split("```")[0] for block in guide.split("```python\n")[1:])
    if from_maker:
        box = Pos(105, 60, 10) * Box(10, 20, 3)
        export_step(box, tmp_path / "maker.step")
        before, rest = script.split("board = ")
        after = rest.split("model = ")[1].split("\n", 1)[1]
        script = before + maker.replace("(0, 0, 0)", "(100, 50, 8.5)") + after
    done = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    details = CadDetails.model_validate_json((tmp_path / "details.json").read_text())
    check_details(details, inspect_step(tmp_path / "model.step", tmp_path / "model.glb"))
    low = import_step(tmp_path / "model.step").bounding_box().min
    assert tuple(low) == pytest.approx((0, 0, 0) if from_maker else (-1.2, 0, 0), abs=1e-3)
    with Image.open(tmp_path / "layout.png") as layout:
        assert max(layout.size) > 100


def test_add_search_adjust_over_http(call):
    part = call("add_part", name="ESP32 DevKit", quantity=3, location="Drawer B2", specs={"Radio": "Wi-Fi"})
    assert part["id"] == "esp32-devkit"
    call("adjust_quantity", id="esp32-devkit", delta=-1)
    call("add_part", name="Servo", quantity=0)
    assert call("search_parts", text="wi-fi") == {
        "parts": [
            {"id": "esp32-devkit", "name": "ESP32 DevKit", "category": "", "quantity": 2,
             "location": "Drawer B2", "cad_accuracy": "none"}
        ],
        "damaged": [],
    }  # fmt: skip
    assert [p["id"] for p in call("search_parts", in_stock=True)["parts"]] == ["esp32-devkit"]


def test_update_changes_only_what_is_given(call):
    call("add_part", name="Servo", location="B2", description="Small")
    call("update_part", id="servo", name="SG90", description="")
    part = call("get_part", id="servo")
    assert (part["name"], part["location"], part["description"]) == ("SG90", "B2", "")


def test_get_photo_returns_image(http, rpc, call):
    call("add_part")
    out = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(out, "PNG")
    http.post("/api/parts/unidentified/photos", files={"file": out.getvalue()},
              headers={"Authorization": f"Bearer {TOKEN}"})  # fmt: skip
    content = rpc("tools/call", name="get_photo", arguments={"id": "unidentified"})["content"][0]
    assert (content["type"], content["mimeType"]) == ("image", "image/jpeg")
    with Image.open(io.BytesIO(base64.b64decode(content["data"]))) as img:
        assert img.size == (40, 20)
    for index in (1, -1):
        missing = rpc("tools/call", name="get_photo", arguments={"id": "unidentified", "index": index})
        assert missing["isError"]
        assert "1 photo" in missing["content"][0]["text"]


def test_below_zero_is_tool_error(rpc, call):
    call("add_part", name="LED", quantity=2)
    result = rpc("tools/call", name="adjust_quantity", arguments={"id": "led", "delta": -3})
    assert result["isError"]
    assert "only 2 in stock" in result["content"][0]["text"]
    result = rpc("tools/call", name="get_part", arguments={"id": "nope"})
    assert result["isError"]
    assert "no part" in result["content"][0]["text"]


def test_get_part_does_not_leak_token(call):
    call("add_part", name="LED")
    part = call("get_part", id="led")
    assert TOKEN not in json.dumps(part)
    for name in ("$TOOLBOX_TOKEN", "$CF_ACCESS_CLIENT_ID", "$CF_ACCESS_CLIENT_SECRET"):
        assert name in part["files"]["upload_photo"]
    assert "https://mac.example/api/parts/led/photos" in part["files"]["upload_photo"]
    assert "https://mac.example/api/parts/led/model" in part["files"]["upload_model"]
    assert "step" not in part["files"]


def test_cad_details_need_a_model(rpc, call):
    call("add_part", name="LED")
    details = {"accuracy": "approximate", "overall": [5, 5, 9], "overall_source": "datasheet"}
    result = rpc("tools/call", name="set_cad_details", arguments={"id": "led", "details": details})
    assert result["isError"]
    assert "no CAD model" in result["content"][0]["text"]
