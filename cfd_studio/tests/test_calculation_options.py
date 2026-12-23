"""Fenster „Berechnungsoptionen“ wie in SolidWorks Flow: nur wirksame Einstellungen, und sie kommen beim Löser an."""

from __future__ import annotations

import os
import re
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import numpy as np
import pytest

from cfd_studio.solver import cht_case as cc
from cfd_studio.solver import goals as gl
from cfd_studio.tests.test_openfoam_options import _setup

NEW_KEYS = ("stop_on_goals", "analysis_window", "save_interval")


# ------------------------------------------------------------------------------------ Rechenkern
def test_defaults_leave_every_file_unchanged():
    s = _setup()
    assert (s.stop_on_goals, s.analysis_window, s.save_interval) == (True, 0, 0)
    assert not set(NEW_KEYS) & set(s.to_dict())                       # ältere Programmstände lesen die Datei
    for n in (60, 200, 1500, 3000, 3001):
        text = cc._control_dict(_setup(iterations=n))
        assert f"writeInterval   {cc.write_interval(n, cc.SAVE_EVERY)};\n" in text
    other = _setup(stop_on_goals=False, analysis_window=80, save_interval=100)
    back = cc.ChtSetup.from_dict(other.to_dict())
    assert (back.stop_on_goals, back.analysis_window, back.save_interval) == (False, 80, 100)


def test_save_interval_reaches_the_control_dict():
    assert "writeInterval   100;\n" in cc._control_dict(_setup(iterations=3000, save_interval=100))
    assert "writeInterval   500;\n" in cc._control_dict(_setup(iterations=3000, save_interval=500))


def _settling(n: int = 1000, calm: int = 100):
    """Verlauf, der erst in den letzten ``calm`` Iterationen ruhig ist."""
    its = np.arange(10, n + 1, 10, dtype=float)
    vals = np.where(its > n - calm, 100.0, 100.0 + 20.0 * np.sin(its))
    return its, vals


def test_analysis_window_can_be_set():
    goal = [gl.ChtGoal("dp", "f", "dp_total", tolerance=0.01)]
    hist = {"dp_total": _settling()}
    ok, state = gl.evaluate(goal, hist)
    assert not ok and state["dp"]["window"] == 200 and "fixed_window" not in state["dp"]
    ok, state = gl.evaluate(goal, hist, window=80)
    assert ok and state["dp"]["window"] == 80 and state["dp"]["fixed_window"] == 80
    assert gl.summarize(goal, hist, window=80)[0]["fixed_window"] == 80
    assert "fixed_window" not in gl.summarize(goal, hist)[0]
    assert not gl.evaluate(goal, {"dp_total": _settling(60, 60)}, window=80, min_iterations=10)[0]   # zu kurz


def test_equation_goals_use_the_same_window():
    from cfd_studio.solver.equation_goals import EquationGoal, with_equations

    goal = [gl.ChtGoal("dp", "f", "dp_total")]
    eq = [EquationGoal("Doppelt", "2*{dp}")]
    hist = {"dp_total": _settling()}
    assert with_equations(gl.summarize(goal, hist), eq)[1]["window"] == 200
    row = with_equations(gl.summarize(goal, hist, window=80), eq)[1]
    assert row["window"] == 80 and row["mean"] == pytest.approx(200.0)


def test_without_a_convergence_goal_nothing_is_converged():
    """Alle Haken entfernt: Die Rechnung darf nicht sofort als „konvergiert“ enden."""
    its = np.arange(10, 1001, 10, dtype=float)
    hists = {"abgas": {"dp_total": (its, np.full(len(its), 5.0))}}
    on = [gl.ChtGoal("dp", "abgas", "dp_total")]
    assert gl.all_converged(on, hists, 200)
    assert not gl.all_converged([gl.ChtGoal("dp", "abgas", "dp_total", convergence=False)], hists, 200)
    assert not gl.all_converged([], hists, 200) and not gl.all_converged(on, {}, 200)
    assert not gl.all_converged(on, hists, 2000)


