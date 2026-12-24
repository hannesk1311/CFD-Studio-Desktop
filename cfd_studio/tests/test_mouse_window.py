"""Maussteuerung im echten Fenster: Ereignisse laufen durch Qt und die Brücke zu VTK.

Braucht eine Grafik (Windows, X11 oder xvfb); mit ``QT_QPA_PLATFORM=offscreen`` werden die Tests übersprungen."""

import numpy as np
import pytest

pv = pytest.importorskip("pyvista")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from cfd_studio.ui import mouse_style as ms  # noqa: E402


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    if a.platformName() in ("offscreen", "minimal"):
        pytest.skip("kein Fenster mit Grafik")
    return a


def box_scene(p):
    p.clear()
    p.add_mesh(pv.Box((0, 1, 0, 0.4, 0, 0.2)), color="#c9d6e3")
    p.view_isometric()
    p.reset_camera()


@pytest.fixture
def view(app):
    from cfd_studio.ui.view3d_panel import View3DPanel

    v = View3DPanel()
    v.resize(900, 650)
    v.show()
    v.show_scene(box_scene, "Test")
    app.processEvents()
    assert v.interactive
    yield v
    v.close()
    app.processEvents()


def drag(v, button, a, b, mod=Qt.NoModifier, n=8, release=True):
    w = v.plotter.interactor
    QTest.mousePress(w, button, mod, QPoint(*a))
    for i in range(1, n + 1):
        q = QPointF(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n)
        QApplication.sendEvent(w, QMouseEvent(QEvent.MouseMove, q, w.mapToGlobal(q), Qt.NoButton, button, mod))
    if release:
        QTest.mouseRelease(w, button, mod, QPoint(*b))
        QApplication.processEvents()


def wheel(v, pos, delta):
    w, q = v.plotter.interactor, QPointF(*pos)
    QApplication.sendEvent(w, QWheelEvent(q, w.mapToGlobal(q), QPoint(), QPoint(0, delta), Qt.NoButton,
                                          Qt.NoModifier, Qt.NoScrollPhase, False))


def cam(v):
    return v.plotter.renderer.GetActiveCamera()


def at(v, point):
    return np.array(ms.to_display(v.plotter.renderer, point)[:2])


def test_pan_then_rotate_and_zoom_survives_redraw(view):
    assert cam(view).GetParallelProjection()
    centre = (0.5, 0.2, 0.1)
    drag(view, Qt.MiddleButton, (450, 300), (560, 280), Qt.ControlModifier)
    p = at(view, centre)
    drag(view, Qt.MiddleButton, (450, 300), (560, 340))
    assert np.allclose(at(view, centre), p, atol=0.01)
    wheel(view, (450, 300), -360)                                  # schnell gedreht: drei Rasten in einem Ereignis
    state = ms.camera_state(cam(view))
    view.render()
    assert np.allclose(np.hstack(ms.camera_state(cam(view))), np.hstack(state))


def test_wheel_counts_notches_and_alt_rolls(view):
    s = cam(view).GetParallelScale()
    wheel(view, (450, 300), -360)
    assert cam(view).GetParallelScale() == pytest.approx(s / 1.15 ** 3)
    view.fit()
    d, up = cam(view).GetDirectionOfProjection(), np.array(cam(view).GetViewUp())
    drag(view, Qt.MiddleButton, (650, 300), (500, 120), Qt.AltModifier)
    assert np.allclose(cam(view).GetDirectionOfProjection(), d) and np.linalg.norm(cam(view).GetViewUp() - up) > 0.3


