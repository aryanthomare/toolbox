import json
import re
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from toolbox import agent as agent_module
from toolbox.app import Settings, create_app

FAKE = [sys.executable, str(Path(__file__).with_name("fake_opencode.py"))]


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "agent"
    folder.mkdir()
    (folder / "opencode.jsonc").write_text("{}")
    return folder


@pytest.fixture
def app(tmp_path, folder, monkeypatch):
    monkeypatch.setattr(agent_module, "find_opencode", lambda: FAKE)
    monkeypatch.setenv("ONSHAPE_SECRET_KEY", "onshape-secret")
    monkeypatch.setenv("TOOLBOX_ACCESS_AUD", "aud")
    monkeypatch.setenv("LLM_API_KEY", "llm-key")
    return create_app(Settings(data=tmp_path / "library", token="agent-token", agent_dir=folder))


@pytest.fixture
def web(app, local):
    with local(app) as client:
        yield client


def start(web, text):
    response = web.post("/api/agent/chats", json={"text": text})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def read(web, id):
    response = web.get(f"/api/agent/chats/{id}")
    assert response.status_code == 200, response.text
    return response.json()


def until(web, id, state):
    for _ in range(100):
        chat = read(web, id)
        if chat["state"] == state:
            return chat
        time.sleep(0.05)
    raise AssertionError(chat)


def test_chat_shows_messages_and_steps_but_not_reasoning(web):
    chat = read(web, start(web, "hi there"))
    assert (chat["title"], chat["state"]) == ("hi there", "done")
    assert [(i["kind"], i["text"]) for i in chat["items"]] == [
        ("you", "hi there"),
        ("step", "Searched your library"),
        ("agent", "Hello"),
    ]
    assert "secret thoughts" not in json.dumps(chat)
    assert [c["title"] for c in web.get("/api/agent/chats").json()["chats"]] == ["hi there"]


def test_shortening_a_chat_is_explained(web):
    chat = read(web, start(web, "long job"))
    assert {"kind": "step", "text": "Shortened the chat to free up memory"} in chat["items"]


def test_adding_a_part_waits_for_a_yes(web):
    id = start(web, "add my pi")
    chat = read(web, id)
    assert chat["state"] == "asking"
    [approval] = chat["approvals"]
    assert approval["title"] == "Add this part?"
    assert approval["fields"] == {"name": "Raspberry Pi 4", "quantity": 1}
    assert web.post(f"/api/agent/chats/{id}/approvals/{approval['id']}", json={"allow": True}).status_code == 204
    chat = read(web, id)
    assert (chat["state"], chat["approvals"], chat["items"][-1]["text"]) == ("done", [], "Done")


def test_refusing_stops_the_job(web):
    id = start(web, "add my pi")
    web.post(f"/api/agent/chats/{id}/approvals/per_1", json={"allow": False})
    assert read(web, id)["state"] == "stopped"


def test_command_approval_shows_the_exact_command_and_script(web, folder):
    (folder / "pi").mkdir()
    (folder / "pi" / "model.py").write_text("print('the script')")
    (folder / "pi" / "other.py").write_text("print('unrelated')")
    [approval] = read(web, start(web, "run it"))["approvals"]
    assert approval["command"] == "cd pi && uv run model.py"
    assert approval["scripts"] == [{"name": "pi/model.py", "text": "print('the script')"}]


def test_only_a_person_can_use_the_agent(app, web):
    id = start(web, "add my pi")
    token = {"Authorization": "Bearer agent-token"}
    calls = [
        ("GET", "/api/agent/chats", None),
        ("POST", "/api/agent/chats", {"text": "x"}),
        ("GET", f"/api/agent/chats/{id}", None),
        ("POST", f"/api/agent/chats/{id}/messages", {"text": "x"}),
        ("POST", f"/api/agent/chats/{id}/approvals/per_1", {"allow": True}),
        ("POST", f"/api/agent/chats/{id}/stop", None),
        ("DELETE", f"/api/agent/chats/{id}", None),
    ]
    assert len(calls) == sum(len(m) for p, m in app.openapi()["paths"].items() if p.startswith("/api/agent"))
    for method, path, body in calls:
        assert web.request(method, path, json=body, headers=token).status_code == 403, (method, path)
    assert read(web, id)["state"] == "asking"


def test_opencode_gets_only_the_keys_it_needs(web, folder):
    start(web, "hi")
    env = json.loads((folder / "env.json").read_text())
    assert (env["TOOLBOX_TOKEN"], env["LLM_API_KEY"]) == ("agent-token", "llm-key")
    assert "onshape-secret" not in env.values()
    assert not [k for k in env if k.startswith(("ONSHAPE_", "TOOLBOX_")) and k != "TOOLBOX_TOKEN"]


