import logging
import os
import subprocess
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Literal

log = logging.getLogger(__name__)


class Backup:
    """Commits every library change to the library's own git repo and pushes it if there is a remote."""

    def __init__(self, root: Path):
        self.root = root
        self._status: Literal["ok", "behind", "no_remote"] = "no_remote"
        self._pusher = ThreadPoolExecutor(max_workers=1)
        self._push: Future | None = None
        root.mkdir(parents=True, exist_ok=True)
        if not (root / ".git").exists():
            self._git("init", "-q", "-b", "main")
        # Left by a git command that was cut off, such as by a power cut. Nothing else uses this repo at startup.
        for pattern in ("*.lock", "refs/heads/*.lock"):
            for lock in (root / ".git").glob(pattern):
                log.warning("Removing leftover git lock %s", lock)
                lock.unlink()
        attributes = root / ".gitattributes"
        if not attributes.exists():
            attributes.write_text("* -text\n", encoding="utf-8")
        self.commit("Save changes left from last time")

    def commit(self, message: str) -> bool:
        """Never raises: a backup problem must not lose the change that was just saved."""
        try:
            self._git("add", "-A")
            if self._git("status", "--porcelain"):
                self._git("commit", "-q", "-m", message)
            if not self._git("remote"):
                self._status = "no_remote"
                return True
        except (OSError, subprocess.SubprocessError) as error:
            self._failed("commit", error)
            return False
        # A push sends every earlier commit, so one waiting push is enough.
        if self._push is None or self._push.running() or self._push.done():
            self._push = self._pusher.submit(self._do_push)
        return True

    def status(self) -> Literal["ok", "behind", "no_remote"]:
        return self._status

    def wait(self) -> None:
        if self._push:
            self._push.result()

    def _do_push(self) -> None:
        try:
            self._git("push", "-q", "-u", "origin", "HEAD")
            self._status = "ok"
        except (OSError, subprocess.SubprocessError) as error:
            self._failed("push", error)

    def _failed(self, step: str, error: Exception) -> None:
        self._status = "behind"
        log.error("Library backup: git %s failed: %s", step, getattr(error, "stderr", None) or error)

    def _git(self, *args: str) -> str:
        return subprocess.run(
            ["git", "-c", "user.name=Toolbox", "-c", "user.email=toolbox@localhost", *args],
            cwd=self.root,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        ).stdout.strip()
