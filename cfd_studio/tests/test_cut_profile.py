"""„3D-Profil“ der Schnittdarstellung: Die Ebene wird nach der dargestellten Größe ausgelenkt (nur Anzeige)."""
import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pv = pytest.importorskip("pyvista")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtWidgets import QApplication  # noqa: E402

from cfd_studio.postprocessing import features as ft  # noqa: E402
from cfd_studio.tests.test_trajectories_options import channel  # noqa: E402
from cfd_studio.ui.feature_editor import FeatureEditor  # noqa: E402
from cfd_studio.ui.view3d_panel import pick_position, probe_text  # noqa: E402

PLANE = 0.01                                                # z der Mittelebene im Kanal 100 × 20 × 20 mm
HEIGHT = 0.1 * float(np.linalg.norm((0.1, 0.02, 0.02)))     # automatisch: ein Zehntel der Modellgröße


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def cut(**params) -> ft.ResultFeature:
    return ft.ResultFeature("cut", "S", params={"field": "T", "orientation": "z", **params})


def datasets(feature) -> dict:
    """Je gezeichnetem Teil eine Kopie seiner Punkte."""
    p = pv.Plotter(off_screen=True)
    assert ft.render_features(p, channel(), [feature], show_outline=False) == []
    p.show(auto_close=False)                          # erst beim Zeichnen stehen die Daten an den Teilen
    out = {name.split("|")[1]: np.array(actor.mapper.dataset.points)
           for name, actor in p.renderer.actors.items() if "|" in name}
    p.close()
    return out


def lifted(points, height: float = HEIGHT) -> np.ndarray:
    """Höhe zu T = 20 + 100 x. Die Farbskala reicht wie bei den Konturen von der kleinsten zur größten Zelle."""
    T = 20.0 + 100.0 * np.asarray(points, dtype=float)[:, 0]
    return PLANE + height * np.clip((T - 20.125) / 9.75, 0.0, 1.0)


def test_plane_follows_the_shown_value():
    parts = datasets(cut(profile=True, layers=["contours", "mesh", "isolines"]))
    assert set(parts) == {"contours", "mesh", "isolines"}
    for name, pts in parts.items():
        assert np.allclose(pts[:, 2], lifted(pts), atol=1e-5), name
        assert np.ptp(pts[:, 2]) > 0.5 * HEIGHT, name


def test_vectors_and_streamlines_lie_on_the_profile():
    parts = datasets(cut(profile=True, layers=["vectors", "streamlines"], profile_height=0.02))
    lines = parts["streamlines"]
    assert np.allclose(lines[:, 2], lifted(lines, 0.02), atol=2e-4)
    arrows = parts["vectors"]
    ahead, behind = arrows[arrows[:, 0] > 0.08], arrows[arrows[:, 0] < 0.02]
    assert ahead[:, 2].mean() - behind[:, 2].mean() > 0.01
    assert parts["plane"][:, 2].max() == pytest.approx(PLANE + 0.02, abs=1e-5)


def test_old_projects_stay_flat():
    old = ft.ResultFeature("cut", "alt", params={"field": "T", "orientation": "z"})
    assert old.params["profile"] is False and old.params["profile_height"] is None
    assert np.allclose(datasets(old)["contours"][:, 2], PLANE, atol=1e-6)
    assert "3D-Profil" not in old.describe() and "3D-Profil" in cut(profile=True).describe()


def test_probe_reads_the_value_of_the_plane():
    """Ein Klick auf das ausgelenkte Profil meint die Stelle der Ebene, nicht den Punkt daneben im Raum."""
    data = channel()
    p = pv.Plotter(off_screen=True, window_size=(600, 400))
    ft.render_features(p, data, [cut(profile=True, profile_height=0.008)], show_outline=False)
    p.view_xy()                                                 # von +z auf die Ebene
    p.show(auto_close=False)
    renderer = p.renderer
    renderer.SetWorldPoint(0.06, 0.01, PLANE + 0.0048, 1.0)
    renderer.WorldToDisplay()
    x, y = (int(round(v)) for v in renderer.GetDisplayPoint()[:2])
    seen = np.asarray(pick_position(renderer, x, y))
    flat = np.asarray(pick_position(renderer, x, y, flatten=True))
    p.close()
    assert seen[2] == pytest.approx(PLANE + 0.0048, abs=5e-4)
    assert flat[2] == pytest.approx(PLANE, abs=1e-6) and flat[0] == pytest.approx(0.06, abs=1e-3)
    assert "Temperatur 26" in probe_text([data], flat)


def test_toggle_on_the_page(app):
    f = cut()
    ed = FeatureEditor()
    ed.set_fields([("T", "Temperatur [°C]")], {"T": (20.0, 30.0)}, channel().internal.bounds)
    ed.set_feature(f)
    row = ed._form_of[ed.profile_height]
    assert not ed.profile.icon().isNull() and not row.isRowVisible(ed.profile_height)
    assert ed._form_of[ed.profile] is ed.groups["Konturen"].content.itemAt(0).layout()
    ed.profile.setChecked(True)
    assert f.params["profile"] is True and f.params["profile_height"] is None and row.isRowVisible(ed.profile_height)
    ed.profile_height.setValue(12)
    assert f.params["profile_height"] == pytest.approx(0.012)
    ed.set_feature(ft.new_feature("surface", []))
    assert not ed.profile.isVisibleTo(ed)
