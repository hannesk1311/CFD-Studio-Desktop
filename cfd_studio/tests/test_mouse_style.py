"""Maussteuerung wie SolidWorks (Mausrad zurück = heranzoomen, Mausradtaste = drehen)."""

import numpy as np
import pytest


def _scene(options=None):
    vtk = pytest.importorskip("vtk")
    ren = vtk.vtkRenderer()
    win = vtk.vtkRenderWindow()
    win.SetOffScreenRendering(1)
    win.AddRenderer(ren)
    win.SetSize(400, 300)
    src = vtk.vtkSphereSource()
    m = vtk.vtkPolyDataMapper()
    m.SetInputConnection(src.GetOutputPort())
    a = vtk.vtkActor()
    a.SetMapper(m)
    ren.AddActor(a)
    ren.ResetCamera()
    iren = vtk.vtkRenderWindowInteractor()
    iren.SetRenderWindow(win)
    from cfd_studio.ui.mouse_style import solidworks_style
    style = solidworks_style(lambda: ren, options)
    iren.SetInteractorStyle(style)
    style.SetDefaultRenderer(ren)
    win.Render()
    return ren, iren


def _dist(ren):
    c = ren.GetActiveCamera()
    return float(np.linalg.norm(np.subtract(c.GetPosition(), c.GetFocalPoint())))


def test_wheel_backward_zooms_in_at_cursor():
    ren, iren = _scene()
    d0 = _dist(ren)
    iren.SetEventInformation(200, 150, 0, 0)
    iren.InvokeEvent("MouseWheelBackwardEvent")
    assert _dist(ren) < d0                           # zurück = heran
    d1 = _dist(ren)
    iren.InvokeEvent("MouseWheelForwardEvent")
    assert _dist(ren) > d1                           # vor = heraus
    # Zoom auf die Mausposition: Brennpunkt wandert Richtung Zeiger (rechts oben)
    f0 = np.array(ren.GetActiveCamera().GetFocalPoint())
    iren.SetEventInformation(380, 280, 0, 0)
    iren.InvokeEvent("MouseWheelBackwardEvent")
    assert np.linalg.norm(np.array(ren.GetActiveCamera().GetFocalPoint()) - f0) > 1e-3


def _drag(iren, ctrl=0):
    iren.SetEventInformation(200, 150, ctrl, 0)
    iren.InvokeEvent("MiddleButtonPressEvent")
    for x in range(200, 260, 10):
        iren.SetEventInformation(x, 150, ctrl, 0)
        iren.InvokeEvent("MouseMoveEvent")
    iren.InvokeEvent("MiddleButtonReleaseEvent")


def test_middle_button_rotates_and_ctrl_pans():
    ren, iren = _scene()
    cam = ren.GetActiveCamera()
    p0, f0 = np.array(cam.GetPosition()), np.array(cam.GetFocalPoint())
    _drag(iren)
    p1, f1 = np.array(cam.GetPosition()), np.array(cam.GetFocalPoint())
    assert np.linalg.norm(p1 - p0) > 1e-3 and np.allclose(f1, f0)        # Drehen um den Brennpunkt
    _drag(iren, ctrl=1)
    assert np.linalg.norm(np.array(cam.GetFocalPoint()) - f1) > 1e-4     # Verschieben


def test_left_button_does_not_rotate_and_double_middle_fits():
    ren, iren = _scene()
    cam = ren.GetActiveCamera()
    p0 = np.array(cam.GetPosition())
    iren.SetEventInformation(200, 150, 0, 0)
    iren.InvokeEvent("LeftButtonPressEvent")
    for x in range(200, 260, 10):
        iren.SetEventInformation(x, 150, 0, 0)
        iren.InvokeEvent("MouseMoveEvent")
    iren.InvokeEvent("LeftButtonReleaseEvent")
    assert np.allclose(cam.GetPosition(), p0)
    iren.SetEventInformation(380, 280, 0, 0)
    iren.InvokeEvent("MouseWheelBackwardEvent")
    iren.InvokeEvent("MouseWheelBackwardEvent")
    d = _dist(ren)
    iren.SetEventInformation(200, 150, 0, 0, "0", 1)       # Wiederholung = Doppelklick
    iren.InvokeEvent("MiddleButtonPressEvent")
    iren.InvokeEvent("MiddleButtonReleaseEvent")
    assert _dist(ren) > d


