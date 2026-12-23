"""Rechenmonitor: Ziele, Verlauf, Residuen, Info; Anbindung an Einzelfluid und Baugruppe."""

from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("PySide6.QtCharts", exc_type=ImportError)

from cfd_studio.tests.test_command_manager import assembly  # noqa: E402, F401
from cfd_studio.tests.test_property_manager import app, window  # noqa: E402, F401
from cfd_studio.ui.solver_monitor import SolverMonitor, goal_progress  # noqa: E402


def goal(name="Δp abgas", **kw):
    g = {"name": name, "fluid": "abgas", "unit": "Pa", "value": 12.345, "mean": 12.0, "min": 11.0, "max": 13.0,
         "convergence": True, "converged": False, "variation": 0.04, "tolerance": 0.01,
         "history": [[1.0, 50.0, 100.0], [20.0, 13.0, 12.345]]}
    return {**g, **kw}


@pytest.mark.parametrize("change, value", [
    ({}, 25), ({"converged": True}, 100), ({"variation": 0.0100001}, 99), ({"variation": 0.005}, 99),
    ({"convergence": False}, None), ({"variation": None}, None), ({"variation": 0.0, "converged": False}, 99)])
def test_progress_only_with_criterion(change, value):
    assert goal_progress(goal(**change)) == value


def test_table_plot_and_info(app):  # noqa: F811
    m = SolverMonitor()
    assert not m.cancel_btn.isEnabled()
    m.start("Lauf_001", "OpenFOAM", 1234567, 4)
    assert m.running() and m.cancel_btn.isEnabled() and m.goal_stack.currentWidget() is m.no_goals
    assert m.info["cells"].text() == "1.234.567" and m.info["cores"].text() == "4"
    m.set_goals([goal(), goal("T aus", unit="°C", convergence=False, history=None)])
    assert [m.table.item(0, c).text() for c in range(5)] == ["Δp abgas", "12.35 Pa", "12", "11", "13"]
    assert m.table.cellWidget(0, 5).value() == 25
    assert m.table.cellWidget(1, 5) is None and m.table.item(1, 5).text() == "–"
    assert m.info["iteration"].text() == "100"
    m._open_history(0)
    assert m.tabs.tabText(m.tabs.currentIndex()) == "Verlauf" and m.goal_plot.line.count() == 3
    m.set_goals([goal(converged=True), goal("T aus", convergence=False)])        # Auswahl bleibt, Balken läuft weiter
    assert m.table.cellWidget(0, 5).value() == 100 and m.goal_choice.currentIndex() == 0
    m.set_region_residuals({"abgas": {"residuals": {"p": [1.0, 0.1]}}, "wasser": {"residuals": {"p": [1.0]}}})
    series = m.residual_plot.series
    assert set(series) == {"p (abgas)", "p (wasser)"}
    assert series["p (abgas)"].pen().color() == series["p (wasser)"].pen().color()
    assert series["p (abgas)"].pen().style() != series["p (wasser)"].pen().style()
    m.finish("Berechnung fertig")
    assert not m.running() and not m.cancel_btn.isEnabled() and m.table.rowCount() == 2
    m.start("Lauf_002", has_goals=False)
    assert m.table.rowCount() == 0 and "keine Ziele" in m.no_goals.text()
    assert m.tabs.tabText(m.tabs.currentIndex()) == "Residuen"


def test_assembly_run_feeds_monitor(assembly, monkeypatch, tmp_path):  # noqa: F811
    """Start öffnet den Monitor, Zwischenstände füllen ihn auch ohne Grafik-Zwischenstände, das Ende bleibt stehen."""
    from cfd_studio.postprocessing import live as lv

    w, p = assembly, assembly.cht
    monkeypatch.setattr(lv, "live_goals", lambda *a, **k: [goal()])
    monkeypatch.setattr(lv, "live_convergence", lambda *a, **k: {"abgas": {"residuals": {"p": [1.0, 0.1]}}})
    p.live_check.setChecked(False)
    p._run_name = "Lauf_009"
    p._live = {"run_dir": tmp_path, "setup": p.current_setup(), "openfoam": True}
    monkeypatch.setattr("cfd_studio.ui.cht_panel.QThread.start", lambda self: None)
    p._start("run", lambda r, on_line: None, SimpleNamespace(cancel=lambda: None))
    assert w.monitor.running() and w.monitor.info["run"].text() == "Lauf_009"
    assert not w.monitor_dock.isHidden() and p._monitor_timer.isActive() and not p._live_timer.isActive()
    p._monitor_tick()
    assert w.monitor.table.rowCount() == 1 and "p (abgas)" in w.monitor.residual_plot.series
    cancelled = []
    monkeypatch.setattr(w, "cancel_job", lambda *a: cancelled.append(1))
    w.monitor.cancel_btn.click()
    assert cancelled == [1]
    p._end("Abgebrochen")
    assert not w.monitor.running() and w.monitor.status.text() == "Abgebrochen"
    assert w.monitor.table.rowCount() == 1 and not p._monitor_timer.isActive()


def test_single_fluid_run_feeds_monitor(window):  # noqa: F811
    w = window
    w.current_run = "run-001"
    w.monitor.start("run-001", has_goals=False)
    w.monitor.set_residuals({"p": [1.0, 0.5, 0.1]})
    assert w.monitor.info["iteration"].text() == "3" and "p" in w.residual_plot.series
    w.job_kind = "run"
    w._end_job("converged")
    assert w.monitor.status.text() == "Beendet: konvergiert"
    w.current_run, w.job_kind = None, "study"           # ohne Lauf-Eintrag darf der Monitor nicht weiterlaufen
    w.monitor.start("", has_goals=False)
    w._end_job("failed")
    assert not w.monitor.running() and not w.monitor.cancel_btn.isEnabled()
