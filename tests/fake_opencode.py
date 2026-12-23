"""A stand-in for `opencode serve`, run as a real process. The message text decides what the "agent" does."""

import base64
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

EXPECTED = "Basic " + base64.b64encode(f"opencode:{os.environ['OPENCODE_SERVER_PASSWORD']}".encode()).decode()
sessions, messages, permissions, active = {}, {}, {}, set()


def add(sid, **message):
    messages[sid].append({"id": f"msg_{len(messages[sid])}", "time": {"created": 1}, **message})


def assistant(sid, *content):
    add(sid, type="assistant", agent="build", content=list(content))


def finish(sid, outcome="succeeded", **more):
    active.discard(sid)
    add(sid, type="idle", outcome=outcome, **more)


def tool(name, input, status="running", id="call1"):
    return {"type": "tool", "id": id, "name": name, "state": {"status": status, "input": input, "metadata": {}}}


def ask(sid, action, input, **more):
    assistant(sid, tool(action, input))
    source = {"type": "tool", "messageID": messages[sid][-1]["id"], "id": "call1"}
    permissions[sid] = [{"id": "per_1", "sessionID": sid, "action": action, "resources": ["*"], "source": source, **more}]


def prompt(sid, text):
    add(sid, type="user", text=text)
    active.add(sid)
    if text.startswith("add"):
        fields = {"name": "Raspberry Pi 4", "quantity": 1}
        ask(sid, "toolbox_add_part", fields, metadata={"input": fields})
    elif text.startswith("run"):
        ask(sid, "shell", {"command": "cd pi && uv run model.py"})
    elif text.startswith("die"):
        os._exit(1)
    elif text.startswith("unreachable"):
        finish(sid, "failed", error={"type": "provider", "message": "Unable to connect. ConnectionRefused"})
    elif text.startswith("long"):
        add(sid, type="compaction", status="completed", reason="auto", summary="private notes")
        finish(sid)
    elif text.startswith("slow"):
        assistant(sid, tool("webfetch", {"url": "https://example.com/pi.pdf"}))
    else:
        thought = {"type": "reasoning", "text": "secret thoughts"}
        assistant(sid, thought, tool("toolbox_search_parts", {"text": "pi"}, "completed"), {"type": "text", "text": "Hello"})
        finish(sid)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def handle_any(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or "{}")
        status, reply = (401, {}) if self.headers.get("Authorization") != EXPECTED else self.answer(body)
        data = b"" if reply is None else json.dumps(reply).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_DELETE = handle_any

    def answer(self, body):
        path = self.path.split("?")[0].removeprefix("/api/").split("/")
        if path == ["info"]:
            return 200, {"version": os.environ.get("FAKE_VERSION", "2.6.7")}
        if path == ["session"] and self.command == "POST":
            sid = f"ses_{len(sessions) + 1}"
            sessions[sid], messages[sid] = {"id": sid, "title": body["title"], "location": body["location"]}, []
            return 200, {"data": sessions[sid]}
        if path == ["session"]:
            return 200, {"data": list(sessions.values())[::-1]}
        if path == ["session", "active"]:
            return 200, {"data": {sid: {"type": "running"} for sid in active}}
        sid = path[1]
        if sid not in sessions:
            return 404, {"message": "no such session"}
        match (self.command, path[2:]):
            case ("GET", []):
                return 200, {"data": sessions[sid]}
            case ("DELETE", []):
                del sessions[sid]
                active.discard(sid)
                return 204, None
            case ("POST", ["prompt"]):
                prompt(sid, body["text"])
                return 200, {"data": {}}
            case ("GET", ["message"]):
                return 200, {"data": messages[sid][::-1]}
            case ("GET", ["permission"]):
                return 200, {"data": permissions.get(sid, [])}
            case ("POST", ["interrupt"]):
                permissions.pop(sid, None)
                finish(sid, "interrupted")
                return 200, {"interrupted": True}
            case ("POST", ["permission", _, "reply"]):
                permissions.pop(sid)
                if body["decision"] == "once":
                    assistant(sid, {"type": "text", "text": "Done"})
                finish(sid, "succeeded" if body["decision"] == "once" else "interrupted")
                return 204, None
        return 500, {}


if __name__ == "__main__":
    with open("env.json", "w") as f:
        json.dump(dict(os.environ), f)
    server = ThreadingHTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(json.dumps({"url": "ready"}), flush=True)
    sys.stdin.read()  # like --stdio: stop when the parent goes away
