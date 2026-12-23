"""OpenFOAM für Windows einrichten: Paket von openfoam.com laden, prüfen, auspacken.

Startet das Setup (Auswahl „OpenFOAM für Windows mit einrichten“) oder der Eintrag im Startmenü:
``python -m cfd_studio.tools.openfoam_windows``. Ohne Administratorrechte.

Das Paket ist ein NSIS-Installationsprogramm. Es wird nicht ausgeführt, sondern ausgepackt: Darin liegen
``msys64.7z`` (OpenFOAM) und ``msmpisetup.exe`` (Microsoft MPI, enthält eine 64-Bit-MSI). Die Stellen in der
Datei stehen fest, weil nur genau das Paket mit der hinterlegten Prüfsumme angenommen wird.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zlib
from pathlib import Path

from cfd_studio.solver.openfoam_manager import (
    NO_WINDOW, detect_windows_openfoam, find_msmpi, find_openfoam_dir, openfoam_path_problem,
)

VERSION = "v2606"
URL = "https://dl.openfoam.com/source/v2606/OpenFOAM-v2606-windows-mingw.exe"
SIZE = 203_083_004
SHA256 = "020321d58b42e1d2ad0b616cdde17f92503608edd902388fb8c73e94e9cb1e25"
ARCHIVE = (9_052_584, 193_764_285)          # Anfang, Länge von msys64.7z im Paket
MSMPI_BLOCK = (3_709_115, 5_341_682)        # Anfang, Länge des gepackten msmpisetup.exe
MSI_OFFSET = 3_449_344                      # Anfang der 64-Bit-MSI in msmpisetup.exe
PREFIX = f"msys64/home/ofuser/OpenFOAM/OpenFOAM-{VERSION}/"
PARTS = ("etc", "platforms", "META-INFO", "ThirdParty", "LICENSE.md", "README.md")
FOLDER = "CFD-Studio-OpenFOAM"
MARKER = "cfd-studio-openfoam.json"         # nur Ordner mit dieser Datei entfernt der Deinstaller
NEED_GB = 2.0


class SetupError(RuntimeError):
    pass


def target_folder() -> Path:
    """Im Benutzerprofil; steht dort ein Leerzeichen im Pfad (Benutzername), direkt auf dem Systemlaufwerk."""
    local = os.environ.get("LOCALAPPDATA")
    if local and local.isascii() and openfoam_path_problem(local) is None:
        return Path(local) / FOLDER
    return Path(os.environ.get("SystemDrive", "C:") + "\\") / FOLDER


def download(dest: Path, say=print, url: str = URL) -> None:
    """Paket laden, Fortschritt in 5-%-Schritten melden."""
    say(f"OpenFOAM {VERSION} laden ({SIZE / 1e6:.0f} MB) von openfoam.com …")
    request = urllib.request.Request(url, headers={"User-Agent": "CFD-Studio-Setup"})
    done, shown = 0, -1
    try:
        with urllib.request.urlopen(request, timeout=60) as src, open(dest, "wb") as out:
            while block := src.read(1 << 20):
                out.write(block)
                done += len(block)
                step = int(20 * done / SIZE)
                if step != shown:
                    shown = step
                    say(f"  {min(100, 5 * step)} %")
    except OSError as exc:
        raise SetupError(f"Herunterladen fehlgeschlagen ({exc}). Internetverbindung prüfen und erneut "
                         "versuchen.") from exc


def verify(package: Path) -> None:
    digest = hashlib.sha256()
    with open(package, "rb") as f:
        while block := f.read(1 << 20):
            digest.update(block)
    if digest.hexdigest() != SHA256:
        raise SetupError("Die geladene Datei ist unvollständig oder verändert (Prüfsumme stimmt nicht). "
                         "Es wurde nichts eingerichtet. Bitte erneut versuchen.")


def _copy_range(src, start: int, length: int, dest: Path) -> None:
    src.seek(start)
    with open(dest, "wb") as out:
        while length > 0:
            block = src.read(min(1 << 20, length))
            if not block:
                raise SetupError("Das OpenFOAM-Paket ist unvollständig.")
            out.write(block)
            length -= len(block)


def extract_openfoam(package: Path, work: Path, target: Path) -> None:
    import py7zr

    archive = work / "msys64.7z"
    with open(package, "rb") as f:
        _copy_range(f, *ARCHIVE, archive)
    raw = work / "roh"
    with py7zr.SevenZipFile(archive) as z:
        wanted = tuple(PREFIX + p for p in PARTS)
        names = [n for n in z.getnames() if n in wanted or n.startswith(tuple(w + "/" for w in wanted))]
        z.extract(path=raw, targets=names)
    archive.unlink()
    shutil.move(str(raw / PREFIX), str(target / f"OpenFOAM-{VERSION}"))


def extract_msmpi(package: Path, work: Path, target: Path) -> None:
    """64-Bit-Fassung von Microsoft MPI ohne Installation auspacken (administrative Kopie der MSI)."""
    with open(package, "rb") as f:
        f.seek(MSMPI_BLOCK[0])
        setup = zlib.decompressobj(-15).decompress(f.read(MSMPI_BLOCK[1]))
    msi = work / "msmpi.msi"
    msi.write_bytes(setup[MSI_OFFSET:])
    out = work / "msmpi"
    r = subprocess.run(f'msiexec /a "{msi}" /qn TARGETDIR="{out}"', timeout=300, **NO_WINDOW)
    files = {p.name.lower(): p for p in out.rglob("*") if p.is_file()} if out.exists() else {}
    dest = target / "msmpi"
    dest.mkdir()
    for name, sources in {"msmpi.dll": ("msmpi64.dll",), "msmpires.dll": ("msmpires64.dll",)}.items():
        found = next((p for p in out.rglob("*") if p.is_file() and _x64(p) and
                      p.name.lower() in (name, *sources)), None) if files else None
        if found is None:
            raise SetupError(f"Microsoft MPI ließ sich nicht auspacken (msiexec meldet {r.returncode}).")
        shutil.copy2(found, dest / name)
    for name in ("mpiexec.exe", "smpd.exe", "msmpilaunchsvc.exe"):
        if name not in files:
            raise SetupError(f"Microsoft MPI ist unvollständig: {name} fehlt.")
        shutil.copy2(files[name], dest / name)
    for p in files.values():
        if p.suffix.lower() in (".rtf", ".txt"):       # Lizenzbedingungen und Hinweise
            shutil.copy2(p, dest / p.name)


def _x64(path: Path) -> bool:
    from cfd_studio.solver.openfoam_manager import is_64bit_dll

    return is_64bit_dll(path)


def check(folder: Path) -> None:
    """Startet wirklich ein OpenFOAM-Programm, auch über mpiexec?"""
    backend = detect_windows_openfoam(str(folder))
    if backend is None or not backend.mpi_dir:
        raise SetupError("Nach dem Auspacken fehlen Programme.")
    options = backend.popen_options(folder)
    for cmd in (["blockMesh", "-help"], ["mpiexec", "-n", "2", "blockMesh", "-help"]):
        r = subprocess.run(backend.command(folder, cmd), capture_output=True, timeout=120, **NO_WINDOW, **options)
        if r.returncode != 0:
            raise SetupError(f"{cmd[0]} startet nicht (Code {r.returncode}).")


def existing() -> Path | None:
    """Schon eingerichtetes, vollständiges OpenFOAM an einer der üblichen Stellen."""
    found = detect_windows_openfoam()
    return Path(found.install_dir) if found and find_msmpi(Path(found.install_dir)) is not None else None


def install(target: Path, package: Path | None = None, say=print) -> Path:
    if openfoam_path_problem(target):
        raise SetupError(f"Der Ordner darf keine Leerzeichen enthalten: {target}")
    if target.exists() and any(target.iterdir()):
        if not (target / MARKER).is_file():
            raise SetupError(f"Der Ordner {target} ist schon belegt. Bitte leeren oder umbenennen.")
        shutil.rmtree(target)                        # eigene, unvollständige oder ältere Einrichtung
    target.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(target).free / 1e9
    if free < NEED_GB:
        target.rmdir()
        raise SetupError(f"Zu wenig Speicherplatz: {free:.1f} GB frei, nötig sind {NEED_GB:.0f} GB.")
    marker = target / MARKER
    marker.write_text(json.dumps({"openfoam": VERSION, "fertig": False}), encoding="utf-8", newline="\n")
    try:
        # Arbeitsordner auf demselben Laufwerk: Verschieben statt Kopieren
        with tempfile.TemporaryDirectory(prefix="tmp_", dir=target) as tmp:
            work = Path(tmp)
            if package is None:
                package = work / "paket.exe"
                download(package, say)
            say("Prüfsumme kontrollieren …")
            verify(package)
            say("OpenFOAM auspacken (ein bis zwei Minuten) …")
            extract_openfoam(package, work, target)
            say("Microsoft MPI auspacken …")
            extract_msmpi(package, work, target)
        say("Probestart …")
        check(target)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    marker.write_text(json.dumps({"openfoam": VERSION, "fertig": True, "quelle": URL}), encoding="utf-8", newline="\n")
    return find_openfoam_dir(target)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="OpenFOAM für Windows einrichten")
    ap.add_argument("--ziel", type=Path, help="Zielordner ohne Leerzeichen")
    ap.add_argument("--paket", type=Path, help="schon geladenes Paket verwenden")
    ap.add_argument("--warten", action="store_true", help="Fenster am Ende offen lassen")
    a = ap.parse_args(argv)
    code = 1
    if sys.platform != "win32":
        print("Nur für Windows. Unter Linux OpenFOAM als Paket installieren.")
        return code
    try:
        found = None if a.ziel else existing()
        if found:
            print(f"OpenFOAM ist schon eingerichtet: {found}")
        else:
            print("OpenFOAM (GPL-3.0) und Microsoft MPI (Lizenz: Microsoft) werden eingerichtet.\n"
                  "Dieses Fenster schließt sich von selbst." if not a.warten else "OpenFOAM wird eingerichtet.")
            print(f"Fertig: {install(a.ziel or target_folder(), a.paket, lambda s: print(s, flush=True))}")
        code = 0
    except SetupError as exc:
        print(f"FEHLER: {exc}")
    except Exception as exc:  # noqa: BLE001 – verständliche Meldung statt Absturz im Setup
        print(f"FEHLER: {type(exc).__name__}: {exc}")
    if a.warten:
        input("Eingabetaste zum Schließen …")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
