"""Oberflächendarstellung mit denselben „Anzeige“-Schaltern wie in Flow: auch Vektoren und Stromlinien. Auf der
Wand steht das Fluid, gezeigt wird die Strömung direkt daneben."""
import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pv = pytest.importorskip("pyvista")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtWidgets import QApplication  # noqa: E402

from cfd_studio.postprocessing import features as ft  # noqa: E402
from cfd_studio.postprocessing import surface_flow  # noqa: E402
from cfd_studio.tests.test_trajectories_options import channel  # noqa: E402
from cfd_studio.ui.feature_editor import FeatureEditor  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def data():
    """Kanal 100 × 20 × 20 mm mit 2 m/s in x, auf der Wand Haftbedingung."""
    d = channel()
    d.wall.cell_data["U"] = np.zeros((d.wall.n_cells, 3))
    d.wall.cell_data["U_mag"] = np.zeros(d.wall.n_cells)
    d.wall.point_data["U"] = np.zeros((d.wall.n_points, 3))
    d.wall.point_data["U_mag"] = np.zeros(d.wall.n_points)
    return d


def surface(**params) -> ft.ResultFeature:
    return ft.ResultFeature("surface", "O", params={"field": "T", **params})


def drawn(feature, d=None) -> dict:
    """Je gezeichnetem Teil (Name hinter „|“) eine Kopie seiner Punkte."""
    p = pv.Plotter(off_screen=True)
    assert ft.render_features(p, d or data(), [feature], show_outline=False) == []
    p.show(auto_close=False)
    out = {name.split("|")[1]: np.array(actor.mapper.dataset.points)
           for name, actor in p.renderer.actors.items() if "|" in name}
    p.close()
    return out


def test_velocity_next_to_the_wall():
    d = data()
    near = surface_flow._NearWall(d)
    assert np.allclose(near.at(d.wall), (2.0, 0.0, 0.0))          # Wand selbst steht, daneben strömt es
    assert np.allclose(near.at(d.inlet), (2.0, 0.0, 0.0))         # Öffnung: auch der Anteil durch die Fläche


def test_vectors_stand_on_the_walls():
    d = data()
    parts = drawn(surface(layers=["contours", "vectors"]), d)
    arrows = parts["vectors"]
    off = np.minimum.reduce([np.abs(arrows[:, 1]), np.abs(arrows[:, 1] - 0.02),
                             np.abs(arrows[:, 2]), np.abs(arrows[:, 2] - 0.02)])
    assert off.max() < 0.0015                                     # an den vier Seitenwänden, nicht im Inneren
    assert np.ptp(arrows[:, 0]) > 0.09
    glyphs = surface_flow.vectors(d, [d.wall], "T", spacing=0.01)[0]
    one = pv.Arrow(tip_length=0.35, tip_radius=0.2, shaft_radius=0.07).n_points      # Punkte je Pfeil
    assert glyphs.n_points % one == 0
    for arrow in np.asarray(glyphs.points).reshape(-1, one, 3):
        size = np.ptp(arrow, axis=0)
        assert size[0] > 2 * max(size[1], size[2])                # zeigt in Strömungsrichtung


def test_streamlines_stay_on_the_walls():
    lines = drawn(surface(layers=["streamlines"]))["streamlines"]
    off = np.minimum.reduce([np.abs(lines[:, 1]), np.abs(lines[:, 1] - 0.02),
                             np.abs(lines[:, 2]), np.abs(lines[:, 2] - 0.02)])
    assert off.max() < 1e-4 and np.ptp(lines[:, 0]) > 0.08


def test_old_surface_shows_contours_only_and_solids_have_no_flow():
    old = ft.ResultFeature("surface", "alt", params={"field": "T"})
    assert set(drawn(old)) == {"contours"}
    solid = data()
    solid.solid = True
    assert set(drawn(surface(layers=["contours", "vectors", "streamlines"]), solid)) == {"contours"}


def test_crop_applies_to_vectors_and_streamlines():
    parts = drawn(surface(layers=["vectors", "streamlines"], crop=[None, 0.04, None, None, None, None]))
    assert parts["vectors"][:, 0].max() < 0.045 and parts["streamlines"][:, 0].max() <= 0.04 + 1e-6


def test_page_has_the_same_toggles_as_flow(app):
    f = surface()
    ed = FeatureEditor()
    ed.set_fields([("T", "Temperatur [°C]")], {"T": (20.0, 30.0)}, data().internal.bounds)
    ed.set_feature(f)
    assert [b.text() for b in ed.layer_buttons.values() if b.isVisibleTo(ed)] == [
        "Konturen", "Isolinien", "Vektoren", "Stromlinien", "Vernetzung"]
    assert not ed.groups["Vektoren"].isVisibleTo(ed)
    ed.layer_buttons["vectors"].setChecked(True)
    ed.layer_buttons["streamlines"].setChecked(True)
    assert ed.groups["Vektoren"].isVisibleTo(ed) and ed.groups["Stromlinien"].isVisibleTo(ed)
    ed.vector_spacing.setValue(5)
    ed.stream_count.setValue(25)
    assert f.params["vector_spacing"] == pytest.approx(0.005) and f.params["stream_count"] == 25
    assert f.params["layers"] == ["contours", "vectors", "streamlines"]
