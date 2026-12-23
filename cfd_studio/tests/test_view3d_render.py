"""Grafikfenster: eine Szene wird aufgebaut und dann genau einmal gezeichnet."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("pyvista")

from cfd_studio.ui import view3d_panel as v3  # noqa: E402


@pytest.fixture
def panel(monkeypatch):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setattr(v3, "add_axes", lambda p: None)
    p = v3.View3DPanel(static=True)
    monkeypatch.setattr(p, "ensure_mouse", lambda: None)
    monkeypatch.setattr(v3.View3DPanel, "interactive", property(lambda self: True))
    p.plotter = MagicMock(suppress_rendering=False)
    yield p
    p.plotter = None
    p.deleteLater()
    app.processEvents()


def test_scene_is_drawn_once(panel):
    seen = []
    panel.show_scene(lambda p: seen.append(p.suppress_rendering))
    assert seen == [True] and panel.plotter.suppress_rendering is False
    assert panel.plotter.render.call_count == 1


def test_failed_scene_does_not_freeze_the_view(panel):
    def broken(_p):
        raise ValueError("kaputt")

    panel.show_scene(broken)
    assert panel.plotter.suppress_rendering is False and "kaputt" in panel.message.text()


def test_axes_do_not_cover_the_colorbar():
    from cfd_studio.ui.view3d_panel import AXES, axes_viewport

    assert axes_viewport((1500, 730), (110, 260)) == (0.0, 0.0, *AXES)              # genug Platz: unten links
    x0, y0, x1, y1 = axes_viewport((950, 284), (110, 260))                          # niedrige Grafik: daneben
    assert x0 * 950 >= 110 and x1 - x0 == pytest.approx(AXES[0]) and (y0, y1) == (0.0, AXES[1])
    assert axes_viewport((950, 284), None)[0] == 0.0                                # keine Farbskala
    assert axes_viewport((100, 100), (150, 90))[2] <= 1.0