def test_previous_view_and_keys(view):
    w = view.plotter.interactor
    w.setFocus()
    start = np.hstack(ms.camera_state(cam(view)))
    QTest.keyClick(w, Qt.Key_5, Qt.ControlModifier)
    assert np.allclose(cam(view).GetDirectionOfProjection(), (0, -1, 0)) and np.allclose(cam(view).GetViewUp(), (0, 0, -1))
    QTest.keyClick(w, Qt.Key_Up)
    assert cam(view).GetViewAngle() == pytest.approx(30)           # PyVista zoomte hier zusätzlich
    for _ in range(2):
        QTest.keyClick(w, Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
    assert np.allclose(np.hstack(ms.camera_state(cam(view))), start)


def test_right_drag_picks_a_view_and_click_opens_the_menu(view, monkeypatch):
    menus = []
    monkeypatch.setattr(view, "_show_context_menu", lambda pos: menus.append(pos))
    drag(view, Qt.RightButton, (450, 300), (480, 300), release=False)
    ring = view.navigation.ring
    assert ring.isVisible() and ring.active == "right" and ring.geometry().center().x() == pytest.approx(
        view.plotter.interactor.mapTo(view, QPoint(450, 300)).x(), abs=2)
    QTest.mouseRelease(view.plotter.interactor, Qt.RightButton, Qt.NoModifier, QPoint(480, 300))
    assert ring.isHidden() and not np.allclose(cam(view).GetDirectionOfProjection(), (-1, 0, 0))    # zu kurz gezogen
    drag(view, Qt.RightButton, (450, 300), (550, 300))
    assert np.allclose(cam(view).GetDirectionOfProjection(), (-1, 0, 0)) and menus == []
    QTest.mouseClick(view.plotter.interactor, Qt.RightButton, Qt.NoModifier, QPoint(300, 200))
    QApplication.processEvents()
    assert menus == [QPoint(300, 200)]


def test_click_on_the_axes(view):
    nav, ren = view.navigation, view.plotter.renderer
    w = view.plotter.interactor
    axes = ren.axes_widget.GetRenderer()
    x, y = np.array(ms.to_display(axes, (0.7, 0, 0))[:2])
    assert nav.axis_at(x, y) == 0 and nav.axis_at(w.width() / 2, w.height() / 2) is None
    QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, nav._logical(x, y))
    assert np.allclose(cam(view).GetDirectionOfProjection(), (-1, 0, 0))                 # Blick entlang x
    nav.click_axis(0)
    assert np.allclose(cam(view).GetDirectionOfProjection(), (1, 0, 0))                  # noch einmal: andere Seite
    nav.click_axis(1, shift=True)
    assert np.allclose(np.abs(cam(view).GetDirectionOfProjection()), (0, 0, 1), atol=1e-6)


def test_middle_click_marks_the_spot_without_disturbing_the_view(view):
    ren = view.plotter.renderer
    bounds = ren.ComputeVisiblePropBounds()
    x, y = at(view, (0.5, 0.4, 0.1))
    QTest.mouseClick(view.plotter.interactor, Qt.MiddleButton, Qt.NoModifier, view.navigation._logical(x, y))
    assert "mouse_pivot" in view.plotter.actors and ren.ComputeVisiblePropBounds() == bounds
    assert view.navigation.pick(int(x), int(y)) == pytest.approx((0.5, 0.4, 0.1), abs=0.01)
    drag(view, Qt.MiddleButton, (200, 200), (260, 240))
    assert np.allclose(at(view, (0.5, 0.4, 0.1)), (x, y), atol=2) and "mouse_pivot" not in view.plotter.actors


def test_zoom_to_area(view):
    view.area_btn.click()
    s = cam(view).GetParallelScale()
    drag(view, Qt.LeftButton, (400, 250), (500, 310))
    assert cam(view).GetParallelScale() < 0.3 * s and not view.area_btn.isChecked()
    view.navigation.previous_view()
    assert cam(view).GetParallelScale() == pytest.approx(s)


def test_orbit_pictures_differ(view, tmp_path):
    """Die gespeicherte Rundumsicht dreht das Modell auch im echten Fenster."""
    from PySide6.QtGui import QImage

    state = np.hstack(ms.camera_state(cam(view)))
    images = []
    for az in (0.0, 90.0):
        view.camera_azimuth = az
        images.append(QImage(str(view.save_image(tmp_path / f"{az:.0f}.png", min_width=0))))
    view.camera_azimuth = 0.0
    assert images[0].size() == images[1].size() and images[0] != images[1]
    assert np.allclose(np.hstack(ms.camera_state(cam(view))), state)


def test_visible_spot_works_with_anti_aliasing(view):
    """Kantenglättung (MSAA) darf die Suche in der Tiefenkarte nicht lahmlegen."""
    view.plotter.enable_anti_aliasing("msaa", multi_samples=8)
    view.plotter.render()
    hit = ms.nearest_visible(view.plotter.renderer, 5, 5)
    assert hit is not None and all(-0.01 <= v <= 1.01 for v in hit)


def test_standard_views_hold_for_pictures(view):
    """Ausrichtung mit Y oben auch für Ansichten, die eine Szene selbst setzt (Netz, Bericht)."""
    assert tuple(pv.global_theme.camera.viewup) == (0.0, 1.0, 0.0)
    assert cam(view).GetViewUp()[1] > 0.7 and cam(view).GetParallelProjection()


