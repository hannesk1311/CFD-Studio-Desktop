"""Rohrfall vorbereiten, rechnen, auswerten und gegen Abnahmekriterien prüfen.

Abnahmekriterien (MVP, Projektplan Abschnitt 11, hier beziffert):

==========================  =========================================
Kriterium                   Toleranz
==========================  =========================================
Konvergenz                  Residuen unter Zielwert vor max. Iterationen
Massenbilanz                (Q_ein − Q_aus) / Q_ein < 0,1 %
Δp/L laminar                ±3 % gegenüber Hagen-Poiseuille
Δp/L turbulent              ±10 % gegenüber Colebrook (glatt)
Netzunabhängigkeit          GCI des feinsten Netzes < 2 %
==========================  =========================================

Aufruf als Skript::

    python -m cfd_studio.core.validation_manager laminar --study
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np

from cfd_studio.core.resource_manager import Profile, detect_local_hardware, suggest_processes
from cfd_studio.geometry.test_models import BendGeometry, standard_bend
from cfd_studio.meshing.mesh_quality import assess, parse_check_mesh, parse_layer_coverage
from cfd_studio.meshing.mesh_settings import SnappySettings
from cfd_studio.physics.materials import WATER_20C
from cfd_studio.physics.models import (
    Issue, PipeMesh, PipeSetup, Severity, TurbulenceModel, check_pipe_setup, has_errors,
)
from cfd_studio.postprocessing import calculations as calc
from cfd_studio.postprocessing.bend_results import BendResults, evaluate_bend_case
from cfd_studio.postprocessing.pipe_results import PipeResults, evaluate_pipe_case
from cfd_studio.solver.case_generator import write_case, write_snappy_case
from cfd_studio.solver.initialization import write_initial_fields
from cfd_studio.solver.openfoam_manager import CaseRunner, LineCallback, detect_local_backend

TOL_MASS = 1e-3
TOL_LAMINAR = 0.03
TOL_TURBULENT = 0.10
TOL_GCI = 0.02
TOL_BEND = 0.30   # Streuung der Bogenkorrelationen ±20–30 %, plus RANS-Fehler
REPORT_FILE = "cfdstudio_report.json"


def _json_default(obj):
    """NumPy-Zahlen und -Wahrheitswerte als Python-Werte speichern."""
    if hasattr(obj, "item"):
        return obj.item()
    raise TypeError(f"{type(obj).__name__} ist nicht JSON-serialisierbar")


@dataclass
class Check:
    name: str
    passed: bool
    value: float
    limit: float
    message: str


@dataclass
class ValidationReport:
    issues: list[Issue]
    solver_status: str
    iterations: int
    final_residuals: dict[str, float]
    results: PipeResults | None
    checks: list[Check] = field(default_factory=list)
    n_processes: int = 1
    wall_time_s: float = 0.0
    mesh: dict | None = None          # Netzqualität (bei automatischer Vernetzung)
    energy: dict | None = None        # Wärmeübertragung (EnergyResult als dict)

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(c.passed for c in self.checks)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["issues"] = [{"severity": i.severity.value, "code": i.code, "message": i.message,
                        "suggestion": i.suggestion} for i in self.issues]
        d["passed"] = self.passed
        return d


def acceptance_checks(setup: PipeSetup, res: PipeResults, solver_status: str) -> list[Check]:
    laminar = setup.resolved_turbulence is TurbulenceModel.LAMINAR
    tol = TOL_LAMINAR if laminar else TOL_TURBULENT
    checks = [
        Check("convergence", solver_status == "converged", 1.0 if solver_status == "converged" else 0.0, 1.0,
              f"Solverstatus: {solver_status}"),
        Check("mass_balance", abs(res.mass_imbalance) < TOL_MASS, abs(res.mass_imbalance), TOL_MASS,
              f"Massenbilanzfehler {abs(res.mass_imbalance):.2e}"),
        Check("pressure_gradient", abs(res.gradient_deviation) < tol, abs(res.gradient_deviation), tol,
              f"Δp/L = {res.pressure_gradient:.4g} Pa/m, Referenz ({res.reference_method}) "
              f"{res.reference_gradient:.4g} Pa/m, Abweichung {res.gradient_deviation:+.2%}"),
    ]
    if not res.fully_developed:
        checks.append(Check("developed_flow", False, 0.0, 1.0,
                            "Rohr kürzer als Einlauflänge – Vergleich mit ausgebildeter Strömung unzulässig"))
    return checks


def run_pipe_validation(
    setup: PipeSetup,
    case_dir: Path,
    runner: CaseRunner,
    on_line: LineCallback | None = None,
    initialize: bool = True,
    n_processes: int = 1,
) -> ValidationReport:
    issues = check_pipe_setup(setup)
    if has_errors(issues):
        return ValidationReport(issues, "blocked", 0, {}, None)
    write_case(setup, case_dir, runner.backend.dialect)
    t0 = time.perf_counter()
    log = runner.run_pipe(
        case_dir, on_line,
        before_solve=(lambda d: write_initial_fields(d, setup)) if initialize else None,
        n_processes=n_processes,
    )
    res = evaluate_pipe_case(case_dir, setup)
    report = ValidationReport(
        issues, log.status, log.iterations, log.final_residuals(), res,
        acceptance_checks(setup, res, log.status),
        n_processes=n_processes, wall_time_s=time.perf_counter() - t0,
    )
    (Path(case_dir) / REPORT_FILE).write_text(
        json.dumps(report.to_dict(), indent=2, ensure_ascii=False, default=_json_default), encoding="utf-8", newline="\n"
    )
    return report


def bend_checks(res: BendResults, solver_status: str, mesh_issues: list[Issue]) -> list[Check]:
    mesh_errors = [i for i in mesh_issues if i.severity is Severity.ERROR]
    return [
        Check("mesh_quality", not mesh_errors, float(len(mesh_errors)), 0.0,
              "Netzqualität ohne Fehler" if not mesh_errors else mesh_errors[0].message),
        Check("convergence", solver_status == "converged", 1.0 if solver_status == "converged" else 0.0, 1.0,
              f"Solverstatus: {solver_status}"),
        Check("mass_balance", abs(res.mass_imbalance) < TOL_MASS, abs(res.mass_imbalance), TOL_MASS,
              f"Massenbilanzfehler {abs(res.mass_imbalance):.2e}"),
        Check("bend_loss", abs(res.deviation) < TOL_BEND, abs(res.deviation), TOL_BEND,
              f"K_Bogen = {res.k_bend:.3f}, Rennels & Hudson {res.k_reference:.3f} "
              f"(Idelchik {res.k_idelchik:.3f}), Abweichung {res.deviation:+.1%}"),
    ]


def run_bend_validation(
    setup: PipeSetup,
    geometry: BendGeometry,
    settings: SnappySettings,
    case_dir: Path,
    runner: CaseRunner,
    on_line: LineCallback | None = None,
    n_processes: int = 1,
) -> ValidationReport:
    """Rohrbogen vernetzen (snappyHexMesh), rechnen und gegen Korrelationen prüfen."""
    issues = [i for i in check_pipe_setup(setup) if i.code not in ("short_pipe", "yplus", "yplus_buffer")]
    if has_errors(issues):
        return ValidationReport(issues, "blocked", 0, {}, None)
    case_dir = Path(case_dir)
    steps = write_snappy_case(setup, geometry, settings, case_dir, runner.backend.dialect)
    lo, hi = geometry.bounds()
    axis = "xyz"[int(np.argmax(hi - lo))]
    t0 = time.perf_counter()
    log = runner.run_case(case_dir, steps, on_line, n_processes=n_processes, decompose_axis=axis)
    quality = parse_check_mesh((case_dir / "log.checkMesh").read_text(encoding="utf-8", errors="replace"))
    quality.layer_coverage = parse_layer_coverage(
        (case_dir / "log.snappyHexMesh").read_text(encoding="utf-8", errors="replace"))
    mesh_issues = assess(quality)
    res = evaluate_bend_case(case_dir, setup, geometry)
    report = ValidationReport(
        issues + mesh_issues, log.status, log.iterations, log.final_residuals(), res,
        bend_checks(res, log.status, mesh_issues),
        n_processes=n_processes, wall_time_s=time.perf_counter() - t0, mesh=quality.to_dict(),
    )
    (case_dir / REPORT_FILE).write_text(
        json.dumps(report.to_dict(), indent=2, ensure_ascii=False, default=_json_default), encoding="utf-8", newline="\n"
    )
    return report


def bend_reference_setup(geometry: BendGeometry) -> PipeSetup:
    """Wasser 20 °C, Ū = 1 m/s, k-ω SST (Re ≈ 50 000 bei DN50)."""
    return PipeSetup(
        diameter=geometry.diameter, length=geometry.centerline_length, fluid=WATER_20C,
        inlet_velocity=1.0, turbulence=TurbulenceModel.K_OMEGA_SST,
    )


def load_report(case_dir: Path) -> ValidationReport:
    """Gespeicherten Bericht eines Laufs laden (für die Anzeige älterer Läufe)."""
    data = json.loads((Path(case_dir) / REPORT_FILE).read_text(encoding="utf-8"))
    res = data.get("results")
    if res is not None:
        if "k_bend" in res:
            res = BendResults(**res)
        elif "zeta_total" in res:
            from cfd_studio.postprocessing.case_results import GeneralResults, OpeningResult

            res["openings"] = tuple(OpeningResult(**o) for o in res.get("openings", ()))
            res = GeneralResults(**res)
        else:
            res["developed_region"] = tuple(res["developed_region"])
            res = PipeResults(**res)
    return ValidationReport(
        issues=[Issue(Severity(i["severity"]), i["code"], i["message"], i.get("suggestion"))
                for i in data["issues"]],
        solver_status=data["solver_status"],
        iterations=data["iterations"],
        final_residuals=data["final_residuals"],
        results=res,
        checks=[Check(**c) for c in data["checks"]],
        n_processes=data.get("n_processes", 1),
        wall_time_s=data.get("wall_time_s", 0.0),
        mesh=data.get("mesh"),
        energy=data.get("energy"),
    )


@dataclass
class MeshStudy:
    cell_counts: list[int]
    gradients: list[float]
    gci: calc.GCIResult
    reference_gradient: float
    passed: bool


def mesh_study(
    setup: PipeSetup,
    base_dir: Path,
    runner: CaseRunner,
    factors: tuple[float, float, float] = (1.0, 1.4, 1.96),
    on_line: LineCallback | None = None,
    profile: Profile = Profile.BALANCED,
) -> MeshStudy:
    """Drei Netze (grob → fein) rechnen und GCI für Δp/L bestimmen."""
    hw = detect_local_hardware()
    reports = []
    for f in factors:
        s = replace(setup, mesh=setup.mesh.refined(f))
        n = suggest_processes(hw, profile, s.mesh.cell_count)
        reports.append(run_pipe_validation(
            s, Path(base_dir) / f"mesh_{f:g}", runner, on_line, n_processes=n))
    counts = [setup.mesh.refined(f).cell_count for f in factors]
    grads = [r.results.pressure_gradient for r in reports]
    # Index 0 = grob … 2 = fein; tatsächliche Faktoren aus Zellzahlen (3D)
    r32 = (counts[1] / counts[0]) ** (1 / 3)
    r21 = (counts[2] / counts[1]) ** (1 / 3)
    gci = calc.grid_convergence_index(grads[2], grads[1], grads[0], r21, r32)
    study = MeshStudy(counts, grads, gci, reports[0].results.reference_gradient, gci.gci_fine < TOL_GCI and not gci.divergent)
    (Path(base_dir) / "mesh_study.json").write_text(
        json.dumps(asdict(study), indent=2), encoding="utf-8", newline="\n"
    )
    return study


# --------------------------------------------------------------------------
# Referenzfälle
# --------------------------------------------------------------------------

def reference_case(name: str) -> PipeSetup:
    if name == "laminar":
        # Re ≈ 1000, L = 80 D (Einlauflänge ≈ 50 D)
        return PipeSetup(
            diameter=0.01, length=0.8, fluid=WATER_20C, inlet_velocity=0.1,
            turbulence=TurbulenceModel.LAMINAR,
            mesh=PipeMesh(n_core=8, n_radial=8, n_axial=160, wall_grading=2.0),
        )
    if name == "turbulent":
        # Re ≈ 50 000, L = 40 D (Einlauflänge ≈ 27 D), Wandfunktion mit y+ ≈ 40
        return PipeSetup(
            diameter=0.05, length=2.0, fluid=WATER_20C, inlet_velocity=1.0,
            turbulence=TurbulenceModel.K_OMEGA_SST,
            mesh=PipeMesh(n_core=10, n_radial=6, n_axial=100, wall_grading=1.5),
        )
    raise KeyError(f"Unbekannter Referenzfall '{name}' (laminar, turbulent)")


TOL_NU_LAMINAR = 0.05      # lokales Nu gegen 3,657 (ausgebildet, konstante Wandtemperatur)
TOL_NU_TURBULENT = 0.10    # mittleres Nu gegen Gnielinski mit Einlaufkorrektur


def local_nusselt(case_dir: Path, fluid, wall_temperature: float, diameter: float, length: float,
                  positions: tuple[float, ...]) -> list[float]:
    """Lokale Nusselt-Zahl im geraden Rohr (Achse z) an den relativen
    Positionen ``positions`` (0 … 1): Wärmestrom der Wandflächen eines
    Abschnitts gegen (T_Wand − T_bulk) mit massenstromgewichteter
    Mischtemperatur der Zellen des Abschnitts (laminar, Wand λ/y)."""
    from cfd_studio.solver import foam_io
    from cfd_studio.solver.case_generator import PATCH_WALL

    mesh = foam_io.read_polymesh(case_dir)
    fc, fa = foam_io.face_geometry(mesh)
    c, v = foam_io.cell_geometry(mesh, (fc, fa))
    tdir = foam_io.latest_time_dir(case_dir)
    temp = np.asarray(foam_io.read_field(tdir / "T").internal, dtype=float)
    u = np.asarray(foam_io.read_field(tdir / "U").internal, dtype=float)
    start, n = mesh.patches[PATCH_WALL]
    wf = np.arange(start, start + n)
    own = mesh.owner[wf]
    area = np.linalg.norm(fa[wf], axis=1)
    dz = 2.0 * float(np.median(np.abs(np.diff(np.unique(np.round(c[:, 2], 12))))))
    out = []
    for frac in positions:
        z = frac * length
        sel = np.abs(c[:, 2] - z) < dz
        t_bulk = np.sum(temp[sel] * u[sel, 2] * v[sel]) / np.sum(u[sel, 2] * v[sel])
        ws = np.abs(fc[wf, 2] - z) < dz
        y = np.abs(np.einsum("ij,ij->i", c[own[ws]] - fc[wf[ws]], fa[wf[ws]] / area[ws, None]))
        q = np.sum(fluid.conductivity / y * area[ws] * (wall_temperature - temp[own[ws]]))
        h = q / (area[ws].sum() * (wall_temperature - t_bulk))
        out.append(float(h * diameter / fluid.conductivity))
    return out


def run_heat_validation(kind: str, out: Path, runner: CaseRunner, n_processes: int = 1) -> tuple[bool, str]:
    """Referenzfälle Wärmeübertragung im geraden Rohr (Wand 60 °C, Einlass 20 °C, Wasser).

    * ``heat_laminar``: Re ≈ 100, lokales Nu bei z/D = 60 und 75 gegen 3,657.
    * ``heat_turbulent``: Re ≈ 50 000, mittleres Nu gegen Gnielinski (L/D = 40).
    """
    from cfd_studio.physics.thermal import ThermalSettings
    from cfd_studio.solver.energy import solve_energy

    laminar = kind == "heat_laminar"
    setup = reference_case("laminar" if laminar else "turbulent")
    if laminar:   # langsamer, damit sich das Temperaturprofil im Rohr ausbildet
        setup = replace(setup, inlet_velocity=0.01)
    rep = run_pipe_validation(setup, out, runner, n_processes=n_processes)
    if rep.solver_status not in ("converged",):
        return False, f"Strömung nicht konvergiert ({rep.solver_status})"
    th = ThermalSettings(inlet_temperature=20.0, wall_temperature=60.0)
    er = solve_energy(out, setup.fluid, th, not laminar, setup.diameter)
    pr = setup.fluid.prandtl
    lines = [f"Re = {setup.reynolds:,.0f}, Pr = {pr:.3g}, T_aus = {er.outlet_temperature:.3f} °C, "
             f"Q = {er.heat_flow:.4g} W, Energiebilanz {abs(er.balance_error):.1e}"]
    if laminar:
        nus = local_nusselt(out, setup.fluid, 60.0, setup.diameter, setup.length, (0.75, 0.9375))
        dev = max(abs(n / calc.NUSSELT_LAMINAR_WALL_TEMPERATURE - 1) for n in nus)
        ok = dev < TOL_NU_LAMINAR
        lines.append("lokales Nu (z/D = 60, 75): " + ", ".join(f"{n:.3f}" for n in nus)
                     + f" – Referenz {calc.NUSSELT_LAMINAR_WALL_TEMPERATURE}, Abweichung bis {dev:.1%} "
                     f"(Grenze {TOL_NU_LAMINAR:.0%})")
    else:
        ref = calc.nusselt_gnielinski(setup.reynolds, pr, setup.diameter / setup.length)
        dev = er.nusselt / ref - 1
        ok = abs(dev) < TOL_NU_TURBULENT
        lines.append(f"mittleres Nu = {er.nusselt:.1f} – Gnielinski mit Einlauf {ref:.1f}, Abweichung {dev:+.1%} "
                     f"(Grenze ±{TOL_NU_TURBULENT:.0%})")
    ok = ok and abs(er.balance_error) < 0.01
    return ok, "\n".join(lines)


def _print_report(rep: ValidationReport) -> None:
    for i in rep.issues:
        print(f"[{i.severity.value:7}] {i.message}")
    print(f"Solver: {rep.solver_status} nach {rep.iterations} Iterationen, "
          f"{rep.wall_time_s:.0f} s mit {rep.n_processes} Prozess(en)")
    if isinstance(rep.results, BendResults):
        r = rep.results
        print(f"Re = {r.reynolds:,.0f}   Δp_statisch = {r.pressure_drop_static:.4g} Pa   "
              f"Δp_total = {r.pressure_drop_total:.4g} Pa   ζ_gesamt = {r.zeta_total:.3f}")
    elif rep.results:
        r = rep.results
        print(f"Re = {r.reynolds:,.0f}   Q = {r.flow_rate_inlet:.4e} m³/s   "
              f"U_max/U_mittel = {r.max_velocity / r.mean_velocity:.3f}")
        print(f"Δp gesamt = {r.pressure_drop_total:.4g} Pa   f_CFD = {r.friction_factor:.5f}   "
              f"f_Ref = {r.reference_friction_factor:.5f}")
    for c in rep.checks:
        print(f"  {'OK    ' if c.passed else 'FEHLER'} {c.name}: {c.message}")
    print("ABNAHME BESTANDEN" if rep.passed else "ABNAHME NICHT BESTANDEN")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="CFD-Studio-Referenzfälle rechnen")
    ap.add_argument("case", choices=["laminar", "turbulent", "bend", "heat_laminar", "heat_turbulent"])
    ap.add_argument("--dir", type=Path, default=Path("validation_runs"))
    ap.add_argument("--study", action="store_true", help="Netzstudie mit drei Netzen (GCI)")
    ap.add_argument("--profile", choices=[p.value for p in Profile], default=Profile.BALANCED.value,
                    help="CPU-Profil für die Prozesszahl")
    ap.add_argument("--np", type=int, default=None, help="Prozesszahl fest vorgeben")
    ap.add_argument("--cells-per-d", type=float, default=10.0,
                    help="Bogen: Zellen je Durchmesser im Grundnetz (klein halten!)")
    args = ap.parse_args(argv)
    profile = Profile(args.profile)

    backend = detect_local_backend()
    if backend is None:
        print("Keine OpenFOAM-Installation gefunden.")
        return 2
    runner = CaseRunner(backend)
    out = args.dir / args.case
    if args.case.startswith("heat_"):
        ok, text = run_heat_validation(args.case, out, runner, n_processes=args.np or 1)
        print(text)
        print("ABNAHME BESTANDEN" if ok else "ABNAHME NICHT BESTANDEN")
        return 0 if ok else 1
    if args.case == "bend":
        geometry = standard_bend()
        setup = bend_reference_setup(geometry)
        settings = SnappySettings(cells_per_diameter=args.cells_per_d)
        n = args.np or suggest_processes(detect_local_hardware(), profile, 50_000)
        rep = run_bend_validation(setup, geometry, settings, out, runner, n_processes=n)
        _print_report(rep)
        return 0 if rep.passed else 1
    setup = reference_case(args.case)
    if args.study:
        st = mesh_study(setup, out, runner, profile=profile)
        for n, g in zip(st.cell_counts, st.gradients):
            print(f"{n:>9,} Zellen   Δp/L = {g:.5g} Pa/m   ({g / st.reference_gradient - 1:+.2%})")
        print(f"Konvergenzordnung p = {st.gci.observed_order:.2f}, extrapoliert "
              f"{st.gci.extrapolated:.5g} Pa/m ({st.gci.extrapolated / st.reference_gradient - 1:+.2%}), "
              f"GCI_fein = {st.gci.gci_fine:.2%}, monoton: {st.gci.monotonic}, divergent: {st.gci.divergent}")
        print("NETZSTUDIE BESTANDEN" if st.passed else "NETZSTUDIE NICHT BESTANDEN")
        return 0 if st.passed else 1
    hw = detect_local_hardware()
    n = args.np or suggest_processes(hw, profile, setup.mesh.cell_count)
    print(f"{hw.cpu_model}: {hw.physical_cores} Kerne, {hw.memory_available_gb:.0f} GB frei "
          f"→ {n} Prozess(e)")
    rep = run_pipe_validation(setup, out, runner, n_processes=n)
    _print_report(rep)
    return 0 if rep.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