def test_which_goals_can_stop_a_run():
    def g(quantity, opening=""):
        return gl.ChtGoal("x", "f", quantity, opening=opening)

    for q in ("dp_total", "dp_static", "v_max", "v_mean", "k_mean", "t_out", "heat_flow"):
        assert gl.stops_run(g(q), "openfoam"), q
    for q in ("t_wall_max", "v_in", "v_out", "p_in", "p_total_in", "flow_out"):
        assert not gl.stops_run(g(q), "openfoam"), q               # der CHT-Löser liefert dafür keinen Verlauf
    assert gl.stops_run(g("flow_out"), "openfoam", has_openings=True)
    assert gl.stops_run(g("p_in", "Ein"), "openfoam")
    assert gl.stops_run(g("v_in"), "own") and not gl.stops_run(g("heat_flow"), "own")
    assert not gl.stops_run(g("p_in", "Ein"), "own")


class FakeRunner:
    """Ersetzt OpenFOAM: schreibt ruhige Verläufe der Function Objects und meldet 400 Iterationen."""

    def __init__(self, setup):
        self.setup, self.control = setup, ""

    def run_step(self, case_dir, cmd, name, on_line=None, check=True):
        if name != "chtMultiRegionSimpleFoam":
            return None
        for f in self.setup.fluids:
            for fo, file, header, values in (
                    ("inlet", "surfaceFieldValue", "weightedAverage(T) weightedAverage(p)", (400.0, 101400.0)),
                    ("outlet", "surfaceFieldValue", "weightedAverage(T) weightedAverage(p)", (350.0, 101325.0)),
                    ("inlet_flow", "surfaceFieldValue", "sum(phi)", (-0.01,)),
                    ("mean", "volFieldValue", "volAverage(mag(U))", (3.0,))):
                d = Path(case_dir) / "postProcessing" / f.name / f"{f.name}_{fo}" / "0"
                d.mkdir(parents=True, exist_ok=True)
                rows = "".join(f"{t} " + " ".join(map(str, values)) + "\n" for t in range(10, 401, 10))
                (d / f"{file}.dat").write_text(f"# Time {header}\n{rows}", encoding="utf-8")
        for t in range(1, 401):
            on_line(f"Time = {t}\n")
        self.control = (Path(case_dir) / "system" / "controlDict").read_text(encoding="utf-8")
        return None


def _run_openfoam(tmp_path, monkeypatch, **kw):
    from cfd_studio.core import cht_workflow as wf

    setup = _setup(**kw)
    mesh = tmp_path / "mesh"
    for region in setup.region_names:
        d = mesh / "constant" / region / "polyMesh"
        d.mkdir(parents=True)
        (d / "owner").write_text("", encoding="utf-8")
    (mesh / "system").mkdir()
    for name in ("fvSchemes", "fvSolution"):
        (mesh / "system" / name).write_text("", encoding="utf-8")
    monkeypatch.setattr(wf, "_require_openings", lambda *a: None)
    monkeypatch.setattr(cc, "write_region_cases", lambda *a, **k: None)
    runner = FakeRunner(setup)
    summary = wf.run_cht_openfoam(None, setup, mesh, tmp_path / "Lauf", runner, lambda line: None)
    return summary, runner.control


def test_openfoam_run_stops_on_converged_goals(tmp_path, monkeypatch):
    summary, control = _run_openfoam(tmp_path, monkeypatch)
    assert summary["goals_stopped"] and re.search(r"stopAt\s+writeNow;", control)


def test_openfoam_run_can_ignore_the_goals(tmp_path, monkeypatch):
    summary, control = _run_openfoam(tmp_path, monkeypatch, stop_on_goals=False)
    assert not summary["goals_stopped"] and re.search(r"stopAt\s+endTime;", control)


def test_openfoam_run_without_ticked_goals_runs_to_the_end(tmp_path, monkeypatch):
    goals = [gl.ChtGoal("dp", "abgas", "dp_total", convergence=False)]
    summary, control = _run_openfoam(tmp_path, monkeypatch, goals=goals)
    assert not summary["goals_stopped"] and re.search(r"stopAt\s+endTime;", control)


def test_openfoam_run_waits_for_the_analysis_window(tmp_path, monkeypatch):
    summary, control = _run_openfoam(tmp_path, monkeypatch, analysis_window=1000)     # länger als der Lauf
    assert not summary["goals_stopped"] and re.search(r"stopAt\s+endTime;", control)
    assert summary["goals"][0]["window"] == 1000


def test_changed_criteria_recompute_reused_flows():
    """Der CFD-Studio-Löser übernimmt unveränderte Strömungen – nicht, wenn anders abgebrochen werden soll."""
    from cfd_studio.core.cht_workflow import criteria_key

    assert criteria_key(_setup()) == []
    assert criteria_key(_setup(stop_on_goals=False)) != criteria_key(_setup(analysis_window=80)) != []


