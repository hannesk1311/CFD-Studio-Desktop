"""Sonde (Werte unter dem Mauszeiger, anheften), Min/Max-Marken und Transparenz der Modellhülle."""
import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pv = pytest.importorskip("pyvista")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtWidgets import QApplication  # noqa: E402

from cfd_studio.postprocessing import features as ft  # noqa: E402
from cfd_studio.postprocessing import probe as pr  # noqa: E402
from cfd_studio.postprocessing import visualization as vis  # noqa: E402
from cfd_studio.ui.view3d_panel import View3DPanel  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def channel() -> vis.ResultData:
    """Quader 100 × 20 × 20 mm, T = 20 + 500·x (°C), U entlang x."""
    grid = pv.ImageData(dimensions=(21, 5, 5), spacing=(0.005, 0.005, 0.005)).cast_to_unstructured_grid()
    for points, data in ((np.asarray(grid.points), grid.point_data),
                         (np.asarray(grid.cell_centers().points), grid.cell_data)):
        data["T"] = 20.0 + 500.0 * points[:, 0]
        data["U"] = np.column_stack([np.ones(len(points)), np.zeros(len(points)), np.zeros(len(points))])
        data["U_mag"] = np.ones(len(points))
    wall = grid.extract_surface(algorithm="dataset_surface")
    wall.cell_data["wallHeatFlux"] = np.asarray(wall.cell_centers().points)[:, 0] * 1000.0
    return vis.ResultData(grid, wall, None, 1.0)


def test_value_at_point_and_wall():
    d = channel()
    assert pr.value_at([d], (0.05, 0.01, 0.01), "T") == pytest.approx(45.0, abs=0.1)
    assert pr.value_at([d], (0.05, 0.0, 0.01), "T") == pytest.approx(45.0, abs=1.5)       # auf der Wand
    assert pr.value_at([d], (0.05, 0.01, 0.0), "wallHeatFlux") == pytest.approx(50.0, abs=3.0)
    assert pr.value_at([d], (0.05, 0.01, 0.01), "vx") == pytest.approx(1.0)              # abgeleitet
    assert pr.value_at([d], (1.0, 1.0, 1.0), "T") is None
    assert pr.value_at([d], (0.05, 0.01, 0.01), "p_pa") is None


def test_extremes_in_all_regions():
    d, other = channel(), channel()
    other.internal.cell_data["T"] = np.asarray(other.internal.cell_data["T"]) + 100.0
    (lo, lo_at), (hi, hi_at) = pr.extremes([d, other], "T")
    assert lo == pytest.approx(21.25) and hi == pytest.approx(168.75)
    assert lo_at[0] == pytest.approx(0.0025) and hi_at[0] == pytest.approx(0.0975)
    (lo, _), (hi, _) = pr.extremes([d], "wallHeatFlux")
    assert lo == pytest.approx(0.0) and hi == pytest.approx(100.0)
    assert pr.extremes([d], "p_pa") is None


def test_value_text_uses_display_unit():
    assert pr.value_text("T", 45.0) == "Temperatur 45 °C"
    assert pr.value_text("U_mag", 1.25) == "Geschwindigkeit 1.25 m/s"


def panel(app) -> View3DPanel:
    v = View3DPanel(static=True)
    v.resize(900, 650)
    v.data = channel()
    v.features = [ft.ResultFeature("cut", "S", params={"field": "T", "orientation": "z"})]
    v._set_mode("result")
    v.render()
    return v


def test_probe_buttons_only_in_results(app):
    v = panel(app)
    probe = v.probe
    for b in (probe.probe_btn, probe.minmax_btn, probe.alpha_btn):
        assert not b.isHidden() and b.accessibleName() and not b.icon().isNull()
    v._set_mode("mesh")
    assert probe.probe_btn.isHidden() and probe.alpha_btn.isHidden()


def test_hover_text_and_pinned_values(app):
    v = panel(app)
    assert v.probe.keys() == ["T"]                                     # die gezeigte Größe
    assert v.probe.text_at((0.05, 0.01, 0.01)) == "Temperatur 45 °C"
    assert v.probe.text_at((1.0, 1.0, 1.0)) == ""
    assert v.probe.pin((0.05, 0.01, 0.01)) and not v.probe.pin((1.0, 1.0, 1.0))
    assert len(v.probe.pins) == 1
    p = pv.Plotter(off_screen=True)
    v.probe.decorate(p)
    assert any(n.startswith("pin_0") for n in p.renderer.actors)
    p.close()
    v.probe.clear_pins()
    assert v.probe.pins == []
    v.probe.pin((0.05, 0.01, 0.01))
    v.clear()                                                          # anderes Projekt: Marken weg
    assert v.probe.pins == []


def test_min_max_markers_and_hull_transparency(app):
    v = panel(app)
    p = pv.Plotter(off_screen=True)
    ft.render_features(p, v.data, v.features)
    v.probe.decorate(p)
    hull = [a for n, a in p.renderer.actors.items() if n.startswith(ft.OUTLINE)]
    assert hull and hull[0].prop.opacity == pytest.approx(0.10)
    assert not any(n.startswith("minmax") for n in p.renderer.actors)
    v.probe.minmax_btn.setChecked(True)
    v.probe.transparency.setValue(40)
    v.probe.decorate(p)
    assert hull[0].prop.opacity == pytest.approx(0.60)
    assert any(n.startswith("minmax") for n in p.renderer.actors)
    p.close()


def test_labels_at_the_right_edge_grow_to_the_left(app):
    from cfd_studio.ui.result_probe import justification, left_anchor

    p = pv.Plotter(off_screen=True, window_size=(800, 600))
    p.add_mesh(pv.Cube())
    p.view_xy()
    bounds = p.renderer.bounds
    assert justification(p.renderer, (bounds.x_max, 0, 0)) == "left"        # Würfel in der Mitte des Bildes
    p.camera.parallel_projection = True
    p.camera.parallel_scale = 0.45                                          # Würfelrand nah am rechten Bildrand
    p.render()
    assert justification(p.renderer, (0.55, 0, 0)) == "right"
    assert justification(p.renderer, (-0.55, 0, 0)) == "left"
    anchor = left_anchor(p.renderer, (0.55, 0, 0), "Max: Temperatur 300 °C")

    def screen_x(point):
        p.renderer.SetWorldPoint(*point, 1.0)
        p.renderer.WorldToDisplay()
        return p.renderer.GetDisplayPoint()[0]

    assert screen_x((0.55, 0, 0)) - screen_x(anchor) > 100                  # Kasten samt Text links von der Marke
    p.close()
