"""Anfangsfelder aus der analytischen Näherungslösung (nach blockMesh).

Ein gleichförmiger Startwert (Pfropfenströmung, p = 0) zwingt den
Drucklöser in der ersten SIMPLE-Iteration an sein Iterationslimit und
verlängert die Rechnung deutlich. Mit Geschwindigkeitsprofil und linearem
Druckgefälle als Startwert startet der Solver nahe an der Lösung.

* laminar: Hagen-Poiseuille-Profil u = 2·Ū·(1 − r²/R²)
* turbulent: Potenzgesetz u = Ū·(n+1)(2n+1)/(2n²)·(1 − r/R)^(1/n), n = 7
* Druck (kinematisch): p = G/ρ · (L − z) mit G aus Hagen-Poiseuille bzw. Colebrook

Das Ergebnis hängt nicht vom Startwert ab. Bei konvergierter Rechnung
ändert sich nur die Rechenzeit.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from cfd_studio.physics.models import PipeSetup, TurbulenceModel
from cfd_studio.postprocessing import calculations as calc
from cfd_studio.solver import foam_io

POWER_LAW_N = 7.0


def initial_profiles(setup: PipeSetup, centres: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Axialgeschwindigkeit und kinematischer Druck je Zelle."""
    R, L, D = setup.radius, setup.length, setup.diameter
    u_mean = setup.mean_velocity
    r = np.clip(np.hypot(centres[:, 0], centres[:, 1]) / R, 0.0, 1.0)
    if setup.resolved_turbulence is TurbulenceModel.LAMINAR:
        uz = 2.0 * u_mean * (1.0 - r**2)
        gradient = calc.pressure_drop_hagen_poiseuille(
            setup.fluid.dynamic_viscosity, 1.0, setup.flow_rate, D
        )
    else:
        n = POWER_LAW_N
        uz = u_mean * (n + 1) * (2 * n + 1) / (2 * n**2) * (1.0 - r) ** (1.0 / n)
        f = calc.friction_factor_colebrook(setup.reynolds)
        gradient = calc.pressure_drop_darcy(f, 1.0, D, setup.fluid.density, u_mean)
    p = gradient / setup.fluid.density * (L - centres[:, 2])
    return uz, p


def _replace_internal(path: Path, values: str) -> None:
    text = path.read_text(encoding="utf-8")
    new, count = re.subn(r"internalField\s+uniform[^;]*;", lambda _: f"internalField   {values};", text, count=1)
    if count != 1:
        raise ValueError(f"internalField in {path} nicht gefunden")
    path.write_text(new, encoding="utf-8", newline="\n")


def write_initial_fields(case_dir: Path, setup: PipeSetup) -> None:
    """0/U und 0/p mit dem analytischen Startwert überschreiben."""
    case_dir = Path(case_dir)
    centres, _ = foam_io.cell_geometry(foam_io.read_polymesh(case_dir))
    uz, p = initial_profiles(setup, centres)
    n = len(uz)
    u_txt = "\n".join(f"(0 0 {v:.8g})" for v in uz)
    p_txt = "\n".join(f"{v:.8g}" for v in p)
    _replace_internal(case_dir / "0" / "U", f"nonuniform List<vector>\n{n}\n(\n{u_txt}\n)\n")
    _replace_internal(case_dir / "0" / "p", f"nonuniform List<scalar>\n{n}\n(\n{p_txt}\n)\n")
