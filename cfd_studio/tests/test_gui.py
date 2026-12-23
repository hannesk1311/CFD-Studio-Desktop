"""Oberflächentests (offscreen). Vernetzung und Rechnung werden ohne OpenFOAM übersprungen."""

import json
import math

import numpy as np
import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"  # ohne Grafikkarte kein OpenGL-Fenster
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6 import QtCore  # noqa: E402
pytest.importorskip("gmsh")

from cfd_studio.app.config import AppSettings, load_settings, save_settings  # noqa: E402
from cfd_studio.core import project_manager as pm  # noqa: E402
from cfd_studio.core.resource_manager import Hardware  # noqa: E402
from cfd_studio.solver.openfoam_manager import detect_local_backend  # noqa: E402
from cfd_studio.ui.main_window import MainWindow  # noqa: E402

STEP = Path(__file__).resolve().parents[1] / "examples" / "bogen_90grad_DN50.step"
HW = Hardware("Test-CPU", physical_cores=4, logical_processors=4,
              memory_total_gb=16, memory_available_gb=12)


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    w = MainWindow(AppSettings(), settings_file=tmp_path / "settings.json",
                   backend_factory=lambda s: detect_local_backend(), hardware=HW)
    yield w
    w.modified = False
    # Läuft noch eine Aufgabe, fragt closeEvent nach – im Testlauf klickt niemand: „Ja, abbrechen“
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)
    w.close()
    w.deleteLater()        # Fenster samt Matplotlib-Zeichenfläche vor dem Ende von Qt abräumen
    app.processEvents()


@pytest.fixture
def imported(window, tmp_path):
    project = pm.create_project(tmp_path, "Bogen Test")
    window._load_project_into_ui(project)
    window.import_step(STEP)
    return window


def codes(w):
    return {i.code for i in w.issues}


def wait(app, w, limit=300):
    t0 = time.time()
    while w._busy() and time.time() - t0 < limit:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()


def test_empty_project_requires_geometry(window):
    assert "no_geometry" in codes(window)
    assert not window.act_run.isEnabled()
    assert not window.act_mesh.isEnabled()


def test_import_suggests_roles(imported):
    w = imported
    assert w.geometry_panel.roles() == {1: "wall", 2: "inlet", 3: "wall", 4: "wall", 5: "outlet"}
    assert w.geometry is not None
    assert w.geometry.diameter == pytest.approx(0.05, rel=1e-6)
    assert "Re = 49.8" in w.re_label.text()  # Wasser 20 °C, 1 m/s, D = 50 mm
    assert w.act_mesh.isEnabled() and w.act_run.isEnabled()
    assert (w.project.directory / "geometry" / "bogen_90grad_DN50.step").exists()
    assert w.view3d.mode == "geometry"
    assert not w.view3d.image.pixmap().isNull()


def test_missing_outlet_blocks_start(imported):
    w = imported
    combo = w.geometry_panel._combos[5]
    combo.setCurrentIndex(combo.findData("wall"))
    assert "roles" in codes(w)
    assert w.geometry is None
    assert not w.act_run.isEnabled()
    assert int(w.surface.cell_data["role"].max()) == 1  # nur noch Wand und Einlass in der Vorschau


def test_flow_rate_uses_actual_inlet_area(imported):
    p = imported.physics_panel
    p.inlet_kind.setCurrentIndex(p.inlet_kind.findData("flow_rate"))
    p.flow_rate.setValue(60.0)  # l/min
    area = imported.geometry.inlet_area
    assert imported.flow.inlet_kind == "flow_rate"
    assert imported.flow.mean_velocity(area) == pytest.approx(1e-3 / area)


def test_estimate_and_outdated_mesh_message(imported):
    imported.mesh_panel.level.setCurrentIndex(1)   # Netzstufe 2
    assert imported.mesh_panel.cells_per_d.value() == 6
    assert "Erwartete Zellzahl" in imported.mesh_panel.estimate.text()


def test_save_and_reload(imported):
    w = imported
    w.mesh_panel.n_layers.setValue(5)
    combo = w.geometry_panel._combos[1]
    combo.setCurrentIndex(combo.findData("outlet"))
    assert w.save_project()
    loaded = pm.load_project(w.project.path)
    assert loaded.mesh_settings.n_layers == 5
    assert loaded.face_roles[1] == "outlet"
    w.open_project(w.project.path)
    assert w.mesh_panel.n_layers.value() == 5
    assert w.geometry_panel.roles()[1] == "outlet"


def test_settings_roundtrip(tmp_path):
    s = AppSettings(backend="wsl", wsl_distribution="Ubuntu")
    s.add_recent(tmp_path / "a.cfdproj")
    save_settings(s, tmp_path / "s.json")
    assert load_settings(tmp_path / "s.json") == s
    assert load_settings(tmp_path / "missing.json") == AppSettings()


def _wait(w, app, timeout=300):
    deadline = time.monotonic() + timeout
    while w.thread is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.02)
    assert w.thread is None, "Aufgabe nicht rechtzeitig beendet"


