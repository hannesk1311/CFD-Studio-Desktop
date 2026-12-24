"""Wandkondensation in OpenFOAM: Formeln, Falldateien, Ablauf, Bibliothek, Testfälle.

Ohne Löser. Tests mit Markierung ``solver`` rechnen OpenFOAM und laufen nur mit ``CFDS_SOLVER_TESTS=1``.
"""
import json
import math
import os
import re
import sys
from pathlib import Path

import numpy as np
import pytest

from cfd_studio.core import cht_workflow as wf
from cfd_studio.solver import cht_case as cc
from cfd_studio.solver import condensation as kond
from cfd_studio.solver import foam_lib
from cfd_studio.solver.cht_energy import latent_heat, vapour_mass_fraction, vapour_pressure
from cfd_studio.solver.openfoam_manager import CaseRunner, OpenFOAMError, WslBackend
from cfd_studio.tests.test_cht_openings import boundary

TOOLS = Path(__file__).resolve().parents[2] / "tools" / "kondensation_test"
NEEDS_RELEASE = pytest.mark.skipif(os.environ.get("CFDS_SOLVER_TESTS") != "1",
                                   reason="startet OpenFOAM-Löser (nur mit CFDS_SOLVER_TESTS=1)")


def tool(name: str):
    sys.path.insert(0, str(TOOLS))
    try:
        return __import__(name)
    finally:
        sys.path.remove(str(TOOLS))


@pytest.fixture(scope="module")
def of_runner(tmp_path_factory):
    """OpenFOAM mit Compiler (WSL bzw. lokal); sonst werden die Tests übersprungen."""
    from cfd_studio.solver.openfoam_manager import detect_local_backend, pick_distribution, wsl_distributions

    if sys.platform == "win32":
        installed = wsl_distributions()
        backend = WslBackend(distribution=pick_distribution("Ubuntu-24.04", installed)) if installed else None
    else:
        backend = detect_local_backend()
    if backend is None:
        pytest.skip("kein OpenFOAM")
    runner = CaseRunner(backend)
    r = runner.run_step(tmp_path_factory.mktemp("probe"), ["bash", "-c", "command -v wmake g++ blockMesh"],
                        "probe", check=False)
    if r.returncode != 0:
        pytest.skip("OpenFOAM mit wmake und g++ fehlt")
    return runner


# ------------------------------------------------------------------ Formeln: C++ gegen Python
PROGRAM = r"""
#include <cstdio>
#include "condensationModel.H"
int main()
{
    for (double t : {-10.0, 20.0, 30.0, 55.0, 90.0, 140.0})
    {
        const double T = t + 273.15;
        printf("sat %g %.12g %.12g %.12g %.12g\n", t, cfds::saturationPressure(T),
               cfds::saturationMassFraction(T, 101325, 28.96), cfds::latentHeat(T),
               cfds::saturationSlope(T, 101325, 28.96));
    }
    double S, Sp;
    cfds::sinkTerms(2.0, 0.03, 0.10, S, Sp);   printf("sink %.12g %.12g\n", S, Sp);
    cfds::sinkTerms(2.0, 0.20, 0.10, S, Sp);   printf("sink %.12g %.12g\n", S, Sp);
    cfds::sinkTerms(2.0, 0.01, 0.90, S, Sp);   printf("sink %.12g %.12g\n", S, Sp);
    printf("relax %.12g %.12g %.12g\n", cfds::relaxationFactor(0, 50, 0.2), cfds::relaxationFactor(1000, 50, 0.2),
           cfds::relaxationFactor(1e9, 50, 0.2));
    printf("flux %.12g %.12g\n", cfds::solidSideFlux(1000, 100, 0), cfds::solidSideFlux(1000, 100, 0.01));
    printf("ramp %.12g %.12g %.12g %.12g %.12g\n", cfds::rampFactor(999, 1000, 200),
           cfds::rampFactor(1000, 1000, 200), cfds::rampFactor(1100, 1000, 200), cfds::rampFactor(5000, 1000, 200),
           cfds::rampFactor(1000, 1000, 0));
}
"""