def test_alt_middle_rolls_view_up():
    ren, iren = _scene()
    cam = ren.GetActiveCamera()
    up0 = np.array(cam.GetViewUp())
    iren.SetEventInformation(250, 150, 0, 0)
    iren.SetAltKey(1)
    iren.InvokeEvent("MiddleButtonPressEvent")
    for x, y in ((250, 170), (230, 190), (200, 200)):
        iren.SetEventInformation(x, y, 0, 0)
        iren.SetAltKey(1)
        iren.InvokeEvent("MouseMoveEvent")
    iren.InvokeEvent("MiddleButtonReleaseEvent")
    assert np.linalg.norm(np.array(cam.GetViewUp()) - up0) > 1e-3


def test_arrow_keys_rotate():
    ren, iren = _scene()
    cam = ren.GetActiveCamera()
    p0 = np.array(cam.GetPosition())
    iren.SetEventInformation(200, 150, 0, 0, "0", 0, "Left")
    iren.InvokeEvent("KeyPressEvent")
    assert np.linalg.norm(np.array(cam.GetPosition()) - p0) > 1e-3


def _drag_button(iren, button, ctrl=0):
    iren.SetEventInformation(200, 150, ctrl, 0)
    iren.InvokeEvent(f"{button}ButtonPressEvent")
    for x in range(200, 260, 10):
        iren.SetEventInformation(x, 150, ctrl, 0)
        iren.InvokeEvent("MouseMoveEvent")
    iren.InvokeEvent(f"{button}ButtonReleaseEvent")


def test_options_left_rotates_middle_pans():
    from cfd_studio.ui.mouse_style import MouseOptions

    ren, iren = _scene(MouseOptions(left="rotate", middle="pan"))
    cam = ren.GetActiveCamera()
    p0, f0 = np.array(cam.GetPosition()), np.array(cam.GetFocalPoint())
    _drag_button(iren, "Left")
    p1, f1 = np.array(cam.GetPosition()), np.array(cam.GetFocalPoint())
    assert np.linalg.norm(p1 - p0) > 1e-3 and np.allclose(f1, f0)             # links dreht
    _drag_button(iren, "Middle")
    assert np.linalg.norm(np.array(cam.GetFocalPoint()) - f1) > 1e-4          # Mitte verschiebt


def test_options_invert_wheel_and_center_zoom():
    from cfd_studio.ui.mouse_style import MouseOptions

    ren, iren = _scene(MouseOptions(invert_wheel=True, zoom_at_cursor=False, wheel_factor=1.3))
    d0 = _dist(ren)
    iren.SetEventInformation(380, 280, 0, 0)
    iren.InvokeEvent("MouseWheelForwardEvent")
    assert _dist(ren) < d0 * 0.8                    # umgekehrt: Rad vor = heran, Stufe 1,3
    f0 = np.array(ren.GetActiveCamera().GetFocalPoint())
    iren.InvokeEvent("MouseWheelForwardEvent")
    assert np.allclose(ren.GetActiveCamera().GetFocalPoint(), f0, atol=1e-6)  # Zoom auf die Bildmitte