@pytest.mark.skipif(detect_local_backend() is None, reason="OpenFOAM nicht installiert")
def test_mesh_and_run_through_gui(imported, app):
    w = imported
    # Grob (D/6, 3 Lagen): konvergiert sicher. Noch gröbere Netze (D/5, 2 Lagen)
    # erreichen die Residuenziele nicht innerhalb von 2000 Iterationen.
    w.mesh_panel.level.setCurrentIndex(1)   # Netzstufe 2 (D/6)
    w.start_mesh()
    _wait(w, app)
    assert w.mesh_result is not None and w.mesh_is_current()
    assert w.mesh_result.quality.mesh_ok
    assert w.view3d.mode == "mesh"
    assert "mesh_summary" in codes(w)

    w.physics_panel.thermal_on.setChecked(True)     # Wärmeübertragung mitrechnen
    w.physics_panel.t_wall.setValue(50.0)
    w.start_run()
    _wait(w, app)
    assert "alle Prüfungen bestanden" in w.stage_label.text()
    assert w.progress.isHidden()                         # Fortschrittsbalken nach dem Lauf ausgeblendet
    assert "p" in w.residual_plot.series
    assert w.view3d.mode == "result"
    assert w.center.currentWidget() is w.view3d          # Ergebnis in der Grafik, Kernwerte im Titel
    assert "Druckverlust" in w.view3d.title.text() and " Pa" in w.view3d.title.text()
    data = json.loads(w.project.path.read_text(encoding="utf-8"))
    assert data["runs"][-1]["status"] in ("converged", "goal_converged")
    report = json.loads((w.project.runs_dir() / data["runs"][-1]["name"] / "cfdstudio_report.json")
                        .read_text(encoding="utf-8"))
    assert report["results"]["pressure_drop_total"] > 0
    energy = report["energy"]
    assert 20.0 < energy["outlet_temperature"] < 50.0 and energy["heat_flow"] > 0
    assert any(c["name"] == "energy_balance" and c["passed"] for c in report["checks"])
    assert "T" in w.view3d.data.fields and "wallHeatFlux" in w.view3d.data.fields
    # Ergebnis-Objekte wie in SolidWorks Flow: einfügen, ändern, ausblenden, löschen
    assert w.project.result_features and w.view3d.features is w.project.result_features
    n0 = len(w.project.result_features)
    for kind in ("cut", "surface", "iso", "trajectories"):
        w.insert_feature(kind)
    assert len(w.project.result_features) == n0 + 4
    assert w.pages.currentWidget().widget() is w.feature_editor
    cut = w.insert_feature("cut")
    w.feature_editor.orientation.setCurrentIndex(w.feature_editor.orientation.findData("flow"))
    w.feature_editor.field.setCurrentIndex(w.feature_editor.field.findData("T"))
    assert cut.params["orientation"] == "flow" and cut.params["field"] == "T"
    assert w.view3d.feature_notes == [], w.view3d.feature_notes
    w._toggle_feature(len(w.project.result_features) - 1, False)
    assert not cut.visible
    w.duplicate_feature(0)
    w.delete_feature(len(w.project.result_features) - 1)
    assert w.save_project()
    saved = pm.load_project(w.project.path).result_features
    assert [f.name for f in saved] == [f.name for f in w.project.result_features]
    v = w.view3d
    v.features = None                                    # Schnellansicht (alte Steuerung) weiter nutzbar
    v.field.setCurrentIndex(v.field.findData("T"))
    v.fixed_clim.setChecked(True)                       # feste Farbskala mit dem Wertebereich vorbelegt
    assert v.clim_min.isEnabled() and v.clim_min.value() == pytest.approx(20.0, abs=0.5)
    assert v._scene_args()["clim"] is not None
    v.fixed_clim.setChecked(False)
    assert v._scene_args()["clim"] is None
    for view in ("isosurface", "vectors", "cross_section"):   # alle Ansichten ohne Fehlermeldung darstellbar
        v.view.setCurrentIndex(v.view.findData(view))
        assert "nicht möglich" not in v.message.text() or v.message.isHidden(), view
    assert w.results.cards.count() >= 5                # Kacheln inkl. Temperatur und Wärmestrom
    centre = np.asarray(w.view3d.data.internal.cell_centers().points)[0]   # Werte am Punkt (Doppelklick)
    text = w.view3d.handle_pick(centre)
    assert text.startswith("Punkt") and "Relativdruck" in text
    w.results.tabs.setCurrentIndex(2)                   # Profil im Querschnitt
    assert w.results.section_note.text() and "nicht verfügbar" not in w.results.section_note.text()
    sec_csv = w.results.export_csv(w.project.directory / "profil.csv").read_text(encoding="utf-8-sig")
    assert "Abstand [m]" in sec_csv
    w.results.tabs.setCurrentIndex(1)                   # Verlauf entlang der Strömung
    assert "nicht verfügbar" not in w.results.profile_note.text()
    w.results.tabs.setCurrentIndex(0)
    csv = w.results.export_csv(w.project.directory / "werte.csv")
    assert "Austrittstemperatur" in csv.read_text(encoding="utf-8-sig")

    # PDF-Bericht des Laufs
    pdf = w.create_report(w.project.directory / "bericht.pdf", open_after=False)
    assert pdf is not None and pdf.stat().st_size > 20_000
    assert pdf.read_bytes()[:4] == b"%PDF"

    # Netzeinstellung ändern → Netz veraltet, Rechnung bleibt möglich
    w.mesh_panel.n_layers.setValue(4)
    assert "mesh_outdated" in codes(w)
    assert w.act_run.isEnabled()


def test_import_part_offers_fluid_extraction(window, tmp_path, monkeypatch):
    from cfd_studio.tests.test_cad_import import straight_tube

    asked = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                        staticmethod(lambda *a, **k: asked.append(a[2]) or QtWidgets.QMessageBox.Yes))
    part = straight_tube(tmp_path / "rohr_bauteil.step")
    window._load_project_into_ui(pm.create_project(tmp_path, "Rohr"))
    window.import_step(part)
    assert asked and "2 offenen Enden" in asked[0]
    assert window.project.step_file == "geometry/rohr_bauteil_fluid.step"
    assert window.geometry is not None
    assert window.geometry.diameter == pytest.approx(0.045, rel=1e-6)
    assert window.step_model.volume == pytest.approx(3.14159265 / 4 * 0.045**2 * 0.1, rel=1e-6)


def test_local_refinements_in_panel(imported):
    from cfd_studio.meshing.mesh_settings import LocalRefinement

    w = imported
    w.mesh_panel.put_refinement(LocalRefinement("faces", 2, name="Bogen", faces=(3,)), None)
    w.mesh_panel.put_refinement(LocalRefinement("sphere", 3, point1=(0.05, 0.05, 0), radius=0.03), None)
    s = w.mesh_panel.settings()
    assert [r.kind for r in s.refinements] == ["faces", "sphere"]
    assert "refinement" in codes(w)
    assert w.view3d.refinements == s.refinements
    est_with = int(w.mesh_panel.estimate.text().split("≈ ")[-1].split(" ")[0].replace(".", ""))
    w.mesh_panel.table.selectRow(1)
    w.mesh_panel._remove_selected()
    assert len(w.mesh_panel.settings().refinements) == 1
    est_less = int(w.mesh_panel.estimate.text().split("≈ ")[-1].split(" ")[0].replace(".", ""))
    assert est_less < est_with
    # Bereich außerhalb der Geometrie → Warnung
    w.mesh_panel.put_refinement(LocalRefinement("box", 2, point1=(5, 5, 5), point2=(6, 6, 6)), None)
    assert "refinement_outside" in codes(w)
    assert w.save_project()
    loaded = pm.load_project(w.project.path)
    assert loaded.mesh_settings.refinements == w.mesh_panel.settings().refinements


def test_global_level_sets_values(imported):
    p = imported.mesh_panel
    p.level.setCurrentIndex(p.level.findData(5))
    s = p.settings()
    assert (s.cells_per_diameter, s.surface_level, s.n_layers, s.global_level) == (12.0, 2, 4, 5)
    p.n_layers.setValue(7)          # Abweichung → benutzerdefiniert
    assert p.settings().global_level is None


def test_inlet_kinds_in_panel(imported):
    p = imported.physics_panel
    p.inlet_kind.setCurrentIndex(p.inlet_kind.findData("mass_flow"))
    p.mass_flow.setValue(2.5)
    assert imported.flow.inlet_kind == "mass_flow" and imported.flow.inlet_value == pytest.approx(2.5)
    p.inlet_kind.setCurrentIndex(p.inlet_kind.findData("pressure"))
    p.pressure_in.setValue(800.0)
    assert imported.flow.pressure_driven
    assert "Schätzung" in p.reynolds.text()
    imported.save_project()
    imported.open_project(imported.project.path)
    assert imported.physics_panel.inlet_kind.currentData() == "pressure"
    assert imported.physics_panel.pressure_in.value() == pytest.approx(800.0)


def test_import_assembly_offers_merge(window, tmp_path, monkeypatch):
    from cfd_studio.tests.test_cad_import import _write

    questions = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                        staticmethod(lambda *a, **k: questions.append(a[2]) or QtWidgets.QMessageBox.Yes))

    def build(occ):
        for x0 in (0, 150):
            o = occ.addCylinder(x0, 0, 0, 150, 0, 0, 30.0)
            i = occ.addCylinder(x0 - 1, 0, 0, 152, 0, 0, 27.0)
            occ.cut([(3, o)], [(3, i)])

    part = _write(tmp_path / "zwei_segmente.step", build)
    kinds = []
    monkeypatch.setattr(window, "_ask_assembly_kind", lambda parts: kinds.append(parts) or "merge")
    window._load_project_into_ui(pm.create_project(tmp_path, "Baugruppe"))
    window.import_step(part)
    assert len(kinds[0]) == 2 and window.project.analysis != "assembly"
    assert len(questions) == 1 and "offenen Enden" in questions[0]
    assert window.project.step_file.endswith("_vereinigt_fluid.step")
    assert window.step_model.volume == pytest.approx(3.14159265 * 0.027**2 * 0.3, rel=1e-6)


