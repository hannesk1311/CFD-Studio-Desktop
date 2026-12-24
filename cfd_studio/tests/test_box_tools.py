"""Quader eines lokalen Netzes in der Grafik ziehen: Griffe, Felder und Übernahme in beiden Betriebsarten."""

from __future__ import annotations

import copy
import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

pv = pytest.importorskip("pyvista")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")

from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QMouseEvent  # noqa: E402

from cfd_studio.solver.cht_case import ChtLocalMesh, ChtSetup, local_mesh_entries  # noqa: E402
from cfd_studio.tests.test_property_manager import app, panel, window  # noqa: E402,F401
from cfd_studio.ui import local_mesh_page  # noqa: E402
from cfd_studio.ui.box_tools import BODY, EDGES, MIN_SIZE, Grip, moved_box  # noqa: E402

BOX = [0.0, 0.0, 0.0, 0.1, 0.04, 0.02]
SIZE = (800, 600)


# ------------------------------------------------------------------ Rechnung
def test_face_moves_only_its_own_side_and_never_turns_over():
    for axis in range(3):
        for side in (0, 1):
            i = axis + 3 * side
            box = moved_box(BOX, Grip("face", axis, side), np.full(3, 0.005))
            assert box[i] == pytest.approx(BOX[i] + 0.005) and box[:i] + box[i + 1:] == BOX[:i] + BOX[i + 1:]
            box = moved_box(BOX, Grip("face", axis, side), np.full(3, -5.0 if side else 5.0))
            assert box[axis + 3] - box[axis] == pytest.approx(MIN_SIZE)
    thin = [0.0, 0.0, 0.0, 0.1, 0.04, 2e-6]                           # dünner als die Mindestgröße getippt
    assert moved_box(thin, Grip("face", 2, 1), np.full(3, -1.0)) == pytest.approx(thin)


def test_moving_keeps_the_size_and_untouched_values():
    start = [0.000012345, 0.0, 0.0, 0.1, 0.04, 0.02]
    box = moved_box(start, Grip("axis", 1), np.array((0.0, 0.0123, 0.0)), 0.001)
    assert box[1] == pytest.approx(0.012) and box[4] == pytest.approx(0.052)      # Raster 1 mm
    assert (box[0], box[3], box[2], box[5]) == (0.000012345, 0.1, 0.0, 0.02)      # nicht gerundet


# ------------------------------------------------------------------ Grafik ohne Fenster
class Area:
    """Fläche der 3D-Ansicht, soweit die Ereignisse sie brauchen."""
    cursor = None

    def devicePixelRatioF(self):  # noqa: N802 – Qt
        return 1.0

    def height(self):
        return SIZE[1]

    def setCursor(self, c):  # noqa: N802 – Qt
        self.cursor = c

    def unsetCursor(self):  # noqa: N802 – Qt
        self.cursor = None


class Screenless(pv.Plotter):
    """Plotter ohne Fenster mit der Fläche, die sonst ``QtInteractor`` mitbringt."""
    interactor = Area()


def live(view, monkeypatch):
    """3D-Ansicht mit einem Plotter ohne Fenster, Blick wie „Isometrisch“ auf ``BOX``."""
    p = Screenless(off_screen=True, window_size=SIZE)
    p.interactor.unsetCursor()
    p.show(auto_close=False)                       # erst danach zeichnet PyVista bei render()
    monkeypatch.setattr(view, "ensure_mouse", lambda: None)
    monkeypatch.setattr(view, "_ensure_plotter", lambda: None)
    view.plotter = p
    surface = pv.Box((-0.05, 0.15, -0.05, 0.1, -0.05, 0.1)).triangulate()
    surface.cell_data["face"] = np.zeros(surface.n_cells, int)
    surface.cell_data["role"] = np.zeros(surface.n_cells, int)
    view.surface = surface
    view.mode = "geometry"
    view.render()
    look(view, (1, 0.8, 1.2), (0, 1, 0))
    return p


def look(view, direction, up):
    cam = view.plotter.renderer.camera
    c = np.array((0.05, 0.02, 0.01))
    cam.position, cam.focal_point, cam.up = tuple(c + np.array(direction, float)), tuple(c), up
    cam.parallel_projection, cam.parallel_scale = True, 0.07
    view.plotter.renderer.ResetCameraClippingRange()
    view.plotter.render()


