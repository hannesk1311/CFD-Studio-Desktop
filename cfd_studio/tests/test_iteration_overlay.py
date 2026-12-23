"""„Iteration = N“ oben links in der Grafik, solange ein Ergebnis gezeigt wird (wie in SolidWorks Flow)."""
import os
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pv = pytest.importorskip("pyvista")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from cfd_studio.postprocessing import features as ft  # noqa: E402
from cfd_studio.tests.test_trajectories_options import channel  # noqa: E402
from cfd_studio.ui.view3d_panel import View3DPanel  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def result(time: float, solid: bool = False):
    d = channel()
    d.time, d.solid = time, solid
    return d


def cut() -> ft.ResultFeature:
    return ft.ResultFeature("cut", "S", params={"orientation": "z", "field": "T"})


def panel() -> View3DPanel:
    view = View3DPanel(static=True)
    view.resize(900, 600)
    view.features = [cut()]
    return view


def shown(view) -> str:
    return "" if view.iteration_label.isHidden() else view.iteration_label.text()


def test_iteration_of_the_shown_result(app):
    view = panel()
    assert shown(view) == ""
    view.show_result(result(56))
    assert shown(view) == "Iteration = 56" and view.iteration_label.toolTip() == ""
    view.clear()
    assert shown(view) == ""


def test_solids_do_not_count_and_several_fluids_show_the_largest(app):
    view = panel()
    a, b, wand = result(126), result(151), result(0, solid=True)
    view.parameter_context = lambda: SimpleNamespace(regions=[
        SimpleNamespace(name="abgas", data=a), SimpleNamespace(name="wasser", data=b)])
    view.features = []
    view.show_result(wand, [a, b])
    assert shown(view) == "Iteration = 151"
    assert view.iteration_label.toolTip() == "Je Fluid: abgas 126 · wasser 151"
    view.show_result(result(0, solid=True))
    assert shown(view) == ""


def test_iteration_hidden_outside_the_result(app):
    view = panel()
    view.show_result(result(7))
    view.show_geometry(pv.Cube().triangulate().compute_cell_sizes())
    assert shown(view) == ""


def test_iteration_next_to_the_colorbar_and_in_saved_picture(app, tmp_path):
    view = panel()
    view.show()
    view.show_result(result(56))
    app.processEvents()
    bar = view.colorbars[0]
    assert not bar.isHidden()
    assert view.iteration_label.x() >= bar.x() + bar.needed_width()
    with_text = tmp_path / "mit.png"
    view.save_image(with_text)
    view.data.time = 0
    without = tmp_path / "ohne.png"
    view.save_image(without)
    a, b = QImage(str(with_text)), QImage(str(without))
    assert a.size() == b.size()
    corner = [(x, y) for x in range(0, 300, 2) for y in range(0, 80, 2) if a.pixel(x, y) != b.pixel(x, y)]
    assert len(corner) > 30
    assert np.all([x < 300 and y < 80 for x, y in corner])
    view.close()