def test_options_rotate_speed_and_roundtrip():
    from cfd_studio.ui.mouse_style import PRESETS, MouseOptions

    def swing(speed):
        ren, iren = _scene(MouseOptions(rotate_speed=speed))
        cam = ren.GetActiveCamera()
        p0 = np.array(cam.GetPosition())
        _drag(iren)
        return np.linalg.norm(np.array(cam.GetPosition()) - p0)

    assert swing(2.0) > swing(1.0) * 1.5
    o = MouseOptions(left="pan", wheel_factor=1.4)
    assert MouseOptions.from_dict(o.to_dict()) == o
    assert MouseOptions.from_dict({"left": "quatsch", "wheel_factor": "x", "rotate_speed": 99}).left == "select"
    assert MouseOptions.from_dict({"rotate_speed": 99}).rotate_speed == 5.0
    assert "Zoomstufe=1.40" in o.describe() and all(isinstance(v, tuple) for v in PRESETS.values())


def test_result_colormaps():
    """Temperatur „inferno“, Strömung „turbo“; die SolidWorks-Skala Blau → Rot bleibt wählbar."""
    import matplotlib

    from cfd_studio.postprocessing import visualization as vis
    from cfd_studio.ui.overlays import ColorbarOverlay

    cm = matplotlib.colormaps["solidworks"]
    assert [tuple(round(x) for x in cm(v)[:3]) for v in (0.0, 0.25, 0.5, 0.75, 1.0)] == \
        [(0, 0, 1), (0, 1, 1), (0, 1, 0), (1, 1, 0), (1, 0, 0)]
    assert {k for k, i in vis.FIELDS.items() if i.cmap == "inferno"} == {"T", "wallHeatFlux"}
    assert {i.cmap for i in vis.FIELDS.values()} == {"inferno", "turbo"}
    assert "solidworks" in ColorbarOverlay.COLORMAPS


# ---------------------------------------------------------------- Feinheiten wie in SolidWorks
def _screen(ren, point):
    from cfd_studio.ui.mouse_style import to_display

    return np.array(to_display(ren, point)[:2])


def _parallel(options=None):
    from cfd_studio.ui.mouse_style import set_projection

    ren, iren = _scene(options)
    set_projection(ren.GetActiveCamera(), perspective=False)
    return ren, iren


def _drag_to(iren, start, end, ctrl=0, shift=0, alt=0, repeat=0, n=6):
    iren.SetEventInformation(*start, ctrl, shift, "0", repeat)
    iren.SetAltKey(alt)
    iren.InvokeEvent("MiddleButtonPressEvent")
    for i in range(1, n + 1):
        iren.SetEventInformation(*(int(a + (b - a) * i / n) for a, b in zip(start, end)), ctrl, shift)
        iren.InvokeEvent("MouseMoveEvent")
    iren.InvokeEvent("MiddleButtonReleaseEvent")
    iren.SetAltKey(0)


def _press(iren, sym, ctrl=0, shift=0, alt=0):
    iren.SetEventInformation(200, 150, ctrl, shift, "0", 0, sym)
    iren.SetAltKey(alt)
    iren.InvokeEvent("KeyPressEvent")
    iren.InvokeEvent("CharEvent")
    iren.SetAltKey(0)


def test_rotation_keeps_model_center_after_panning():
    """Ganz im Bild: gedreht wird um die Modellmitte, auch wenn das Modell nicht in der Bildmitte liegt."""
    ren, iren = _parallel()
    ren.GetActiveCamera().SetParallelScale(1.5)
    _drag_to(iren, (200, 150), (270, 180), ctrl=1)
    at = _screen(ren, (0, 0, 0))
    assert np.linalg.norm(at - (200, 150)) > 40
    _drag_to(iren, (200, 150), (260, 100))
    assert np.allclose(_screen(ren, (0, 0, 0)), at, atol=0.01)


def test_rotation_about_visible_spot_when_model_leaves_the_view():
    ren, iren = _parallel()
    ren.GetActiveCamera().SetParallelScale(0.12)                     # nur ein Stück der Kugel ist zu sehen
    c = iren.GetInteractorStyle().control
    marks = []
    c.hooks.mark = lambda p, chosen=False: marks.append(p)
    iren.Render()
    spot = np.array(c.hooks.pick(260, 200))
    _drag_to(iren, (260, 200), (240, 170))
    assert np.allclose(marks[0], spot, atol=2e-3) and marks[-1] is None    # während des Drehens gezeigt, dann weg
    assert np.allclose(_screen(ren, marks[0]), (260, 200), atol=0.6)       # dreht um die Stelle unter dem Zeiger


