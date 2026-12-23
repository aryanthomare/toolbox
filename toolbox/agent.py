"""The agent behind the web page. OpenCode does the work; this starts it, passes messages on and holds approvals."""

import logging
import os
import re
import secrets
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

TESTED_VERSION = "2.6.7"  # its API may change in other versions
START_TIMEOUT = 60
SCRIPT_LIMIT = 100_000  # characters of a script shown on an approval card
MESSAGE_LIMIT = 200  # newest messages shown in a chat
NO_MODEL = "Can't reach the model on your Mac. Check that it's on and its model server is running."
RESTARTED = "This job stopped before it finished, because Toolbox or OpenCode stopped. Send a message to continue."
STEPS = {
    "toolbox_search_parts": ("Searching your library", "Searched your library"),
    "toolbox_get_part": ("Looking up a part", "Looked up a part"),
    "toolbox_get_photo": ("Looking at a photo", "Looked at a photo"),
    "toolbox_add_part": ("Adding a part", "Added a part"),
    "toolbox_update_part": ("Changing a part", "Changed a part"),
    "toolbox_adjust_quantity": ("Changing a quantity", "Changed a quantity"),
    "toolbox_set_cad_details": ("Correcting CAD details", "Corrected CAD details"),
    "toolbox_upload_to_onshape": ("Uploading to Onshape", "Uploaded to Onshape"),
    "toolbox_research_guide": ("Reading the research guide", "Read the research guide"),
    "webfetch": ("Opening a web page", "Opened a web page"),
    "websearch": ("Searching the web", "Searched the web"),
    "shell": ("Running a command", "Ran a command"),
    "grep": ("Searching its files", "Searched its files"),
    "glob": ("Searching its files", "Searched its files"),
    "read": ("Reading a file", "Read a file"),
    "write": ("Writing a file", "Wrote a file"),
    "edit": ("Editing a file", "Edited a file"),
}
QUESTIONS = {
    "toolbox_add_part": "Add this part?",
    "toolbox_update_part": "Change this part?",
    "toolbox_upload_to_onshape": "Upload this model to Onshape?",
    "shell": "Run this command?",
    "external_directory": "Use files outside the agent's folder?",
}

log = logging.getLogger(__name__)


class AgentError(Exception):
    """The message is safe to show."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def find_opencode() -> list[str] | None:
    found = shutil.which("opencode")
    if not found:
        return None
    # npm's Windows command is a wrapper, and stopping a wrapper would leave OpenCode running.
    real = Path(found).parent / "node_modules/@opencode/cli/bin/opencode.exe"
    return [str(real if real.is_file() else found)]


def open_agent(folder: Path | None, token: str) -> "Agent | None":
    """The agent, or None when it isn't set up. Toolbox works without it."""
    if folder is None:
        return None
    if not (folder / "opencode.jsonc").is_file():
        log.warning("The agent is off: %s has no opencode.jsonc", folder)
        return None
    command = find_opencode()
    if command is None:
        log.warning("The agent is off: OpenCode isn't installed")
        return None
    return Agent(folder.resolve(), token, command)