def test_cpp_formulas_match_python(of_runner, tmp_path):
    (tmp_path / "formeln.C").write_text(PROGRAM, encoding="utf-8", newline="\n")
    include = of_runner.backend.linux_path(foam_lib.SOURCE_DIR)
    of_runner.run_step(tmp_path, ["bash", "-c", 'g++ -std=c++17 -I "$1" formeln.C -o formeln && ./formeln',
                                  "x", include], "formeln")
    rows = [line.split() for line in (tmp_path / "log.formeln").read_text(encoding="utf-8").splitlines()]
    sat = [list(map(float, r[1:])) for r in rows if r[0] == "sat"]
    assert len(sat) == 6
    for t, p, y, r, slope in sat:
        assert p == pytest.approx(float(vapour_pressure(t)), rel=1e-9)
        if t < 99:          # darüber kappt die Bibliothek den Stoffmengenanteil bei 0,999 (ln(1 - Y) endlich)
            assert y == pytest.approx(float(vapour_mass_fraction(t, 101325, 28.96)), rel=1e-9)
        else:
            assert 0.99 < y < 1.0
        assert r == pytest.approx(float(latent_heat(t)), rel=1e-9)
        if -20 < t < 90:                                  # Ableitung gegen Differenzenquotient
            d = (float(vapour_mass_fraction(t + 0.5, 101325, 28.96))
                 - float(vapour_mass_fraction(t - 0.5, 101325, 28.96)))
            assert slope == pytest.approx(d, rel=2e-3)
    sink = [list(map(float, r[1:])) for r in rows if r[0] == "sink"]
    force = math.log((1 - 0.03) / (1 - 0.10))
    assert sink[0] == pytest.approx([2.0 * force * 0.9, 2.0 * (1 - force)])
    assert sink[1] == [0.0, 0.0]                          # Wand über dem Taupunkt: nichts
    assert sink[2][1] == 0.0                              # L > 1: kein negativer impliziter Anteil
    values = {r[0]: list(map(float, r[1:])) for r in rows}
    assert values["relax"] == pytest.approx([0.2, 1 / 11, 0.01])
    assert values["flux"] == pytest.approx([1000.0, 500.0])          # q/(1 + K R)
    assert values["ramp"] == pytest.approx([0.0, 0.0, 0.5, 1.0, 1.0])


# ------------------------------------------------------------------ Falldateien
def _setup(**kw) -> cc.ChtSetup:
    gas = cc.ChtFluidSetup("fluid1", "gas", "gas", "ein", "aus", "mass_flow", 0.002, 120.0, inlet_area=2e-4,
                           fuel="custom", water_fraction=0.15, molar_mass=27.3)
    water = cc.ChtFluidSetup("fluid2", "water", "liquid", "ein", "aus", "volume_flow", 1e-5, 20.0, inlet_area=1e-4)
    values = dict(condensation=True, n_processes=1, iterations=1500)
    values.update(kw)
    return cc.ChtSetup([gas, water], [cc.ChtSolidSetup("alu", "aluminium", ["body1"])], 0.002, **values)


def _mesh(root: Path, setup: cc.ChtSetup) -> None:
    def patches(*opening, **wall):
        return {**{n: "patch" for n in opening}, **wall}

    boundary(root, "gas", patches("fluid1__ein", "fluid1__aus", gas_to_alu="mappedWall"))
    boundary(root, "water", patches("fluid2__ein", "fluid2__aus", water_to_alu="mappedWall"))
    boundary(root, "alu", {"alu_to_gas": "mappedWall", "alu_to_water": "mappedWall", "body1__aussen": "wall"})
    for region in setup.region_names:
        (root / "constant" / region / "polyMesh" / "owner").write_text("", encoding="utf-8")
    (root / "system").mkdir(exist_ok=True)
    for name in ("fvSchemes", "fvSolution"):
        (root / "system" / name).write_text("", encoding="utf-8")


def _files(tmp_path: Path, name: str, setup: cc.ChtSetup, gentle: bool = False) -> dict[str, str]:
    case = tmp_path / name
    _mesh(case, setup)
    cc.write_region_cases(case, setup, gentle=gentle)
    return {p.relative_to(case).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(case.rglob("*")) if p.is_file()}