def test_templates_keep_changed_options_only():
    from cfd_studio.core.cht_templates import OPTIONAL_SETTING_KEYS, setting_values

    assert set(OPTIONAL_SETTING_KEYS) == set(NEW_KEYS)
    assert not set(NEW_KEYS) & set(setting_values(_setup()))
    assert setting_values(_setup(analysis_window=80))["analysis_window"] == 80


# ------------------------------------------------------------------------------------ Fenster
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")

from PySide6.QtCore import Qt  # noqa: E402

from cfd_studio.tests.test_command_manager import assembly  # noqa: E402, F401
from cfd_studio.tests.test_property_manager import app, window  # noqa: E402, F401
from cfd_studio.ui import calculation_options_dialog as co  # noqa: E402

TABS = ["Beenden", "Netzverfeinerung", "Lösen", "Speichern"]


@pytest.fixture
def dialog(app):  # noqa: F811
    made = []

    def make(**kw):
        made.append(co.CalculationOptionsDialog(co.CalcOptions(**kw)))
        return made[-1]

    yield make
    for d in made:
        d.deleteLater()


def shown(d, key):
    return key in d.items and not d.items[key].isHidden()


def assembly_values(**kw):
    goals = [gl.ChtGoal("dp", "abgas", "dp_total"), gl.ChtGoal("Q", "abgas", "heat_flow", True, 0.005),
             gl.ChtGoal("Twand", "abgas", "t_wall_max", False)]
    return dict(solver="openfoam", solvers=[("openfoam", "OpenFOAM"), ("own", "CFD Studio")], max_iterations=3000,
                stop_on_goals=True, analysis_window=0, goals=goals, map_previous=True, own_start=False,
                second_order=True, save_interval=0) | kw


def test_looks_like_flow(dialog):
    d = dialog(**assembly_values())
    assert d.windowTitle() == "Berechnungsoptionen"
    assert [d.tabs.tabText(i) for i in range(d.tabs.count())] == TABS
    for tree in d.trees.values():
        assert [tree.headerItem().text(c) for c in range(tree.columnCount())] == ["Parameter", "Wert"]
    assert [b.text() for b in d.findChildren(QtWidgets.QPushButton)] == ["OK", "Abbrechen", "Hilfe"]


def test_ok_without_changes_returns_the_same_values(dialog):
    values = assembly_values()
    assert dialog(**values).options() == co.CalcOptions(**values)


def test_rows_follow_the_solver(dialog):
    d = dialog(**assembly_values())
    for key in ("max_iterations", "stop_on_goals", "analysis_window", "goal0", "goal1", "solver", "map_previous",
                "own_start", "save_interval"):
        assert shown(d, key), key
    assert not shown(d, "goal2") and not shown(d, "second_order")        # ohne Wirkung bei OpenFOAM
    assert "max_iterations" in d.items and "residual_p" not in d.items
    d.widgets["solver"].setCurrentIndex(1)
    for key in ("max_iterations", "goal1", "own_start", "save_interval"):
        assert not shown(d, key), key
    assert shown(d, "goal0") and shown(d, "second_order") and shown(d, "stop_on_goals")
    assert d.options().solver == "own" and d.options().max_iterations == 3000


def test_values_are_read_back(dialog):
    d = dialog(**assembly_values())
    d.widgets["max_iterations"].setValue(1200)
    d.items["stop_on_goals"].setCheckState(0, Qt.Unchecked)
    d.widgets["analysis_window"].setValue(20)                           # zu klein für eine Aussage
    d.items["goal0"].setCheckState(0, Qt.Unchecked)
    d.widgets["goal1"].setValue(0.2)
    d.items["own_start"].setCheckState(0, Qt.Checked)
    d.widgets["t_start_fluid"].setValue(80)
    d.widgets["save_interval"].setValue(100)
    o = d.options()
    assert (o.max_iterations, o.stop_on_goals, o.analysis_window, o.save_interval) == (1200, False, 50, 100)
    assert (o.goals[0].convergence, o.goals[1].tolerance, o.own_start, o.t_start_fluid) == (False, 0.002, True, 80)


def test_netzverfeinerung_has_no_dead_setting(dialog):
    d = dialog(**assembly_values())
    tree = d.trees["Netzverfeinerung"]
    assert tree.topLevelItemCount() == 1 and tree.itemWidget(tree.topLevelItem(0), 1) is None
    assert not tree.topLevelItem(0).flags() & Qt.ItemIsUserCheckable
    assert "nicht während der Rechnung" in d.notes["Netzverfeinerung"].text()


