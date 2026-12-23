import subprocess

import pytest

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
def library(tmp_path):
    lib = Library(tmp_path / "library", Backup(tmp_path / "library"))
    yield lib
    lib.backup.wait()