def _patch(text: str, name: str) -> str:
    start = text.index(f"\n    {name}\n    {{\n")
    return text[start:text.index("\n    }\n", start)]


def test_case_files_with_and_without_condensation(tmp_path):
    off = _files(tmp_path, "aus", _setup(condensation=False))
    assert not any("H2O" in k or "cfds" in v or "H2O" in v for k, v in off.items())
    on = _files(tmp_path, "ein", _setup(), gentle=True)
    assert "0/gas/H2O" in on and "0/water/H2O" not in on
    t_gas = _patch(on["0/gas/T"], "gas_to_alu")
    assert "RadCoupledMixed" in t_gas and re.search(r"qr\s+cfdsQ;", t_gas) and re.search(r"qrNbr\s+none;", t_gas)
    t_solid = _patch(on["0/alu/T"], "alu_to_gas")
    assert re.search(r"qrNbr\s+cfdsQNbr;", t_solid) and re.search(r"qr\s+none;", t_solid)
    assert "BaffleMixed" in _patch(on["0/alu/T"], "alu_to_water")          # Wasserseite wie bisher
    assert "uniform (0 0 0)" in _patch(on["0/gas/U"], "gas_to_alu") and "fixedValue" in _patch(on["0/gas/U"], "gas_to_alu")
    assert "cfdsCondensationHeat" in on["constant/gas/fvOptions"] and "limitT_gas" in on["constant/gas/fvOptions"]
    assert "cfds" not in on["constant/water/fvOptions"]
    for name in ("system/gas/fvSchemes", "system/gas/fvSchemes.normal"):
        assert "div(phi,H2O)" in on[name]
    for name in ("system/gas/fvSolution", "system/gas/fvSolution.normal"):
        assert "H2O" in on[name]


def test_control_dict_functions_and_order(tmp_path):
    setup = _setup()
    _mesh(tmp_path, setup)
    info = kond.case_info(tmp_path, setup, "/x/libcfdsCondensation.so")
    assert info["outlets"] == {"gas": ["fluid1__aus"], "water": ["fluid2__aus"]}
    assert info["gas"]["gas"]["patches"] == ["gas_to_alu"]
    text = cc._control_dict(setup, info)
    assert text.index("cfdsBackflow_gas") < text.index("cfds_gas") < text.index("alu_tminmax")
    assert 'libs            ("/x/libcfdsCondensation.so");' in text
    assert "cfds" not in cc._control_dict(_setup(condensation=False))


def test_setup_checks():
    assert kond.problems(_setup()) == []
    assert kond.problems(_setup(condensation=False, iterations=10)) == []
    assert any("Iterationen" in p for p in kond.problems(_setup(iterations=999)))
    dry = _setup()
    dry.fluids[0].fuel, dry.fluids[0].water_fraction = "", 0.0
    assert any("Wasserdampf" in p for p in kond.problems(dry))
    d = _setup(condensation_start=50, condensation_ramp=10).to_dict()
    assert cc.ChtSetup.from_dict(d).condensation_start == 50
    assert "condensation_start" not in _setup().to_dict()


# ------------------------------------------------------------------ Ablauf ohne Löser
def _balance_rows(condensate: float = 3e-5, n: int = 1500) -> str:
    rows = []
    for t in range(1, n + 1):
        row = dict(time=t, ramp=1, vapour_in=2e-4, vapour_out=2e-4 - condensate, condensate=condensate, mass_in=2e-3,
                   mass_out=2e-3 - condensate, q_sens=36, q_suction=2, q_latent=72, q_rad=0, area=0.012,
                   relax_residual=1e-5, water_error=1e-5, mass_error=1e-5, energy_error=1e-4, h_condensate=3.8,
                   tw_min=303.2, tw_max=303.4, mdot_max=3e-3)
        rows.append(" ".join(f"{row[c]:.10g}" for c in kond.BALANCE_COLUMNS))
    return "# Kopf\n" + "\n".join(rows) + "\n"


