"""Wärmetauscher mit Festkörpern (gekoppelte Wärmeübertragung) – Ablauf.

1. Geometrie: :func:`cht_geometry.analyze_assembly` (beim Import, einmalig).
2. Netz: ein gemeinsames Netz aller Bereiche (snappyHexMesh mit
   ``locationsInMesh``), aufgeteilt mit ``splitMeshRegions`` – Grenzflächen
   zwischen Fluid und Festkörper sind dadurch konform.
3. Strömung: je Fluid ein eigener simpleFoam-Fall auf seinem Teilnetz
   (Patches zu ``inlet``/``outlet``/``wall`` zusammengefasst, konstante
   Stoffwerte bei der mittleren Fluidtemperatur).
4. Energie: alle Fluide und Festkörper gekoppelt (:mod:`cht_energy`).
5. Liegt die tatsächliche mittlere Gastemperatur mehr als 15 K neben der
   angenommenen, wird die Gasströmung mit neuen Stoffwerten nachgerechnet
   (höchstens ``max_passes`` Durchläufe).
"""

from __future__ import annotations

import json
import math
import re
import shutil
import time
from dataclasses import asdict, replace
from pathlib import Path
from typing import Callable, Iterable

import numpy as np

from cfd_studio.geometry.cht_geometry import SYMMETRY_PATCH, ChtGeometry
from cfd_studio.physics.materials import Fluid, air, water
from cfd_studio.physics.models import FlowSettings
from cfd_studio.physics.thermal import ThermalSettings
from cfd_studio.solver import case_generator as cg
from cfd_studio.solver import foam_io
from cfd_studio.solver.case_generator import _header
from cfd_studio.solver.patch_split import distribute_heat_flow, face_targets, split_walls
from cfd_studio.solver.cht_case import (
    ChtFluidSetup, ChtSetup, _opening_patch, active_local_meshes, is_external, material_label, write_mesh_case,
)
from cfd_studio.solver.equation_goals import with_equations
from cfd_studio.solver.openfoam_manager import CaseRunner, Cancelled, OpenFOAMError

RESULT_FILE = "cht_ergebnis.json"
EXTERNAL_DIRECTION = "anstroemrichtung.txt"     # externe Strömung: z. B. „x+“
TOL_T_MEAN = 15.0          # K
LineCallback = Callable[[str], None]


def fluid_properties(f: ChtFluidSetup, t_mean: float) -> Fluid:
    """Stoffwerte bei der mittleren Temperatur (Gas: Luft; Flüssigkeit: Wasser bis 100 °C,
    sonst die im Setup angegebenen Werte)."""
    if f.table:                             # Medium mit Temperaturtabelle (Datenbank oder eigenes Medium)
        from cfd_studio.physics import fluid_table as ft

        rho, cp, k, mu = ft.properties(f.table, t_mean)
        if f.kind == "gas":                 # Dichte aus dem idealen Gas beim tatsächlichen Druck
            tk = t_mean + 273.15
            r_spec = 8314.46 / max(f.molar_mass, 1e-3)
            rho = f.p_outlet / (r_spec * tk)
            kappa = cp / max(cp - r_spec, 1.0)
            return Fluid(f"{f.name} ({t_mean:.0f} °C)", rho, mu, "gas", temperature=t_mean, pressure=f.p_outlet,
                         speed_of_sound=(kappa * r_spec * tk) ** 0.5, cp=cp, conductivity=k)
        return Fluid(f"{f.name} ({t_mean:.0f} °C)", rho, mu, "liquid", temperature=t_mean, pressure=f.p_outlet,
                     speed_of_sound=1400.0, cp=cp, conductivity=k)
    if f.kind == "gas" and f.medium:        # Gas aus der Datenbank: konstante Werte, Dichte ideales Gas
        tk = t_mean + 273.15
        r_spec = 8314.46 / max(f.molar_mass, 1e-3)
        rho = f.p_outlet / (r_spec * tk)
        kappa = f.cp / max(f.cp - r_spec, 1.0)
        return Fluid(f"{f.name} ({t_mean:.0f} °C)", rho, f.viscosity, "gas", temperature=t_mean,
                     pressure=f.p_outlet, speed_of_sound=(kappa * r_spec * tk) ** 0.5, cp=f.cp,
                     conductivity=f.conductivity)
    if f.kind == "gas" and f.fuel and f.fuel != "custom":
        # Abgas mit bekannter Zusammensetzung: c_p und Dichte aus CO₂/H₂O/N₂/O₂, Transportwerte wie Luft
        from cfd_studio.physics import flue_cantera
        from cfd_studio.physics.combustion import flue_cp, flue_gas

        g = flue_gas(f.fuel, f.air_ratio, f.p_outlet)
        a = air(min(max(t_mean, -50.0), 400.0), f.p_outlet)
        cp = flue_cp(t_mean, g)
        r_spec = 8314.46 / g.molar_mass
        rho = f.p_outlet / (r_spec * (t_mean + 273.15))
        extra = {}
        if flue_cantera.available():            # λ und μ der Mischung statt „wie Luft“
            _cp, k, mu, _rho = flue_cantera.properties(g, t_mean, f.p_outlet)
            extra = {"conductivity": k, "dynamic_viscosity": mu}
        return replace(a, name=f"{f.name} (Abgas, {t_mean:.0f} °C)", density=rho, cp=cp,
                       speed_of_sound=(cp / max(cp - r_spec, 1.0) * r_spec * (t_mean + 273.15)) ** 0.5, **extra)
    if f.kind == "gas":
        a = air(min(max(t_mean, -50.0), 400.0), f.p_outlet)
        return replace(a, name=f"{f.name} ({t_mean:.0f} °C)")
    if f.medium:                            # Flüssigkeit aus der Datenbank
        return Fluid(f"{f.name} ({t_mean:.0f} °C)", f.density, f.viscosity, "liquid", temperature=t_mean,
                     pressure=f.p_outlet, speed_of_sound=1400.0, cp=f.cp, conductivity=f.conductivity)
    if 0.0 <= t_mean <= 100.0 and f.density > 900:
        w = water(t_mean)
        return replace(w, name=f"{f.name} ({t_mean:.0f} °C)")
    return Fluid(f"{f.name} ({t_mean:.0f} °C)", f.density, f.viscosity, "liquid", temperature=t_mean,
                 pressure=f.p_outlet, speed_of_sound=1400.0, cp=f.cp, conductivity=f.conductivity)


def solid_conductivity(sset, setup) -> tuple[float, object]:
    """λ eines Festkörperbereichs: (Startwert, λ(T)-Funktion oder None). Mit Temperaturtabelle (und eingeschalteter
    Option) liefert die Funktion λ je Zelle; der Startwert gilt bei der mittleren Eintrittstemperatur der Fluide
    (erster Durchlauf, instationäre Rechnung). Ohne Tabelle: fester Wert."""
    tab = sset.thermal_table() if setup.solid_temperature_dependent else None
    if not tab:
        return sset.props()[0], None
    from cfd_studio.physics import solid_table as st

    t_ref = float(np.mean([f.t_inlet for f in setup.fluids])) if setup.fluids else 20.0
    return sset.conductivity_at(t_ref), (lambda t, tab=tab: st.conductivity(tab, t))


def property_function(f: ChtFluidSetup):
    """Stoffwerte(T) → (c_p, λ, μ) als Felder für den Energielöser, oder None (Stoff mit konstanten
    Werten aus der Datenbank). Gas: Luft bzw. Abgas (c_p aus der Zusammensetzung, Transportwerte wie
    Luft; mit Cantera aus der Zusammensetzung), −50 … 1000 °C (ohne Cantera 400 °C); Wasser: 0,5 … 99,5 °C (außerhalb an den Grenzen festgehalten).
    Die Werte werden auf einem Raster berechnet und linear interpoliert (schnell auch für Mio. Zellen)."""
    if f.table:                             # Medium mit Tabelle: c_p, λ, μ direkt aus der Tabelle
        from cfd_studio.physics import fluid_table as ft

        def tab_props(t):
            _rho, cp, k, mu = ft.properties(f.table, t)
            return cp, k, mu
        return tab_props
    if f.medium:
        return None
    if f.kind == "gas":
        lo, hi = -50.0, 400.0
        gas = None
        if f.fuel and f.fuel != "custom":
            from cfd_studio.physics import flue_cantera
            from cfd_studio.physics.combustion import flue_cp_table, flue_gas

            gas = flue_gas(f.fuel, f.air_ratio, f.p_outlet)
            if flue_cantera.available():            # c_p, λ, μ der Mischung bis 1000 °C
                lo, hi = flue_cantera.T_MIN, flue_cantera.T_MAX

                def point(t):
                    c, k, m, _rho = flue_cantera.properties(gas, t, f.p_outlet)
                    return c, k, m
            else:
                def point(t):
                    a = air(t, f.p_outlet)
                    return flue_cp_table(t, gas), a.conductivity, a.dynamic_viscosity
        else:
            def point(t):
                a = air(t, f.p_outlet)
                return a.cp, a.conductivity, a.dynamic_viscosity
    elif f.density > 900:
        lo, hi = 0.5, 99.5

        def point(t):
            w = water(t)
            return w.cp, w.conductivity, w.dynamic_viscosity
    else:
        return None
    grid = np.linspace(lo, hi, 90)
    table = np.array([point(float(t)) for t in grid])

    def props(t):
        t = np.clip(np.asarray(t, dtype=float), lo, hi)
        return tuple(np.interp(t, grid, table[:, j]) for j in range(3))
    return props


def condensation_input(f: ChtFluidSetup, fluid: Fluid) -> dict | None:
    """Wasserdampf eines Gases für die Kondensationsrechnung: Druck, Molmasse des trockenen Gases,
    Dampf-Massenanteil am Eintritt und zuströmender Dampf (kg/s). None ohne Wasserdampf."""
    from cfd_studio.solver.condensation import vapour_composition

    c = vapour_composition(f)
    if c is None:
        return None
    m_flow = f.flow_value if f.flow_kind == "mass_flow" else f.flow_value * fluid.density
    return {**c, "vapour_flow": m_flow * c["y_in"]}


def _periodic_entries(a: str, b: str, kind: str) -> str:
    """createPatch-Einträge für ein periodisches Paar. Beide Seiten verweisen aufeinander;
    die Transformation (Verschiebung) bestimmt OpenFOAM aus der Netzgeometrie (transform translational)."""
    if kind not in ("cyclic", "cyclicAMI"):
        raise ValueError(f"unbekannte Interface-Art: {kind}")
    extra = " matchTolerance 1e-4; transform translational;" if kind == "cyclic" else \
        " matchTolerance 1e-3; transform translational; method faceAreaWeightAMI;"
    return "".join(
        f"    {{ name {n}; patchInfo {{ type {kind}; neighbourPatch {o};{extra} }} constructFrom patches; patches ({n}); }}\n"
        for n, o in ((a, b), (b, a)))


def _merge_patches(sub: Path, inlet: str, outlet: str, runner: CaseRunner, on_line,
                   periodic: tuple[str, str] | None = None, periodic_kind: str = "cyclic") -> None:
    """Patches des Teilnetzes zu inlet/outlet/wall zusammenfassen (createPatch)."""
    sub = Path(sub)
    names = list(read_boundary_dir(sub / "constant" / "polyMesh"))
    sym = [n for n in names if n.endswith("__" + SYMMETRY_PATCH)]
    others = [n for n in names if n not in (inlet, outlet) and n not in sym]
    if periodic:
        a, b = periodic
        others = [n for n in others if n not in periodic]
        entries = _periodic_entries(a, b, periodic_kind)
    else:
        entries = (
            f"    {{ name inlet; patchInfo {{ type patch; }} constructFrom patches; patches ({inlet}); }}\n"
            f"    {{ name outlet; patchInfo {{ type patch; }} constructFrom patches; patches ({outlet}); }}\n")
    entries += (
        f"    {{ name wall; patchInfo {{ type wall; }} constructFrom patches; patches ({' '.join(others)}); }}\n")
    if sym:
        entries += (f"    {{ name {SYMMETRY_PATCH}; patchInfo {{ type symmetry; }} constructFrom patches; "
                    f"patches ({' '.join(sym)}); }}\n")
    (sub / "system").mkdir(parents=True, exist_ok=True)
    (sub / "system" / "createPatchDict").write_text(
        _header("dictionary", "createPatchDict", "system") + f"pointSync false;\n\npatches\n(\n{entries});\n",
        encoding="utf-8", newline="\n")
    (sub / "system" / "controlDict").write_text(_plain_control_dict("createPatch"), encoding="utf-8", newline="\n")
    # neuere OpenFOAM-Versionen lesen fvSchemes/fvSolution auch in Hilfsprogrammen
    (sub / "system" / "fvSchemes").write_text(
        _header("dictionary", "fvSchemes", "system") + "ddtSchemes { default steadyState; }\n"
        "gradSchemes { default Gauss linear; }\ndivSchemes { default none; }\n"
        "laplacianSchemes { default Gauss linear corrected; }\ninterpolationSchemes { default linear; }\n"
        "snGradSchemes { default corrected; }\n", encoding="utf-8", newline="\n")
    (sub / "system" / "fvSolution").write_text(_header("dictionary", "fvSolution", "system") + "\n",
                                               encoding="utf-8", newline="\n")
    runner.run_step(sub, ["createPatch", "-overwrite"], "createPatch", on_line)


def read_boundary_dir(poly: Path) -> dict[str, tuple[str, int]]:
    """Patchnamen → (Typ, Flächenzahl) aus einer boundary-Datei."""
    import re

    text = (Path(poly) / "boundary").read_text(encoding="utf-8", errors="replace")
    out = {}
    for m in re.finditer(r"\n\s*([\w.:-]+)\s*\n\s*\{(.*?)\n\s*\}", text, re.S):
        t = re.search(r"\btype\s+(\w+);", m.group(2))
        nf = re.search(r"\bnFaces\s+(\d+);", m.group(2))
        if t and nf:
            out[m.group(1)] = (t.group(1), int(nf.group(1)))
    return out


def _plain_control_dict(app: str) -> str:
    return (_header("dictionary", "controlDict", "system")
            + f"application {app};\nstartFrom latestTime;\nstartTime 0;\nstopAt endTime;\nendTime 0;\n"
            + "deltaT 1;\nwriteControl timeStep;\nwriteInterval 1;\nwriteFormat ascii;\nwritePrecision 10;\n"
            + "timeFormat general;\nrunTimeModifiable false;\n")


def _par(n_proc: int) -> float:
    return max(int(n_proc or 1), 1) ** 0.8          # Parallelgewinn (nicht ganz linear)


def mesh_step_seconds(step: str, cells: float, n_proc: int = 1) -> float:
    """Geschätzte Dauer eines Vernetzungsschritts (s). Geeicht an snappyHexMesh-Protokollen (1 Kern):
    Doppelrohr 0,12 Mio. Zellen 40 s, Test-WT 0,48/0,92 Mio. 143/245 s, große Baugruppe 7,6 Mio. 7110 s."""
    n = max(float(cells or 0), 1e4)
    if step == "snappyHexMesh":
        refine = 6e-5 * n * (1 + n / 1.5e6)
        snap = 2.1e-4 * n * (1 + n / 7e6)
        return (refine + snap) / _par(n_proc)
    if step == "layers":                            # Grenzschichtzellen: seriell je Fluid
        return 1.2e-4 * n * (1 + n / 7e6)
    if step in ("splitMeshRegions", "checkMesh"):
        return 3.0 + 1e-5 * n
    return 2.0 + 2e-6 * n                           # blockMesh, surfaceFeatureExtract, …


STEP_TEXT = {"surfaceFeatureExtract": "Kanten erkennen", "blockMesh": "Hintergrundnetz",
             "snappyHexMesh": "Netz verfeinern und an die Flächen anpassen (snappyHexMesh)",
             "splitMeshRegions": "Netz in Bereiche teilen", "layers": "Grenzschichtzellen"}


def energy_pass_seconds(cells: float, first: bool = True) -> float:
    """Geschätzte Dauer eines Durchlaufs der Energierechnung (s); gemessen am Test-WT (0,92 Mio.
    Unbekannte: 1. Durchlauf ≈ 30 s, weitere ≈ 15 s, Vorkonditionierer weiterverwendet)."""
    n = max(float(cells or 0), 1e4)
    return 3.3e-5 * n * (1 + n / 2e6) * (1.0 if first else 0.5)


def flow_seconds(cells: float, iterations: int, n_proc: int = 1) -> float:
    """Grobe Dauer der Strömungsrechnung (s): typisch endet sie nach etwa der halben Iterationsgrenze."""
    return 1.2e-6 * max(float(cells or 0), 1e4) * 0.5 * max(int(iterations or 1000), 100) / _par(n_proc)


def _stage(say, f0: float, f1: float, seconds: float, text: str) -> None:
    from cfd_studio.geometry.cht_geometry import stage_message

    say("CFD Studio: " + stage_message(f0, f1, seconds, text) + "\n")


PARALLEL_MESH_MIN_CELLS = 3e5   # darunter lohnt das Zerlegen nicht


def _snappy_parallel(mesh_dir: Path, step: list[str], runner: CaseRunner, on_line, n_processes: int) -> None:
    """snappyHexMesh parallel: Hintergrundnetz zerlegen (scotch), parallel verfeinern und anschmiegen,
    wieder zusammensetzen. Die Zellzonen der Bereiche bleiben erhalten (für splitMeshRegions)."""
    from cfd_studio.solver.case_generator import decompose_par_dict

    (mesh_dir / "system" / "decomposeParDict").write_text(decompose_par_dict(n_processes, "scotch"),
                                                          encoding="utf-8", newline="\n")
    runner.run_step(mesh_dir, ["decomposePar", "-force"], "decomposePar", on_line)
    runner.run_step(mesh_dir, runner.backend.mpirun(n_processes) + [*step, "-parallel"], "snappyHexMesh", on_line)
    runner.run_step(mesh_dir, ["reconstructParMesh", "-constant"], "reconstructParMesh", on_line)
    for d in mesh_dir.glob("processor*"):
        shutil.rmtree(d, ignore_errors=True)


def run_mesh(geo: ChtGeometry, geo_dir: Path, setup: ChtSetup, mesh_dir: Path, runner: CaseRunner,
             on_line: LineCallback | None = None, n_processes: int = 1) -> dict:
    """Gemeinsames Netz aller Bereiche erzeugen; liefert Zellzahlen je Bereich."""
    mesh_dir = Path(mesh_dir)
    if mesh_dir.exists():
        shutil.rmtree(mesh_dir)
    steps = write_mesh_case(mesh_dir, geo, geo_dir, setup)
    (mesh_dir / "system" / "controlDict").write_text(_plain_control_dict("snappyHexMesh"), encoding="utf-8",
                                                    newline="\n")
    say = on_line or (lambda s: None)
    est = estimate_cells_geometry(geo, setup) or 1e5
    names = [st[0] for st in steps] + (["layers"] * len(setup.fluids) if setup.layers > 0 else [])
    parallel = n_processes > 1 and est >= PARALLEL_MESH_MIN_CELLS
    secs = [mesh_step_seconds(nm, est, n_processes if parallel else 1) for nm in names]
    total, done = sum(secs), 0.0
    for step, sec in zip(steps, secs):
        _stage(say, done / total, (done + sec) / total, sec, STEP_TEXT.get(step[0], step[0]))
        if step[0] == "snappyHexMesh" and parallel:
            _snappy_parallel(mesh_dir, step, runner, on_line, n_processes)
        else:
            runner.run_step(mesh_dir, step, step[0], on_line)
        done += sec
    _single_region_mesh(mesh_dir, setup.region_names)
    _keep_face_triangles(Path(geo_dir), mesh_dir)
    layer_stats = {}
    if setup.layers > 0:
        for f, sec in zip(setup.fluids, secs[len(steps):]):
            _stage(say, done / total, (done + sec) / total, sec, f"Grenzschichtzellen {f.name}")
            layer_stats[f.name] = add_layers(mesh_dir, f.name, setup, runner, on_line)
            done += sec
    _stage(say, 0.99, 1.0, 5.0, "Netz prüfen")
    cells = {}
    missing = []
    solid_names = {so.name for so in setup.solids}
    for r in setup.region_names:
        owner = mesh_dir / "constant" / r / "polyMesh" / "owner"
        if not owner.exists():
            if r in solid_names:              # zu dünnes Bauteil: ohne es weiterrechnen statt abbrechen
                missing.append(r)
                bodies = next(so.bodies for so in setup.solids if so.name == r)
                say(f"Warnung: Festkörper {r} ({', '.join(geo.body(b).name for b in bodies)}) hat bei dieser "
                    "Zellgröße keine Zellen bekommen (zu dünn) und wird nicht gerechnet. Abhilfe: Grundzelle "
                    "kleiner, Verfeinerung höher oder dem Bauteil den Werkstoff eines Nachbarteils geben.\n")
                continue
            raise RuntimeError(f"Bereich {r} wurde nicht vernetzt – Netz feiner wählen oder Körper prüfen.")
        head = owner.read_text(encoding="utf-8", errors="replace")[:2000]
        m = re.search(r"nCells:\s*(\d+)", head)
        cells[r] = int(m.group(1)) if m else 0
    for msg in missing_openings(mesh_dir, setup):
        say("Warnung: " + msg + "\n")
    quality = check_regions(mesh_dir, list(cells), runner, on_line)
    try:
        islands = solid_islands(mesh_dir, setup, geo)
    except Exception as exc:  # noqa: BLE001 – Prüfung ist Zusatz
        islands = []
        if on_line:
            on_line(f"CFD Studio: Inselprüfung nicht möglich ({exc}).\n")
    if on_line:
        for isl in islands:
            on_line(f"Warnung: {isl['body'] or isl['region']}: {isl['cells']} Zellen ohne Festkörperverbindung zum Rest "
                    f"von {isl['region']} – Kontakt im Netz verloren (dünner Spalt?)\n")
        tip = island_mesh_suggestion(islands, geo, setup)
        if tip is not None:
            on_line(f"CFD Studio: Vorschlag: lokales Netz „{tip.name}“ (Festkörperzellen und Flächen Stufe "
                    f"{tip.solid_level}) – Netz-Seite → „Vorschlag gegen abgetrennte Bauteile übernehmen“.\n")
    (mesh_dir / "cht_mesh.json").write_text(json.dumps({"cells": cells, "setup": setup.to_dict(),
                                                        "quality": quality, "layers": layer_stats,
                                                        "islands": islands, "missing": missing}, indent=2),
                                            encoding="utf-8", newline="\n")
    return cells


