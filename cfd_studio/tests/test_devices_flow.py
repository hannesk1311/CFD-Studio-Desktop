"""Eigenschaftenseiten im Flow-Stil: poröses Medium, Innenlüfter, feste Temperatur und Fluidteilraum."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from cfd_studio.app.config import AppSettings  # noqa: E402
from cfd_studio.core import cht_project as cp  # noqa: E402
from cfd_studio.tests.test_property_manager import window  # noqa: E402, F401
from cfd_studio.tests.test_simulations import _geo  # noqa: E402
from cfd_studio.ui.cht_panel import ChtPanel  # noqa: E402
from cfd_studio.ui.devices_flow import parse_velocity_curve, velocity_curve_text  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _porous_geo():
    geo = _geo()
    geo.porous = [{"name": "Lochblech", "bounds": (0.0, 0.0, 0.05, 0.1, 0.1, 0.052)}]
    geo.fluids[0].bounds = (0.0, 0.0, 0.0, 0.4, 0.1, 0.2)
    return geo


@pytest.fixture
def panel(app, tmp_path):
    p = ChtPanel(AppSettings(view3d="static"), lambda s: None)
    p.project = cp.create(tmp_path, "T")
    p.geo = _porous_geo()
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


def children(tree, start):
    folder = find(tree, start)
    return [folder.child(i).text(0) for i in range(folder.childCount())]


def test_velocity_curve_is_not_converted():
    assert parse_velocity_curve("0,5  10\n1; 30\n") == [[0.5, 10.0], [1.0, 30.0]]
    assert parse_velocity_curve("0.5 x") == [] and parse_velocity_curve("") == []
    assert parse_velocity_curve(velocity_curve_text([[0.5, 10.0]])) == [[0.5, 10.0]]


# ------------------------------------------------------------ poröses Medium
def test_porous_medium_curve_coefficients_and_direction(panel):
    panel.insert_porous()
    page = panel.porous_page
    assert panel.sidebar.is_open() and page.part.currentData() == "Lochblech"
    assert panel.current_setup().porous_media == {}           # nur ansehen ändert nichts
    page.kind.setCurrentIndex(page.kind.findData("curve"))
    page.curve.setPlainText("1 20\n2 60")
    page.direction.setCurrentIndex(page.direction.findData("z"))
    assert panel.current_setup().porous_media == {"Lochblech": {"curve": [[1, 20], [2, 60]], "direction": "z"}}
    page.kind.setCurrentIndex(page.kind.findData("coefficients"))
    page.d.setValue(2e7)
    page.f.setValue(30)
    assert panel.current_setup().porous_media == {"Lochblech": {"d": 2e7, "f": 30.0, "direction": "z"}}
    panel._refresh_tree()
    assert "Lochblech" in children(panel.tree, "Poröse Medien")[0]
    page.kind.setCurrentIndex(page.kind.findData("ratio"))
    page.direction.setCurrentIndex(page.direction.findData(""))
    page.ratio.setValue(55)
    s = panel.current_setup()
    assert s.porous_media == {} and s.porous == {"Lochblech": pytest.approx(0.55)}


def test_porous_cancel_restores(panel):
    before = panel.current_setup().to_dict()
    panel.insert_porous()
    page = panel.porous_page
    page.ratio.setValue(70)
    page.kind.setCurrentIndex(page.kind.findData("curve"))
    page.curve.setPlainText("1 20")
    assert panel.current_setup().to_dict() != before
    panel.sidebar.reject()
    assert panel.current_setup().to_dict() == before


def test_porous_page_without_porous_parts_explains(panel):
    panel.geo.porous = []
    panel._fill_tables(panel.current_setup())
    panel.insert_porous()
    assert not panel.porous_page.part.count()
    assert "Poröse Teile" in panel.porous_page.hint.text()


# ------------------------------------------------------------ Innenlüfter
def test_insert_fan_edit_and_tree(panel):
    panel.insert_fan()
    fans = panel.current_setup().internal_fans
    assert len(fans) == 1 and fans[0]["fluid"] == panel.current_setup().fluids[0].name
    assert fans[0]["position"] == pytest.approx(0.2) and fans[0]["direction"] == 1     # Mitte des Raums
    assert "bounds" not in fans[0] and "thickness" not in fans[0]
    page = panel.fan_page
    page.axis.setCurrentIndex(page.axis.findData("z"))
    page.position.setValue(0.05)
    page.direction.setCurrentIndex(page.direction.findData(-1))
    page.curve.setPlainText("0 100\n3600 0")
    page.thickness.setValue(5)
    page.limit.setChecked(True)
    for spin, value in zip(page.section, (0.01, 0.09, 0.02, 0.08)):
        spin.setValue(value)
    fan = panel.current_setup().internal_fans[0]
    assert fan["axis"] == "z" and fan["position"] == 0.05 and fan["direction"] == -1
    assert fan["curve"] == [[0.0, 100.0], [1.0, 0.0]]                    # m³/h → m³/s
    assert fan["thickness"] == pytest.approx(0.005)
    b = fan["bounds"]
    assert (b[0], b[3], b[1], b[4]) == (0.01, 0.09, 0.02, 0.08)
    panel._refresh_tree()
    entry = children(panel.tree, "Innenlüfter")[0]
    assert "0.05" in entry and "Z" in entry


def test_fan_follows_renamed_fluid_and_can_be_deleted(panel):
    panel.insert_fan()
    panel.sidebar.accept()
    panel.fluid_table.item(0, 0).setText("rauchgas")
    assert panel.current_setup().internal_fans[0]["fluid"] == "rauchgas"
    panel._refresh_tree()
    item = find(panel.tree, "Innenlüfter").child(0)
    panel.duplicate_entry(item)
    assert len(panel.current_setup().internal_fans) == 2
    panel.sidebar.reject()
    assert len(panel.current_setup().internal_fans) == 1
    panel._refresh_tree()
    panel.delete_entry(find(panel.tree, "Innenlüfter").child(0))
    assert panel.current_setup().internal_fans == []


def test_fan_cancel_removes_the_new_one(panel):
    panel.insert_fan()
    panel.sidebar.reject()
    assert panel.current_setup().internal_fans == []


def test_clicking_another_fan_shows_it(panel):
    panel.insert_fan()
    panel.fan_page.position.setValue(0.1)
    panel.sidebar.accept()
    panel.insert_fan()
    panel.fan_page.position.setValue(0.3)
    panel.sidebar.accept()
    panel._refresh_tree()
    for i, x in ((0, 0.1), (1, 0.3), (0, 0.1)):
        item = find(panel.tree, "Innenlüfter").child(i)
        panel.tree.setCurrentItem(item)
        panel._open_item(item)
        assert panel.fan_page.position.value() == pytest.approx(x)
        panel.sidebar.accept()


def test_own_solver_is_named_on_the_fan_page(panel):
    panel.solver.setCurrentIndex(panel.solver.findData("own"))
    panel.insert_fan()
    assert "OpenFOAM" in panel.fan_page.messages.text()


# ------------------------------------------------------------ feste Temperatur
def test_fixed_temperature_gives_the_body_its_own_region(panel):
    for r in range(panel.solid_table.rowCount()):
        combo = panel.solid_table.cellWidget(r, 2)
        combo.setCurrentIndex(combo.findData("steel"))
    assert len(panel.current_setup().solids) == 1
    panel.insert_fixed_temperature()
    page = panel.fixed_page
    page.body.setCurrentIndex(page.body.findData("body2"))
    page.temperature.setValue(150)
    s = panel.current_setup()
    assert s.fixed_temperatures == {"body2": 150.0}
    assert len(s.solids) == 2
    region = s.zone_of("body2")
    assert s.fixed_temperature(region) == 150.0 and s.fixed_temperature(s.zone_of("body1")) is None
    panel._refresh_tree()
    assert "150" in children(panel.tree, "Feste Temperaturen")[0]
    panel.sidebar.reject()
    assert panel.current_setup().fixed_temperatures == {}


# ------------------------------------------------------------ Fluidteilraum
def _open_region(panel, i):
    panel._refresh_tree()
    item = find(panel.tree, "Fluidteilräume").child(i)
    panel.tree.setCurrentItem(item)
    panel._open_item(item)


def test_initial_values_per_subdomain(panel):
    before = panel.current_setup().to_dict()
    _open_region(panel, 0)
    page = panel.subdomain
    assert page.isVisible()
    assert panel.current_setup().to_dict() == before                   # nur ansehen ändert nichts
    page.own_velocity.setChecked(True)
    page.velocity[0].setValue(1.5)
    page.own_temperature.setChecked(True)
    page.temperature.setValue(90)
    f0, f1 = panel.current_setup().fluids
    assert f0.u_start == [1.5, 0.0, 0.0] and f0.t_start == 90.0
    assert f1.u_start is None and f1.t_start is None
    panel.sidebar.accept()
    _open_region(panel, 1)
    assert not page.own_velocity.isChecked() and page.velocity[0].value() == 0
    panel.sidebar.accept()
    _open_region(panel, 0)
    assert page.velocity[0].value() == 1.5 and page.temperature.value() == 90
    panel._refresh_tree()
    assert "90" in find(panel.tree, "Fluidteilräume").child(0).toolTip(0)     # Baum wie in Flow: nur der Name


def test_subdomain_cancel_and_medium(panel):
    before = panel.current_setup().to_dict()
    _open_region(panel, 0)
    page = panel.subdomain
    page.own_temperature.setChecked(True)
    page.temperature.setValue(70)
    page.fluid_kind.setCurrentIndex(page.fluid_kind.findData("liquid"))
    assert panel.current_setup().fluids[0].kind == "liquid"
    panel.sidebar.reject()
    assert panel.current_setup().to_dict() == before


def test_own_solver_warns_about_initial_temperature(panel):
    panel.solver.setCurrentIndex(panel.solver.findData("own"))
    _open_region(panel, 0)
    assert "Anfangstemperatur" in panel.subdomain.note.text()


def test_values_survive_save_and_reload(panel):
    _open_region(panel, 0)
    panel.subdomain.own_temperature.setChecked(True)
    panel.subdomain.temperature.setValue(66)
    panel.sidebar.accept()
    panel.insert_fan()
    panel.sidebar.accept()
    setup = panel.current_setup()
    panel._fill_tables(setup)
    assert panel.current_setup().to_dict() == setup.to_dict()


def test_insert_subdomain_opens_the_first_region(panel):
    panel._refresh_tree()
    next(fn for text, _s, fn in panel.device_choices() if text.startswith("Fluidteilraum"))()
    assert panel.sidebar.is_open() and panel.subdomain.isVisible() and panel.subdomain.name.text() == "abgas"


def test_region_view_has_each_field_once(panel):
    """Art und Stoff nur in den Gruppen; die Ordneransicht zeigt die ganze Tabelle. Der Name läuft mit."""
    panel._refresh_tree()
    panel.insert_subdomain()
    t = panel.fluid_table
    assert t.isRowHidden(1) and t.isRowHidden(7) and not t.isRowHidden(0)
    panel.subdomain.fluid_kind.setCurrentIndex(panel.subdomain.fluid_kind.findData("liquid"))
    assert panel.current_setup().fluids[0].kind == "liquid" and panel.subdomain.fluid_kind.currentData() == "liquid"
    assert panel.subdomain.medium.itemText(0).startswith("Wasser")
    t.item(0, 0).setText("rauchgas")
    assert panel.subdomain.name.text() == "rauchgas"
    panel.sidebar.cancel_btn.click()
    panel.open_input("fluids", "regions")
    assert not t.isRowHidden(1) and not t.isRowHidden(7) and not panel.subdomain.isVisible()


def test_insert_menu_of_the_main_window(app, window, tmp_path):  # noqa: F811
    from cfd_studio.core import project_manager as pm

    project = pm.create_project(tmp_path / "bg", "Baugruppe")
    project.analysis = "assembly"
    pm.save_project(project)
    window._load_project_into_ui(project)
    window.cht.geo = _porous_geo()
    window.cht._load_into_ui()
    window._update_actions()
    assert window.m_devices.menuAction().isVisible() and window.m_devices.isEnabled()
    window._fill_devices_menu()
    assert [a.text() for a in window.m_devices.actions()] == ["Poröses Medium …", "Innenlüfter …",
                                                              "Feste Temperatur …"]


def test_tree_menu_offers_insert_commands(panel):
    panel._refresh_tree()
    menu = panel.build_tree_menu(find(panel.tree, "Dateneingabe"))
    texts = [a.text() for a in menu.actions()]
    for m in [a.menu() for a in menu.actions() if a.menu() is not None]:
        texts += [a.text() for a in m.actions()]
    for word in ("Poröses Medium", "Innenlüfter", "Feste Temperatur", "Fluidteilraum"):
        assert any(word in t for t in texts), word