def test_thermal_settings_saved_and_checked(imported):
    w = imported
    pp = w.physics_panel
    pp.thermal_on.setChecked(True)
    pp.wall_mode.setCurrentIndex(pp.wall_mode.findData("heat_flux"))
    pp.q_wall.setValue(-1500.0)
    assert w.flow.thermal is not None and w.flow.thermal.wall_heat_flux == -1500.0
    assert "thermal_model" in codes(w)
    w.physics_panel.wall_table.setCurrentCell(0, 0)          # Zeile gewählt → Fläche hervorheben
    assert w.view3d.highlight == w.physics_panel._wall_tags[0]
    assert w.save_project()
    loaded = pm.load_project(w.project.path)
    assert loaded.flow.thermal.wall_mode == "heat_flux"
    w.open_project(w.project.path)
    assert w.physics_panel.thermal_on.isChecked()
    assert w.physics_panel.q_wall.value() == -1500.0
    # Wasser bei 1 bar: Wand über 100 °C → Fehler, Start gesperrt
    pp = w.physics_panel
    pp.wall_mode.setCurrentIndex(pp.wall_mode.findData("temperature"))
    pp.t_wall.setValue(120.0)
    assert "boiling" in codes(w)
    assert not w.act_run.isEnabled()


def test_inlet_temperature_table(app):
    from cfd_studio.ui.physics_panel import PhysicsPanel

    p = PhysicsPanel()
    p.thermal_on.setChecked(True)
    p.set_inlets([3])
    assert p.inlet_table.isHidden() and p.thermal().inlet_temperatures == ()
    p.set_inlets([5, 3])
    assert [p.inlet_table.item(r, 0).text() for r in range(2)] == ["F3", "F5"]
    assert p.inlet_table.cellWidget(0, 0) is None          # keine liegengebliebenen Eingabefelder
    p.inlet_table.cellWidget(1, 1).setValue(60.0)
    th = p.thermal()
    assert th.inlet_temperatures == ((3, 20.0), (5, 60.0))
    p.set_inlets([3, 5])                                    # unverändert → Werte bleiben
    assert p.thermal().temperature_of(5) == 60.0
    p.deleteLater()                                         # vor dem Ende der Qt-Anwendung abräumen
    app.processEvents()


def test_wall_face_table(app):
    from cfd_studio.physics.models import FlowSettings
    from cfd_studio.ui.physics_panel import PhysicsPanel

    p = PhysicsPanel()
    p.thermal_on.setChecked(True)
    p.set_walls([4])
    assert p.wall_table.isHidden() and p.thermal().wall_overrides == ()
    p.set_walls([4, 1, 3])
    assert not p.wall_table.isHidden()
    combo = p.wall_table.cellWidget(1, 1)                    # F3
    combo.setCurrentIndex(combo.findData("heat_flux"))
    p.wall_table.cellWidget(1, 2).setValue(2500.0)
    assert p.thermal().wall_overrides == ((3, "heat_flux", 2500.0),)
    assert p.wall_table.cellWidget(1, 2).suffix().strip() == "W/m²"
    flow = FlowSettings(**p.values())
    q = PhysicsPanel()
    q.set_walls([1, 3, 4])
    q.set_flow(flow)
    assert q.thermal().wall_overrides == ((3, "heat_flux", 2500.0),)
    for panel in (p, q):
        panel.deleteLater()
    app.processEvents()


def test_open_example_project(app, window, tmp_path):
    project = window.open_example(tmp_path)
    assert project is not None and project.path.exists()
    assert project.path.parent.name == "Beispiel_Rohrbogen"
    # Baugruppe, deren einziger Körper das Wasser ist, mit fertigen Randbedingungen
    assert project.analysis == "assembly" and window.modes.currentWidget() is window.cht
    wait(app, window)
    cht = window.cht
    assert cht.geo is not None, cht.log.toPlainText()[-800:]
    assert cht.geo.flow_volume and cht.geo.bodies == []
    f = cht.current_setup().fluids[0]
    assert (f.name, f.inlet, f.outlet, f.flow_kind) == ("wasser", "Oeffnung_1", "Oeffnung_2", "volume_flow")
    assert f.flow_value == pytest.approx(math.pi * 0.025 ** 2, rel=1e-3)     # 1 m/s durch DN50
    assert not cht.boundary_problems() and window.act_mesh.isEnabled()        # sofort vernetzbar
    window.modified = False
    second = window.open_example(tmp_path)                                  # zweites Beispiel → neuer Ordner
    assert second.path.parent.name == "Beispiel_Rohrbogen_2"
    wait(app, window)


def test_example_dir_avoids_spaces(monkeypatch, tmp_path):
    from cfd_studio.ui import main_window as mw

    monkeypatch.setattr(mw.Path, "home", classmethod(lambda cls: tmp_path / "Max Mustermann"))
    d = mw.example_parent_dir()
    assert d is not None and " " not in str(d) and d.name == "CFD_Studio_Projekte"


def test_double_click_applies_temperature_suggestion(imported):
    w = imported
    pp = w.physics_panel
    pp.thermal_on.setChecked(True)
    pp.t_inlet.setValue(20.0)
    pp.t_wall.setValue(90.0)
    items = [w.messages.item(i) for i in range(w.messages.count())]
    hit = [it for it in items if it.data(QtCore.Qt.UserRole) == "property_temperature"]
    assert hit and hit[0].data(QtCore.Qt.UserRole + 1) == 55
    w._apply_suggestion(hit[0])
    assert pp.temperature.value() == 55.0
    assert not any(i.code == "property_temperature" for i in w.issues)


def test_delete_run_from_tree(imported):
    w = imported
    assert w.save_project()
    rec, d = w.project.new_run()
    d.mkdir(parents=True)
    w.tree.update_run(rec.name, "Test")
    assert w.delete_run(rec.name, confirm=False)
    assert not d.exists() and all(r.name != rec.name for r in w.project.runs)
    names = [w.tree._results_item.child(i).text(0) for i in range(w.tree._results_item.childCount())]
    assert not any(rec.name in n for n in names)


def test_run_note(imported):
    w = imported
    assert w.save_project()
    rec, _ = w.project.new_run()
    w.tree.update_run(rec.name, "Test")
    assert w.edit_note(rec.name, "Variante mit Radius 2D")
    assert pm.load_project(w.project.path).runs[-1].note == "Variante mit Radius 2D"
    labels = [w.tree._results_item.child(i).text(0) for i in range(w.tree._results_item.childCount())]
    assert any("Radius 2D" in s for s in labels)


def test_input_entries_in_tree(imported):
    from cfd_studio.ui.project_panel import INPUT_ROLE

    w = imported
    phys = w.tree._page_items["physics"]
    texts = [phys.child(i).text(0) for i in range(phys.childCount())]
    assert any(t.startswith("Einlass F") for t in texts) and any(t.startswith("Auslass F") for t in texts)
    mesh = w.tree._page_items["mesh"]
    assert mesh.child(0).text(0).startswith("Globales Netz")
    first = phys.child(0)
    w.tree.setCurrentItem(first)                             # Klick → Fläche hervorgehoben
    assert w.view3d.highlight == first.data(0, INPUT_ROLE)[1]


def test_fluid_regions_setup(imported, tmp_path):
    from cfd_studio.geometry.test_models import write_double_pipe_steps

    w = imported
    assert w.save_project()
    _, mantel = write_double_pipe_steps(tmp_path / "geo")
    reg = w.add_region(mantel, "Mantel")
    assert reg is not None and reg.flow.thermal is not None
    assert w.physics_panel.thermal_on.isChecked()               # Wärmeübertragung automatisch an
    assert "regions" in codes(w) and "regions_thermal" not in codes(w)
    assert "inlet" in reg.face_roles.values() and "outlet" in reg.face_roles.values()
    entries = w.tree._page_items["regions"]
    assert entries.childCount() == 2                             # Hauptbereich + Mantel
    w.regions_panel.list.setCurrentRow(1)
    w.regions_panel.t_inlet.setValue(15.0)
    w.regions_panel.material.setCurrentIndex(w.regions_panel.material.findData("Kupfer"))
    assert reg.flow.thermal.inlet_temperature == 15.0
    assert w.save_project()
    loaded = pm.load_project(w.project.path)
    assert loaded.regions[0].name == "Mantel" and loaded.wall_material == "Kupfer"
    assert loaded.wall_conductivity == 380.0
    cases = w._region_cases()
    assert [c.name for c in cases] == ["Hauptbereich", "Mantel"]
    w.remove_region("Mantel")
    assert not w.project.regions and "regions" not in codes(w)