def screen(view, point) -> np.ndarray:
    r = view.plotter.renderer
    r.SetWorldPoint(*point, 1.0)
    r.WorldToDisplay()
    return np.array(r.GetDisplayPoint()[:2])


def mouse(view, kind, pos, button=Qt.LeftButton, buttons=Qt.LeftButton):
    q = QPointF(pos[0], SIZE[1] - pos[1])
    return view.boxes.eventFilter(view.plotter.interactor, QMouseEvent(kind, q, q, button, buttons, Qt.NoModifier))


def grip(view, kind, axis=0, side=0):
    return next(g for g in view.boxes.grips if (g.kind, g.axis, g.side) == (kind, axis, side))


def pull(view, g, shift, release=True):
    """Griff in der Mitte fassen und so weit ziehen, wie ``shift`` (m) im Bild misst."""
    at = g.at + 0.6 * g.length * g.direction * (g.kind != "ball")
    a, b = screen(view, at), screen(view, at + np.asarray(shift, float))
    assert mouse(view, QEvent.MouseButtonPress, a)
    for t in (0.5, 1.0):
        assert mouse(view, QEvent.MouseMove, a + t * (b - a), Qt.NoButton)
    if release:
        assert mouse(view, QEvent.MouseButtonRelease, b, buttons=Qt.NoButton)


@pytest.fixture
def cht(panel, monkeypatch):
    """Baugruppe mit geöffnetem Quader."""
    view = panel.view3d

    def show(keep=False):
        view.overlays = tuple(local_mesh_page.overlays(panel))
        view.render()

    monkeypatch.setattr(panel, "_show_geometry", show)
    live(view, monkeypatch)
    panel.add_local_mesh(mesh=ChtLocalMesh("Q", [], box=list(BOX), fluid_level=2))
    panel.local_list.setCurrentRow(0)
    assert panel.edit_local_mesh()
    panel.local_page.redraw()
    look(view, (1, 0.8, 1.2), (0, 1, 0))
    yield panel
    view.plotter.close()
    view.plotter = None


@pytest.fixture
def single(window, monkeypatch):
    """Einzelfluid mit geöffnetem Quader."""
    from cfd_studio.meshing.mesh_settings import LocalRefinement

    live(window.view3d, monkeypatch)
    window.surface = window.view3d.surface
    window.mesh_panel.put_refinement(LocalRefinement("box", 3, "Q", point1=tuple(BOX[:3]), point2=tuple(BOX[3:])), None)
    window._edit_refinement("box", 0)
    look(window.view3d, (1, 0.8, 1.2), (0, 1, 0))
    yield window
    window.view3d.plotter.close()
    window.view3d.plotter = None


def fields(page) -> list[float]:
    spins = page.box_spins if hasattr(page, "box_spins") else [s for _l, _b, ss in page.points.values() for s in ss]
    return [s.value() / 1000.0 for s in spins]


# ------------------------------------------------------------------ Baugruppe
@pytest.mark.parametrize("axis,side", [(k, s) for k in range(3) for s in (0, 1)])
def test_pulling_a_face_changes_the_field_and_the_mesh(cht, axis, side):
    view, page, mesh = cht.view3d, cht.local_page, cht.local_meshes[0]
    changes = []
    page._changed = lambda real=page._changed: (changes.append(1), real())
    outward = 0.01 * grip(view, "face", axis, side).direction
    pull(view, grip(view, "face", axis, side), outward, release=False)
    want = np.array(BOX)
    want[axis + 3 * side] += outward[axis]
    assert np.allclose(fields(page), want, atol=3e-4)                   # Feld läuft sofort mit
    assert mesh.box == BOX and not changes                             # übernommen wird erst beim Loslassen
    actor = view.plotter.renderer.actors[BODY]
    assert np.allclose(np.array(actor.GetBounds())[[0, 2, 4, 1, 3, 5]], fields(page), atol=1e-6)
    view.boxes.release()
    assert np.allclose(mesh.box, want, atol=3e-4) and len(changes) == 1
    assert np.allclose(np.array(view.plotter.renderer.actors[EDGES].GetBounds())[[0, 2, 4, 1, 3, 5]], mesh.box)


