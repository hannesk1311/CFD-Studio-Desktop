"""Schnittebene auf eine angeklickte Fläche legen, mit Versatz, und mit dem Griff verschieben."""
import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pv = pytest.importorskip("pyvista")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtWidgets import QApplication  # noqa: E402

from cfd_studio.postprocessing import features as ft  # noqa: E402
from cfd_studio.postprocessing import visualization as vis  # noqa: E402
from cfd_studio.ui.view3d_panel import View3DPanel  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def box() -> vis.ResultData:
    """Quader 100 × 40 × 20 mm."""
    grid = pv.ImageData(dimensions=(21, 9, 5), spacing=(0.005, 0.005, 0.005)).cast_to_unstructured_grid()
    for points, data in ((np.asarray(grid.points), grid.point_data),
                         (np.asarray(grid.cell_centers().points), grid.cell_data)):
        data["T"] = 20.0 + 500.0 * points[:, 0]
    return vis.ResultData(grid, grid.extract_surface(algorithm="dataset_surface"), None, 1.0)


def cut(**params) -> ft.ResultFeature:
    return ft.ResultFeature("cut", "S", params={"field": "T", "orientation": "x", **params})


def test_face_plane_from_clicked_point():
    d = box()
    origin, normal = ft.face_plane(d.wall, (0.1, 0.02, 0.01), d.internal.bounds)        # Fläche x = 100 mm
    assert origin[0] == pytest.approx(0.1) and np.allclose(normal, (-1, 0, 0))          # ins Gebiet gerichtet
    origin, normal = ft.face_plane(d.wall, (0.03, 0.04, 0.01), d.internal.bounds)       # Fläche y = 40 mm
    assert np.allclose(normal, (0, -1, 0))
    assert ft.face_plane(d.wall, (0.05, 0.02, 0.5), d.internal.bounds) is None          # weit weg


def test_face_cut_with_offset():
    d = box()
    feat = cut(orientation="face", face_origin=[0.1, 0.02, 0.01], face_normal=[-1, 0, 0], offset=0.03)
    origin, normal = ft.plane_of(d, feat.params, d.internal.bounds)
    assert np.allclose(origin, (0.07, 0.02, 0.01)) and np.allclose(normal, (-1, 0, 0))
    origin, _ = ft.plane_of(d, dict(feat.params, offset=0.0), d.internal.bounds)
    assert 0.0999 < origin[0] < 0.1                       # auf der Fläche: minimal ins Gebiet gerückt
    assert d.internal.slice(normal=(-1, 0, 0), origin=origin).n_cells > 0
    p = pv.Plotter(off_screen=True)
    assert ft.render_features(p, d, [feat]) == []
    assert "Temperatur [°C]" in p.scalar_bars                  # es wurde wirklich etwas geschnitten
    p.close()
    assert "Auf Fläche" in feat.describe()
    # ohne gewählte Fläche: Mittelebene wie beim Längsschnitt
    assert np.allclose(ft.plane_of(d, cut(orientation="face").params, d.internal.bounds)[0], (0.05, 0.02, 0.01))


def test_moved_parameters():
    d = box()
    b = d.internal.bounds
    assert ft.moved_plane(cut(position=0.5).params, 0.025, b)["position"] == pytest.approx(0.75)
    assert ft.moved_plane(cut(position=0.9).params, 0.5, b)["position"] == 1.0
    face = cut(orientation="face", face_origin=[0.1, 0, 0], face_normal=[-1, 0, 0], offset=0.01).params
    assert ft.moved_plane(face, 0.02, b)["offset"] == pytest.approx(0.03)
    assert ft.moved_plane(cut(orientation="flow").params, 0.02, b) is None


def panel(app) -> View3DPanel:
    v = View3DPanel(static=True)
    v.resize(900, 650)
    v.data = box()
    v.features = [cut(position=0.5)]
    v._set_mode("result")
    v.render()
    return v


def camera(plotter):
    """Blick von oben (z): x nach rechts, y nach oben."""
    plotter.camera_position = [(0.05, 0.02, 1.0), (0.05, 0.02, 0.0), (0, 1, 0)]
    plotter.camera.parallel_projection = True
    plotter.camera.parallel_scale = 0.05
    plotter.render()


def screen(plotter, point):
    r = plotter.renderer
    r.SetWorldPoint(*point, 1.0)
    r.WorldToDisplay()
    return r.GetDisplayPoint()[:2]