class SolverDouble:
    """Ersetzt OpenFOAM: schreibt Verläufe und die Bilanzdatei, startet nichts."""

    def __init__(self, lines=()):
        self.lines, self.steps, self.control = list(lines), [], ""

    def run_step(self, case_dir, cmd, name, on_line=None, check=True):
        self.steps.append(name)
        if name != "chtMultiRegionSimpleFoam":
            return None
        case_dir = Path(case_dir)
        d = case_dir / "postProcessing" / "gas" / "cfds_gas" / "0"
        d.mkdir(parents=True)
        (d / "balance.dat").write_text(_balance_rows(), encoding="utf-8")
        for region, t_in, t_out in (("gas", 393.15, 370.0), ("water", 293.15, 295.0)):     # Function Objects
            for fo, header, values in (
                    ("inlet", "weightedAverage(T) weightedAverage(p)", (t_in, 101400.0)),
                    ("outlet", "weightedAverage(T) weightedAverage(p)", (t_out, 101325.0)),
                    ("inlet_flow", "sum(phi)", (-0.002,))):
                d = case_dir / "postProcessing" / region / f"{region}_{fo}" / "0"
                d.mkdir(parents=True)
                rows = "".join(f"{t} " + " ".join(map(str, values)) + "\n" for t in range(10, 1501, 10))
                (d / "surfaceFieldValue.dat").write_text(f"# Time {header}\n{rows}", encoding="utf-8")
        for t in range(1, 1501):
            on_line(f"Time = {t}\n")
            for line in self.lines:
                on_line(line)
        self.control = (case_dir / "system" / "controlDict").read_text(encoding="utf-8")
        return None


def _run(tmp_path, monkeypatch, runner, init=None):
    def no_own_solver(*a, **k):
        assert k.get("flows_only"), "der CFD-Studio-Löser darf nicht laufen"
        return {"fluids": {"gas": {"status": "converged"}, "water": {"status": "converged"}}}

    monkeypatch.setattr(wf, "run_cht", no_own_solver)
    monkeypatch.setattr(foam_lib, "ensure_library", lambda *a, **k: "/x/libcfdsCondensation.so")
    used = []
    monkeypatch.setattr(wf, "initialize_from_run", lambda *a, **k: used.append(a))
    setup = _setup()
    _mesh(tmp_path / "netz", setup)
    lines = []
    start = wf.openfoam_start_values(None, tmp_path, setup, tmp_path / "netz", tmp_path, runner, lines.append, 1, init)
    summary = wf.run_cht_openfoam(None, setup, tmp_path / "netz", tmp_path / "Lauf", runner, lines.append,
                                  init_from=start if init is None else init)
    return summary, "".join(lines), used


def test_cold_start_without_own_solver(tmp_path, monkeypatch):
    own = tmp_path / "eigener_lauf"                       # früherer Lauf des CFD-Studio-Lösers
    own.mkdir()
    (own / wf.RESULT_FILE).write_text(json.dumps({"setup": {}}), encoding="utf-8")
    assert not kond.is_openfoam_run(own)
    runner = SolverDouble()
    summary, log, used = _run(tmp_path, monkeypatch, runner, init=own)
    assert used == [] and "nicht übernommen" in log          # direkt übergeben: verworfen
    assert "cfdsWallCondensation" in runner.control
    assert kond.is_openfoam_run(tmp_path / "startwerte")     # Vorlauf: nur Strömung mit simpleFoam
    gas = summary["condensation"]["gas"]
    assert gas["condensate_kg_h"] == pytest.approx(0.108) and gas["latent_heat"] == pytest.approx(72)
    assert gas["vapour_outflow_kg_h"] == pytest.approx(0.612) and gas["share"] == pytest.approx(0.15)
    assert summary["fluids"]["gas"]["heat_flow"] == pytest.approx(-110)      # sensibel + Saugterm + latent
    assert summary["fluids"]["gas"]["latent_heat"] == pytest.approx(72)
    assert "Nicht abgebildet" in summary["condensation_note"]


