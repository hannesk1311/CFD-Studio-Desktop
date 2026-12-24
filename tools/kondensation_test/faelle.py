"""Testfälle für die Wandkondensation in OpenFOAM: Netze und Falldateien bauen und prüfen – OHNE Löser.

T0  trocken: Kanal wie T1 mit 70 °C Außenwand, Modell ein gegen aus (darf nichts ändern)
T1  gekühlter Halbkanal, Abgas 120 °C / 10 m/s, Y = 0,10, Außenwand 30 °C (grobe und feine Wand, dazu trocken)
T2  Gegenstrom Gas | Aluminium | Wasser (zwei Wandauflösungen und eine Variante mit R = 1e-3 m²K/W)

Aufruf (im Repository-Stamm, mit dem Python von CFD Studio):
    python tools/kondensation_test/faelle.py                 # alle Fälle nach tools/kondensation_test/faelle
    python tools/kondensation_test/faelle.py t1w1_nass t2a   # einzelne
Gerechnet wird erst mit ``starten.py`` (braucht ``--freigabe``).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from cfd_studio.solver import condensation  # noqa: E402
from cfd_studio.solver import cht_case as cc  # noqa: E402
from cfd_studio.solver.case_generator import _header  # noqa: E402

# ------------------------------------------------------------------ Randbedingungen
L1, L2 = 0.6, 0.3                  # Kanallänge T0/T1 bzw. T2 (m)
H_GAS, T_ALU, H_WATER = 0.010, 0.002, 0.005      # halbe Gaskanalhöhe, Wanddicke, Wasserhöhe (m)
WIDTH = 0.02                       # Tiefe der Scheibe (m), vorn/hinten Symmetrie
T_GAS, U_GAS, Y_IN, P = 120.0, 10.0, 0.10, 101325.0
T_WATER, U_WATER = 20.0, 0.1
K_ALU = 200.0                      # W/(m·K)
M_DRY, M_H2O = 28.96, 18.015
X_IN = M_DRY * Y_IN / (M_H2O + (M_DRY - M_H2O) * Y_IN)      # Stoffmengenanteil zu Y = 0,10
MOLAR = M_DRY * (1 - X_IN) + M_H2O * X_IN
START, RAMP, ITERATIONS = 1000, 300, 3000


def _case(**kw):
    base = dict(kind="t1", fine=False, wet=True, t_outer=30.0, fouling=0.0)
    return {**base, **kw}


CASES = {
    "t0_aus": _case(kind="t0", wet=False, t_outer=70.0),
    "t0_ein": _case(kind="t0", t_outer=70.0),
    "t1w1_trocken": _case(wet=False),
    "t1w1_nass": _case(),
    "t1w2_trocken": _case(wet=False, fine=True),
    "t1w2_nass": _case(fine=True),
    "t2a": _case(kind="t2"),
    "t2b": _case(kind="t2", fine=True),
    "t2r": _case(kind="t2", fouling=1e-3),
}


def layers(c: dict) -> list[tuple[str, float, float, int, float]]:
    """Blöcke in y-Richtung: (Bereich, y0, y1, Zellen, Verhältnis letzte/erste Zelle)."""
    gas = ("gas", 0.0, H_GAS, 30, 0.0944) if c["fine"] else ("gas", 0.0, H_GAS, 4, 1.0)
    alu = ("alu", H_GAS, H_GAS + T_ALU, 2, 1.0)
    out = [gas, alu]
    if c["kind"] == "t2":                  # Wasserzellen an der Wand (unten) feiner
        y0 = H_GAS + T_ALU
        out.append(("water", y0, y0 + H_WATER, 20, 8.0) if c["fine"] else ("water", y0, y0 + H_WATER, 4, 1.0))
    return out


def nx(c: dict) -> int:
    return 150 if c["kind"] != "t2" else 100


def length(c: dict) -> float:
    return L2 if c["kind"] == "t2" else L1


def cells(c: dict) -> int:
    return nx(c) * sum(n for _r, _a, _b, n, _g in layers(c))


def block_mesh_dict(c: dict) -> str:
    blocks = layers(c)
    ys = [blocks[0][1]] + [b[2] for b in blocks]
    x1, n_y = length(c), len(ys)
    pts = [(x, y, z) for z in (0.0, WIDTH) for y in ys for x in (0.0, x1)]

    def v(i: int, j: int, k: int) -> int:                 # i: x, j: y, k: z
        return k * 2 * n_y + j * 2 + i

    hexes, faces = [], {}

    def add(name: str, kind: str, face: tuple):
        faces.setdefault(name, (kind, []))[1].append(face)

    for j, (region, _y0, _y1, n, grade) in enumerate(blocks):
        p = [v(0, j, 0), v(1, j, 0), v(1, j + 1, 0), v(0, j + 1, 0),
             v(0, j, 1), v(1, j, 1), v(1, j + 1, 1), v(0, j + 1, 1)]
        hexes.append(f"    hex ({' '.join(map(str, p))}) {region} ({nx(c)} {n} 1) simpleGrading (1 {grade:g} 1)")
        x_min, x_max = (p[0], p[4], p[7], p[3]), (p[1], p[2], p[6], p[5])
        if region == "gas":
            add("fluid1__ein", "patch", x_min)
            add("fluid1__aus", "patch", x_max)
        elif region == "water":                            # Gegenstrom: Eintritt bei x = L
            add("fluid2__ein", "patch", x_max)
            add("fluid2__aus", "patch", x_min)
        else:
            add("body1__stirn", "wall", x_min)
            add("body1__stirn", "wall", x_max)
        add("vorn", "symmetryPlane", (p[0], p[3], p[2], p[1]))
        add("hinten", "symmetryPlane", (p[4], p[5], p[6], p[7]))
        if j == 0:
            add("gas_sym", "symmetryPlane", (p[0], p[1], p[5], p[4]))
        if j == len(blocks) - 1:
            top = (p[3], p[7], p[6], p[2])
            add(*(("water_sym", "symmetryPlane") if region == "water" else ("body1__aussen", "wall")), top)
    boundary = "".join(
        f"    {name}\n    {{\n        type {kind};\n        faces ({' '.join('(' + ' '.join(map(str, f)) + ')' for f in fs)});\n    }}\n"
        for name, (kind, fs) in faces.items())
    return (_header("dictionary", "blockMeshDict", "system")
            + "scale 1;\nvertices\n(\n" + "".join(f"    ({x:g} {y:g} {z:g})\n" for x, y, z in pts) + ");\n"
            + "blocks\n(\n" + "\n".join(hexes) + "\n);\nedges ();\nboundary\n(\n" + boundary + ");\n")


def setup_for(c: dict) -> cc.ChtSetup:
    area = H_GAS * WIDTH
    gas = cc.ChtFluidSetup("fluid1", "gas", "gas", "ein", "aus", "volume_flow", U_GAS * area, T_GAS, p_outlet=P,
                           molar_mass=round(MOLAR, 4), inlet_area=area, fuel="custom",
                           water_fraction=round(X_IN, 6), fouling=c["fouling"])
    fluids = [gas]
    if c["kind"] == "t2":
        a_w = H_WATER * WIDTH
        fluids.append(cc.ChtFluidSetup("fluid2", "water", "liquid", "ein", "aus", "volume_flow", U_WATER * a_w,
                                       T_WATER, p_outlet=P, inlet_area=a_w))
    walls = []
    if c["kind"] != "t2":
        walls.append(cc.ChtWallCondition("aussen", ["body1__aussen"], "temperature", temperature=c["t_outer"]))
    return cc.ChtSetup(fluids, [cc.ChtSolidSetup("alu", "aluminium", ["body1"], conductivity=K_ALU)], 0.004,
                       walls=walls, n_processes=1, iterations=ITERATIONS, condensation=c["wet"],
                       condensation_start=START, condensation_ramp=RAMP, solid_temperature_dependent=False)


def _sampling() -> str:
    """Temperatur und Wandwärmestrom auf der Gasseite der Trennwand (für die 1D-Referenz)."""
    return ("    kondProbe\n    {\n        type            surfaces;\n        libs            (sampling);\n"
            "        region          gas;\n        writeControl    writeTime;\n        surfaceFormat   raw;\n"
            "        fields          (T wallHeatFlux);\n        surfaces\n        {\n"
            "            wand { type patch; patches (gas_to_alu); interpolate false; }\n        }\n    }\n")


def control_dict(setup: cc.ChtSetup, info: dict | None) -> str:
    text = cc._control_dict(setup, info).rstrip()
    assert text.endswith("}")
    return text[:-1] + _sampling() + "}\n"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _minimal_system(case: Path, c: dict) -> None:
    sysd = case / "system"
    _write(sysd / "blockMeshDict", block_mesh_dict(c))
    _write(sysd / "controlDict", _header("dictionary", "controlDict", "system")
           + "application blockMesh;\nstartFrom startTime;\nstartTime 0;\nstopAt endTime;\nendTime 1;\ndeltaT 1;\n"
           + "writeControl timeStep;\nwriteInterval 1;\n")
    _write(sysd / "fvSchemes", _header("dictionary", "fvSchemes", "system")
           + "ddtSchemes {}\ngradSchemes {}\ndivSchemes {}\nlaplacianSchemes {}\ninterpolationSchemes {}\n"
           + "snGradSchemes {}\n")
    _write(sysd / "fvSolution", _header("dictionary", "fvSolution", "system") + "solvers {}\n")


def build(name: str, out: Path, runner, say=print) -> dict:
    c = CASES[name]
    case = Path(out) / name
    if case.exists():
        shutil.rmtree(case)
    _minimal_system(case, c)
    runner.run_step(case, ["blockMesh"], "blockMesh")
    runner.run_step(case, ["splitMeshRegions", "-cellZones", "-overwrite"], "splitMeshRegions")
    setup = setup_for(c)
    cc.write_region_cases(case, setup)
    info = None
    if c["wet"]:
        from cfd_studio.solver.foam_lib import ensure_library

        info = condensation.case_info(case, setup, ensure_library(runner, case, None))
    _write(case / "system" / "controlDict", control_dict(setup, info))
    total = 0
    for region in setup.region_names:
        runner.run_step(case, ["checkMesh", "-region", region], f"checkMesh_{region}")
        log = (case / f"log.checkMesh_{region}").read_text(encoding="utf-8", errors="replace")
        if "Mesh OK." not in log:
            raise RuntimeError(f"{name}/{region}: checkMesh meldet Fehler (log.checkMesh_{region})")
        total += int(re.search(r"\bcells:\s+(\d+)", log).group(1))
    text = (case / "constant" / "gas" / "thermophysicalProperties").read_text(encoding="utf-8")
    cp = float(re.search(r"\bCp\s+([\d.eE+-]+)\s*;", text).group(1))
    meta = {**c, "name": name, "cells": total, "length": length(c), "h_gas": H_GAS, "width": WIDTH,
            "t_alu": T_ALU, "h_water": H_WATER, "k_alu": K_ALU, "t_gas": T_GAS, "u_gas": U_GAS, "y_in": Y_IN,
            "p": P, "m_dry": M_DRY, "molar": MOLAR, "cp": cp, "t_water": T_WATER, "u_water": U_WATER,
            "iterations": ITERATIONS, "start": START, "ramp": RAMP, "setup": setup.to_dict()}
    _write(case / "fall.json", json.dumps(meta, indent=1, ensure_ascii=False) + "\n")
    say(f"{name}: {total} Zellen, checkMesh OK ({describe(c)})")
    return meta


def describe(c: dict) -> str:
    """Alle Randbedingungen eines Falls in einer Zeile."""
    wall = "feine Wand (30 Gaszellen)" if c["fine"] else "grobe Wand (4 Gaszellen)"
    text = (f"Gas {T_GAS:g} °C, {U_GAS:g} m/s, Y_H2O = {Y_IN:g}, Austritt {P:g} Pa; L = {length(c) * 1000:g} mm, "
            f"halbe Gaskanalhöhe {H_GAS * 1000:g} mm, Tiefe {WIDTH * 1000:g} mm, Alu {T_ALU * 1000:g} mm "
            f"(λ = {K_ALU:g}); {wall}")
    if c["kind"] == "t2":
        text += (f"; Wasser {H_WATER * 1000:g} mm, {T_WATER:g} °C, {U_WATER:g} m/s im Gegenstrom; "
                 "übrige Flächen Symmetrie bzw. adiabat")
    else:
        text += f"; Außenwand {c['t_outer']:g} °C; Stirnflächen adiabat, sonst Symmetrie"
    text += f"; R = {c['fouling']:g} m²K/W" if c["fouling"] else ""
    text += f"; Kondensation ab Iteration {START} (Rampe {RAMP})" if c["wet"] else "; Kondensation aus"
    return text + f"; {ITERATIONS} Iterationen"


def default_runner():
    from cfd_studio.app.config import create_backend, load_settings
    from cfd_studio.solver.openfoam_manager import CaseRunner

    return CaseRunner(create_backend(load_settings()))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("faelle", nargs="*", help=f"Namen ({', '.join(CASES)}); ohne Angabe alle")
    ap.add_argument("--ziel", type=Path, default=HERE / "faelle")
    a = ap.parse_args()
    if unknown := [n for n in a.faelle if n not in CASES]:
        ap.error(f"unbekannt: {', '.join(unknown)}")
    a.ziel.mkdir(parents=True, exist_ok=True)
    runner = default_runner()
    for name in a.faelle or CASES:
        build(name, a.ziel, runner)


if __name__ == "__main__":
    main()
