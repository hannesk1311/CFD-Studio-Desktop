"""Systemprüfung (Projektplan Phase 9, „Prüfassistent“).

Prüft Schritt für Schritt, ob alles für eine Rechnung vorhanden ist, und
nennt bei Fehlern den Befehl zur Behebung. Unter Windows wird je nach
Einstellung WSL2 oder OpenFOAM direkt unter Windows geprüft, unter Linux lokal.

Aufruf an der Kommandozeile: ``python -m cfd_studio.core.system_check``
"""

from __future__ import annotations

import importlib
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass

from cfd_studio.app.config import AppSettings, BackendUnavailable, backend_kind, create_backend
from cfd_studio.solver.openfoam_manager import (
    NO_WINDOW, WindowsBackend, WslBackend, find_msmpi, openfoam_path_problem, pick_distribution,
)

ESI_INSTALL = ("curl -s https://dl.openfoam.com/add-debian-repo.sh | sudo bash && "
               "sudo apt-get install -y openfoam2506-default")
WINDOWS_INSTALL = ("Startmenü: „CFD Studio – OpenFOAM für Windows einrichten“ (lädt etwa 200 MB). Liegt OpenFOAM "
                   "schon woanders: Ordner unter Extras → Einstellungen angeben")
MSMPI_INSTALL = ("Startmenü: „CFD Studio – OpenFOAM für Windows einrichten“, oder Microsoft MPI 10 (64 Bit) "
                 "installieren (msmpisetup.exe)")
TOOLS = (("simpleFoam", "Solver"), ("chtMultiRegionSimpleFoam", "Solver Wärmeübertragung"),
         ("blockMesh", "Hintergrundnetz"), ("snappyHexMesh", "Vernetzung"),
         ("surfaceFeatureExtract", "Kantenerkennung"), ("checkMesh", "Netzprüfung"),
         ("decomposePar", "Parallelrechnung"))
PACKAGES = [("PySide6", "Oberfläche"), ("numpy", "Rechenkern"), ("pyvista", "3D-Ansicht"),
            ("pyvistaqt", "3D-Ansicht interaktiv"), ("gmsh", "STEP-Import"),
            ("reportlab", "PDF-Bericht"), ("matplotlib", "Diagramme im Bericht")]


@dataclass
class CheckItem:
    name: str
    ok: bool
    detail: str
    hint: str = ""
    optional: bool = False


def _run(cmd: list[str], timeout: int = 60, **options) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, **NO_WINDOW, **options)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, str(exc)
    raw = r.stdout + r.stderr
    # wsl.exe gibt eigene Meldungen als UTF-16 aus, Linux-Programme als UTF-8
    text = raw.decode("utf-16-le", errors="replace") if b"\x00" in raw else raw.decode("utf-8", errors="replace")
    return r.returncode, text.replace("\x00", "").strip()


def check_packages() -> list[CheckItem]:
    items = []
    for module, purpose in PACKAGES:
        try:
            mod = importlib.import_module(module)
            version = getattr(mod, "__version__", "")
            items.append(CheckItem(f"Python-Paket {module}", True, f"{version} – {purpose}".strip(" –")))
        except Exception as exc:  # noqa: BLE001 – auch Ladefehler (fehlende DLLs) melden
            items.append(CheckItem(f"Python-Paket {module}", False, f"fehlt ({purpose}): {exc}",
                                   f"pip install {module}", optional=module in ("pyvistaqt", "reportlab",
                                                                                "matplotlib")))
    return items


MIN_WIN_BUILD = 19041          # Windows 10 Version 2004: WSL2 mit „wsl --install“


def windows_version() -> tuple[str, int, str]:
    """(Name, Build, Version wie „22H2“) – Windows 11 ab Build 22000. Ohne Windows: ("", 0, "")."""
    if sys.platform != "win32":
        return "", 0, ""
    import platform

    try:
        build = int(platform.version().split(".")[2])
    except (IndexError, ValueError):
        build = 0
    display = ""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
            for name in ("DisplayVersion", "ReleaseId"):
                try:
                    display = str(winreg.QueryValueEx(k, name)[0])
                    break
                except OSError:
                    continue
    except OSError:
        pass
    return ("Windows 11" if build >= 22000 else "Windows 10" if build >= 10240 else "Windows"), build, display


