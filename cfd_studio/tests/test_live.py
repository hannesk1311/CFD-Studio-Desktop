"""Zwischenstände während der Rechnung: Zeitschritte finden, Zielgrößen lesen, im Panel anzeigen."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

from cfd_studio.postprocessing import live as lv  # noqa: E402
from cfd_studio.solver import goals as gl  # noqa: E402
from cfd_studio.solver.openfoam_manager import detect_local_backend  # noqa: E402


def _touch(path, text="x", age=10.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    t = time.time() - age
    os.utime(path, (t, t))
    os.utime(path.parent, (t, t))


def test_live_state_finds_latest_and_skips_unsettled(tmp_path):
    run = tmp_path / "lauf"
    _touch(run / "abgas" / "0" / "U")
    _touch(run / "abgas" / "50" / "U")
    _touch(run / "abgas" / "100" / "U")
    _touch(run / "wasser" / "processor0" / "40" / "U")       # Parallelrechnung, noch nicht zusammengeführt
    _touch(run / "rohr" / "0" / "T", age=0.0)                 # wird gerade geschrieben
    st = lv.live_state(run, ["abgas", "wasser", "leer"], ["rohr"])
    assert st.fluid_names == ["abgas", "wasser"] and st.iteration == 100
    assert not st.has_temperature and st.solid_dirs == []
    assert (run / "abgas" / "case.foam").exists()
    # später: Festkörper fertig, Energierechnung hat T im Fluid geschrieben → neue Signatur
    st2 = lv.live_state(run, ["abgas", "wasser"], ["rohr"], now=time.time() + 5)
    assert st2.solid_dirs == [run / "rohr"] and st2.has_temperature
    assert st2.signature != st.signature
    _touch(run / "abgas" / "100" / "T")
    st3 = lv.live_state(run, ["abgas"], [], now=time.time() + 5)
    assert st3.has_temperature
    # neuer Zeitschritt, der sich noch ändert: alter Stand bleibt gültig, kein halber Zeitschritt
    _touch(run / "abgas" / "150" / "U", age=0.0)
    assert lv.live_state(run, ["abgas"]).iteration == 100
    assert lv.live_state(tmp_path / "fehlt", ["abgas"]).empty


def _dat(folder, header, rows):
    d = folder / "0"
    d.mkdir(parents=True, exist_ok=True)
    lines = ["# Region type : patch", "# Time " + "\t".join(header)]
    lines += ["\t".join(f"{x:g}" for x in r) for r in rows]
    (d / "surfaceFieldValue.dat").write_text("\n".join(lines) + "\n")


def test_live_goals_until_current_iteration(tmp_path):
    pp = tmp_path / "abgas" / "postProcessing"
    its = np.arange(1, 121)
    p_in = 300 + 50 * np.exp(-its / 30.0)
    _dat(pp / "goal_inlet", ["areaAverage(p)", "areaAverage(total(p))"], np.column_stack([its, p_in, p_in + 20]))
    _dat(pp / "goal_outlet", ["areaAverage(p)", "areaAverage(total(p))"],
         np.column_stack([its, np.zeros_like(p_in), np.full_like(p_in, 5.0)]))
    goals = [gl.ChtGoal("Δp Abgas", "abgas", "dp_total", convergence=True, tolerance=0.01)]
    setup = SimpleNamespace(fluids=[SimpleNamespace(name="abgas"), SimpleNamespace(name="wasser")],
                            active_goals=lambda: goals)
    out = lv.live_goals(tmp_path, setup, densities={"abgas": 0.7})
    assert len(out) == 1 and out[0]["name"] == "Δp Abgas"
    its_h, vals = out[0]["history"]
    assert its_h[-1] == 120 and vals[-1] == pytest.approx(0.7 * (p_in[-1] + 15), rel=1e-6)
    # kaputte (halb geschriebene) Datei bricht nichts ab
    (pp / "goal_outlet" / "0" / "surfaceFieldValue.dat").write_text("# Time\n1 2 3\nabc")
    assert isinstance(lv.live_goals(tmp_path, setup, densities={"abgas": 0.7}), list)
    assert lv.live_goals(tmp_path, SimpleNamespace(fluids=[], active_goals=lambda: [])) == []


backend = detect_local_backend()
needs_of = pytest.mark.skipif(backend is None or shutil.which("decomposePar") is None,
                              reason="OpenFOAM nicht installiert")


@pytest.fixture(scope="module")
def pipe_case(tmp_path_factory):
    from cfd_studio.core.validation_manager import run_pipe_validation
    from cfd_studio.physics.materials import WATER_20C
    from cfd_studio.physics.models import PipeMesh, PipeSetup, TurbulenceModel
    from cfd_studio.solver.openfoam_manager import CaseRunner

    setup = PipeSetup(diameter=0.05, length=1.0, fluid=WATER_20C, inlet_velocity=1.0,
                      turbulence=TurbulenceModel.K_OMEGA_SST,
                      mesh=PipeMesh(n_core=6, n_radial=4, n_axial=40, wall_grading=1.5))
    d = tmp_path_factory.mktemp("live") / "case"
    run_pipe_validation(setup, d, CaseRunner(backend))
    return d


@needs_of
def test_decomposed_intermediate_is_readable(pipe_case, tmp_path):
    """Zwischenstand einer Parallelrechnung (nur processor*/) lässt sich ohne Zusammenführen lesen."""
    from cfd_studio.postprocessing import visualization as vis
    from cfd_studio.solver import foam_io

    case = tmp_path / "abgas"
    shutil.copytree(pipe_case, case)
    (case / "system" / "decomposeParDict").write_text(
        "FoamFile { version 2.0; format ascii; class dictionary; object decomposeParDict; }\n"
        "numberOfSubdomains 2;\nmethod scotch;\n")
    r = subprocess.run(backend.command(case, ["decomposePar", "-latestTime", "-force"]), cwd=case,
                       capture_output=True, text=True)
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]
    latest = foam_io.latest_time_dir(case).name
    for t, p in foam_io.time_directories(case):
        if t > 0:
            shutil.rmtree(p)
    st = lv.live_state(case.parent, ["abgas"], now=time.time() + 10)
    assert st.fluid_names == ["abgas"] and st.iteration == float(latest)
    data = vis.load_case_result(case, 998.0)
    ref = vis.load_case_result(pipe_case, 998.0)
    assert data.internal.n_cells == ref.internal.n_cells and "U_mag" in data.fields and data.time == float(latest)


@needs_of
def test_panel_shows_intermediate_during_run(pipe_case, tmp_path):
    """Im Panel: Zwischenstand im Längsschnitt, Zielgrößen aus der laufenden Rechnung, danach Endergebnis."""
    QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
    pytest.importorskip("gmsh")
    from cfd_studio.app.config import AppSettings
    from cfd_studio.ui.main_window import MainWindow

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    run = tmp_path / "lauf"
    shutil.copytree(pipe_case, run / "wasser")
    for p in (run / "wasser").rglob("*"):
        os.utime(p, (time.time() - 10, time.time() - 10))
    pp = run / "wasser" / "postProcessing"
    its = np.arange(1, 31)
    _dat(pp / "goal_inlet", ["areaAverage(p)", "areaAverage(total(p))"],
         np.column_stack([its, np.full(30, 2.0), np.full(30, 2.5)]))
    _dat(pp / "goal_outlet", ["areaAverage(p)", "areaAverage(total(p))"],
         np.column_stack([its, np.zeros(30), np.full(30, 0.5)]))
    goals = [gl.ChtGoal("Δp Wasser", "wasser", "dp_total")]
    fluid = SimpleNamespace(name="wasser", t_inlet=20.0, t_mean=None, kind="liquid")
    setup = SimpleNamespace(fluids=[fluid], solids=[], active_goals=lambda: goals)

    w = MainWindow(AppSettings(), settings_file=tmp_path / "settings.json", backend_factory=lambda s: backend)
    try:
        panel = w._cht_panel()
        panel._live = {"run_dir": run, "setup": setup, "openfoam": False}
        panel.worker = object()                           # „Rechnung läuft“
        panel._live_cam = False
        panel.field_combo.setCurrentIndex(panel.field_combo.findData("T"))
        panel._live_tick()                                # sonst nach LIVE_INTERVAL_MS über den Timer
        deadline = time.time() + 60
        while panel._live_future is not None and time.time() < deadline:
            app.processEvents()
            time.sleep(0.05)
        app.processEvents()
        assert panel._live_sig, "kein Zwischenstand gefunden"
        assert "Zwischenstand Iteration" in getattr(panel.view3d, "caption", ""), panel.view3d.message.text()
        assert "Temperatur folgt" in panel.view3d.caption        # noch keine Energierechnung → Geschwindigkeit
        assert panel.view3d.data is not None and panel.view3d.data.internal.n_cells > 1000
        names = [panel.goal_list.item(i).text() for i in range(panel.goal_list.count())]
        assert names == ["Δp Wasser"] and panel._run_goals()[0]["history"][0][-1] == 30
        mon = panel.live_monitor.text()                    # Rechenmonitor: Iteration und Zielgröße mit ✘
        assert not panel.live_monitor.isHidden() and mon.startswith("Iteration 30"), mon
        assert panel._live_axis is not None and panel._live_cam  # Schnittrichtung gemerkt, Kamera gesetzt
        assert panel.goal_figure.dpi == 100 and panel.conv_figure.dpi == 100   # unabhängig von matplotlibrc
        assert "Δp Wasser 2000 Pa ✘ (Fenster läuft)" in mon, mon      # 2 m²/s² · ρ ≈ 1000
        sig = panel._live_sig
        panel._live_tick()                                 # nichts Neues → kein erneutes Laden
        assert panel._live_future is None and panel._live_sig == sig
        panel.live_check.setChecked(False)                 # abschalten: Timer aus
        assert not panel._live_timer.isActive() and panel._live_goals is None
        panel.worker = None
        panel._live = None
    finally:
        w.modified = False
        w.close()
        w.deleteLater()
        app.processEvents()


def test_monitor_text_and_live_convergence(tmp_path):
    """Rechenmonitor: Iteration, Laufzeit, Ziele mit ✔/✘; Residuen aus dem laufenden Log."""
    its = np.arange(1, 301, dtype=float)
    osc = 465 * (1 + 0.015 * np.sin(its * 0.9))
    goals = gl.summarize([gl.ChtGoal("Δp_t wasser", "wasser", "dp_total"),
                          gl.ChtGoal("v wasser", "wasser", "v_mean", convergence=False)],
                         {"dp_total": (its, osc), "v_mean": (its, np.full(300, 0.13))})
    text = lv.monitor_text(goals, None, 125.0)
    head, *rows = text.splitlines()
    assert head == "Iteration 300 · Laufzeit 2:05 · Ziele konvergiert 1/1"
    assert rows == [f"Δp_t wasser {goals[0]['mean']:.4g} Pa ✔ (Mittelwert stabil)"]   # nur Ziele mit Konvergenz
    assert lv.monitor_text([], 40.0, 3700.0) == "Iteration 40 · Laufzeit 1:01:40"
    two = goals + gl.summarize([gl.ChtGoal("Δp_t abgas", "abgas", "dp_total")],
                               {"dp_total": (its[:45], osc[:45])})
    assert lv.monitor_text(two, None, None).startswith("Iteration wasser 300, abgas 45 · Ziele konvergiert 1/2")

    sub = tmp_path / "wasser"
    sub.mkdir()
    lines = []
    for i in range(1, 6):
        lines += [f"Time = {i}", "",
                  f"smoothSolver:  Solving for Ux, Initial residual = {10.0 ** -i}, Final residual = 1e-9, "
                  "No Iterations 2",
                  f"GAMG:  Solving for p, Initial residual = {2 * 10.0 ** -i}, Final residual = 1e-9, "
                  "No Iterations 5", ""]
    (sub / "log.solver").write_text("\n".join(lines), encoding="utf-8")
    hist = lv.live_convergence(tmp_path, ["wasser", "abgas"], goals)
    assert list(hist) == ["wasser"]                        # abgas hat noch nichts → weggelassen
    assert hist["wasser"]["residuals"]["Ux"][:5] == pytest.approx([1e-1, 1e-2, 1e-3, 1e-4, 1e-5])
    assert hist["wasser"]["goal_iterations"][-1] == 300


@needs_of
def test_openfoam_multiregion_intermediate(pipe_case, tmp_path):
    """Zwischenstand eines Mehrbereichsfalls (chtMultiRegion): je Bereich T in °C, U_mag, p relativ zum Auslass."""
    from cfd_studio.postprocessing import visualization as vis
    from cfd_studio.solver import foam_io

    run = tmp_path / "lauf"
    latest = foam_io.latest_time_dir(pipe_case)
    shutil.copytree(pipe_case / "system", run / "system")
    for region in ("wasser", "rohr"):
        shutil.copytree(pipe_case / "constant" / "polyMesh", run / "constant" / region / "polyMesh")
        (run / "0" / region).mkdir(parents=True)
        out = run / "200" / region
        out.mkdir(parents=True)
        t = (latest / "p").read_text().replace("object      p;", "object      T;").replace("object p;", "object T;")
        (out / "T").write_text(t)                           # Werte von p als Temperatur in K
        if region == "wasser":
            shutil.copy2(latest / "U", out / "U")
            shutil.copy2(latest / "p", out / "p")
    p_int = np.asarray(foam_io.read_field(latest / "p").internal, dtype=float)
    data = vis.load_cht_live(run, run / "200", {"wasser": (998.0, 0.5)}, ["rohr"])
    assert [d.solid for d in data] == [False, True]
    w, r = data
    assert w.time == 200.0 and "U_mag" in w.internal.cell_data
    assert np.allclose(np.sort(w.internal.cell_data["p_pa"]), np.sort(p_int - 0.5))
    assert np.allclose(np.sort(r.internal.cell_data["T"]), np.sort(p_int - 273.15))
    assert r.wall is not None and r.wall.n_cells > 0


def test_cht_log_residuals_per_region_incremental(tmp_path):
    """Residuen je Bereich aus dem Log von chtMultiRegionSimpleFoam, erster Wert je Iteration, stückweise."""
    from cfd_studio.postprocessing.cht_results import cht_log_residuals, convergence_history

    def it(n):
        return (f"Time = {n}\n\nSolving for fluid region abgas\n"
                f"smoothSolver:  Solving for Ux, Initial residual = {0.1 / n}, Final residual = 1e-5, No Iterations 1\n"
                f"GAMG:  Solving for p_rgh, Initial residual = {0.2 / n}, Final residual = 1e-5, No Iterations 3\n"
                f"GAMG:  Solving for p_rgh, Initial residual = 0.9, Final residual = 1e-5, No Iterations 2\n\n"
                "Solving for solid region rohr\n"
                f"DICPCG:  Solving for h, Initial residual = {0.01 / n}, Final residual = 1e-7, No Iterations 2\n")
    log = tmp_path / "log.chtMultiRegionSimpleFoam"
    log.write_text(it(1) + it(2) + "GAMG:  Solving for p_rgh, Initial resid")     # letzte Zeile halb
    r = cht_log_residuals(log)
    assert r["abgas"]["p_rgh"] == pytest.approx([0.2, 0.1]) and r["rohr"]["h"] == pytest.approx([0.01, 0.005])
    with open(log, "a") as fh:                              # Rechnung läuft weiter
        fh.write("ual = 0.5, Final residual = 1e-5, No Iterations 2\n" + it(4))
    r = cht_log_residuals(log)
    assert r["abgas"]["Ux"] == pytest.approx([0.1, 0.05, 0.025])
    assert r["abgas"]["p_rgh"] == pytest.approx([0.2, 0.1, 0.05])  # 2. Korrektor derselben Iteration zählt nicht
    hist = convergence_history(tmp_path, {"fluids": {"abgas": {}}, "goals": []})
    assert list(hist) == ["abgas"] and hist["abgas"]["residuals"]["Ux"][-1] == pytest.approx(0.025)