def test_gas_side_heat_flow_includes_latent_heat():
    """Wärmeflussdiagramm: die Gasseite führt den vollen Wärmestrom der Festkörperseite."""
    from cfd_studio.postprocessing.heat_links import heat_links

    summary = {"fluids": {"gas": {"heat_flow": -110.0}, "water": {"heat_flow": 109.0}},
               "condensation": {"gas": {"converged": True}},
               "wall_heat_flows": {"gas": {"gas_to_alu": -38.0}, "water": {"water_to_alu": 110.0},
                                   "alu": {"alu_to_gas": 110.0, "alu_to_water": -110.0}}}
    wf._finish_condensation(summary, _setup(), lambda _s: None)
    assert summary["wall_heat_flows"]["gas"]["gas_to_alu"] == -110.0
    assert ("gas", "alu", 110.0) in heat_links(summary)


def test_start_values_only_from_openfoam_runs(tmp_path, monkeypatch):
    calls = []

    def flow_only(*a, **k):
        assert k.get("flows_only"), "eigener Löser"
        calls.append(k)
        return {"fluids": {"gas": {"status": "converged"}, "water": {"status": "diverged"}}}

    monkeypatch.setattr(wf, "run_cht", flow_only)
    of = tmp_path / "of"
    of.mkdir()
    (of / wf.RESULT_FILE).write_text(json.dumps({"solver": kond.OF_SOLVER}), encoding="utf-8")
    args = (None, tmp_path, _setup(), tmp_path, tmp_path, None, None, 1)
    assert wf.openfoam_start_values(*args, of) == of and not calls
    for init in (tmp_path / "fremd", None):                  # sonst Strömungsvorlauf mit OpenFOAM
        start = wf.openfoam_start_values(*args, init)
        assert start == tmp_path / "startwerte" and kond.is_openfoam_run(start)
    assert len(calls) == 2


def test_flow_prerun_is_used_as_start(tmp_path, monkeypatch):
    summary, log, used = _run(tmp_path, monkeypatch, SolverDouble())
    assert [Path(a[2]).name for a in used] == ["startwerte"] and "nicht übernommen" not in log
    assert summary["condensation"]["gas"]["condensate_kg_h"] == pytest.approx(0.108)


def test_limiter_lines_abort_the_run(tmp_path, monkeypatch):
    line = ("limitTemperature=limitT_gas, Type=Upper, LimitedCells=9, CellsPercent=1.5, Tmax=398.15, "
            "UnlimitedTmax=2000\n")
    summary, log, _used = _run(tmp_path, monkeypatch, SolverDouble([line]))
    assert "unphysikalisch" in log and summary["diverged"]
    assert "nicht konvergiert" in summary["condensation_note"]


def test_temperature_watch():
    w = kond.TemperatureWatch((300.0, 400.0), after=10, streak=3)

    def line(percent, free, side="Upper"):
        key = "Tmax" if side == "Upper" else "Tmin"
        limit = 400 if side == "Upper" else 300
        return (f"limitTemperature=limitT_gas, Type={side}, LimitedCells=4, CellsPercent={percent}, "
                f"{key}={limit}, Unlimited{key}={free}")

    assert w.feed("irgendwas", 100) is None
    assert w.feed(line(50, 1e5), 5) is None                          # Anlauf wird nicht bewertet
    assert "außerhalb" in w.feed(line(0.01, 1e5), 20)
    assert "keine Zahl" in w.feed(line(0.01, "nan"), 20)
    assert w.feed(line(0.1, 410), 30) is None                        # wenige Zellen
    assert w.feed(line(2, 410), 40) is None and w.feed(line(2, 410), 41) is None
    assert "seit 3" in w.feed(line(2, 410), 42)
    assert w.feed(line(2, 410), 50) is None                          # Folge unterbrochen
    assert w.solid("alu", 295.0, 405.0, 20) is None
    assert w.solid("alu", 280.0, 350.0, 20) and w.solid("alu", float("nan"), 350.0, 20)