FACE_FILE = "cad_faces.npz"              # Dreiecke je CAD-Fläche (Bedingungen je Fläche)


def _keep_face_triangles(geo_dir: Path, mesh_dir: Path) -> None:
    """Flächendreiecke der Geometrie beim Netz ablegen: der OpenFOAM-Lauf kennt nur den Netzordner."""
    if (geo_dir / FACE_FILE).exists():
        shutil.copy2(geo_dir / FACE_FILE, mesh_dir / FACE_FILE)


def _face_triangles(mesh_dir: Path) -> dict:
    """Dreiecke je CAD-Fläche zu diesem Netz (ältere Netze: aus dem Geometrieordner daneben)."""
    from cfd_studio.geometry import cht_geometry

    load = getattr(cht_geometry, "load_face_triangles", None)
    if load is None:
        return {}
    mesh_dir = Path(mesh_dir)
    return load(mesh_dir) or load(mesh_dir.parent / "geometrie")


def _single_region_mesh(mesh_dir: Path, regions: list[str]) -> None:
    """Mit nur einem Bereich (Fluid ohne Festkörper) teilt splitMeshRegions nichts auf: das Netz an den Platz
    des Bereichs legen, dazu die Einstellungen, ohne die checkMesh je Bereich abbricht."""
    if len(regions) != 1:
        return
    source, target = mesh_dir / "constant" / "polyMesh", mesh_dir / "constant" / regions[0] / "polyMesh"
    if (source / "owner").exists() and not (target / "owner").exists():
        shutil.copytree(source, target, dirs_exist_ok=True)
    for name in ("fvSchemes", "fvSolution"):
        file, copy = mesh_dir / "system" / name, mesh_dir / "system" / regions[0] / name
        if file.is_file() and not copy.exists():
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, copy)


def missing_openings(mesh_dir: Path, setup: ChtSetup) -> list[str]:
    """Meldungen zu Fluiden, deren Teilnetz Ein- oder Auslass nicht (mit Flächen) enthält. Dann erreichen die Zellen
    die Öffnung nicht (zu enge Kanäle für die Zellgröße, Spalt am Deckel) – OpenFOAM bricht später mit „Unable to
    set reference cell for field p“ ab. Leer = alles vorhanden."""
    from cfd_studio.solver.cht_case import _opening_patch

    from cfd_studio.geometry.cht_geometry import safe_name

    mesh_dir = Path(mesh_dir)

    def boundary(path: Path) -> dict:
        try:
            return foam_io.read_boundary(path) if path.exists() else {}
        except OSError:
            return {}

    full = boundary(mesh_dir / "constant" / "polyMesh" / "boundary")         # Gesamtnetz vor dem Aufteilen
    names = getattr(setup, "region_names", None) or [f.name for f in setup.fluids]
    regions = {r: boundary(mesh_dir / "constant" / r / "polyMesh" / "boundary") for r in names}
    out = []
    for f in setup.fluids:
        patches = regions.get(f.name) or {}
        if not (mesh_dir / "constant" / f.name / "polyMesh" / "boundary").exists():
            continue
        others = [o.name for o in getattr(f, "openings", None) or [] if o.name not in (f.inlet, f.outlet)]
        for what, opening in [("Einlass", f.inlet), ("Auslass", f.outlet)] + [("Öffnung", n) for n in others]:
            if not opening:
                continue
            name = _opening_patch(f, opening)
            if patches.get(name, (0, 0))[1] > 0:
                continue
            head = f"{f.name}: {what} „{opening}“ fehlt im Netz (keine Zellen an der Öffnung)."
            tail = "__" + safe_name(opening)
            other_key = [p for p, (_s, n) in patches.items() if p.endswith(tail) and p != name and n > 0]
            elsewhere = [(r, p[name][1]) for r, p in regions.items() if r != f.name and p.get(name, (0, 0))[1] > 0]
            n_full = full.get(name, (0, 0))[1]
            if other_key:
                out.append(f"{head} Die Öffnung heißt im Netz „{other_key[0]}“, das Fluid „{f.name}“ ist aber "
                           f"{f.key} zugeordnet – Zerlegung und Fluid-Einstellungen passen nicht zusammen "
                           "(z. B. nach neuem Zerlegen mit alten Einstellungen). Abhilfe: Seite „Fluide“ prüfen "
                           "(Einlass/Auslass neu wählen) und das Netz neu erzeugen.")
            elif elsewhere:
                r, n = elsewhere[0]
                out.append(f"{head} Die {n} Flächen dieses Deckels liegen im Bereich „{r}“ statt in „{f.name}“: "
                           f"die Zellen hinter der Öffnung wurden {r} zugeordnet. Ursache: ein Spalt oder ein zu "
                           "grob aufgelöster Durchgang verbindet die Bereiche dort. Abhilfe: lokales Netz am "
                           "Bauteil an der Öffnung (Flächen eine Stufe feiner) oder Spalt im CAD schließen.")
            elif full and n_full == 0:
                alt = [p for p, (_s, n) in full.items() if p.endswith(tail) and n > 0]
                out.append(f"{head} Das Netz erreicht den Deckel nicht (Gesamtnetz: 0 Flächen an „{name}“"
                           + (f", aber {full[alt[0]][1]} an „{alt[0]}“" if alt else "") + "): vor der Öffnung ist "
                           "der Kanal für die Zellgröße zu eng oder abgetrennt (dort fehlen Zellen, der Rest kann "
                           "gut aussehen). Abhilfe: lokales Netz für das Bauteil an der Öffnung (Flächen und "
                           "Fluidzellen 1–2 Stufen feiner), Grundzelle kleiner, oder prüfen, ob ein Deckel den "
                           "Weg versperrt.")
            elif full:
                out.append(f"{head} Im Gesamtnetz hat der Deckel {n_full} Flächen, nach dem Aufteilen in "
                           "Bereiche aber keine: die Zellen hinter der Öffnung gehören zu keinem Fluid (abgetrennte "
                           "Tasche ohne Startpunkt, z. B. durch einen engen Spalt vom Kanal getrennt). Abhilfe: "
                           "lokales Netz am Übergang zur Öffnung (Fluidzellen feiner) oder Spalt im CAD schließen.")
            else:
                out.append(f"{head} (Gesamtnetz nicht lesbar – genauere Ursache unbekannt.) Abhilfe: Netz feiner "
                           "(Grundzelle kleiner oder Stufe höher), lokales Netz am Strömungskanal bzw. an der "
                           "Öffnung, oder prüfen, ob ein Deckel den Weg versperrt.")
    return out


def _require_conditions(setup: ChtSetup) -> None:
    """Öffnungslisten auch ohne Oberfläche prüfen (Kommandozeile, Stapel, Studien, KI-Assistent)."""
    from cfd_studio.solver.cht_case import setup_problems

    if any(f.openings is not None for f in setup.fluids):
        for f in setup.fluids:
            f.sync_main()
        problems = setup_problems(setup)
        if problems:
            raise ValueError("Randbedingungen unvollständig: " + "; ".join(problems))


def _apply_region_zones(case_dir: Path, geo: ChtGeometry, setup: ChtSetup, runner: CaseRunner, on_line) -> None:
    """Poröse Medien und Innenlüfter in den Fluidbereichen des OpenFOAM-Falls: Zellzonen mit ``topoSet``
    anlegen, die Quellen an die fvOptions des Bereichs anhängen."""
    from cfd_studio.solver.cht_case import porosity_files
    from cfd_studio.solver.zones import fan_zone

    say = on_line or (lambda s: None)
    porous = porous_zones(geo, setup)
    for f in setup.fluids:
        fans = [fan_zone({**fan, "name": f"luefter_{i}"}, setup.cell_size / 2 ** setup.surface_level)
                for i, fan in enumerate(setup.internal_fans) if fan.get("fluid") == f.name]
        if not porous and not fans:
            continue
        sysd = case_dir / "system" / f.name
        sysd.mkdir(parents=True, exist_ok=True)
        actions = "".join(a for a, _ in fans)
        if porous:
            topo = porosity_files(porous)[0]
            actions += topo[topo.index("actions\n(\n") + len("actions\n(\n"):topo.rindex(");")]
        (sysd / "topoSetDict").write_text(_header("dictionary", "topoSetDict", f"system/{f.name}")
                                          + f"actions\n(\n{actions});\n", encoding="utf-8", newline="\n")
        res = runner.run_step(case_dir, ["topoSet", "-region", f.name], f"topoSet_{f.name}", on_line, check=False)
        text = res.log_path.read_text(encoding="utf-8", errors="replace") if res.log_path.exists() else ""
        if "FOAM FATAL" in text:       # sonst fehlte die Zone, und es würde ohne Widerstand weitergerechnet
            raise RuntimeError(f"Zellzonen für {f.name} nicht angelegt (topoSet), siehe {res.log_path}")

        def size(name: str) -> int:
            m = re.findall(rf"{re.escape(name)}\s+now size\s+(\d+)", text)
            return int(m[-1]) if m else 0

        opts = ""
        poly = case_dir / "constant" / f.name / "polyMesh"
        for _a, option in fans:
            name = option.split("\n", 1)[0]
            if not size(f"{name}_cz") or not size(f"{name}_faces"):
                raise ValueError(f"Innenlüfter in {f.name}: an dieser Stelle liegen keine Zellen quer zur Achse "
                                 "(Position und Querschnitt prüfen)")
            axis = "xyz".index(setup.internal_fans[int(name.rsplit("_", 1)[1])]["axis"])
            option = re.sub(r"(thickness\s+)\S+;", rf"\g<1>{_disc_thickness(poly, name, axis):.10g};", option)
            opts += option
        used = [dict(z) for z in porous if size(z["zone"]) > 0]
        for z in used:                       # tatsächliche Zonendicke (ganze Zellschichten)
            z["thickness"] = _zone_extent(poly, z) or z["thickness"]
        if used:
            t_mean = f.t_mean if f.t_mean is not None else f.t_inlet
            fluid = fluid_properties(f, t_mean)
            body = porosity_files(used, fluid.density, fluid.dynamic_viscosity)[1]
            opts += body[body.index(used[0]["zone"] + "\n{"):]
            say(f"CFD Studio: {f.name}: poröse Zonen {', '.join(z['name'] for z in used)}.\n")
        if opts:
            fvo = case_dir / "constant" / f.name / "fvOptions"
            head = fvo.read_text(encoding="utf-8") if fvo.exists() else _header("dictionary", "fvOptions",
                                                                               f"constant/{f.name}")
            fvo.write_text(head.rstrip("\n") + "\n\n" + opts, encoding="utf-8", newline="\n")


def _require_classic(setup: ChtSetup) -> None:
    """Der CFD-Studio-Löser kennt je Fluid nur Durchfluss-Einlass und statischen Druck am Auslass."""
    names = [f.name for f in setup.fluids if not f.is_classic_pair()]
    if names:
        raise ValueError(f"{', '.join(names)}: diese Randbedingungen rechnet nur der Löser „OpenFOAM“")
    if face_targets(setup):
        raise ValueError("Bedingungen je Fläche rechnet nur der Löser „OpenFOAM“")


def _own_prerun_setup(setup: ChtSetup) -> ChtSetup:
    """Setup für den Vorlauf mit dem CFD-Studio-Löser: was nur OpenFOAM kennt (Flächenbedingungen,
    reibungsfreie, raue und bewegte Wände, Innenlüfter), bleibt für die Startwerte weg."""
    pre = ChtSetup.from_dict({**setup.to_dict(), "solver": "own"})
    for w in pre.walls:
        w.targets = [t for t in w.targets if not t.startswith("face:")]
        w.slip, w.roughness, w.velocity = False, 0.0, None
    pre.internal_fans = []
    pre.fixed_temperatures = {}
    for f in pre.fluids:                 # Anfangswerte überschreibt erst der OpenFOAM-Fall
        f.t_start = f.u_start = None
    return pre


def _require_openings(mesh_dir: Path, setup: ChtSetup) -> None:
    problems = missing_openings(mesh_dir, setup)
    if problems:
        raise RuntimeError("Das Netz ist für die Rechnung nicht brauchbar:\n- " + "\n- ".join(problems))


def meshed_setup(setup: ChtSetup, mesh_dir: Path, say=None) -> ChtSetup:
    """Setup ohne Festkörper, die im Netz keine Zellen bekommen haben (zu dünn)."""
    info = mesh_info(mesh_dir) or {}
    missing = set(info.get("missing") or [])
    missing |= {so.name for so in setup.solids
                if not (Path(mesh_dir) / "constant" / so.name / "polyMesh" / "owner").exists()
                and (Path(mesh_dir) / "constant").exists()}
    if not missing:
        return setup
    if say:
        say(f"CFD Studio: ohne Netz und daher nicht gerechnet: {', '.join(sorted(missing))}\n")
    out = ChtSetup.from_dict(setup.to_dict())
    keep_bodies = {b for so in out.solids if so.name not in missing for b in so.bodies}
    out.solids = [so for so in out.solids if so.name not in missing]
    out.contacts = [c for c in out.contacts if c.body_a in keep_bodies and c.body_b in keep_bodies]
    out.heat_sources = {k: v for k, v in out.heat_sources.items() if k in keep_bodies}
    out.fixed_temperatures = {k: v for k, v in out.fixed_temperatures.items() if k in keep_bodies}
    return out


def parse_layer_log(text: str, n_layers: int) -> dict:
    """Schichtstatistik aus dem snappyHexMesh-Protokoll (Abschlusstabelle nach „Mesh with layers“):
    je Patch Flächen, erreichte mittlere Schichtzahl, Gesamtdicke (m) und Anteil der Solldicke (%);
    dazu die flächenzahlgewichtete Abdeckung (erreichte / gewünschte Schichten)."""
    i = text.rfind("Mesh with layers")
    part = text[i:] if i >= 0 else text
    patches = {}
    for m in re.finditer(r"^\s*([\w.:-]+)\s+(\d+)\s+(\d+)\s+([\d.eE+-]+)\s+([\d.eE+-]+)\s+([\d.eE+-]+)\s*$",
                         part, re.M):
        name, faces, _target, lay, thick, pct = m.groups()
        try:
            patches[name] = {"faces": int(faces), "layers": float(lay), "thickness": float(thick),
                             "percent": float(pct)}
        except ValueError:
            continue
    total = sum(p["faces"] for p in patches.values())
    cover = (sum(p["faces"] * p["layers"] for p in patches.values()) / (total * n_layers)
             if total and n_layers else 0.0)
    # Neuere OpenFOAM-Versionen (v2506) schreiben die Tabelle mit zwei Kopfzeilen und ohne Prozentspalte;
    # dann bleibt „patches“ leer. Ob wirklich Schichten entstanden sind, zeigen die Zellzahlen im Protokoll.
    before = re.search(r"Initial mesh\s*:\s*cells:\s*(\d+)", text)
    after = re.findall(r"Layer mesh\s*:\s*cells:\s*(\d+)", text)
    added = (int(after[-1]) - int(before.group(1))) if before and after else None
    if added is not None and not patches:
        cover = 1.0 if added > 0 else 0.0
    return {"requested": n_layers, "patches": patches, "coverage": min(cover, 1.0), "cells_added": added}


def _spare_patches(setup: ChtSetup, region: str, boundary: dict) -> list[str]:
    """Öffnungsflächen ohne Randbedingung: im Netz noch „patch“, gerechnet als Wand – also mit Grenzschicht.
    Ohne jede Bedingung bleibt offen, was einmal Öffnung wird; dann keine."""
    from cfd_studio.solver.cht_case import _opening_patch

    f = next((x for x in setup.fluids if x.name == region), None)
    if f is None or f.periodic_pair:
        return []
    used = {_opening_patch(f, o.name) for o in f.conditions() if o.name}
    return [n for n, (t, _) in boundary.items() if t == "patch" and n not in used] if used else []


def add_layers(mesh_dir: Path, region: str, setup: ChtSetup, runner: CaseRunner,
               on_line: LineCallback | None = None) -> dict:
    """Grenzschichtzellen an allen Wänden eines Fluid-Teilnetzes (snappyHexMesh nur „addLayers“).

    Das Netz wird dabei von der Wand weggeschoben; die Wandflächen selbst bleiben, die
    Kopplung an die Festkörper ändert sich daher nicht."""
    from cfd_studio.solver.cht_case import layer_mesh_dict

    mesh_dir = Path(mesh_dir)
    src = mesh_dir / "constant" / region / "polyMesh"
    work = mesh_dir / f"schichten_{region}"
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(src, work / "constant" / "polyMesh")
    before = read_boundary_dir(src)
    walls = [n for n, (t, _) in before.items() if t in ("wall", "mappedWall")]
    walls += _spare_patches(setup, region, before)
    if not walls:
        return {"requested": setup.layers, "patches": {}, "coverage": 0.0}
    (work / "system").mkdir(parents=True, exist_ok=True)
    (work / "system" / "snappyHexMeshDict").write_text(
        layer_mesh_dict(walls, setup.layers, setup.layer_expansion, setup.layer_final), encoding="utf-8", newline="\n")
    (work / "system" / "controlDict").write_text(_plain_control_dict("snappyHexMesh"), encoding="utf-8", newline="\n")
    for name in ("fvSchemes", "fvSolution"):
        shutil.copy(mesh_dir / "system" / name, work / "system" / name)
    res = runner.run_step(work, ["snappyHexMesh", "-overwrite"], "snappyHexMesh", on_line)
    log_text = res.log_path.read_text(encoding="utf-8", errors="replace")
    (mesh_dir / f"log.snappyHexMesh.schichten.{region}").write_text(log_text, encoding="utf-8", newline="\n")
    stats = parse_layer_log(log_text, setup.layers)
    after = read_boundary_dir(work / "constant" / "polyMesh")
    # Wandflächen müssen deckungsgleich mit den Festkörpern bleiben (Kopplung über gleiche Flächen)
    stats["changed_patches"] = [n for n in walls if after.get(n, (None, -1))[1] != before[n][1]]
    shutil.rmtree(src)
    shutil.copytree(work / "constant" / "polyMesh", src)
    shutil.rmtree(work, ignore_errors=True)
    if on_line:
        on_line(f"Grenzschichten {region}: {stats['coverage'] * 100:.0f} % der Wandfläche mit {setup.layers} Schichten\n")
        if stats.get("cells_added") == 0:
            on_line(f"Warnung: Für {region} wurden keine Grenzschichtzellen erzeugt (Zellzahl unverändert). "
                    "Abhilfe: gröbere Grundzelle oder weniger Schichten wählen; die Wände sind für Schichten zu "
                    "eng oder zu stark gekrümmt.\n")
        if stats["changed_patches"]:
            on_line(f"Warnung: Wandflächen von {', '.join(stats['changed_patches'])} wurden beim Einfügen der "
                    "Schichten verändert – Kopplung an die Festkörper prüfen\n")
    return stats


ISLAND_MIN_CELLS = 50          # kleinere Bruchstücke sind Vernetzungsrauschen


def _name_bridges(islands: list[dict], bridges: list[dict]) -> list[dict]:
    """Inseln der Netzprüfung um die Angaben der Ankopplung ergänzen (Zuordnung über den Schwerpunkt)."""
    out = []
    for isl in islands:
        b = min(bridges, key=lambda x: np.linalg.norm(np.subtract(x["centroid"], isl["centroid"])), default=None)
        near = b is not None and b["region"] == isl["region"] and np.linalg.norm(
            np.subtract(b["centroid"], isl["centroid"])) < 1e-3
        out.append({**isl, "bridged_faces": b["faces"] if near else 0, "bridged_area": b["area"] if near else 0.0,
                    "bridge_conductance": b.get("conductance", 0.0) if near else 0.0})
    return out


