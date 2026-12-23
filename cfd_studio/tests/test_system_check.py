import pytest

from cfd_studio.app.config import AppSettings
from cfd_studio.core import system_check as sc
from cfd_studio.solver.openfoam_manager import detect_local_backend


def test_packages_reported():
    items = {i.name: i for i in sc.check_packages()}
    assert items["Python-Paket numpy"].ok
    assert all(i.hint.startswith("pip install") for i in items.values() if not i.ok)


def test_wsl_check_skipped_off_windows(monkeypatch):
    monkeypatch.setattr(sc.sys, "platform", "linux")
    assert sc.check_wsl("Ubuntu-24.04") == []


def test_utf16_output_of_wsl_is_decoded(monkeypatch):
    class R:
        returncode = 0
        stdout = "Ubuntu-24.04\r\n".encode("utf-16-le")
        stderr = b""
    monkeypatch.setattr(sc.subprocess, "run", lambda *a, **k: R())
    assert sc._run(["wsl.exe", "-l", "-q"]) == (0, "Ubuntu-24.04")


def test_missing_openfoam_gives_install_hint():
    items = sc.check_openfoam(AppSettings(backend="local", local_bashrc="/nicht/vorhanden/bashrc"))
    env = items[0]
    if detect_local_backend() is None:          # nichts installiert: Installationshinweis
        assert not env.ok and env.hint == sc.ESI_INSTALL
    else:                                       # falscher Pfad: neueste Installation wird verwendet und genannt
        assert env.ok and "nicht gefunden" in env.detail and "verwendet" in env.detail


@pytest.mark.skipif(detect_local_backend() is None, reason="OpenFOAM nicht installiert")
def test_local_openfoam_complete():
    items = sc.run_all(AppSettings(backend="local"))
    assert all(i.ok for i in items if not i.optional), [i for i in items if not i.ok]
    assert any(i.name == "snappyHexMesh" and i.ok for i in items)
