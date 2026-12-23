"""Wandbedingungen auf der Seite „Randbedingung“ (Typ „Wand“ wie in SolidWorks Flow): Reale, Ideale und
Außenwand, Flächen anklicken, sofortige Meldungen; dieselben Daten wie die Seite „Wandbedingungen“.

An einer wirklich zerlegten Testbaugruppe (Innenrohr mit Abgas, Mantel mit Wasser)."""

from __future__ import annotations

import copy
import shutil

import numpy as np
import pytest

from cfd_studio.app.config import AppSettings
from cfd_studio.core import cht_project as cp
from cfd_studio.geometry.cht_geometry import ChtGeometry, analyze_assembly, load_face_triangles
from cfd_studio.geometry.test_models import write_cht_test_assembly
from cfd_studio.solver.cht_case import ChtWallCondition
from cfd_studio.tests.test_boundary_page import app, choices, find, open_entry  # noqa: F401
from cfd_studio.ui.cht_panel import ChtPanel

INNER, SHELL = "body1__aussen", "body2__aussen"
WET_GAS, WET_WATER = "body1__fluid2", "body1__fluid1"


@pytest.fixture(scope="module")
def parts(tmp_path_factory):
    d = tmp_path_factory.mktemp("wt")
    analyze_assembly(write_cht_test_assembly(d / "rohr.step"), d / "g")
    return d / "g"


@pytest.fixture
def panel(app, parts, tmp_path):  # noqa: F811
    p = ChtPanel(AppSettings(view3d="static"), lambda s: None)
    p.project = cp.create(tmp_path, "T")
    shutil.copytree(parts, p.project.geometry_dir(), dirs_exist_ok=True)
    p.geo = ChtGeometry.load(p.project.geometry_dir())
    p._load_into_ui()
    p._show_user_features = lambda: True
    p.resize(1366, 900)
    p.show()
    app.processEvents()
    p._show_geometry()
    yield p
    p.close()
    p.deleteLater()
    app.processEvents()


def face_of(p, patch: str) -> str:
    """Größte CAD-Fläche eines Patches."""
    return max((f for f in p.geo.cad_faces if f["patch"] == patch), key=lambda f: f["area"])["id"]


def click(p, patch: str, face: str | None = None) -> str:
    """Doppelklick in der Grafik auf die Fläche (Mitte eines ihrer Dreiecke); liefert das Ziel."""
    face = face or face_of(p, patch)
    tri = load_face_triangles(p.project.geometry_dir())[face]
    p.view3d.last_pick = tri[0].mean(axis=0)
    p._on_face_picked(p._asm_cache[2].index(patch))
    return f"face:{face}"


def new_wall_page(p):
    """„Randbedingung einfügen“, dann den Knopf „Wand“."""
    choices(p)["Strömungsöffnung …"]()
    p.boundary_page.type_buttons["wall"].click()
    return p.boundary_page


def types(page) -> list[str]:
    return [page.types.item(i).text() for i in range(page.types.count())]


def choose_type(page, key: str) -> None:
    page.types.setCurrentRow([k for k, _t in (("real", 0), ("ideal", 0), ("outer", 0))].index(key))


def add_body(page, target: str) -> None:
    combo = page.selection.add
    i = combo.findData(target)
    assert i > 0, [combo.itemData(k) for k in range(combo.count())]
    combo.setCurrentIndex(i)


def listed(page) -> list[str]:
    return [page.selection.list.item(i).data(0x0100) for i in range(page.selection.list.count())]


def shown(w) -> bool:
    return not w.isHidden()


def assign_openings(p) -> None:
    """Je Fluid Einlass und Auslass wählen wie in der Fluidtabelle."""
    for col in range(p.fluid_table.columnCount()):
        key = p.fluid_table.item(0, col).data(0x0100)
        names = [o.name for f in p.geo.fluids if f.key == key for o in f.openings]
        for row, word in ((2, "EIN"), (3, "AUS")):
            combo = p.fluid_table.cellWidget(row, col)
            combo.setCurrentIndex(combo.findData(next(n for n in names if word in n.upper())))
    p._refresh_tree()


# ------------------------------------------------------------------ Seite
def test_wall_types_and_their_parameters(panel):
    page = new_wall_page(panel)
    assert page.ptype() == "wall" and types(page) == ["Reale Wand", "Ideale Wand", "Außenwand"]
    assert shown(page.types) and shown(page.selection) and not panel.walls          # noch nichts angelegt
    params = page.wall_params
    assert shown(params) and shown(params.tw_on) and shown(params.alpha_on) and shown(params.rough)
    assert shown(params.motion) and not params.tw_on.isChecked() and not params.alpha_on.isChecked()
    assert not page.flow_group.isVisibleTo(page) and not page.goal_group.isVisibleTo(page)
    choose_type(page, "ideal")
    assert not shown(params.group) and not shown(params.motion)
    choose_type(page, "outer")
    assert shown(params.group) and params.alpha_on.isChecked() and not shown(params.rough)
    assert not shown(params.motion) and shown(params.ambient)
    assert not panel.walls                                                          # erst eine Fläche legt an


