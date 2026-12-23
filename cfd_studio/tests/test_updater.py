"""B2: Aktualisieren aus einem Git-Ordner bzw. Erkennen einer Setup-Installation."""

import shutil
import subprocess

import pytest

from cfd_studio.core import updater


def _git(d, *a):
    subprocess.run(["git", "-C", str(d), *a], check=True, capture_output=True)


@pytest.mark.skipif(shutil.which("git") is None, reason="git fehlt")
def test_update_from_remote(tmp_path):
    remote = tmp_path / "remote"
    remote.mkdir()
    _git(remote, "init", "-q", "-b", "main")
    _git(remote, "config", "user.email", "t@t")
    _git(remote, "config", "user.name", "t")
    (remote / "cfd_studio").mkdir()
    (remote / "cfd_studio" / "a.txt").write_text("1")
    _git(remote, "add", ".")
    _git(remote, "commit", "-q", "-m", "erste Version")
    inst = tmp_path / "inst"
    subprocess.run(["git", "clone", "-q", str(remote), str(inst)], check=True)
    info = updater.check(inst, remote=str(remote), branch="main")
    assert info.kind == "git" and not info.available
    (remote / "cfd_studio" / "a.txt").write_text("2")
    _git(remote, "commit", "-q", "-am", "Kappe ankoppeln")
    info = updater.check(inst, remote=str(remote), branch="main")
    assert info.available and len(info.changes) == 1 and "Kappe ankoppeln" in info.changes[0]
    (inst / "cfd_studio" / "a.txt").write_text("lokal geändert")          # wird überschrieben
    stand = updater.apply(inst, install_packages=False)
    assert "Kappe ankoppeln" in stand and (inst / "cfd_studio" / "a.txt").read_text() == "2"


def test_setup_installation_detected(tmp_path):
    (tmp_path / "cfd_studio").mkdir()
    (tmp_path / "cfd_studio" / "BUILD.txt").write_text("Version 0.1.0.20261125")
    info = updater.check(tmp_path)
    assert info.kind == "setup" and "0.1.0.20261125" in info.current and not info.available
