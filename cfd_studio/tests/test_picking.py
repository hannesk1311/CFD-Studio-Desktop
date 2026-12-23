"""Doppelklick ins Ergebnis trifft genau die Stelle unter dem Mauszeiger."""

import numpy as np
import pytest

pv = pytest.importorskip("pyvista")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from cfd_studio.postprocessing.features import ResultFeature, render_features  # noqa: E402
from cfd_studio.tests.test_result_parameters import box  # noqa: E402
from cfd_studio.ui.view3d_panel import pick_position  # noqa: E402

SIZE = 400


@pytest.fixture
def scene():
    """Blick von vorn (−z) auf den Würfel 0…1 m mit einem Schnitt in der Mitte und durchscheinender Hülle."""
    p = pv.Plotter(off_screen=True, window_size=(SIZE, SIZE))
    render_features(p, [box(n=4)], [ResultFeature("cut", "S", params={"orientation": "z", "field": "T"})])
    p.camera_position = [(0.5, 0.5, 5), (0.5, 0.5, 0), (0, 1, 0)]
    p.enable_parallel_projection()
    p.camera.parallel_scale = 0.8                       # sichtbar: 1,6 m
    p.show(auto_close=False, interactive=False)
    yield p
    p.close()


def pixel(x, y):
    return round(SIZE / 2 + (x - 0.5) * SIZE / 1.6), round(SIZE / 2 + (y - 0.5) * SIZE / 1.6)


def test_values_come_from_the_cut_behind_the_outline(scene):
    hit = pick_position(scene.renderer, *pixel(0.33, 0.61))
    assert hit == pytest.approx((0.33, 0.61, 0.5), abs=0.005)               # genau dort, nicht am nächsten Netzpunkt


def test_faces_are_picked_on_the_outline(scene):
    hit = pick_position(scene.renderer, *pixel(0.33, 0.61), outline=True)
    assert hit == pytest.approx((0.33, 0.61, 1.0), abs=0.005)


def test_outline_is_used_where_nothing_else_is(scene):
    scene.remove_actor([n for n in scene.actors if n.startswith("0_0")])
    assert pick_position(scene.renderer, *pixel(0.33, 0.61))[2] == pytest.approx(1.0, abs=0.005)


def test_empty_background_gives_nothing(scene):
    assert pick_position(scene.renderer, 5, 5) is None and pick_position(scene.renderer, 5, 5, outline=True) is None
    assert np.array([a.GetPickable() for n, a in scene.actors.items() if n.startswith("outline")]).sum() == 0