def test_click_creates_a_condition_with_only_that_face(panel):
    page = new_wall_page(panel)
    target = click(panel, INNER)
    assert [w.targets for w in panel.walls] == [[target]] and panel.walls[0].kind == "adiabatic"
    assert listed(page) == [target] and "Innenrohr, Außenfläche" in page.selection.list.item(0).text()
    params = page.wall_params
    params.tw_on.setChecked(True)
    params.tw.setValue(80)
    wall = panel.walls[0]
    assert (wall.kind, wall.temperature) == ("temperature", 80.0)
    assert panel.current_setup().walls[0].targets == [target]
    # dieselbe Bedingung auf der Seite „Wandbedingungen“
    assert "80 °C" in panel.wall_list.item(0).text() and panel.w_temp.value() == 80
    checked = [panel.w_targets.item(i).data(0x0100) for i in range(panel.w_targets.count())
               if panel.w_targets.item(i).checkState().value]
    assert checked == [target]
    params.alpha_on.setChecked(True)                                   # Tw und α schließen sich aus
    params.alpha.setValue(25)
    params.ambient.setValue(15)
    assert not params.tw_on.isChecked()
    assert (wall.kind, wall.htc, wall.ambient, wall.natural) == ("convection", 25.0, 15.0, False)
    click(panel, INNER)                                                # zweiter Klick nimmt sie heraus
    assert panel.walls[0].targets == [] and listed(page) == []
    assert panel.current_setup().walls == []


def test_bodies_through_the_list(panel):
    page = new_wall_page(panel)
    choose_type(page, "outer")
    add_body(page, SHELL)
    wall = panel.walls[0]
    assert wall.targets == [SHELL] and wall.kind == "convection" and not wall.natural
    add_body(page, INNER)
    assert wall.targets == [SHELL, INNER] and listed(page) == [SHELL, INNER]
    page.selection.list.setCurrentRow(0)
    page.selection.remove.click()
    assert wall.targets == [INNER]


def test_ideal_and_moving_rough_wall(panel):
    page = new_wall_page(panel)
    click(panel, WET_GAS)
    params = page.wall_params
    params.rough.setValue(25)
    params.moving.setChecked(True)
    params.velocity[0].setValue(1.5)
    wall = panel.walls[0]
    assert (wall.roughness, wall.velocity, wall.slip, wall.kind) == (25.0, [1.5, 0.0, 0.0], False, "adiabatic")
    choose_type(page, "ideal")
    assert (wall.slip, wall.roughness, wall.velocity, wall.kind) == (True, 0.0, None, "adiabatic")
    choose_type(page, "real")
    assert not wall.slip and page.messages.text() == ""


def test_heat_on_a_wetted_face_is_reported_at_once(panel):
    page = new_wall_page(panel)
    click(panel, WET_GAS)
    assert page.messages.text() == ""
    before = panel.boundary_problems()
    page.wall_params.tw_on.setChecked(True)
    assert "Außenflächen" in page.messages.text() and "Innenrohr, benetzt von" in page.messages.text()
    assert not page.messages.isHidden()
    assert any("Außenflächen" in x for x in panel.boundary_problems())               # auch vor dem Vernetzen
    assert "Außenflächen" in panel.w_problems.text()                                 # und auf der alten Seite
    page.wall_params.tw_on.setChecked(False)
    assert page.messages.text() == "" and panel.boundary_problems() == before
    panel._edit_wall(0)                                                              # alte Seite: dieselbe Meldung
    panel.w_kind.setCurrentIndex(panel.w_kind.findData("temperature"))
    assert "Außenflächen" in panel.w_problems.text() and not panel.w_problems.isHidden()


def test_outer_wall_type_on_a_wetted_face_is_reported(panel):
    page = new_wall_page(panel)
    choose_type(page, "outer")
    click(panel, WET_WATER)
    assert "Außenflächen" in page.messages.text()


def test_ideal_wall_on_an_outer_face_has_no_effect(panel):
    page = new_wall_page(panel)
    choose_type(page, "ideal")
    click(panel, INNER)
    assert "strömt nichts" in page.messages.text()