def test_moving_with_axis_arrow_and_ball(cht):
    view, mesh = cht.view3d, cht.local_meshes[0]
    pull(view, grip(view, "axis", 0), (0.02, 0, 0))
    assert np.allclose(mesh.box, [0.02, 0, 0, 0.12, 0.04, 0.02], atol=3e-4)
    look(view, (0, 0, 1), (0, 1, 0))                                   # Blick entlang z: Kugel schiebt in x und y
    pull(view, grip(view, "ball"), (-0.01, 0.015, 0))
    assert np.allclose(mesh.box, [0.01, 0.015, 0, 0.11, 0.055, 0.02], atol=5e-4)
    size = np.array(mesh.box[3:]) - mesh.box[:3]
    assert np.allclose(size, (0.1, 0.04, 0.02))


def test_field_moves_the_box_without_a_loop(cht):
    view, page, mesh = cht.view3d, cht.local_page, cht.local_meshes[0]
    calls = []
    page._changed = lambda real=page._changed: (calls.append(1), real())
    page.box_spins[3].setValue(150.0)
    assert mesh.box[3] == pytest.approx(0.15) and len(calls) == 1
    assert view.plotter.renderer.actors[BODY].GetBounds()[1] == pytest.approx(0.15)
    view.plotter.render()
    assert grip(view, "face", 0, 1).at[0] == pytest.approx(0.15)


def test_typed_box_must_not_be_turned_over(cht):
    page, mesh = cht.local_page, cht.local_meshes[0]
    page.box_spins[0].setValue(200.0)                                  # über dem Maximum von 100 mm
    assert mesh.box == BOX and "Noch nicht übernommen" in page.warning.text()
    page.box_spins[3].setValue(300.0)                                  # jetzt passt es: beide Werte gelten
    assert mesh.box[0] == pytest.approx(0.2) and mesh.box[3] == pytest.approx(0.3)
    assert "Noch nicht übernommen" not in page.warning.text()


def test_beside_the_grips_the_mouse_works_as_always(cht):
    view = cht.view3d
    assert not mouse(view, QEvent.MouseButtonPress, (5, 5))
    assert not mouse(view, QEvent.MouseMove, (15, 15), Qt.NoButton)
    ball = screen(view, grip(view, "ball").at)
    assert not mouse(view, QEvent.MouseButtonPress, ball, Qt.MiddleButton, Qt.MiddleButton)      # dreht
    assert not mouse(view, QEvent.MouseMove, ball, Qt.NoButton, Qt.NoButton)
    assert view.plotter.interactor.cursor == Qt.SizeAllCursor
    mouse(view, QEvent.MouseMove, (5, 5), Qt.NoButton, Qt.NoButton)
    assert view.plotter.interactor.cursor is None


def test_escape_while_pulling_puts_the_box_back(cht):
    view, page, mesh = cht.view3d, cht.local_page, cht.local_meshes[0]
    pull(view, grip(view, "face", 0, 1), (0.02, 0, 0), release=False)
    assert fields(page)[3] > 0.11
    key = QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
    assert view.boxes.eventFilter(view.plotter.interactor, key)
    assert not view.boxes.dragging and np.allclose(fields(page), BOX) and mesh.box == BOX
    assert cht.sidebar.is_open()


def test_grips_keep_their_size_when_zooming_and_hide_when_head_on(cht):
    view = cht.view3d

    def pixels(g):
        return np.linalg.norm(screen(view, g.at + g.length * g.direction) - screen(view, g.at))

    before = pixels(grip(view, "face", 0, 1))
    view.plotter.renderer.camera.parallel_scale = 0.2
    view.plotter.render()
    assert pixels(grip(view, "face", 0, 1)) == pytest.approx(before, rel=0.02)
    look(view, (0, 0, 1), (0, 1, 0))
    assert grip(view, "face", 2, 1).length == 0 and grip(view, "face", 0, 1).length > 0


def test_perspective_pulls_to_the_mouse(cht):
    view, mesh = cht.view3d, cht.local_meshes[0]
    cam = view.plotter.renderer.camera
    cam.parallel_projection, cam.position = False, (0.35, 0.25, 0.4)
    view.plotter.renderer.ResetCameraClippingRange()
    view.plotter.render()
    pull(view, grip(view, "face", 0, 1), (0.03, 0, 0))
    assert mesh.box[3] == pytest.approx(0.13, abs=5e-4)