def test_nearest_visible_spot_beside_the_cursor():
    from cfd_studio.ui.mouse_style import nearest_visible

    ren, iren = _parallel()
    ren.GetActiveCamera().SetParallelScale(0.75)                     # Kugel (r = 0,5): 100 Pixel um die Mitte
    iren.Render()
    x, y = _screen(ren, nearest_visible(ren, 395, 150))
    assert x == pytest.approx(300, abs=4) and y == pytest.approx(150, abs=12)      # Rand der Kugel zum Zeiger hin
    ren.RemoveAllViewProps()
    iren.Render()
    assert nearest_visible(ren, 200, 150) is None


def test_fully_visible_uses_the_surface_not_only_the_box():
    """Ein schräges Rohr füllt seinen Hüllquader nicht: Ecken außerhalb heißt noch nicht, dass etwas fehlt."""
    from cfd_studio.ui.mouse_style import fully_visible

    ren, _iren = _parallel()
    cam = ren.GetActiveCamera()
    cam.SetParallelScale(0.51)                                       # Kugel (r = 0,5) passt, der Würfel darum nicht
    cam.Azimuth(45)
    cam.Elevation(35)
    ren.ResetCameraClippingRange()
    assert fully_visible(ren)
    cam.SetParallelScale(0.45)
    assert not fully_visible(ren)


def test_middle_click_sets_rotation_point_for_one_rotation():
    ren, iren = _parallel()
    c = iren.GetInteractorStyle().control
    spot = np.array(c.hooks.pick(230, 170))
    _drag_to(iren, (230, 170), (230, 170))                           # Klick
    assert np.allclose(c.entity, spot)
    at = _screen(ren, spot)
    _drag_to(iren, (50, 50), (90, 70))                               # Ziehen irgendwo
    assert np.allclose(_screen(ren, spot), at, atol=0.01) and c.entity is None
    _drag_to(iren, (230, 170), (230, 170))
    _drag_to(iren, (5, 5), (5, 5))                                   # Klick daneben hebt die Wahl auf
    assert c.entity is None


def test_click_then_immediate_drag_rotates_instead_of_fitting():
    """Viele klicken und ziehen sofort: Das zweite Drücken zählt als Doppelklick, darf aber nicht einpassen."""
    ren, iren = _parallel()
    cam = ren.GetActiveCamera()
    cam.SetParallelScale(0.3)
    _drag_to(iren, (200, 150), (200, 150))
    p0 = np.array(cam.GetPosition())
    _drag_to(iren, (200, 150), (240, 170), repeat=1)
    assert cam.GetParallelScale() == pytest.approx(0.3) and np.linalg.norm(np.array(cam.GetPosition()) - p0) > 0.1
    _drag_to(iren, (200, 150), (200, 150), repeat=1)
    assert cam.GetParallelScale() > 0.45                             # Doppelklick ohne Ziehen: alles zeigen


def test_wheel_pulls_the_spot_to_the_middle_and_zooms_out_about_the_middle():
    ren, iren = _parallel()
    c = iren.GetInteractorStyle().control
    spot = np.array(c.hooks.pick(245, 185))
    mid, gap = np.array((200, 150)), []
    for _ in range(20):
        c.wheel(245, 185, -1)
        gap.append(np.linalg.norm(_screen(ren, spot) - mid))
    assert all(b < a for a, b in zip(gap, gap[1:])) and gap[-1] < 8  # stetig zur Mitte, nie darüber hinaus
    f = np.array(ren.GetActiveCamera().GetFocalPoint())
    for _ in range(5):
        c.wheel(20, 20, 1)
    assert np.allclose(ren.GetActiveCamera().GetFocalPoint(), f)     # heraus: immer um die Bildmitte


