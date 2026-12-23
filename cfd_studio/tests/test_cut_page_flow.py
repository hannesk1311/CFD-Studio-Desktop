"""Seite „Schnittdarstellung“ wie in SolidWorks Flow: Auswahl mit Symbolknöpfen, Ebenen vorne/oben/rechts,
Versatz als Zahl mit Schieber darunter."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("pyvista")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtWidgets import QApplication  # noqa: E402

from cfd_studio.tests.test_cut_tools import box, cut  # noqa: E402
from cfd_studio.ui.feature_editor import FeatureEditor  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def editor(feature) -> FeatureEditor:
    ed = FeatureEditor()
    ed.set_fields([("T", "Temperatur [°C]")], {"T": (20.0, 70.0)}, box().internal.bounds)
    ed.set_feature(feature)
    return ed


def visible(ed, widget) -> bool:
    return ed._form_of[widget].isRowVisible(widget)


def label(ed, name: str) -> str:
    return ed._rows._labels[name].text()


def test_planes_are_named_like_in_flow(app):
    ed = editor(cut())
    names = {ed.orientation.itemData(i): ed.orientation.itemText(i) for i in range(ed.orientation.count())}
    assert names["z"].startswith("Ebene vorne") and "⟂ z" in names["z"]
    assert names["y"].startswith("Ebene oben") and "⟂ y" in names["y"]
    assert names["x"].startswith("Ebene rechts") and "⟂ x" in names["x"]
    assert set(names) == {"long", "flow", "x", "y", "z", "face"}


def test_offset_field_with_slider_below(app):
    ed = editor(cut(orientation="x", position=0.25))
    assert label(ed, "place") == "Versatz" and ed.place.text().replace(",", ".") == "25.000 mm"   # Abstand zum Ursprung (Komma je nach Sprache)
    assert visible(ed, ed.place) and visible(ed, ed._pos_row) and not visible(ed, ed.offset_slider)
    form = ed._form_of[ed.place]
    assert form.getWidgetPosition(ed.place)[0] < form.getWidgetPosition(ed._pos_row)[0]
    ed.orientation.setCurrentIndex(ed.orientation.findData("long"))
    assert label(ed, "place") == "Koordinate" and ed.place.text().startswith("z = ")
    ed.orientation.setCurrentIndex(ed.orientation.findData("flow"))
    assert label(ed, "pos_row") == "Lage" and not visible(ed, ed.place)


def test_selection_buttons(app):
    feature = cut(orientation="y")
    ed = editor(feature)
    asked, cancelled = [], []
    ed.face_requested.connect(lambda: asked.append(True))
    ed.face_cancelled.connect(lambda: cancelled.append(True))
    assert ed.select_plane.isChecked() and not ed.select_face.isChecked() and not visible(ed, ed.face_btn)
    ed.select_face.click()                       # wartet auf den Klick; gewählt bleibt die Ebene
    assert asked == [True] and ed.select_plane.isChecked() and not ed.select_face.isChecked()
    ed.select_plane.click()
    assert cancelled == [True] and feature.params["orientation"] == "y"
    feature.params.update(orientation="face", face_origin=[0.1, 0.02, 0.01], face_normal=[-1.0, 0.0, 0.0])
    ed.set_feature(feature)
    assert ed.select_face.isChecked() and visible(ed, ed.face_btn)
    ed.select_plane.click()                      # zurück zu einer Ebene
    assert feature.params["orientation"] == "long" and ed.select_plane.isChecked()


def test_face_offset_slider(app):
    feature = cut(orientation="face", face_origin=[0.1, 0.02, 0.01], face_normal=[-1.0, 0.0, 0.0], offset=0.025)
    ed = editor(feature)
    assert visible(ed, ed.offset) and visible(ed, ed.offset_slider) and not visible(ed, ed._pos_row)
    assert ed.offset_slider.value() == 250                    # 25 von 100 mm
    changes = []
    ed.changed.connect(lambda: changes.append(True))
    ed.offset_slider.setValue(600)
    assert feature.params["offset"] == pytest.approx(0.06) and ed.offset.value() == pytest.approx(60) and changes
    ed.offset.setValue(10)
    assert ed.offset_slider.value() == 100 and feature.params["offset"] == pytest.approx(0.01)
