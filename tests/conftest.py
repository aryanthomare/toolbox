import io
import subprocess

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from toolbox.backup import Backup
from toolbox.library import Library


@pytest.fixture
def git():
    def run(folder, *args):
        return subprocess.run(
            ["git", "-C", str(folder), *args], check=True, capture_output=True, text=True, encoding="utf-8"
        ).stdout.strip()

    return run


@pytest.fixture
def local():
    """A browser on the same computer, which needs no login."""
    return lambda app: TestClient(app, base_url="http://localhost:8765", client=("127.0.0.1", 50000))


@pytest.fixture
def library(tmp_path):
    lib = Library(tmp_path / "library", Backup(tmp_path / "library"))
    yield lib
    lib.backup.wait()


@pytest.fixture
def photo_bytes():
    out = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(out, "PNG")
    return out.getvalue()