# ---------------------------------------------------------------- Geometrieansicht
def model():
    """Quader 2 × 1 × 1 (Flächen 1…6) und daneben ein Zylinder ohne Deckel entlang z (Fläche 7)."""
    from cfd_studio.geometry.cad_import import _to_polydata

    box = pv.Box((0, 2, 0, 1, 0, 1)).triangulate().compute_normals(cell_normals=True, point_normals=False)
    tri = np.asarray(box.points)[box.faces.reshape(-1, 4)[:, 1:]]
    key = [tuple(np.round(n).astype(int)) for n in box.cell_data["Normals"]]
    faces = {tag: tri[[k == d for k in key]] for tag, d in enumerate(
        ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)), 1)}
    cyl = pv.Cylinder(center=(4, 0.5, 0.5), direction=(0, 0, 1), radius=0.5, height=1.0, resolution=48,
                      capping=False).triangulate()
    faces[7] = np.asarray(cyl.points)[cyl.faces.reshape(-1, 4)[:, 1:]]
    return _to_polydata(faces, {})


def click(v, button, world):
    x, y = at(v, world)
    QTest.mouseClick(v.plotter.interactor, button, Qt.NoModifier, v.navigation._logical(x, y))
    QApplication.processEvents()


def test_faces_in_the_geometry_view(view):
    picked = []
    view.face_picked.connect(picked.append)
    view.show_geometry(model(), callouts={1: ("Einlass", "inlet", False)})
    view.set_camera("iso")
    w = view.plotter.interactor
    w.setFocus()
    click(view, Qt.MiddleButton, (1.0, 1.0, 0.5))                        # Deckfläche des Quaders
    assert "mouse_face" in view.plotter.actors and "mouse_pivot" in view.plotter.actors
    click(view, Qt.LeftButton, (1.0, 1.0, 0.5))
    assert picked[-1] == 3 and view.chosen_face() is not None
    QTest.keyClick(w, Qt.Key_8, Qt.ControlModifier)                      # Normal auf die Fläche
    assert np.allclose(cam(view).GetDirectionOfProjection(), (0, -1, 0), atol=1e-6)
    view.set_camera("iso")
    click(view, Qt.LeftButton, (4.0, 0.5 + 0.5 * np.sin(np.pi / 4), 0.5 + 0.0))
    if picked[-1] != 7:                                                  # sichtbare Stelle des Mantels
        click(view, Qt.LeftButton, (4.35, 0.85, 0.5))
    assert picked[-1] == 7
    QTest.keyClick(w, Qt.Key_8, Qt.ControlModifier)                      # Zylinder: entlang seiner Achse
    assert np.allclose(np.abs(cam(view).GetDirectionOfProjection()), (0, 0, 1), atol=1e-3)


def test_face_direction_of_a_single_triangle_and_a_cone():
    from cfd_studio.ui.view_navigation import face_direction

    one = pv.PolyData(np.array([(0.0, 0, 0), (1, 0, 0), (0, 1, 0)]), [3, 0, 1, 2])
    d, flat = face_direction(one)
    assert flat and np.allclose(np.abs(d), (0, 0, 1))
    cone = pv.Cone(direction=(1, 0, 0), height=0.3, radius=1.0, resolution=40, capping=False).triangulate()  # stumpf
    d, flat = face_direction(cone)
    assert not flat and np.allclose(np.abs(d), (1, 0, 0), atol=1e-3)


# ---------------------------------------------------------------- Filme
def corners_inside(v, bounds, margin=1.0):
    w, h = v.plotter.renderer.GetSize()
    pts = [at(v, (x, y, z)) for x in bounds[:2] for y in bounds[2:4] for z in bounds[4:]]
    return all(-margin <= x <= w + margin and -margin <= y <= h + margin for x, y in pts)


def long_box(p):
    p.clear()
    p.add_mesh(pv.Box((0, 8, 0, 1, 0, 1)), color="#c9d6e3")
    p.view_isometric()
    p.reset_camera()


def test_orbit_keeps_a_long_model_in_view(view):
    view.show_scene(long_box, "Film")
    view.loose_fit = True
    view.set_camera("iso")
    state = ms.camera_state(cam(view))
    for az in range(0, 360, 15):
        view.camera_azimuth = float(az)
        view._animation_camera(view.plotter)
        assert corners_inside(view, (0, 8, 0, 1, 0, 1)), az
        ms.restore_camera(view.plotter.renderer, state)
    view.camera_azimuth, view.loose_fit = 0.0, False


