"""Ergebnisparameter in der Oberfläche: einfügen, Stelle wählen, Werte, Baum, Bericht."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import numpy as np
import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")

from PySide6.QtCore import Qt  # noqa: E402

from cfd_studio.postprocessing.features import PARAMETER_KINDS  # noqa: E402
from cfd_studio.tests.test_analysis_tree import children, find, menu_texts  # noqa: E402
from cfd_studio.tests.test_command_manager import assembly  # noqa: E402, F401
from cfd_studio.tests.test_property_manager import app, window  # noqa: E402, F401
from cfd_studio.tests.test_result_parameters import box  # noqa: E402


@pytest.fixture
def loaded(window):  # noqa: F811
    """Einzelfluid mit geladenem Lauf: Würfel 1 m, T = 100·x, |U| = y."""
    window.view3d.data = box()
    return window


@pytest.fixture
def cht(assembly):  # noqa: F811
    p = assembly.cht
    p.project.new_run_dir()
    p.view3d.data, p.view3d.extra_data = box(), [box(1.0, 1.5, solid=True)]
    p._loaded_names = ["abgas", "stahl"]
    p.current_run = "run-1"
    return p


def values(editor):
    t = editor.table
    return {t.item(r, 0).text(): [t.item(r, c).text() for c in range(1, t.columnCount())] for r in range(t.rowCount())}


def number(text):
    return float(text.replace(",", "."))


@pytest.mark.parametrize("kind", PARAMETER_KINDS)
def test_insert_from_command_bar(loaded, kind):
    w = loaded
    menu = w.commands.button("insert").item.menu               # Befehlsleiste: „Einfügen“
    menu.aboutToShow.emit()
    assert w.act_insert[kind] in menu.actions() and not w.act_insert[kind].icon().isNull()
    w.act_insert[kind].trigger()
    f = w.project.result_features[-1]
    e = w.feature_editor
    assert f.kind == kind and w.sidebar.is_open() and e.parameter.feature is f
    assert e.parameter.isVisibleTo(e) and not e.groups["Anzeige"].isVisibleTo(e)
    if kind in ("point", "volume"):                              # Vorschlag liefert gleich Werte
        assert values(e.parameter)
    w.insert_feature("cut")                                      # danach wieder normale Darstellung
    assert e.groups["Anzeige"].isVisibleTo(e) and not e.parameter.isVisibleTo(e)


def test_point_by_coordinates_and_double_click(loaded):
    w = loaded
    f = w.insert_feature("point")
    e = w.feature_editor.parameter
    for box_, x in zip(e.xyz, (250.0, 500.0, 500.0)):
        box_.setValue(x)
    assert f.params["point"] == pytest.approx([0.25, 0.5, 0.5])
    t = next(v for k, v in values(e).items() if k.startswith("Temperatur"))
    assert number(t[0]) == pytest.approx(25.0)
    w.view3d.point_picked.emit((0.75, 0.5, 0.5))
    assert f.params["point"] == pytest.approx([0.75, 0.5, 0.5]) and e.xyz[0].value() == pytest.approx(750.0)
    assert number(next(v for k, v in values(e).items() if k.startswith("Temperatur"))[0]) == pytest.approx(75.0)
    w.sidebar.accept()
    w.view3d.point_picked.emit((0.1, 0.1, 0.1))                  # Seite zu: Doppelklick zeigt nur Werte an
    assert f.params["point"] == pytest.approx([0.75, 0.5, 0.5])


def test_line_takes_start_then_end(loaded, tmp_path):
    w = loaded
    f = w.insert_feature("xy")
    e = w.feature_editor.parameter
    w.view3d.point_picked.emit((0.05, 0.5, 0.5))
    w.view3d.point_picked.emit((0.95, 0.5, 0.5))
    assert f.params["start"] == pytest.approx([0.05, 0.5, 0.5]) and f.params["end"] == pytest.approx([0.95, 0.5, 0.5])
    assert e.result.curve is not None and e.canvas.isVisibleTo(e) and e.big.isEnabled()
    win = e.open_plot()
    assert win.save(tmp_path / "bild.png").stat().st_size > 5000
    win.close()
    assert len(e.export(tmp_path / "linie.csv").read_text(encoding="utf-8-sig").splitlines()) == 401
    e.quantity.setCurrentIndex(e.quantity.findData("U_mag"))
    assert f.params["quantity"] == "U_mag" and "Geschwindigkeit" in e.result.curve["label"]


def test_cancel_removes_and_confirm_keeps(loaded):
    w = loaded
    w.insert_feature("volume")
    w.sidebar.reject()
    assert not any(f.kind == "volume" for f in w.project.result_features)
    w.insert_feature("volume")
    w.sidebar.accept()
    assert [f.name for f in w.project.result_features if f.kind == "volume"] == ["Volumenparameter 1"]
    group = w.tree._group_items["volume"]
    assert group.text(0) == "Volumenparameter" and children(group)[0].text(0) == "Volumenparameter 1"


def test_without_run_there_is_a_hint(window):  # noqa: F811
    window.insert_feature("point")
    e = window.feature_editor.parameter
    assert e.table.rowCount() == 0 and "Lauf" in e.note.text()


def test_areas_of_the_single_fluid(window):  # noqa: F811
    w = window
    w.view3d.data = box()
    f = w.insert_feature("area")
    e = w.feature_editor.parameter
    texts = [e.areas.item(i).text() for i in range(e.areas.count())]
    assert any("Einlass" in t for t in texts) and any("Wand" in t for t in texts)
    e.areas.item(0).setCheckState(Qt.Checked)
    assert f.params["areas"] == [e.areas.item(0).data(Qt.UserRole)]


def test_assembly_tree_and_menu(cht):
    p = cht
    p.insert_feature("volume")
    e = p.feature_editor.parameter
    assert [e.region.itemText(i) for i in range(e.region.count())] == ["Alle Bereiche", "abgas", "stahl"]
    e.region.setCurrentIndex(2)
    assert p.features()[-1].params["region"] == "stahl"
    assert number(next(v for k, v in values(e).items() if k.startswith("Temperatur"))[1]) == pytest.approx(125.0)
    p.sidebar.accept()
    p._refresh_tree()
    group = find(p.tree, "Volumenparameter")
    assert [c.text(0) for c in children(group)] == ["Volumenparameter 1"]
    assert "Volumenparameter einfügen …" in menu_texts(p.build_tree_menu(group))
    assert p.project.result_features[-1]["params"]["region"] == "stahl"            # gespeichert


def test_assembly_area_list(cht):
    p = cht
    f = p.insert_feature("area")
    e = p.feature_editor.parameter
    assert "field" not in f.params
    if p._assembly_surface()[0] is None:
        pytest.skip("Baugruppe ohne Oberfläche")
    assert e.areas.count() > 0


def test_double_click_reaches_the_open_parameter(cht):
    p = cht
    f = p.insert_feature("point")
    p.view3d.point_picked.emit((0.5, 0.5, 0.5))
    assert f.params["point"] == [0.5, 0.5, 0.5]
    p.sidebar.accept()
    p.view3d.point_picked.emit((0.1, 0.5, 0.5))
    assert f.params["point"] == [0.5, 0.5, 0.5]


def test_report_and_animation_entries(cht, monkeypatch):
    p, calls = cht, []
    p.report_requested.connect(lambda: calls.append("report"))
    monkeypatch.setattr(p, "animate_cut", lambda *a: calls.append("cut"))
    monkeypatch.setattr(p, "animate_orbit", lambda *a: calls.append("orbit"))
    p._refresh_tree()
    for text in ("Bericht", "Querschnitt durchfahren", "Rundumsicht"):
        item = find(p.tree, text)
        assert not p._has_properties(item)                                        # Klick verdeckt den Baum nicht
        p._on_tree_double(item)
        QtWidgets.QApplication.processEvents()
    assert calls == ["report", "cut", "orbit"]


def test_rows_for_the_report(cht):
    p = cht
    assert p.parameter_rows() == []
    p.insert_feature("volume")
    rows = p.parameter_rows()
    assert rows[0][0] == "Parameter" and all(len(r) == 5 for r in rows)
    assert any(r[0] == "Volumenparameter 1" and r[1].startswith("Temperatur") for r in rows)


def test_single_report_entry(loaded, monkeypatch):
    w, calls = loaded, []
    monkeypatch.setattr(w, "create_report", lambda *a, **k: calls.append(1))
    item = find(w.tree, "Bericht")
    w._open_item(item)
    assert not w.sidebar.is_open()
    w.tree.itemDoubleClicked.emit(item, 0)
    assert calls == [] and "Lauf" in w.stage_label.text()
    w.act_report.setEnabled(True)
    w.tree.itemDoubleClicked.emit(item, 0)
    assert calls == [1]


def test_markers_in_the_scene():
    import pyvista as pv

    from cfd_studio.postprocessing.features import ResultFeature, render_features
    from cfd_studio.postprocessing.parameters import Area, Context, Region
    from cfd_studio.tests.test_result_parameters import cad_box

    data = box()
    ctx = Context([Region("a", data)], [Area("ein", "ein", 0, (0,))], cad_box())
    feats = [ResultFeature("point", "P", params={"point": [0.5, 0.5, 0.5]}),
             ResultFeature("xy", "L", params={"quantity": "T", "start": [0, 0, 0], "end": [1, 1, 1]}),
             ResultFeature("area", "A", params={"areas": ["ein"]}),
             ResultFeature("volume", "V", params={"region": ""}),
             ResultFeature("point", "Aus", visible=False, params={"point": [0, 0, 0]})]
    p = pv.Plotter(off_screen=True)
    render_features(p, data, feats, context=ctx)
    assert {n for n in p.actors if n.startswith("param_")} == {"param_0", "param_1", "param_2"}
    assert np.allclose(p.actors["param_2"].bounds[:2], 0.0)
    p.close()


def test_position_in_mm_covers_all_regions(loaded):
    """Der Schnitt liegt im gemeinsamen Quader aller Bereiche, die Koordinate muss sich darauf beziehen."""
    loaded.view3d.extra_data = [box(1.0, 1.5)]
    loaded._refresh_feature_fields()
    assert loaded.feature_editor._bounds[:2] == pytest.approx((0.0, 1.5))
    lo, hi = loaded.feature_editor._ranges["T"]
    assert hi > 101                              # Farbbereich ebenfalls über alle Bereiche
