"""OpenFOAM direkt unter Windows: Suche, Umgebung, Befehle, Auswahl und Meldungen (ohne echtes OpenFOAM)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from cfd_studio.app import config as cfg
from cfd_studio.app.config import AppSettings, BackendUnavailable, backend_kind, create_backend
from cfd_studio.solver import openfoam_manager as om

only_windows = pytest.mark.skipif(sys.platform != "win32", reason="nur unter Windows")
TOOLS = ("blockMesh", "simpleFoam", "snappyHexMesh")


def _dll(path: Path, machine: bytes = b"\x64\x86") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    head = bytearray(256)
    head[0x3C:0x40] = (128).to_bytes(4, "little")
    head[128:134] = b"PE\0\0" + machine
    path.write_bytes(bytes(head))


@pytest.fixture
def install(tmp_path, monkeypatch):
    """Nachgebaute Installation: <tmp>/of/msys64/…/OpenFOAM-v2606 und <tmp>/of/msmpi."""
    monkeypatch.setattr(om.sys, "platform", "win32")
    root = tmp_path / "of" / "msys64" / "home" / "ofuser" / "OpenFOAM" / "OpenFOAM-v2606"
    for t in TOOLS:
        _dll(root / "platforms" / "win64MingwDPInt32Opt" / "bin" / f"{t}.exe")
    _dll(tmp_path / "of" / "msmpi" / "mpiexec.exe")
    _dll(tmp_path / "of" / "msmpi" / "msmpi.dll")
    return root


@pytest.mark.parametrize("up", [0, 1, 5])
def test_folder_is_found_from_any_level(install, up):
    folder = [install, *install.parents][up]
    b = om.detect_windows_openfoam(str(folder))
    assert Path(b.install_dir) == install and b.version == "v2606"
    assert Path(b.mpi_dir) == install.parents[4] / "msmpi"


def test_wrong_folder_is_not_replaced_by_another_installation(install, tmp_path):
    (tmp_path / "leer").mkdir()
    assert om.detect_windows_openfoam(str(tmp_path / "leer")) is None


def test_32bit_msmpi_is_rejected(install, monkeypatch, tmp_path):
    monkeypatch.setenv("SystemRoot", str(tmp_path / "windows"))
    dll = install.parents[4] / "msmpi" / "msmpi.dll"
    assert om.is_64bit_dll(dll)
    _dll(dll, b"\x4c\x01")
    assert not om.is_64bit_dll(dll) and om.find_msmpi(install) is None


def test_environment_is_isolated(install, monkeypatch):
    """Fremde Programme im PATH (Git, MSYS) und geerbte OpenFOAM-Variablen dürfen nicht stören."""
    monkeypatch.setenv("PATH", "C:/Fremd/bin")
    monkeypatch.setenv("FOAM_ETC", "/falsch")
    monkeypatch.setenv("WM_OPTIONS", "falsch")
    env = om.detect_windows_openfoam(str(install)).environment()
    assert "Fremd" not in env["PATH"] and "FOAM_ETC" not in env and "WM_OPTIONS" not in env
    first = Path(env["PATH"].split(os.pathsep)[0])
    assert first == install / "platforms" / "win64MingwDPInt32Opt" / "bin"
    assert env["WM_PROJECT_DIR"] == str(install) and env["WM_PROJECT_VERSION"] == "v2606"


def test_mpi_call_and_missing_program(install, tmp_path, monkeypatch):
    monkeypatch.setattr(om.shutil, "which", lambda name, path=None: None)   # Windows-Suche gibt es unter Linux nicht
    b = om.detect_windows_openfoam(str(install))
    assert b.mpirun(4) == ["mpiexec", "-n", "4"]
    with pytest.raises(om.OpenFOAMError, match="gibtsNicht fehlt"):
        b.command(tmp_path, ["gibtsNicht"])
    opts = om.popen_options(b, tmp_path)
    assert opts["cwd"] == str(tmp_path) and om.popen_options(om.LocalBackend(), tmp_path) == {}


@pytest.mark.parametrize("distros, found, kind", [(["Ubuntu"], True, "wsl"), ([], True, "windows"),
                                                  ([], False, "wsl"), (["Ubuntu"], False, "wsl")])
def test_auto_prefers_wsl(monkeypatch, distros, found, kind):
    """Wer WSL2 eingerichtet hat, rechnet nach dem Update unverändert dort."""
    monkeypatch.setattr(cfg.sys, "platform", "win32")
    monkeypatch.setattr(om, "wsl_distributions", lambda: distros)
    monkeypatch.setattr(cfg, "detect_windows_openfoam",
                        lambda folder="": om.WindowsBackend("C:/x/OpenFOAM-v2606") if found else None)
    assert backend_kind(AppSettings()) == kind
    assert isinstance(create_backend(AppSettings()), om.WslBackend if kind == "wsl" else om.WindowsBackend)


def test_explicit_choice_wins_and_missing_folder_is_reported(monkeypatch):
    monkeypatch.setattr(cfg, "detect_windows_openfoam", lambda folder="": None)
    assert backend_kind(AppSettings(backend="wsl")) == "wsl"
    with pytest.raises(BackendUnavailable, match="C:/weg"):
        create_backend(AppSettings(backend="windows", windows_openfoam_dir="C:/weg"))


def test_old_settings_file_still_loads(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text('{"backend": "wsl", "wsl_distribution": "Ubuntu"}', encoding="utf-8", newline="\n")
    s = cfg.load_settings(f)
    assert s.backend == "wsl" and s.windows_openfoam_dir == ""


def test_exit_reason_windows_codes():
    assert "msmpi.dll" in om.exit_reason(3221225781)          # 0xC0000135
    assert "32-Bit" in om.exit_reason(3221225595)             # 0xC000007B
    assert "32-Bit" in om.exit_reason(3221225595 - 2 ** 32)   # vorzeichenbehaftet
    assert "Arbeitsspeicher" in om.exit_reason(137) and om.exit_reason(1) == ""


def test_write_now_retries_while_file_is_locked(tmp_path, monkeypatch):
    """Austausch als Ganzes (kein halb geschriebenes controlDict), mit Wiederholung, und der Zeitstempel
    liegt weit genug nach dem alten – sonst ignoriert OpenFOAM die Änderung."""
    ctrl = tmp_path / "system" / "controlDict"
    ctrl.parent.mkdir()
    ctrl.write_text("stopAt          endTime;\n", encoding="utf-8", newline="\n")
    before = ctrl.stat().st_mtime
    real, tries = om.os.replace, []

    def locked(src, dst):
        tries.append(ctrl.read_text(encoding="utf-8"))
        if len(tries) < 3:
            raise PermissionError("gesperrt")
        return real(src, dst)
    monkeypatch.setattr(om.os, "replace", locked)
    monkeypatch.setattr(om.time, "sleep", lambda s: None)
    assert om.request_write_now(tmp_path) and len(tries) == 3 and all("endTime" in t for t in tries)
    assert "writeNow" in ctrl.read_text(encoding="utf-8") and ctrl.stat().st_mtime > before + 10
    assert [f.name for f in ctrl.parent.iterdir()] == ["controlDict"]
    assert not om.request_write_now(tmp_path)                 # schon angefordert


def test_strength_calculation_gives_clear_message(tmp_path):
    from cfd_studio.fem.workflow import FemError, run_fem

    class Runner:
        backend = om.WindowsBackend("C:/x/OpenFOAM-v2606")
    with pytest.raises(FemError, match="WSL2"):
        run_fem(None, tmp_path, Runner())


def test_system_check_names_missing_mpi(install, monkeypatch, tmp_path):
    from cfd_studio.core import system_check as sc
    (install.parents[4] / "msmpi" / "msmpi.dll").unlink()
    monkeypatch.setenv("SystemRoot", str(tmp_path / "windows"))
    items = sc.check_openfoam(AppSettings(backend="windows", windows_openfoam_dir=str(install)))
    bad = [i for i in items if not i.ok]
    assert [i.name for i in bad] == ["Microsoft MPI (64 Bit)"] and "msmpisetup.exe" in bad[0].hint


def test_settings_dialog_saves_choice(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
    from cfd_studio.ui.settings_dialog import SettingsDialog

    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    s = AppSettings()
    d = SettingsDialog(s)
    d.backend.setCurrentIndex(d.backend.findData("windows"))
    d.windows_dir.setText(str(tmp_path))
    d._show_windows_state()
    assert "nicht gefunden" in d.windows_info.text()
    d.apply_to(s)
    assert s.backend == "windows" and s.windows_openfoam_dir == str(tmp_path)


@only_windows
def test_cancel_kills_child_processes(tmp_path):
    """taskkill /T beendet auch die Teilprozesse (bei OpenFOAM: mpiexec und seine Löser)."""
    code = ("import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
            "print(p.pid,flush=True); time.sleep(60)")
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    child = int(proc.stdout.readline())
    om.WindowsBackend("C:/x/OpenFOAM-v2606").terminate(tmp_path, proc)
    assert proc.poll() is not None
    out = subprocess.run(["tasklist", "/FI", f"PID eq {child}", "/NH"], capture_output=True, text=True,
                         encoding="ascii", errors="replace").stdout
    assert str(child) not in out
