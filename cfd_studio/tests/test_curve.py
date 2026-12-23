import os
import numpy as np

import pytest

from cfd_studio.core.step_workflow import CurvePoint, CurveResult, fit_curve


def _points(exponent, n=4, status="converged"):
    return [CurvePoint(f, 1e-3 * f, 2e5 * (1e-3 * f) ** exponent, 0.5, status, f"punkt{i}")
            for i, f in enumerate((0.5, 1.0, 1.5, 2.0)[:n])]


def test_fit_turbulent_and_laminar():
    c = fit_curve(_points(1.85), "velocity")
    assert c.exponent == pytest.approx(1.85) and "turbulent" in c.message
    assert c.pressure_drop_at(1e-3) == pytest.approx(2e5 * 1e-3 ** 1.85)
    lam = fit_curve(_points(1.0), "flow_rate")
    assert lam.exponent == pytest.approx(1.0) and "laminar" in lam.message


def test_unconverged_points_are_excluded():
    pts = _points(1.8)
    pts[1].status = "diverged"
    c = fit_curve(pts, "velocity")
    assert c.exponent == pytest.approx(1.8) and "nicht konvergiert" in c.message
    few = fit_curve(_points(1.8, n=1), "velocity")
    assert few.exponent is None and "Zu wenige" in few.message


def test_implausible_exponent_flagged_and_roundtrip():
    c = fit_curve(_points(3.0), "velocity")
    assert "unplausibel" in c.message
    assert CurveResult.from_dict(c.to_dict()) == c


def test_parse_factors():
    pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
    from cfd_studio.ui.main_window import parse_factors

    assert parse_factors("0,5  0,75 1;1,5") == (0.5, 0.75, 1.0, 1.5)
    assert parse_factors("1 x") == ()


def test_results_panel_shows_curve():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
    from cfd_studio.ui.results_panel import ResultsPanel

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    panel = ResultsPanel()
    panel.show_curve(fit_curve(_points(1.85), "velocity"), "kennlinie-1")
    assert panel.values.rowCount() == 4 and panel.tabs.tabText(1) == "Diagramm"
    assert panel.checks.item(0, 1).data(256) == "ok"          # Qt.UserRole: Haken-Symbol statt Zeichen im Text
    panel.deleteLater()
    app.processEvents()


def test_series_report_pdf(tmp_path):
    import json

    from cfd_studio.core.step_workflow import CURVE_FILE
    from cfd_studio.postprocessing.report import build_series_report

    (tmp_path / CURVE_FILE).write_text(json.dumps(fit_curve(_points(1.8), "velocity").to_dict()), encoding="utf-8")
    pdf = build_series_report(tmp_path, tmp_path / "k.pdf", "Test")
    assert pdf.read_bytes()[:4] == b"%PDF" and pdf.stat().st_size > 10_000
    with pytest.raises(ValueError):
        build_series_report(tmp_path / "leer", tmp_path / "x.pdf")


def test_pump_operating_point():
    from cfd_studio.core.step_workflow import parse_pump_curve

    c = fit_curve(_points(2.0), "velocity")            # Δp = 2e5·Q²
    c.pump = parse_pump_curve("0 0,05\n# Kommentar\n10 0,02\n20 0", 1000.0)
    q, dp = c.operating_point()
    assert dp == pytest.approx(2e5 * q**2, rel=1e-6)
    pump_dp = np.interp(q, [p[0] for p in c.pump], [p[1] for p in c.pump])
    assert dp == pytest.approx(pump_dp, rel=1e-3)
    assert CurveResult.from_dict(c.to_dict()).operating_point() == pytest.approx((q, dp))
    weak = fit_curve(_points(2.0), "velocity")
    weak.pump = parse_pump_curve("0 0,0001\n1 0", 1000.0)
    assert weak.operating_point() is None or weak.operating_point()[0] < 1 / 3600
    with pytest.raises(ValueError):
        parse_pump_curve("10", 1000.0)


def test_extrapolation_flag():
    c = fit_curve(_points(1.8), "velocity")      # Q = 0,5 … 2 l/s
    assert not c.extrapolated(1.2e-3) and c.extrapolated(3e-3) and c.extrapolated(0.2e-3)
