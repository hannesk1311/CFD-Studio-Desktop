"""Farbskala der Grafik: aus der Szene übernommen, verschiebbar, Einstellungen wirken auf die Szene."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pv = pytest.importorskip("pyvista")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

import numpy as np  # noqa: E402
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from cfd_studio.ui.view3d_panel import View3DPanel  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _scene_plotter():
    p = pv.Plotter(off_screen=True)
    m = pv.Sphere()
    m["T"] = np.linspace(20.0, 80.0, m.n_points)
    p.add_mesh(m, scalars="T", cmap="solidworks", clim=(20.0, 80.0),
               scalar_bar_args={"title": "Temperatur [°C]"})
    return p, m


def test_scene_bar_is_adopted_and_removed(app):
    v = View3DPanel(static=True)
    p, _ = _scene_plotter()
    assert "Temperatur [°C]" in p.scalar_bars
    v._adopt_scalar_bars(p)
    assert not p.scalar_bars
    ov = v.colorbar
    assert ov.title == "Temperatur [°C]" and (ov.lo, ov.hi) == (20.0, 80.0) and len(ov.colors) == 64
    p.close()


def test_overrides_change_scene_and_reset_on_other_quantity(app):
    v = View3DPanel(static=True)
    p, _ = _scene_plotter()
    v._adopt_scalar_bars(p)                   # erste Zeichnung
    p.close()
    v.colorbar.range_override = (30.0, 50.0)  # Nutzer stellt um, die Szene wird neu gezeichnet
    v.colorbar.cmap_override = "viridis"
    p, _ = _scene_plotter()
    v._adopt_scalar_bars(p)
    mapper = next(a.GetMapper() for a in p.renderer.actors.values() if hasattr(a, "GetMapper") and a.GetMapper())
    assert mapper.GetScalarRange() == (30.0, 50.0)
    assert mapper.GetLookupTable().GetTableRange() == (30.0, 50.0)
    v._bar_changed("b")                       # andere Größe: Einstellungen weg
    assert v.colorbar.range_override is None and v.colorbar.cmap_override is None
    p.close()


def test_drag_moves_and_remembers_position(app):
    v = View3DPanel(static=True)
    v.resize(800, 600)
    ov = v.colorbar

    def ev(typ, pt):
        return QMouseEvent(typ, QPointF(pt), QPointF(pt), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    ov.move(20, 20)
    ov.mousePressEvent(ev(QEvent.MouseButtonPress, QPoint(5, 5)))
    ov.mouseMoveEvent(ev(QEvent.MouseMove, QPoint(205, 105)))
    ov.mouseReleaseEvent(ev(QEvent.MouseButtonRelease, QPoint(205, 105)))
    assert ov.user_pos is not None and ov.pos() == ov.user_pos and ov.pos().x() > 100
    ov.reset_position()
    assert ov.user_pos is None


def test_bar_shrinks_with_a_low_view(app):
    v = View3DPanel(static=True)
    bar = v.colorbar
    full = bar.height()
    bar.fit(full)
    assert bar.height() == full and bar.shown_ticks() == 9
    bar.fit(150)                               # alle Felder offen auf kleinem Bildschirm
    assert bar.height() <= 150 and 2 <= bar.shown_ticks() < 9
    bar.notes = ["Notiz"]
    bar.fit(10)                                # nie unlesbar klein
    assert bar.height() > 100 and bar.shown_ticks() >= 2
    bar.notes = []
    bar.fit(1000)
    assert bar.height() == full and bar.shown_ticks() == 9 and bar.ticks == 9


# ------------------------------------------------------------------- mehrere Größen gleichzeitig
@pytest.fixture
def two(app):
    """Schnitt mit Temperatur und nach der Geschwindigkeit gefärbte Isofläche."""
    from cfd_studio.postprocessing.features import ResultFeature
    from cfd_studio.tests.test_display_layers import fluid

    v = View3DPanel(static=True)
    v.resize(900, 600)
    v.data, v.mode = fluid(), "result"
    v.features = [ResultFeature("cut", "S", params={"orientation": "z", "field": "T"}),
                  ResultFeature("iso", "I", params={"field": "T", "value": 50.0, "color_field": "U_mag"})]
    yield v
    v.deleteLater()


def bars(v):
    return [b for b in v.colorbars if not b.isHidden()]


def actors(v):
    p = pv.Plotter(off_screen=True)
    v._scene()(p)
    v._adopt_scalar_bars(p)
    out = {n: a.GetMapper().GetScalarRange() for n, a in p.actors.items() if "|" in n}
    p.close()
    return out


def test_every_quantity_has_its_own_bar(two):
    two.render()
    assert [b.title for b in bars(two)] == ["Temperatur [°C]", "Geschwindigkeit [m/s]"]
    a, b = bars(two)
    assert a is two.colorbar and (b.lo, b.hi) == pytest.approx((0.05, 1.95), abs=0.06)
    assert b.x() >= a.x() + 100 and b.y() == a.y()
    two.features[1].visible = False
    two.render()
    assert [b.title for b in bars(two)] == ["Temperatur [°C]"]
    two.clear()
    assert bars(two) == []


def test_settings_belong_to_the_quantity(two):
    two.render()
    bars(two)[1].range_override = (0.5, 1.0)
    got = actors(two)
    assert got["1_0|iso"] == (0.5, 1.0) and got["0_0|contours"] != (0.5, 1.0)
    two.features[0].visible = False                        # Geschwindigkeit rückt an die erste Stelle
    two.render()
    assert [b.title for b in bars(two)] == ["Geschwindigkeit [m/s]"] and bars(two)[0].range_override == (0.5, 1.0)
    two.features[0].visible = True
    two.render()
    assert [b.range_override for b in bars(two)] == [None, (0.5, 1.0)]


def test_title_of_the_second_bar_changes_its_quantity(two):
    two.render()
    seen = []
    two.field_chosen.connect(lambda new, old: seen.append((new, old)))
    two.field_source = lambda: [("", [("T", "Temperatur"), ("U_mag", "Geschwindigkeit"), ("p_pa", "Druck")])]
    menu = two.field_menu(field=bars(two)[1].field)
    assert [a.text() for a in menu.actions() if a.isChecked()] == ["Geschwindigkeit"]
    menu.actions()[2].trigger()
    assert seen == [("p_pa", "U_mag")]


# ------------------------------------------------------------------- gespeicherte Bilder
def test_saved_image_shows_the_colour_bars(two, monkeypatch, tmp_path):
    """Die Skalen liegen als Bedienelemente über der 3D-Szene und fehlten in Bildern für den Bericht."""
    from unittest.mock import MagicMock

    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QWidget

    two.render()
    area = QWidget(two)
    area.setGeometry(0, 40, 600, 400)
    asked = []

    def screenshot(_name=None, return_img=True, scale=1, **_kw):
        asked.append(scale)
        return np.full((400 * scale, 600 * scale, 3), 255, np.uint8)

    two.plotter = MagicMock(interactor=area, screenshot=screenshot)
    monkeypatch.setattr(View3DPanel, "interactive", property(lambda self: True))
    two._place_colorbar()
    img = QImage(str(two.save_image(tmp_path / "bild.png")))
    assert asked == [4] and (img.width(), img.height()) == (2400, 1600)          # scharf genug für den Bericht
    for bar in bars(two):
        at = area.mapFrom(two, bar.pos())
        x, top = 4 * (at.x() + 8), 4 * (at.y() + bar.TOP)
        low, high = img.pixelColor(x, top + 4 * (bar.BAR_H - 4)), img.pixelColor(x, top + 16)
        for seen, end in ((low, 0), (high, -1)):                                 # unten der kleinste Wert
            want = bar._shown_colors()[end]
            assert max(abs(a - b) for a, b in zip(seen.getRgb()[:3], want.getRgb()[:3])) < 40
    assert QImage(str(two.save_image(tmp_path / "film.png", min_width=0))).width() == 600
    two.plotter = None


def test_no_bar_without_colours(two):
    """Nur Netz oder einfarbige Isofläche: keine Farbskala einer Größe, die gar nicht zu sehen ist."""
    from cfd_studio.postprocessing.features import set_layers

    two.field.addItem("Temperatur", "T")                         # Schnellansicht hat eine Größe gewählt
    set_layers(two.features[0].params, ["mesh"])
    two.features[1].params["color_field"] = None
    two.render()
    assert bars(two) == []


def test_isolines_move_with_the_range_of_the_bar(two):
    from cfd_studio.postprocessing.features import set_layers

    two.features = two.features[:1]
    two.features[0].params["iso_count"] = 1
    set_layers(two.features[0].params, ["contours", "isolines"])

    def place():
        p = pv.Plotter(off_screen=True)
        two._scene()(p)
        a = next(a for n, a in p.actors.items() if n.endswith("|isolines"))
        a.GetMapper().Update()
        x = a.GetBounds()[0]
        p.close()
        return x

    two.render()
    assert place() == pytest.approx(0.5, abs=0.02)
    two.colorbar.set_range(20.0, 40.0)
    assert place() == pytest.approx(0.3, abs=0.01)


def test_log_scale_applies_to_scene_and_ticks(app):
    v = View3DPanel(static=True)
    p, _ = _scene_plotter()
    v._adopt_scalar_bars(p)
    p.close()
    ov = v.colorbar
    ov.ticks, ov.log = 3, True
    assert ov.has_overrides() and ov.tick_values() == pytest.approx([20.0, 40.0, 80.0])      # geometrisch
    p, _ = _scene_plotter()
    v._adopt_scalar_bars(p)
    mapper = next(a.GetMapper() for a in p.renderer.actors.values() if hasattr(a, "GetMapper") and a.GetMapper())
    assert mapper.GetLookupTable().GetScale() == 1 and mapper.GetScalarRange() == (20.0, 80.0)
    p.close()


def test_log_scale_needs_positive_values(app):
    ov = View3DPanel(static=True).colorbar
    ov.set_scale("Druck [Pa]", "viridis", -5.0, 100.0)
    ov.log = True
    lo, hi = ov.shown_range()
    assert 0 < lo < hi == 100.0                       # untere Grenze angehoben
    ov.set_scale("Druck [Pa]", "viridis", -50.0, -1.0)
    assert ov.shown_range() == (-50.0, -1.0) and not ov.log_active()


def test_horizontal_bar_is_wide_and_keeps_its_direction(app):
    ov = View3DPanel(static=True).colorbar
    ov.set_scale("Temperatur [°C]", "viridis", 20.0, 80.0)
    tall = (ov.width(), ov.height())
    ov._set(horizontal=True)
    assert ov.width() > ov.height() and ov.height() < tall[1]
    assert ov.rect().contains(ov.title_rect().toRect())
    ov.fit(150)                                       # niedrige Grafik staucht die waagerechte Skala nicht
    assert ov.width() > ov.height()
    ov.grab()                                         # Zeichnen ohne Fehler
    ov.reset_overrides()                              # andere Größe: Richtung bleibt
    assert ov.horizontal