def test_open_example_exchanger(window, tmp_path, app, monkeypatch):
    """Beispiel-Wärmetauscher = Doppelrohr-Baugruppe (Stahlwand, Abgas innen, Wasser außen, Halbmodell)."""
    import time

    monkeypatch.setattr("cfd_studio.ui.cht_panel.QMessageBox.critical", lambda *a, **k: None)
    project = window.open_example_exchanger(tmp_path)
    assert project is not None and project.analysis == "assembly"
    t0 = time.time()
    while window._busy() and time.time() - t0 < 300:
        app.processEvents()
        time.sleep(0.05)
    win = window.cht
    assert win.geo is not None and win.geo.symmetry is not None
    st = win.current_setup()
    assert sorted((f.name, f.kind, f.t_inlet) for f in st.fluids) == [("abgas", "gas", 300.0), ("wasser", "liquid", 60.0)]
    assert [s.material for s in st.solids] == ["steel"]


def test_pick_face_and_probe(imported, app):
    import numpy as np

    w = imported
    w._show_geometry()
    surf = w.view3d.surface
    faces = np.asarray(surf.cell_data["face"])
    tag = int(faces[len(faces) // 2])
    point = np.asarray(surf.cell_centers().points)[len(faces) // 2]
    assert w.view3d.handle_pick(point) == tag                 # Doppelklick-Auswertung
    rows = w.geometry_panel.table.selectionModel().selectedRows()
    assert rows and w.geometry_panel.table.item(rows[0].row(), 0).text() == f"F{tag}"


def test_assembly_detected_on_normal_import(window, tmp_path, app, monkeypatch):
    """Baugruppe mit Deckeln über den normalen Import: ohne Rückfrage als Fluide + Festkörper."""
    from cfd_studio.geometry.test_models import write_cht_test_assembly
    from cfd_studio.ui import main_window as mw

    asked = []
    monkeypatch.setattr(mw.QMessageBox, "question", staticmethod(lambda *a, **k: asked.append(a[2])))
    monkeypatch.setattr(window, "_ask_assembly_kind", lambda parts: asked.append(parts))
    step = write_cht_test_assembly(tmp_path / "wt.step")
    window._load_project_into_ui(pm.create_project(tmp_path, "WT"))
    window.import_step(step)
    assert not asked
    assert window.project.analysis == "assembly" and window.modes.currentWidget() is window.cht
    t0 = time.time()
    while window._busy() and time.time() - t0 < 300:
        app.processEvents()
        time.sleep(0.05)
    assert window.cht.geo is not None and len(window.cht.geo.fluids) == 2
    assert "cht" not in window.start_page.buttons


def test_start_page(window, tmp_path, monkeypatch):
    assert window.center.currentWidget() is window.start_page          # ohne Geometrie: Startseite
    called = []
    monkeypatch.setattr(window, "open_example", lambda *a: called.append("example"))
    monkeypatch.setattr(window, "run_wizard", lambda *a: called.append("wizard"))
    window.start_page.buttons["example"].click()
    window.start_page.buttons["wizard"].click()
    assert called == ["example", "wizard"]
    window.start_page.set_recent([str(tmp_path / "a" / "a.cfdproj")])
    assert window.start_page.recent.count() == 1


def test_geometry_edges_and_camera_kept(imported):
    import pyvista as pv

    from cfd_studio.postprocessing.visualization import face_edges

    w = imported
    edges = face_edges(w.surface)
    assert edges.n_lines > 0 and face_edges(w.surface) is edges          # zwischengespeichert
    # Kanten liegen nur an Flächengrenzen: deutlich weniger als alle Dreieckskanten
    assert edges.n_lines < 0.2 * w.surface.n_cells * 3 / 2
    v = w.view3d
    v.plotter = pv.Plotter(off_screen=True)                              # wie die interaktive Ansicht
    try:
        w._show_geometry()
        v.plotter.camera.Azimuth(70)                                      # Anwender dreht die Ansicht
        v.plotter.camera.Zoom(1.7)
        before = np.array(v.plotter.camera_position.to_list())
        w._on_roles_changed()                                             # Zuordnung geändert → neu zeichnen
        w._show_geometry(highlight=3)                                     # Fläche gewählt
        assert np.allclose(np.array(v.plotter.camera_position.to_list()), before)
    finally:
        v.plotter.close()
        v.plotter = None


def test_assembly_analysis_in_main_window(window, tmp_path, app, monkeypatch):
    """Baugruppe mit Fluiden und Festkörpern läuft im Hauptfenster (kein eigenes Fenster)."""
    from cfd_studio.geometry.test_models import write_cht_test_assembly
    from cfd_studio.ui import cht_panel as cw
    from cfd_studio.ui import main_window as mw

    errors = []
    monkeypatch.setattr(cw.QMessageBox, "critical", lambda *a, **k: errors.append(a[2]))
    monkeypatch.setattr(mw.QMessageBox, "critical", lambda *a, **k: errors.append(a[2]))
    step = write_cht_test_assembly(tmp_path / "wt.step")

    def pick_file(*_a, **_k):              # Dateidialog: vorher Halbmodell einstellen
        window.cht.symmetry.setCurrentIndex(window.cht.symmetry.findData("x-"))
        return str(step), ""

    monkeypatch.setattr(mw.QFileDialog, "getOpenFileName", pick_file)
    progress = []
    assert window.new_assembly_project(tmp_path, "WT_Test")
    win = window.cht
    win.progress_changed.connect(lambda f, t: progress.append((f, t)))
    assert window.modes.currentWidget() is win and window.project.analysis == "assembly"
    t0 = time.time()
    while window._busy() and time.time() - t0 < 300:
        assert not window.act_mesh.isEnabled()
        app.processEvents()
        time.sleep(0.05)
    assert not errors, errors
    # Ladebalken mit Restzeit während des Imports, danach ausgeblendet
    assert any(0 < f < 1 and ("noch" in t or "gleich" in t) for f, t in progress), progress[:5]
    assert progress[-1][0] == -2.0
    assert win.geo is not None and win.geo.symmetry == ("x", -1)
    assert win.fluid_table.columnCount() == 2 and win.solid_table.rowCount() == 2
    assert window.act_mesh.isEnabled() and window.act_run.isEnabled()
    assert window.act_study.isEnabled()                              # Netzstudie auch für Baugruppen
    setup = win.current_setup()
    kinds = sorted(f.kind for f in setup.fluids)
    assert kinds == ["gas", "liquid"]
    assert all(f.inlet == "" and f.outlet == "" for f in setup.fluids)   # neues Projekt: nichts vorgewählt
    assert win.boundary_problems()
    for col, f in enumerate(setup.fluids):                               # Ein-/Auslass bewusst wählen
        for row, key in ((2, "inlet"), (3, "outlet")):
            combo = win.fluid_table.cellWidget(row, col)
            want = "DECKEL_ABGAS_EIN" if (f.kind == "gas" and key == "inlet") else \
                   "DECKEL_ABGAS_AUS" if f.kind == "gas" else None
            idx = combo.findData(want) if want else (1 if key == "inlet" else 2)
            combo.setCurrentIndex(idx)
    setup = win.current_setup()
    gas = next(f for f in setup.fluids if f.kind == "gas")
    assert gas.inlet == "DECKEL_ABGAS_EIN" and gas.outlet == "DECKEL_ABGAS_AUS"
    assert {s.material for s in setup.solids} == {"steel"}
    assert "Halbmodell" in win.geo_label.text()
    # gleiche Geometrieansicht wie beim Einzelfluid: Einlass blau, Auslass rot, Doppelklick wählt Flächen
    assert win.view3d.mode == "geometry" and win.view3d.section_on.isVisibleTo(win.view3d)
    surf, names = win._assembly_surface()
    roles = dict(zip(names, (int(r) for r in
                             __import__("numpy").bincount(surf.cell_data["face"], weights=surf.cell_data["role"])
                             / __import__("numpy").bincount(surf.cell_data["face"]))))
    ein = next(n for n in names if n.endswith("__DECKEL_ABGAS_EIN"))
    aus = next(n for n in names if n.endswith("__DECKEL_ABGAS_AUS"))
    assert roles[ein] == 1 and roles[aus] == 2
    # Klick auf ein Bauteil: in der Grafik gelb, im Baum ausgewählt (kein Menü)
    outer0 = next(n for n in names if n.endswith("__aussen") and n.startswith("body"))
    body0 = outer0.split("__")[0]
    win._on_face_picked(names.index(outer0))
    cur = win.tree.currentItem()
    assert cur is not None and cur.data(0, win.ROLE)[1] == ("body", body0)
    assert win._selection == ("body", body0)
    surf2, _n2 = win._assembly_surface()
    assert (surf2.cell_data["rgb"] == (255, 212, 0)).all(axis=1).any()
    win.solid_table.setCurrentCell(win.solid_table.rowCount() - 1, 0)   # Tabellenzeile → markiert
    assert win._selection == ("body", win.solid_table.item(win.solid_table.rowCount() - 1, 0).data(QtCore.Qt.UserRole))
    grps = win.tree.findItems("Teile", QtCore.Qt.MatchContains | QtCore.Qt.MatchRecursive)
    grp = grps[0] if grps else None
    if grp is not None and grp.data(0, win.ROLE)[1] and grp.data(0, win.ROLE)[1][0] == "bodies":
        win.tree.setCurrentItem(grp)
        assert win._selection[0] == "bodies"
    if win.contact_table.rowCount():                        # Kontakt gewählt → Berührfläche gelb, Rest durchsichtig
        win.contact_table.setCurrentCell(0, 0)
        assert win._selection[0] == "contact"
        surf3, _n3 = win._assembly_surface()
        assert surf3.cell_data["sel"].any()
    win._on_face_picked(names.index(ein))                    # Öffnung → Einlass im Baum
    assert win.tree.currentItem().data(0, win.ROLE + 1) == "inlet"
    # Auswahl einer Außenfläche: Befehle für Wandbedingung, Werkstoff, Belag
    outer = next(n for n in names if n.endswith("__aussen") and n.startswith("body"))
    acts = dict(win.patch_actions(outer))
    assert "Neue Wandbedingung auf dieser Fläche …" in acts and any(k.startswith("Werkstoff von") for k in acts)
    n_walls = len(win.walls)
    acts["Neue Wandbedingung auf dieser Fläche …"]()
    assert len(win.walls) == n_walls + 1 and win.walls[-1].targets == [outer]
    win.remove_wall()
    # Öffnung: Einlass/Auslass tauschen per Auswahl
    acts = dict(win.patch_actions(aus))
    acts[next(k for k in acts if k.startswith("Als Einlass"))]()
    gas = next(f for f in win.current_setup().fluids if f.kind == "gas")
    assert gas.inlet == "DECKEL_ABGAS_AUS" and gas.outlet == "DECKEL_ABGAS_EIN"
    acts = dict(win.patch_actions(ein))
    acts[next(k for k in acts if k.startswith("Als Einlass"))]()
    # Schnitt: innere Flächen wählbar, weggeschnittene nicht
    win.view3d.section_on.setChecked(True)
    assert win.view3d.section() == (0, 0.5, False)
    win.view3d.section_on.setChecked(False)
    # Analysebaum wie in SolidWorks Flow
    window.settings.tree_folders = {"geometry": True, "solver": True}     # nicht in Flows Baum, über „Baum anpassen“
    win._refresh_tree()                                            # Baum folgt der Auswahl sonst verzögert
    texts = []
    it = QtWidgets.QTreeWidgetItemIterator(win.tree)
    while it.value():
        texts.append(it.value().text(0))
        it += 1
    # gleich gegliedert wie bei der Einzelfluid-Berechnung
    assert {"Dateneingabe", "Geometrie", "Fluidteilräume", "Randbedingungen", "Festkörpermaterial", "Ziele",
            "Vernetzung", "Rechensteuerung", "Läufe", "Schnittdarstellungen", "Oberflächendarstellungen",
            "Stromlinien", "Kennwerte und Diagramme"} <= set(texts)
    assert any(t.startswith("Ergebnisse (") for t in texts)
    assert any("(Einlass) " in t for t in texts)
    assert any(t.startswith("Löser: OpenFOAM") for t in texts)          # Standard-Löser
    node = win.tree.findItems("Rechensteuerung", QtCore.Qt.MatchExactly | QtCore.Qt.MatchRecursive)[0]
    win.tree.setCurrentItem(node)
    assert win.pages.currentIndex() == win.page_index["solver"]
    win.solver.setCurrentIndex(win.solver.findData("openfoam"))
    assert win.current_setup().solver == "openfoam" and win.iterations.isEnabled()
    win.solver.setCurrentIndex(win.solver.findData("own"))
    # lokales Netz wie SolidWorks: Bauteile, Fluid-/Festkörperzellen, Grenze, enge Kanäle
    from cfd_studio.solver.cht_case import ChtLocalMesh as _LM
    n0 = win.estimated_cells()
    key0 = win.solid_table.item(0, 0).data(QtCore.Qt.UserRole)
    assert win.add_local_mesh(mesh=_LM("Kappe fein", [key0], fluid_level=3, solid_level=4, surface_level=4,
                                       gap_cells=4))
    st = win.current_setup()
    assert st.local_meshes[0].bodies == [key0] and win.estimated_cells() > n0
    from cfd_studio.solver.cht_case import ChtSetup as _CS
    assert _CS.from_dict(st.to_dict()).local_meshes[0].solid_level == 4
    assert win.local_list.count() == 1 and "Kappe fein" in win.local_list.item(0).text()
    win.local_list.setCurrentRow(0)
    win.remove_local_mesh()
    assert win.current_setup().local_meshes == []
    from cfd_studio.ui.local_mesh_dialog import LocalMeshDialog
    dlg = LocalMeshDialog(win.geo, None, [key0], 2, 4.0)
    m = dlg.result_mesh()
    assert m.bodies == [key0] and m.surface_level == 4
    dlg.by_box.setChecked(True)
    assert dlg.result_mesh().box is not None and dlg.result_mesh().bodies == []
    # Druck am Auslass je Fluid (bar absolut)
    col = next(c for c, f in enumerate(win.current_setup().fluids) if f.kind == "liquid")
    assert abs(win.fluid_table.cellWidget(13, col).value() - 3.0) < 1e-9
    win.fluid_table.cellWidget(13, col).setValue(4.5)
    assert abs(win.current_setup().fluids[col].p_outlet - 4.5e5) < 1.0
    win.fluid_table.cellWidget(13, col).setValue(3.0)
    win.layers.setValue(3)
    assert win.current_setup().layers == 3
    win.layers.setValue(0)
    # Netzgröße wird vor dem Vernetzen geschätzt und angezeigt
    n1 = win.estimated_cells()
    assert n1 and "Geschätzte Netzgröße" in win.mesh_hint.text()
    win.cell.setValue(win.cell.value() / 2)
    assert win.estimated_cells() > 3 * n1
    win.cell.setValue(win.cell.value() * 2)
    assert win.current_setup().map_previous is True                      # Standard: Startwerte übernehmen
    assert any(t.startswith("Startwerte: vom vorherigen Netz") for t in texts)
    win.map_previous.setChecked(False)
    assert win.current_setup().map_previous is False
    win.map_previous.setChecked(True)
    # Netzstudie: aus vorhandenen Läufen ausgewertet, im Baum unter „Läufe“
    import json as _json

    from cfd_studio.core.cht_mesh_study import STUDY_FILE, ChtMeshStudy
    rd = win.project.runs_dir()
    names = []
    for i, (q, n) in enumerate(((800.0, 100_000), (820.0, 219_700), (826.0, 482_700))):
        d = rd / f"run-test-{i}"
        d.mkdir(parents=True)
        (d / "cht_ergebnis.json").write_text(_json.dumps({"heat_flow": q, "fluids": {}, "solids": {}}))
        names.append(d.name)
    (rd / "netzstudie-test").mkdir()
    ChtMeshStudy([0.004, 0.0031, 0.0024], runs=names, cells=[100_000, 219_700, 482_700]).save(
        rd / "netzstudie-test" / STUDY_FILE)
    win._refresh_tree()
    item = win.tree.findItems("Netzstudie test", QtCore.Qt.MatchExactly | QtCore.Qt.MatchRecursive)
    assert item
    win.tree.setCurrentItem(item[0])
    assert win.mesh_study_table.rowCount() == 1 and win.mesh_study_table.item(0, 0).text() == "Wärmestrom [W]"
    assert win.center.tabText(win.center.currentIndex()) == "Netzstudie"
    # Referenzwerte (z. B. SolidWorks) werden im Projekt gespeichert
    assert win.edit_references({"Wärmestrom [W]": 820.0}, "SolidWorks", False)
    from cfd_studio.core import cht_project as _cp
    assert _cp.load(win.project.path).references["values"] == {"Wärmestrom [W]": 820.0}
    assert win.edit_references({}, "", False) and win.project.references == {}
    # Projektvorlage: eingebaute Vorlage anwenden, eigene speichern (Vorlagenordner im Testverzeichnis)
    import os as _os
    old_cfg = _os.environ.get("XDG_CONFIG_HOME")
    _os.environ["XDG_CONFIG_HOME"] = str(win.project.path.parent / "cfg")
    try:
        from cfd_studio.core.cht_templates import BUILTIN, list_templates
        assert win.apply_template(BUILTIN[0]["name"])
        gas = next(f for f in win.current_setup().fluids if f.kind == "gas")
        assert gas.t_inlet == 300.0 and gas.fuel == "natural_gas"
        assert not win.project.references.get("values")          # eingebaute Vorlage: ohne Referenzwerte
        assert win.save_as_template("Testvorlage")
        assert any(t["name"] == "Testvorlage" for t in list_templates())
    finally:
        if old_cfg is None:
            _os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            _os.environ["XDG_CONFIG_HOME"] = old_cfg
    # Varianten: angezeigter Lauf gegen den Lauf eines anderen Projekts
    other = _cp.create(win.project.path.parent / "varianten", "Variante B")
    od = other.runs_dir() / "run-b"
    od.mkdir(parents=True)
    (od / "cht_ergebnis.json").write_text(_json.dumps({"heat_flow": 861.0, "fluids": {}, "solids": {}}))
    other.runs.append("run-b")
    other.save()
    win.project.runs = list(dict.fromkeys(win.project.runs + names))
    win.current_run = names[-1]
    assert win.compare_variants([other.path], ["run-b"])
    assert win.center.currentWidget() is win.variant_tab
    # Basis ist ein Halbmodell, Variante B ein Vollmodell: Wärmestrom fürs ganze Bauteil (826 W × 2)
    assert win.variant_table.item(0, 0).text() == "Wärmestrom [W]" and win.variant_table.item(0, 1).text() == "1652"
    assert "-47.9 %, schlechter" in win.variant_table.item(0, 2).text()
    node = win.tree.findItems("Festkörpermaterial", QtCore.Qt.MatchExactly | QtCore.Qt.MatchRecursive)[0]
    win.tree.setCurrentItem(node)
    assert win.pages.currentIndex() == win.page_index["solids"]
    # Wand-Randbedingung: neue Bedingung erfasst alle Außenflächen, Vorlage „gedämmt“
    cond = win.add_wall()
    assert win.pages.currentIndex() == win.page_index["walls"]
    assert cond.targets and all(t.endswith("__aussen") or t.startswith("fluid:") for t in cond.targets)
    preset = next(i for i in range(win.w_preset.count()) if "Gedämmt" in win.w_preset.itemText(i))
    win._apply_wall_preset(preset)
    win.w_amb.setValue(5.0)
    walls = win.current_setup().walls
    assert len(walls) == 1 and walls[0].ins_thickness == pytest.approx(0.03) and walls[0].ambient == 5.0
    assert walls[0].targets == cond.targets
    win._show_wall_targets()
    # gleiche Geometrieansicht wie beim Einzelfluid: Einlass blau, Auslass rot, Doppelklick wählt Flächen
    assert win.view3d.mode == "geometry" and win.view3d.section_on.isVisibleTo(win.view3d)
    surf, names = win._assembly_surface()
    roles = dict(zip(names, (int(r) for r in
                             __import__("numpy").bincount(surf.cell_data["face"], weights=surf.cell_data["role"])
                             / __import__("numpy").bincount(surf.cell_data["face"]))))
    ein = next(n for n in names if n.endswith("__DECKEL_ABGAS_EIN"))
    aus = next(n for n in names if n.endswith("__DECKEL_ABGAS_AUS"))
    assert roles[ein] == 1 and roles[aus] == 2
    # Auswahl einer Außenfläche: Befehle für Wandbedingung, Werkstoff, Belag
    outer = next(n for n in names if n.endswith("__aussen") and n.startswith("body"))
    acts = dict(win.patch_actions(outer))
    assert "Neue Wandbedingung auf dieser Fläche …" in acts and any(k.startswith("Werkstoff von") for k in acts)
    n_walls = len(win.walls)
    acts["Neue Wandbedingung auf dieser Fläche …"]()
    assert len(win.walls) == n_walls + 1 and win.walls[-1].targets == [outer]
    win.remove_wall()
    # Öffnung: Einlass/Auslass tauschen per Auswahl
    acts = dict(win.patch_actions(aus))
    acts[next(k for k in acts if k.startswith("Als Einlass"))]()
    gas = next(f for f in win.current_setup().fluids if f.kind == "gas")
    assert gas.inlet == "DECKEL_ABGAS_AUS" and gas.outlet == "DECKEL_ABGAS_EIN"
    acts = dict(win.patch_actions(ein))
    acts[next(k for k in acts if k.startswith("Als Einlass"))]()
    # Schnitt: innere Flächen wählbar, weggeschnittene nicht
    win.view3d.section_on.setChecked(True)
    assert win.view3d.section() == (0, 0.5, False)
    win.view3d.section_on.setChecked(False)
    # Werkstoff ändern, speichern, Projekt neu öffnen: Zerlegung und Einstellungen bleiben erhalten
    combo = win.solid_table.cellWidget(0, 2)
    combo.setCurrentIndex(combo.findData("copper"))
    assert window.save_project()
    path = window.project.path
    window.modified = False
    window.open_project(path)
    assert window.modes.currentWidget() is window.cht
    assert window.cht.geo is not None and window.cht.fluid_table.columnCount() == 2
    assert "copper" in {s.material for s in window.cht.current_setup().solids}
    walls = window.cht.current_setup().walls
    assert len(walls) == 1 and walls[0].ambient == 5.0 and walls[0].natural
    # einfaches Projekt schaltet zurück auf die Einzelfluid-Ansicht
    window.modified = False
    window._load_project_into_ui(pm.create_project(tmp_path, "Einfach"))
    window.import_step(STEP)
    assert window.modes.currentIndex() == 0 and window.act_study.isEnabled() in (True, False)


def test_help_window_f1(window):
    """F1 öffnet das Hilfefenster beim Thema der gewählten Seite."""
    w = window.show_help()
    assert w.isVisible() and w.current in ("ueberblick", "step_import")
    assert window.act_help.shortcut().toString() == "F1"
    w2 = window.show_help("netz")
    assert w2 is w and w.current == "netz"
    w.close()


def test_assembly_tree_not_squeezed_on_small_screen(app):
    """Kleiner Bildschirm: lange Eigenschaftenseiten scrollen, der Analysebaum bleibt lesbar."""
    from cfd_studio.app.config import AppSettings
    from cfd_studio.ui.cht_panel import ChtPanel

    p = ChtPanel(AppSettings(), lambda: None)
    p.resize(740, 520)
    p.show()
    for key in ("geometry", "fluids", "mesh", "solver"):
        p.pages.setCurrentIndex(p.page_index[key])
        app.processEvents()
        assert p.tree.height() >= 180, key
    p.close()


def test_property_pages_fit_width(window, app):
    """Keine Eigenschaftenseite ist breiter als der Bereich unter dem Baum (sonst links abgeschnitten)."""
    from cfd_studio.app.config import AppSettings
    from cfd_studio.ui.cht_panel import ChtPanel

    window.resize(1000, 700)
    window.show()
    window.sidebar.open_properties()        # verdeckte Seiten haben noch keine Breite
    for i in range(window.pages.count()):
        window.pages.setCurrentIndex(i)
        app.processEvents()
        a = window.pages.widget(i)
        assert a.widget().width() <= a.viewport().width() + 1, type(a.widget()).__name__
    p = ChtPanel(AppSettings(), lambda s: None)
    p.resize(1300, 800)             # Spalte links + Ansicht rechts (Ansicht braucht ≈ 590 px); die Spalte ist verschiebbar
    p.show()
    for _ in range(5):
        app.processEvents()          # Spaltenbreite wird nach dem ersten Layout gesetzt
    p.sidebar.open_properties()
    for key, i in p.page_index.items():
        p.pages.setCurrentIndex(i)
        app.processEvents()
        a = p.pages.widget(i)
        assert a.widget().width() <= a.viewport().width() + 1, key
    p.close()


def test_mouse_style_restored_after_reset():
    """Wird die Maussteuerung (z. B. nach einer Rechnung) auf den VTK-Standard zurückgesetzt, stellt die
    3D-Ansicht beim nächsten Zeichnen die eingestellte SolidWorks-Steuerung wieder her."""
    import pyvista as pv

    from cfd_studio.ui.view3d_panel import View3DPanel

    v = View3DPanel(static=True, mouse="solidworks")
    v.plotter = pv.Plotter(off_screen=True)
    v.set_mouse("solidworks")
    style = v._mouse_style
    assert style is not None and v.plotter.iren.interactor.GetInteractorStyle() is style
    v.plotter.enable_trackball_style()                       # Rücksetzen simulieren
    assert v.plotter.iren.interactor.GetInteractorStyle() is not v._mouse_style
    v.ensure_mouse()
    assert v.plotter.iren.interactor.GetInteractorStyle() is v._mouse_style
    v.mouse = "vtk"
    v.ensure_mouse()
    assert v._mouse_style is None
    v.plotter.close()
    v.plotter = None


def test_axes_widget_added():
    import pyvista as pv

    from cfd_studio.ui.view3d_panel import add_axes

    p = pv.Plotter(off_screen=True)
    p.add_mesh(pv.Sphere())
    add_axes(p)
    add_axes(p)                                     # nur einmal
    assert p.renderer.axes_widget is not None and p.renderer.axes_widget.GetEnabled()
    p.clear()
    add_axes(p)
    assert p.renderer.axes_widget.GetEnabled()
    p.close()


def test_assembly_result_features(app, tmp_path):
    """Ergebnisdarstellungen wie SolidWorks: einfügen, im Baum (mit Häkchen), Eigenschaften, gespeichert."""
    from cfd_studio.app.config import AppSettings
    from cfd_studio.core import cht_project as cp
    from cfd_studio.ui.cht_panel import ChtPanel

    proj = cp.create(tmp_path, "Feat")
    p = ChtPanel(AppSettings(view3d="static"), lambda s: None)
    p.project = proj
    p._show_user_features = lambda: True                   # ohne Rechenergebnis: nur Verwaltung prüfen
    f = p.insert_feature("cut")
    assert f.params["field"] == "T" and p.pages.currentIndex() == p.page_index["feature"]
    assert p.feature_editor.feature is f
    p.insert_feature("iso")
    p.insert_feature("cut", copy_of=0)
    assert [x.kind for x in p.features()] == ["cut", "iso", "cut"]
    assert [d["name"] for d in cp.load(proj.path).result_features][:2] == ["Schnittdarstellung 1", "Isofläche 1"]
    p.delete_feature(p.features()[1])
    assert len(cp.load(proj.path).result_features) == 2
    p.close()


def test_openfoam_resume_state_and_panel(app, tmp_path):
    """Abgebrochene OpenFOAM-Läufe werden erkannt (zerlegt und seriell) und lassen sich fortsetzen."""
    from types import SimpleNamespace

    from cfd_studio.app.config import AppSettings
    from cfd_studio.core.cht_workflow import of_resume_state
    from cfd_studio.core.resource_manager import process_limits
    from cfd_studio.ui.cht_panel import ChtPanel

    par = tmp_path / "laeufe" / "run-2"
    for i in range(3):
        (par / f"processor{i}" / "0").mkdir(parents=True)
        (par / f"processor{i}" / "400").mkdir()
    ser = tmp_path / "laeufe" / "run-1"
    (ser / "200").mkdir(parents=True)
    (ser / "system").mkdir()
    (ser / "system" / "controlDict").write_text("x")
    (tmp_path / "laeufe" / "run-0").mkdir()
    assert of_resume_state(par) == (3, 400.0)
    assert of_resume_state(ser) == (1, 200.0)
    assert of_resume_state(tmp_path / "laeufe" / "run-0") is None
    p = ChtPanel(AppSettings(), lambda s: None)
    p.project = SimpleNamespace(runs_dir=lambda: tmp_path / "laeufe", runs=[])
    assert [r[0] for r in p.resumable_openfoam_runs()] == ["run-2", "run-1"]
    hi, default, _ = process_limits()
    assert p.processes.maximum() == hi and 1 <= default <= hi
    p.close()


def test_selftest_button_without_backend(app):
    """Selbsttest ohne Berechnungssystem: kein Absturz, Schaltfläche und Menü vorhanden."""
    from cfd_studio.app.config import AppSettings
    from cfd_studio.ui.cht_panel import ChtPanel

    from PySide6.QtWidgets import QMessageBox

    p = ChtPanel(AppSettings(), lambda s: None)
    assert p.selftest_btn.text().startswith("Selbsttest")
    shown = []
    orig = QMessageBox.critical
    QMessageBox.critical = staticmethod(lambda *a, **k: shown.append(a) or QMessageBox.Ok)   # kein modales Fenster
    try:
        assert p.start_selftest() is False
    finally:
        QMessageBox.critical = orig
    assert shown
    p.close()


def test_exclude_from_simulation(app, tmp_path):
    """Bauteile ausschließen: Namen kommen in „Teile weglassen“ und ins Projekt, ohne doppelte Einträge."""
    from types import SimpleNamespace as NS

    from cfd_studio.app.config import AppSettings
    from cfd_studio.core import cht_project as cp
    from cfd_studio.ui.cht_panel import ChtPanel
    from cfd_studio.ui.exclude_dialog import ExcludePartsDialog

    bodies = [NS(key=f"body{i}", name="Schraube M6", volume=1e-7) for i in range(5)] + [NS(key="body9", name="Rohr", volume=1e-3)]
    geo = NS(bodies=bodies, body=lambda k: next(b for b in bodies if b.key == k))
    dlg = ExcludePartsDialog(geo, ["Rohr"])
    assert dlg.names() == ["Rohr"]
    dlg._suggest()
    assert set(dlg.names()) == {"Rohr", "Schraube M6"} and "5" in dlg.count_label.text() or "6" in dlg.count_label.text()
    p = ChtPanel(AppSettings(), lambda s: None)
    p.project = cp.create(tmp_path, "Test")
    p.geo = geo
    assert p.exclude_from_simulation(["Schraube M6", "Schraube M6"], reanalyze=False) is True
    assert p.ignore.text() == "Schraube M6" and p.project.ignore == ["Schraube M6"]
    assert p.exclude_from_simulation(["Schraube M6"], reanalyze=False) is False          # schon enthalten
    assert p.exclude_from_simulation(["61014-22131"], reanalyze=False) is True
    assert p.ignore.text() == "Schraube M6; 61014-22131"
    p.close()


def test_fem_dialog_settings(app):
    """Fenster „Festigkeit rechnen“: Werkstoffe aus der CFD-Rechnung, Verbindungen, Ausschnitt."""
    from cfd_studio.fem.study import FemJoint, FemSettings
    from cfd_studio.ui.fem_dialog import FemDialog

    bodies = [("body1", "Rahmen", "aluminium", "fest_aluminium"), ("body6", "Eintritt", "steel", "fest_steel"),
              ("body9", "Dichtung", "gasket_fiber", "fest_aluminium")]
    pairs = [("body1", "body6", 2e-3), ("body1", "body9", 1e-3)]
    bounds = (-0.09, -0.09, -1.26, 0.0, 0.09, 0.1)
    d = FemDialog("run-1", bodies, pairs, bounds, True)
    s = d.settings()
    assert s.materials == {"body1": "aluminium", "body6": "steel", "body9": "gasket"}
    assert s.joints == [] and s.clip is None and s.run == "run-1"
    assert not d.joint_table.cellWidget(0, 3).isEnabled()           # Spiel nur bei „Passung“
    d.joint_table.cellWidget(0, 2).setCurrentIndex(d.joint_table.cellWidget(0, 2).findData("fit"))
    assert d.joint_table.cellWidget(0, 3).isEnabled() and d.joint_table.cellWidget(0, 4).isEnabled()
    d.clip_on.setChecked(True)
    assert d.clip_axis.currentData() == 2 and d.clip_lo.value() == -1260.0
    d.clip_hi.setValue(-1100.0)
    s = d.settings()
    assert s.joints == [FemJoint("body1", "body6", "fit", 0.2, 0.3)] and s.clip == [2, -1260.0, -1100.0]
    assert "Vorschlag" in d.size_hint.text()
    d.close()
    prev = FemSettings("run-0", 6.0, {"body6": "stainless"}, [FemJoint("body1", "body9", "contact", friction=0.5)],
                       [2, -1200.0, -1150.0])
    d = FemDialog("run-1", bodies, pairs, bounds, True, prev)
    s = d.settings()
    assert s.size_mm == 6.0 and s.materials["body6"] == "stainless" and s.clip == [2, -1200.0, -1150.0]
    assert s.joints == [FemJoint("body1", "body9", "contact", 0.2, 0.5)]
    assert s.refine is None and not d.ref_size.isEnabled()
    d.ref_on.setChecked(True)
    d.ref_lo.setValue(-1230.0)
    d.ref_hi.setValue(-1180.0)
    d.ref_size.setValue(2.0)
    d.joint_table.cellWidget(1, 2).setCurrentIndex(d.joint_table.cellWidget(1, 2).findData("welded"))
    s = d.settings()
    assert s.refine == [2, -1230.0, -1180.0, 2.0] and s.welds() == [("body1", "body9")]
    assert not d.joint_table.cellWidget(1, 3).isEnabled() and not d.joint_table.cellWidget(1, 4).isEnabled()
    assert "aluminium_haz" not in [d.body_table.cellWidget(0, 1).itemData(i)
                                   for i in range(d.body_table.cellWidget(0, 1).count())]
    d.ref_size.setValue(8.0)                                           # nicht feiner als oben → aus
    assert d.settings().refine is None
    d.close()
    d = FemDialog("run-1", bodies, pairs, bounds, True, s)
    assert d.ref_on.isChecked() and d.settings().refine == [2, -1230.0, -1180.0, 2.0]
    d.close()


@pytest.mark.skipif(__import__("shutil").which("ccx") is None, reason="CalculiX (ccx) nicht installiert")
def test_fem_result_tab(app, tmp_path):
    """Reiter „Festigkeit“: Ergebnis einer Rechnung anzeigen, Baum-Eintrag unter dem Lauf."""
    from types import SimpleNamespace as NS

    import numpy as np

    from cfd_studio.app.config import AppSettings
    from cfd_studio.fem.study import FemSettings, new_work_dir, run_study
    from cfd_studio.solver.openfoam_manager import CaseRunner, LocalBackend
    from cfd_studio.tests.test_fem_study import _blocks
    from cfd_studio.ui.cht_panel import ChtPanel

    run = tmp_path / "laeufe" / "run-1"
    work = new_work_dir(run)
    select = [{"key": "body1", "name": "Stahl", "bounds": [0, 0, 0, .02, .02, .02]},
              {"key": "body2", "name": "Alu", "bounds": [.02, 0, 0, .04, .02, .02]}]
    run_study(None, select, None, FemSettings("run-1", 10.0, {"body1": "steel", "body2": "aluminium"}, threads=2),
              work, CaseRunner(LocalBackend()),
              lambda m: (np.full(m.n_nodes, 150.0), {b: {"t_min": 150.0, "t_max": 150.0} for b in m.elements}),
              say=lambda *_: None, mesher=lambda size, clip: _blocks(size))
    p = ChtPanel(AppSettings(view3d="static"), lambda s: None)
    p.project = NS(runs_dir=lambda: tmp_path / "laeufe", runs=["run-1"])
    assert p.fem_studies("run-1") == [work]
    assert p.show_fem(work) is True
    assert p.fem_table.rowCount() == 2 and p.fem_table.item(0, 0).text() == "Stahl"
    assert "Kleinste Sicherheit" in p.fem_label.text()
    assert p.center.tabText(p.center.currentIndex()) == "Festigkeit"
    p.fem_quantity.setCurrentIndex(p.fem_quantity.findData("safety"))
    p.fem_section.setChecked(True)
    assert p.fem_pos_label.text().startswith("x = ")
    assert p._fem_previous("run-1", None).materials == {"body1": "steel", "body2": "aluminium"}
    from unittest import mock
    with mock.patch("PySide6.QtGui.QDesktopServices.openUrl") as open_url:   # kein Dateimanager im Test
        vtm = p.fem_paraview_btn.click() or (work / "paraview" / "festigkeit.vtm")
    assert vtm.exists() and open_url.called
    assert "Für ParaView gespeichert" in p.log.toPlainText()
    p.close()