def variable_density_dp(geo: ChtGeometry, f: ChtFluidSetup, res: dict, case: Path, say=None) -> dict | None:
    """Druckverlust eines Gases mit ρ(T) aus dem Temperaturfeld nachkorrigieren (siehe
    :mod:`cfd_studio.postprocessing.variable_density`). Ideales Gas bei konstantem Druck,
    Viskosität wie Luft."""
    from cfd_studio.postprocessing.variable_density import evaluate_case

    try:
        fs = next(x for x in geo.fluids if x.key == f.key)
        a_in = next(o.area for o in fs.openings if o.name == f.inlet)
        a_out = next(o.area for o in fs.openings if o.name == f.outlet)
        t0, r0 = float(res["t_mean_properties"]), float(res["density"])
        dp0 = res.get("pressure_drop_total")
        if not (isinstance(dp0, (int, float)) and math.isfinite(dp0)):
            return None

        def dens(t):
            return r0 * (t0 + 273.15) / (np.asarray(t, dtype=float) + 273.15)
        grid = np.linspace(-50.0, 400.0, 46)
        mu = np.array([air(float(t), f.p_outlet).dynamic_viscosity for t in grid])

        def visc(t):
            return np.interp(np.asarray(t, dtype=float), grid, mu)
        out = evaluate_case(case, t0, dens, visc, float(dp0), float(res["pressure_drop_static"]),
                            float(res["mass_flow"]), a_in, a_out,
                            float(res["inlet_temperature"]), float(res["outlet_temperature"]),
                            turbulent=bool((res.get("flow") or {}).get("turbulent", True)))
    except (StopIteration, KeyError, OSError, ValueError, IndexError, TypeError) as exc:
        if say:
            say(f"CFD Studio: Druckverlust mit ρ(T) nicht berechnet ({exc}).\n")
        return None
    if out is not None:
        if say:
            say(f"CFD Studio: {f.name}: Druckverlust mit ρ(T) statisch {out['pressure_drop_static']:.1f} Pa "
                f"(konstante Dichte {res.get('pressure_drop_static', float('nan')):.1f} Pa).\n")
    return out


def run_particles(sub: Path, f: ChtFluidSetup, fluid: Fluid, geo: ChtGeometry, runner: CaseRunner, say,
                  turbulent: bool, wall_area: float | None = None) -> dict | None:
    """Lagrange-Partikel (Ruß/Staub) im fertigen Strömungsfeld eines Fluids verfolgen und auswerten.
    Liefert die Kennwerte für die Ergebnisdatei oder None (Partikel aus, Fehler: Meldung statt Abbruch)."""
    from cfd_studio.solver import particles as pt

    ps = pt.normalize(f.particles)
    if ps is None:
        return None
    try:
        fs = next(x for x in geo.fluids if x.key == f.key)
        lo, hi = np.array(fs.bounds[:3]), np.array(fs.bounds[3:])
        axis = int(np.argmax(hi - lo))
        q = f.flow_value / fluid.density if f.flow_kind == "mass_flow" else f.flow_value
        boundary = read_boundary_dir(sub / "constant" / "polyMesh")
        if "inlet" not in boundary:
            say(f"CFD Studio: Partikel für {f.name} übersprungen – der Fluidfall hat keinen Einlass (periodisches Gebiet).\n")
            return None
        meta = pt.write_case(sub, f.name, ps, rho=fluid.density, mu=fluid.dynamic_viscosity, q_vol=q, inlet="inlet",
                             length=float(hi[axis] - lo[axis]), turbulent=turbulent, boundary=boundary)
        say(f"CFD Studio: Partikel {f.name}: {len(ps['diameters_um'])} Größenklasse(n), Rechenzeit "
            f"{meta['t_end']:.3g} s (Verweilzeit {meta['t_res']:.3g} s) …\n")
        step = runner.run_step(meta["case"], ["icoUncoupledKinematicParcelFoam"], "partikel", None)
        introduced = pt.last_introduced_mass(step.log_path.read_text(encoding="utf-8", errors="replace")[-20000:])
        res = pt.evaluate(meta["case"], ps, introduced=introduced, axis=axis, bounds=(float(lo[axis]), float(hi[axis])),
                          wall_area=wall_area, q_scale=2.0 if geo.symmetry else 1.0)
        points = pt.save_points(meta["case"], res)
        res.pop("points", None)
        res.update({"points_file": points, "m_dot": meta["m_dot"], "t_res": meta["t_res"],
                    "turbulent_dispersion": bool(turbulent and ps["dispersion"]), "loading": ps["loading"]})
        say(f"CFD Studio: Partikel {f.name}: {100 * res['deposited_fraction']:.2f} % der Masse an der Wand abgeschieden"
            f" ({res['parcels_in_domain']} Pakete noch im Gebiet).\n")
        return res
    except Cancelled:
        raise
    except (OpenFOAMError, ValueError, OSError, StopIteration) as exc:
        say(f"CFD Studio: Partikelrechnung für {f.name} nicht möglich ({exc}).\n")
        return None


def contact_points(geo_dir: Path, geo: ChtGeometry, setup: ChtSetup) -> np.ndarray | None:
    """Dreiecke (n, 3, 3) aller CAD-Kontaktflächen zwischen zwei gerechneten Festkörpern
    (Patches ``bodyA__bodyB`` der Zerlegung)."""
    from cfd_studio.geometry.cht_geometry import read_surface

    bodies = {b for so in setup.solids for b in so.bodies}
    try:
        patches = read_surface(Path(geo_dir) / geo.surface)
    except OSError:
        return None
    tris = [t for name, t in patches.items()
            if len(name.split("__")) == 2 and all(p in bodies for p in name.split("__")) and len(t)]
    return np.concatenate(tris) if tris else None


def island_mesh_suggestion(islands: list[dict], geo: ChtGeometry | None, setup: ChtSetup):
    """Lokales Netz gegen abgetrennte Bauteile: die Inselbauteile innen und an den Flächen zwei Stufen
    feiner als global (im Test verschwanden die Inseln mit feiner vernetzten Kappen bzw. Bauteilstufen).
    None, wenn keine Insel einem Bauteil zugeordnet werden kann."""
    from cfd_studio.solver.cht_case import ChtLocalMesh

    if not islands or geo is None:
        return None
    names = {i["body"] for i in islands if i.get("body")}
    bodies = [b.key for b in geo.bodies if b.name in names]       # gleichnamige Teile (z. B. zwei Kappen) alle
    if not bodies:
        return None
    lv = int(setup.surface_level) + 2
    return ChtLocalMesh(name=f"Kontakt {', '.join(sorted(names))}"[:60], bodies=bodies, solid_level=lv,
                        surface_level=lv)


def solid_islands(mesh_dir: Path, setup: ChtSetup, geo: ChtGeometry | None = None) -> list[dict]:
    """Festkörper-Inseln: Teile eines Festkörperbereichs, die im Netz keine Verbindung zum Rest haben
    (z. B. eine Kappe, deren dünne Kontaktfläche zum Profil auf dem feineren Netz als Spalt aufgelöst
    wird). Sie tauschen Wärme dann nur noch mit dem Fluid aus – meist ein Netzfehler, der die
    Bauteiltemperatur stark verfälscht. Liefert [{region, cells, centroid (m), body}] je Insel."""
    import scipy.sparse as sp
    from scipy.sparse.csgraph import connected_components

    out = []
    for so in setup.solids:
        poly = Path(mesh_dir) / "constant" / so.name / "polyMesh"
        if not (poly / "owner").exists():
            continue
        try:
            mesh = foam_io._read_polymesh(poly)
        except (OSError, ValueError, IndexError):
            continue
        k = len(mesh.neighbour)
        n = int(max(mesh.owner.max(), mesh.neighbour.max() if k else 0) + 1)
        g = sp.coo_matrix((np.ones(k, dtype=np.int8), (mesh.owner[:k], mesh.neighbour)), shape=(n, n))
        nc, lab = connected_components(g, directed=False)
        if nc <= 1:
            continue
        sizes = np.bincount(lab)
        main = int(np.argmax(sizes))
        small = [i for i in range(nc) if i != main and sizes[i] >= ISLAND_MIN_CELLS]
        if not small:
            continue
        fc, fa = foam_io.face_geometry(mesh)
        centres, _vol = foam_io.cell_geometry(mesh, (fc, fa))
        for i in sorted(small, key=lambda j: -sizes[j]):
            c = centres[lab == i].mean(axis=0)
            body = None
            if geo is not None:
                inside = [b for b in geo.bodies if b.key in so.bodies
                          and all(b.bounds[j] - 1e-4 <= c[j] <= b.bounds[j + 3] + 1e-4 for j in range(3))]
                if inside:
                    body = min(inside, key=lambda b: b.volume).name
            out.append({"region": so.name, "cells": int(sizes[i]), "centroid": [float(x) for x in c], "body": body})
    return out


QUALITY_FIELDS = {"nonOrthoAngle": "Nichtorthogonalität [°]", "cellAspectRatio": "Seitenverhältnis [–]"}


def read_cell_field(path: Path) -> "np.ndarray | None":
    """Zellfeld einer OpenFOAM-Datei (ASCII, ``nonuniform List<scalar>`` oder ``uniform``); None, wenn nicht lesbar."""
    import re

    import numpy as np

    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    head = re.search(r"internalField\s+nonuniform\s+List<scalar>\s*(\d+)\s*\(", text)
    if not head:
        return None
    n = int(head.group(1))
    body = text[head.end():text.index(")", head.end())]
    arr = np.array(body.split(), dtype=float)
    return arr if len(arr) == n else None


def quality_verdict(quality: dict | None) -> tuple[str, list[str]]:
    """Gesamturteil über die Netzqualität: ("gut" | "brauchbar" | "schlecht" | "ungeprüft", Textzeilen).

    Grenzen wie in der Netzbewertung (Nichtorthogonalität ≥ 65° Warnung, ≥ 80° Fehler; Schiefe ≥ 4 Warnung,
    ≥ 8 Fehler); echte Netzfehler (negative Volumen, offene Zellen …) sind immer „schlecht“."""
    from cfd_studio.meshing.mesh_quality import NON_ORTHO_ERROR, NON_ORTHO_WARN, SKEW_ERROR, SKEW_WARN

    if not quality:
        return "ungeprüft", ["Netzqualität noch nicht geprüft."]
    level, lines = 0, []
    for name, q in quality.items():
        if not q or "error" in q:
            lines.append(f"{name}: nicht prüfbar")
            continue
        no, sk = float(q.get("max_non_ortho", 0)), float(q.get("max_skewness", 0))
        if not q.get("ok") or no >= NON_ORTHO_ERROR or sk >= SKEW_ERROR:
            level = 2
            why = "; ".join(q.get("problems") or []) or f"Nichtorthogonalität {no:.0f}°, Schiefe {sk:.1f}"
            lines.append(f"{name}: SCHLECHT – {why}")
        elif no >= NON_ORTHO_WARN or sk >= SKEW_WARN:
            level = max(level, 1)
            lines.append(f"{name}: brauchbar – Nichtorthogonalität {no:.0f}°, Schiefe {sk:.1f} (hoch; Konvergenz kann leiden)")
    word = ("gut", "brauchbar", "schlecht")[level]
    if not lines:
        lines = ["alle Bereiche ohne Auffälligkeit"]
    return word, lines


def check_regions(mesh_dir: Path, regions: list[str], runner: CaseRunner,
                  on_line: LineCallback | None = None) -> dict:
    """checkMesh je Bereich; liefert {Bereich: Kennwerte} (Zellen, Nichtorthogonalität, Schiefe, Status)."""
    from cfd_studio.meshing.mesh_quality import SKEW_ERROR, hard_failures, parse_check_mesh

    out = {}
    for r in regions:
        try:
            res = runner.run_step(mesh_dir, ["checkMesh", "-region", r, "-constant", "-writeFields",
                                           "(" + " ".join(QUALITY_FIELDS) + ")"], f"checkMesh.{r}", on_line,
                                  check=False)
            q = parse_check_mesh(res.log_path.read_text(encoding="utf-8", errors="replace"))
        except Exception as exc:  # noqa: BLE001 – Prüfung ist Zusatzinformation
            out[r] = {"error": str(exc)}
            continue
        problems = hard_failures(q)
        out[r] = {"cells": q.cells, "hexahedra": q.hexahedra, "polyhedra": q.polyhedra,
                  "max_non_ortho": q.max_non_ortho, "avg_non_ortho": q.avg_non_ortho,
                  "max_skewness": q.max_skewness, "max_aspect_ratio": q.max_aspect_ratio,
                  "ok": q.mesh_ok and q.max_skewness < SKEW_ERROR, "problems": problems[:3]}
    return out


LAYER_CELL_FACTOR = 1.25      # Grenzschichtzellen: grob +25 % Zellen (Fluide)


CELL_BAND = 4.0              # Dicke der Verfeinerungszone je Stufe in Zellgrößen (snappy, nCellsBetweenLevels 3)
CELL_CALIBRATION = 0.885     # Eichung an 7 Netzen (Doppelrohr, Test-WT, große Baugruppe …): Streuung ±15 %
CELL_UNCERTAINTY = 0.2       # angezeigter Bereich ±20 %
LOCAL_BAND_FILL = 0.7        # Anteil des Bands, der die Stufe erreicht (geeicht an einer großen Baugruppe)


def estimate_cells_geometry(geo: ChtGeometry, setup: ChtSetup) -> int | None:
    """Zellzahl vor dem Vernetzen aus der Geometrie geschätzt (ohne vorhandenes Netz).

    snappyHexMesh verfeinert an jeder Fläche stufenweise: Stufe l hat Zellen der Größe h/2^l in einer
    Zone von etwa ``CELL_BAND`` Zellgrößen um die Fläche (begrenzt durch das Volumen). Volumen V aller
    gerechneten Bereiche, Flächen A aus der Zerlegung (Fluid-Festkörper-Grenzen ggf. mit eigener Stufe),
    Streckung längs teilt die Zellzahl. Geeicht an echten Netzen (Faktor ``CELL_CALIBRATION``)."""
    h = float(setup.cell_size or 0.0)
    if h <= 0 or geo is None:
        return None
    vol = sum(f.volume for f in geo.fluids if setup.zone_of(f.key)) + \
        sum(b.volume for b in geo.bodies if setup.zone_of(b.key))
    if vol <= 0:
        return None
    level, fl = int(setup.surface_level), int(setup.fluid_level or setup.surface_level)
    groups: dict[int, float] = {}
    for name, area in (geo.patches or {}).items():
        lv = fl if "fluid" in name else level
        parts = name.split("__")
        local = [int(setup.body_levels[p]) for p in parts if p in (setup.body_levels or {})]
        local += [int(m.surface_level) for m in active_local_meshes(setup)
                  if m.surface_level and any(p in m.bodies for p in parts)]
        lv = max([lv] + local)
        groups[lv] = groups.get(lv, 0.0) + float(area)
    top = max([level, fl] + list(groups))
    sizes = [h / 2 ** k for k in range(top + 1)]

    def refined(l: int) -> float:          # Volumen mit Stufe ≥ l
        if l == 0:
            return vol
        if l > top:
            return 0.0
        return min(vol, sum(CELL_BAND * a * sum(sizes[k] for k in range(l, lv + 1))
                            for lv, a in groups.items() if lv >= l))
    stretch = max(float(setup.axial_stretch or 1.0), 1.0)
    n = sum((refined(l) - refined(l + 1)) / (sizes[l] ** 3 * stretch) for l in range(top + 1))
    # lokale Netze: Festkörperzellen (Volumen der Bauteile), Fluidzellen um die Bauteile, Quader
    for m in active_local_meshes(setup):
        bvol = sum(b.volume for b in geo.bodies if b.key in m.bodies)
        barea = sum(a for nm, a in (geo.patches or {}).items() if any(p in m.bodies for p in nm.split("__")))
        if m.solid_level and barea:            # Band um die Bauteilflächen (eine Grundzelle beidseitig)
            band = min(2.0 * barea * h, vol)
            n += band * (8 ** int(m.solid_level) - 1) / (h ** 3 * stretch) * LOCAL_BAND_FILL
        if m.fluid_level and barea:
            d = float(m.fluid_distance) if m.fluid_distance > 0 else h
            n += min(barea * d, vol) * (8 ** int(m.fluid_level) - 1) / (h ** 3 * stretch)
        if m.box and len(m.box) == 6:
            lv_box = max(int(m.fluid_level), int(m.solid_level), int(m.surface_level))
            bv = float(np.prod(np.clip(np.subtract(m.box[3:], m.box[:3]), 0, None)))
            # nur der Teil des Quaders, der im Modell liegt (Füllgrad wie im Hüllquader des Modells):
            # sonst z. B. 3,0 statt 0,78 Mio. Zellen geschätzt
            gb = getattr(geo, "bounds", None)
            hull = float(np.prod(np.clip(np.subtract(gb[3:], gb[:3]), 0, None))) if gb is not None else 0.0
            fill = min(1.0, vol / hull) if hull > 0 else 1.0
            n += min(bv * fill, vol) * (8 ** lv_box - 1) / (h ** 3 * stretch)
    n *= CELL_CALIBRATION
    if setup.layers:
        n *= LAYER_CELL_FACTOR
    return int(n)


def estimate_cells(mesh_dir: Path, setup: ChtSetup) -> int | None:
    """Zellzahl eines neuen Netzes aus dem vorhandenen hochgerechnet: Volumenzellen ∝ (h_alt/h_neu)³,
    je Verfeinerungsstufe an Flächen ≈ ×4 an den Oberflächen (grob ×2 insgesamt), Grenzschichten +25 %.
    None ohne vorhandenes Netz."""
    info = mesh_info(mesh_dir)
    if not info or not info.get("cells"):
        return None
    old = ChtSetup.from_dict(info["setup"]) if info.get("setup") else None
    if old is None or not old.cell_size or not setup.cell_size:
        return None
    n = float(sum(info["cells"].values()))
    n *= (old.cell_size / setup.cell_size) ** 3
    n *= 2.0 ** (setup.surface_level - old.surface_level)
    n *= max(old.axial_stretch, 1.0) / max(setup.axial_stretch, 1.0)
    if setup.layers and not old.layers:
        n *= LAYER_CELL_FACTOR
    elif old.layers and not setup.layers:
        n /= LAYER_CELL_FACTOR
    return int(n)