def test_condition_from_the_wall_page_is_shown_and_kept(panel):
    old = panel.add_wall()                                  # wie „Neu“: alle Außenflächen, frei, ε = 0,9
    old.ins_thickness, old.contact_resistance = 0.03, 1e-4
    panel._refresh_wall_list(0)
    panel._refresh_tree()
    before = copy.deepcopy(panel.walls)
    open_entry(panel, "Wand 1")
    page = panel.boundary_page
    params = page.wall_params
    assert panel.pages.currentIndex() == panel.page_index["boundary"] and panel.sidebar.properties_visible()
    assert panel.sidebar.title.text() == "Wand 1"
    assert page.ptype() == "wall" and page.kind() == "outer" and sorted(listed(page)) == sorted(old.targets)
    assert params.alpha_on.isChecked() and params.natural.isChecked() and not params.alpha.isEnabled()
    assert "ε = 0.9" in params.extra.text() and "Dämmung 30 mm" in params.extra.text()
    panel.sidebar.ok_btn.click()
    assert panel.walls == before
    open_entry(panel, "Wand 1")
    params.ambient.setValue(5)
    changed = copy.deepcopy(before[0])
    changed.ambient = 5.0
    assert panel.walls[0] == changed                        # nur das geänderte Feld
    params.more.click()
    assert panel.pages.currentIndex() == panel.page_index["walls"] and panel.w_amb.value() == 5


def test_heat_flux_of_the_wall_page_survives(panel):
    panel.add_wall(ChtWallCondition("Heizung", [SHELL], "heat_flux", heat_flux=1234.0))
    panel._refresh_tree()
    open_entry(panel, "Heizung")
    page = panel.boundary_page
    params = page.wall_params
    assert page.kind() == "real" and "1234 W/m²" in params.extra.text()
    assert not params.tw_on.isChecked() and not params.alpha_on.isChecked()
    params.rough.setValue(10)
    assert panel.walls[0].kind == "heat_flux" and panel.walls[0].heat_flux == 1234.0
    params.tw_on.setChecked(True)
    assert panel.walls[0].kind == "temperature"
    params.tw_on.setChecked(False)
    assert panel.walls[0].kind == "adiabatic"


def test_wall_page_edits_are_not_overwritten(panel):
    """Werte, die auf der Seite „Wandbedingungen“ geändert wurden, stehen auch auf der Seite „Randbedingung“."""
    page = new_wall_page(panel)
    click(panel, SHELL)
    page.wall_params.tw_on.setChecked(True)
    panel._edit_wall(0)
    panel.w_temp.setValue(120)
    panel.select_page("boundary")
    assert page.wall_params.tw.value() == 120
    page.wall_params.rough.setValue(3)
    assert panel.walls[0].temperature == 120


def test_cancel_discards_the_new_condition(panel):
    before = panel.current_setup().to_dict()
    page = new_wall_page(panel)
    click(panel, INNER)
    page.wall_params.tw_on.setChecked(True)
    panel.sidebar.cancel_btn.click()
    assert panel.walls == [] and panel.current_setup().to_dict() == before and listed(page) == []
    panel.select_page("boundary")
    page.wall_params.tw.setValue(200)                       # alte Eingaben werden nicht zurückgeschrieben
    assert panel.walls == []


def test_delete_while_shown(panel):
    page = new_wall_page(panel)
    click(panel, INNER)
    panel.sidebar.ok_btn.click()
    panel._refresh_tree()
    open_entry(panel, "Wand 1")
    panel.delete_entry(find(panel.tree, "Wand 1"))
    assert panel.walls == [] and listed(page) == []
    page.wall_params.rough.setValue(5)
    assert panel.walls == []


def test_opening_without_condition_then_a_wall_face(panel):
    assign_openings(panel)
    inlet = panel.current_setup().fluids[0].inlet
    open_entry(panel, "Massenstrom (Einlass) 1")
    page = panel.boundary_page
    page.type_buttons["wall"].click()                       # wie bisher: Öffnung ohne Bedingung
    fluid = panel.current_setup().fluids[0]
    assert fluid.inlet == "" and not panel.walls and not shown(page.wall_params)
    assert shown(page.selection)
    target = click(panel, INNER)
    assert [w.targets for w in panel.walls] == [[target]] and panel.current_setup().fluids[0].inlet == ""
    assert shown(page.wall_params)
    page.type_buttons["flow"].click()                       # zurück zur Öffnung: Wandbedingung bleibt
    assert not shown(page.wall_params) and len(panel.walls) == 1
    page.choose(fluid.key, inlet)
    assert panel.current_setup().fluids[0].inlet == inlet and len(panel.walls) == 1


def test_clicking_a_face_with_a_condition_edits_it(panel):
    page = new_wall_page(panel)
    target = click(panel, INNER)
    panel.sidebar.ok_btn.click()
    page = new_wall_page(panel)
    assert listed(page) == []
    click(panel, INNER)
    assert listed(page) == [target] and len(panel.walls) == 1


def test_face_beats_body_is_shown(panel):
    panel.add_wall(ChtWallCondition("Rohr außen", [INNER], "temperature", temperature=60.0))
    page = new_wall_page(panel)
    click(panel, INNER)
    assert "gilt vor „Rohr außen“" in page.selection.note.text()


