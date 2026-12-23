"""Netzstudie: Bewertung (GCI) und Anzeige, ohne OpenFOAM."""

import json
import os

import pytest

from cfd_studio.core.step_workflow import (
    STUDY_FILE, MeshStudyResult, StudyLevel, evaluate_study, read_study,
)


def levels(dps, status="converged"):
    cells = (40_000, 87_880, 193_067)   # Faktor 1,3 je Richtung
    return [StudyLevel(f, n, dp, dp / 500, status, f"run{i}")
            for i, (f, n, dp) in enumerate(zip((1.0, 1.3, 1.69), cells, dps), 1)]


def test_converging_study_passes():
    # Δp(h) = 270 + 10·h² mit h ~ 1/Faktor (40 Pa Fehler ergäbe GCI ≈ 6 %)
    dps = [270 + 10 / f**2 for f in (1.0, 1.3, 1.69)]
    s = evaluate_study(levels(dps))
    assert s.monotonic and s.passed
    assert s.extrapolated == pytest.approx(270, rel=0.01)
    assert s.observed_order == pytest.approx(2.0, abs=0.1)


def test_oscillating_study_uses_half_range():
    # Messwerte der Bogenstudie: Schwankung ohne Trend, ±0,9 %
    s = evaluate_study(levels([275.59, 270.80, 275.55]))
    assert s.monotonic is False and s.extrapolated is None
    assert s.uncertainty == pytest.approx(0.5 * 4.79 / 273.98, rel=1e-3)
    assert s.passed and "±0.9%" in s.message
    wide = evaluate_study(levels([290.0, 270.0, 285.0]))
    assert not wide.passed and "Netzabhängig" in wide.message


def test_unconverged_level_blocks_assessment():
    lv = levels([300.0, 290.0, 285.0])
    lv[1].status = "max_iterations"
    s = evaluate_study(lv)
    assert s.gci_fine is None and not s.passed
    assert "Nicht alle Netze" in s.message


def test_study_file_roundtrip(tmp_path):
    s = evaluate_study(levels([290.0, 280.0, 276.0]))
    (tmp_path / STUDY_FILE).write_text(json.dumps(s.to_dict()))
    again = read_study(tmp_path)
    assert isinstance(again, MeshStudyResult)
    assert again.levels == s.levels and again.gci_fine == pytest.approx(s.gci_fine)
    assert read_study(tmp_path / "fehlt") is None


def test_results_panel_shows_study():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
    from cfd_studio.ui.results_panel import ResultsPanel

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    assert app is not None
    panel = ResultsPanel()
    panel.show_study(evaluate_study(levels([270 + 10 / f**2 for f in (1.0, 1.3, 1.69)])), "studie-1")
    assert "Netzunabhängig" in panel.summary.text()
    assert panel.values.rowCount() == 6
    assert panel.checks.item(0, 1).data(256) == "ok"          # Qt.UserRole: Haken-Symbol statt Zeichen im Text
    panel.deleteLater()      # vor dem Ende der Qt-Anwendung abräumen (Matplotlib-Zeichenfläche)
    app.processEvents()


def test_study_includes_heat_flow():
    lv = levels([270 + 10 / f**2 for f in (1.0, 1.3, 1.69)])
    for level, q in zip(lv, (5200.0, 5050.0, 5010.0)):
        level.heat_flow = q
    s = evaluate_study(lv)
    assert s.heat is not None and s.heat["label"] == "Wärmestrom" and s.heat["monotonic"]
    assert "Wärmestrom" in s.message
    assert s.passed == (s.uncertainty < 0.05 and s.heat["passed"])
    # stark netzabhängiger Wärmestrom lässt die Studie scheitern, auch wenn Δp passt
    for level, q in zip(lv, (6000.0, 5000.0, 4200.0)):
        level.heat_flow = q
    bad = evaluate_study(lv)
    assert not bad.heat["passed"] and not bad.passed
    from cfd_studio.core.step_workflow import MeshStudyResult
    assert MeshStudyResult.from_dict(bad.to_dict()).heat == bad.heat


def test_divergent_study_is_not_independent():
    # gemessen am Bogen (Stufe 1): Änderung wächst bei Verfeinerung
    lv = levels([268.24, 267.65, 252.54])
    s = evaluate_study(lv)
    assert not s.passed and s.monotonic
    assert "zunehmend" in s.message and s.extrapolated is None
    from cfd_studio.postprocessing.calculations import grid_convergence_index

    g = grid_convergence_index(252.54, 267.65, 268.24, 1.2, 1.2)
    assert g.monotonic and g.divergent
    assert not grid_convergence_index(270.4, 271.0, 274.0, 1.3, 1.3).divergent


def test_results_panel_study_plot():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
    from cfd_studio.ui.results_panel import ResultsPanel

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    lv = levels([275.59, 270.80, 275.55])
    for level, q in zip(lv, (13035.0, 13124.0, 13071.0)):
        level.heat_flow = q
    panel = ResultsPanel()
    panel.show_study(evaluate_study(lv), "s")
    assert panel.tabs.tabText(1) == "Diagramm"
    if panel.figure is not None:
        assert len(panel.figure.axes) == 2                  # Δp und Wärmestrom
    assert panel.checks.rowCount() == 2
    panel.deleteLater()
    app.processEvents()


def test_read_study_reevaluates(tmp_path):
    import json

    from cfd_studio.core.step_workflow import STUDY_FILE, read_study

    stale = evaluate_study(levels([268.24, 267.65, 252.54])).to_dict()
    stale["message"], stale["gci_fine"], stale["uncertainty"] = "alt: netzunabhängig", 0.002, 0.002
    (tmp_path / STUDY_FILE).write_text(json.dumps(stale), encoding="utf-8")
    s = read_study(tmp_path)
    assert not s.passed and "zunehmend" in s.message
