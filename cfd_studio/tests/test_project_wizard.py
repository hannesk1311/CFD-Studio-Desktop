"""Assistent wie in SolidWorks Flow: Navigator, Pflichtangaben, und alle Angaben kommen im Projekt an."""

import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")

from cfd_studio.app.config import AppSettings  # noqa: E402
from cfd_studio.core import project_manager as pm, project_setup as ps  # noqa: E402
from cfd_studio.core.resource_manager import Hardware  # noqa: E402
from cfd_studio.geometry.test_models import write_cht_test_assembly  # noqa: E402
from cfd_studio.ui.main_window import MainWindow  # noqa: E402
from cfd_studio.ui.project_wizard import ProjectWizard  # noqa: E402

STEP = Path(__file__).resolve().parents[1] / "examples" / "bogen_90grad_DN50.step"
HW = Hardware("Test-CPU", physical_cores=4, logical_processors=4, memory_total_gb=16, memory_available_gb=12)


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(scope="module")
def assembly_step(tmp_path_factory):
    return write_cht_test_assembly(tmp_path_factory.mktemp("cad") / "rohr.step")


@pytest.fixture
def window(app, tmp_path):
    w = MainWindow(AppSettings(), settings_file=tmp_path / "settings.json", backend_factory=lambda s: None, hardware=HW)
    yield w
    w.modified = False
    w.close()
    w.deleteLater()
    app.processEvents()


@pytest.fixture
def wizard(app, tmp_path):
    w = ProjectWizard(tmp_path)
    yield w
    w.deleteLater()


def wait(app, window, limit=300):
    t0 = time.time()
    while window._busy() and time.time() - t0 < limit:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()


def choose(w, body):
    w.config.body.setCurrentIndex(w.config.body.findData(body))


def titles(w):
    return [w.nav.item(i).text() for i in w.visible_rows()]


def test_pages_like_flow_and_material_page_only_with_conduction(wizard, assembly_step):
    assert titles(wizard) == ["Projektkonfiguration", "Einheitensystem", "Analysetyp", "Fluide", "Wandbedingungen",
                              "Anfangsbedingungen", "Ergebnis- und Geometrieauflösung"]
    wizard.config.step.setText(str(assembly_step))
    assert "Standard-Werkstoff" in titles(wizard)
    wizard.go("analysis")
    assert not wizard.analysis.conduction.isEnabled()          # Deckel im Modell: Baugruppe steht fest
    wizard.go("config")
    wizard.config.step.setText(str(STEP))
    wizard.go("analysis")
    assert "Standard-Werkstoff" not in titles(wizard) and wizard.analysis.conduction.isEnabled()
    wizard.analysis.conduction.setChecked(True)
    assert "Standard-Werkstoff" in titles(wizard)


def test_missing_entries_are_flagged_and_block_finish(wizard):
    assert not wizard.next_button.isEnabled() and "Modell" in wizard.message.text()
    wizard.finish()
    assert wizard.result() == 0 and wizard.pages[wizard._row].key == "config"
    wizard.config.step.setText(str(STEP))
    assert wizard.config.name.text() == "bogen_90grad_DN50"    # Name folgt dem Modell …
    wizard.config.name.setText("Eigener Name")
    wizard.config.step.setText("")
    wizard.config.step.setText(str(STEP))
    assert wizard.config.name.text() == "Eigener Name"         # … bis man ihn selbst setzt
    choose(wizard, "volume")
    wizard.go("fluids")
    wizard.fluids.remove(ps.WATER)
    assert wizard.problems()["fluids"] and not wizard.next_button.isEnabled()
    wizard.go("resolution")
    wizard.finish()                                            # springt zur Seite mit der fehlenden Angabe
    assert wizard.result() == 0 and wizard.pages[wizard._row].key == "fluids"
    wizard.fluids.add(ps.AIR)
    wizard.finish()
    assert wizard.result() == 1


