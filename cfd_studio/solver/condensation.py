"""Gasseitige Wandkondensation im OpenFOAM-Lauf (``chtMultiRegionSimpleFoam``).

Gerechnet wird in der eigenen Bibliothek (``solver/foam_lib``); hier stehen die Falleinträge, die Prüfungen
und die Auswertung. Modell je Wandfläche eines Gases mit Wasserdampf:

* m'' = g·ln((1 − Y_w)/(1 − Y)) ≥ 0, g = α_eff·δ·Le^(−2/3) (Lewis-Analogie), Y_w = Sättigung bei Wandtemperatur
* Massensenke als Absaugung über die Geschwindigkeit an der Wand, H₂O als eigene Transportgleichung
* Verdampfungswärme an der Grenzfläche (Randbedingung ``turbulentTemperatureRadCoupledMixed``), nicht im Gas

Nicht abgebildet: Filmdicke und Filmwiderstand, Abtropfen, Ablauf, Wiederverdampfung, Nebel im Gasraum, Eis.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np

LEWIS = 0.85                  # Lewis-Zahl Wasserdampf (wie cht_energy.LEWIS)
SC, SCT = 0.6, 0.85           # Schmidt-Zahl molekular / turbulent
RELAX_MAX = 0.2
SETTLE_ITERATIONS = 300       # nach Anlauf und Rampe mindestens noch so viele Iterationen
OF_SOLVER = "chtMultiRegionSimpleFoam"
PRERUN_FILE = "vorlauf_openfoam.json"    # kennzeichnet den Strömungsvorlauf mit simpleFoam
BALANCE_COLUMNS = ("time", "ramp", "vapour_in", "vapour_out", "condensate", "mass_in", "mass_out", "q_sens",
                   "q_suction", "q_latent", "q_rad", "area", "relax_residual", "water_error", "mass_error",
                   "energy_error", "h_condensate", "tw_min", "tw_max", "mdot_max")
NOT_MODELLED = ("Nicht abgebildet: Filmdicke und Filmwiderstand, Abtropfen und Ablauf des Kondensats, "
                "Wiederverdampfung, Nebel im Gasraum, Eis.")


# ------------------------------------------------------------------ Gas und Prüfungen
def vapour_composition(f) -> dict | None:
    """Wasserdampf eines Gases: Druck, Molmasse des trockenen Gases, Dampf-Massenanteil am Eintritt,
    Taupunkt. None ohne Wasserdampf (auch für Flüssigkeiten)."""
    if f.kind != "gas" or not (f.fuel or f.water_fraction > 0):
        return None
    from cfd_studio.physics.combustion import flue_gas

    g = flue_gas(f.fuel or "custom", f.air_ratio, f.p_outlet, f.water_fraction)
    if g.x_h2o <= 0:
        return None
    return {"p": f.p_outlet, "m_dry": (g.molar_mass - g.x_h2o * 18.015) / max(1.0 - g.x_h2o, 1e-6),
            "y_in": g.x_h2o * 18.015 / g.molar_mass, "dew_point": g.dew_point}


def condensing_fluids(setup) -> dict[str, dict]:
    """Gase, für die das Modell gerechnet wird (leer, wenn die Kondensation aus ist)."""
    if not setup.condensation:
        return {}
    return {f.name: c for f in setup.fluids if (c := vapour_composition(f)) is not None}


def required_iterations(setup) -> int:
    return setup.condensation_start + setup.condensation_ramp + SETTLE_ITERATIONS


def problems(setup) -> list[str]:
    """Was mit der Kondensation im OpenFOAM-Lauf nicht geht."""
    if not setup.condensation:
        return []
    out = []
    gases = condensing_fluids(setup)
    if not gases:
        out.append("Kondensation braucht ein Gas mit Wasserdampf (Brennstoff oder Wasserdampfanteil angeben)")
    if setup.condensation_start < 0 or setup.condensation_ramp < 0:
        out.append("Kondensation: Beginn und Rampe dürfen nicht negativ sein")
    if setup.iterations < required_iterations(setup):
        out.append(f"Kondensation: mindestens {required_iterations(setup)} Iterationen (trocken bis "
                   f"{setup.condensation_start}, Rampe {setup.condensation_ramp}, danach {SETTLE_ITERATIONS}); "
                   f"eingestellt sind {setup.iterations}")
    for f in setup.fluids:
        if f.name not in gases:
            continue
        if not f.is_classic_pair():
            out.append(f"{f.name}: Kondensation braucht einen Durchfluss-Einlass und einen Druck-Auslass")
        if f.periodic_pair:
            out.append(f"{f.name}: Kondensation geht nicht mit periodischen Rändern")
        for w in setup.walls:
            if f"fluid:{f.name}" in w.targets and (w.slip or (w.velocity and any(w.velocity))):
                out.append(f"Wand „{w.name}“: mit Kondensation keine reibungsfreie oder bewegte Gaswand")
    return out


# ------------------------------------------------------------------ Falleinträge
def wall_patches(patches, setup, fluid: str) -> list[str]:
    """Grenzflächen eines Gases zu Festkörpern (``<gas>_to_<festkörper>``)."""
    solids = {s.name for s in setup.solids}
    return [p for p in patches if p.startswith(f"{fluid}_to_") and p.split("_to_", 1)[1] in solids]


def case_info(case_dir: Path, setup, library: str) -> dict:
    """Alles, was ``controlDict`` braucht, aus den Netzen des Falls."""
    from cfd_studio.solver.cht_case import outflow_patches, radiating_regions, read_boundary

    radiating = radiating_regions(setup)
    gases = condensing_fluids(setup)
    info = {"lib": library, "gas": {}, "outlets": {}}
    for f in setup.fluids:
        patches = read_boundary(case_dir, f.name)
        outlets = [p for p in outflow_patches(f) if p in patches]
        if outlets:
            info["outlets"][f.name] = outlets
        if f.name not in gases:
            continue
        walls = wall_patches(patches, setup, f.name)
        if not walls:
            raise ValueError(f"{f.name}: Kondensation ist eingeschaltet, aber das Gas grenzt an keinen "
                             "Festkörper (Wandkondensation gibt es nur an Grenzflächen zu Festkörpern)")
        layers = {p: r for p in walls if (r := setup.fouling_between(f.name, p.split("_to_", 1)[1])) > 0}
        info["gas"][f.name] = {**gases[f.name], "patches": walls, "layers": layers,
                               "radiation": f.name in radiating}
    return info


def outer_gas_walls(case_dir: Path, setup, gas: str) -> list[str]:
    """Gaswände ohne Festkörper dahinter (dort wird keine Kondensation gerechnet)."""
    from cfd_studio.solver.cht_case import read_boundary

    return [p for p, t in read_boundary(case_dir, gas).items() if t == "wall" and "_to_" not in p]


def function_objects(setup, info: dict) -> str:
    """Einträge für ``functions`` in ``controlDict`` (Reihenfolge = Ausführungsreihenfolge)."""
    from cfd_studio.solver.cht_case import _fmt

    lib = f'        libs            ("{info["lib"]}");\n'
    out = []
    for name, patches in info["outlets"].items():
        fields = "T H2O" if name in info["gas"] else "T"
        out.append(f"    cfdsBackflow_{name}\n    {{\n        type            cfdsOutletBackflow;\n{lib}"
                   f"        region          {name};\n        patches         ({' '.join(patches)});\n"
                   f"        fields          ({fields});\n    }}\n")
    for name, g in info["gas"].items():
        layers = " ".join(f"{p} {_fmt(r)};" for p, r in g["layers"].items())
        out.append(
            f"    cfds_{name}\n    {{\n        type            cfdsWallCondensation;\n{lib}"
            f"        region          {name};\n        patches         ({' '.join(g['patches'])});\n"
            f"        yIn             {_fmt(g['y_in'])};\n        MDry            {_fmt(g['m_dry'])};\n"
            f"        startIteration  {int(setup.condensation_start)};\n"
            f"        rampIterations  {int(setup.condensation_ramp)};\n"
            f"        Le              {_fmt(LEWIS)};\n        Sc              {_fmt(SC)};\n"
            f"        Sct             {_fmt(SCT)};\n        relaxMax        {_fmt(RELAX_MAX)};\n"
            f"        radiation       {'true' if g['radiation'] else 'false'};\n"
            f"        layerResistance {{ {layers} }}\n    }}\n")
    for s in setup.solids:                # Festkörpertemperaturen für den automatischen Abbruch
        out.append(f"    {s.name}_tminmax\n    {{\n        type            fieldMinMax;\n"
                   f"        libs            (fieldFunctionObjects);\n        region          {s.name};\n"
                   "        writeControl    timeStep;\n        writeInterval   10;\n        log             false;\n"
                   "        location        false;\n        mode            magnitude;\n"
                   "        fields          (T);\n    }\n")
    return "".join(out)


# ------------------------------------------------------------------ Startwerte
def is_openfoam_run(run_dir: Path) -> bool:
    """Ob ein früherer Lauf (oder der Strömungsvorlauf) mit OpenFOAM gerechnet wurde. Läufe des CFD-Studio-Lösers dürfen bei der
    Kondensation in OpenFOAM nicht als Startwerte dienen."""
    from cfd_studio.core.cht_workflow import RESULT_FILE

    if (Path(run_dir) / PRERUN_FILE).is_file():
        return True
    try:
        summary = json.loads((Path(run_dir) / RESULT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return summary.get("solver") == OF_SOLVER


# ------------------------------------------------------------------ Bilanzdatei
def read_balance(case_dir: Path, gas: str) -> dict[str, np.ndarray]:
    """Spalten aus ``postProcessing/<gas>/cfds_<gas>/<Start>/balance.dat`` (nach Iteration geordnet, ein
    fortgesetzter Lauf überschreibt die Iterationen ab seinem Start). Leer, wenn nichts da ist."""
    root = Path(case_dir) / "postProcessing" / gas / f"cfds_{gas}"

    def start(p: Path) -> float:
        try:
            return float(p.parent.name)
        except ValueError:
            return 0.0

    rows: dict[float, list[float]] = {}
    for f in sorted(root.glob("*/balance.dat"), key=start):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split()
            if not parts or line.startswith("#") or len(parts) != len(BALANCE_COLUMNS):
                continue                                  # auch halb geschriebene Zeilen
            try:
                values = [float(x) for x in parts]
            except ValueError:
                continue
            rows[values[0]] = values
    if not rows:
        return {}
    data = np.array([rows[t] for t in sorted(rows)])
    return {name: data[:, k] for k, name in enumerate(BALANCE_COLUMNS)}


def nonfinite(balance: dict) -> str | None:
    for name, values in balance.items():
        if len(values) and not math.isfinite(float(values[-1])):
            return f"{name} in der Kondensationsbilanz ist keine Zahl"
    return None


def convergence(balance: dict, setup, window: int = 0) -> tuple[bool, dict[str, tuple[float, float]]]:
    """(erfüllt, {Größe: (Wert, Grenze)}) über das Auswertefenster; das Fenster muss ganz nach der Rampe
    liegen. Bei praktisch trockener Wand gelten absolute Schwellen."""
    from cfd_studio.solver.goals import analysis_window

    if not balance:
        return False, {}
    time = balance["time"]
    end = float(time[-1])
    w = window or analysis_window(end)
    if end - w < setup.condensation_start + setup.condensation_ramp:
        return False, {}
    sel = time >= end - w
    vapour = float(np.mean(balance["vapour_in"][sel]))
    cond = balance["condensate"][sel]
    dry = abs(float(np.mean(cond))) < 1e-4 * max(vapour, 1e-30)

    def spread(values: np.ndarray, scale: float) -> float:
        return float(np.ptp(values)) / max(abs(scale), 1e-30)

    checks = {
        "Schwankung Kondensatstrom": (spread(cond, vapour if dry else float(np.mean(cond))), 1e-4 if dry else 0.005),
        "Schwankung latente Wärme": (spread(balance["q_latent"][sel],
                                            2.4e6 * vapour if dry else float(np.mean(balance["q_latent"][sel]))),
                                     1e-4 if dry else 0.005),
        "Abweichung |m* − m''|": (float(np.max(np.abs(balance["relax_residual"][sel]))), 0.001),
        "Wasserbilanz": (float(np.max(np.abs(balance["water_error"][sel]))), 0.005),
    }
    energy = float(balance["energy_error"][-1])
    if energy >= 0:                                     # -1: mit Strahlung nicht bestimmbar
        checks["Energiebilanz Gas"] = (energy, 0.01)
    return all(math.isfinite(v) and v < limit for v, limit in checks.values()), checks


def gas_summary(balance: dict, setup) -> dict:
    """Kennwerte eines Gases aus der letzten Zeile der Bilanzdatei (Werte der gerechneten Hälfte)."""
    last = {k: float(v[-1]) for k, v in balance.items()}
    ok, checks = convergence(balance, setup, setup.analysis_window)
    share = last["condensate"] / last["vapour_in"] if last["vapour_in"] > 0 else 0.0
    return {
        "condensate_kg_h": last["condensate"] * 3600.0, "latent_heat": last["q_latent"], "area": last["area"],
        "vapour_inflow_kg_h": last["vapour_in"] * 3600.0, "vapour_outflow_kg_h": last["vapour_out"] * 3600.0,
        "share": share, "limited": share > 0.99, "sensible_heat": last["q_sens"], "suction_heat": last["q_suction"],
        "radiation_heat": last["q_rad"],
        "condensate_enthalpy": last["h_condensate"], "water_balance_error": last["water_error"],
        "mass_balance_error": last["mass_error"], "gas_energy_residual": last["energy_error"],
        "energy_balance_error": last["energy_error"], "relax_residual": last["relax_residual"],
        "wall_temperature_min": last["tw_min"] - 273.15, "wall_temperature_max": last["tw_max"] - 273.15,
        "iterations": int(last["time"]), "converged": bool(ok),
        "criteria": {k: list(v) for k, v in checks.items()},
    }


def heat_to_walls(gas: dict) -> float:
    """Wärme, die das Gas an die Wände abgibt (W): Wandleitung + Saugterm + Verdampfungswärme (+ Strahlung)."""
    return gas["sensible_heat"] + gas["suction_heat"] + gas["latent_heat"] + gas.get("radiation_heat", 0.0)


def system_balance_error(summary: dict, setup, gas: str) -> float | None:
    """Energiebilanz über das ganze Modell: Σ Wärmeströme der Fluide = Wärme über Außenflächen + Quellen."""
    flows = summary.get("wall_heat_flows") or {}
    fluids = summary.get("fluids") or {}
    if any(r not in flows for r in setup.region_names):
        return None
    taken = sum(float(v["heat_flow"]) for v in fluids.values())
    external = sum(q for r in setup.region_names for p, q in flows[r].items() if "_to_" not in p)
    sources = sum(float(v) for v in setup.heat_sources.values())
    scale = abs(float(fluids[gas]["heat_flow"]))
    error = abs(taken - external - sources) / max(scale, 1e-9)
    return error if math.isfinite(error) else None


# ------------------------------------------------------------------ automatischer Abbruch
_LIMITER = re.compile(r"limitTemperature=limitT_(\S+?), Type=(Lower|Upper), LimitedCells=\d+, "
                      r"CellsPercent=([^,\s]+), T(?:min|max)=([^,\s]+), UnlimitedT(?:min|max)=([^,\s]+)")


class TemperatureWatch:
    """Unphysikalische Temperaturen je Region. Fluide aus den Zeilen von ``limitTemperature`` (ein Min/Max
    auf T griffe nicht, weil die Werte gekappt werden), Festkörper aus ``fieldMinMax``."""

    def __init__(self, limits: tuple[float, float], after: int = SETTLE_ITERATIONS, streak: int = 100,
                 percent: float = 0.5, beyond: float = 500.0):
        self.limits, self.after, self.streak, self.percent, self.beyond = limits, after, streak, percent, beyond
        self._count: dict[str, tuple[int, int]] = {}          # Region → (letzte Iteration, Folge)

    def feed(self, line: str, iteration: int) -> str | None:
        m = _LIMITER.search(line)
        if not m or iteration < self.after:
            return None
        region, side = m.group(1), m.group(2)
        try:
            percent, limit, free = float(m.group(3)), float(m.group(4)), float(m.group(5))
        except ValueError:
            return f"{region}: Temperatur ist keine Zahl"
        if not math.isfinite(free):
            return f"{region}: Temperatur ist keine Zahl"
        out = (limit - free) if side == "Lower" else (free - limit)
        if out > self.beyond:
            return f"{region}: Temperatur {free:.0f} K, mehr als {self.beyond:.0f} K außerhalb der Grenzen"
        if percent > self.percent:
            last, n = self._count.get(region, (-2, 0))
            if last != iteration:
                n = n + 1 if last == iteration - 1 else 1
                self._count[region] = (iteration, n)
            if n >= self.streak:
                return (f"{region}: seit {n} Iterationen mehr als {self.percent:g} % der Zellen an der "
                        "Temperaturgrenze")
        return None

    def solid(self, region: str, t_min: float, t_max: float, iteration: int) -> str | None:
        """Festkörper außerhalb der Temperaturgrenzen ± 10 K."""
        if iteration < self.after:
            return None
        lo, hi = self.limits
        if not (math.isfinite(t_min) and math.isfinite(t_max)) or t_min < lo - 10.0 or t_max > hi + 10.0:
            return f"{region}: Temperatur {t_min:.0f} … {t_max:.0f} K außerhalb {lo - 10:.0f} … {hi + 10:.0f} K"
        return None
