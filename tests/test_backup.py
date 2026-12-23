import subprocess

import pytest

from toolbox.backup import Backup
from toolbox.library import Library
from toolbox.models import PartFields


def test_commit_per_change(library, git):
    library.add(PartFields(name="Servo"))
    before = int(git(library.root, "rev-list", "--count", "HEAD"))
    library.add(PartFields(name="LED"))
    library.update("led", {"quantity": 5})
    assert int(git(library.root, "rev-list", "--count", "HEAD")) == before + 2
    assert git(library.root, "status", "--porcelain") == ""
    assert library.backup.status() == "no_remote"


def test_push_failure_keeps_change(library, git, tmp_path):
    remote = tmp_path / "remote.git"
    git(library.root, "remote", "add", "origin", str(remote))
    library.add(PartFields(name="Servo"))
    library.backup.wait()
    assert library.get("servo").name == "Servo"
    assert library.backup.status() == "behind"

    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    library.add(PartFields(name="LED"))
    library.backup.wait()
    assert library.backup.status() == "ok"
    assert git(remote, "rev-parse", "main") == git(library.root, "rev-parse", "HEAD")


def test_delete_recoverable(library, git):
    library.add(PartFields(name="Servo"))
    library.delete("servo")
    assert library.search() == []
    assert '"Servo"' in git(library.root, "show", "HEAD~1:parts/servo/part.json")


def test_startup_commits_leftovers(library, git):
    library.add(PartFields(name="Servo"))
    (library.root / "parts" / "servo" / "model.py").write_text("# left over")
    Library(library.root, Backup(library.root))
    assert git(library.root, "status", "--porcelain") == ""


def test_library_inside_another_repo_gets_its_own(tmp_path, git):
    git(tmp_path, "init", "-q")
    lib = Library(tmp_path / "library", Backup(tmp_path / "library"))
    lib.add(PartFields(name="Servo"))
    assert (tmp_path / "library" / ".git").is_dir()


def test_no_delete_without_a_working_backup(library):
    library.add(PartFields(name="Servo"))
    (library.root / ".git" / "index.lock").touch()
    library.update("servo", {"quantity": 9})
    assert library.backup.status() == "behind"
    with pytest.raises(ValueError, match="Not deleted"):
        library.delete("servo")
    assert library.get("servo").quantity == 9


def test_restart_recovers_from_an_interrupted_git_command(library, git):
    library.add(PartFields(name="Servo"))
    for lock in ("index.lock", "HEAD.lock", "refs/heads/main.lock"):
        (library.root / ".git" / lock).touch()
    restarted = Library(library.root, Backup(library.root))
    before = git(library.root, "rev-parse", "HEAD")
    restarted.add(PartFields(name="LED"))
    assert git(library.root, "rev-parse", "HEAD") != before
    assert restarted.backup.status() == "no_remote"


def test_no_photo_removal_without_a_working_backup(library, photo_bytes):
    library.add(PartFields(name="Servo"))
    name = library.add_photo("servo", photo_bytes).photos[0]
    (library.root / ".git" / "index.lock").touch()
    library.update("servo", {"quantity": 9})
    with pytest.raises(ValueError, match="Not deleted"):
        library.delete_photo("servo", name)
    assert library.photo("servo", name).is_file()