@pytest.mark.parametrize("turbulent,expected", [(True, {"residual_p", "residual_turbulence"}),
                                                (False, {"residual_p", "residual_u"}),
                                                (None, {"residual_p", "residual_u", "residual_turbulence"})])
def test_single_fluid_shows_the_residuals_that_count(dialog, turbulent, expected):
    d = dialog(max_iterations=500, residual_p=1e-5, residual_u=1e-6, residual_turbulence=1e-6, turbulent=turbulent,
               monitor_interval=100)
    assert {k for k in d.items if k.startswith("residual") and shown(d, k)} == expected
    assert shown(d, "monitor_interval") and not {"solver", "stop_on_goals", "save_interval"} & set(d.items)
    assert d.widgets["monitor_interval"].minimum() == 100
    assert d.options() == co.CalcOptions(max_iterations=500, residual_p=1e-5, residual_u=1e-6,
                                         residual_turbulence=1e-6, turbulent=turbulent, monitor_interval=100)


# --------------------------------------------------------------------------------- Baugruppe
def test_assembly_ok_without_changes_changes_nothing(assembly):  # noqa: F811
    p = assembly.cht
    before = p.current_setup().to_dict()
    stored = p.project.setup
    assert co.open_for(p, co.panel_options(p))
    assert p.current_setup().to_dict() == before and p.project.setup is stored


def test_assembly_options_reach_the_setup(assembly):  # noqa: F811
    p = assembly.cht
    o = co.panel_options(p)
    assert o.solver == "openfoam" and o.goals and o.max_iterations == p.iterations.value()
    o.max_iterations, o.stop_on_goals, o.analysis_window, o.save_interval = 1100, False, 120, 100
    o.goals[0].tolerance = 0.033
    assert co.open_for(p, o)
    s = p.current_setup()
    assert (s.iterations, s.stop_on_goals, s.analysis_window, s.save_interval) == (1100, False, 120, 100)
    assert s.active_goals()[0].tolerance == pytest.approx(0.033) and p.iterations.value() == 1100
    assert p.project.setup["analysis_window"] == 120                    # gespeichert wie bei „Ausführen“
    assert p.goal_table.cellWidget(0, 4).value() == pytest.approx(3.3)
    p._fill_tables(s)                                                   # neu laden behält die Werte
    assert p.current_setup().analysis_window == 120 and co.panel_options(p).stop_on_goals is False


def test_dialog_opens_from_menu_tree_and_page(assembly, monkeypatch):  # noqa: F811
    seen = []
    monkeypatch.setattr(co.CalculationOptionsDialog, "exec", lambda self: seen.append(self.values) or 0)
    before = assembly.cht.current_setup().to_dict()
    assert assembly.act_calc_options in assembly.m_run.actions() and assembly.act_calc_options.isEnabled()
    assembly.act_calc_options.trigger()
    assembly.cht.options_btn.click()
    p = assembly.cht
    p.settings.tree_folders = {"solver": True}                  # nicht in Flows Baum, über „Baum anpassen“
    p._refresh_tree()
    item = next(i for i in p.tree.findItems("Rechensteuerung", Qt.MatchStartsWith | Qt.MatchRecursive))
    menu = p.build_tree_menu(item)
    next(a for a in menu.actions() if a.text() == "Berechnungsoptionen …").trigger()
    assert len(seen) == 3 and p.current_setup().to_dict() == before      # Abbrechen ändert nichts


# --------------------------------------------------------------------------------- Einzelfluid
def test_single_fluid_options(window):  # noqa: F811
    o = co.fluid_options(window)
    assert o.solver is None and o.turbulent is True and o.monitor_interval == 100
    window.modified = False
    assert window.open_calculation_options(o) and not window.modified      # OK ohne Änderung
    o.max_iterations, o.residual_p, o.monitor_interval = 700, 1e-4, 250
    assert window.open_calculation_options(o)
    c = window.solver_panel.controls()
    assert (c.max_iterations, c.residual_p, c.monitor_interval) == (700, 1e-4, 250)
    assert window.flow.controls == c
    window._on_changed()                                                # die Seite darf den Abstand nicht verlieren
    assert window.flow.controls.monitor_interval == 250
    window.solver_panel.set_values(c, window.solver_panel.selected_profile())
    assert window.solver_panel.controls().monitor_interval == 250