def check_windows() -> list[CheckItem]:
    """Windows 10 (ab 2004) oder 11, 64-Bit x64."""
    if sys.platform != "win32":
        return []
    import platform

    name, build, display = windows_version()
    machine = platform.machine().upper()
    text = f"{name} {display} (Build {build}), {machine}".replace("  ", " ")
    if machine not in ("AMD64", "X86_64"):
        return [CheckItem("Windows", False, text, "CFD Studio braucht ein 64-Bit-Windows auf x64 (Intel/AMD); "
                          "ARM-Geräte werden nicht unterstützt")]
    if build and build < MIN_WIN_BUILD:
        return [CheckItem("Windows", False, text, "Windows 10 auf Version 22H2 aktualisieren (Einstellungen → "
                          "Update und Sicherheit) – WSL2 braucht mindestens Version 2004 (Build 19041)")]
    return [CheckItem("Windows", True, text)]


def check_wsl(distribution: str) -> list[CheckItem]:
    if sys.platform != "win32":
        return []
    if shutil.which("wsl.exe") is None and shutil.which("wsl") is None:
        return [CheckItem("WSL2", False, "wsl.exe nicht gefunden",
                          "PowerShell als Administrator: wsl --install -d Ubuntu --web-download, danach neu starten")]
    rc, out = _run(["wsl.exe", "-l", "-q"])
    distros = [d.strip() for d in out.splitlines() if d.strip()]
    if rc != 0:
        return [CheckItem("WSL2", False, out or "wsl.exe -l schlug fehl",
                          "PowerShell als Administrator: wsl --install -d Ubuntu --web-download")]
    items = [CheckItem("WSL2", True, "installiert, Distributionen: " + (", ".join(distros) or "keine"))]
    if not distros:
        items.append(CheckItem("Linux-Distribution", False, "keine installiert",
                               "PowerShell als Administrator: wsl --install -d Ubuntu --web-download"))
    else:
        used = pick_distribution(distribution, distros)
        note = "" if used.lower() == distribution.lower() else f" (eingestellt war {distribution})"
        items.append(CheckItem(f"Distribution {used}", True, "wird verwendet" + note))
    return items


def check_windows_openfoam(backend: WindowsBackend) -> list[CheckItem]:
    """OpenFOAM direkt unter Windows: Programme vorhanden und wirklich startbar (DLLs), auch mit MPI."""
    from pathlib import Path

    from cfd_studio.core.resource_manager import detect_local_hardware
    from cfd_studio.solver.openfoam_manager import exit_reason

    items = [CheckItem("OpenFOAM direkt unter Windows", True, f"Version {backend.version}, {backend.install_dir}")]
    if openfoam_path_problem(backend.install_dir):
        items.append(CheckItem("OpenFOAM-Ordner", False, f"enthält Leerzeichen: {backend.install_dir}",
                               "OpenFOAM in einen Ordner ohne Leerzeichen legen, z. B. C:\\CFD-Studio-OpenFOAM"))
    mpi = find_msmpi(Path(backend.install_dir))
    items.append(CheckItem("Microsoft MPI (64 Bit)", mpi is not None,
                           "nicht gefunden – ohne msmpi.dll startet kein OpenFOAM-Programm" if mpi is None
                           else mpi or "installiert", "" if mpi is not None else MSMPI_INSTALL))
    if mpi is None:
        return items
    with tempfile.TemporaryDirectory(prefix="cfdstudio_check_") as tmp:
        options = backend.popen_options(Path(tmp))
        for tool, purpose in TOOLS:
            exe = backend.program(tool)
            if exe is None:
                items.append(CheckItem(tool, False, f"fehlt ({purpose})", WINDOWS_INSTALL))
                continue
            rc, out = _run([exe, "-help"], **options)
            items.append(CheckItem(tool, rc == 0, exe if rc == 0 else f"startet nicht (Code {rc}){exit_reason(rc)}",
                                   "" if rc == 0 else WINDOWS_INSTALL))
        mpiexec, tool = backend.program("mpiexec"), backend.program("blockMesh")
        rc, out = _run([mpiexec, "-n", "2", tool, "-help"], **options) if mpiexec and tool else (-1, "mpiexec fehlt")
        items.append(CheckItem("mpiexec", rc == 0, mpiexec if rc == 0 else f"Parallelrechnung: {out[-160:]}",
                               "" if rc == 0 else MSMPI_INSTALL))
    from cfd_studio.solver.foam_lib import windows_versions

    known = backend.version in windows_versions()
    items.append(CheckItem("Kondensation", known, "fertige Bibliothek vorhanden" if known else
                           f"nur für OpenFOAM {', '.join(windows_versions())}", "" if known else WINDOWS_INSTALL,
                           optional=True))
    items.append(CheckItem("CalculiX (ccx)", False, "Festigkeitsrechnung geht bisher nur mit WSL2",
                           "Dafür unter Extras → Einstellungen als Berechnungssystem WSL2 wählen", optional=True))
    hw = detect_local_hardware()
    if hw.memory_total_gb:
        items.append(CheckItem("Arbeitsspeicher für OpenFOAM", hw.memory_total_gb >= 4.0,
                               f"{hw.memory_total_gb:.1f} GB gesamt, {hw.memory_available_gb:.1f} GB frei"))
    return items


