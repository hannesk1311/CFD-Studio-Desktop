"""Arbeitsablauf für importierte STEP-Geometrien.

    STEP → Flächenzuordnung → Netz (snappyHexMesh) → Rechnung → Auswertung

Das Netz wird einmal im Projektordner ``mesh/`` erzeugt und für jede
Rechnung in den Laufordner kopiert. Ob es noch zur Geometrie und zu den
Netzeinstellungen passt, zeigt eine Prüfsumme (:func:`mesh_signature`).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from cfd_studio.core.validation_manager import (
    REPORT_FILE, TOL_MASS, Check, ValidationReport, _json_default,
)
from cfd_studio.geometry.cad_import import StepGeometry
from cfd_studio.meshing.mesh_quality import MeshQuality, assess, parse_check_mesh, parse_layer_coverage
from cfd_studio.meshing.mesh_settings import SnappySettings
from cfd_studio.meshing.snappy import BACKGROUND_PATCH, write_mesh_files
from cfd_studio.physics.models import (
    FlowSettings, Issue, PipeSetup, Severity, TurbulenceModel, check_flow, has_errors,
)
from cfd_studio.physics.thermal import check_thermal
from cfd_studio.postprocessing.case_results import GeneralResults, GoalHistory, evaluate_case, goal_history
from cfd_studio.solver import case_generator as cg
from cfd_studio.solver.energy import solve_energy
from cfd_studio.solver.openfoam_manager import CaseRunner, LineCallback, OpenFOAMError

MESH_META = "cfdstudio_mesh.json"
TOL_ENERGY = 0.01   # Energiebilanz Wand ↔ ṁ·c_p·ΔT
TOL_GAS_DP = 0.05   # Gase: Δp/p_abs < 5 % → Dichteänderung < 5 %


def mesh_signature(step_file: Path, roles: dict[int, str], settings: SnappySettings) -> str:
    """Prüfsumme über STEP-Inhalt, Flächenzuordnung und Netzeinstellungen."""
    h = hashlib.sha256(Path(step_file).read_bytes())
    h.update(json.dumps({str(k): v for k, v in sorted(roles.items())}, sort_keys=True).encode())
    h.update(json.dumps(settings.to_dict(), sort_keys=True).encode())
    return h.hexdigest()[:16]


_SURFACE_CACHE: dict[tuple[str, float], object] = {}


def _closed_surface(geometry: StepGeometry):
    """Geschlossene Oberfläche (PyVista) mit Rolle je Dreieck, zwischengespeichert."""
    import pyvista as pv

    key = (str(geometry.path), Path(geometry.path).stat().st_mtime)
    if key not in _SURFACE_CACHE:
        tris = geometry.surface(size=geometry.diameter / 12.0)
        pts = np.concatenate([v.reshape(-1, 3) for v in tris.values() if len(v)])
        n = len(pts) // 3
        faces = np.column_stack([np.full(n, 3), np.arange(3 * n).reshape(n, 3)]).ravel()
        surf = pv.PolyData(pts, faces)
        surf.cell_data["wall"] = np.concatenate(
            [np.full(len(v), name == "wall") for name, v in tris.items() if len(v)])
        _SURFACE_CACHE[key] = surf.clean()
    return _SURFACE_CACHE[key]


def _region_overlap(geometry: StepGeometry, region, n: int = 4000) -> tuple[float, float]:
    """Fluidvolumen und Wandfläche innerhalb eines Bereichs (Stichprobe)."""
    import pyvista as pv

    surf = _closed_surface(geometry)
    lo, hi = map(np.array, region.bounds())
    glo, ghi = geometry.bounds()
    lo, hi = np.maximum(lo, glo), np.minimum(hi, ghi)
    if np.any(hi <= lo):
        return 0.0, 0.0
    rng = np.random.default_rng(1)
    pts = lo + rng.random((n, 3)) * (hi - lo)
    inside_region = region.contains(pts)
    if not inside_region.any():
        return 0.0, 0.0
    probe = pv.PolyData(pts[inside_region])
    if hasattr(probe, "select_interior_points"):
        sel = probe.select_interior_points(surf, check_surface=False)["selected_points"]
    else:  # ältere PyVista-Versionen
        sel = probe.select_enclosed_points(surf, check_surface=False)["SelectedPoints"]
    frac = float(np.mean(sel)) * inside_region.mean()
    volume = frac * float(np.prod(hi - lo))
    centres = np.asarray(surf.cell_centers().points)
    areas = np.asarray(surf.compute_cell_sizes(length=False, volume=False)["Area"])
    wall = np.asarray(surf.cell_data["wall"]).astype(bool)
    area_in = float(areas[wall & region.contains(centres)].sum())
    return volume, area_in


def estimate_cells(geometry: StepGeometry, settings: SnappySettings) -> int:
    """Grobe Zellzahlschätzung (am 90°-Bogen kalibriert, ±20 %).

    Kern: Volumen/Grundzelle³. Wand: Wandfläche/Wandzelle² × (Grenzschichtlagen
    + 2,2). Lokale Netze ersetzen in ihrem Bereich grobe durch feine Zellen;
    bei Bereichen wird der vom Fluid ausgefüllte Anteil über das Volumen
    abgeschätzt.
    """
    d = geometry.diameter
    h = settings.base_cell_size(d)
    hw = settings.wall_cell_size(d)
    layer_factor = settings.n_layers + 2.2
    wall_area = sum(f.area for f in geometry.model.faces if geometry.roles.get(f.tag, "wall") == "wall")
    v_fluid = geometry.model.volume
    total = v_fluid / h**3 + wall_area / hw**2 * layer_factor
    for r in settings.refinements:
        hl = settings.cell_size_at(d, r.level)
        if r.kind == "faces":
            area = sum(f.area for f in geometry.model.faces if f.tag in r.faces)
            band = area * r.distance_cells * hl
            total += band / hl**3 + max(0.0, area / hl**2 - area / hw**2) * layer_factor
        else:
            v_in, area_in = _region_overlap(geometry, r)
            total += max(0.0, v_in / hl**3 - v_in / h**3)
            total += max(0.0, area_in / hl**2 - area_in / hw**2) * layer_factor
    return int(total)


def flow_setup(geometry: StepGeometry, flow: FlowSettings) -> PipeSetup:
    return flow.to_setup(geometry.diameter, geometry.inlet_area, geometry.characteristic_length)


def flow_issues(geometry: StepGeometry, flow: FlowSettings, settings: SnappySettings) -> list[Issue]:
    try:
        setup = flow_setup(geometry, flow)
    except ValueError as exc:
        return [Issue(Severity.ERROR, "invalid_input", str(exc))]
    return check_flow(setup, settings.first_layer_thickness(geometry.diameter)) + thermal_issues(setup, flow)


def thermal_issues(setup, flow: FlowSettings) -> list[Issue]:
    """Prüfungen zur Wärmeübertragung (leer, wenn sie ausgeschaltet ist)."""
    th = flow.thermal
    if th is None:
        return []
    fl = flow.fluid
    dt = None
    if th.wall_mode == "heat_flux" and fl.has_thermal_data:
        # Abschätzung Wand−Fluid über Nu (laminar 4,36, turbulent Dittus-Boelter)
        re = setup.reynolds
        nu_est = 4.36 if re < 2300 else 0.023 * re**0.8 * fl.prandtl**0.4
        dt = th.wall_heat_flux * setup.diameter / (fl.conductivity * nu_est)
    issues = check_thermal(fl, th, setup.diameter, setup.inlet_velocity, dt)
    if setup.wall_roughness > 0 and setup.resolved_turbulence is not TurbulenceModel.LAMINAR:
        issues.append(Issue(Severity.INFO, "roughness_heat",
                            "Raue Wand: Die thermische Wandfunktion (Jayatilleke) gilt für glatte Wände – der "
                            "berechnete Wärmeübergang ist bei rauen Wänden eher eine Untergrenze."))
    return issues


def convergence_check(log, goals: GoalHistory) -> Check:
    """Konvergenz über Residuen oder – wie in SolidWorks Flow – über die
    Stabilität der Zielgröße Druckverlust."""
    goal_txt = ""
    if len(goals.pressure_drop) >= 3:
        goal_txt = (f"; Druckverlust über die letzten {int(goals.iterations[-1] - goals.iterations[-3])} "
                    f"Iterationen ±{goals.variation / 2:.2%}")
    if log.status == "converged":
        return Check("convergence", True, 1.0, 1.0, "Residuen-Zielwerte erreicht" + goal_txt)
    if log.status == "diverged":
        return Check("convergence", False, float("inf"), 0.01,
                     "Rechnung divergiert (Kontinuitätsfehler wächst dauerhaft). Abhilfe: Netzqualität prüfen, "
                     "gröberes Netz oder Geschwindigkeits-/Volumenstromvorgabe statt Druck verwenden.")
    if getattr(log, "goals_converged", False):
        worst = max(log.final_residuals().items(), key=lambda kv: kv[1], default=("–", 0.0))
        return Check("convergence", True, 0.0, 0.01,
                     f"Zielgrößen (Δp_t, mittlere Geschwindigkeit) im Analysefenster stabil – Rechnung über "
                     f"die Zielgrößen beendet; Residuen max. {worst[0]} {worst[1]:.1e}")
    if log.status == "max_iterations" and goals.stable:
        worst = max(log.final_residuals().items(), key=lambda kv: kv[1], default=("–", 0.0))
        return Check("convergence", True, goals.variation, 0.01,
                     f"Zielgröße stabil{goal_txt}; Residuen stagnieren (max. {worst[0]} {worst[1]:.1e})")
    return Check("convergence", False, goals.variation, 0.01,
                 f"Solverstatus: {log.status}" + (goal_txt or "; zu wenige Zwischenstände"))


def refinement_issues(model, settings: SnappySettings) -> list[Issue]:
    """Lokale Netze prüfen: Flächen vorhanden, Bereiche treffen die Geometrie."""
    issues = []
    tags = {f.tag for f in model.faces}
    lo, hi = map(np.array, model.bounds)
    for r in settings.refinements:
        if r.kind == "faces":
            missing = sorted(set(r.faces) - tags)
            if missing:
                issues.append(Issue(Severity.ERROR, "refinement_faces",
                                    f"Lokales Netz „{r.label}“: Flächen {missing} gibt es in der Geometrie nicht."))
            continue
        rlo, rhi = map(np.array, r.bounds())
        if np.any(rhi < lo) or np.any(rlo > hi):
            issues.append(Issue(Severity.WARNING, "refinement_outside",
                                f"Lokales Netz „{r.label}“ liegt vollständig außerhalb der Geometrie und "
                                "hat keine Wirkung."))
    if settings.refinements:
        top = max(r.level for r in settings.refinements)
        issues.append(Issue(Severity.INFO, "refinement",
                            f"{len(settings.refinements)} lokale(s) Netz(e), höchste Stufe {top}."))
    return issues


@dataclass
class MeshResult:
    quality: MeshQuality
    issues: list[Issue]
    signature: str
    wall_time_s: float

    @property
    def ok(self) -> bool:
        return not has_errors(self.issues)


def _mesh_meta(mesh_dir: Path) -> dict:
    try:
        return json.loads((Path(mesh_dir) / MESH_META).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def read_mesh_result(mesh_dir: Path) -> MeshResult | None:
    meta = Path(mesh_dir) / MESH_META
    if not meta.exists():
        return None
    data = json.loads(meta.read_text(encoding="utf-8"))
    q = MeshQuality(**data["quality"])
    return MeshResult(q, assess(q), data["signature"], data.get("wall_time_s", 0.0))


def generate_mesh(
    geometry: StepGeometry,
    settings: SnappySettings,
    mesh_dir: Path,
    runner: CaseRunner,
    on_line: LineCallback | None = None,
) -> MeshResult:
    """Netz im Ordner ``mesh_dir`` neu erzeugen und bewerten."""
    mesh_dir = Path(mesh_dir)
    if mesh_dir.exists():
        shutil.rmtree(mesh_dir)
    (mesh_dir / "system").mkdir(parents=True)
    (mesh_dir / "constant").mkdir()
    dummy = PipeSetup(diameter=geometry.diameter, length=1.0, fluid=FlowSettings().fluid, inlet_velocity=1.0)
    (mesh_dir / "system" / "controlDict").write_text(cg.control_dict(dummy, runner.backend.dialect), encoding="utf-8", newline="\n")
    (mesh_dir / "system" / "fvSchemes").write_text(cg.fv_schemes(dummy), encoding="utf-8", newline="\n")
    (mesh_dir / "system" / "fvSolution").write_text(cg.fv_solution(dummy), encoding="utf-8", newline="\n")
    t0 = time.perf_counter()
    steps = write_mesh_files(mesh_dir, geometry, settings)
    from cfd_studio.core.cht_workflow import STEP_TEXT, _stage, mesh_step_seconds

    say = on_line or (lambda s: None)
    try:
        cells = float(estimate_cells(geometry, settings))
    except Exception:  # noqa: BLE001 – Schätzung nur für den Fortschritt
        cells = 1e5
    secs = [mesh_step_seconds(st[0], cells) for st in steps] + [mesh_step_seconds("checkMesh", cells)]
    total, done = sum(secs), 0.0
    for step, sec in zip(steps, secs):
        _stage(say, done / total, (done + sec) / total, sec, STEP_TEXT.get(step[0], step[0]))
        runner.run_step(mesh_dir, step, step[0], on_line)
        done += sec
    _stage(say, done / total, 1.0, secs[-1], "Netz prüfen")
    check = runner.run_step(mesh_dir, ["checkMesh"], "checkMesh", on_line, check=False)
    quality = parse_check_mesh(check.log_path.read_text(encoding="utf-8", errors="replace"))
    quality.layer_coverage = parse_layer_coverage(
        (mesh_dir / "log.snappyHexMesh").read_text(encoding="utf-8", errors="replace"))
    if quality.cells == 0:
        raise OpenFOAMError("Vernetzung ergab keine Zellen – Flächenzuordnung und Geometrie prüfen.")
    signature = mesh_signature(geometry.path, geometry.roles, settings)
    result = MeshResult(quality, assess(quality), signature, time.perf_counter() - t0)
    (mesh_dir / MESH_META).write_text(json.dumps({
        "signature": signature, "quality": quality.to_dict(), "wall_time_s": result.wall_time_s,
        "settings": settings.to_dict(), "roles": {str(k): v for k, v in geometry.roles.items()},
        "base_cell_size": settings.base_cell_size(geometry.diameter),
    }, indent=2, default=_json_default), encoding="utf-8", newline="\n")
    (mesh_dir / "case.foam").touch()
    return result


def run_simulation(
    geometry: StepGeometry,
    flow: FlowSettings,
    mesh_dir: Path,
    case_dir: Path,
    runner: CaseRunner,
    on_line: LineCallback | None = None,
    n_processes: int = 1,
) -> ValidationReport:
    """Rechnung auf dem vorhandenen Netz in einem neuen Laufordner."""
    setup = flow_setup(geometry, flow)
    issues = check_flow(setup) + thermal_issues(setup, flow)
    if has_errors(issues):
        return ValidationReport(issues, "blocked", 0, {}, None)
    mesh = read_mesh_result(mesh_dir)
    if mesh is None:
        raise OpenFOAMError("Es ist noch kein Netz vorhanden.")

    case_dir = Path(case_dir)
    for sub in ("0", "constant", "system"):
        (case_dir / sub).mkdir(parents=True, exist_ok=True)
    shutil.copytree(Path(mesh_dir) / "constant" / "polyMesh", case_dir / "constant" / "polyMesh",
                    dirs_exist_ok=True)
    dialect = runner.backend.dialect
    from cfd_studio.solver import goals as gl

    turbulent = setup.resolved_turbulence.value != "laminar"
    (case_dir / "system" / "controlDict").write_text(gl.add_to_control_dict(cg.control_dict(setup, dialect), turbulent),
                                                     encoding="utf-8", newline="\n")
    (case_dir / "system" / "fvSchemes").write_text(cg.fv_schemes(setup), encoding="utf-8", newline="\n")
    (case_dir / "system" / "fvSolution").write_text(cg.fv_solution(setup, robust=flow.pressure_driven),
                                                    encoding="utf-8", newline="\n")
    for name, text in (cg.transport_file(setup, dialect), cg.turbulence_file(setup, dialect)):
        (case_dir / "constant" / name).write_text(text, encoding="utf-8", newline="\n")
    p_total = flow.inlet_value if flow.pressure_driven else None
    q_in = {"flow_rate": flow.inlet_value,
            "mass_flow": flow.inlet_value / flow.fluid.density}.get(flow.inlet_kind)
    for name, text in cg.field_files(setup, axial=False, extra_patches=(BACKGROUND_PATCH,),
                                     inlet_total_pressure=p_total, inlet_flow_rate=q_in).items():
        (case_dir / "0" / name).write_text(text, encoding="utf-8", newline="\n")
    (case_dir / cg.SETUP_FILE).write_text(json.dumps({
        "generator": "CFD Studio", "generator_version": cg.GENERATOR_VERSION,
        "dialect": dialect.value, "case_type": "StepGeometry",
        "step_file": str(geometry.path), "roles": {str(k): v for k, v in geometry.roles.items()},
        "mesh_signature": mesh.signature, "flow": flow.to_dict(), "setup": setup.to_dict(),
        "mesh_settings": _mesh_meta(mesh_dir).get("settings"),
        "mesh_quality": mesh.quality.to_dict(),
    }, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    (case_dir / "case.foam").touch()

    lo, hi = geometry.bounds()
    axis = "xyz"[int(np.argmax(hi - lo))]
    t0 = time.perf_counter()
    goal_list = gl.default_goals(["Fluid"])
    for g in goal_list:                  # Einzelfluid: strenge Toleranz (Validierung gegen Literaturwerte)
        g.name = g.name.replace(" Fluid", "")
        g.tolerance = 0.002
    a_in = float(sum(f.area for f in geometry.model.faces if geometry.roles.get(f.tag) == "inlet")) or None
    a_out = float(sum(f.area for f in geometry.model.faces if geometry.roles.get(f.tag) == "outlet")) or None

    def goal_check(iteration: int):
        ok, state = gl.evaluate(goal_list, gl.histories(case_dir, setup.fluid.density, a_in, a_out),
                                min_iterations=200)
        if ok:
            return (f"Zielgrößen konvergiert nach {iteration} Iterationen: "
                    + ", ".join(f"{n} {s['value']:.4g}" for n, s in state.items()) + " – Rechnung wird beendet.")
        return None

    log = runner.run_case(case_dir, [], on_line, n_processes=n_processes, decompose_axis=axis, goal_check=goal_check)
    try:
        gl.write_summary(case_dir, goal_list, gl.histories(case_dir, setup.fluid.density, a_in, a_out))
    except Exception:  # noqa: BLE001 – Zielgrößen sind Zusatzinformation
        pass
    openings = {f.tag: (geometry.roles[f.tag], f.centroid) for f in geometry.model.faces
                if geometry.roles.get(f.tag) in ("inlet", "outlet")}
    energy, energy_check = _solve_thermal(case_dir, geometry, flow, setup, openings, log.status, issues, on_line)
    res = evaluate_case(case_dir, setup, openings)   # nach der Energie: Temperatur je Öffnung
    goals = goal_history(case_dir, setup.fluid.density)
    mesh_errors = [i for i in mesh.issues if i.severity is Severity.ERROR]
    checks = [
        Check("mesh_quality", not mesh_errors, float(len(mesh_errors)), 0.0,
              "Netzqualität ohne Fehler" if not mesh_errors else mesh_errors[0].message),
        convergence_check(log, goals),
        Check("mass_balance", abs(res.mass_imbalance) < TOL_MASS, abs(res.mass_imbalance), TOL_MASS,
              f"Massenbilanzfehler {abs(res.mass_imbalance):.2e}"),
    ]
    if energy_check is not None:
        checks.append(energy_check)
    status = log.status
    if getattr(log, "user_stopped", False):
        status = "user_stopped"
    elif status == "max_iterations" and getattr(log, "goals_converged", False):
        status = "goal_converged"
    elif status == "max_iterations" and goals.stable and abs(res.mass_imbalance) < TOL_MASS:
        status = "goal_converged"
    if flow.fluid.is_gas and flow.fluid.pressure:
        ratio = abs(res.pressure_drop_total) / flow.fluid.pressure
        checks.append(Check(
            "compressibility", ratio < TOL_GAS_DP, ratio, TOL_GAS_DP,
            f"Druckverlust {ratio:.2%} des Absolutdrucks"
            + ("" if ratio < TOL_GAS_DP else " – Dichteänderung nicht mehr vernachlässigbar, "
               "inkompressible Rechnung nur eingeschränkt gültig"),
        ))
    report = ValidationReport(
        issues, status, log.iterations, log.final_residuals(), res, checks,
        n_processes=n_processes, wall_time_s=time.perf_counter() - t0, mesh=mesh.quality.to_dict(),
        energy=energy,
    )
    (case_dir / REPORT_FILE).write_text(
        json.dumps(report.to_dict(), indent=2, ensure_ascii=False, default=_json_default), encoding="utf-8", newline="\n")
    return report


TOL_PROPERTY_MEAN = 15.0   # K: Stoffwert-Temperatur gegen tatsächliche mittlere Fluidtemperatur


def post_thermal_issues(flow: FlowSettings, setup: PipeSetup, er) -> list[Issue]:
    """Prüfungen mit den berechneten Temperaturen (statt der Vorgaben)."""
    from cfd_studio.physics.thermal import TOL_RICHARDSON, richardson

    out = []
    fl = flow.fluid
    t_mean = 0.5 * (er.inlet_temperature + er.outlet_temperature)
    if fl.temperature is not None and abs(t_mean - fl.temperature) > TOL_PROPERTY_MEAN:
        out.append(Issue(Severity.WARNING, "property_temperature_result",
                         f"Mittlere Fluidtemperatur {t_mean:.1f} °C, Stoffwerte aber bei {fl.temperature:g} °C. "
                         f"Für genauere Werte die Fluidtemperatur auf {t_mean:.0f} °C setzen und neu rechnen.",
                         suggestion=round(t_mean)))
    if fl.is_gas:
        t_ref = (fl.temperature if fl.temperature is not None else t_mean) + 273.15
        rel = (max(er.temperature_max, er.outlet_temperature) - min(er.temperature_min, er.inlet_temperature)) / t_ref
        if rel > 0.10:
            out.append(Issue(Severity.WARNING, "gas_density_result",
                             f"Gas: Temperaturspanne im Fluid entspricht {rel:.0%} Dichteänderung – mit konstanter "
                             "Dichte gerechnet, Ergebnis nur als Näherung."))
    if er.heat_flow != 0.0:
        dt = er.wall_temperature_mean - t_mean
        ri = richardson(fl, dt, setup.diameter, setup.inlet_velocity)
        if ri is not None and ri > TOL_RICHARDSON:
            out.append(Issue(Severity.WARNING, "buoyancy_result",
                             f"Mit der berechneten Temperaturdifferenz Wand–Fluid ({dt:.1f} K) ist Gr/Re² ≈ {ri:.2g}: "
                             "Auftrieb beeinflusst die Strömung merklich, wird aber nicht berechnet."))
    return out


def _solve_thermal(case_dir: Path, geometry: StepGeometry, flow: FlowSettings, setup: PipeSetup,
                   openings: dict, solver_status: str, issues: list[Issue],
                   on_line: LineCallback | None) -> tuple[dict | None, Check | None]:
    """Energiegleichung nach der Strömung (falls eingeschaltet)."""
    th = flow.thermal
    if th is None or solver_status == "diverged":
        return None, None
    if on_line:
        on_line("CFD Studio: Energiegleichung (Wärmeübertragung) wird gelöst …")
    try:
        face_t = wall_tags = None
        wall_ids = [f.tag for f in geometry.model.faces if geometry.roles.get(f.tag, "wall") == "wall"]
        if th.inlet_temperatures or len(wall_ids) > 1:
            from cfd_studio.postprocessing.case_results import assign_openings
            from cfd_studio.solver import foam_io

            mesh = foam_io.read_polymesh(case_dir)
            centres, _ = foam_io.face_geometry(mesh)
            if th.inlet_temperatures:
                _, tags, nearest = assign_openings(mesh, centres, cg.PATCH_INLET, openings, "inlet")
                face_t = np.array([th.temperature_of(tags[k]) for k in nearest])
            if len(wall_ids) > 1:   # Netz-Wandflächen den STEP-Wandflächen zuordnen (Bedingung/Wärmestrom je Fläche)
                start, n = mesh.patches[cg.PATCH_WALL]
                try:
                    wall_tags = geometry.classify_points(centres[start:start + n], tags=wall_ids)
                except Exception:  # noqa: BLE001 – ohne Zuordnung nur ohne Flächen-Abweichungen rechnen
                    if th.wall_overrides:
                        raise
        er = solve_energy(case_dir, flow.fluid, th, setup.resolved_turbulence is not TurbulenceModel.LAMINAR,
                          geometry.diameter, inlet_face_temperature=face_t, wall_face_tags=wall_tags)
    except (ValueError, RuntimeError, KeyError, OSError) as exc:
        issues.append(Issue(Severity.ERROR, "energy_failed", f"Wärmeübertragung nicht berechnet: {exc}"))
        return None, Check("energy_balance", False, float("nan"), TOL_ENERGY, str(exc))
    if on_line:
        on_line(f"CFD Studio: T_aus = {er.outlet_temperature:.2f} °C, Q = {er.heat_flow:.4g} W, "
                f"h = {er.heat_transfer_coefficient:.4g} W/(m²·K)")
    issues.extend(post_thermal_issues(flow, setup, er))
    wall = (f"Wand {er.heat_flow:.4g} W, " if th.transfers_heat else "adiabat, ")
    check = Check("energy_balance", abs(er.balance_error) < TOL_ENERGY, abs(er.balance_error), TOL_ENERGY,
                  f"Energiebilanz: {wall}ṁ·c_p·ΔT {er.heat_flow_balance:.4g} W, Fehler {abs(er.balance_error):.2%}")
    return {**er.to_dict(), "thermal": th.to_dict()}, check


__all__ = ["GeneralResults", "MeshResult", "estimate_cells", "flow_issues", "flow_setup",
           "generate_mesh", "mesh_signature", "read_mesh_result", "refinement_issues", "run_simulation"]


# --------------------------------------------------------------------------
# Netzstudie (Netzunabhängigkeit, MVP-Kriterium 8)
# --------------------------------------------------------------------------

STUDY_FILE = "mesh_study.json"
STUDY_FACTORS = (1.0, 1.3, 1.69)   # Verfeinerung je Richtung; r = 1,3 (Celik et al.: ≥ 1,3)
TOL_STUDY_GCI = 0.05               # GCI des feinsten Netzes < 5 % für den Druckverlust
TOL_STUDY_OSC = 0.025              # oszillierend: halbe Spannweite < 2,5 % (Stern et al. 2001)


@dataclass
class StudyLevel:
    factor: float
    cells: int
    pressure_drop: float
    zeta: float
    status: str
    run_dir: str
    heat_flow: float | None = None    # W, nur mit Wärmeübertragung


@dataclass
class MeshStudyResult:
    levels: list[StudyLevel]
    observed_order: float | None
    extrapolated: float | None
    gci_fine: float | None
    monotonic: bool | None
    message: str
    uncertainty: float | None = None   # relativ: GCI bzw. halbe Spannweite bei Oszillation
    heat: dict | None = None            # gleiche Bewertung für den Wärmestrom (falls berechnet)

    @property
    def passed(self) -> bool:
        if self.uncertainty is None or self.monotonic is None:
            return False
        ok = self.uncertainty < (TOL_STUDY_GCI if self.monotonic else TOL_STUDY_OSC)
        return ok and (self.heat is None or bool(self.heat.get("passed")))

    def to_dict(self) -> dict:
        from dataclasses import asdict

        d = asdict(self)
        d["passed"] = self.passed
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "MeshStudyResult":
        return cls([StudyLevel(**lv) for lv in data["levels"]], data.get("observed_order"),
                   data.get("extrapolated"), data.get("gci_fine"), data.get("monotonic"),
                   data.get("message", ""), data.get("uncertainty"), data.get("heat"))


def _assess(values: list[float], cells: list[int], label: str, unit: str) -> dict:
    """GCI (monoton) bzw. halbe Spannweite (oszillierend) für eine Zielgröße."""
    from cfd_studio.postprocessing import calculations as calc

    order = sorted(range(3), key=lambda i: cells[i])
    (c1, v1), (c2, v2), (c3, v3) = ((cells[i], values[i]) for i in order)   # grob, mittel, fein
    r21, r32 = (c3 / c2) ** (1 / 3), (c2 / c1) ** (1 / 3)
    out = {"label": label, "unit": unit, "observed_order": None, "extrapolated": None, "gci_fine": None,
           "monotonic": None, "uncertainty": None, "passed": False}
    try:
        g = calc.grid_convergence_index(v3, v2, v1, r21, r32)
    except ValueError as exc:
        out["message"] = f"{label}: GCI nicht bestimmbar: {exc}"
        return out
    if g.divergent:
        # Änderung wächst bei Verfeinerung: keine Konvergenz, GCI nach Celik wäre irreführend klein
        u = abs(v3 - v2) / abs(v3)
        out.update(monotonic=True, uncertainty=u, passed=False)
        out["message"] = (
            f"{label}: Netzabhängig – die Werte ändern sich bei Verfeinerung zunehmend "
            f"({v1:.4g} → {v2:.4g} → {v3:.4g} {unit}, letzte Änderung {u:.1%}). Feinere Netze oder lokale "
            "Netze in Bereichen starker Gradienten verwenden.")
        return out
    if not g.monotonic:
        # Oszillation (bei snappyHexMesh häufig, da die Netze nicht geometrisch ähnlich
        # sind): Unsicherheit = halbe Spannweite (Stern et al. 2001), keine Extrapolation.
        mean = sum(values) / 3
        u = 0.5 * (max(values) - min(values)) / abs(mean)
        out.update(monotonic=False, uncertainty=u, passed=u < TOL_STUDY_OSC)
        out["message"] = (
            f"{label}: Netzunabhängig im Rahmen ±{u:.1%}, die Werte schwanken um {mean:.4g} {unit} ohne "
            "Trend (oszillierende Konvergenz, Bewertung über die halbe Spannweite)." if u < TOL_STUDY_OSC else
            f"{label}: Netzabhängig, die Werte schwanken um ±{u:.1%} (≥ {TOL_STUDY_OSC:.1%}) ohne klaren "
            "Trend. Feinere Netze oder lokale Netze in Bereichen starker Gradienten verwenden.")
        return out
    out.update(observed_order=g.observed_order, extrapolated=g.extrapolated, gci_fine=g.gci_fine,
               monotonic=True, uncertainty=g.gci_fine, passed=g.gci_fine < TOL_STUDY_GCI)
    out["message"] = (
        f"{label}: Netzunabhängig, GCI des feinsten Netzes {g.gci_fine:.1%} (< {TOL_STUDY_GCI:.0%}), "
        f"extrapoliert {g.extrapolated:.4g} {unit}." if g.gci_fine < TOL_STUDY_GCI else
        f"{label}: Noch netzabhängig, GCI {g.gci_fine:.1%} ≥ {TOL_STUDY_GCI:.0%}. Feineres Ausgangsnetz "
        "oder lokale Netze in Bereichen starker Gradienten verwenden.")
    return out


def evaluate_study(levels: list[StudyLevel]) -> MeshStudyResult:
    ok = [lv for lv in levels if lv.status in ("converged", "goal_converged")]
    if len(ok) < 3:
        return MeshStudyResult(levels, None, None, None, None,
                               "Nicht alle Netze sind konvergiert – keine Bewertung möglich.")
    cells = [lv.cells for lv in levels]
    dp = _assess([lv.pressure_drop for lv in levels], cells, "Druckverlust", "Pa")
    heat = None
    if all(lv.heat_flow is not None and abs(lv.heat_flow) > 1e-9 for lv in levels):
        heat = _assess([lv.heat_flow for lv in levels], cells, "Wärmestrom", "W")
    msg = dp["message"] + (" " + heat["message"] if heat else "")
    return MeshStudyResult(levels, dp["observed_order"], dp["extrapolated"], dp["gci_fine"], dp["monotonic"],
                           msg, dp["uncertainty"], heat)


def run_mesh_study(
    geometry: StepGeometry,
    flow: FlowSettings,
    settings: SnappySettings,
    study_dir: Path,
    runner: CaseRunner,
    processes: Callable[[int], int],
    on_line: LineCallback | None = None,
    factors: tuple[float, ...] = STUDY_FACTORS,
) -> MeshStudyResult:
    """Drei systematisch verfeinerte Netze rechnen und den Druckverlust bewerten.

    ``processes(cells)`` liefert die Prozesszahl je Netz.
    """
    study_dir = Path(study_dir)
    levels = []
    for i, f in enumerate(factors):
        s = settings.refined(f) if f != 1.0 else settings
        mesh = generate_mesh(geometry, s, study_dir / f"mesh{i + 1}", runner, on_line)
        report = run_simulation(geometry, flow, study_dir / f"mesh{i + 1}", study_dir / f"run{i + 1}", runner,
                                on_line, n_processes=processes(mesh.quality.cells))
        res = report.results
        levels.append(StudyLevel(f, mesh.quality.cells, res.pressure_drop_total if res else float("nan"),
                                 res.zeta_total if res else float("nan"), report.solver_status, f"run{i + 1}",
                                 (report.energy or {}).get("heat_flow")))
    study = evaluate_study(levels)
    (study_dir / STUDY_FILE).write_text(json.dumps(study.to_dict(), indent=2, default=_json_default),
                                        encoding="utf-8", newline="\n")
    return study


def read_study(study_dir: Path) -> MeshStudyResult | None:
    f = Path(study_dir) / STUDY_FILE
    if not f.exists():
        return None
    stored = MeshStudyResult.from_dict(json.loads(f.read_text(encoding="utf-8")))
    # Bewertung immer mit den aktuellen Kriterien aus den gespeicherten Netzwerten neu bilden
    return evaluate_study(stored.levels)


# --------------------------------------------------------------------------
# Vergleich der Läufe eines Projekts
# --------------------------------------------------------------------------

@dataclass
class RunSummary:
    name: str
    status: str
    fluid: str
    inlet: str
    cells: int | None
    flow_rate: float | None        # m³/s
    pressure_drop: float | None    # Pa
    zeta: float | None
    passed: bool | None
    outlet_temperature: float | None = None   # °C, nur mit Wärmeübertragung
    heat_flow: float | None = None            # W
    note: str = ""


def summarize_runs(runs_dir: Path, names: list[str]) -> list[RunSummary]:
    """Kurzfassung je Lauf (für die Vergleichstabelle); Netzstudien werden übersprungen."""
    from cfd_studio.core.validation_manager import load_report

    out = []
    for name in names:
        d = Path(runs_dir) / name
        if read_study(d) is not None or (d / CURVE_FILE).exists() or (d / HX_FILE).exists():
            continue
        try:
            meta = json.loads((d / cg.SETUP_FILE).read_text(encoding="utf-8"))
            rep = load_report(d)
        except (OSError, ValueError, KeyError, TypeError):
            out.append(RunSummary(name, "ohne Ergebnis", "–", "–", None, None, None, None, None))
            continue
        flow = meta.get("flow", {})
        value = flow.get("inlet_value", 0.0)
        inlet = {"velocity": f"{value:.4g} m/s", "flow_rate": f"{value * 6e4:.4g} l/min",
                 "mass_flow": f"{value:.4g} kg/s", "pressure": f"{value:.4g} Pa"}.get(flow.get("inlet_kind"), "–")
        r = rep.results
        out.append(RunSummary(
            name, rep.solver_status, flow.get("fluid", {}).get("name", "–"), inlet,
            (rep.mesh or {}).get("cells"),
            getattr(r, "flow_rate_inlet", None), getattr(r, "pressure_drop_total", None),
            getattr(r, "zeta_total", None), rep.passed if r is not None else None,
            (rep.energy or {}).get("outlet_temperature"), (rep.energy or {}).get("heat_flow"),
        ))
    return out


# --------------------------------------------------------------------------
# Anlagenkennlinie: Druckverlust über dem Volumenstrom
# --------------------------------------------------------------------------

CURVE_FILE = "kennlinie.json"
CURVE_FACTORS = (0.5, 0.75, 1.0, 1.25, 1.5)


@dataclass
class CurvePoint:
    inlet_value: float              # Vorgabe (Einheit wie FlowSettings.inlet_kind)
    flow_rate: float | None         # m³/s, aus dem Ergebnis
    pressure_drop: float | None     # Pa, Totaldruck
    zeta: float | None
    status: str
    run_dir: str
    heat_flow: float | None = None
    outlet_temperature: float | None = None

    @property
    def ok(self) -> bool:
        return self.status in ("converged", "goal_converged") and bool(self.flow_rate) and bool(self.pressure_drop)


@dataclass
class CurveResult:
    points: list[CurvePoint]
    inlet_kind: str
    coefficient: float | None = None    # a in Δp = a·Q^b (Q in m³/s, Δp in Pa)
    exponent: float | None = None       # b
    fit_error: float | None = None      # größte relative Abweichung der Punkte von der Anpassung
    message: str = ""
    pump: list = None                   # Pumpenkennlinie [(Q m³/s, Δp Pa), …] aus dem Datenblatt

    def __post_init__(self) -> None:
        self.pump = [tuple(map(float, q_dp)) for q_dp in (self.pump or [])]

    def pressure_drop_at(self, flow_rate: float) -> float | None:
        if self.coefficient is None:
            return None
        return self.coefficient * flow_rate ** self.exponent

    def extrapolated(self, flow_rate: float) -> bool:
        """True, wenn ``flow_rate`` mehr als 5 % außerhalb der gerechneten Punkte liegt."""
        qs = [p.flow_rate for p in self.points if p.ok]
        return not qs or not 0.95 * min(qs) <= flow_rate <= 1.05 * max(qs)

    def operating_point(self) -> tuple[float, float] | None:
        """Schnittpunkt Pumpen- mit Anlagenkennlinie (Q in m³/s, Δp in Pa) im
        Bereich der Pumpenkennlinie; None, wenn sie sich dort nicht schneiden."""
        if self.coefficient is None or len(self.pump) < 2:
            return None
        pq = np.array(sorted(self.pump))
        q = np.linspace(pq[0, 0], pq[-1, 0], 2001)
        diff = np.interp(q, pq[:, 0], pq[:, 1]) - self.coefficient * q ** self.exponent
        idx = np.nonzero(np.diff(np.sign(diff)))[0]
        if not len(idx):
            return None
        i = idx[0]
        qs = q[i] - diff[i] * (q[i + 1] - q[i]) / (diff[i + 1] - diff[i])
        return float(qs), float(self.coefficient * qs ** self.exponent)

    def to_dict(self) -> dict:
        from dataclasses import asdict

        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "CurveResult":
        return cls([CurvePoint(**p) for p in data["points"]], data["inlet_kind"], data.get("coefficient"),
                   data.get("exponent"), data.get("fit_error"), data.get("message", ""), data.get("pump"))


def fit_curve(points: list[CurvePoint], inlet_kind: str) -> CurveResult:
    """Potenzgesetz Δp = a·Q^b durch die konvergierten Punkte (kleinste Quadrate in log-log).

    b ≈ 1 laminar (Hagen-Poiseuille), b ≈ 1,75–2 turbulent; Werte außerhalb
    0,9 … 2,2 deuten auf nicht konvergierte oder fehlerhafte Punkte hin.
    """
    ok = [p for p in points if p.ok and p.flow_rate > 0 and p.pressure_drop > 0]
    if len(ok) < 2:
        return CurveResult(points, inlet_kind, message="Zu wenige konvergierte Punkte für eine Kennlinie.")
    lq = np.log([p.flow_rate for p in ok])
    lp = np.log([p.pressure_drop for p in ok])
    b, log_a = np.polyfit(lq, lp, 1)
    a = float(np.exp(log_a))
    err = float(max(abs(a * p.flow_rate ** b / p.pressure_drop - 1) for p in ok))
    regime = ("laminar (≈ 1)" if b < 1.3 else "Übergang" if b < 1.6 else "turbulent (1,75 … 2)")
    msg = (f"Δp ≈ {a:.4g}·Q^{b:.3f} (Q in m³/s, Δp in Pa), Exponent {b:.2f} – {regime}; "
           f"größte Abweichung der Punkte {err:.1%}.")
    if not 0.9 <= b <= 2.2:
        msg += " Exponent unplausibel – Konvergenz der einzelnen Punkte prüfen."
    if len(ok) < len(points):
        msg += f" {len(points) - len(ok)} Punkt(e) nicht konvergiert und nicht berücksichtigt."
    return CurveResult(points, inlet_kind, a, float(b), err, msg)


def run_characteristic(
    geometry: StepGeometry,
    flow: FlowSettings,
    mesh_dir: Path,
    curve_dir: Path,
    runner: CaseRunner,
    n_processes: int = 1,
    on_line: LineCallback | None = None,
    factors: tuple[float, ...] = CURVE_FACTORS,
) -> CurveResult:
    """Mehrere Rechnungen mit skalierter Einlassvorgabe auf demselben Netz."""
    from dataclasses import replace

    curve_dir = Path(curve_dir)
    curve_dir.mkdir(parents=True, exist_ok=True)
    points = []
    for i, f in enumerate(sorted(factors)):
        fl = replace(flow, inlet_value=flow.inlet_value * f)
        if on_line:
            on_line(f"CFD Studio: Kennlinie Punkt {i + 1}/{len(factors)} – Vorgabe {fl.inlet_value:.4g}")
        name = f"punkt{i + 1}"
        report = run_simulation(geometry, fl, mesh_dir, curve_dir / name, runner, on_line, n_processes=n_processes)
        r, e = report.results, report.energy or {}
        points.append(CurvePoint(fl.inlet_value, getattr(r, "flow_rate_inlet", None),
                                 getattr(r, "pressure_drop_total", None), getattr(r, "zeta_total", None),
                                 report.solver_status, name, e.get("heat_flow"), e.get("outlet_temperature")))
    curve = fit_curve(points, flow.inlet_kind)
    (curve_dir / CURVE_FILE).write_text(json.dumps(curve.to_dict(), indent=2, default=_json_default),
                                        encoding="utf-8", newline="\n")
    return curve


def save_curve(curve_dir: Path, curve: CurveResult) -> None:
    (Path(curve_dir) / CURVE_FILE).write_text(json.dumps(curve.to_dict(), indent=2, default=_json_default),
                                              encoding="utf-8", newline="\n")


def parse_pump_curve(text: str, density: float) -> list[tuple[float, float]]:
    """Datenblatt-Werte „Q H“ je Zeile (Q in m³/h, H in m Förderhöhe) → [(Q m³/s, Δp Pa)].

    Dezimalkomma erlaubt; Zeilen mit # werden übersprungen. Fehler → ValueError.
    """
    import re

    out = []
    for line in text.splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        parts = [x for x in re.split(r"[\s;]+", line) if x]
        if len(parts) != 2:
            raise ValueError(f"Zeile „{line}“: zwei Werte erwartet (Q in m³/h und H in m)")
        q, h = (float(x.replace(",", ".")) for x in parts)
        if q < 0 or h < 0:
            raise ValueError(f"Zeile „{line}“: Werte dürfen nicht negativ sein")
        out.append((q / 3600.0, density * 9.81 * h))
    if len(out) < 2:
        raise ValueError("Mindestens zwei Punkte der Pumpenkennlinie angeben")
    return sorted(out)


def read_curve(curve_dir: Path) -> CurveResult | None:
    f = Path(curve_dir) / CURVE_FILE
    if not f.exists():
        return None
    return CurveResult.from_dict(json.loads(f.read_text(encoding="utf-8")))


# --------------------------------------------------------------------------
# Wärmetauscher: mehrere Fluidbereiche mit gekoppelter Energie
# --------------------------------------------------------------------------

HX_FILE = "waermetauscher.json"


@dataclass
class RegionCase:
    """Ein Fluidbereich für die Wärmetauscher-Rechnung."""

    name: str
    geometry: StepGeometry
    flow: FlowSettings           # inkl. ThermalSettings (Einlasstemperatur, äußere Wände)
    mesh_dir: Path


def region_dir_name(name: str) -> str:
    from cfd_studio.core.project_manager import safe_name

    return safe_name(name)


def run_exchanger(
    regions: list[RegionCase],
    settings: SnappySettings,
    case_dir: Path,
    runner: CaseRunner,
    wall_conductivity: float,
    max_gap: float,
    n_processes: int = 1,
    on_line: LineCallback | None = None,
) -> dict:
    """Wärmetauscher-Lauf: je Bereich Netz (falls nötig) und Strömung, dann die
    gekoppelte Energiegleichung. Ergebnis in ``case_dir/<Bereich>/`` und
    ``case_dir/waermetauscher.json``."""
    from dataclasses import replace

    from cfd_studio.core.validation_manager import load_report
    from cfd_studio.solver.heat_exchanger import RegionInput, solve_exchanger

    case_dir = Path(case_dir)
    case_dir.mkdir(parents=True, exist_ok=True)
    inputs, setups, openings_all, flows = [], {}, {}, {}
    for reg in regions:
        if reg.flow.thermal is None:
            raise ValueError(f"{reg.name}: Für den Wärmetauscher braucht jeder Bereich eine Einlasstemperatur "
                             "(Wärmeübertragung einschalten)")
        mesh = read_mesh_result(reg.mesh_dir)
        signature = mesh_signature(reg.geometry.path, reg.geometry.roles, settings)
        if mesh is None or mesh.signature != signature:
            if on_line:
                on_line(f"CFD Studio: Netz für Fluidbereich „{reg.name}“ wird erzeugt …")
            mesh = generate_mesh(reg.geometry, settings, reg.mesh_dir, runner, on_line)
        if on_line:
            on_line(f"CFD Studio: Strömung im Fluidbereich „{reg.name}“ …")
        sub = case_dir / region_dir_name(reg.name)
        report = run_simulation(reg.geometry, replace(reg.flow, thermal=None), reg.mesh_dir, sub, runner,
                                on_line, n_processes=n_processes)
        if report.solver_status in ("diverged", "blocked") or report.results is None:
            raise RuntimeError(f"Strömung im Fluidbereich „{reg.name}“: {report.solver_status} – "
                               "Wärmeübertragung nicht berechnet")
        setup = flow_setup(reg.geometry, reg.flow)
        setups[reg.name], flows[reg.name] = setup, reg.flow
        openings_all[reg.name] = {f.tag: (reg.geometry.roles[f.tag], f.centroid) for f in reg.geometry.model.faces
                                  if reg.geometry.roles.get(f.tag) in ("inlet", "outlet")}
        inputs.append(RegionInput(reg.name, sub, reg.flow.fluid, reg.flow.thermal,
                                  setup.resolved_turbulence is not TurbulenceModel.LAMINAR, reg.geometry.diameter))
    if on_line:
        on_line("CFD Studio: gekoppelte Energiegleichung aller Fluidbereiche …")
    res = solve_exchanger(inputs, wall_conductivity, max_gap)
    summary = res.to_dict()
    summary["regions_flow"] = {}
    for reg in regions:
        sub = case_dir / region_dir_name(reg.name)
        rep = load_report(sub)
        rep.results = evaluate_case(sub, setups[reg.name], openings_all[reg.name])   # mit Temperatur je Öffnung
        er = res.regions[reg.name]
        rep.energy = {**er.to_dict(), "thermal": reg.flow.thermal.to_dict()}
        rep.checks = [c for c in rep.checks if c.name != "energy_balance"] + [Check(
            "energy_balance", abs(er.balance_error) < TOL_ENERGY, abs(er.balance_error), TOL_ENERGY,
            f"Energiebilanz: Trennwand/Wand {er.heat_flow:.4g} W, ṁ·c_p·ΔT {er.heat_flow_balance:.4g} W, "
            f"Fehler {abs(er.balance_error):.2%}")]
        (sub / REPORT_FILE).write_text(json.dumps(rep.to_dict(), indent=2, ensure_ascii=False,
                                                  default=_json_default), encoding="utf-8", newline="\n")
        r = rep.results
        summary["regions_flow"][reg.name] = {
            "dir": region_dir_name(reg.name), "flow_rate": r.flow_rate_inlet, "pressure_drop": r.pressure_drop_total,
            "reynolds": r.reynolds, "status": rep.solver_status, "passed": rep.passed,
            "fluid": reg.flow.fluid.name}
    (case_dir / HX_FILE).write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=_json_default),
                                    encoding="utf-8", newline="\n")
    return summary


def read_exchanger(case_dir: Path) -> dict | None:
    f = Path(case_dir) / HX_FILE
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
