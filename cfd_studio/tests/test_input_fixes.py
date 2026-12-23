"""Eingaben, die früher still verloren gingen oder falsch gerechnet wurden (Funktionsdurchlauf Dezember 2026)."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QDialog

from cfd_studio.core import material_db as mdb
from cfd_studio.solver import cht_case as cc
from cfd_studio.solver.zones import fan_zone
from cfd_studio.tests.test_boundary_page import app  # noqa: F401
from cfd_studio.tests.test_wall_page import panel, parts  # noqa: F401


def test_internal_fan_takes_its_upstream_faces_in_both_directions():
    """Rückwärts lag der Auswahlquader unter der Scheibe: falsche Flächen, OpenFOAM brach ab."""
    fan = dict(name="L", axis="z", position=0.5, curve=[[0.0, 10.0], [1.0, 0.0]], thickness=0.1)
    for sign, face in ((1, 0.45), (-1, 0.55)):
        actions, _ = fan_zone(dict(fan, direction=sign), 0.001)
        up = next(x for x in actions.splitlines() if "L_up; type cellSet" in x).split("box ")[1]
        lo, hi = [float(part.strip(" ();}").split()[2]) for part in up.split(") (")]
        assert abs((hi if sign > 0 else lo) - face) < 1e-9          # Kante an der stromauf liegenden Seite
        assert (lo < face - 1) if sign > 0 else (hi > face + 1)     # und reicht weit stromauf


def test_a_new_material_never_reuses_the_key_of_a_deleted_one():
    first = mdb.new_key("neuer Werkstoff", {})
    assert first != mdb.new_key("neuer Werkstoff", {}) and first.startswith(mdb.USER_PREFIX)


def test_exhaust_gas_from_the_list_keeps_its_composition(panel):
    med, fuel = panel.fluid_table.cellWidget(7, 0), panel.fluid_table.cellWidget(10, 0)
    panel.fluid_table.cellWidget(1, 0).setCurrentIndex(panel.fluid_table.cellWidget(1, 0).findData("gas"))
    med.setCurrentIndex(med.findData("abgas_erdgas_150"))
    f = panel.current_setup().fluids[0]
    assert (f.fuel, f.air_ratio) == ("natural_gas", 1.5) and fuel.currentData() == "natural_gas"
    med.setCurrentIndex(0)                                          # zurück auf Luft: Vorgabe verschwindet
    assert panel.current_setup().fluids[0].fuel == ""


def test_not_computed_survives_saving(panel):
    combo = panel.solid_table.cellWidget(0, 2)
    combo.setCurrentIndex(combo.findData(""))
    setup = panel.current_setup()
    assert setup.excluded_bodies == ["body1"]
    panel._fill_tables(cc.ChtSetup.from_dict(setup.to_dict()))
    assert panel.solid_table.cellWidget(0, 2).currentData() == ""


def test_renaming_a_fluid_takes_goals_and_walls_along(panel):
    old = panel._goal_fluids()[0]
    goal = panel.add_goal("dp_total", old)
    panel.walls.append(cc.ChtWallCondition("W", [f"fluid:{old}"]))
    panel.fluid_table.item(0, 0).setText("Heißes Gas")
    assert goal.fluid == "heißesgas" and panel.walls[-1].targets == ["fluid:heißesgas"]
    assert goal.name in [g.name for g in panel.current_setup().goals]


def test_goal_names_stay_unique(panel):
    a, b = panel.add_goal("dp_total"), panel.add_goal("t_out")
    panel.goal_table.item(len(panel.goals) - 1, 0).setText(a.name)
    assert b.name != a.name and b.name.startswith(a.name)


def test_fixed_temperature_behind_a_contact_resistance_keeps_the_resistance():
    ideal = cc.ChtWallCondition("W", [], kind="temperature", temperature=50.0)
    behind = cc.ChtWallCondition("W", [], kind="temperature", temperature=50.0, contact_resistance=0.02)
    assert "fixedValue" in cc.external_wall_bc(ideal, 300.0, "solidThermo", 27.0)
    text = cc.external_wall_bc(behind, 300.0, "solidThermo", 27.0)
    assert "coefficient" in text and "(0.02)" in text and "kappaLayers" in text


def test_a_changed_local_mesh_asks_for_a_new_mesh(panel):
    before = panel._mesh_signature(panel.current_setup())
    panel.local_meshes.append(cc.ChtLocalMesh("Lokal", ["body1"], fluid_level=1))
    changed = panel._mesh_signature(panel.current_setup())
    assert changed != before
    panel.local_meshes[-1].fluid_level = 2
    assert panel._mesh_signature(panel.current_setup()) != changed


def test_gas_volume_flow_is_suggested_with_the_gas_density(panel):
    f = cc.ChtFluidSetup("g", "gas", "gas", "a", "b", "mass_flow", 0.01, 200.0)
    d = panel._defaults(f)
    assert 0.012 < d["volume_flow"] < 0.015                         # 0,01 kg/s Luft bei 200 °C ≈ 0,0134 m³/s


def test_a_broken_fan_curve_is_not_replaced_by_the_example(panel):
    page = panel.boundary_page
    cond = cc.ChtOpening("a", "fan", 101325.0, curve=[])
    page.load(cond, items=[], current=None, ptype="pressure", liquid=False, diameter=0.05,
              defaults={"fan": 101325.0}, temperature=20.0, partner=None)
    assert page.curve.toPlainText() == ""


def test_thin_layer_dialog_can_be_confirmed(panel, monkeypatch):
    from cfd_studio.ui import layer_dialog

    monkeypatch.setattr(layer_dialog.LayerDialog, "exec", lambda self: QDialog.Accepted)
    monkeypatch.setattr(layer_dialog.LayerDialog, "layers",
                        lambda self: [{"material": "", "thickness_mm": 1.0, "conductivity": 0.2}])
    assert panel.contact_table.rowCount() > 0
    panel.contact_table.cellWidget(0, 4).click()
    assert panel.current_contacts()[0].layers


def test_wall_page_warns_about_a_condition_without_a_face_and_keeps_its_temperature(panel):
    panel.add_wall(cc.ChtWallCondition("W", [], kind="temperature", temperature=77.25))
    assert "nicht gespeichert" in panel.w_problems.text()
    panel.w_name.setText("umbenannt")
    panel._store_wall()
    assert panel.walls[0].name == "umbenannt" and panel.walls[0].temperature == 77.25


def test_material_database_takes_only_finite_numbers():
    from cfd_studio.ui.material_db_dialog import _number

    assert _number("2,5") == 2.5
    for text in ("nan", "inf", "abc", "1e999"):
        with pytest.raises(ValueError, match="ist keine Zahl"):
            _number(text)


@pytest.mark.parametrize("way", ["neu geladen", "Art gewechselt"])
def test_exhaust_gas_is_forgotten_after_reload_too(panel, way):
    med, kind = panel.fluid_table.cellWidget(7, 0), panel.fluid_table.cellWidget(1, 0)
    kind.setCurrentIndex(kind.findData("gas"))
    med.setCurrentIndex(med.findData("abgas_erdgas_150"))
    if way == "neu geladen":
        panel._fill_tables(cc.ChtSetup.from_dict(panel.current_setup().to_dict()))
        assert panel.current_setup().fluids[0].fuel == "natural_gas"
        med = panel.fluid_table.cellWidget(7, 0)
        med.setCurrentIndex(0)
    else:
        kind.setCurrentIndex(kind.findData("liquid"))
        kind.setCurrentIndex(kind.findData("gas"))
    f = panel.current_setup().fluids[0]
    assert (f.medium, f.fuel) == ("", "")


def test_paste_from_the_context_menu_reads_the_point_as_decimal(panel):
    from PySide6.QtCore import QLocale
    from PySide6.QtGui import QGuiApplication

    from cfd_studio.ui.widgets import CompactDoubleSpinBox, DecimalPointFilter

    w = CompactDoubleSpinBox()
    w.setLocale(QLocale("de_DE"))
    w.setRange(0, 1e6)
    w.setDecimals(5)
    for text, value in (("2.5", 2.5), ("0.01256", 0.01256), ("5.000,5", 5000.5), ("7,25", 7.25)):
        QGuiApplication.clipboard().setText(text)
        w.selectAll()
        menu = DecimalPointFilter(w).context_menu(w)
        next(a for a in menu.actions() if a.objectName() == "edit-paste").trigger()
        w.interpretText()
        assert w.value() == pytest.approx(value), text
    w.deleteLater()