def test_next_and_back_walk_through_all_pages(wizard):
    wizard.config.step.setText(str(STEP))
    assert not wizard.next_button.isEnabled()                  # erst angeben, was der Körper ist
    choose(wizard, "component")
    seen = [wizard.pages[wizard._row].key]
    while wizard.next_button.text() != "Fertigstellen":
        wizard.next()
        seen.append(wizard.pages[wizard._row].key)
    assert seen == ["config", "units", "analysis", "fluids", "wall", "initial", "resolution"]
    wizard.back()
    assert wizard.pages[wizard._row].key == "initial"


def test_navigator_collapses(wizard):
    wizard.show_navigator(False)
    assert wizard.navigator.isHidden()
    wizard.nav_toggle.click()
    assert not wizard.navigator.isHidden()


def test_existing_folder_and_blank_in_path_are_refused(app, tmp_path):
    (tmp_path / "Schon_da").mkdir()
    (tmp_path / "Schon_da" / "x.txt").write_text("x")
    w = ProjectWizard(tmp_path)
    w.config.step.setText(str(STEP))
    w.config.name.setText("Schon da")
    assert any("gibt es schon" in t for t in w.problems()["config"])
    w.config.folder.setText(str(tmp_path / "mit Leerzeichen"))
    assert w.problems()["config"]
    w.deleteLater()


def test_flue_gas_suggests_hot_inlet_unless_edited(wizard, assembly_step):
    wizard.config.step.setText(str(assembly_step))
    wizard.go("fluids")
    wizard.fluids.add("fuel:natural_gas")
    wizard.go("initial")
    assert wizard.initial.t_gas.value() == 300.0
    wizard.initial.t_gas.setValue(180.0)
    wizard.go("fluids")
    wizard.fluids.add(ps.AIR)
    wizard.go("initial")
    assert wizard.initial.t_gas.value() == 180.0


def test_single_body_needs_an_explicit_choice(wizard, assembly_step):
    wizard.config.step.setText(str(STEP))
    assert wizard.config.body.currentData() == "" and "Vorschlag" in wizard.config.model_text.text()
    assert any("Strömungsvolumen" in t for t in wizard.problems()["config"])
    choose(wizard, "volume")
    assert "config" not in wizard.problems() and wizard.values()["body"] == "volume"
    wizard.go("analysis")
    assert not wizard.analysis.conduction.isChecked() and not wizard.analysis.conduction.isEnabled()
    wizard.go("config")
    choose(wizard, "component")
    wizard.go("analysis")
    assert wizard.analysis.conduction.isEnabled() and not wizard.analysis.conduction.isChecked()
    wizard.go("config")
    wizard.config.step.setText(str(assembly_step))         # Baugruppe: keine Frage nach dem Körper
    assert wizard.config.body_kind == "" and "config" not in wizard.problems()


def test_single_body_arrives_as_assembly(app, window, tmp_path):
    w = ProjectWizard(tmp_path)
    w.config.step.setText(str(STEP))
    w.config.name.setText("Bogen")
    w.config.comment.setText("Vergleich Wandwärme")
    choose(w, "volume")
    w.go("fluids")
    w.fluids.flow_type.setCurrentIndex(w.fluids.flow_type.findData("laminar"))
    w.go("wall")
    assert w.wall.table.rows["rough"].isHidden() and "Wandrauheit" in w.wall.hint.text()  # wirkungslos
    w.wall.kind.setCurrentIndex(w.wall.kind.findData("temperature"))
    w.wall.temp.setValue(50.0)
    w.go("initial")
    w.initial.t_liq.setValue(35.0)
    w.go("resolution")
    w.resolution.level.setValue(2)
    values = w.values()
    w.deleteLater()
    project = window.run_wizard(values)
    wait(app, window)
    assert project is not None and project.analysis == "assembly" and project.comment == "Vergleich Wandwärme"
    cht = window.cht
    assert cht.geo is not None, cht.log.toPlainText()[-800:]
    assert cht.geo.flow_volume and cht.geo.bodies == []
    s = cht.current_setup()
    f = s.fluids[0]
    assert (f.name, f.t_inlet, s.turbulence_model) == ("wasser", 35.0, "laminar")
    assert not f.inlet and not f.outlet and cht.boundary_problems()      # wie in Flow noch offen
    assert s.walls[0].name == ps.DEFAULT_WALL and s.walls[0].temperature == 50.0
    assert s.walls[0].targets == ["fluid:wasser"]
    window.save_project()
    window._load_project_into_ui(pm.load_project(project.path))
    window.cht.start_analysis()                                          # erneutes Zerlegen behält die Wahl
    wait(app, window)
    assert window.cht.geo.flow_volume


