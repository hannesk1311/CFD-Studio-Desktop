"""Randbedingungen an Öffnungen wie „Boundary Condition“ in SolidWorks Flow: Seite mit ✓/✗, Baum,
Pfeile in 3D und die beiden Speicherformen (klassisches Paar Einlass/Auslass oder Öffnungsliste)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import numpy as np
import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from cfd_studio.app.config import AppSettings  # noqa: E402
from cfd_studio.core import cht_project as cp  # noqa: E402
from cfd_studio.geometry.cht_geometry import Opening  # noqa: E402
from cfd_studio.solver.cht_case import ChtOpening, ChtSetup  # noqa: E402
from cfd_studio.tests.test_simulations import _geo  # noqa: E402
from cfd_studio.ui.boundary_page import is_classic_form, opening_arrows  # noqa: E402
from cfd_studio.ui.cht_panel import ChtPanel  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _geo3():
    """Wie ``_geo`` mit einer dritten Öffnung im ersten Strömungsraum."""
    geo = _geo()
    geo.fluids[0].openings.append(Opening("Abgas_aus2", "fluid1__Abgas_aus2", 1e-3, (0, 0, 0)))
    geo.fluids[0].point = (0.05, 0.05, 0.05)
    geo.fluids[1].point = (0.05, 0.05, 0.25)
    return geo


def _box(lo, hi):
    """Sechs Seiten eines Quaders als je zwei Dreiecke: {"x-": …, "x+": …, …}."""
    lo, hi = np.array(lo, float), np.array(hi, float)
    out = {}
    for axis, name in enumerate("xyz"):
        a, b = [i for i in range(3) if i != axis]
        for side, value in (("-", lo[axis]), ("+", hi[axis])):
            corners = []
            for u, v in ((lo[a], lo[b]), (hi[a], lo[b]), (hi[a], hi[b]), (lo[a], hi[b])):
                p = np.zeros(3)
                p[axis], p[a], p[b] = value, u, v
                corners.append(p)
            out[name + side] = [(corners[0], corners[1], corners[2]), (corners[0], corners[2], corners[3])]
    return out


def _write_stl(path):
    one, two = _box((0, 0, 0), (0.1, 0.1, 0.1)), _box((0, 0, 0.2), (0.1, 0.1, 0.3))
    patches = {"fluid1__Abgas_ein": one.pop("x-"), "fluid1__Abgas_aus": one.pop("x+"),
               "fluid1__Abgas_aus2": one.pop("y+"), "fluid1__wand": [t for v in one.values() for t in v],
               "fluid2__Wasser_ein": two.pop("x-"), "fluid2__Wasser_aus": two.pop("x+"),
               "fluid2__wand": [t for v in two.values() for t in v]}
    lines = []
    for name, tris in patches.items():
        lines.append(f"solid {name}")
        for tri in tris:
            lines += ["facet normal 0 0 0", "outer loop",
                      *[f"vertex {p[0]} {p[1]} {p[2]}" for p in tri], "endloop", "endfacet"]
        lines.append(f"endsolid {name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="ascii")


@pytest.fixture
def panel(app, tmp_path):
    p = ChtPanel(AppSettings(view3d="static"), lambda s: None)
    p.project = cp.create(tmp_path, "T")
    p.geo = _geo3()
    _write_stl(p.project.geometry_dir() / p.geo.surface)
    p._load_into_ui()
    p._show_user_features = lambda: True
    p.resize(1366, 768)
    p.show()
    app.processEvents()
    yield p
    p.close()
    p.deleteLater()
    app.processEvents()


def find(tree, start):
    it = QtWidgets.QTreeWidgetItemIterator(tree)
    while it.value():
        if it.value().text(0).startswith(start):
            return it.value()
        it += 1
    raise AssertionError(start)


def texts(tree):
    folder = find(tree, "Randbedingungen")
    return [folder.child(i).text(0) for i in range(folder.childCount())]


def classic(p):
    """Beide Fluide mit Einlass und Auslass wie in bisherigen Projekten."""
    for col, names in enumerate((("Abgas_ein", "Abgas_aus"), ("Wasser_ein", "Wasser_aus"))):
        for row, name in zip((2, 3), names):
            combo = p.fluid_table.cellWidget(row, col)
            combo.setCurrentIndex(combo.findData(name))
    p._refresh_tree()


def state(p) -> dict:
    return p.current_setup().to_dict()


def fluid(p, i=0):
    return p.current_setup().fluids[i]


def open_entry(p, start):
    item = find(p.tree, start)
    p.tree.setCurrentItem(item)
    p._open_item(item)
    return item


def choices(p):
    return {text: fn for text, _symbol, fn in p.boundary_choices()}


def set_data(combo, data):
    i = combo.findData(data)
    assert i >= 0, data
    combo.setCurrentIndex(i)


def combo_data(combo):
    return [combo.itemData(i) for i in range(combo.count())]


def type_texts(page):
    return [page.types.item(i).text() for i in range(page.types.count())]


def third_opening(p):
    """Zweiten Druckauslass an Abgas_aus2 einfügen: ergibt eine Öffnungsliste."""
    choices(p)["Drucköffnung …"]()
    p.boundary_page.choose("fluid1", "Abgas_aus2")
    p.sidebar.ok_btn.click()
    p._refresh_tree()


# ------------------------------------------------------------------ Speicherform
def test_classic_form():
    flow = ChtOpening("a", "mass_flow", 0.1)
    out = ChtOpening("b", "pressure", 101325.0)
    assert is_classic_form([]) and is_classic_form([flow]) and is_classic_form([out])
    assert is_classic_form([out, flow])
    for other in (ChtOpening("a", "velocity", 1.0), ChtOpening("a", "mass_flow", 0.1, direction="out"),
                  ChtOpening("a", "total_pressure", 101325.0), ChtOpening("a", "mass_flow", 0.1, swirl=1.0),
                  ChtOpening("a", "mass_flow", 0.1, length=0.01), ChtOpening("a", "mass_flow", 0.1, profile="r")):
        assert not is_classic_form([other]), other
    assert not is_classic_form([flow, ChtOpening("c", "mass_flow", 0.1)])
    assert not is_classic_form([out, ChtOpening("c", "pressure", 101325.0)])
    assert not is_classic_form([flow, ChtOpening("a", "pressure", 101325.0)])        # dieselbe Öffnung zweimal


def test_tree_names_conditions(panel):
    assert texts(panel.tree)[:4] == ["Einlass abgas: nicht gewählt", "Auslass abgas: nicht gewählt",
                                     "Einlass wasser: nicht gewählt", "Auslass wasser: nicht gewählt"]
    classic(panel)
    got = texts(panel.tree)
    assert got[:4] == ["Massenstrom (Einlass) 1", "Statischer Druck 2", "Volumenstrom (Einlass) 3",
                       "Statischer Druck 4"]                       # wie in Flow: nur der Name, durchgezählt
    tips = [find(panel.tree, name).toolTip(0) for name in got[:4]]
    assert tips[0].startswith("Massenstrom (Einlass) 1: abgas, Abgas_ein – ") and "kg/h" in tips[0] and "°C" in tips[0]
    assert tips[1].startswith("Statischer Druck 2: abgas, Abgas_aus – ") and "bar" in tips[1]
    assert tips[2].startswith("Volumenstrom (Einlass) 3: wasser, Wasser_ein")
    assert tips[3].startswith("Statischer Druck 4: wasser, Wasser_aus")
    item = find(panel.tree, "Massenstrom (Einlass) 1")
    assert item.data(0, panel.ROLE + 1) == "inlet"
    assert find(panel.tree, "Statischer Druck 2").data(0, panel.ROLE + 1) == "outlet"


def test_ok_without_changes_keeps_setup_identical(panel):
    classic(panel)
    before = state(panel)
    assert all("openings" not in f for f in before["fluids"])
    for start in ("Massenstrom (Einlass) 1", "Statischer Druck 2", "Volumenstrom (Einlass) 3", "Statischer Druck 4"):
        open_entry(panel, start)
        assert panel.sidebar.properties_visible()
        assert panel.pages.currentIndex() == panel.page_index["boundary"]
        panel.sidebar.ok_btn.click()
        assert state(panel) == before, start


def test_inlet_temperature_stays_classic(panel):
    classic(panel)
    open_entry(panel, "Massenstrom (Einlass) 1")
    panel.boundary_page.temperature.setValue(250)
    panel.sidebar.ok_btn.click()
    assert fluid(panel).openings is None and fluid(panel).t_inlet == 250


def test_outlet_of_classic_pair_follows_inlet_temperature(panel):
    classic(panel)
    open_entry(panel, "Statischer Druck 2")
    page = panel.boundary_page
    assert not page.temperature.isEnabled() and page.temperature.value() == fluid(panel).t_inlet
    page.value.setValue(1.5)
    assert fluid(panel).p_outlet == pytest.approx(1.5e5) and fluid(panel).openings is None
    page.value.setValue(1.01325)
    assert fluid(panel).p_outlet == pytest.approx(101325.0)            # fünf Nachkommastellen in bar


def test_third_opening_stores_list_and_delete_returns_to_classic(panel):
    classic(panel)
    before = state(panel)
    assert list(choices(panel)) == ["Strömungsöffnung …", "Drucköffnung …", "Wandbedingung …"]
    choices(panel)["Drucköffnung …"]()
    assert state(panel) == before                                # ohne gewählte Öffnung entsteht nichts
    panel.boundary_page.choose("fluid1", "Abgas_aus2")
    f = fluid(panel)
    assert [o.name for o in f.openings] == ["Abgas_ein", "Abgas_aus", "Abgas_aus2"]
    assert f.openings[2].kind == "pressure" and f.openings[2].area == pytest.approx(1e-3)
    assert f.inlet == "Abgas_ein"
    panel.sidebar.ok_btn.click()
    panel._refresh_tree()
    assert panel.boundary_problems() == []
    item = find(panel.tree, "Statischer Druck 3")
    assert "Abgas_aus2" in item.toolTip(0)
    panel.delete_entry(item)
    assert fluid(panel).openings is None and state(panel) == before


def test_cancel_restores_setup(panel):
    classic(panel)
    before = state(panel)
    open_entry(panel, "Massenstrom (Einlass) 1")
    panel.boundary_page.value.setValue(200)
    panel.boundary_page.temperature.setValue(111)
    assert state(panel) != before
    panel.sidebar.cancel_btn.click()
    assert state(panel) == before

    open_entry(panel, "Massenstrom (Einlass) 1")                   # klassisch → Liste, ✗ nimmt beides zurück
    panel.boundary_page.set_kind("velocity")
    assert fluid(panel).openings is not None
    panel.sidebar.cancel_btn.click()
    assert state(panel) == before and not panel.openings

    open_entry(panel, "Massenstrom (Einlass) 1")
    panel.boundary_page.set_kind("velocity")
    panel.sidebar.ok_btn.click()
    listed = state(panel)
    panel._refresh_tree()
    open_entry(panel, "Geschwindigkeit (Einlass) 1")
    panel.boundary_page.value.setValue(33)
    panel.boundary_page.intensity.setValue(12)
    panel.boundary_page.temperature.setValue(55)
    assert state(panel) != listed
    panel.sidebar.cancel_btn.click()
    assert state(panel) == listed

    panel._refresh_tree()
    choices(panel)["Strömungsöffnung …"]()                       # neu eingefügt, ✗ entfernt sie wieder
    panel.boundary_page.choose("fluid1", "Abgas_aus2")
    assert state(panel) != listed
    panel.sidebar.cancel_btn.click()
    assert state(panel) == listed


def show_boundary_page(p):
    """Seite „Randbedingung“ über den Reiter „Eigenschaften“ wieder zeigen, ohne neuen Baumeintrag."""
    p.select_page("boundary")
    p.sidebar.tabs.button(1).click()
    assert p.pages.currentIndex() == p.page_index["boundary"] and p.sidebar.properties_visible()


def test_page_shows_stored_values_after_cancel(panel):
    """✗ verwirft auch die Eingaben auf der Seite: Sie dürfen später nicht zurückgeschrieben werden."""
    classic(panel)
    before = state(panel)
    open_entry(panel, "Massenstrom (Einlass) 1")
    shown = panel.boundary_page.value.value()
    panel.boundary_page.value.setValue(200)
    panel.sidebar.cancel_btn.click()
    assert panel.boundary_page.value.value() == pytest.approx(shown)
    show_boundary_page(panel)
    panel.boundary_page.temperature.setValue(111)
    f = fluid(panel)
    assert f.t_inlet == 111 and f.flow_value == pytest.approx(before["fluids"][0]["flow_value"])
    panel.sidebar.cancel_btn.click()
    assert state(panel) == before

    panel._refresh_tree()
    choices(panel)["Strömungsöffnung …"]()                       # neue Bedingung verworfen
    panel.boundary_page.choose("fluid1", "Abgas_aus2")
    panel.sidebar.cancel_btn.click()
    show_boundary_page(panel)
    panel.boundary_page.temperature.setValue(222)
    panel.boundary_page.intensity.setValue(9)
    assert state(panel) == before


def test_page_follows_refilled_tables(panel):
    classic(panel)
    open_entry(panel, "Massenstrom (Einlass) 1")
    setup = panel.current_setup()
    setup.fluids[0].t_inlet = 180.0
    panel._fill_tables(setup)                                    # z. B. Einheiten oder Datenbank geändert
    assert panel.boundary_page.temperature.value() == 180
    panel.boundary_page.value.setValue(100)
    assert fluid(panel).flow_value == pytest.approx(100 / 3600) and fluid(panel).t_inlet == 180


def test_page_cannot_show_a_pressure_the_table_would_clip(panel):
    classic(panel)
    open_entry(panel, "Statischer Druck 2")
    page = panel.boundary_page
    page.value.setValue(101325)                                  # in Pa gedacht
    assert page.value.value() * 1e5 == pytest.approx(fluid(panel).p_outlet)
    page.value.setValue(0.01)
    assert page.value.value() * 1e5 == pytest.approx(fluid(panel).p_outlet)


def test_save_and_reload_list(panel):
    classic(panel)
    open_entry(panel, "Massenstrom (Einlass) 1")
    page = panel.boundary_page
    page.profile.setText("2*(1-(r/R)**2)")
    page.profile.editingFinished.emit()
    page.swirl.setValue(5)
    panel.sidebar.ok_btn.click()
    saved = state(panel)
    op = saved["fluids"][0]["openings"][0]
    assert op["profile"] == "2*(1-(r/R)**2)" and op["swirl"] == 5
    panel._fill_tables(ChtSetup.from_dict(saved))
    assert state(panel) == saved


def test_loading_a_classic_list_uses_classic_fields(panel):
    classic(panel)
    before = state(panel)
    setup = panel.current_setup()
    for f in setup.fluids:
        f.openings = f.conditions()
    panel._fill_tables(setup)
    assert not panel.openings and state(panel) == before


# ------------------------------------------------------------------ Seite
def test_kinds_and_fields(panel):
    classic(panel)
    open_entry(panel, "Massenstrom (Einlass) 1")
    page = panel.boundary_page
    assert page.value.value() == pytest.approx(fluid(panel).flow_value * 3600)        # kg/h wie in der Tabelle
    assert type_texts(page)[:5] == ["Massenstrom (Einlass)", "Volumenstrom (Einlass)", "Geschwindigkeit (Einlass)",
                                    "Machzahl (Einlass)", "Massenstrom (Auslass)"]
    page.set_kind("mach")
    page.value.setValue(0.2)
    op = fluid(panel).openings[0]
    assert (op.kind, op.value, op.direction) == ("mach", pytest.approx(0.2), "in")
    page.set_kind(page.kind(), "out")
    assert fluid(panel).openings[0].direction == "out"
    assert not page.temperature.isEnabled() and page.profile_group.isHidden()
    page.set_kind(page.kind(), "in")
    assert page.temperature.isEnabled() and not page.profile_group.isHidden()
    assert page.auto_length.isChecked() and not page.length.isEnabled()
    page.auto_length.setChecked(False)
    page.length.setValue(5)
    page.intensity.setValue(10)
    op = fluid(panel).openings[0]
    assert op.length == pytest.approx(0.005) and op.intensity == pytest.approx(0.10)

    page.type_buttons["pressure"].click()
    assert type_texts(page) == ["Umgebungsdruck", "Statischer Druck", "Totaldruck", "Lüfter (Einlass)",
                                "Lüfter (Auslass)"]
    page.set_kind("total_pressure")
    page.value.setValue(1.2)
    op = fluid(panel).openings[0]
    assert (op.kind, op.value) == ("total_pressure", pytest.approx(1.2e5))
    assert op.profile == "" and op.swirl == 0 and page.profile_group.isHidden()
    panel.sidebar.ok_btn.click()

    panel._refresh_tree()
    open_entry(panel, "Volumenstrom (Einlass) 3")                  # Flüssigkeit: keine Machzahl
    assert not any(t.startswith("Machzahl") for t in type_texts(page))


def test_quantity_switches_in_the_parameters(panel):
    """Größe in den Strömungsparametern umschalten: gleicher Durchfluss, Typliste und Speicher ziehen mit."""
    classic(panel)
    open_entry(panel, "Massenstrom (Einlass) 1")
    page = panel.boundary_page
    f = fluid(panel)
    mass, area = f.flow_value, panel._geo_opening("fluid1", "Abgas_ein").area
    rho = page._flow.density(f.t_inlet)
    assert 0.3 < rho < 1.5 and combo_data(page.quantity) == ["mass_flow", "volume_flow", "velocity", "mach"]
    assert not page.quantity.isHidden() and page.value_label.isHidden()

    set_data(page.quantity, "volume_flow")
    assert page.types.currentItem().text() == "Volumenstrom (Einlass)"
    f = fluid(panel)
    assert f.flow_kind == "volume_flow" and f.flow_value == pytest.approx(mass / rho)
    set_data(page.quantity, "velocity")
    assert fluid(panel).openings[0].value == pytest.approx(mass / rho / area)
    set_data(page.quantity, "mach")
    assert 0 < fluid(panel).openings[0].value < mass / rho / area
    page.set_kind("mass_flow")                                     # Typliste: rechnet genauso um
    assert page.quantity.currentData() == "mass_flow"
    assert fluid(panel).flow_value == mass and fluid(panel).openings is None      # genau der alte Wert

    page.set_kind("mass_flow", "out")                              # Auslass bleibt Auslass
    set_data(page.quantity, "volume_flow")
    assert page.types.currentItem().text() == "Volumenstrom (Auslass)"
    page.type_buttons["pressure"].click()
    assert page.quantity.isHidden() and page.value_label.text() == "Druck P"
    panel.sidebar.cancel_btn.click()

    panel._refresh_tree()
    open_entry(panel, "Volumenstrom (Einlass) 3")                  # Flüssigkeit: Dichte des Mediums, keine Machzahl
    assert "mach" not in combo_data(page.quantity)
    volume = fluid(panel, 1).flow_value
    set_data(page.quantity, "mass_flow")
    assert fluid(panel, 1).flow_value == pytest.approx(volume * fluid(panel, 1).density)


def test_new_flow_opening_without_a_face_switches_too(panel):
    choices(panel)["Strömungsöffnung …"]()
    page = panel.boundary_page
    before = state(panel)
    set_data(page.quantity, "velocity")                            # ohne Fläche: Vorschlagswert
    assert page.value.value() > 0 and state(panel) == before
    panel.sidebar.cancel_btn.click()


def test_wall_type_removes_the_condition(panel):
    classic(panel)
    open_entry(panel, "Statischer Druck 2")
    panel.boundary_page.type_buttons["wall"].click()
    assert fluid(panel).outlet == "" and fluid(panel).openings is None
    panel.sidebar.ok_btn.click()
    panel._refresh_tree()
    assert "Auslass abgas: nicht gewählt" in texts(panel.tree)


def test_choosing_an_opening_moves_or_switches(panel):
    classic(panel)
    open_entry(panel, "Massenstrom (Einlass) 1")
    page = panel.boundary_page
    page.choose("fluid1", "Abgas_aus2")                          # freie Öffnung: Bedingung wandert dorthin
    assert fluid(panel).inlet == "Abgas_aus2" and fluid(panel).openings is None
    page.choose("fluid1", "Abgas_aus")                           # belegt: deren Bedingung bearbeiten
    assert page.ptype() == "pressure" and fluid(panel).inlet == "Abgas_aus2"


def test_missing_entry_and_selected_face(panel):
    before = state(panel)
    item = open_entry(panel, "Einlass abgas")
    assert "nicht gewählt" in item.text(0)
    page = panel.boundary_page
    assert page.opening.currentData() is None and page.ptype() == "flow" and state(panel) == before
    page.choose("fluid1", "Abgas_ein")
    assert fluid(panel).inlet == "Abgas_ein"
    panel.sidebar.ok_btn.click()

    before = state(panel)
    panel._selection = ("patch", "fluid2__Wasser_ein")           # in 3D gewählte Fläche
    choices(panel)["Strömungsöffnung …"]()
    assert fluid(panel, 1).inlet == "Wasser_ein"
    panel.sidebar.cancel_btn.click()
    assert state(panel) == before


def test_header_names_the_condition_and_follows_the_kind(panel):
    classic(panel)
    open_entry(panel, "Massenstrom (Einlass) 1")
    assert panel.sidebar.title.text() == "Massenstrom (Einlass) 1"
    panel.boundary_page.set_kind("velocity")
    assert panel.sidebar.title.text() == "Geschwindigkeit (Einlass) 1"


def test_face_pick_in_3d(panel):
    classic(panel)
    panel._show_geometry()
    names = panel._asm_cache[2]
    choices(panel)["Drucköffnung …"]()
    panel._on_face_picked(names.index("fluid1__wand"))           # Wandfläche: Seite bleibt
    assert panel.pages.currentIndex() == panel.page_index["boundary"] and fluid(panel).openings is None
    panel._on_face_picked(names.index("fluid1__Abgas_aus2"))
    assert [o.name for o in fluid(panel).openings][-1] == "Abgas_aus2"
    assert panel._selection == ("patch", "fluid1__Abgas_aus2")
    panel.sidebar.ok_btn.click()
    panel._refresh_tree()

    combo = panel.fluid_table.cellWidget(2, 1)                   # in der Tabelle geändert, Baum noch alt
    combo.setCurrentIndex(0)
    panel._refresh_tree()
    combo.setCurrentIndex(combo.findData("Wasser_ein"))
    panel._on_face_picked(names.index("fluid2__Wasser_ein"))
    assert panel.tree.currentItem().text(0).startswith("Volumenstrom (Einlass)")
    panel._on_face_picked(names.index("fluid1__Abgas_ein"))      # ohne offene Seite: Eintrag im Baum
    cur = panel.tree.currentItem()
    assert cur.text(0).startswith("Massenstrom (Einlass) 1") and cur.data(0, panel.ROLE + 1) == "inlet"


def test_context_menu(panel):
    classic(panel)
    menu = panel.build_tree_menu(find(panel.tree, "Massenstrom (Einlass) 1"))
    got = [a.text() for a in menu.actions() if not a.isSeparator()]
    assert got[:4] == ["Definition bearbeiten …", "Duplizieren", "Löschen", "Randbedingung einfügen"]
    assert "Umbenennen …" not in got
    before = state(panel)
    panel.duplicate_entry(find(panel.tree, "Massenstrom (Einlass) 1"))
    assert panel.sidebar.properties_visible() and state(panel) == before
    panel.boundary_page.choose("fluid1", "Abgas_aus2")
    f = fluid(panel)
    assert [o.kind for o in f.openings] == ["mass_flow", "pressure", "mass_flow"]
    assert f.openings[2].value == f.openings[0].value and f.openings[2].temperature == f.openings[0].temperature
    panel.sidebar.cancel_btn.click()
    assert state(panel) == before
    for folder in ("Randbedingungen",):
        menu = panel.build_tree_menu(find(panel.tree, folder))
        assert "Randbedingung einfügen" in [a.text() for a in menu.actions()]


def test_patch_actions(panel):
    classic(panel)
    got = [t for t, _f in panel.patch_actions("fluid1__Abgas_aus")]
    assert "Als Einlass von „abgas“ setzen" in got and "Randbedingung an dieser Öffnung …" in got
    third_opening(panel)
    acts = dict(panel.patch_actions("fluid1__Abgas_aus"))
    assert not any(t.startswith("Als ") for t in acts)
    acts["Randbedingung an dieser Öffnung …"]()
    assert panel.sidebar.properties_visible() and panel.boundary_page.opening.currentData() is not None
    assert panel.boundary_page.ptype() == "pressure"


# ------------------------------------------------------------------ Fluidtabelle, Studien
def test_fluid_table_writes_through_to_the_list(panel):
    classic(panel)
    third_opening(panel)
    t = panel.fluid_table
    assert not any(t.cellWidget(r, 0).isEnabled() for r in (2, 3, 4))
    assert all(t.cellWidget(r, 0).isEnabled() for r in (5, 6, 13))
    assert all(t.cellWidget(r, 1).isEnabled() for r in (2, 3, 4, 5, 6, 13))
    before = [o.value for o in fluid(panel).openings[1:]]
    t.cellWidget(13, 0).setValue(2.0)                             # alle Drücke gemeinsam verschieben
    after = [o.value for o in fluid(panel).openings[1:]]
    assert after[0] == pytest.approx(2e5) and after[1] - after[0] == pytest.approx(before[1] - before[0])
    t.cellWidget(6, 0).setValue(123)
    assert fluid(panel).openings[0].temperature == 123
    t.cellWidget(5, 0).setValue(90)
    assert fluid(panel).openings[0].value == pytest.approx(90 / 3600)

    panel._refresh_tree()
    open_entry(panel, "Massenstrom (Einlass) 1")
    panel.boundary_page.set_kind("velocity")
    panel.sidebar.ok_btn.click()
    assert not t.cellWidget(5, 0).isEnabled()                     # Wert ist hier nur eine Schätzung


def _pressure_driven(panel):
    classic(panel)
    open_entry(panel, "Massenstrom (Einlass) 1")
    page = panel.boundary_page
    page.type_buttons["pressure"].click()
    page.set_kind("total_pressure")
    page.value.setValue(1.02)
    panel.sidebar.ok_btn.click()
    assert not fluid(panel).has_flow_opening()
    assert not panel.fluid_table.cellWidget(5, 0).isEnabled()


def test_studies_refuse_flow_on_pressure_driven_fluid(panel, monkeypatch):
    from cfd_studio.core.cht_cases import Objective
    from cfd_studio.core.cht_study import ChtStudy
    from cfd_studio.ui import cht_panel

    _pressure_driven(panel)
    warnings = []
    monkeypatch.setattr(cht_panel.QMessageBox, "warning", lambda *a, **k: warnings.append(a[2]))
    monkeypatch.setattr(panel, "_mesh_signature", lambda setup: panel.project.mesh_signature)
    monkeypatch.setattr(panel, "_runner", lambda: pytest.fail("darf nicht starten"))
    panel.project.mesh_dir().mkdir(parents=True, exist_ok=True)
    assert panel.start_study(ChtStudy("abgas", "flow_value", [10, 20])) is False
    objective = Objective()
    key = "fluid:abgas:flow_value"
    assert panel.start_case_study({"mode": "cases", "cases": [{key: 0.1}], "objective": objective}) is False
    assert panel.start_case_study({"mode": "opt", "key": key, "lo": 0.01, "hi": 0.1, "objective": objective,
                                   "cases": [], "n_eval": 4}) is False
    assert len(warnings) == 3 and all("Drücken" in w for w in warnings)


# ------------------------------------------------------------------ 3D
def test_opening_arrows_point_in_and_out():
    from cfd_studio.postprocessing.assembly_view import assembly_surface

    box = _box((0, 0, 0), (1, 1, 1))
    surf, names = assembly_surface({"f__ein": np.array(box["x-"]), "f__aus": np.array(box["x+"])})
    red, blue = "#ff0000", "#0000ff"
    arrows = opening_arrows(surf, names, [("f__ein", True, blue, (0.5, 0.5, 0.5)),
                                          ("f__aus", False, red, (0.5, 0.5, 0.5)),
                                          ("f__fehlt", False, red, (0.5, 0.5, 0.5))])
    assert [a["color"] for a in arrows] == [blue, red]
    ein, aus = arrows[0]["mesh"], arrows[1]["mesh"]
    assert ein.bounds[1] <= 0 + 1e-6 and ein.bounds[0] < -0.01       # außen vor dem Einlass
    assert aus.bounds[0] >= 1 - 1e-6 and aus.bounds[1] > 1.01
    # Spitze (breiteste Stelle) beim Einlass am Modell, beim Auslass außen
    for mesh, tip_high in ((ein, True), (aus, True)):
        pts = np.asarray(mesh.points)
        radius = np.hypot(pts[:, 1] - 0.5, pts[:, 2] - 0.5)
        wide = pts[radius > 0.8 * radius.max(), 0].mean()
        assert bool(wide > pts[:, 0].mean()) is tip_high


def test_arrows_and_flags_for_all_openings(panel):
    classic(panel)
    panel._show_geometry()
    assert len(panel.view3d.overlays) == 4
    third_opening(panel)
    panel._selection = None                                          # sonst gelb markiert
    panel._show_geometry()
    assert len(panel.view3d.overlays) == 5
    names = panel._asm_cache[2]
    flags = panel._callouts_of(names, panel.current_setup())
    text = flags[names.index("fluid1__Abgas_aus2")][0]
    assert text.startswith("Statischer Druck 3 abgas") and "bar" in text
    surf = panel.view3d.surface
    rgb = surf.cell_data["rgb"][surf.cell_data["face"] == names.index("fluid1__Abgas_aus2")]
    assert (rgb == (209, 54, 31)).all()                              # rot wie ein Auslass


# ------------------------------------------------------------------ Lüfter und Lochplatte
def test_curve_text_round_trip():
    from cfd_studio.ui.boundary_page import curve_text, parse_curve

    curve = [[0.0, 400.0], [0.01, 0.0]]
    assert np.allclose(parse_curve(curve_text(curve)), curve)
    assert parse_curve("0; 400\n\n36,0   0") == [[0.0, 400.0], [0.01, 0.0]]
    assert parse_curve("0 400\nabc") == []
    assert not is_classic_form([ChtOpening("a", "mass_flow", 0.1), ChtOpening("b", zeta=3.0)])


def test_fan_and_plate_are_entered_and_kept(panel):
    classic(panel)
    open_entry(panel, "Statischer Druck 2")
    page = panel.boundary_page
    page.zeta.setValue(4.0)
    assert fluid(panel).openings[1].zeta == 4.0
    page.set_kind("fan")
    page.set_kind(page.kind(), "out")
    cond = fluid(panel).openings[1]
    assert cond.kind == "fan" and cond.direction == "out" and cond.zeta == 0.0
    assert cond.value == pytest.approx(fluid(panel).p_outlet) and len(cond.curve) >= 2
    page.curve.setPlainText("0 200\n360 0")
    page._emit()
    assert np.allclose(fluid(panel).openings[1].curve, [[0.0, 200.0], [0.1, 0.0]])
    page.temperature.setValue(35.0)                       # anderes Feld ändern: Kennlinie bleibt
    assert np.allclose(fluid(panel).openings[1].curve, [[0.0, 200.0], [0.1, 0.0]])
    panel.sidebar.ok_btn.click()
    panel._refresh_tree()
    assert "Lüfter 2" in " ".join(texts(panel.tree))        # durchgezählt wie in Flow


def test_goals_of_an_opening_are_ticked_on_the_page(panel):
    classic(panel)
    open_entry(panel, "Statischer Druck 2")
    page = panel.boundary_page
    before = list(panel.goals)
    page.goal_boxes["p_total_in"].setChecked(True)
    goal = next(g for g in panel.goals if g.opening)
    assert (goal.quantity, goal.opening, goal.fluid) == ("p_total_in", "Abgas_aus", fluid(panel).name)
    assert goal.convergence and page.conv_boxes["p_total_in"].isChecked()
    assert goal.name == "SG Statischer Druck 2 Totaldruck Mittelw."              # Name wie in Flow
    page.conv_boxes["p_total_in"].setChecked(False)
    assert not next(g for g in panel.goals if g.opening).convergence
    assert not page.conv_boxes["t_out"].isEnabled()                  # nur Endwert, kein Verlauf für Konvergenz
    page.goal_boxes["p_total_in"].setChecked(False)
    assert panel.goals == before
    page.goal_boxes["flow_out"].setChecked(True)
    panel.sidebar.cancel_btn.click()
    assert panel.goals == before


def test_flow_volume_is_listed_as_component(panel):
    """Rohrbogen-Beispiel: Der Körper ist das Fluid; er steht trotzdem als Bauteil im Baum und lässt sich zeigen."""
    p = panel
    p.project.step_file = "bogen.step"
    p.geo.bodies, p.geo.flow_volume = [], True
    p._refresh_tree()
    part = find(p.tree, "bogen (Strömungsvolumen)")
    assert part.parent().text(0).startswith("Baugruppe: bogen.step")
    assert find(p.tree, "Festkörpermaterial").child(0).text(0).startswith("keine Festkörper")
    p.tree.setCurrentItem(part)
    assert p._selection == ("bodies", tuple(f.key for f in p.geo.fluids))
