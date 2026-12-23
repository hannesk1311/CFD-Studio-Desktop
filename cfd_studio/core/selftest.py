"""Selbsttest: das mitgelieferte Beispiel (Doppelrohr-Wärmetauscher) klein durchrechnen.

Prüft in dieser Reihenfolge, was auf dem Rechner funktionieren muss:
1. Baugruppe zerlegen (CAD-Import, Flächen, Bauteile),
2. Netz erzeugen (Hintergrundnetz, Verfeinerung, Bereiche; mit mehreren Prozessen wie bei dir),
3. Strömung und Wärme mit dem CFD-Studio-Löser,
4. Dieselbe Rechnung mit OpenFOAM, gestartet mit den Ergebnissen aus Schritt 3.

Jeder Schritt meldet „OK“ oder den genauen Fehler; danach folgende Schritte entfallen. Die
Rechnung ist kurz (wenige hundert Iterationen), sie prüft Funktion, nicht Genauigkeit.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path

EXAMPLE_DIR = Path(__file__).resolve().parents[1] / "examples"
STEP_FILE = EXAMPLE_DIR / "doppelrohr_waermetauscher.step"
CONFIG_FILE = EXAMPLE_DIR / "doppelrohr_waermetauscher.json"
SELFTEST_ITERATIONS = 200
BALANCE_LIMIT = 0.2            # Energiebilanz im Test (Bruchteil)


@dataclass
class SelfTestStep:
    name: str
    ok: bool
    detail: str


def selftest_work_dir() -> Path:
    """Arbeitsordner ohne Leerzeichen (OpenFOAM kann damit nicht umgehen): erst im Benutzerordner,
    sonst direkt auf dem Systemlaufwerk."""
    from cfd_studio.solver.openfoam_manager import openfoam_path_problem

    d = Path.home() / "CFD_Studio_Selbsttest"
    if openfoam_path_problem(d):
        d = Path(os.environ.get("SystemDrive", "C:") + "/") / "CFD_Studio_Selbsttest"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _finite(*values) -> bool:
    return all(v is not None and not (isinstance(v, float) and math.isnan(v)) for v in values)


def _outlets(summary: dict) -> str:
    parts = []
    for name, f in (summary.get("fluids") or {}).items():
        t = f.get("outlet_temperature")
        parts.append(f"{name} aus {t:.1f} °C" if _finite(t) else f"{name}: keine Austrittstemperatur")
    return ", ".join(parts)


def run_selftest(runner, work: Path, n_processes: int = 1, on_line=None) -> list[SelfTestStep]:
    """Führt die Schritte aus; liefert die Ergebnisse in Reihenfolge."""
    from cfd_studio.core.cht_workflow import run_cht, run_cht_openfoam, run_mesh
    from cfd_studio.geometry.cht_geometry import analyze_assembly_process
    from cfd_studio.core.cht_project import SYMMETRY_CHOICES
    from cfd_studio.solver.cht_case import ChtSetup

    say = on_line or (lambda s: None)
    out: list[SelfTestStep] = []
    cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    sym_key = cfg.get("symmetry", "") or "none"
    sym = SYMMETRY_CHOICES.get(sym_key, SYMMETRY_CHOICES["none"])[1]
    geo_dir, mesh_dir = work / "geometrie", work / "netz"
    own_dir, of_dir = work / "lauf_eigen", work / "lauf_openfoam"

    # 1. Baugruppe zerlegen
    try:
        geo = analyze_assembly_process(STEP_FILE, geo_dir, symmetry=sym, cancelled=lambda: False)
        n_bodies, n_fluids = len(geo.bodies), len(geo.fluids)
        out.append(SelfTestStep("Baugruppe zerlegen", True, f"{n_bodies} Bauteile, {n_fluids} Fluide"))
    except Exception as exc:  # noqa: BLE001
        out.append(SelfTestStep("Baugruppe zerlegen", False, f"{type(exc).__name__}: {exc}"))
        return out

    setup = ChtSetup.from_dict(cfg["setup"])
    setup.iterations = SELFTEST_ITERATIONS
    setup.n_processes = n_processes

    # 2. Netz erzeugen
    try:
        cells = run_mesh(geo, geo_dir, setup, mesh_dir, runner, say, n_processes=n_processes)
        total = sum(cells.values())
        if total <= 0 or any(v <= 0 for v in cells.values()):
            raise RuntimeError(f"leere Bereiche: {cells}")
        par = f", {n_processes} Prozesse" if n_processes > 1 else ""
        out.append(SelfTestStep("Netz erzeugen", True, f"{total:,} Zellen{par}".replace(",", ".")))
    except Exception as exc:  # noqa: BLE001
        out.append(SelfTestStep("Netz erzeugen", False, f"{type(exc).__name__}: {exc}"))
        return out

    # 3. CFD-Studio-Löser
    try:
        res = run_cht(geo, geo_dir, setup, mesh_dir, own_dir, runner, say, n_processes=n_processes, max_passes=1)
        bal = res.get("balance_error")
        if not _finite(bal) or abs(bal) > BALANCE_LIMIT:
            raise RuntimeError(f"Energiebilanz {bal} (erlaubt bis {BALANCE_LIMIT:.0%}); {_outlets(res)}")
        out.append(SelfTestStep("Rechnung (CFD-Studio-Löser)", True, f"{_outlets(res)}, Bilanz {abs(bal):.1%}"))
    except Exception as exc:  # noqa: BLE001
        out.append(SelfTestStep("Rechnung (CFD-Studio-Löser)", False, f"{type(exc).__name__}: {exc}"))
        return out

    # 4. OpenFOAM, Startwerte aus Schritt 3
    try:
        setup_of = ChtSetup.from_dict({**setup.to_dict(), "solver": "openfoam"})
        res = run_cht_openfoam(geo, setup_of, mesh_dir, of_dir, runner, say, n_processes=n_processes,
                               init_from=own_dir, stop_on_goals=False)
        bal = res.get("balance_error")
        if not _finite(bal) or abs(bal) > BALANCE_LIMIT:
            raise RuntimeError(f"Energiebilanz {bal} (erlaubt bis {BALANCE_LIMIT:.0%}); {_outlets(res)}")
        out.append(SelfTestStep("Rechnung (OpenFOAM)", True, f"{_outlets(res)}, Bilanz {abs(bal):.1%}"))
    except Exception as exc:  # noqa: BLE001
        out.append(SelfTestStep("Rechnung (OpenFOAM)", False, f"{type(exc).__name__}: {exc}"))
    return out


def report_text(steps: list[SelfTestStep]) -> str:
    """Bericht zum Kopieren oder Lesen; am Ende eine klare Gesamtaussage."""
    lines = [f"{'✔' if s.ok else '✘'} {s.name}: {s.detail}" for s in steps]
    if steps and all(s.ok for s in steps) and len(steps) == 4:
        lines.append("\nAlles OK – die Rechnung funktioniert auf diesem Rechner.")
    else:
        failed = next((s for s in steps if not s.ok), None)
        lines.append("\nNicht bestanden" + (f" bei „{failed.name}“: {failed.detail}" if failed else "")
                     + ".\nBitte diesen Bericht unter Hilfe → KI-Hilfe mitschicken.")
    return "\n".join(lines)


__all__ = ["run_selftest", "report_text", "selftest_work_dir", "SelfTestStep"]
