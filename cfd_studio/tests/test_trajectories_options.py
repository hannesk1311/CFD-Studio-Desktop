"""Strömungsbahnen: Pfeile, größte Länge, feste Farbe, Export als CSV."""
import csv
import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pv = pytest.importorskip("pyvista")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtWidgets import QApplication  # noqa: E402

from cfd_studio.postprocessing import features as ft  # noqa: E402
from cfd_studio.postprocessing import visualization as vis  # noqa: E402
from cfd_studio.postprocessing import paths  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def channel() -> vis.ResultData:
    """Kanal 100 × 20 × 20 mm, gleichförmig 2 m/s in x."""
    grid = pv.ImageData(dimensions=(41, 9, 9), spacing=(0.0025, 0.0025, 0.0025)).cast_to_unstructured_grid()
    for points, data in ((np.asarray(grid.points), grid.point_data),
                         (np.asarray(grid.cell_centers().points), grid.cell_data)):
        data["U"] = np.column_stack([np.full(len(points), 2.0), 0 * points[:, 0], 0 * points[:, 0]])
        data["U_mag"] = np.full(len(points), 2.0)
        data["T"] = 20.0 + 100 * points[:, 0]
    surf = grid.extract_surface(algorithm="dataset_surface")
    x = np.asarray(surf.cell_centers().points)[:, 0]

    def part(mask):
        return surf.extract_cells(np.flatnonzero(mask)).extract_surface(algorithm="dataset_surface")
    wall = part((x > 1e-6) & (x < 0.1 - 1e-6))             # Stirnseiten sind Ein- und Auslass
    return vis.ResultData(grid, wall, None, 1.0, inlet=part(x < 1e-6))


def traj(**params) -> ft.ResultFeature:
    return ft.ResultFeature("trajectories", "B", params={"field": "T", "count": 10, **params})


def drawn(feat, data=None):
    p = pv.Plotter(off_screen=True)
    notes = ft.render_features(p, data or channel(), [feat], show_outline=False)
    assert notes == []
    actors = dict(p.renderer.actors)
    bars = list(p.scalar_bars.keys())
    p.close()
    return actors, bars


def test_max_length_shortens_the_paths():
    d = channel()
    full = ft.trajectory_lines(d, traj(), None)
    short = ft.trajectory_lines(d, traj(max_length=0.03), None)
    assert full.points[:, 0].max() > 0.09
    assert short.points[:, 0].max() < 0.045 and short.n_lines == full.n_lines


def test_arrows_and_fixed_colour():
    actors, bars = drawn(traj())
    assert not any(n.endswith("|arrows") for n in actors) and bars == ["Temperatur [°C]"]
    actors, bars = drawn(traj(arrows=True))
    assert any(n.endswith("|arrows") for n in actors)
    actors, bars = drawn(traj(arrows=True, color="#d0362a"))
    assert bars == []                                                     # feste Farbe: keine Skala
    colour = next(a for n, a in actors.items() if n.endswith("|paths")).prop.color
    assert colour.hex_rgb == "#d0362a"


def test_arrows_point_downstream():
    d = channel()
    lines = ft.trajectory_lines(d, traj(), None)
    arrows = paths.arrows(lines, 0.1)
    assert arrows.n_points and np.allclose(arrows.point_data["richtung"][:, 0], 1.0)


def test_export_table(tmp_path):
    d = channel()
    header, rows = paths.table([ft.trajectory_lines(d, traj(), None)])
    assert header[:4] == ["Bahn", "Länge [mm]", "Zeit [s]", "x [mm]"] and "Temperatur [°C]" in header
    first = [r for r in rows if r[0] == 1]
    assert first[0][1] == pytest.approx(0.0, abs=1e-6) and first[-1][1] > 80
    assert first[-1][2] == pytest.approx(first[-1][1] / 1000 / 2.0, rel=0.05)     # Zeit = Weg / 2 m/s
    out = paths.export(tmp_path / "bahnen.csv", header, rows)
    with out.open(encoding="utf-8-sig", newline="") as fh:
        read = list(csv.reader(fh, delimiter=";"))
    assert read[0] == header and len(read) == len(rows) + 1 and "," in read[2][3]


def test_editor_controls(app):
    from cfd_studio.ui.feature_editor import FeatureEditor

    ed = FeatureEditor()
    ed.set_fields([("T", "Temperatur [°C]")], {"T": (20.0, 30.0)}, channel().internal.bounds)
    feat = traj()
    ed.set_feature(feat)
    for w in (ed.arrows, ed.max_length, ed.path_color, ed.export_btn):
        assert not w.isHidden()
    ed.arrows.setChecked(True)
    ed.max_length.setValue(30.0)
    ed.path_color.setCurrentIndex(ed.path_color.findData("#d0362a"))
    assert feat.params["arrows"] is True and feat.params["max_length"] == pytest.approx(0.03)
    assert feat.params["color"] == "#d0362a"
    ed.max_length.setValue(0.0)
    ed.path_color.setCurrentIndex(0)
    assert feat.params["max_length"] is None and feat.params["color"] is None
    asked = []
    ed.export_requested.connect(lambda: asked.append(True))
    ed.export_btn.click()
    assert asked == [True]
    ed.set_feature(ft.ResultFeature("cut", "S"))
    assert ed.arrows.isHidden() and ed.export_btn.isHidden()


def test_panel_exports_paths_of_the_shown_result(app, tmp_path):
    from cfd_studio.ui.view3d_panel import View3DPanel

    v = View3DPanel(static=True)
    assert v.export_paths(traj(), tmp_path / "leer.csv") is None             # noch kein Ergebnis
    v.data = channel()
    out = v.export_paths(traj(), tmp_path / "bahnen.csv")
    assert out is not None and out.exists() and len(out.read_text(encoding="utf-8-sig").splitlines()) > 50


def test_flow_animation_particles_move_downstream():
    """„Abspielen“: Teilchen wandern mit der Strömung, auch auf rückwärts gerechneten Bahnen; die Schleife
    schließt ohne Sprung."""
    from cfd_studio.postprocessing import paths

    x = np.linspace(1.0, 0.0, 11)                  # Punkte stromauf geordnet, Zeit nimmt ab (rückwärts gerechnet)
    line = pv.PolyData(np.column_stack([x, 0 * x, 0 * x]))
    line.lines = np.array([11, *range(11)])
    line.point_data["U"] = np.tile([2.0, 0.0, 0.0], (11, 1))
    line.point_data["IntegrationTime"] = -(1.0 - x) / 2.0

    def centres(phase):
        body = paths.flow(line, "spheres", size=1.0, width=0.001, phase=phase)
        return np.sort(np.unique(np.round(body.points[:, 0].reshape(paths.FLOW_PER_LINE, -1).mean(axis=1), 6)))

    step = 1.0 / paths.FLOW_PER_LINE
    assert np.allclose(np.diff(centres(0.0)), step, atol=1e-4)
    assert np.allclose(centres(0.25) - centres(0.0), 0.25 * step, atol=1e-4)
    assert np.allclose(centres(1.0), centres(0.0))