def test_wheel_counts_every_notch():
    ren, iren = _parallel()
    c, cam = iren.GetInteractorStyle().control, ren.GetActiveCamera()
    s = cam.GetParallelScale()
    c.wheel(200, 150, -3)
    assert cam.GetParallelScale() == pytest.approx(s / 1.15 ** 3)


def test_keys_like_solidworks():
    from cfd_studio.ui.mouse_style import camera_state

    ren, iren = _parallel()
    cam, c = ren.GetActiveCamera(), iren.GetInteractorStyle().control
    called = []
    c.hooks.command = lambda name, shift=False: called.append(name)
    p0, scale = np.array(cam.GetPosition()), cam.GetParallelScale()
    _press(iren, "Right")
    assert np.degrees(np.arccos(np.dot(p0, cam.GetPosition()) / np.dot(p0, p0))) == pytest.approx(15)
    _press(iren, "Left")
    _press(iren, "Right", shift=1)
    assert np.allclose(np.dot(p0, cam.GetPosition()), 0, atol=1e-6)  # Umschalt: 90°
    _press(iren, "z")
    assert cam.GetParallelScale() == pytest.approx(scale * 1.25)     # Z heraus, Umschalt+Z heran
    _press(iren, "Z", shift=1)
    assert cam.GetParallelScale() == pytest.approx(scale)
    before = camera_state(cam)
    for sym in ("w", "s", "e", "q", "r", "p", "3", "t", "j", "v", "u"):       # Bedeutung aus VTK/PyVista ist abgeschaltet
        _press(iren, sym)
    assert camera_state(cam) == before
    for i in range(1, 9):
        _press(iren, str(i), ctrl=1)
    _press(iren, "Z", ctrl=1, shift=1)
    _press(iren, "space")
    assert called == ["front", "back", "left", "right", "top", "bottom", "iso", "normal", "previous", "menu"]


def test_right_click_opens_menu_on_release_and_drag_is_a_gesture():
    _ren, iren = _parallel()
    h = iren.GetInteractorStyle().control.hooks
    log = []
    h.context_menu = lambda x, y: log.append(("menu", x, y))
    h.gesture = lambda start, pos=None: log.append(("gesture", start, pos))
    iren.SetEventInformation(100, 100)
    iren.InvokeEvent("RightButtonPressEvent")
    assert log == []
    iren.InvokeEvent("RightButtonReleaseEvent")
    assert log == [("menu", 100, 100)]
    log.clear()
    iren.InvokeEvent("RightButtonPressEvent")
    iren.SetEventInformation(130, 100)
    iren.InvokeEvent("MouseMoveEvent")
    iren.InvokeEvent("RightButtonReleaseEvent")
    assert log == [("gesture", (100, 100), (130, 100)), ("gesture", None, None)]


def test_standard_views_are_those_of_solidworks():
    from cfd_studio.ui.mouse_style import VIEWS, view_along, view_vectors

    assert view_vectors("front") == ((0, 0, 1), (0, 1, 0)) and view_vectors("top") == ((0, 1, 0), (0, 0, -1))
    assert view_vectors("right") == ((1, 0, 0), (0, 1, 0)) and view_vectors("iso")[1] == (0, 1, 0)
    assert view_vectors("front", "z") == ((0, -1, 0), (0, 0, 1)) and view_vectors("top", "z")[0] == (0, 0, 1)
    for up in "yz":
        for k in VIEWS:
            vec, u = view_vectors(k, up)
            assert k == "iso" or np.dot(vec, u) == 0
        for axis in range(3):
            assert abs(view_vectors(view_along(axis, up), up)[0][axis]) == 1