def test_selected_faces_are_highlighted(panel):
    new_wall_page(panel)
    n = len(panel.view3d.overlays)
    click(panel, INNER)
    assert len(panel.view3d.overlays) == n + 1
    panel.sidebar.ok_btn.click()
    panel.select_page("fluids")
    panel._show_geometry()
    assert len(panel.view3d.overlays) == n


def test_geometry_without_faces_says_so(panel):
    (panel.project.geometry_dir() / "cad_faces.npz").unlink()
    page = new_wall_page(panel)
    panel.view3d.last_pick = np.zeros(3)
    panel._on_face_picked(panel._asm_cache[2].index(INNER))
    assert "Geometrie neu prüfen" in page.selection.note.text() and not panel.walls
    add_body(page, INNER)
    assert panel.walls[0].targets == [INNER]


def test_all_walls_of_a_fluid_survive_the_wall_page(panel):
    """Alle Wände eines Fluids ohne Außenwand: auf der alten Seite sichtbar und beim Speichern nicht verloren."""
    name = panel.current_setup().fluids[0].name
    page = new_wall_page(panel)
    choose_type(page, "ideal")
    add_body(page, f"fluid:{name}")
    assert panel.walls[0].targets == [f"fluid:{name}"] and panel.walls[0].slip and page.messages.text() == ""
    panel._edit_wall(0)
    panel.w_temp.setValue(33)                               # irgendein Speichern auf der alten Seite
    assert panel.walls[0].targets == [f"fluid:{name}"]


# ------------------------------------------------------------------ Seite „Wandbedingungen“
def test_first_click_on_a_new_condition_replaces_the_preticked_faces(panel):
    choices(panel)["Wandbedingung …"]()
    assert len(panel.walls[0].targets) > 1                          # „Neu“: alle Außenflächen angehakt
    panel._apply_wall_preset(1)                                     # Vorlage ändert daran nichts
    panel.w_flow_group.pick.setChecked(True)
    target = click(panel, INNER)
    assert panel.walls[0].targets == [target]
    other = click(panel, SHELL)                                     # weitere Klicks nehmen dazu
    assert panel.walls[0].targets == [target, other]


def test_click_keeps_faces_the_user_has_chosen(panel):
    choices(panel)["Wandbedingung …"]()
    panel.w_targets.item(0).setCheckState(panel.w_targets.item(0).checkState().__class__(0))
    kept = list(panel.walls[0].targets)
    panel.w_flow_group.pick.setChecked(True)
    target = click(panel, INNER)
    assert panel.walls[0].targets == kept + [target]


def test_wall_messages_stand_above_the_fields(panel):
    """Die Meldung darf nicht unter dem sichtbaren Bereich verschwinden."""
    page = new_wall_page(panel)
    click(panel, WET_GAS)
    page.wall_params.tw_on.setChecked(True)
    assert page.layout().indexOf(page.messages) == 1
    assert panel.sidebar.title.text() == "Wand 1"
    page.type_buttons["flow"].click()
    assert page.layout().indexOf(page.messages) > page.layout().indexOf(page.goal_group)
    assert panel.sidebar.title.text() == "Strömungsöffnung" and page.messages.isHidden()


def test_face_highlight_is_lifted_off_the_surface(panel):
    """Sonst flimmert die Markierung mit der Oberfläche darunter."""
    new_wall_page(panel)
    n = len(panel.view3d.overlays)
    target = click(panel, SHELL)
    mesh = panel.view3d.overlays[n]["mesh"]
    tri = load_face_triangles(panel.project.geometry_dir())[target[5:]]
    assert mesh.n_cells == 2 * len(tri)                                             # beide Seiten
    assert np.ptp(np.asarray(mesh.points)[:, 0]) > np.ptp(tri[..., 0]) + 1e-4


def test_pipe_diameter_field_stores_and_reloads(panel):
    panel.add_wall(ChtWallCondition("Rohr", [SHELL], "convection", ins_thickness=0.05))
    panel.select_page("walls")
    assert not panel.w_ins_d.isHidden() and panel.w_ins_d.text() == "ebene Wand"
    panel.w_ins_d.setValue(114.3)
    assert panel.walls[0].ins_diameter == pytest.approx(0.1143) and "Rohr Ø 114.3 mm" in panel.walls[0].describe()
    preset = next(i for i in range(panel.w_preset.count()) if "Mineralwolle" in panel.w_preset.itemText(i))
    panel._apply_wall_preset(preset)
    assert panel.walls[0].ins_diameter == pytest.approx(0.1143) and panel.w_ins_d.value() == pytest.approx(114.3)
    panel.w_ins.setValue(0)
    assert panel.w_ins_d.isHidden()