def test_balance_reader_and_convergence(tmp_path):
    for start, value in ((0, 3e-5), (1000, 4e-5)):
        d = tmp_path / "postProcessing" / "gas" / "cfds_gas" / str(start)
        d.mkdir(parents=True)
        rows = _balance_rows(value).splitlines()[1:]
        (d / "balance.dat").write_text("# Kopf\n" + "\n".join(rows[start:]) + "\n1501 0.5 halb\n", encoding="utf-8")
    b = kond.read_balance(tmp_path, "gas")
    assert len(b["time"]) == 1500 and b["condensate"][999] == pytest.approx(3e-5)
    assert b["condensate"][-1] == pytest.approx(4e-5)                # Fortsetzung überschreibt
    assert kond.nonfinite(b) is None and kond.read_balance(tmp_path, "nichts") == {}
    ok, checks = kond.convergence(b, _setup(), 100)
    assert ok and checks["Energiebilanz Gas"][0] == pytest.approx(1e-4)
    assert not kond.convergence(b, _setup(), 600)[0]                 # Fenster mit Sprung
    assert not kond.convergence(b, _setup(condensation_start=1400), 100)[0]      # Fenster vor der Rampe
    b["q_latent"] = b["q_latent"] * np.linspace(0.9, 1.0, len(b["time"]))
    assert not kond.convergence(b, _setup(), 200)[0]


def test_dat_parser_reads_min_max(tmp_path):
    d = tmp_path / "0"
    d.mkdir()
    (d / "fieldMinMax.dat").write_text("# Field minima and maxima\n# Time          \tmin(T)          \tmax(T)\n"
                                       "0               \t3.03150000e+02\t3.93150000e+02\n", encoding="utf-8")
    _t, cols = wf._dat_columns([d / "fieldMinMax.dat"])
    assert cols["min(T)"][-1] == pytest.approx(303.15) and cols["max(T)"][-1] == pytest.approx(393.15)


# ------------------------------------------------------------------ Bibliothek
class BuildDouble:
    def __init__(self, log):
        self.log, self.backend = log, WslBackend()

    def run_step(self, case_dir, cmd, name, on_line=None, check=True):
        path = Path(case_dir, f"log.{name}")
        path.write_text(self.log, encoding="utf-8")
        return type("R", (), {"returncode": 96, "log_path": path})()


def test_missing_compiler_gives_readable_message(tmp_path):
    runner = BuildDouble("CFDS-FEHLER: Kondensation braucht den Compiler in WSL: sudo apt-get install -y g++\n")
    with pytest.raises(OpenFOAMError, match="braucht den Compiler"):
        foam_lib.ensure_library(runner, tmp_path, None)


def test_build_script_without_openfoam(of_runner, tmp_path):
    script = of_runner.backend.linux_path(foam_lib.BUILD_SCRIPT)
    r = of_runner.run_step(tmp_path, ["bash", "-c", 'env -i PATH=/usr/bin:/bin HOME="$HOME" bash "$1" . abc out',
                                      "x", script], "ohne", check=False)
    assert r.returncode == 96
    assert "CFDS-FEHLER" in (tmp_path / "log.ohne").read_text(encoding="utf-8")


def test_library_builds(of_runner, tmp_path):
    lib = foam_lib.ensure_library(of_runner, tmp_path, None)
    assert lib.endswith("libcfdsCondensation.so")
    assert foam_lib.ensure_library(of_runner, tmp_path, None) == lib        # zweiter Aufruf: vorhandene


# ------------------------------------------------------------------ Testfälle und 1D-Referenz
def test_reference_1d():
    ref = tool("referenz_1d")
    assert ref.p_sat(100.0) == pytest.approx(101325, rel=0.005) and ref.p_sat(30.0) == pytest.approx(4246, rel=0.002)
    assert ref.latent(30.0) == pytest.approx(2430e3, rel=0.001)
    case = dict(cp=1008.0, p=101325.0, m_dry=28.96, molar=27.3, t_outer=30.0, k_alu=200.0, t_alu=0.002, y_in=0.10,
                t_gas=120.0, u_gas=10.0, h_gas=0.01, width=0.02, length=0.6)
    wet = ref.march(case)
    assert 0.15 < wet["share"] < 0.25 and wet["condensate_kg_s"] == pytest.approx(3.4e-5, rel=0.1)
    assert ref.march(case, n=1200)["condensate_kg_s"] == pytest.approx(wet["condensate_kg_s"], rel=0.005)
    assert ref.march({**case, "t_outer": 70.0})["condensate_kg_s"] == 0.0
    dry = [(x, 3000.0, 30.0) for x in np.linspace(0.002, 0.598, 150)]     # vorgegebene Wandwerte
    assert ref.march(case, dry=dry)["condensate_kg_s"] > 0