def test_projection_change_keeps_the_size():
    from cfd_studio.ui.mouse_style import set_projection

    ren, _iren = _scene()
    cam = ren.GetActiveCamera()
    a = _screen(ren, (0.1, 0, 0))
    set_projection(cam, perspective=False)
    assert cam.GetParallelProjection() and np.allclose(_screen(ren, (0.1, 0, 0)), a, atol=0.5)
    cam.SetParallelScale(cam.GetParallelScale() / 2)
    set_projection(cam, perspective=True)
    b = _screen(ren, (0.1, 0, 0))
    assert not cam.GetParallelProjection() and np.allclose(b - (200, 150), 2 * (a - (200, 150)), atol=0.5)


def test_zoom_to_area_fills_the_view():
    from cfd_studio.ui.mouse_style import to_display, to_world, zoom_to_area

    ren, _iren = _parallel()
    depth = to_display(ren, (0, 0, 0))[2]
    a, b = to_world(ren, 220, 160, depth), to_world(ren, 300, 200, depth)
    zoom_to_area(ren, (220, 160), (300, 200))
    assert np.allclose(_screen(ren, a), (0, 50), atol=0.5) and np.allclose(_screen(ren, b), (400, 250), atol=0.5)


def test_fit_fills_the_view_along_the_long_side():
    from cfd_studio.ui.mouse_style import fit_view

    vtk = pytest.importorskip("vtk")
    ren, iren = _parallel()
    ren.RemoveAllViewProps()
    src = vtk.vtkCubeSource()
    src.SetBounds(0, 8, 0, 1, 0, 1)                                  # lang und flach, Fenster 400 × 300
    m = vtk.vtkPolyDataMapper()
    m.SetInputConnection(src.GetOutputPort())
    a = vtk.vtkActor()
    a.SetMapper(m)
    ren.AddActor(a)
    fit_view(ren)
    width = _screen(ren, (8, 0.5, 0.5))[0] - _screen(ren, (0, 0.5, 0.5))[0]
    assert width == pytest.approx(400 / 1.1, abs=2) and np.allclose(_screen(ren, (4, 0.5, 0.5)), (200, 150), atol=1)


def test_only_the_middle_button_chooses_a_rotation_point():
    from cfd_studio.ui.mouse_style import MouseOptions

    _ren, iren = _parallel(MouseOptions(left="rotate"))
    iren.SetEventInformation(200, 150, 0, 0)
    iren.InvokeEvent("LeftButtonPressEvent")
    iren.InvokeEvent("LeftButtonReleaseEvent")
    assert iren.GetInteractorStyle().control.entity is None


def test_pictures_and_cuts_use_the_same_views(monkeypatch):
    """Netzschnitt, Darstellungen und FEM-Bilder blicken wie „Vorne“, „Oben“ und „Rechts“."""
    pv = pytest.importorskip("pyvista")
    from cfd_studio.postprocessing.views import look_along

    for up, up_of_axis in ((("y"), ((0, 1, 0), (0, 0, -1), (0, 1, 0))), ("z", ((0, 0, 1), (0, 0, 1), (0, 1, 0)))):
        monkeypatch.setattr(pv.global_theme.camera, "viewup", (0.0, 1.0, 0.0) if up == "y" else (0.0, 0.0, 1.0))
        p = pv.Plotter(off_screen=True)
        p.add_mesh(pv.Box((0, 1, 0, 2, 0, 3)))
        for axis in range(3):
            look_along(p, axis)
            cam = p.renderer.GetActiveCamera()
            assert abs(cam.GetDirectionOfProjection()[axis]) == pytest.approx(1)
            assert np.allclose(cam.GetViewUp(), up_of_axis[axis], atol=1e-6), (up, axis)
        p.close()


def test_fit_leaves_room_for_labels():
    from cfd_studio.ui.mouse_style import fit_view

    ren, _iren = _parallel()                                           # Kugel, Fenster 400 × 300
    fit_view(ren, (100, 30))
    left, right = _screen(ren, (-0.5, 0, 0))[0], _screen(ren, (0.5, 0, 0))[0]
    assert left >= 100 - 2 and right <= 300 + 2 and right - left > 150