def test_single_fluid_project_without_inlet_still_asks_for_it(window, tmp_path):
    """Früher mit dem Assistenten angelegte Einzelfluid-Projekte: Einlass noch offen, bleibt so."""
    project = pm.create_project(tmp_path, "Frueher")
    project.inlet_set = False
    pm.save_project(project)
    window._load_project_into_ui(project)
    window.import_step(STEP)
    assert window.project.analysis == "single"
    assert [i.code for i in window.issues if i.severity.value == "error"] == ["inlet_missing"]
    assert not window.act_run.isEnabled()
    pp = window.physics_panel
    assert not pp.inlet_set
    pp.inlet_kind.setCurrentIndex(pp.inlet_kind.findData("flow_rate"))
    pp.flow_rate.setValue(1.0)
    assert not [i for i in window.issues if i.severity.value == "error"]
    window.save_project()
    assert pm.load_project(project.path).inlet_set is True


def test_old_project_file_keeps_its_inlet(tmp_path):
    import json

    p = pm.create_project(tmp_path, "Alt")
    pm.save_project(p)
    data = json.loads(p.path.read_text(encoding="utf-8"))
    data.pop("inlet_set"), data.pop("comment")
    p.path.write_text(json.dumps(data), encoding="utf-8")
    assert pm.load_project(p.path).inlet_set is True


def test_entries_arrive_in_assembly_and_new_simulation(app, window, tmp_path, assembly_step):
    """Früher gingen beim Assistenten mit Baugruppen alle Angaben verloren."""
    w = ProjectWizard(tmp_path)
    w.config.step.setText(str(assembly_step))
    w.config.name.setText("Rohr")
    w.go("fluids")
    w.fluids.add("fuel:natural_gas")
    w.fluids.condensation.setChecked(True)
    w.go("solid")
    w.solid.solid = "stainless"
    w.solid.by_name.setChecked(False)
    w.go("wall")
    w.wall.kind.setCurrentIndex(w.wall.kind.findData("convection"))
    w.wall.htc.setValue(8.0)
    w.go("initial")
    w.initial.t_gas.setValue(250.0)
    w.initial.own.setChecked(True)
    w.initial.t_solid.setValue(77.0)
    w.go("resolution")
    w.resolution.level.setValue(2)
    values = w.values()
    w.deleteLater()
    window.run_wizard(values)
    wait(app, window)
    cht = window.cht
    assert cht.geo is not None, cht.log.toPlainText()[-800:]
    s = cht.current_setup()
    assert {f.fuel for f in s.fluids if f.kind == "gas"} <= {"natural_gas"} and s.condensation
    assert all(not f.inlet and not f.outlet for f in s.fluids)
    assert {x.material for x in s.solids} == {"stainless"}
    assert s.walls[0].name == ps.DEFAULT_WALL and s.walls[0].htc == 8.0 and s.walls[0].targets
    assert s.t_start_solid == 77.0
    want = ps.ProjectSetup.from_dict(values["setup"])
    assert (round(s.cell_size, 5), s.surface_level) == (round(ps.cell_sizes(want, cht.geo)[0], 5),
                                                        ps.cell_sizes(want, cht.geo)[1])
    assert cht.boundary_problems()
    # Angaben überstehen Speichern, Öffnen und eine neue Zerlegung
    window.save_project()
    window._load_project_into_ui(pm.load_project(window.project.path))
    assert window.cht.current_setup().t_start_solid == 77.0
    window.cht.start_analysis()
    wait(app, window)
    assert {x.material for x in window.cht.current_setup().solids} == {"stainless"}

    # „Modell des offenen Projekts verwenden“ = neue Simulation, die alte bleibt wie sie ist
    w = ProjectWizard(tmp_path, current=window._open_model())
    w.config.use.setChecked(True)
    assert w.config.name.text() == "Simulation 2" and not w.problems().get("config")
    w.go("solid")
    w.solid.solid = "copper"
    values = w.values()
    w.deleteLater()
    window.run_wizard(values)
    assert window.cht.project.active_sim == "Simulation 2"
    assert {x.material for x in window.cht.current_setup().solids} == {"copper"}
    window.cht.switch_simulation("Simulation 1")
    assert {x.material for x in window.cht.current_setup().solids} == {"stainless"}
    window.cht.start_analysis()
    wait(app, window)
    assert {x.material for x in window.cht.current_setup().solids} == {"stainless"}


