"""Grafikbereich: Ansichtsleiste, aufklappende Regler, Fahnen an Randbedingungen, Größe an der Farbskala."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pv = pytest.importorskip("pyvista")
from PySide6 import QtCore, QtTest  # noqa: E402

from cfd_studio.postprocessing import visualization as vis  # noqa: E402
from cfd_studio.postprocessing.features import ResultFeature  # noqa: E402
from cfd_studio.tests.test_property_manager import app, window  # noqa: E402, F401
from cfd_studio.ui.view3d_panel import View3DPanel  # noqa: E402


class Result:
    """Kleinstes Ergebnis, das die Ansicht zeichnen kann."""

    solid = False
    generic = True

    def __init__(self):
        grid = pv.ImageData(dimensions=(5, 5, 5)).cast_to_unstructured_grid()
        n = grid.n_points
        grid.point_data["T"] = [20.0 + i for i in range(n)]
        grid.point_data["p_pa"] = [float(i) for i in range(n)]
        self.internal, self.wall, self.fields = grid, grid.extract_surface(), ("p_pa", "T")

    def default_axial_scale(self):
        return 1.0


@pytest.fixture
def view(app):  # noqa: F811
    v = View3DPanel(static=True)
    v.resize(1000, 700)
    v.show()
    yield v
    v.close()


def shown(v, *names):
    return [n for n in names if getattr(v, n).isVisibleTo(v)]


BARS = ("result_bar", "mesh_bar", "section_bar")
BUTTONS = ("section_on", "edges_btn", "callouts_btn", "model_btn", "options_btn")


def test_buttons_follow_mode_and_bars_unfold(view):
    view._set_mode("geometry")
    assert shown(view, *BARS) == [] and shown(view, *BUTTONS) == ["section_on", "edges_btn", "callouts_btn"]
    view.section_on.click()
    assert shown(view, *BARS) == ["section_bar"] and view.section() == (0, 0.5, False)
    view._set_mode("mesh")
    assert shown(view, *BARS) == [] and shown(view, *BUTTONS) == ["options_btn"]
    view.options_btn.click()
    assert shown(view, *BARS) == ["mesh_bar"]
    view.options_btn.click()
    view.features = []
    view._set_mode("result")
    assert shown(view, *BARS) == [] and shown(view, *BUTTONS) == ["model_btn"]
    view._set_mode("none")
    assert not view.save_btn.isEnabled() and not view.fit_btn.isEnabled()


def test_every_button_has_name_and_symbol(view):
    from cfd_studio.ui.icons import icon

    blank = icon("gibt es nicht").pixmap(64, 64).toImage()
    for b in view.toolbar.findChildren(QtWidgets.QToolButton):
        assert b.accessibleName() and b.toolTip()
        assert b.icon().pixmap(64, 64).toImage() != blank, b.accessibleName()


def test_colorbar_title_changes_field(view):
    feat = ResultFeature("cut", "Schnitt", params={"field": "T"})
    from cfd_studio.postprocessing.features import new_feature

    feat = new_feature("cut", [])
    feat.params["field"] = "T"
    view.features = [feat]
    assert view.show_result(Result())
    assert view.message.isHidden(), view.message.text()
    bar = view.colorbar
    assert bar.choices and view.current_field() == "T"
    menu = view.field_menu()
    assert [a.isChecked() for a in menu.actions() if not a.isSeparator()] == [False, True]
    clicks, chosen = [], []
    bar.title_clicked.disconnect()
    bar.title_clicked.connect(clicks.append)
    view.field_chosen.connect(lambda new, old: chosen.append((new, old)))
    QtTest.QTest.mouseClick(bar, QtCore.Qt.LeftButton, pos=bar.title_rect().center().toPoint())
    assert len(clicks) == 1 and bar.user_pos is None
    QtTest.QTest.mouseClick(bar, QtCore.Qt.LeftButton, pos=QtCore.QPoint(5, 60))        # Balken: keine Auswahl
    assert len(clicks) == 1
    next(a for a in menu.actions() if a.text().startswith("Druck") or "[Pa]" in a.text()).trigger()
    assert chosen == [("p_pa", "T")]


def labels_of(plotter):
    return [n for n in plotter.actors if "label" in n.lower()]


def test_callouts_replace_plain_labels(monkeypatch):
    surf = pv.Cube().triangulate()
    surf.cell_data["face"] = [i // 2 for i in range(surf.n_cells)]
    surf.cell_data["role"] = [0] * surf.n_cells
    drawn = []
    p = pv.Plotter(off_screen=True)
    monkeypatch.setattr(p, "add_point_labels", lambda pts, texts, **k: drawn.append((list(texts), k["shape_color"]
                                                                                     if "shape_color" in k else None)))
    vis.build_geometry_scene(p, surf, 2, callouts={1: ("Einlass F1\n5 kg/h", "inlet", False),
                                                   2: ("Auslass F2\n0 Pa", "outlet", False)})
    p.close()
    assert drawn[0] == (["Einlass F1\n5 kg/h"], "white")
    assert drawn[1] == (["Auslass F2\n0 Pa"], "#ffe27a")                 # gewählte Fläche hervorgehoben
    assert drawn[2][0] == ["F0", "F3", "F4", "F5"]


def test_window_passes_boundary_values(window):  # noqa: F811
    w = window
    w._show_geometry()
    kinds = sorted(k for _t, k, _s in w.view3d.callouts.values())
    assert kinds == ["inlet", "outlet"]
    text = next(t for t, k, _s in w.view3d.callouts.values() if k == "inlet")
    assert text.startswith("Einlass F") and "\n" in text


def test_window_field_choice_applies_to_visible_features(window):  # noqa: F811
    from cfd_studio.postprocessing.features import new_feature

    feats = window.project.result_features
    feats.clear()
    for _ in range(3):
        feats.append(new_feature("cut", feats))
        feats[-1].params["field"] = "T"
    feats[1].visible = False
    window.view3d.features = feats
    window.view3d.mode = "result"
    window._on_field_chosen("p_pa")
    assert [f.params["field"] for f in feats] == ["p_pa", "T", "p_pa"]


def test_callouts_visible_right_after_opening(window):  # noqa: F811
    """Schon das frisch geöffnete Beispiel zeigt die Fahnen, ohne dass etwas geändert wird."""
    w = window
    assert w.view3d.mode == "geometry" and w._callouts
    assert w.view3d.callouts == w._callouts