def test_start_needs_release(capsys):
    starten = tool("starten")
    runner = SolverDouble()
    assert starten.main(["t1w1_nass"], runner=runner) == 2 and runner.steps == []
    assert "Nichts gestartet" in capsys.readouterr().out


@pytest.mark.parametrize("name", ["t1w1_nass", "t2b"])
def test_test_case_mesh(of_runner, tmp_path, name):
    faelle = tool("faelle")
    meta = faelle.build(name, tmp_path, of_runner, say=lambda _s: None)     # blockMesh, splitMeshRegions, checkMesh
    assert meta["cells"] == faelle.cells(faelle.CASES[name])
    control = (tmp_path / name / "system" / "controlDict").read_text(encoding="utf-8")
    assert "cfdsWallCondensation" in control and "kondProbe" in control
    assert not (tmp_path / name / "postProcessing").exists()


@pytest.mark.solver
@NEEDS_RELEASE
def test_solver_cases(of_runner, tmp_path):
    faelle, starten, auswerten = tool("faelle"), tool("starten"), tool("auswerten")
    for name in faelle.CASES:
        faelle.build(name, tmp_path, of_runner)
    assert starten.main(["--freigabe", "--ziel", str(tmp_path)], runner=of_runner) == 0
    assert all(auswerten.t0(tmp_path) + auswerten.t1(tmp_path) + auswerten.t2(tmp_path))


# ------------------------------------------------------------------ OpenFOAM direkt unter Windows
def test_windows_library_is_copied_into_the_case(tmp_path):
    from cfd_studio.solver.openfoam_manager import WindowsBackend, is_64bit_dll

    lib = foam_lib.ensure_library(CaseRunner(WindowsBackend("C:/OpenFOAM-v2606")), tmp_path)
    assert lib == foam_lib.WINDOWS_LIB                     # nur der Name: kein Leerzeichen, kein Umlaut
    assert is_64bit_dll(tmp_path / lib)
    with pytest.raises(OpenFOAMError, match="v2606.*eingerichtet ist v2412"):
        foam_lib.ensure_library(CaseRunner(WindowsBackend("C:/OpenFOAM-v2412")), tmp_path)


def test_windows_library_matches_the_sources():
    """Quelltext geändert, aber die Windows-Bibliothek nicht neu übersetzt (tools/kondensation_windows/bauen.sh)?"""
    assert foam_lib.windows_versions() == ["v2606"]
    for version in foam_lib.windows_versions():
        assert (foam_lib.WINDOWS_DIR / version / "quellen.txt").read_text(encoding="utf-8").split()[0] == foam_lib.code_hash()


def test_windows_openfoam_loads_the_library(tmp_path):
    """Das echte OpenFOAM unter Windows kennt danach die drei neuen Funktionen (listet nur, rechnet nicht)."""
    import subprocess

    from cfd_studio.solver.openfoam_manager import detect_windows_openfoam

    backend = detect_windows_openfoam()
    if backend is None or backend.version not in foam_lib.windows_versions():
        pytest.skip("kein OpenFOAM für Windows")
    lib = foam_lib.ensure_library(CaseRunner(backend), tmp_path)
    (tmp_path / "system").mkdir()
    (tmp_path / "system" / "controlDict").write_text(
        "FoamFile { version 2.0; format ascii; class dictionary; object controlDict; }\nstartFrom startTime;\n"
        "startTime 0;\nstopAt endTime;\nendTime 1;\ndeltaT 1;\nwriteControl timeStep;\nwriteInterval 1;\n", encoding="utf-8")
    text = ""
    for option in ("-listFunctionObjects", "-listFvOptions"):
        r = subprocess.run(backend.command(tmp_path, ["chtMultiRegionSimpleFoam", "-lib", f'("{lib}")', option]),
                           capture_output=True, timeout=120, **backend.popen_options(tmp_path))
        assert r.returncode == 0, r.stdout[-500:] + r.stderr[-500:]
        text += r.stdout.decode("mbcs", "replace")
    assert all(name in text for name in ("cfdsWallCondensation", "cfdsOutletBackflow", "cfdsCondensationHeat"))