def test_drag_handle_moves_the_plane(app):
    v = panel(app)
    tools = v.cuts
    assert not tools.drag_btn.isHidden()
    p = pv.Plotter(off_screen=True, window_size=(600, 400))
    ft.render_features(p, v.data, v.features)
    camera(p)
    tools.draw(p)
    assert not tools.handles                                  # Knopf noch aus
    tools.drag_btn.setChecked(True)
    tools.draw(p)
    assert len(tools.handles) == 1 and any(n.startswith("handle_") for n in p.renderer.actors)
    start = screen(p, tools.handles[0].at)
    assert not tools.press(p.renderer, start[0] + 80, start[1] + 80)        # daneben: Maus dreht wie immer
    assert tools.press(p.renderer, *start)
    target = screen(p, tools.handles[0].at + np.array((0.02, 0.0, 0.0)))
    tools.drag(*target)
    moved = []
    tools.moved.connect(moved.append)
    assert tools.release() is v.features[0]
    assert v.features[0].params["position"] == pytest.approx(0.7, abs=0.02) and moved == [v.features[0]]
    p.close()


def test_face_request_sets_the_plane(app):
    v = panel(app)
    feat = v.features[0]
    done = []
    v.cuts.moved.connect(done.append)
    v.cuts.request_face(feat)
    assert v.cuts.waiting
    assert not v.cuts.apply_face((5.0, 5.0, 5.0)) and v.cuts.waiting          # nichts getroffen: weiter warten
    assert v.cuts.apply_face((0.05, 0.02, 0.02)) and not v.cuts.waiting
    assert feat.params["orientation"] == "face" and np.allclose(feat.params["face_normal"], (0, 0, -1))
    assert feat.params["offset"] == 0.0 and done == [feat]


def test_editor_offers_face_and_offset(app):
    from cfd_studio.ui.feature_editor import FeatureEditor

    ed = FeatureEditor()
    ed.set_fields([("T", "Temperatur [°C]")], {"T": (20.0, 70.0)}, box().internal.bounds)
    feat = cut(orientation="face", face_origin=[0.1, 0.02, 0.01], face_normal=[-1, 0, 0], offset=0.005)
    ed.set_feature(feat)
    assert ed.offset.value() == pytest.approx(5.0) and ed._form_of[ed.offset].isRowVisible(ed.offset)
    assert not ed._form_of[ed._pos_row].isRowVisible(ed._pos_row)
    asked = []
    ed.face_requested.connect(lambda: asked.append(True))
    ed.face_btn.click()
    assert asked == [True]
    ed.offset.setValue(12.0)
    assert feat.params["offset"] == pytest.approx(0.012)
    ed.orientation.setCurrentIndex(ed.orientation.findData("y"))
    assert ed._form_of[ed._pos_row].isRowVisible(ed._pos_row) and not ed._form_of[ed.offset].isRowVisible(ed.offset)


def vortex() -> vis.ResultData:
    """Drehung um die z-Achse durch (0.05, 0.02) mit zusätzlicher Strömung quer zur Ebene."""
    d = box()
    for points, data in ((np.asarray(d.internal.points), d.internal.point_data),
                         (np.asarray(d.internal.cell_centers().points), d.internal.cell_data)):
        x, y = points[:, 0] - 0.05, points[:, 1] - 0.02
        data["U"] = np.column_stack([-y, x, np.full(len(points), 0.3)])
        data["U_mag"] = np.linalg.norm(data["U"], axis=1)
    return d


def test_streamlines_in_the_cut_plane():
    d = vortex()
    sec = d.internal.slice(normal=(0, 0, 1), origin=(0.05, 0.02, 0.01))
    lines = vis.section_streamlines(sec, (0, 0, 1))
    assert lines.n_lines > 10 and "U_mag" in lines.point_data
    pts = np.asarray(lines.points)
    assert np.allclose(pts[:, 2], 0.01, atol=1e-6)                        # bleibt in der Ebene
    line = lines.extract_cells(int(np.argmax([c.n_points for c in lines.cell])))
    r = np.hypot(line.points[:, 0] - 0.05, line.points[:, 1] - 0.02)
    assert r.std() / r.mean() < 0.15                                      # Kreisbahn
    feat = cut(orientation="z", layers=["streamlines"], field="U_mag")
    p = pv.Plotter(off_screen=True)
    assert ft.render_features(p, d, [feat]) == []
    assert any(n.endswith("|streamlines") for n in p.renderer.actors)
    p.close()
    assert "Stromlinien" in feat.describe()


def test_editor_offers_streamlines_for_cuts_and_surfaces(app):
    from cfd_studio.ui.feature_editor import FeatureEditor

    ed = FeatureEditor()
    ed.set_feature(cut())
    assert not ed.layer_buttons["streamlines"].isHidden()
    ed.set_feature(ft.ResultFeature("surface", "O"))
    assert not ed.layer_buttons["streamlines"].isHidden()
