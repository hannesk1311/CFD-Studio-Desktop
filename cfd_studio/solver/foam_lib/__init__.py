"""Eigene OpenFOAM-Bibliothek (Wandkondensation): Quelltext liegt hier, gebaut wird sie beim ersten Lauf.

``build.sh`` übersetzt mit ``wmake`` in ``$HOME/.cache/cfdstudio/foam/<Prüfsumme>-<Version>-<Optionen>/``
(nie in der Programminstallation) und schreibt den Pfad der Bibliothek in ``cfds_lib.txt`` des Falls.
Gleiche Quellen und gleiche OpenFOAM-Version: die vorhandene Bibliothek wird weiterverwendet.

OpenFOAM direkt unter Windows hat keinen Compiler. Dafür liegt die Bibliothek fertig übersetzt in
``windows/<Version>/`` und wird in den Fall kopiert. Nach Änderungen an den Quellen neu übersetzen:
``tools/kondensation_windows/bauen.sh`` (ein Test vergleicht die Prüfsumme der Quellen).
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from cfd_studio.solver.case_generator import Dialect
from cfd_studio.solver.openfoam_manager import CaseRunner, LineCallback, OpenFOAMError, WindowsBackend

SOURCE_DIR = Path(__file__).resolve().parent / "cfdsCondensation"
BUILD_SCRIPT = Path(__file__).resolve().parent / "build.sh"
LIB_FILE = "cfds_lib.txt"
WINDOWS_DIR = Path(__file__).resolve().parent / "windows"
WINDOWS_LIB = "libcfdsCondensation.dll"


def source_files() -> list[Path]:
    """Quelltexte der Bibliothek (ohne von wmake erzeugte Ordner)."""
    files = [f for f in SOURCE_DIR.glob("*") if f.suffix in (".C", ".H")]
    files += [SOURCE_DIR / "Make" / "files", SOURCE_DIR / "Make" / "options", BUILD_SCRIPT]
    return sorted(files)


def source_hash() -> str:
    h = hashlib.sha256()
    for f in source_files():
        h.update(f.name.encode())
        h.update(f.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:16]


def code_hash() -> str:
    """Prüfsumme des C++-Quelltexts; steht neben der fertigen Windows-Bibliothek in ``quellen.txt``."""
    h = hashlib.sha256()
    for f in sorted(f for f in SOURCE_DIR.glob("*") if f.suffix in (".C", ".H")):
        h.update(f.name.encode())
        h.update(f.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def windows_versions() -> list[str]:
    """OpenFOAM-Versionen, für die eine fertige Windows-Bibliothek dabei ist."""
    return sorted(d.parent.name for d in WINDOWS_DIR.glob(f"v*/{WINDOWS_LIB}"))


def _windows_library(version: str, case_dir: Path) -> str:
    """Fertige Bibliothek in den Fall kopieren. In den Fall kommt nur ihr Name: OpenFOAM startet im Fallordner und
    findet sie dort, auch wenn der Programmordner Leerzeichen oder Umlaute enthält."""
    source = WINDOWS_DIR / version / WINDOWS_LIB
    if not source.is_file():
        raise OpenFOAMError(f"Die Wandkondensation gibt es unter Windows nur für OpenFOAM {', '.join(windows_versions())}, "
                            f"eingerichtet ist {version}. Bitte OpenFOAM über das Startmenü neu einrichten, OpenFOAM in "
                            "WSL2 wählen oder die Kondensation ausschalten.")
    try:
        case_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, case_dir / WINDOWS_LIB)
    except OSError as exc:
        raise OpenFOAMError(f"Kondensationsbibliothek lässt sich nicht in den Fall kopieren: {exc}") from exc
    return WINDOWS_LIB


def ensure_library(runner: CaseRunner, case_dir: Path, on_line: LineCallback | None = None) -> str:
    """Bibliothek bereitstellen und ihren Pfad liefern, wie ihn OpenFOAM sieht (Linux: bei Bedarf bauen)."""
    backend = runner.backend
    if backend.dialect is not Dialect.ESI:
        raise OpenFOAMError("Die Wandkondensation gibt es nur mit OpenFOAM von openfoam.com (ESI, z. B. v2506).")
    if isinstance(backend, WindowsBackend):
        return _windows_library(backend.version, Path(case_dir))
    case_dir = Path(case_dir)
    out = case_dir / LIB_FILE
    out.unlink(missing_ok=True)
    result = runner.run_step(
        case_dir, ["bash", backend.linux_path(BUILD_SCRIPT), backend.linux_path(SOURCE_DIR), source_hash(),
                   backend.linux_path(out)], "foamlib", on_line, check=False)
    path = out.read_text(encoding="utf-8").strip() if out.exists() else ""
    if result.returncode != 0 or not path:
        log = result.log_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        reason = next((line.split("CFDS-FEHLER:", 1)[1].strip() for line in log if "CFDS-FEHLER:" in line),
                      f"Rückgabewert {result.returncode}")
        raise OpenFOAMError(f"Kondensationsbibliothek nicht gebaut: {reason}\n" + "\n".join(log[-12:])
                            + f"\n(Protokoll {result.log_path})")
    return path