def test_one_job_at_a_time(web):
    first, second, third = start(web, "slow one"), start(web, "hi second"), start(web, "hi third")
    assert read(web, first)["state"] == "working"
    waiting = read(web, second)
    assert waiting["state"] == "waiting"
    assert waiting["items"] == [{"kind": "you", "text": "hi second"}]
    web.post(f"/api/agent/chats/{third}/stop")
    web.post(f"/api/agent/chats/{first}/stop")
    assert read(web, first)["state"] == "stopped"
    assert until(web, second, "done")["items"][-1]["text"] == "Hello"
    assert read(web, third)["state"] == "stopped"


def test_an_update_can_tell_when_a_job_is_running(web):
    busy = lambda: web.get("/api/status").json()["agent_busy"]  # noqa: E731
    assert busy() is False
    id = start(web, "slow one")
    waiting = start(web, "slow two")
    assert busy() is True
    web.post(f"/api/agent/chats/{waiting}/stop")
    web.post(f"/api/agent/chats/{id}/stop")
    assert busy() is False


def test_a_busy_chat_refuses_another_message(web):
    id = start(web, "slow one")
    assert web.post(f"/api/agent/chats/{id}/messages", json={"text": "more"}).status_code == 409
    web.post(f"/api/agent/chats/{id}/stop")
    assert web.post(f"/api/agent/chats/{id}/messages", json={"text": "hi again"}).status_code == 204
    assert until(web, id, "done")["items"][-1]["text"] == "Hello"


def test_unreachable_model_is_explained(web):
    chat = read(web, start(web, "unreachable"))
    assert chat["state"] == "failed"
    assert "model on your Mac" in chat["error"]


def test_opencode_is_restarted_after_it_stops(web):
    response = web.post("/api/agent/chats", json={"text": "die"})
    assert response.status_code == 502
    assert "Try again" in response.json()["detail"]
    assert read(web, start(web, "hi"))["state"] == "done"


def test_opencode_stops_with_toolbox(app, local):
    with local(app) as client:
        start(client, "hi")
        process = app.state.agent.process
        assert process.poll() is None
    process.wait(5)


def test_delete_and_missing_chats(web):
    finished = start(web, "hi")
    assert web.delete(f"/api/agent/chats/{finished}").status_code == 204
    id = start(web, "slow one")
    assert web.delete(f"/api/agent/chats/{id}").status_code == 204
    assert web.get(f"/api/agent/chats/{id}").status_code == 404
    assert web.get("/api/agent/chats/..%2Finfo").status_code == 404
    assert web.get("/api/agent/chats/not-a-chat").status_code == 422
    assert web.get("/api/agent/chats/ses_99").status_code == 404
    assert web.post("/api/agent/chats", json={"text": "  "}).status_code == 422


def test_other_opencode_version_is_pointed_out(web, monkeypatch):
    assert web.get("/api/agent/chats").json()["warning"] == ""
    monkeypatch.setenv("FAKE_VERSION", "3.0.0")
    web.app.state.agent.close()
    assert "3.0.0" in web.get("/api/agent/chats").json()["warning"]


@pytest.mark.parametrize("missing", ["folder", "settings file", "opencode"])
def test_agent_is_off_when_not_set_up(tmp_path, folder, local, monkeypatch, missing):
    monkeypatch.setattr(agent_module, "find_opencode", lambda: None if missing == "opencode" else FAKE)
    if missing == "settings file":
        (folder / "opencode.jsonc").unlink()
    agent_dir = None if missing == "folder" else folder
    app = create_app(Settings(data=tmp_path / "library", token="t", agent_dir=agent_dir))
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1)) as client:
        assert client.get("/api/status").json()["agent"] is False
        assert client.get("/api/agent/chats").status_code == 409


def test_example_settings_are_safe():
    text = (Path(__file__).parent.parent / "deploy/opencode.jsonc.example").read_text(encoding="utf-8")
    config = json.loads(re.sub(r"(?m)(^|\s)//.*$", "", text))
    rules = {(r["action"], r["resource"]): r["effect"] for r in config["permissions"]}
    assert config["permissions"][0] == {"action": "*", "resource": "*", "effect": "deny"}
    allowed = {action for (action, resource), effect in rules.items() if effect == "allow" and resource == "*"}
    assert allowed == {"read", "edit", "glob", "grep", "websearch", "webfetch", "toolbox_*"}
    guide = Path(__file__).parent.parent / ".claude/skills/research-part/SKILL.md"
    assert len(guide.read_bytes()) < config["tool_output"]["max_bytes"]  # or the agent gets only part of it
    outside = [resource for (action, resource), effect in rules.items() if action == "external_directory" and effect == "allow"]
    assert outside == ["~/.local/share/opencode/tool-output/*"]
    assert config["websearch"]["provider"]  # otherwise a search waits for a form the page can't show
    for action in ("shell", "toolbox_add_part", "toolbox_update_part", "toolbox_upload_to_onshape", "external_directory"):
        assert rules[action, "*"] == "ask", action
    for address in ("*://localhost*", "*://127.*", "*://192.168.*", "*://10.*", "*://100.*"):
        assert rules["webfetch", address] == "deny", address
    assert config["mcp"]["servers"]["toolbox"]["headers"]["Authorization"] == "Bearer {env:TOOLBOX_TOKEN}"