@pytest.mark.parametrize("way", ["ok", "cancel", "delete", "page", "geometry"])
def test_grips_disappear_with_the_page(cht, way):
    view, page = cht.view3d, cht.local_page
    pull(view, grip(view, "face", 0, 1), (0.02, 0, 0))
    moved = copy.deepcopy(cht.local_meshes)
    spot = screen(view, grip(view, "ball").at)
    if way == "ok":
        cht.sidebar.ok_btn.click()
        assert cht.local_meshes == moved
    elif way == "cancel":
        cht.sidebar.cancel_btn.click()
        assert cht.local_meshes[0].box == BOX                          # der alte Quader ist wieder da
    elif way == "delete":
        cht.remove_local_mesh()
        assert page.mesh is None
    elif way == "page":
        cht.pages.setCurrentIndex(cht.page_index["mesh"])
    else:
        cht.geo = None
        page.sync()
    assert not mouse(view, QEvent.MouseButtonPress, spot)
    if way != "geometry":                                              # sonst leert das neue Projekt die Ansicht
        assert not view.boxes.grips and BODY not in view.plotter.renderer.actors


def test_pulled_box_reaches_mesher_and_project_file(cht, tmp_path):
    pull(cht.view3d, grip(cht.view3d, "face", 0, 1), (0.02, 0, 0))
    cht.sidebar.accept()
    setup = ChtSetup.from_dict(cht.current_setup().to_dict())
    box = setup.local_meshes[0].box
    assert box == cht.local_meshes[0].box and box[3] == pytest.approx(0.12, abs=3e-4)
    geom, _regions = local_mesh_entries(setup, tmp_path, cht.geo, tmp_path, 0.003)
    assert "searchableBox" in geom and f"max ({box[3]:g} 0.04 0.02)" in geom


def test_hull_button_takes_the_whole_box_at_once(cht):
    page = cht.local_page
    page.hull_btn.click()
    assert cht.local_meshes[0].box == list(page._hull([]))


# ------------------------------------------------------------------ Einzelfluid
def test_single_fluid_pull_type_and_cancel(single):
    from cfd_studio.meshing.mesh_settings import SnappySettings
    from cfd_studio.meshing.snappy import local_refinement_entries

    view, page, mesh = single.view3d, single.local_page, single.mesh_panel
    calls = []
    mesh.changed.connect(lambda *_: calls.append(1))
    pull(view, grip(view, "face", 1, 1), (0, 0.02, 0), release=False)
    assert fields(page)[4] == pytest.approx(0.06, abs=3e-4) and mesh.refinements[0].point2[1] == 0.04 and not calls
    view.boxes.release()
    assert mesh.refinements[0].point2[1] == pytest.approx(0.06, abs=3e-4) and len(calls) == 1
    pull(view, grip(view, "axis", 0), (0.02, 0, 0))
    r = mesh.refinements[0]
    assert r.point1[0] == pytest.approx(0.02, abs=3e-4) and r.point2[0] == pytest.approx(0.12, abs=3e-4)
    s = SnappySettings.from_dict(mesh.settings().to_dict())
    assert s.refinements == (r,)                                       # Projektdatei
    assert f"{r.point2[1]:g}" in local_refinement_entries(s, 0.05)[0]        # snappyHexMeshDict
    page.points["point2"][2][2].setValue(35.0)
    assert view.plotter.renderer.actors[BODY].GetBounds()[5] == pytest.approx(0.035)
    single.sidebar.reject()
    assert [*mesh.refinements[0].point1, *mesh.refinements[0].point2] == BOX and not view.boxes.grips


@pytest.mark.parametrize("way", ["ok", "page", "delete", "sphere"])
def test_single_fluid_grips_disappear(single, way):
    view = single.view3d
    assert len(view.boxes.grips) == 10
    if way == "ok":
        single.sidebar.accept()
    elif way == "page":
        single.pages.setCurrentIndex(0)
    elif way == "delete":
        single.mesh_panel.remove_refinement(0)
    else:
        single.local_page.kinds["sphere"].setChecked(True)
        assert "nicht möglich" not in view.message.text()             # eine Kugel hat keine Kanten
    assert not view.boxes.grips


def test_flags_do_not_cover_the_grips(single):
    view = single.view3d

    def flags():
        return [n for n in view.plotter.renderer.actors if "label" in n.lower()]

    assert not flags()
    single.sidebar.accept()
    assert flags()


def test_single_fluid_click_on_the_model_keeps_the_page(single):
    single._on_face_picked(1)
    assert single.local_page.active() and single.view3d.boxes.grips