def mesh_info(mesh_dir: Path) -> dict | None:
    """Inhalt von cht_mesh.json (Zellen, Netzqualität je Bereich)."""
    try:
        return json.loads((Path(mesh_dir) / "cht_mesh.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _robust_files(sub: Path, setup) -> None:
    """Stabilere Einstellungen: Druckrelaxation 0,3 und Konvektion 1. Ordnung (upwind)."""
    (sub / "system" / "fvSolution").write_text(cg.fv_solution(setup, robust=True), encoding="utf-8", newline="\n")
    schemes = cg.fv_schemes(setup).replace("bounded Gauss linearUpwind grad(U)", "bounded Gauss upwind")
    (sub / "system" / "fvSchemes").write_text(schemes, encoding="utf-8", newline="\n")


def criteria_key(setup: ChtSetup) -> list:
    """Geänderte Abbruchkriterien („Berechnungsoptionen“): Strömungen früherer Läufe passen dann nicht mehr.
    Beim Standard leer, damit ältere Läufe wiederverwendbar bleiben."""
    if setup.stop_on_goals and not setup.analysis_window:
        return []
    return [["abbruch", setup.stop_on_goals, setup.analysis_window]]


def _goal_checker(sub: Path, f: ChtFluidSetup, geo: ChtGeometry, density: float, goals: list, on_line,
                  min_iterations: int = 100, window: int = 0):
    """Prüffunktion für run_case: Text, sobald alle Konvergenz-Zielgrößen dieses Fluids stabil sind.
    ``min_iterations``: frühestens danach (bei übertragenen Startwerten höher)."""
    from cfd_studio.solver import goals as gl

    mine = [g for g in goals if g.fluid == f.name and g.iterative]
    if not any(g.convergence for g in mine):
        return None
    fs = next(x for x in geo.fluids if x.key == f.key)
    a_in = next(o.area for o in fs.openings if o.name == f.inlet)
    a_out = next(o.area for o in fs.openings if o.name == f.outlet)

    def check(iteration: int) -> str | None:
        ok, state = gl.evaluate(mine, gl.histories(sub, density, a_in, a_out), min_iterations=min_iterations,
                                window=window)
        if ok:
            parts = ", ".join(
                f"{n} {s['mean']:.4g} (Mittelwert stabil, Schwankung ±{(s['variation'] or 0) / 2 * 100:.2f} %)"
                if s.get("criterion") == "Mittelwert" else
                f"{n} {s['value']:.4g} (±{(s['variation'] or 0) / 2 * 100:.2f} %)" for n, s in state.items())
            return f"Zielgrößen {f.name} konvergiert nach {iteration} Iterationen: {parts} – Rechnung wird beendet."
        return None
    return check


def porous_zones(geo: ChtGeometry, setup: ChtSetup) -> list[dict]:
    """Porositätszonen aus den porösen Teilen der Zerlegung und den Öffnungsverhältnissen im Setup.

    Die dünne Richtung des Hüllquaders wird auf mindestens 2,5 Grundzellen verbreitert, damit das
    Netz die Zone sicher enthält; der Beiwert f = ζ/t wird mit der verbreiterten Dicke gebildet,
    der gesamte Druckverlust ζ·½ρv² bleibt gleich."""
    from cfd_studio.geometry.cht_geometry import safe_name
    from cfd_studio.solver.cht_case import perforated_plate_zeta

    out = []
    for part in getattr(geo, "porous", []) or []:
        phi = setup.porous.get(part["name"])
        media = setup.porous_media.get(part["name"])
        coefficients = "d" in (media or {}) or "f" in (media or {})
        if phi is None and not (media or {}).get("curve") and not coefficients:
            continue
        b = np.array(part["bounds"], dtype=float)
        lo, hi = b[:3].copy(), b[3:].copy()
        thin = int(np.argmin(hi - lo))
        direction = (media or {}).get("direction")
        ax = "xyz".index(direction) if direction else thin     # Dicke in Durchströmrichtung
        t_min = 2.5 * setup.cell_size
        own = {"part_thickness": float(hi[ax] - lo[ax])} if coefficients else {}      # Dicke vor dem Verbreitern
        for i in {thin, ax}:
            if hi[i] - lo[i] < t_min:
                mid = 0.5 * (lo[i] + hi[i])
                lo[i], hi[i] = mid - t_min / 2, mid + t_min / 2
        out.append({"zone": "poroes_" + safe_name(part["name"]).lower()[:30], "name": part["name"],
                    "bounds": (*lo, *hi), "thickness": float(hi[ax] - lo[ax]), "open_ratio": phi,
                    "zeta": perforated_plate_zeta(phi) if phi is not None else 0.0,
                    **{k: v for k, v in (media or {}).items()
                       if k in ("curve", "direction") and v or k in ("d", "f")}, **own})
    return out


def _apply_porosity(sub: Path, zones: list[dict], runner: CaseRunner, on_line, rho: float = 1.2,
                    mu: float = 1.8e-5) -> dict:
    """Zellzonen im Fluidnetz anlegen und fvOptions schreiben; liefert {Zone: Zellen} (nur nicht leere)."""
    from cfd_studio.solver.cht_case import porosity_files

    if not zones:
        return {}
    topo, _ = porosity_files(zones)
    (sub / "system" / "topoSetDict").write_text(topo, encoding="utf-8", newline="\n")
    res = runner.run_step(sub, ["topoSet"], "topoSet", on_line, check=False)
    text = res.log_path.read_text(encoding="utf-8", errors="replace") if res.log_path.exists() else ""
    cells = {}
    for z in zones:
        m = re.findall(rf"{re.escape(z['zone'])}\s+now size\s+(\d+)", text)
        cells[z["zone"]] = int(m[-1]) if m else 0
    used = [dict(z) for z in zones if cells[z["zone"]] > 0]
    for z in used:                       # tatsächliche Zonendicke aus den gewählten Zellen (ganze Zellschichten)
        t_eff = _zone_thickness(sub, z)
        if t_eff:
            z["thickness_box"], z["thickness"] = z["thickness"], t_eff
    fvo = sub / "constant" / "fvOptions"
    if used:
        fvo.write_text(porosity_files(used, rho, mu)[1], encoding="utf-8", newline="\n")
    elif fvo.exists():
        fvo.unlink()
    for z in used:                       # Dicke für die Ergebnisanzeige merken
        for orig in zones:
            if orig["zone"] == z["zone"]:
                orig["thickness"] = z["thickness"]
    return {z: n for z, n in cells.items() if n > 0}


def _zone_ids(poly: Path, kind: str, zone: str) -> np.ndarray | None:
    """Nummern einer Zone aus ``cellZones`` bzw. ``faceZones`` eines polyMesh-Ordners."""
    text = (poly / kind).read_text(encoding="utf-8", errors="replace")
    m = re.search(rf"\b{re.escape(zone)}\s*\{{.*?List<label>\s*(\d+)\s*\(", text, re.S)
    if m is None:
        return None
    return np.array(text[m.end():text.index(")", m.end())].split(), dtype=int)[: int(m.group(1))]


def _zone_axis(zone: dict) -> int:
    """Achse, über die die Dicke einer Zone zählt: die Durchströmrichtung, sonst die dünnste."""
    if zone.get("direction"):
        return "xyz".index(zone["direction"])
    b = np.array(zone["bounds"], dtype=float)
    return int(np.argmin(b[3:] - b[:3]))


def _zone_thickness(sub: Path, zone: dict) -> float | None:
    """Dicke einer Zellzone quer zum Blech: Spannweite der Zellmittelpunkte + mittlere Zellgröße."""
    poly = sub / "constant" / "polyMesh"
    try:
        ids = _zone_ids(poly, "cellZones", zone["zone"])
        if ids is None or not len(ids):
            return None
        centres, volumes = foam_io.cell_geometry(foam_io._read_polymesh(poly))
    except (OSError, ValueError, IndexError):
        return None
    ax = _zone_axis(zone)
    c = centres[ids, ax]
    h = float(np.mean(volumes[ids]) ** (1.0 / 3.0))
    return float(c.max() - c.min()) + h


def _zone_extent(poly: Path, zone: dict) -> float | None:
    """Ausdehnung der Zellen einer Zone quer zum Medium (Eckpunkte, nicht Mittelpunkte)."""
    mesh = foam_io._read_polymesh(poly)
    ids = _zone_ids(poly, "cellZones", zone["zone"])
    if ids is None or not len(ids):
        return None
    inside = np.zeros(mesh.n_cells, bool)
    inside[ids] = True
    own = np.flatnonzero(inside[mesh.owner])
    nb = np.flatnonzero(inside[mesh.neighbour])
    points = np.unique(np.concatenate([np.asarray(mesh.faces[int(i)]) for i in np.union1d(own, nb)]))
    x = mesh.points[points, _zone_axis(zone)]
    return float(x.max() - x.min())


def _disc_thickness(poly: Path, name: str, axis: int) -> float:
    """Mittlere Dicke der Lüfterscheibe: Zellvolumen je Anströmfläche. ``fanMomentumSource`` verteilt Δp/Dicke
    auf die Zellen, die Dicke muss also zu den wirklich ausgewählten Zellen passen."""
    mesh = foam_io._read_polymesh(poly)
    _centres, volumes = foam_io.cell_geometry(mesh)
    _fc, areas = foam_io.face_geometry(mesh)
    cells, faces = _zone_ids(poly, "cellZones", f"{name}_cz"), _zone_ids(poly, "faceZones", f"{name}_fz")
    return float(volumes[cells].sum() / np.abs(areas[faces, axis]).sum())


MAP_FLUID_FIELDS = ["U", "p", "k", "omega", "epsilon", "nut", "T"]
MAP_MIN_ITERATIONS = 200      # mit übertragenen Startwerten: keine „Konvergenz“, bevor die Strömung sich einstellt


def run_diverged(case_dir: Path) -> bool:
    """Ist die Rechnung in diesem Laufordner divergiert (OpenFOAM: ganze Rechnung, sonst eine der Strömungen)?"""
    try:
        summary = json.loads((Path(case_dir) / RESULT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):                       # kein Ergebnis, z. B. abgebrochen
        return False
    return bool(summary.get("diverged")) or any((f or {}).get("status") == "diverged"
                                                for f in (summary.get("fluids") or {}).values())


def mapping_source(runs_dir: Path, runs: list[str], setup: ChtSetup, exclude: Path | None = None) -> Path | None:
    """Letzter stationärer Lauf (CFD Studio oder OpenFOAM mit Bereichsfällen), dessen Bereiche als
    Startwerte dienen können: alle Fluide des Setups mit Netz und Strömungsfeld. Störfälle, divergierte und
    unvollständige Läufe werden übersprungen."""
    for name in reversed(list(runs)):
        d = Path(runs_dir) / name
        if exclude is not None and d.resolve() == Path(exclude).resolve():
            continue
        if not (d / RESULT_FILE).exists() or (d / "stoerfall.txt").exists():
            continue
        ok = True
        for f in setup.fluids:
            sub = d / f.name
            if not (sub / "constant" / "polyMesh" / "owner").exists() or \
                    not any((t / "U").exists() for _, t in foam_io.time_directories(sub) if _ > 0):
                ok = False
                break
        if ok and not run_diverged(d):
            return d
    return None


def _source_fields(src_case: Path, target_poly: Path, fields: list[str], work: Path, runner: CaseRunner,
                   on_line) -> tuple[dict, str]:
    """Zellwerte eines Quellbereichs für das Zielnetz: gleiches Netz → direkt gelesen, sonst
    OpenFOAM ``mapFields``. Liefert (Felder, Art „gleiches Netz“/„mapFields“)."""
    from cfd_studio.solver.field_map import latest_field_time, map_fields, n_cells, same_mesh

    src_poly = Path(src_case) / "constant" / "polyMesh"
    if same_mesh(src_poly, target_poly):
        tdir = latest_field_time(src_case, fields)
        n = n_cells(target_poly)
        out = {}
        for f in fields:
            if tdir is not None and (tdir / f).exists():
                v = np.asarray(foam_io.read_field(tdir / f).internal, dtype=float)
                if v.ndim >= 1 and len(v) == n:
                    out[f] = v
        return out, "gleiches Netz"
    try:
        say = on_line or (lambda s: None)
        return map_fields(runner, src_case, target_poly, fields, work,
                          lambda m: say(f"CFD Studio: {Path(src_case).name}: {m}")), "mapFields"
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _init_flow_case(sub: Path, src_case: Path, runner: CaseRunner, on_line) -> bool:
    """Startfelder eines simpleFoam-Falls (``sub/0``) aus einem früheren Lauf, auch auf anderem Netz.
    Nur die Zellwerte werden ersetzt, Randbedingungen bleiben. False bei Fehler (Startwerte bleiben)."""
    from cfd_studio.solver.field_map import replace_internal

    say = on_line or (lambda s: None)
    names = [f for f in MAP_FLUID_FIELDS if f != "T" and (sub / "0" / f).exists()]
    try:
        vals, how = _source_fields(src_case, sub / "constant" / "polyMesh", names, sub / "startwerte", runner, on_line)
    except Exception as exc:  # noqa: BLE001 – dann gleichförmige Startwerte
        say(f"CFD Studio: Startwerte für {sub.name} nicht übertragen ({exc}) – Rechnung startet aus der Ruhe.\n")
        return False
    done = [n for n, v in vals.items() if replace_internal(sub / "0" / n, np.maximum(v, 1e-12) if n in ("k", "omega", "epsilon") else v)]
    if not done or "U" not in done:
        say(f"CFD Studio: Startwerte für {sub.name} nicht übertragen – Rechnung startet aus der Ruhe.\n")
        return False
    say(f"CFD Studio: Startwerte {sub.name} aus {Path(src_case).parent.name} ({how}: {', '.join(done)}).\n")
    return True


def _flow_case(sub: Path, f: ChtFluidSetup, fluid: Fluid, geo: ChtGeometry, runner: CaseRunner,
               on_line, n_processes: int, robust: bool = False, goals: list | None = None,
               porous: list | None = None, init_from: Path | None = None, stop_on_goals: bool = True,
               window: int = 0):
    """simpleFoam-Fall eines Fluids schreiben und rechnen; liefert (Setup, Log, Öffnungen).
    ``robust``: stabilere Einstellungen (nach einer divergierten Rechnung).
    ``init_from``: Fluidfall eines früheren Laufs (auch anderes Netz) als Startwerte."""
    from cfd_studio.postprocessing.case_results import evaluate_case

    fs = next(x for x in geo.fluids if x.key == f.key)
    op_in = next(o for o in fs.openings if o.name == f.inlet)
    op_out = next(o for o in fs.openings if o.name == f.outlet)
    full = 2.0 if geo.symmetry else 1.0          # Halbmodell: Öffnung ist halbiert, Durchmesser nicht
    d_in = math.sqrt(4 * op_in.area * full / math.pi)
    lo, hi = np.array(fs.bounds[:3]), np.array(fs.bounds[3:])
    if f.flow_kind == "mass_flow":
        flow = FlowSettings(fluid=fluid, inlet_kind="mass_flow", inlet_value=f.flow_value)
        q_in = f.flow_value / fluid.density
    else:
        flow = FlowSettings(fluid=fluid, inlet_kind="flow_rate", inlet_value=f.flow_value)
        q_in = f.flow_value
    setup = flow.to_setup(d_in, op_in.area, float(np.max(hi - lo)))
    dialect = runner.backend.dialect
    for d in ("0", "system", "constant"):
        (sub / d).mkdir(parents=True, exist_ok=True)
    from cfd_studio.solver.goals import add_to_control_dict

    turbulent = setup.resolved_turbulence.value != "laminar"
    (sub / "system" / "controlDict").write_text(add_to_control_dict(cg.control_dict(setup, dialect), turbulent),
                                                encoding="utf-8", newline="\n")
    (sub / "system" / "fvSchemes").write_text(cg.fv_schemes(setup), encoding="utf-8", newline="\n")
    (sub / "system" / "fvSolution").write_text(cg.fv_solution(setup), encoding="utf-8", newline="\n")
    if robust:
        _robust_files(sub, setup)
    for name, text in (cg.transport_file(setup, dialect), cg.turbulence_file(setup, dialect)):
        (sub / "constant" / name).write_text(text, encoding="utf-8", newline="\n")
    for old in (sub / "0").iterdir():
        if old.is_file():
            old.unlink()
    has_sym = SYMMETRY_PATCH in read_boundary_dir(sub / "constant" / "polyMesh")
    for name, text in cg.field_files(setup, axial=False, inlet_flow_rate=q_in).items():
        if has_sym:      # Symmetrieebene des Halbmodells
            i = text.rindex("}")
            text = text[:i] + f"    {SYMMETRY_PATCH}\n    {{\n        type            symmetry;\n    }}\n" + text[i:]
        (sub / "0" / name).write_text(text, encoding="utf-8", newline="\n")
    (sub / cg.SETUP_FILE).write_text(json.dumps({
        "generator": "CFD Studio", "generator_version": cg.GENERATOR_VERSION, "dialect": dialect.value,
        "case_type": "cht_fluid", "region": f.name, "setup": setup.to_dict(),
    }, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    (sub / "case.foam").touch()
    axis = "xyz"[int(np.argmax(hi - lo))]
    # gestreckte Netze (axial_stretch) haben an gekrümmten Wänden einzelne schiefe Zellen;
    # die Strömung dient hier nur dem Wärmeübergang, daher großzügigere Grenze
    for t, d in foam_io.time_directories(sub):        # alte Zwischenstände (Neustart nach Divergenz)
        if t > 0:
            shutil.rmtree(d, ignore_errors=True)
    shutil.rmtree(sub / "postProcessing", ignore_errors=True)
    mapped = init_from is not None and _init_flow_case(sub, Path(init_from), runner, on_line)
    (sub / "startwerte.txt").unlink(missing_ok=True)
    if mapped:
        (sub / "startwerte.txt").write_text(str(Path(init_from).parent.name) + "\n", encoding="utf-8", newline="\n")
    if f.u_start is not None:                  # eigene Anfangsgeschwindigkeit (auch nach Startwerten aus einem Lauf)
        set_initial_velocity(sub / "0" / "U", f.u_start)
    zone_cells = _apply_porosity(sub, porous or [], runner, on_line, fluid.density, fluid.dynamic_viscosity)
    if zone_cells:
        (sub / "porositaet.json").write_text(json.dumps(
            [{**z, "cells": zone_cells[z["zone"]]} for z in porous if z["zone"] in zone_cells], indent=2,
            ensure_ascii=False), encoding="utf-8", newline="\n")
    stop_goals = (goals or []) if stop_on_goals else []      # ohne Ziele keine Prüfung während der Rechnung
    log = runner.run_case(sub, [], on_line, n_processes=n_processes, decompose_axis=axis, max_skewness=20.0,
                          goal_check=_goal_checker(sub, f, geo, fluid.density, stop_goals, on_line,
                                                   MAP_MIN_ITERATIONS if mapped else 100, window))
    openings = {1: ("inlet", op_in.centroid), 2: ("outlet", op_out.centroid)}
    res = evaluate_case(sub, setup, openings)
    return setup, log, res


def _continue_flow(sub: Path, f: ChtFluidSetup, geo: ChtGeometry, runner: CaseRunner, on_line,
                   n_processes: int, extra: int, robust: bool = False, goals: list | None = None,
                   stop_on_goals: bool = True, window: int = 0):
    """Strömung eines Fluids ab dem letzten Zwischenstand um ``extra`` Iterationen weiterrechnen."""
    from cfd_studio.physics.models import PipeSetup
    from cfd_studio.postprocessing.case_results import evaluate_case

    meta = json.loads((sub / cg.SETUP_FILE).read_text(encoding="utf-8"))
    setup = PipeSetup.from_dict(meta["setup"])
    times = [t for t, _ in foam_io.time_directories(sub) if t > 0]
    start = max(times) if times else 0.0
    for _t, d in foam_io.time_directories(sub):       # Energiefelder werden neu berechnet (Typen passen
        for name in ("T", "wallHeatFlux"):             # an der Symmetrieebene nicht zu OpenFOAM)
            (d / name).unlink(missing_ok=True)
    for d in sub.glob("processor*"):
        shutil.rmtree(d, ignore_errors=True)
    end = int(start) + int(extra)
    cd = (sub / "system" / "controlDict").read_text(encoding="utf-8")
    cd = re.sub(r"startFrom\s+\w+;", "startFrom       latestTime;", cd)
    cd = re.sub(r"endTime\s+[\d.eE+-]+;", f"endTime         {end};", cd)
    cd = re.sub(r"stopAt\s+\w+;", "stopAt          endTime;", cd)     # war ggf. writeNow (Stagnation)
    (sub / "system" / "controlDict").write_text(cd, encoding="utf-8", newline="\n")
    if robust:
        _robust_files(sub, setup)
    old_log = sub / "log.solver"
    if old_log.exists():                      # bisherigen Verlauf behalten (Konvergenzdiagramm)
        k = 1
        while (sub / f"log.solver.{k}").exists():
            k += 1
        old_log.rename(sub / f"log.solver.{k}")
    fs = next(x for x in geo.fluids if x.key == f.key)
    lo, hi = np.array(fs.bounds[:3]), np.array(fs.bounds[3:])
    if "\nfunctions" not in cd:                       # ältere Läufe ohne Zielgrößen
        from cfd_studio.solver.goals import add_to_control_dict

        (sub / "system" / "controlDict").write_text(
            add_to_control_dict(cd, setup.resolved_turbulence.value != "laminar"), encoding="utf-8", newline="\n")
    stop_goals = (goals or []) if stop_on_goals else []
    log = runner.run_case(sub, [], on_line, n_processes=n_processes,
                          decompose_axis="xyz"[int(np.argmax(hi - lo))], max_skewness=20.0,
                          goal_check=_goal_checker(sub, f, geo, setup.fluid.density, stop_goals, on_line,
                                                   window=window))
    op_in = next(o for o in fs.openings if o.name == f.inlet)
    op_out = next(o for o in fs.openings if o.name == f.outlet)
    res = evaluate_case(sub, setup, {1: ("inlet", op_in.centroid), 2: ("outlet", op_out.centroid)})
    return setup, log, res


def reuse_candidate(runs_dir: Path, runs: list[str], setup: ChtSetup) -> Path | None:
    """Jüngster Lauf, dessen Strömungen wiederverwendet werden können: mit Ergebnisdatei oder – nach
    einem Abbruch in der Energierechnung – mit gerechneten Fluidfällen. Störfälle zählen nicht."""
    for name in reversed(list(runs)):
        d = Path(runs_dir) / name
        if (d / "stoerfall.txt").exists():
            continue
        if (d / RESULT_FILE).exists():
            return d
        if setup.fluids and all((d / f.name / "log.solver").exists() for f in setup.fluids):
            return d
    return None


def _recover_flows(run_dir: Path, setup: ChtSetup, geo: ChtGeometry, flow_key, goal_list: list, say) -> dict:
    """Strömungsergebnisse eines abgebrochenen Laufs (ohne Ergebnisdatei, z. B. Speichermangel in der
    Energierechnung) aus seinen Fluidfällen wiederherstellen: Setup, Protokoll und Auswertung je Fluid.
    Liefert {Fluid: {"flow": Strömungsdatensatz}} wie in der Ergebnisdatei."""
    from cfd_studio.postprocessing.case_results import evaluate_case
    from cfd_studio.solver.log_parser import parse_log

    out = {}
    for f in setup.fluids:
        sub = Path(run_dir) / f.name
        logf = sub / "log.solver"
        if not logf.exists() or not any((t / "U").exists() for _t, t in foam_io.time_directories(sub) if _t > 0):
            continue
        try:
            fsetup, _dialect = cg.read_case_setup(sub)
            tm = float(fsetup.fluid.temperature)
            fs = next(x for x in geo.fluids if x.key == f.key)
            op_in = next(o for o in fs.openings if o.name == f.inlet)
            op_out = next(o for o in fs.openings if o.name == f.outlet)
            res = evaluate_case(sub, fsetup, {1: ("inlet", op_in.centroid), 2: ("outlet", op_out.centroid)})
            rec = _flow_record(f, tm, flow_key(f, tm), fsetup, parse_log(logf), res, sub, False, 0, geo, goal_list)
            out[f.name] = {"flow": rec}
            say(f"CFD Studio: Strömung {f.name} aus abgebrochenem Lauf {Path(run_dir).name} wiederhergestellt "
                f"({rec['iterations']} Iterationen, {rec['status']}).\n")
        except Exception as exc:  # noqa: BLE001 – dann neu rechnen
            say(f"CFD Studio: Strömung {f.name} aus {Path(run_dir).name} nicht wiederherstellbar ({exc}).\n")
    return out


def _flow_record(f, t_mean, key, fsetup, log, res, sub: Path, robust: bool, iterations_before: int = 0,
                 geo: ChtGeometry | None = None, goal_list: list | None = None, window: int = 0) -> dict:
    """Ergebnis einer Strömungsrechnung inkl. Zielgrößen (Verläufe, Schwankung, Konvergenz)."""
    from cfd_studio.postprocessing.case_results import goal_history
    from cfd_studio.solver import goals as gl

    goals = goal_history(sub, fsetup.fluid.density)
    hist, gstate, g_ok = {}, {}, False
    if geo is not None:
        fs = next(x for x in geo.fluids if x.key == f.key)
        a_in = next(o.area for o in fs.openings if o.name == f.inlet)
        a_out = next(o.area for o in fs.openings if o.name == f.outlet)
        hist = gl.histories(sub, fsetup.fluid.density, a_in, a_out)
        mine = [g for g in (goal_list or []) if g.fluid == f.name]
        g_ok, gstate = gl.evaluate(mine, hist, window=window)
    status = log.status
    if getattr(log, "user_stopped", False):
        status = "user_stopped"
    elif status == "max_iterations" and (g_ok or log.goals_converged
                                       or (not gstate and goals.stable and abs(res.mass_imbalance) < 1e-3)):
        status = "goal_converged"
    return {
        "key": key, "t_mean": t_mean,
        "turbulent": fsetup.resolved_turbulence.value != "laminar", "diameter": fsetup.diameter,
        "density": fsetup.fluid.density, "status": status, "iterations": iterations_before + log.iterations,
        "goal_variation": goals.variation if math.isfinite(goals.variation) else None,
        "goal_history": [list(goals.iterations), list(goals.pressure_drop)],
        "goal_histories": {k: list(gl.decimate(i, v)) for k, (i, v) in hist.items()},
        "goal_state": gstate,
        "stabilized": robust,
        "initialized_from": ((sub / "startwerte.txt").read_text(encoding="utf-8").strip()
                             if (sub / "startwerte.txt").exists() else None),
        "results": {k: getattr(res, k) for k in (
            "pressure_drop_total", "pressure_drop_static", "mass_flow", "flow_rate_inlet",
            "mass_imbalance", "max_velocity", "reynolds")}}


def _split_processes(mesh_dir: Path, names: list[str], total: int) -> dict[str, int]:
    """Prozessorkerne auf gleichzeitig laufende Strömungen verteilen (nach Zellzahl, mindestens 1)."""
    cells = (mesh_info(mesh_dir) or {}).get("cells") or {}
    weights = {n: max(float(cells.get(n, 1)), 1.0) for n in names}
    total = max(int(total), len(names))
    out = {n: 1 for n in names}
    rest = total - len(names)
    while rest > 0:                       # jeweils dem Fluid mit den meisten Zellen je Kern einen Kern geben
        n = max(names, key=lambda k: weights[k] / out[k])
        out[n] += 1
        rest -= 1
    return out


def _mesh_data(points: Path) -> bytes:
    """Inhalt einer OpenFOAM-Datei ohne Kopf (der Kopf enthält den Ablageort)."""
    data = points.read_bytes()
    i = data.find(b"// * * *")
    return data[i:] if i >= 0 else data


def set_initial_velocity(path: Path, u) -> bool:
    """``internalField`` einer U-Datei gleichförmig auf ``u`` (m/s) setzen."""
    path = Path(path)
    value = " ".join(f"{float(x):.7g}" for x in u)
    text, n = re.subn(r"internalField\s+(?:non)?uniform\b[^;]*;", f"internalField   uniform ({value});",
                      path.read_text(encoding="utf-8"), count=1)
    if n:
        path.write_text(text, encoding="utf-8", newline="\n")
    return bool(n)


def flow_reuse_key(f: ChtFluidSetup, t_mean: float, mesh_key: list) -> str:
    """Schlüssel, unter dem eine gerechnete Strömung wiederverwendet wird: alles, was auf sie wirkt."""
    d = asdict(f)
    drop = ["t_mean", "fouling", "water_fraction", "medium_name",        # ohne Einfluss auf die Strömung
            "t_start"]                                                   # nutzt nur OpenFOAM
    if f.kind != "gas":                    # beim Gas bestimmen Brennstoff und λ die Dichte
        drop += ["fuel", "air_ratio"]
    for k in drop:
        d.pop(k, None)
    for k in ("openings", "u_start"):      # ohne Angabe wie in älteren Läufen
        if d.get(k) is None:
            d.pop(k, None)
    return json.dumps([d, t_mean, mesh_key], sort_keys=True, default=float)


def run_cht(geo: ChtGeometry, geo_dir: Path, setup: ChtSetup, mesh_dir: Path, case_dir: Path,
            runner: CaseRunner, on_line: LineCallback | None = None, n_processes: int = 1,
            max_passes: int = 2, reuse_dir: Path | None = None, continue_from: Path | None = None,
            extra_iterations: int = 0, map_from: Path | None = None, flows_only: bool = False) -> dict:
    """Strömung aller Fluide und gekoppelte Energie rechnen; schreibt und liefert die Zusammenfassung.

    ``reuse_dir``: früherer Lauf; Strömungen mit gleichen Vorgaben (Fluid, Netz, Stoffwert-
    temperatur) werden von dort übernommen statt neu gerechnet – z. B. wenn sich nur
    Werkstoffe oder Wandbedingungen geändert haben.
    ``continue_from`` + ``extra_iterations``: Strömungen des früheren Laufs ab dem letzten
    Zwischenstand weiterrechnen (wie „Berechnung fortsetzen“ in SolidWorks Flow).
    ``map_from``: früherer Lauf (auch auf einem anderen Netz) – neu zu rechnende Strömungen starten
    aus seinen Feldern (``mapFields``) statt aus der Ruhe.
    ``flows_only``: nur die Strömungen (OpenFOAM simpleFoam), keine Energierechnung mit dem eigenen Löser."""
    if continue_from is not None:
        reuse_dir = None
    from cfd_studio.solver.cht_energy import SolidInput, solve_cht
    from cfd_studio.solver.heat_exchanger import RegionInput

    say = on_line or (lambda s: None)
    mesh_dir, case_dir = Path(mesh_dir), Path(case_dir)
    case_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    setup = meshed_setup(setup, mesh_dir, say)
    _require_conditions(setup)
    _require_classic(setup)
    _require_openings(mesh_dir, setup)
    # Startwert der mittleren Temperatur: Flüssigkeit ≈ Einlass (erwärmt sich wenig), Gas zwischen
    # Einlass und kältestem Einlass; nach der Energierechnung wird das Gas ggf. nachgerechnet
    t_cold = min(g.t_inlet for g in setup.fluids)
    t_mean = {f.name: (f.t_mean if f.t_mean is not None else
                       f.t_inlet if f.kind != "gas" else 0.5 * (f.t_inlet + t_cold))
              for f in setup.fluids}
    flows, inputs = {}, []
    result = None
    goal_list = setup.active_goals()
    criteria = {"stop_on_goals": setup.stop_on_goals, "window": setup.analysis_window}
    zones = porous_zones(geo, setup)
    previous = (read_cht(reuse_dir) or {}) if reuse_dir is not None else {}
    recover = reuse_dir is not None and not previous     # abgebrochener Lauf: Strömungen aus den Fällen
    mesh_key = [setup.cell_size, setup.surface_level, setup.fluid_level, setup.axial_stretch]
    if setup.porous:                     # nur ergänzen, wenn vorhanden (ältere Läufe bleiben wiederverwendbar)
        mesh_key.append(sorted(setup.porous.items()))
    if setup.porous_media:
        mesh_key.append(json.dumps(setup.porous_media, sort_keys=True))
    mesh_key += criteria_key(setup)

    def flow_key(f, tm):
        return flow_reuse_key(f, tm, mesh_key)

    if recover:
        previous = {"fluids": _recover_flows(Path(reuse_dir), setup, geo, flow_key, goal_list, say)}
    # Startwert der Stofftemperatur aus dem wiederverwendbaren Lauf (sonst passt der Schlüssel des
    # dort im zweiten Durchgang korrigierten Gases nie)
    for f in setup.fluids:
        old = previous.get("fluids", {}).get(f.name, {}).get("flow")
        if f.t_mean is None and old and old.get("key") == flow_key(f, old.get("t_mean")):
            t_mean[f.name] = old["t_mean"]

    def reusable(f, tm):
        old = previous.get("fluids", {}).get(f.name, {}).get("flow")
        src = Path(reuse_dir) / f.name if reuse_dir is not None else None
        if old and old.get("key") == flow_key(f, tm) and src is not None and (src / "constant").exists():
            a = mesh_dir / "constant" / f.name / "polyMesh" / "points"
            b = src / "constant" / "polyMesh" / "points"
            if a.exists() and b.exists() and _mesh_data(a) == _mesh_data(b):     # dasselbe Netz
                return old, src
        return None
    for pass_no in range(1, max_passes + 1):
        inputs = []
        # 1) Übernahmen (schnell) und Liste der zu rechnenden Strömungen
        work = []                    # (Fluid, Art, Vorgängerdaten)
        for f in setup.fluids:
            sub = case_dir / f.name
            prev_flow = ((read_cht(continue_from) or {}).get("fluids", {}).get(f.name, {}).get("flow")
                         if continue_from is not None and pass_no == 1 else None)
            if prev_flow is not None and f.name not in flows:
                if sub.exists():
                    shutil.rmtree(sub)
                shutil.copytree(Path(continue_from) / f.name, sub, ignore=shutil.ignore_patterns("processor*"))
                t_mean[f.name] = prev_flow["t_mean"]
                work.append((f, "continue", prev_flow))
            elif f.name not in flows or flows[f.name]["t_mean"] != t_mean[f.name]:
                if sub.exists():
                    shutil.rmtree(sub)
                hit = reusable(f, t_mean[f.name])
                if hit is not None:
                    say(f"CFD Studio: Strömung {f.name} aus {Path(reuse_dir).name} übernommen "
                        "(gleiche Vorgaben) …\n")
                    shutil.copytree(hit[1], sub, ignore=shutil.ignore_patterns("processor*"))
                    flows[f.name] = dict(hit[0])
                else:
                    work.append((f, "new", None))

        # 2) alle verbleibenden Strömungen gleichzeitig rechnen (unabhängig voneinander);
        #    Prozessorkerne nach Zellzahl verteilen
        def run_one(f, kind, prev_flow, r, n_proc):
            sub = case_dir / f.name
            fluid = fluid_properties(f, t_mean[f.name])
            if kind == "continue":
                robust = prev_flow.get("stabilized") or prev_flow.get("status") == "diverged"
                say(f"CFD Studio: Strömung {f.name} wird um {extra_iterations} Iterationen fortgesetzt"
                    + (" (stabile Einstellungen)" if robust else "") + f" – {n_proc} Kern(e) …\n")
                fsetup, log, res = _continue_flow(sub, f, geo, r, on_line, n_proc, extra_iterations, robust,
                                                  goal_list, **criteria)
                flows[f.name] = _flow_record(f, t_mean[f.name], prev_flow.get("key"), fsetup, log, res, sub,
                                             robust, int(prev_flow.get("iterations") or 0), geo, goal_list,
                                             setup.analysis_window)
                return
            say(f"CFD Studio: Strömung {f.name} (Stoffwerte bei {t_mean[f.name]:.0f} °C) – {n_proc} Kern(e) …\n")
            (sub / "constant").mkdir(parents=True)
            shutil.copytree(mesh_dir / "constant" / f.name / "polyMesh", sub / "constant" / "polyMesh")
            per = (_opening_patch(f, f.periodic_pair[0]), _opening_patch(f, f.periodic_pair[1])) if f.periodic_pair else None
            _merge_patches(sub, _opening_patch(f, f.inlet), _opening_patch(f, f.outlet), r, on_line,
                           per, f.periodic_kind)
            src = Path(map_from) / f.name if map_from is not None and (Path(map_from) / f.name).exists() else None
            fsetup, log, res = _flow_case(sub, f, fluid, geo, r, on_line, n_proc, goals=goal_list, porous=zones,
                                          init_from=src, **criteria)
            robust = False
            if log.status == "diverged":     # automatisch mit stabileren Einstellungen neu rechnen
                say(f"CFD Studio: Strömung {f.name} divergiert – neuer Versuch mit stabileren Einstellungen "
                    "(Druckrelaxation 0,3, Konvektion 1. Ordnung) …\n")
                robust = True
                fsetup, log, res = _flow_case(sub, f, fluid, geo, r, on_line, n_proc, robust=True,
                                              goals=goal_list, porous=zones, **criteria)
            flows[f.name] = _flow_record(f, t_mean[f.name], flow_key(f, t_mean[f.name]), fsetup, log, res,
                                         sub, robust, 0, geo, goal_list, setup.analysis_window)

        # Fortschritt: Strömungen und Energie nach geschätzter Dauer aufteilen
        cells_all = (mesh_info(mesh_dir) or {}).get("cells") or {}
        n_all = float(sum(cells_all.values())) or 1e5
        n_fl = float(sum(cells_all.get(w[0].name, 0) for w in work)) or n_all * 0.5
        t_flow = (flow_seconds(n_fl, extra_iterations or setup.iterations, n_processes) if work else 0.0)
        t_energy = energy_pass_seconds(n_all) * 2.5
        f_flow = 0.9 * t_flow / (t_flow + t_energy) if pass_no == 1 else 0.0
        energy_range = (f_flow, 0.97) if pass_no == 1 else (0.97, 0.99)
        if work and pass_no == 1:
            _stage(say, 0.0, f_flow, t_flow, "Strömung " + ", ".join(w[0].name for w in work))
        if len(work) == 1:
            f, kind, prev = work[0]
            run_one(f, kind, prev, runner, n_processes)
        elif work:
            shares = _split_processes(mesh_dir, [w[0].name for w in work], n_processes)
            say("CFD Studio: " + ", ".join(f"{w[0].name} ({shares[w[0].name]} Kern(e))" for w in work)
                + " werden gleichzeitig gerechnet …\n")
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=len(work)) as ex:
                futures = [ex.submit(run_one, f, kind, prev, runner.child(), shares[f.name])
                           for f, kind, prev in work]
                errors = []
                for fut in futures:
                    try:
                        fut.result()
                    except BaseException as exc:  # noqa: BLE001 – alle abwarten, dann ersten Fehler melden
                        errors.append(exc)
                        runner.cancel()
                if errors:
                    raise errors[0]
        if flows_only:
            return {"flows_only": True, "setup": setup.to_dict(),
                    "fluids": {n: {"status": fl["status"], "density": fl["density"]} for n, fl in flows.items()}}

        for f in setup.fluids:
            sub = case_dir / f.name
            fluid = fluid_properties(f, t_mean[f.name])
            fl = flows[f.name]
            inputs.append(RegionInput(f.name, sub, fluid,
                                      ThermalSettings(inlet_temperature=f.t_inlet, wall_mode="adiabatic"),
                                      fl["turbulent"], fl["diameter"],
                                      props=property_function(f) if setup.temperature_dependent else None,
                                      condensation=condensation_input(f, fluid) if setup.condensation else None,
                                      second_order=setup.energy_second_order))
        solids = []
        for s in setup.solids:
            sdir = case_dir / s.name
            if pass_no == 1:              # immer das Netz dieses Laufs verwenden
                if sdir.exists():
                    shutil.rmtree(sdir)
                (sdir / "constant").mkdir(parents=True)
                shutil.copytree(mesh_dir / "constant" / s.name / "polyMesh", sdir / "constant" / "polyMesh")
                (sdir / "case.foam").touch()
            lam0, lam_fn = solid_conductivity(s, setup)
            solids.append(SolidInput(s.name, sdir, lam0, setup.region_heat(s.name), props=lam_fn))
        say("CFD Studio: gekoppelte Energiegleichung (Fluide und Festkörper) …\n")
        contacts = {(a.name, b.name): setup.contact_resistance(a.name, b.name)
                    for i, a in enumerate(setup.solids) for b in setup.solids[i + 1:]}
        islands = (mesh_info(mesh_dir) or {}).get("islands") or []
        cpts = None
        if islands and setup.bridge_islands:
            cpts = contact_points(geo_dir, geo, setup)
            say(f"CFD Studio: {len(islands)} Festkörper-Insel(n) im Netz – Ankopplung über die CAD-Kontaktfläche"
                + ("" if cpts is not None else " nicht möglich (keine Kontaktflächen)") + ".\n")
        result = solve_cht(inputs, solids, on_line=say, contact_points=cpts, stage=energy_range, n_cells=n_all,
                           walls=[w for w in setup.walls if w.targets],
                           contacts={k: v for k, v in contacts.items() if v > 0},
                           fouling={**{f.name: f.fouling for f in setup.fluids if f.fouling > 0},
                                    **{(f.name, s.name): setup.fouling_between(f.name, s.name)
                                       for f in setup.fluids for s in setup.solids if setup.part_fouling}})
        new_mean = {n: 0.5 * (r.inlet_temperature + r.outlet_temperature) for n, r in result.fluids.items()}
        redo = [f for f in setup.fluids if f.t_mean is None and f.kind == "gas"
                and abs(new_mean[f.name] - t_mean[f.name]) > TOL_T_MEAN]
        if not redo or pass_no == max_passes:
            break
        for f in redo:
            t_mean[f.name] = round(new_mean[f.name], 1)
        say("CFD Studio: Stoffwerte passen nicht zur mittleren Temperatur – Strömung wird nachgerechnet.\n")

    summary = {
        "wall_time_s": time.perf_counter() - t0,
        "setup": setup.to_dict(),
        "fluids": {},
        "solids": {n: vars(r) for n, r in result.solids.items()},
        "interfaces": [vars(i) for i in result.interfaces],
        "walls": [vars(w) for w in result.walls],
        "body_names": {b.key: b.name for b in geo.bodies},
        "heat_sources": {s.name: setup.region_heat(s.name) for s in setup.solids if setup.region_heat(s.name)},
        "heat_flow": result.heat_flow, "effectiveness": result.effectiveness, "ntu": result.ntu,
        "lmtd": result.lmtd, "hot": result.hot, "cold": result.cold,
        "balance_error": result.balance_error, "unmatched_fluid_area": result.unmatched_fluid_area,
        "materials": {s.name: material_label(s.material) for s in setup.solids},
        "condensation": result.condensation, "property_iterations": result.property_iterations,
        "mesh_islands": _name_bridges((mesh_info(mesh_dir) or {}).get("islands") or [], result.island_bridges),
    }
    for f in setup.fluids:
        r = result.fluids[f.name]
        fl = flows[f.name]
        res = fl["results"]
        summary["fluids"][f.name] = {
            "kind": f.kind, "t_mean_properties": fl["t_mean"], "status": fl["status"], "iterations": fl["iterations"],
            "inlet_temperature": r.inlet_temperature, "outlet_temperature": r.outlet_temperature,
            "heat_flow": r.heat_flow, "balance_error": r.balance_error,
            "wall_temperature_mean": r.wall_temperature_mean, "wall_temperature_max": r.wall_temperature_max,
            "heat_transfer_coefficient": r.heat_transfer_coefficient, "nusselt": r.nusselt, "fouling": f.fouling,
            "wall_area": r.wall_area, "t_min": r.temperature_min, "t_max": r.temperature_max,
            "pressure_drop_total": res["pressure_drop_total"], "pressure_drop_static": res["pressure_drop_static"],
            "mass_flow": res["mass_flow"], "flow_rate": res["flow_rate_inlet"],
            "mass_imbalance": res["mass_imbalance"], "max_velocity": res["max_velocity"],
            "reynolds": res["reynolds"], "density": fl["density"], "flow": fl,
        }
        pz = case_dir / f.name / "porositaet.json"
        if pz.exists():
            summary["fluids"][f.name]["porous"] = json.loads(pz.read_text(encoding="utf-8"))
        if f.kind == "gas":
            vd = variable_density_dp(geo, f, summary["fluids"][f.name], case_dir / f.name, say)
            if vd is not None:
                summary["fluids"][f.name]["variable_density"] = vd
        if f.particles and f.particles.get("enabled"):
            pr = run_particles(case_dir / f.name, f, fluid_properties(f, fl["t_mean"]), geo, runner, say,
                               bool(fl["turbulent"]), r.wall_area)
            if pr is not None:
                summary["fluids"][f.name]["particles"] = pr
    summary["goals"] = with_equations(_goal_summary(goal_list, flows, result), setup.equation_goals)
    (case_dir / RESULT_FILE).write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=float),
                                        encoding="utf-8", newline="\n")
    return summary


def _goal_summary(goal_list: list, flows: dict, result) -> list[dict]:
    """Zielgrößen mit Endwert, Schwankung, Konvergenz und Verlauf für die Ergebnisdarstellung."""
    from cfd_studio.solver.goals import QUANTITIES

    out = []
    for g in goal_list:
        label, unit, iterative = QUANTITIES[g.quantity]
        e = {"name": g.name, "fluid": g.fluid, "quantity": g.quantity, "label": label, "unit": unit,
             "convergence": g.convergence, "tolerance": g.tolerance, "iterative": iterative,
             "value": None, "variation": None, "converged": None, "history": None}
        fl = flows.get(g.fluid) or {}
        if iterative:
            st = (fl.get("goal_state") or {}).get(g.name) or {}
            e.update(value=st.get("value"), variation=st.get("variation"), converged=st.get("converged"),
                     history=(fl.get("goal_histories") or {}).get(g.quantity), mean=st.get("mean"),
                     **({"fixed_window": st["fixed_window"]} if st.get("fixed_window") else {}),
                     min=st.get("min"), max=st.get("max"), window=st.get("window"),
                     mean_variation=st.get("mean_variation"), criterion=st.get("criterion"))
        elif result is not None and g.fluid in result.fluids:
            r = result.fluids[g.fluid]
            e["value"] = {"t_out": r.outlet_temperature, "heat_flow": r.heat_flow,
                          "t_wall_max": r.wall_temperature_max}.get(g.quantity)
        out.append(e)
    return out


def read_cht(case_dir: Path) -> dict | None:
    try:
        return json.loads((Path(case_dir) / RESULT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------
# Alternative: OpenFOAM chtMultiRegionSimpleFoam (temperaturabhängige Stoffwerte)
# --------------------------------------------------------------------------

def _last_values(path: Path) -> list[float]:
    """Letzte Datenzeile einer surfaceFieldValue.dat."""
    rows = [ln for ln in path.read_text(encoding="utf-8", errors="replace").splitlines()
            if ln.strip() and not ln.startswith("#")]
    return [float(x) for x in rows[-1].split()[1:]] if rows else []


def _fo_value(case_dir: Path, region: str, name: str) -> list[float]:
    files = sorted((Path(case_dir) / "postProcessing" / region / name).glob("*/surfaceFieldValue.dat"),
                   key=lambda p: float(p.parent.name) if p.parent.name.replace(".", "").isdigit() else 0.0)
    return _last_values(files[-1]) if files else []


def _opening_roles(f) -> dict[str, str]:
    """Kürzel der Function Objects → Öffnungsname."""
    from cfd_studio.solver.cht_case import extra_openings

    return {"inlet": f.inlet, "outlet": f.outlet, **extra_openings(f)}


def opening_values(case_dir: Path, f) -> dict[str, dict]:
    """Endwerte je Öffnung: Massenstrom (+ ins Fluid), Temperatur °C, statischer und Totaldruck (Pa, absolut)."""
    out = {}
    for role, name in _opening_roles(f).items():
        t, p, pt = (_fo_value(case_dir, f.name, f"{f.name}_{role}") + [math.nan] * 3)[:3]
        phi = (_fo_value(case_dir, f.name, f"{f.name}_{role}_flow") + [math.nan])[0]     # nach außen positiv
        out[name] = {"mass_flow": -phi, "temperature": t - 273.15, "pressure": p, "total_pressure": pt}
    return out


def opening_balance(flows: list, temps: list) -> tuple:
    """(Massenstrom hinein, mittlere Ein- und Austrittstemperatur) aus Massenströmen (+ ins Fluid) und
    Temperaturen aller Öffnungen; Zahlen oder Verläufe."""
    m = np.array(flows, float)
    t = np.where(np.abs(m) > 1e-9, np.array(temps, float), 0.0)        # ohne Durchfluss keine Temperatur
    inflow, outflow = np.where(m > 0, m, 0.0), np.where(m < 0, -m, 0.0)
    m_in, m_out = inflow.sum(axis=0), outflow.sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        return (m_in, np.where(m_in > 1e-7, (inflow * t).sum(axis=0) / m_in, np.nan),
                np.where(m_out > 1e-7, (outflow * t).sum(axis=0) / m_out, np.nan))


def _dat_columns(path_glob: list[Path]) -> tuple[np.ndarray, dict[str, np.ndarray]] | None:
    """Spalten aus surfaceFieldValue.dat (alle Startzeiten zusammengefügt)."""
    rows, header = {}, None
    for f in sorted(path_glob, key=lambda p: float(p.parent.name) if p.parent.name.replace(".", "").isdigit() else 0):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("#"):
                if "Time" in line:
                    header = line.lstrip("#").split()[1:]
                continue
            parts = line.split()
            try:
                vals = [float(x) for x in parts]
            except ValueError:
                continue
            if vals:
                rows[vals[0]] = vals[1:]
    if not rows or header is None:
        return None
    its = np.array(sorted(rows))
    n = min(len(r) for r in rows.values())
    data = np.array([rows[t][:n] for t in its])
    return its, {h: data[:, k] for k, h in enumerate(header[:n])}


def of_divergence(hists: dict) -> str | None:
    """Begründung, wenn der Lauf offensichtlich divergiert ist (unendliche/absurde Werte), sonst None."""
    for name, h in hists.items():
        for key, limit, unit in (("dp_total", 5e6, "Pa"), ("t_out", 3000.0, "°C"), ("v_max", 2000.0, "m/s")):
            if key not in h:
                continue
            v = np.asarray(h[key][1], dtype=float)
            if len(v) and (not np.isfinite(v[-1]) or abs(v[-1]) > limit):
                return f"{name}: {key} = {v[-1]:.3g} {unit}"
    return None


def of_cht_histories(case_dir: Path, setup: ChtSetup) -> dict[str, dict]:
    """Zielgrößen-Verläufe je Fluid aus den Function Objects des OpenFOAM-CHT-Laufs
    (alle 10 Iterationen): statischer Druckverlust, Austrittstemperatur, Wärmestrom."""
    from cfd_studio.solver.cht_case import gas_properties

    pp = Path(case_dir) / "postProcessing"
    out = {}
    for f in setup.fluids:
        res = {}
        for role in ("inlet", "outlet", "inlet_flow"):
            d = _dat_columns(list((pp / f.name / f"{f.name}_{role}").glob("*/surfaceFieldValue.dat")))
            if d is not None:
                res[role] = d
        if "inlet" not in res or "outlet" not in res:
            continue
        (ia, ca), (ib, cb) = res["inlet"], res["outlet"]
        it = np.intersect1d(ia, ib)
        a, b = np.searchsorted(ia, it), np.searchsorted(ib, it)
        h = {}
        p_in, p_out = ca.get("weightedAverage(p)"), cb.get("weightedAverage(p)")
        t_in, t_out = ca.get("weightedAverage(T)"), cb.get("weightedAverage(T)")
        if p_in is not None and p_out is not None:
            h["dp_static"] = (it, p_in[a] - p_out[b])
            h["dp_total"] = h["dp_static"]          # Rückfall, wenn kein Totaldruck geschrieben wurde
            pt_in, pt_out = ca.get("weightedAverage(total(p))"), cb.get("weightedAverage(total(p))")
            if pt_in is not None and pt_out is not None:
                h["dp_total"] = (it, pt_in[a] - pt_out[b])
        vm = _dat_columns(list((pp / f.name / f"{f.name}_minmax").glob("*/fieldMinMax.dat")))
        if vm is not None and vm[1].get("max(U)") is not None:
            h["v_max"] = (vm[0], vm[1]["max(U)"])
        mean = _dat_columns(list((pp / f.name / f"{f.name}_mean").glob("*/volFieldValue.dat")))
        for key, col in (("v_mean", "volAverage(mag(U))"), ("k_mean", "volAverage(k)")):
            if mean is not None and mean[1].get(col) is not None:
                h[key] = (mean[0], mean[1][col])
        if t_out is not None:
            h["t_out"] = (ib, t_out - 273.15)
        if t_in is not None and t_out is not None and "inlet_flow" in res:
            iq, cq = res["inlet_flow"]
            q = cq.get("sum(phi)")
            if q is not None:
                it2 = np.intersect1d(it, iq)
                k1, k2, k3 = np.searchsorted(ia, it2), np.searchsorted(ib, it2), np.searchsorted(iq, it2)
                t_mean = 0.5 * (t_in[k1] + t_out[k2]) - 273.15
                if f.kind == "gas" and f.fuel and f.fuel != "custom":       # Abgas: c_p aus der Zusammensetzung
                    cp = np.array([fluid_properties(f, float(t)).cp for t in t_mean])
                elif f.table:
                    from cfd_studio.physics import fluid_table as ft

                    cp = ft.properties(f.table, t_mean)[1]
                elif f.kind == "gas" and not f.medium:
                    cp = np.array([gas_properties(t)[0] for t in t_mean])
                else:
                    cp = f.cp
                h["heat_flow"] = (it2, np.abs(q[k3]) * cp * (t_out[k2] - t_in[k1]))
        if (f.openings is not None or any(g.opening and g.fluid == f.name for g in setup.goals)) \
                and not f.periodic_pair:
            _add_opening_histories(pp, f, h)
        _add_force_histories(pp, f, h)
        out[f.name] = h
    return out


def _add_force_histories(pp: Path, f, h: dict) -> None:
    """Widerstand (in Anströmrichtung) und Auftrieb (nach oben: y, bei Anströmung längs y: z) in N.
    Die Anströmrichtung steht in der Datei, die beim Fallaufbau daneben liegt."""
    d = _dat_columns(list((pp / f.name / f"{f.name}_forces").glob("*/force.dat")))
    if d is None:
        return
    try:
        direction = (pp.parent / EXTERNAL_DIRECTION).read_text(encoding="utf-8").strip()
    except OSError:
        return
    it, cols = d
    axis = direction[0]
    total = cols.get(f"total_{axis}")
    up = cols.get("total_z" if axis == "y" else "total_y")
    if total is not None and up is not None:
        h["force_drag"] = (it, total if direction[1] == "+" else -total)
        h["force_lift"] = (it, up)


def _write_flow_direction(case_dir: Path, geo, setup: ChtSetup) -> None:
    """Anströmrichtung der externen Strömung aus der Lage von An- und Abströmfläche."""
    for f in setup.fluids:
        if not is_external(f):
            continue
        fs = next(x for x in geo.fluids if x.key == f.key)
        centre = {o.name: np.array(o.centroid) for o in fs.openings}
        way = centre[f.outlet] - centre[f.inlet]
        axis = int(np.argmax(np.abs(way)))
        text = "xyz"[axis] + ("+" if way[axis] > 0 else "-")
        (case_dir / EXTERNAL_DIRECTION).write_text(text + "\n", encoding="utf-8", newline="\n")


def _add_opening_histories(pp: Path, f, h: dict) -> None:
    """Austrittstemperatur, Wärmestrom und Durchfluss (m³/h) über alle Öffnungen der Liste."""
    from cfd_studio.solver.cht_case import gas_properties

    data = []
    for role in _opening_roles(f):
        a = _dat_columns(list((pp / f.name / f"{f.name}_{role}").glob("*/surfaceFieldValue.dat")))
        b = _dat_columns(list((pp / f.name / f"{f.name}_{role}_flow").glob("*/surfaceFieldValue.dat")))
        if a is None or b is None or a[1].get("weightedAverage(T)") is None or b[1].get("sum(phi)") is None:
            return
        data.append((a[0], a[1]["weightedAverage(T)"], b[0], b[1]["sum(phi)"]))
        name = _opening_roles(f)[role]                       # Verläufe je Öffnung für Ziele an einer Öffnung
        rho_o = (f.p_outlet / (8314.46 / f.molar_mass * a[1]["weightedAverage(T)"]) if f.kind == "gas"
                 else f.density)
        h[f"t_out@{name}"] = (a[0], a[1]["weightedAverage(T)"] - 273.15)
        it_q = np.intersect1d(a[0], b[0])
        rho_q = rho_o if np.isscalar(rho_o) else rho_o[np.searchsorted(a[0], it_q)]
        h[f"flow_out@{name}"] = (it_q, np.abs(b[1]["sum(phi)"][np.searchsorted(b[0], it_q)]) / rho_q * 3600.0)
        for key, col in (("p_in", "weightedAverage(p)"), ("p_total_in", "weightedAverage(total(p))")):
            if a[1].get(col) is not None:
                h[f"{key}@{name}"] = (a[0], a[1][col] - f.p_outlet)
    it = data[0][0]
    for ia, _t, iq, _q in data:
        it = np.intersect1d(np.intersect1d(it, ia), iq)
    if not len(it):
        return
    m, t_in, t_out = opening_balance([-q[np.searchsorted(iq, it)] for _ia, _t, iq, q in data],
                                     [t[np.searchsorted(ia, it)] - 273.15 for ia, t, _iq, _q in data])
    t_mean = np.nan_to_num(0.5 * (t_in + t_out), nan=f.t_inlet)
    if f.table:
        from cfd_studio.physics import fluid_table as ft

        cp = ft.properties(f.table, t_mean)[1]
    elif f.kind == "gas" and f.fuel and f.fuel != "custom":
        cp = np.array([fluid_properties(f, float(t)).cp for t in t_mean])
    elif f.kind == "gas" and not f.medium:
        cp = np.array([gas_properties(t)[0] for t in t_mean])
    else:
        cp = f.cp
    rho = f.p_outlet / (8314.46 / f.molar_mass * (t_mean + 273.15)) if f.kind == "gas" else f.density
    out_q = data[list(_opening_roles(f)).index("outlet")]        # Volumenstrom am Haupt-Auslass
    h["flow_out"] = (it, np.abs(out_q[3][np.searchsorted(out_q[2], it)]) / rho * 3600.0)
    if not f.is_classic_pair():
        h["t_out"] = (it, t_out)
        h["heat_flow"] = (it, m * cp * (t_out - t_in))


def transient_times(duration: float, n_steps: int = 30, first: float = 2.0) -> list[float]:
    """Zeitpunkte mit wachsender Schrittweite (geometrisch) von ``first`` bis ``duration`` s."""
    n_steps = max(int(n_steps), 2)
    if duration <= first:
        return list(np.linspace(duration / n_steps, duration, n_steps))
    r = (duration / first) ** (1.0 / (n_steps - 1))
    return [float(first * r ** k) for k in range(n_steps - 1)] + [float(duration)]


def load_profile_function(profile: dict, setup: ChtSetup):
    """Lastprofil ``{Fluid: [[t s, Strömungsfaktor, T_ein °C], …]}`` → Funktion ``f(t) -> {Fluid: (Faktor, T_ein)}``
    (stückweise linear, vor dem ersten und nach dem letzten Punkt konstant). Fluide ohne Eintrag bleiben unverändert.
    Strömungsfaktor 1 = Nennwert des Setups, 0 = steht. ``ValueError`` bei unbekanntem Fluid, falscher Form oder
    nicht aufsteigender Zeit."""
    names = {f.name for f in setup.fluids}
    tabs = {}
    for name, pts in profile.items():
        if name not in names:
            raise ValueError(f"Lastprofil: Fluid „{name}“ gibt es nicht (vorhanden: {', '.join(sorted(names))})")
        try:
            arr = np.array([[float(x) for x in p] for p in pts], dtype=float)
        except (TypeError, ValueError):
            raise ValueError(f"Lastprofil {name}: Zeilen müssen [Zeit s, Strömungsfaktor, T_ein °C] sein") from None
        if arr.ndim != 2 or arr.shape[1] != 3 or len(arr) < 2:
            raise ValueError(f"Lastprofil {name}: mindestens zwei Zeilen [Zeit s, Strömungsfaktor, T_ein °C]")
        if np.any(np.diff(arr[:, 0]) <= 0):
            raise ValueError(f"Lastprofil {name}: Zeiten müssen aufsteigen")
        if np.any(arr[:, 1] < 0):
            raise ValueError(f"Lastprofil {name}: Strömungsfaktor darf nicht negativ sein")
        tabs[name] = arr

    def f(t: float) -> dict:
        return {n: (float(np.interp(t, a[:, 0], a[:, 1])), float(np.interp(t, a[:, 0], a[:, 2])))
                for n, a in tabs.items()}
    f.duration = max((a[-1, 0] for a in tabs.values()), default=0.0)
    return f


def run_transient(src_run: Path, run_dir: Path, setup: ChtSetup, stopped: list[str], duration: float,
                  n_steps: int = 30, on_line: LineCallback | None = None, cancelled=None,
                  profile: dict | None = None) -> dict:
    """Störfall (wie „instationär“ in SolidWorks Flow, vereinfacht): ab dem stationären Ergebnis
    ``src_run`` (CFD-Studio-Löser) stehen die Fluide ``stopped`` (Pumpe/Gebläse aus); die übrigen
    strömen unverändert weiter. Gerechnet wird nur die Energie (Strömungen eingefroren, stehende
    Fluide nur Wärmeleitung – Auftrieb nicht enthalten, also eher ungünstig). Ergebnis: Verlauf der
    höchsten und mittleren Temperatur je Bereich, Zeitpunkt des Siedebeginns je Flüssigkeit."""
    from cfd_studio.postprocessing.cht_results import saturation_temperature
    from cfd_studio.solver.cht_energy import SolidInput, solve_cht_transient
    from cfd_studio.solver.heat_exchanger import RegionInput

    say = on_line or (lambda s: None)
    src_run, run_dir = Path(src_run), Path(run_dir)
    src = json.loads((src_run / RESULT_FILE).read_text(encoding="utf-8"))
    if src.get("solver") == "chtMultiRegionSimpleFoam":
        raise ValueError("Störfall nur ab einem Lauf des CFD-Studio-Lösers")
    t0 = time.perf_counter()
    run_dir.mkdir(parents=True, exist_ok=True)
    inputs, solids, t_start = [], [], []
    for f in setup.fluids:
        sdir, ddir = src_run / f.name, run_dir / f.name
        times = [t for t in foam_io.time_directories(sdir) if (t[1] / "U").exists() and t[0] > 0]
        if not times:
            raise ValueError(f"{f.name}: kein Strömungsergebnis im Lauf {src_run.name}")
        shutil.copytree(sdir / "constant" / "polyMesh", ddir / "constant" / "polyMesh", dirs_exist_ok=True)
        shutil.copytree(times[-1][1], ddir / times[-1][1].name, dirs_exist_ok=True)
        for extra in (cg.SETUP_FILE, "case.foam"):
            if (sdir / extra).exists():
                shutil.copy2(sdir / extra, ddir / extra)
        fs = src["fluids"][f.name]
        fl = fs.get("flow") or {}
        fluid = fluid_properties(f, fs.get("t_mean_properties", f.t_inlet))
        inputs.append(RegionInput(f.name, ddir, fluid,
                                  ThermalSettings(inlet_temperature=f.t_inlet, wall_mode="adiabatic"),
                                  bool(fl.get("turbulent", True)), float(fl.get("diameter", 0.02)),
                                  flow_scale=0.0 if f.name in stopped else 1.0))
        t_start.append(np.asarray(foam_io.read_field(ddir / times[-1][1].name / "T").internal, dtype=float))
    for sset in setup.solids:
        sdir, ddir = src_run / sset.name, run_dir / sset.name
        shutil.copytree(sdir / "constant" / "polyMesh", ddir / "constant" / "polyMesh", dirs_exist_ok=True)
        (ddir / "0").mkdir(parents=True, exist_ok=True)
        shutil.copy2(sdir / "0" / "T", ddir / "0" / "T")
        (ddir / "case.foam").touch()
        _lam, rho, cp = sset.props()
        lam = solid_conductivity(sset, setup)[0]            # instationär: λ bei der mittleren Eintrittstemperatur
        solids.append(SolidInput(sset.name, ddir, lam, setup.region_heat(sset.name), heat_capacity=rho * cp))
        t_start.append(np.asarray(foam_io.read_field(ddir / "0" / "T").internal, dtype=float))
    stopped_text = ", ".join(stopped) or "keines"
    prof = None
    if profile:
        prof = load_profile_function(profile, setup)
        duration = float(prof.duration)
        stopped_text = "Lastprofil " + ", ".join(profile)
        say(f"CFD Studio: Lastprofil ({', '.join(profile)}), {duration:.0f} s in {n_steps} Zeitschritten …\n")
    else:
        say(f"CFD Studio: Störfall – {stopped_text} steht, {duration:.0f} s in {n_steps} Zeitschritten …\n")
    contacts = {(a.name, b.name): setup.contact_resistance(a.name, b.name)
                for i, a in enumerate(setup.solids) for b in setup.solids[i + 1:]}
    snaps: dict = {}
    times = list(np.linspace(duration / n_steps, duration, n_steps)) if prof is not None \
        else transient_times(duration, n_steps)
    hist, result = solve_cht_transient(
        inputs, solids, np.concatenate(t_start), times,
        walls=[w for w in setup.walls if w.targets], contacts={k: v for k, v in contacts.items() if v > 0},
        fouling={f.name: f.fouling for f in setup.fluids if f.fouling > 0}, on_line=on_line, cancelled=cancelled,
        profile=prof, snapshots=snaps if prof is not None else None)
    critical = None
    if prof is not None and solids:
        critical = _write_critical_state(snaps, hist, solids, setup, say)
    boiling = {}
    for f in setup.fluids:
        if f.kind != "liquid":
            continue
        t_sat = saturation_temperature(f.p_outlet)
        hit = next((t for t, tm in zip(hist["time"], hist[f.name]["max"]) if tm >= t_sat), None)
        boiling[f.name] = {"t_sat": t_sat, "time": hit, "t_max_end": hist[f.name]["max"][-1]}
    summary = {**src, "wall_time_s": time.perf_counter() - t0, "setup": setup.to_dict(),
               "fluids": {**src["fluids"]},
               "transient": {"source": src_run.name, "stopped": list(stopped), "duration": duration,
                             "history": hist, "boiling": boiling,
                             **({"profile": profile, "critical": critical} if prof is not None else {})}}
    for n, r in (result.solids if result is not None else {}).items():
        summary["solids"][n] = vars(r)
    for n, r in (result.fluids if result is not None else {}).items():
        summary["fluids"][n] = {**summary["fluids"][n], "t_min": r.temperature_min, "t_max": r.temperature_max}
    (run_dir / RESULT_FILE).write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=float),
                                       encoding="utf-8", newline="\n")
    (run_dir / "stoerfall.txt").write_text(f"Störfall ab {src_run.name}: {stopped_text} steht, {duration:.0f} s\n",
                                           encoding="utf-8", newline="\n")
    for name, b in boiling.items():
        say(f"CFD Studio: {name}: " + (f"Sieden ({b['t_sat']:.0f} °C) nach {b['time']:.0f} s" if b["time"] is not None
                                       else f"kein Sieden in {duration:.0f} s (max. {b['t_max_end']:.1f} °C, "
                                            f"Siedetemperatur {b['t_sat']:.0f} °C)") + "\n")
    return summary


def _write_critical_state(snaps: dict, hist: dict, solids: list, setup: ChtSetup, say) -> dict | None:
    """Zeitpunkt mit der größten Temperaturspreizung in den Festkörpern (maßgebend für Wärmespannungen) suchen und
    dessen Festkörpertemperaturen als Ergebnisfelder des Laufs schreiben (FEM liest sie von dort).
    Liefert {"time", "spread", "t_max", "t_min", "peak_time"} oder None."""
    from cfd_studio.solver.cht_energy import _write_solid_temperature

    sols, offsets = snaps.get("_sols"), snaps.get("_offsets")
    times = sorted(t for t in snaps if not isinstance(t, str))
    if not sols or offsets is None or not times:
        return None
    n_f = len(setup.fluids)
    best = None
    for t in times:
        temp = snaps[t]
        segs = [temp[offsets[n_f + k]:offsets[n_f + k + 1]] for k in range(len(sols))]
        tmax, tmin = max(float(s.max()) for s in segs), min(float(s.min()) for s in segs)
        if best is None or tmax - tmin > best[1]:
            best = (t, tmax - tmin, tmax, tmin)
    t_c = best[0]
    for k, so in enumerate(sols):
        _write_solid_temperature(so, snaps[t_c][offsets[n_f + k]:offsets[n_f + k + 1]])
    peak = max(times, key=lambda t: max(float(snaps[t][offsets[n_f + k]:offsets[n_f + k + 1]].max())
                                         for k in range(len(sols))))
    say(f"CFD Studio: größte Temperaturspreizung im Bauteil {best[1]:.1f} K bei t = {t_c:.0f} s "
        f"(Festkörper {best[3]:.1f} … {best[2]:.1f} °C) – dieser Zustand steht im Lauf für die Festigkeit.\n")
    return {"time": float(t_c), "spread": float(best[1]), "t_max": float(best[2]), "t_min": float(best[3]),
            "peak_time": float(peak)}


def initialize_from_run(case_dir: Path, setup: ChtSetup, src_run: Path, on_line: LineCallback | None = None,
                        runner: CaseRunner | None = None) -> list[str]:
    """Startfelder des OpenFOAM-CHT-Falls aus einem früheren Lauf (CFD-Studio-Löser oder OpenFOAM mit
    Bereichsfällen): U, p (absolut), k, ω, ν_t und T (K) der Fluide sowie T der Festkörper.
    Gleiches Netz: Werte direkt; anderes Netz: OpenFOAM ``mapFields`` je Bereich (``runner`` nötig).
    Bereiche ohne passende Quelle oder bei Fehlern behalten die gleichförmigen Startwerte (Meldung).
    Liefert die übernommenen Bereiche."""
    from cfd_studio.solver.field_map import replace_internal

    say = on_line or (lambda s: None)
    case_dir, src_run = Path(case_dir), Path(src_run)
    try:
        src_summary = json.loads((src_run / RESULT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        src_summary = {}
    done, skipped = [], []

    def fields_for(region: str, src: Path, names: list[str]) -> dict:
        target_poly = case_dir / "constant" / region / "polyMesh"
        from cfd_studio.solver.field_map import same_mesh
        if runner is None and not same_mesh(src / "constant" / "polyMesh", target_poly):
            raise ValueError("anderes Netz und kein OpenFOAM-Aufruf möglich")
        vals, _how = _source_fields(src, target_poly, names, case_dir / f"startwerte_{region}", runner, on_line)
        return vals

    for f in setup.fluids:
        src = src_run / f.name
        dst = case_dir / "0" / f.name
        if not (src / "constant" / "polyMesh" / "owner").exists():
            skipped.append(f"{f.name} (nicht im Quelllauf)")
            continue
        try:
            vals = fields_for(f.name, src, MAP_FLUID_FIELDS)
            if "U" not in vals:
                raise ValueError("kein Geschwindigkeitsfeld")
            try:                                  # Bezugsdichte der kinematischen Drücke der Quelle
                rho = float(json.loads((src / cg.SETUP_FILE).read_text(encoding="utf-8"))["setup"]["fluid"]["density"])
            except (OSError, ValueError, KeyError):
                rho = float((src_summary.get("fluids", {}).get(f.name) or {}).get("density") or f.density or 1.0)
            replace_internal(dst / "U", vals["U"])
            if "p" in vals:
                p_abs = f.p_outlet + rho * vals["p"]          # p/ρ relativ zum Auslass → absolut in Pa
                for name in ("p", "p_rgh"):
                    if (dst / name).exists():
                        replace_internal(dst / name, p_abs)
            for name in ("k", "omega", "nut"):
                if name in vals and (dst / name).exists():
                    replace_internal(dst / name, np.maximum(vals[name], 1e-12) if name != "nut" else vals[name])
            if "T" in vals:
                replace_internal(dst / "T", vals["T"] + 273.15)   # °C → K
            done.append(f.name)
        except Exception as exc:  # noqa: BLE001 – Bereich startet gleichförmig
            skipped.append(f"{f.name} ({exc})")
    for sset in setup.solids:
        src = src_run / sset.name
        if not (src / "constant" / "polyMesh" / "owner").exists() or not (case_dir / "0" / sset.name / "T").exists():
            skipped.append(f"{sset.name} (nicht im Quelllauf)")
            continue
        try:
            vals = fields_for(sset.name, src, ["T"])
            if "T" not in vals:
                raise ValueError("keine Temperatur")
            replace_internal(case_dir / "0" / sset.name / "T", vals["T"] + 273.15)
            done.append(sset.name)
        except Exception as exc:  # noqa: BLE001
            skipped.append(f"{sset.name} ({exc})")
    if done:
        say(f"CFD Studio: Startwerte aus {src_run.name} übernommen ({', '.join(done)}).\n")
    if skipped:
        say("CFD Studio: gleichförmige Startwerte für " + "; ".join(skipped) + ".\n")
    return done


def estimated_start_temperatures(setup: ChtSetup) -> dict[str, float]:
    """Geschätzte mittlere Temperatur (°C) je Bereich für den Start. Eine Flüssigkeit ändert ihre Temperatur wenig
    (Einlasswert), ein Gas liegt ein Stück zwischen seinem Einlass und den übrigen Fluiden; Festkörper liegen nahe
    der Flüssigkeit, weil sie viel besser kühlt als das Gas."""
    out = {}
    for f in setup.fluids:
        others = [g.t_inlet for g in setup.fluids if g is not f]
        out[f.name] = (f.t_inlet + 0.3 * (sum(others) / len(others) - f.t_inlet) if f.kind == "gas" and others
                       else f.t_inlet)
    liquid = [out[f.name] for f in setup.fluids if f.kind != "gas"]
    near = liquid or list(out.values())
    if near:
        for s in setup.solids:
            out[s.name] = sum(near) / len(near)
    return out


def _set_start_temperature(case_dir: Path, name: str, value: float) -> None:
    path = Path(case_dir) / "0" / name / "T"
    if not path.is_file():
        return
    text, n = re.subn(r"internalField\s+(?:non)?uniform\b[^;]*;", f"internalField   uniform {value + 273.15:.7g};",
                      path.read_text(encoding="utf-8"), count=1)
    if n:
        path.write_text(text, encoding="utf-8", newline="\n")


ENERGY_FAST_AFTER = 100         # Iterationen (nach dem vorsichtigen Anlauf), bis die Temperaturen schneller folgen
MAX_BALANCE_ERROR = 0.03        # Wärme an der Wand gegen Wärme aus Ein-/Austritt: vorher endet die Rechnung nicht


def _wall_heat_now(case_dir: Path, name: str) -> float | None:
    """Wandwärmestrom (W) eines Fluids aus der laufenden Rechnung (Summe über alle Wände, letzte Ausgabe)."""
    files = sorted((Path(case_dir) / "postProcessing" / name / f"{name}_whf").glob("*/wallHeatFlux.dat"),
                   key=lambda p: float(p.parent.name))
    if not files:
        return None
    rows = [line.split() for line in files[-1].read_text(encoding="utf-8", errors="replace").splitlines()
            if line.strip() and not line.startswith("#")]
    rows = [r for r in rows if len(r) == 5]
    return sum(float(r[4]) for r in rows if r[0] == rows[-1][0]) if rows else None


def heat_balance_error(case_dir: Path, setup: ChtSetup, hists: dict, wet: Iterable[str] = ()) -> float | None:
    """Größte Abweichung in der Wärmebilanz, bezogen auf den größten Wärmestrom: je Fluid Wandwärmestrom gegen
    m·c_p·ΔT, je Festkörper Zufluss gegen Abfluss. Solange die Temperaturen noch wandern oder ein Bauteil sich
    aufheizt, geht sie nicht auf, auch wenn sich der Druck längst nicht mehr ändert.
    ``wet``: kondensierende Gase. Ihr Wandwärmestrom enthält die Verdampfungswärme nicht; sie prüft
    ``condensation.convergence``. Kühlseite und Festkörper führen die ganze Wärme und zählen weiter mit.
    None: nicht vergleichbar (Strahlung, kein nennenswerter Wärmestrom, reine Strömung ohne Wärme)."""
    if setup.radiation != "off" or setup.isothermal():
        return None
    pairs = []
    for f in setup.fluids:
        if f.name in wet:
            continue
        q = hists.get(f.name, {}).get("heat_flow")
        wall = _wall_heat_now(case_dir, f.name)
        if q is None or not len(q[1]) or wall is None or f.periodic_pair or not f.is_classic_pair():
            continue
        pairs.append((float(q[1][-1]), wall))
    for s in setup.solids:                      # Zufluss über alle Flächen + eigene Wärmequelle = 0
        wall = _wall_heat_now(case_dir, s.name)
        if wall is not None and not getattr(setup, "fixed_temperatures", None):
            pairs.append((-setup.region_heat(s.name), wall))
    scale = max((abs(a) for a, _ in pairs), default=0.0)
    if scale < 1e-3:
        return None
    return max(abs(a - b) for a, b in pairs) / scale


def apply_start_temperatures(case_dir: Path, setup: ChtSetup, say: LineCallback) -> None:
    """Eigene Anfangswerte eintragen (nach :func:`initialize_from_run`, sonst würden sie überschrieben):
    Temperaturen für alle Fluide/Festkörper, je Fluidteilraum Temperatur und Geschwindigkeit. Alles andere
    bleibt aus Vorlauf oder letztem Lauf."""
    def set_t(name: str, value: float) -> None:
        _set_start_temperature(case_dir, name, value)

    for label, value, regions in (("Fluide", setup.t_start_fluid, setup.fluids),
                                  ("Festkörper", setup.t_start_solid, setup.solids)):
        if value is None:
            continue
        for r in regions:
            set_t(r.name, value)
        say(f"CFD Studio: eigene Starttemperatur {label}: {value:g} °C.\n")
    for f in setup.fluids:
        parts = []
        if f.t_start is not None:
            set_t(f.name, f.t_start)
            parts.append(f"{f.t_start:g} °C")
        if f.u_start is not None:
            set_initial_velocity(Path(case_dir) / "0" / f.name / "U", f.u_start)
            parts.append("v = (" + "; ".join(f"{float(x):g}" for x in f.u_start) + ") m/s")
        if parts:
            say(f"CFD Studio: Anfangswerte {f.name}: {', '.join(parts)}.\n")


WALL_PATCH_FILE = "wandpatches.txt"


def export_region_views(case_dir: Path, setup: ChtSetup, summary: dict | None = None,
                        on_line: LineCallback | None = None) -> list[str]:
    """Ergebnis eines OpenFOAM-CHT-Laufs je Bereich als eigenständigen Fall ablegen
    (``<Lauf>/<Bereich>/``), wie beim CFD-Studio-Löser: Netz, U, p (relativ zum Auslass, kinematisch
    mit der Bezugsdichte), T in °C; Festkörper ``0/T`` in °C. Damit funktionieren alle 3D-Darstellungen,
    Maximaltemperaturen, Temperaturverlauf und Bericht. Die Wandpatches der Fluide stehen in
    ``wandpatches.txt``."""
    from cfd_studio.solver.energy import _write_scalar

    case_dir = Path(case_dir)
    times = [t for t in foam_io.time_directories(case_dir) if t[0] > 0]
    if not times:
        return []
    tname, tdir = times[-1][1].name, times[-1][1]
    done = []
    fluids = {f.name: f for f in setup.fluids}
    for r in setup.region_names:
        src_poly = case_dir / "constant" / r / "polyMesh"
        if not (tdir / r / "T").exists() or not src_poly.exists():
            continue
        dst = case_dir / r
        shutil.copytree(src_poly, dst / "constant" / "polyMesh", dirs_exist_ok=True)
        (dst / "case.foam").touch()
        try:
            mesh = foam_io._read_polymesh(dst / "constant" / "polyMesh")
            tf = foam_io.read_field(tdir / r / "T")
        except (OSError, ValueError, IndexError) as exc:
            if on_line:
                on_line(f"CFD Studio: Darstellung {r} nicht übernommen ({exc}).\n")
            continue

        def patches(field, n_shift=0.0, scale=1.0):
            out = {}
            for patch, (_s, n) in mesh.patches.items():
                if n == 0:
                    continue
                try:
                    v = np.asarray(field.patch_value(patch), dtype=float)
                except (ValueError, KeyError, IndexError):
                    continue
                v = np.full(n, float(v)) if v.ndim == 0 else v
                if len(v) == n:
                    out[patch] = (v - n_shift) * scale
            return out
        t_int = np.asarray(tf.internal, dtype=float)
        if r in fluids:
            f = fluids[r]
            out_t = dst / tname
            out_t.mkdir(parents=True, exist_ok=True)
            _write_scalar(out_t, "T", "[0 0 0 1 0 0 0]", "Temperatur in °C", mesh, t_int - 273.15,
                          patches(tf, 273.15))
            for name in ("U", "k", "omega", "epsilon", "nut"):       # Startwerte für spätere Läufe
                if (tdir / r / name).exists():
                    shutil.copy2(tdir / r / name, out_t / name)
            rho = float(((summary or {}).get("fluids", {}).get(r, {}) or {}).get("density") or f.density or 1.0)
            if (tdir / r / "p").exists():
                pf = foam_io.read_field(tdir / r / "p")
                p_int = np.asarray(pf.internal, dtype=float)
                _write_scalar(out_t, "p", "[0 2 -2 0 0 0 0]", "Druck relativ zum Auslass, kinematisch (p/ρ_Bezug)",
                              mesh, (p_int - f.p_outlet) / rho, patches(pf, f.p_outlet, 1.0 / rho))
            walls = [n for n, (typ, nf) in read_boundary_dir(src_poly).items()
                     if typ in ("wall", "mappedWall") and nf > 0]
            (dst / WALL_PATCH_FILE).write_text("\n".join(walls) + "\n", encoding="utf-8", newline="\n")
        else:
            (dst / "0").mkdir(parents=True, exist_ok=True)
            _write_scalar(dst / "0", "T", "[0 0 0 1 0 0 0]", "Temperatur in °C", mesh, t_int - 273.15,
                          patches(tf, 273.15))
            if summary is not None:
                summary.setdefault("solids", {})[r] = {
                    "temperature_min": float(t_int.min()) - 273.15, "temperature_max": float(t_int.max()) - 273.15,
                    "temperature_mean": float(t_int.mean()) - 273.15, "n_cells": int(len(t_int))}
        done.append(r)
    if on_line and done:
        on_line(f"CFD Studio: Darstellungen je Bereich abgelegt ({', '.join(done)}).\n")
    return done


def of_resume_state(case_dir: Path) -> tuple[int, float] | None:
    """(Prozesszahl, letzte gespeicherte Iteration) eines abgebrochenen OpenFOAM-Laufs, sonst None (auch
    wenn er divergiert ist: von dort führt kein Weg zurück).
    Zerlegt: ``processorN/<Zeit>``; seriell: Zeitordner im Fall selbst (Fall muss geschrieben sein)."""
    case_dir = Path(case_dir)
    if run_diverged(case_dir):
        return None

    procs = sorted(case_dir.glob("processor[0-9]*"))
    if not procs and not (case_dir / "system" / "controlDict").exists():
        return None
    dirs = [_time_folders(d) for d in procs or [case_dir]]
    for t in sorted(set.intersection(*(set(d) for d in dirs)), reverse=True):
        if all(_time_complete(d[t], root / "0") for d, root in zip(dirs, procs or [case_dir])):
            return max(len(procs), 1), t
    return None


def _time_folders(d: Path) -> dict[float, Path]:
    try:
        return {t: Path(p) for t, p in foam_io.time_directories(d) if t > 0}
    except OSError:
        return {}


RESTART_FIELDS = {"T", "H2O", "p", "p_rgh", "U", "k", "omega", "epsilon", "nut", "alphat"}


def _time_complete(folder: Path, start: Path) -> bool:
    """Ist der Zwischenstand vollständig geschrieben? (Abbruch mitten im Schreiben: Dateien fehlen oder sind
    abgeschnitten.) Maßstab sind die Felder im Startordner ``0``; OpenFOAM beendet jede Datei mit ``// *** //``."""
    needed = {p.relative_to(start) for p in start.glob("*/*") if p.name in RESTART_FIELDS} if start.is_dir() else set()
    optional = {p.relative_to(folder) for p in [*folder.glob("*/phi"), folder / "uniform" / "time"] if p.is_file()}
    for rel in needed | optional:
        try:
            with open(folder / rel, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 200))
                if not f.read().rstrip().endswith(b"* //"):
                    return False
        except OSError:
            return False
    return True


def drop_incomplete_times(case_dir: Path, t_resume: float) -> None:
    """Halb geschriebene Zwischenstände nach ``t_resume`` entfernen, sonst startet OpenFOAM von dort."""
    case_dir = Path(case_dir)
    for d in sorted(case_dir.glob("processor[0-9]*")) or [case_dir]:
        for t, folder in _time_folders(d).items():
            if t > t_resume:
                shutil.rmtree(folder)


def openfoam_start_values(geo, geo_dir: Path, setup: ChtSetup, mesh_dir: Path, run_dir: Path, runner: CaseRunner,
                          on_line: LineCallback | None, n_processes: int, init: Path | None) -> Path | None:
    """Lauf, aus dem OpenFOAM startet. Aus der Ruhe schaukelt sich OpenFOAM bei großem Gasdurchsatz auf (Absturz).
    Deshalb rechnet OpenFOAM (simpleFoam) zuerst nur die Strömung jedes Fluids; die Temperaturen schätzt
    :func:`estimated_start_temperatures`.
    ``init``: passender früherer Lauf (oder None). Liefert ``init`` oder den neuen Vorlauf ``run_dir/startwerte``.
    Mit Kondensation zählt als früherer Lauf nur einer von OpenFOAM."""
    from cfd_studio.solver.condensation import PRERUN_FILE, is_openfoam_run

    if init is not None and (not setup.condensation or is_openfoam_run(init)):
        return Path(init)
    if not all(f.is_classic_pair() for f in setup.fluids):     # simpleFoam-Vorlauf kann das nicht: vorsichtiger Anlauf
        return None
    start = Path(run_dir) / "startwerte"
    start.mkdir(parents=True, exist_ok=True)
    pre = _own_prerun_setup(setup)
    if on_line:
        on_line("CFD Studio: zuerst nur die Strömung mit OpenFOAM (Startwerte) …\n")
    flows = run_cht(geo, geo_dir, pre, mesh_dir, start, runner, on_line, n_processes=n_processes, max_passes=1,
                    flows_only=True)["fluids"]
    for name, fl in flows.items():
        if fl["status"] == "diverged":                    # unbrauchbar: dieses Fluid startet gleichförmig
            shutil.rmtree(start / name, ignore_errors=True)
    (start / PRERUN_FILE).write_text(json.dumps({"solver": "simpleFoam"}), encoding="utf-8", newline="\n")
    return start if any(fl["status"] != "diverged" for fl in flows.values()) else None


def _finish_condensation(summary: dict, setup: ChtSetup, say: LineCallback) -> None:
    """Energiebilanz über das ganze Modell ergänzen und melden, ob die Kondensation eingeschwungen ist."""
    from cfd_studio.solver import condensation as kond

    flows = summary.get("wall_heat_flows") or {}
    for gas in kond.condensing_fluids(setup):
        # wallHeatFlux auf der Gasseite enthält nur die Leitung; die Festkörperseite den ganzen Wärmestrom
        # (mit Verdampfungswärme) – fürs Wärmeflussdiagramm diesen auch auf der Gasseite führen
        for patch in flows.get(gas, {}):
            solid = patch.split("_to_", 1)[1] if "_to_" in patch else ""
            if (other := f"{solid}_to_{gas}") in flows.get(solid, {}):
                flows[gas][patch] = -flows[solid][other]
    open_gases = []
    for gas, c in summary.get("condensation", {}).items():
        error = kond.system_balance_error(summary, setup, gas)
        if error is not None:
            c["energy_balance_error"] = error
            c["converged"] = bool(c["converged"] and error < 0.01)
        if not c["converged"]:
            open_gases.append(gas)
    missing = [g for g in kond.condensing_fluids(setup) if g not in summary.get("condensation", {})]
    note = kond.NOT_MODELLED
    if open_gases or missing or summary.get("diverged"):
        note = f"Kondensation nicht konvergiert ({', '.join(open_gases + missing) or 'abgebrochen'}). " + note
        say(f"Warnung: {note}\n")
    summary["condensation_note"] = note


def run_cht_openfoam(geo: ChtGeometry, setup: ChtSetup, mesh_dir: Path, case_dir: Path, runner: CaseRunner,
                     on_line: LineCallback | None = None, n_processes: int = 1,
                     init_from: Path | None = None, resume: bool = False, stop_on_goals: bool = True) -> dict:
    """Gekoppelte Rechnung mit OpenFOAM ``chtMultiRegionSimpleFoam`` auf dem gemeinsamen Netz.

    ``init_from``: Lauf des CFD-Studio-Lösers auf demselben Netz – seine Felder sind die Startwerte
    (:func:`initialize_from_run`), die Rechnung konvergiert dann deutlich schneller. Mit Kondensation werden
    nur Läufe von OpenFOAM übernommen (siehe solver/condensation.py und die Bibliothek in solver/foam_lib).

    Stoffwerte temperaturabhängig (Gas: ideales Gas, Sutherland), Kopplung über
    ``turbulentTemperatureCoupledBaffleMixed``. Auswertung über Function Objects
    (massenstromgewichtete Temperaturen und Drücke an Ein- und Auslässen)."""
    from cfd_studio.solver import condensation as kond
    from cfd_studio.solver.cht_case import (STARTUP_ITERATIONS, _control_dict, damp_gas_density, speed_up_energy,
                                            switch_to_normal_numerics, temperature_limits, write_region_cases)

    say = on_line or (lambda s: None)
    mesh_dir, case_dir = Path(mesh_dir), Path(case_dir)
    case_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    setup = meshed_setup(setup, mesh_dir, say)
    _require_conditions(setup)
    _require_openings(mesh_dir, setup)
    if bad := kond.problems(setup):
        raise ValueError("; ".join(bad))
    wet = list(kond.condensing_fluids(setup))
    if wet and init_from is not None and not resume and not kond.is_openfoam_run(init_from):
        say("CFD Studio: Kondensation – Startwerte aus dem CFD-Studio-Löser werden nicht übernommen "
            "(Kaltstart).\n")
        init_from = None
    # Fortsetzen (z. B. nach Abbruch): Zwischenstand vorhanden → ab letztem Zeitschritt weiter, mit der
    # Prozesszahl, mit der der Fall zerlegt wurde
    state = of_resume_state(case_dir) if resume else None
    resume = state is not None
    if resume:
        n_processes = state[0]
        drop_incomplete_times(case_dir, state[1])
        say(f"CFD Studio: Fortsetzen ab Iteration {state[1]:g} ({n_processes} Prozess"
            f"{'e' if n_processes > 1 else ''}) …\n")
        had = any((case_dir / "0" / f.name / "H2O").exists() for f in setup.fluids)
        if had != bool(wet):
            raise ValueError("Die Kondensation wurde seit dem abgebrochenen Lauf ein- bzw. ausgeschaltet – "
                             "bitte neu rechnen statt fortsetzen.")
        damp_gas_density(case_dir, setup)
    library = None
    if wet:                       # früh bauen: ohne Compiler scheitert der Lauf vor dem Fallaufbau
        from cfd_studio.solver.foam_lib import ensure_library

        library = ensure_library(runner, case_dir, on_line)
    for r in ([] if resume else setup.region_names):
        src = mesh_dir / "constant" / r / "polyMesh"
        dst = case_dir / "constant" / r / "polyMesh"
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst)
    (case_dir / "system").mkdir(parents=True, exist_ok=True)
    for name in ("fvSchemes", "fvSolution"):
        shutil.copy2(mesh_dir / "system" / name, case_dir / "system" / name)
    setup = ChtSetup.from_dict({**setup.to_dict(), "n_processes": n_processes})
    # ohne Startwerte oder mit eigener Anfangsgeschwindigkeit: vorsichtiger Anlauf, dann normal
    gentle = not resume and (init_from is None or any(f.u_start is not None for f in setup.fluids))
    if not resume:
        if face_targets(setup):                     # Bedingungen je Fläche: Ränder der Netzkopie teilen
            (case_dir / "system" / "controlDict").write_text(_control_dict(setup), encoding="utf-8", newline="\n")
            write_setup = split_walls(case_dir, setup, _face_triangles(mesh_dir), runner, on_line)
        else:
            write_setup = setup
        write_setup = distribute_heat_flow(case_dir, write_setup)
        write_region_cases(case_dir, write_setup, gentle=gentle)
        for name, value in estimated_start_temperatures(setup).items():      # Felder aus einem Lauf gehen danach vor
            _set_start_temperature(case_dir, name, value)
        if init_from is not None:
            initialize_from_run(case_dir, setup, init_from, on_line, runner)
        apply_start_temperatures(case_dir, setup, say)
        if setup.porous or setup.porous_media or setup.internal_fans:
            # topoSet bricht ohne controlDict ab; sie wird unten erneut (gleich) geschrieben
            (case_dir / "system" / "controlDict").write_text(_control_dict(setup), encoding="utf-8", newline="\n")
            _apply_region_zones(case_dir, geo, setup, runner, on_line)
    cond = kond.case_info(case_dir, setup, library) if wet else None
    for gas in wet:
        if walls := kond.outer_gas_walls(case_dir, setup, gas):
            say(f"CFD Studio: Hinweis – an den Gaswänden ohne Festkörper ({', '.join(walls)}) wird keine "
                "Kondensation gerechnet.\n")
    ctrl = _control_dict(setup, cond)
    if resume:
        ctrl = re.sub(r"startFrom\s+\w+;", "startFrom       latestTime;", ctrl)
    (case_dir / "system" / "controlDict").write_text(ctrl, encoding="utf-8", newline="\n")
    _write_flow_direction(case_dir, geo, setup)
    (case_dir / "case.foam").touch()
    say("CFD Studio: OpenFOAM chtMultiRegionSimpleFoam …\n")
    from cfd_studio.solver import goals as gl
    from cfd_studio.solver.openfoam_manager import request_write_now

    goal_list = setup.active_goals()
    if setup.isothermal():        # Wärmestrom ist null: seine relative Schwankung sagt nichts aus
        goal_list = [replace(g, convergence=False) if g.quantity == "heat_flow" else g for g in goal_list]
    fast_at = (STARTUP_ITERATIONS if gentle else 0) + ENERGY_FAST_AFTER
    min_it = max(800 if setup.pressure_driven() else 200, 0 if resume else fast_at + 100)
    if wet:                       # sonst endete der Lauf über die Zielgrößen noch trocken
        min_it = max(min_it, kond.required_iterations(setup))
    watch = kond.TemperatureWatch(temperature_limits(setup)) if wet else None
    counter = {"it": 0, "last": 0, "stopped": False, "t_start": time.perf_counter()}
    m_end = re.search(r"endTime\s+([\d.eE+-]+);", (case_dir / "system" / "controlDict").read_text(encoding="utf-8"))
    end_time = float(m_end.group(1)) if m_end else float(setup.iterations)

    def progress(line: str) -> None:        # Fortschrittsbalken mit Restzeit aus der Iterationszahl
        try:
            t_now = float(line.split("=", 1)[1])
        except ValueError:
            return
        counter.setdefault("t_first", t_now)
        if counter["it"] % 10 != 1 or end_time <= 0:
            return
        done = max(t_now - counter["t_first"], 1.0)
        per_it = (time.perf_counter() - counter["t_start"]) / done if counter["it"] > 1 else 1.0
        step = min(10.0, max(end_time - t_now, 0.0))
        _stage(say, min(t_now / end_time, 1.0), min((t_now + step) / end_time, 1.0), max(per_it * step, 0.5),
               f"OpenFOAM, Iteration {t_now:g} von {end_time:g}")

    def abort(why: str) -> None:
        counter["diverged"] = why
        counter["stopped"] = request_write_now(case_dir)
        say(f"CFD Studio: Rechnung unphysikalisch ({why}) – wird abgebrochen.\n")

    def condensation_check() -> str | None:          # Festkörpertemperaturen und Bilanzdatei
        for s in setup.solids:
            d = _dat_columns(list((case_dir / "postProcessing" / s.name / f"{s.name}_tminmax")
                                  .glob("*/fieldMinMax.dat")))
            if d is not None and "min(T)" in d[1] and "max(T)" in d[1]:
                why = watch.solid(s.name, float(d[1]["min(T)"][-1]), float(d[1]["max(T)"][-1]), counter["it"])
                if why:
                    return why
        for gas in wet:
            if why := kond.nonfinite(kond.read_balance(case_dir, gas)):
                return f"{gas}: {why}"
        return None

    def condensation_converged() -> bool:
        return all(kond.convergence(kond.read_balance(case_dir, gas), setup, setup.analysis_window)[0]
                   for gas in wet)

    def feed(line: str) -> None:            # Zielgrößen während der Rechnung prüfen (wie SolidWorks „Goals“)
        if on_line:
            on_line(line)
        if watch is not None and not counter.get("diverged"):
            if why := watch.feed(line, counter["it"]):
                abort(why)
        if line.startswith("Time ="):
            counter["it"] += 1
            progress(line)
            if gentle and counter["it"] == STARTUP_ITERATIONS:
                switched = switch_to_normal_numerics(case_dir)
                if switched:
                    say(f"CFD Studio: Anlauf beendet – normale Einstellungen ({', '.join(switched)}).\n")
            if counter["it"] == fast_at:
                faster = speed_up_energy(case_dir, setup)
                if faster:
                    say(f"CFD Studio: Strömung steht – Temperaturen folgen ab jetzt schneller ({', '.join(faster)}).\n")
            if not counter["stopped"] and counter["it"] - counter.get("div_last", 0) >= 20:
                counter["div_last"] = counter["it"]
                try:
                    why = of_divergence(of_cht_histories(case_dir, setup))
                except Exception:  # noqa: BLE001
                    why = None
                if why:
                    counter["diverged"] = why
                    counter["stopped"] = request_write_now(case_dir)
                    say(f"CFD Studio: Rechnung divergiert ({why}) – wird abgebrochen. Abhilfe: Netz feiner, "
                        "Massenstrom kleiner oder eigene Startwerte vorgeben.\n")
            if watch is not None and not counter.get("diverged") and counter["it"] % 20 == 0:
                try:
                    why = condensation_check()
                except (OSError, ValueError, KeyError, IndexError):
                    why = None
                if why:
                    abort(why)
            if (stop_on_goals and setup.stop_on_goals and not counter["stopped"]
                    and counter["it"] - counter["last"] >= 50):
                counter["last"] = counter["it"]
                try:
                    hists = of_cht_histories(case_dir, setup)
                    ok = gl.all_converged(goal_list, hists, min_it, setup.analysis_window)
                    if ok and wet:
                        ok = condensation_converged()
                    err = heat_balance_error(case_dir, setup, hists, wet) if ok else None
                    if err is not None and err > MAX_BALANCE_ERROR:
                        ok = False
                        if not counter.get("balance_told"):
                            counter["balance_told"] = True
                            say(f"CFD Studio: Zielgrößen sind stabil, die Energiebilanz ist aber erst auf {err * 100:.1f} % "
                                f"geschlossen (Grenze {MAX_BALANCE_ERROR * 100:.0f} %) – es wird weitergerechnet.\n")
                except Exception:  # noqa: BLE001
                    ok = False
                if ok:
                    counter["stopped"] = request_write_now(case_dir)
                    say(f"CFD Studio: Zielgrößen konvergiert nach {counter['it']} Iterationen – Rechnung wird "
                        "beendet.\n")

    if n_processes > 1:
        if not resume:
            runner.run_step(case_dir, ["decomposePar", "-allRegions", "-force"], "decomposePar", on_line)
        runner.run_step(case_dir, runner.backend.mpirun(n_processes) + ["chtMultiRegionSimpleFoam", "-parallel"],
                        "chtMultiRegionSimpleFoam", feed)
        runner.run_step(case_dir, ["reconstructPar", "-allRegions", "-latestTime"], "reconstructPar", on_line)
    else:
        runner.run_step(case_dir, ["chtMultiRegionSimpleFoam"], "chtMultiRegionSimpleFoam", feed)

    summary = {"diverged": counter.get("diverged"),
               "wall_time_s": time.perf_counter() - t0, "setup": setup.to_dict(), "solver": "chtMultiRegionSimpleFoam",
               "mesh_islands": (mesh_info(mesh_dir) or {}).get("islands") or [],
               "fluids": {}, "solids": {}, "interfaces": [], "materials": {s.name: material_label(s.material)
                                                                       for s in setup.solids}}
    from cfd_studio.solver.cht_case import gas_properties

    if counter["it"] < 10 and not any(_fo_value(case_dir, f.name, f"{f.name}_{end}") for f in setup.fluids
                                      for end in ("inlet", "outlet")):
        raise RuntimeError("Die Rechnung wurde beendet, bevor es Messwerte gab (erst nach etwa 10 Iterationen). "
                           "Der Stand ist gespeichert: Rechnung fortsetzen.")
    for f in setup.fluids:
        t_in, p_in = (_fo_value(case_dir, f.name, f"{f.name}_inlet") + [math.nan, math.nan])[:2]
        t_out, p_out = (_fo_value(case_dir, f.name, f"{f.name}_outlet") + [math.nan, math.nan])[:2]
        q_in = (_fo_value(case_dir, f.name, f"{f.name}_inlet_flow") + [math.nan])[0]
        m = abs(q_in)                                   # phi ist bei kompressiblen Lösern Massenstrom (kg/s)
        per_opening = opening_values(case_dir, f) if f.openings is not None else None
        if per_opening and not f.is_classic_pair():     # Bilanz über alle Öffnungen
            m_all, a, b = opening_balance([v["mass_flow"] for v in per_opening.values()],
                                          [v["temperature"] for v in per_opening.values()])
            m, t_in, t_out = float(m_all), float(a) + 273.15, float(b) + 273.15
        if not m > 1e-7:            # stehendes Fluid (z. B. Pumpe aus, nur Auftrieb): keine Mischtemperatur
            t_out, m = math.nan, 0.0
        t_mean = 0.5 * (t_in + t_out) - 273.15
        cp = (fluid_properties(f, t_mean).cp if f.table or (f.kind == "gas" and f.fuel and f.fuel != "custom") else
              gas_properties(t_mean)[0] if f.kind == "gas" and not f.medium else f.cp)
        q = m * cp * (t_out - t_in)
        summary["fluids"][f.name] = {
            "kind": f.kind, "t_mean_properties": t_mean, "status": "openfoam", "iterations": setup.iterations,
            "inlet_temperature": t_in - 273.15, "outlet_temperature": t_out - 273.15, "heat_flow": q,
            "balance_error": 0.0, "wall_temperature_mean": math.nan, "wall_temperature_max": math.nan,
            "pressure_drop_total": math.nan, "pressure_drop_static": p_in - p_out, "mass_flow": m,
            "flow_rate": math.nan, "mass_imbalance": math.nan, "max_velocity": math.nan, "reynolds": math.nan,
            "density": (f.p_outlet / (287.05 * (t_mean + 273.15))) if f.kind == "gas" else f.density,
        }
        if per_opening is not None:
            summary["fluids"][f.name]["openings"] = per_opening
    lat = {}
    if wet:                       # Wärme und Mengen aus der Bilanz der Bibliothek, nicht aus m·c_p·ΔT
        summary["condensation"] = {}
        for gas in wet:
            balance = kond.read_balance(case_dir, gas)
            if not balance:
                say(f"Warnung: keine Kondensationsbilanz für {gas} (Rechnung zu früh beendet?).\n")
                continue
            c = summary["condensation"][gas] = kond.gas_summary(balance, setup)
            summary["fluids"][gas]["heat_flow"] = -kond.heat_to_walls(c)
            summary["fluids"][gas]["latent_heat"] = lat[gas] = c["latent_heat"]
    fl = summary["fluids"]
    if len(fl) == 2:
        hot, cold = sorted(fl, key=lambda n: fl[n]["inlet_temperature"], reverse=True)
        summary.update(hot=hot, cold=cold, heat_flow=fl[cold]["heat_flow"],
                       balance_error=abs(fl[cold]["heat_flow"] + fl[hot]["heat_flow"])
                       / max(abs(fl[cold]["heat_flow"]), 1e-9))
        caps = {n: abs(fl[n]["heat_flow"] + lat.get(n, 0.0))      # nur fühlbare Wärme für Kapazitätsstrom/NTU
                / max(abs(fl[n]["outlet_temperature"] - fl[n]["inlet_temperature"]), 1e-9) for n in fl}
        dt = fl[hot]["inlet_temperature"] - fl[cold]["inlet_temperature"]
        summary["effectiveness"] = fl[cold]["heat_flow"] / (min(caps.values()) * dt) if dt > 0 else None
    try:
        hists = of_cht_histories(case_dir, setup)
        for n, h in hists.items():                       # Endwerte aus den Function Objects
            if n in summary["fluids"] and "dp_total" in h and len(h["dp_total"][1]):
                summary["fluids"][n]["pressure_drop_total"] = float(h["dp_total"][1][-1])
            if n in summary["fluids"] and "v_max" in h and len(h["v_max"][1]):
                summary["fluids"][n]["max_velocity"] = float(h["v_max"][1][-1])
            done = max((float(x[0][-1]) for x in h.values() if len(x[0])), default=0.0)
            if n in summary["fluids"] and done > 0:      # gerechnete Iterationen, nicht die eingestellte Grenze
                summary["fluids"][n]["iterations"] = int(done)
        window = setup.analysis_window
        summary["goals"] = [e for n, h in hists.items()
                            for e in gl.summarize([g for g in goal_list if g.fluid == n], h, window)]
        summary["goals"] = with_equations(summary["goals"], setup.equation_goals)
        summary["goals_stopped"] = counter["stopped"]
    except Exception:  # noqa: BLE001
        pass
    try:                                  # Wandwärmeströme je Bereich/Patch aus dem Function Object wallHeatFlux
        from cfd_studio.postprocessing.cht_results import of_wall_heat_flows

        summary["wall_heat_flows"] = of_wall_heat_flows(case_dir, setup.region_names)
    except Exception:  # noqa: BLE001 – Zusatzauswertung
        pass
    if wet:
        _finish_condensation(summary, setup, say)
    try:                              # 3D-Darstellungen, Maximaltemperaturen und Bericht wie beim eigenen Löser
        export_region_views(case_dir, setup, summary, on_line)
    except Exception as exc:  # noqa: BLE001 – Auswertung der Kennwerte bleibt erhalten
        say(f"CFD Studio: Darstellungen je Bereich nicht erzeugt ({exc}).\n")
    (case_dir / RESULT_FILE).write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=float),
                                        encoding="utf-8", newline="\n")
    return summary