class Agent:
    def __init__(self, folder: Path, token: str, command: list[str]):
        self.folder, self.token, self.command = folder, token, command
        self.process: subprocess.Popen | None = None
        self.client: httpx.Client | None = None
        self.version = ""
        self.job = ""  # the chat being worked on; the Mac's server handles one request at a time
        self.idle_before = ""  # the job is over once the chat has a newer "idle" message than this one
        self.queue: list[tuple[str, str]] = []
        self.runner: threading.Thread | None = None
        self.lock = threading.RLock()

    # OpenCode itself

    def _start(self) -> None:
        self.close_process()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        password = secrets.token_urlsafe(32)
        # Toolbox's own settings hold the Onshape keys, and its Python environment isn't for the agent's scripts.
        hidden = ("ONSHAPE_", "TOOLBOX_", "OPENCODE_SERVER_", "UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(hidden)}
        env |= {"TOOLBOX_TOKEN": self.token, "OPENCODE_SERVER_PASSWORD": password}
        # With --stdio it stops when its input closes, so it can't outlive Toolbox even after a crash.
        self.process = subprocess.Popen(
            [*self.command, "serve", "--stdio", "--hostname", "127.0.0.1", "--port", str(port)],
            cwd=self.folder,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.client = httpx.Client(
            base_url=f"http://127.0.0.1:{port}/api", auth=("opencode", password), timeout=30, trust_env=False
        )
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline and self.process.poll() is None:
            try:
                reply = self.client.get("/info")
                if reply.is_success:
                    self.version = reply.json().get("version", "")
                    return
            except (httpx.HTTPError, ValueError):
                pass
            time.sleep(0.1)
        self.close_process()
        raise AgentError("OpenCode didn't start. Run it in the agent's folder to see why")

    def _call(self, method: str, path: str, **options):
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                self.job = ""  # it ended with the old process
                self._start()
            client = self.client
        try:
            reply = client.request(method, path, **options)
        except httpx.HTTPError as error:
            raise AgentError("OpenCode stopped or didn't answer. Try again") from error
        if reply.status_code == 404:
            raise AgentError("That chat or approval is no longer there", 404)
        if not reply.is_success:
            raise AgentError(f"OpenCode had a problem (error {reply.status_code})")
        return reply.json().get("data") if reply.content else None

    def close_process(self) -> None:
        process, self.process = self.process, None
        if self.client:
            self.client.close()
            self.client = None
        if process is None:
            return
        try:
            process.stdin.close()
        except OSError:
            pass  # it had already stopped
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def close(self) -> None:
        with self.lock:
            self.queue.clear()
            self.job = ""
            self.close_process()

    # Jobs, one at a time

    def _messages(self, id: str) -> list[dict]:
        return self._call("GET", f"/session/{id}/message", params={"limit": MESSAGE_LIMIT, "order": "desc"})[::-1]

    def _busy(self) -> bool:
        """Whether a job is running. Forgets a job that has ended."""
        if self.job:
            try:
                if last_idle(self._messages(self.job)) != self.idle_before:
                    self.job = ""
            except AgentError as error:
                if error.status != 404:
                    raise
                self.job = ""
        return bool(self.job)

    def _prompt(self, id: str, text: str) -> None:
        idle_before = last_idle(self._messages(id))
        self._call("POST", f"/session/{id}/prompt", json={"text": text})
        self.job, self.idle_before = id, idle_before

    def _run_queue(self) -> None:
        while True:
            time.sleep(1)
            with self.lock:
                if not self.queue:
                    self.runner = None
                    return
                try:
                    if self._busy():
                        continue
                    self._prompt(*self.queue.pop(0))
                except AgentError as error:
                    log.warning("A waiting job didn't start: %s", error)

    # What the page can do

    def busy(self) -> bool:
        """Whether a restart would interrupt a job."""
        with self.lock:
            return bool(self.queue) or self._busy()

    def chats(self) -> dict:
        with self.lock:
            found = self._call(
                "GET", "/session", params={"directory": str(self.folder), "order": "desc", "limit": 50}
            )
            working = self.job if self._busy() else ""
            waiting = {id for id, _ in self.queue}
        warning = ""
        if self.version != TESTED_VERSION:
            warning = f"OpenCode {self.version} is installed, but Toolbox was tested with {TESTED_VERSION}. "
            warning += "If the agent misbehaves, install that version."
        state = lambda id: "working" if id == working else "waiting" if id in waiting else ""  # noqa: E731
        return {"chats": [{"id": c["id"], "title": c["title"], "state": state(c["id"])} for c in found], "warning": warning}

    def create(self, text: str) -> str:
        title = text.splitlines()[0][:80]
        id = self._call("POST", "/session", json={"title": title, "location": {"directory": str(self.folder)}})["id"]
        self.send(id, text)
        return id

    def send(self, id: str, text: str) -> None:
        with self.lock:
            self._call("GET", f"/session/{id}")
            busy = self._busy()
            if self.job == id or any(id == waiting for waiting, _ in self.queue):
                raise AgentError("The agent is still working on this chat. Wait for it, or stop it first", 409)
            if not busy and not self.queue:
                self._prompt(id, text)
                return
            self.queue.append((id, text))
            if self.runner is None:
                self.runner = threading.Thread(target=self._run_queue, daemon=True)
                self.runner.start()

    def read(self, id: str) -> dict:
        with self.lock:
            chat = self._call("GET", f"/session/{id}")
            messages = self._messages(id)
            busy = self.job == id and last_idle(messages) == self.idle_before
            waiting = [text for queued, text in self.queue if queued == id]
        approvals = [self._approval(p, messages) for p in self._call("GET", f"/session/{id}/permission")] if busy else []
        items = [item for m in messages for item in show_message(m, busy)]
        items += [{"kind": "you", "text": text} for text in waiting]
        if waiting:
            state, error = "waiting", ""
        elif busy:
            state, error = "asking" if approvals else "working", retry_problem(messages)
        else:
            state, error = outcome(messages)
        return {
            "id": id, "title": chat["title"], "state": state, "error": error, "items": items, "approvals": approvals
        }  # fmt: skip

    def answer(self, id: str, approval: str, allow: bool) -> None:
        decision = "once" if allow else "reject"
        self._call("POST", f"/session/{id}/permission/{approval}/reply", json={"decision": decision})

    def stop(self, id: str) -> None:
        with self.lock:
            self.queue = [(waiting, text) for waiting, text in self.queue if waiting != id]
            if self.job == id and self._busy():
                self._call("POST", f"/session/{id}/interrupt")

    def delete(self, id: str) -> None:
        with self.lock:
            self.stop(id)
            self._call("DELETE", f"/session/{id}")
            if self.job == id:
                self.job = ""

    # Approval cards

    def _approval(self, request: dict, messages: list[dict]) -> dict:
        action = request["action"]
        given = tool_input(request, messages)
        card = {
            "id": request["id"],
            "action": action,
            "title": QUESTIONS.get(action, f"Allow {action}?"),
            "fields": {k: v for k, v in given.items() if v not in (None, "", {}, [])},
            "command": "",
            "scripts": [],
        }
        if action == "shell":
            resources = " && ".join(request.get("resources", []))
            card["command"] = card["fields"].pop("command", "") or resources
            card["fields"].pop("description", None)  # the model's own words, which may not match the command
            card["scripts"] = self._scripts(card["command"], str(given.get("workdir") or ""))
        elif action not in QUESTIONS or action == "external_directory":
            card["fields"] = {"path": ", ".join(request.get("resources", []))} | card["fields"]
        return card

    def _scripts(self, command: str, workdir: str) -> list[dict]:
        """The text of files in the agent's folder that the command names."""
        # shortcut: finds files named directly or after one `cd`, not ones a script imports. Run scripts in a
        # locked-down place if research becomes routine.
        words = {w for pair in re.findall(r'"([^"]+)"|\'([^\']+)\'', command) for w in pair if w}
        words |= {w for w in re.split(r"[\s\"'=@;&|<>()]+", command) if w}
        found = {}
        try:
            folders = [self.folder, self.folder / workdir]
            folders += [f / w for f in folders for w in words if (f / w).is_dir()]
            for path in sorted({(f / w).resolve() for f in folders for w in words if (f / w).is_file()}):
                if path.is_relative_to(self.folder):
                    found[path.relative_to(self.folder).as_posix()] = script_text(path)
        except (OSError, ValueError):
            log.warning("Couldn't look for the scripts in a command")
        return [{"name": name, "text": text} for name, text in found.items()]


def script_text(path: Path) -> str:
    if path.stat().st_size > SCRIPT_LIMIT:
        return "(This file is too large to show.)"
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return "(This file isn't text.)"


def tool_input(request: dict, messages: list[dict]) -> dict:
    """What the tool will really be given, from the message that called it."""
    source = request.get("source") or {}
    for message in messages:
        if message["id"] == source.get("messageID"):
            for item in message.get("content", []):
                if item["type"] == "tool" and item["id"] == source.get("id") and isinstance(item["state"]["input"], dict):
                    return dict(item["state"]["input"])
    return dict((request.get("metadata") or {}).get("input") or {})


def last_idle(messages: list[dict]) -> str:
    return next((m["id"] for m in reversed(messages) if m["type"] == "idle"), "")


def show_message(message: dict, busy: bool) -> list[dict]:
    if message["type"] == "user":
        return [{"kind": "you", "text": message["text"]}]
    if message["type"] == "compaction":
        done = message.get("status") == "completed"
        doing = "Shortening the chat to free up memory…" if busy else "Shortening the chat didn't work"
        return [{"kind": "step", "text": "Shortened the chat to free up memory" if done else doing}]
    items = []
    for part in message.get("content", []) if message["type"] == "assistant" else []:
        if part["type"] == "text" and part["text"].strip():
            items.append({"kind": "agent", "text": part["text"]})
        elif part["type"] == "tool":
            items.append({"kind": "step", "text": step(part, busy)})
    return items


def step(tool: dict, busy: bool) -> str:
    name, state = tool["name"], tool["state"]
    doing, done = STEPS.get(name, (f"Using {name}", f"Used {name}"))
    given = state["input"] if isinstance(state.get("input"), dict) else {}
    detail = ""
    if name == "webfetch":
        detail = f": {urlsplit(str(given.get('url', ''))).netloc}"
    elif name in ("grep", "glob"):
        pass  # the path is often a long generated name
    elif given.get("filePath") or given.get("path"):
        detail = f": {Path(str(given.get('filePath') or given['path'])).name}"
    if state["status"] == "completed":
        return done + detail
    return f"{doing}{detail}…" if busy and state["status"] != "error" else f"{doing}{detail} didn't work"


def explain(error: dict | None) -> str:
    message = str((error or {}).get("message") or "The agent stopped because of a problem")
    if re.search(r"connect|refused|timed? ?out|unreachable|fetch failed|socket", message, re.IGNORECASE):
        return NO_MODEL
    return message[:500]


def retry_problem(messages: list[dict]) -> str:
    last = messages[-1] if messages else {}
    return explain(last["retry"].get("error")) if last.get("retry") and not last.get("finish") else ""


def outcome(messages: list[dict]) -> tuple[str, str]:
    """How the last job ended, and what to tell the owner."""
    last = next((m for m in reversed(messages) if m["type"] in ("idle", "user")), None)
    if last is None or last["type"] == "user":
        return "stopped", RESTARTED
    if last["outcome"] == "failed":
        return "failed", explain(last.get("error"))
    return ("done" if last["outcome"] == "succeeded" else "stopped"), ""