def test_section_film_shows_the_whole_cross_section(view):
    view.show_scene(long_box, "Film")
    view.loose_fit = True
    view.view_along(0)
    view.camera_zoom = 0.8 * 8.0 / 1.0                                   # wie animate_cut
    view._animation_camera(view.plotter)
    h = view.plotter.renderer.GetSize()[1]
    tall = at(view, (0, 1, 0))[1] - at(view, (0, 0, 0))[1]
    assert corners_inside(view, (0, 0, 0, 1, 0, 1)) and 0.55 * h < abs(tall) < h
    view.camera_zoom, view.loose_fit = 1.0, False


def test_mouse_survives_a_style_reset(view):
    """Nach einer Rechnung oder einem Neuladen setzt VTK seinen eigenen Stil; die App stellt die Maus wieder her."""
    w = view.plotter.interactor
    view.plotter.enable_trackball_style()
    view.ensure_mouse()
    look, scale = cam(view).GetDirectionOfProjection(), cam(view).GetParallelScale()
    drag(view, Qt.MiddleButton, (450, 300), (520, 340))
    assert not np.allclose(cam(view).GetDirectionOfProjection(), look, atol=1e-3)     # dreht
    look = cam(view).GetDirectionOfProjection()
    wheel(view, (450, 300), -120)
    assert cam(view).GetParallelScale() < scale                                       # Rad zurück = heran
    up = cam(view).GetViewUp()
    drag(view, Qt.MiddleButton, (450, 300), (520, 300), Qt.AltModifier)
    assert np.allclose(cam(view).GetDirectionOfProjection(), look, atol=1e-6)         # rollt: Blick bleibt
    assert not np.allclose(cam(view).GetViewUp(), up, atol=1e-3)
    w.setFocus()
    QTest.keyClick(w, Qt.Key_7, Qt.ControlModifier)
    d = -np.array(cam(view).GetDirectionOfProjection())
    assert np.allclose(d, np.ones(3) / np.sqrt(3), atol=1e-6)                         # Isometrisch


@pytest.mark.parametrize("reset", ["pyvista", "vtk"])
def test_left_click_never_rotates_after_style_was_replaced(view, reset):
    """PyVista (``update_style``) oder VTK setzt den Standardstil: links dreht trotzdem nicht."""
    if reset == "pyvista":
        view.plotter.iren.update_style()
    else:
        from vtkmodules.vtkInteractionStyle import vtkInteractorStyleTrackballCamera

        view.plotter.iren.interactor.SetInteractorStyle(vtkInteractorStyleTrackballCamera())
    before = np.array(cam(view).GetPosition())
    drag(view, Qt.LeftButton, (300, 250), (420, 300))
    assert np.allclose(before, cam(view).GetPosition())
    drag(view, Qt.MiddleButton, (300, 250), (420, 300))
    assert not np.allclose(before, cam(view).GetPosition())


def test_pull_box_of_local_mesh(view):
    """Quader eines lokalen Netzes: Pfeil an der Fläche ziehen; daneben dreht und zoomt die Maus wie immer."""
    from cfd_studio.meshing.mesh_settings import LocalRefinement

    state = {"box": [0.2, 0.1, 0.05, 0.6, 0.3, 0.15], "live": []}
    view.boxes.connect_page(lambda: state["box"], state["live"].append, lambda box: state.update(box=box))
    surface = pv.Box((0, 1, 0, 0.4, 0, 0.2)).triangulate()
    for name in ("face", "role"):
        surface.cell_data[name] = np.zeros(surface.n_cells, int)
    b = state["box"]
    view.show_geometry(surface, refinements=(LocalRefinement("box", 2, point1=tuple(b[:3]), point2=tuple(b[3:])),))
    QApplication.processEvents()
    w, k = view.plotter.interactor, view.plotter.interactor.devicePixelRatioF()

    def pixel(point):
        x, y = at(view, point)
        return round(x / k), round(w.height() - y / k)

    grip = next(g for g in view.boxes.grips if (g.kind, g.axis, g.side) == ("face", 0, 1))
    held = grip.at + 0.6 * grip.length * grip.direction
    drag(view, Qt.LeftButton, pixel(held), pixel(held + (0.2, 0, 0)))
    assert state["box"][3] == pytest.approx(0.8, abs=0.01) and state["box"][:3] == b[:3] and state["live"]
    before = np.hstack(ms.camera_state(cam(view)))
    drag(view, Qt.MiddleButton, (40, 60), (120, 100))
    assert not np.allclose(np.hstack(ms.camera_state(cam(view))), before)
    s = cam(view).GetParallelScale()
    wheel(view, (450, 300), -120)
    assert cam(view).GetParallelScale() < s