def test_units_are_taken_over(app, window, tmp_path):
    w = ProjectWizard(tmp_path, units=window.settings.units)
    w.config.step.setText(str(STEP))
    choose(w, "volume")
    w.units_page.systems.setCurrentRow(1)
    chosen = w.units_page.units()
    values = w.values()
    w.deleteLater()
    window.run_wizard(values)
    assert window.settings.units == chosen
    from cfd_studio.core import units

    assert units.current() == units.UnitSystem.from_dict(chosen)
    units.set_current(units.UnitSystem())
    wait(app, window)


@pytest.mark.parametrize("answer", ["flow", "volume", None])
def test_import_into_a_new_project_asks_what_a_single_body_is(app, window, tmp_path, monkeypatch, answer):
    """„STEP importieren“: immer eine Baugruppe; ein einzelner Körper wird nie ohne Angabe gerechnet."""
    from cfd_studio.tests.test_cad_import import straight_tube

    part = straight_tube(tmp_path / "rohr_bauteil.step") if answer != "volume" else STEP
    asked = []
    monkeypatch.setattr(window, "_ask_body_kind", lambda step: asked.append(step) or answer)
    window._load_project_into_ui(pm.create_project(tmp_path, "Neu"))
    window.import_model(part)
    wait(app, window)
    assert asked == [part] and window.project.analysis == "assembly"
    if answer is None:                                                  # Abbruch: nichts zerlegt
        assert window.cht.geo is None and not window.cht.project.step_file
        return
    geo = window.cht.geo
    assert geo is not None, window.cht.log.toPlainText()[-800:]
    assert geo.flow_volume and geo.bodies == [] and len(geo.fluids[0].openings) == 2
    if answer == "flow":                                                # Innenraum des Rohrs, nicht die Wand
        assert geo.fluids[0].volume == pytest.approx(3.14159265 / 4 * 0.045**2 * 0.1, rel=1e-3)


@pytest.mark.parametrize("button, want", [("Strömungsvolumen", "volume"), ("Bauteil, nur Strömung", "flow"),
                                          ("Bauteil mit Wärmeleitung", "conduction"), (None, None)])
def test_body_question_answers(window, monkeypatch, button, want):
    def answer(box):
        names = [b.text().replace("&", "") for b in box.buttons()]
        assert "selbst das Strömungsvolumen" in box.informativeText()      # nur ein Vorschlag: gefüllter Bogen
        assert box.defaultButton().text().replace("&", "") == "Strömungsvolumen"
        pick = box.escapeButton() if button is None else box.buttons()[names.index(button)]
        pick.click()

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", answer)
    assert window._ask_body_kind(STEP) == want