def check_openfoam(settings: AppSettings) -> list[CheckItem]:
    try:
        backend = create_backend(settings)
    except BackendUnavailable as exc:
        return [CheckItem("OpenFOAM", False, str(exc),
                          WINDOWS_INSTALL if settings.backend == "windows" else ESI_INSTALL)]
    if isinstance(backend, WindowsBackend):
        return check_windows_openfoam(backend)
    items = []
    with tempfile.TemporaryDirectory(prefix="cfdstudio_check_") as tmp:
        cwd = "/tmp" if isinstance(backend, WslBackend) else tmp

        def run(args):
            return _run(backend.command(cwd, args))

        rc, out = run(["printenv", "WM_PROJECT_VERSION"])
        if rc != 0 or not out:
            where = getattr(backend, "bashrc", None) or "automatisch gesucht"
            items.append(CheckItem("OpenFOAM-Umgebung", False,
                                   f"bashrc {where} nicht ladbar ({out[-160:] or 'keine Ausgabe'}). Ist OpenFOAM "
                                   "installiert? Sonst Pfad unter Extras → Einstellungen anpassen.",
                                   ESI_INSTALL))
            return items
        version = out.splitlines()[-1]
        line = "ESI (openfoam.com)" if version.startswith("v") else "Foundation (openfoam.org)"
        configured = getattr(backend, "bashrc", None) or ""
        _, used = run(["printenv", "CFDSTUDIO_BASHRC"])
        used = used.splitlines()[-1].strip() if used.strip() else ""
        note = (f" – eingestellte bashrc {configured} nicht gefunden, verwendet wird {used}"
                if configured and used and used != configured else "")
        items.append(CheckItem("OpenFOAM-Umgebung", True, f"Version {version}, {line}{note}"))
        for tool, purpose in (("simpleFoam", "Solver"), ("blockMesh", "Hintergrundnetz"),
                              ("snappyHexMesh", "Vernetzung"), ("surfaceFeatureExtract", "Kantenerkennung"),
                              ("checkMesh", "Netzprüfung"), ("decomposePar", "Parallelrechnung"),
                              ("mpirun", "Parallelrechnung")):
            rc, out = run(["which", tool])
            items.append(CheckItem(tool, rc == 0, out.splitlines()[-1] if rc == 0 and out else f"fehlt ({purpose})",
                                   "" if rc == 0 else ESI_INSTALL))
        if version.startswith("v"):
            missing = [tool for tool in ("wmake", "g++", "make") if run(["which", tool])[0] != 0]
            items.append(CheckItem("Compiler für Kondensation (wmake, g++)", not missing,
                                   "vorhanden" if not missing else f"fehlt: {', '.join(missing)} (nur für die "
                                   "Wandkondensation in OpenFOAM)",
                                   "" if not missing else "sudo apt-get install -y openfoam2506-default g++ make",
                                   optional=True))
        rc, out = run(["which", "ccx"])
        items.append(CheckItem("CalculiX (ccx)", rc == 0,
                               out.splitlines()[-1] if rc == 0 and out else "fehlt (Festigkeitsrechnung)",
                               "" if rc == 0 else "sudo apt-get install -y calculix-ccx", optional=True))
        rc, out = run(["cat", "/proc/meminfo"])
        if rc == 0:
            from cfd_studio.core.resource_manager import parse_meminfo

            total, avail = parse_meminfo(out)
            hint = ("%UserProfile%\\.wslconfig: [wsl2] memory=40GB – danach wsl --shutdown"
                    if isinstance(backend, WslBackend) else "")
            items.append(CheckItem("Arbeitsspeicher für OpenFOAM", total >= 4.0,
                                   f"{total:.1f} GB gesamt, {avail:.1f} GB frei", hint if total < 16 else ""))
    return items


def run_all(settings: AppSettings | None = None) -> list[CheckItem]:
    settings = settings or AppSettings()
    items = check_windows() + check_packages()
    wsl = check_wsl(settings.wsl_distribution) if backend_kind(settings) == "wsl" else []
    items += wsl
    if all(i.ok for i in wsl):
        items += check_openfoam(settings)
    return items


def main() -> int:
    from cfd_studio.app.config import load_settings

    items = run_all(load_settings())
    for i in items:
        mark = "OK    " if i.ok else ("HINWEIS" if i.optional else "FEHLER")
        print(f"[{mark}] {i.name}: {i.detail}")
        if not i.ok and i.hint:
            print(f"         → {i.hint}")
    return 0 if all(i.ok or i.optional for i in items) else 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["CheckItem", "run_all"]
