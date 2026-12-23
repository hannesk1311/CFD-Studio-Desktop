"""Allgemeine Einstellungen, Vorlagen und Klonen wie in SolidWorks Flow."""

import json
import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")

from cfd_studio.app.config import AppSettings  # noqa: E402
from cfd_studio.core import cht_project as cp, cht_templates as ct, project_manager as pm, project_setup as ps  # noqa: E402
from cfd_studio.core.resource_manager import Hardware  # noqa: E402
from cfd_studio.geometry.test_models import write_cht_test_assembly  # noqa: E402
from cfd_studio.ui import project_dialogs as pd  # noqa: E402
from cfd_studio.ui.main_window import MainWindow  # noqa: E402

STEP = Path(__file__).resolve().parents[1] / "examples" / "bogen_90grad_DN50.step"
HW = Hardware("Test-CPU", physical_cores=4, logical_processors=4, memory_total_gb=16, memory_available_gb=12)


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(scope="module")
def assembly_step(tmp_path_factory):
    return write_cht_test_assembly(tmp_path_factory.mktemp("cad") / "rohr.step")


@pytest.fixture(autouse=True)
def own_templates(tmp_path, monkeypatch):
    monkeypatch.setattr(ct, "templates_dir", lambda: tmp_path / "vorlagen")


@pytest.fixture
def window(app, tmp_path):
    w = MainWindow(AppSettings(), settings_file=tmp_path / "settings.json", backend_factory=lambda s: None, hardware=HW)
    yield w
    w.modified = False
    w.close()
    w.deleteLater()
    app.processEvents()


def wait(app, window, limit=300):
    t0 = time.time()
    while window._busy() and time.time() - t0 < limit:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()


def template_values(step, name, template, folder, assembly):
    return {"name": name, "folder": str(folder), "step": str(step), "template": template, "assembly": assembly}


def bend(window, tmp_path, name="Bogen"):
    """Einzelfluid-Projekt wie früher angelegt (neue Projekte sind Baugruppen)."""
    window._load_project_into_ui(pm.create_project(tmp_path, name))
    window.import_step(STEP)
    pp = window.physics_panel
    pp.inlet_kind.setCurrentIndex(pp.inlet_kind.findData("flow_rate"))
    pp.flow_rate.setValue(100.0)
    return window


# ------------------------------------------------------------------------- Einzelfluid
def test_general_settings_only_write_changed_entries(window, tmp_path):
    w = bend(window, tmp_path)
    w.physics_panel.intensity.setValue(7.0)
    dlg = pd.GeneralSettings(w.general_setup(), "Bogen", w)
    dlg.applied.connect(w.apply_general_setup)
    assert not dlg.apply_button.isEnabled() and not dlg.analysis.conduction.isEnabled()
    dlg.go("wall")
    dlg.wall.kind.setCurrentIndex(dlg.wall.kind.findData("heat_flux"))
    dlg.wall.flux.setValue(2500.0)
    assert dlg.apply_button.isEnabled()
    dlg.apply()
    assert not dlg.apply_button.isEnabled()
    flow = w.flow
    assert flow.thermal.wall_heat_flux == 2500.0
    assert flow.inlet_kind == "flow_rate" and flow.inlet_value == pytest.approx(100.0 / 6e4)
    assert flow.turbulence_intensity == pytest.approx(0.07)
    assert w.modified
    dlg.go("fluids")
    dlg.fluids.remove(ps.WATER)
    assert not dlg.ok_button.isEnabled() and "Projektfluid" in dlg.message.text()
    dlg.fluids.add(ps.AIR)
    dlg._ok()
    assert w.flow.fluid.is_gas and w.flow.thermal.wall_heat_flux == 2500.0
    dlg.deleteLater()


def test_template_roundtrip(app, window, tmp_path, monkeypatch):
    w = bend(window, tmp_path)
    setup = w.general_setup()
    setup.wall_kind, setup.wall_temperature, setup.level = "temperature", 66.0, 2
    w.apply_general_setup(setup, {"wall_kind", "wall_temperature"})
    dlg = pd.CreateTemplate("Standard", w.general_setup(), existing={"Standard"})
    assert not dlg.ok_button.isEnabled()                        # Name vergeben
    dlg.name.setText("Rohr 66 Grad")
    dlg.description.setPlainText("Heizwand")
    assert w.create_template(dlg.template()).exists()
    dlg.deleteLater()

    new = pd.NewFromTemplate(tmp_path, templates=None)
    assert [t["name"] for t in new.templates][0] == "Standard" and "Rohr 66 Grad" in [t["name"] for t in new.templates]
    new.select("Rohr 66 Grad")
    assert not new.ok_button.isEnabled()
    new.step.setText(str(STEP))
    new.name.setText("Aus Vorlage")
    assert new.ok_button.isEnabled() and "Heizwand" in new.text.text()
    values = new.values()
    new.deleteLater()
    assert values["assembly"] is False
    w.modified = False
    monkeypatch.setattr(w, "_ask_body_kind", lambda step: "volume")      # Einzelkörper: Rückfrage beim Import
    project = w.new_from_template(values)
    wait(app, w)
    assert project.analysis == "assembly" and w.cht.geo.flow_volume
    s = w.cht.current_setup()
    assert s.walls[0].name == ps.DEFAULT_WALL and s.walls[0].temperature == 66.0
    assert not s.fluids[0].inlet and not s.fluids[0].outlet    # Randbedingungen gehören nicht zur Vorlage


def test_clone_single_fluid_project(window, tmp_path):
    w = bend(window, tmp_path)
    p = w.project
    rec, run = p.new_run()
    run.mkdir(parents=True)
    (run / "feld.bin").write_bytes(b"x" * 1000)
    w.save_project()
    clone = w.clone_project({"name": "Klon A", "results": False, "folder": str(tmp_path)})
    assert clone.name == "Klon A" and clone.runs == [] and not (clone.directory / "runs").exists()
    assert w.project.path == clone.path and w.flow.inlet_value == pytest.approx(100.0 / 6e4)
    assert w.step_model is not None and [f.name for f in clone.directory.glob("*.cfdproj")] == [clone.path.name]
    w._load_project_into_ui(pm.load_project(p.path))
    clone = w.clone_project({"name": "Klon B", "results": True, "folder": str(tmp_path)})
    assert [r.name for r in clone.runs] == [rec.name]
    assert (clone.runs_dir() / rec.name / "feld.bin").stat().st_size == 1000
    assert (run / "feld.bin").exists()
    with pytest.raises(pm.ProjectError):
        pm.clone_project(p, tmp_path, "Klon B")
    with pytest.raises(pm.ProjectError):
        pm.clone_project(p, p.directory, "innen")


def test_cancelled_clone_leaves_nothing(app, tmp_path):
    p = pm.create_project(tmp_path, "Quelle")
    rec, run = p.new_run()
    run.mkdir(parents=True)
    for i in range(3):
        (run / f"{i}.bin").write_bytes(b"x" * 10)

    def copy(src, dst, skip=None):
        Path(dst).mkdir()
        (Path(dst) / "halb").write_text("x")
        raise pd.CopyCancelled

    with pytest.raises(pd.CopyCancelled):
        pm.clone_project(p, tmp_path, "Ziel", True, copy)
    assert not (tmp_path / "Ziel").exists()


def test_menu_on_project_name(window, tmp_path):
    w = bend(window, tmp_path)
    called = []
    w.tree.project_action.connect(called.append)
    menu = w.tree.build_menu(w.tree.topLevelItem(0))
    assert [a.text() for a in menu.actions() if not a.isSeparator()] == [
        "Ausführen …", "Neue parametrische Studie …", "Projekt klonen …", "Vorlage erstellen …", "Projekt löschen …",
        "Projektverzeichnis öffnen",
        "Basisnetz anzeigen", "Allgemeine Einstellungen …", "Baumstruktur anpassen …"]
    assert w.act_general.isEnabled() and w.act_clone.isEnabled()


# --------------------------------------------------------------------------- Baugruppe
def test_assembly_template_general_settings_and_clone(app, window, tmp_path, assembly_step):
    w = window
    exchanger = next(t for t in ct.BUILTIN)
    w.new_from_template(template_values(assembly_step, "Rohr", exchanger, tmp_path, True))
    wait(app, w)
    cht = w.cht
    s = cht.current_setup()
    gas = next(f for f in s.fluids if f.kind == "gas")
    assert gas.flow_value == pytest.approx(100.0 / 3600) and gas.t_inlet == 300.0 and not gas.inlet

    # Handeingaben, die eine Änderung in den Allgemeinen Einstellungen überstehen müssen
    from cfd_studio.solver.cht_case import ChtSetup

    d = s.to_dict()
    ops = {f.key: [o.name for o in f.openings] for f in cht.geo.fluids}
    for f in d["fluids"]:
        f["inlet"], f["outlet"] = ops[f["key"]] if "key" in f else (f["inlet"], f["outlet"])
    cht._fill_tables(ChtSetup.from_dict(d))
    dlg = pd.GeneralSettings(w.general_setup(), "Rohr", w)
    dlg.applied.connect(w.apply_general_setup)
    dlg.go("wall")
    dlg.wall.kind.setCurrentIndex(dlg.wall.kind.findData("convection"))
    dlg.wall.htc.setValue(6.0)
    dlg.apply()
    dlg.deleteLater()
    s2 = cht.current_setup()
    assert s2.walls[0].name == ps.DEFAULT_WALL and s2.walls[0].htc == 6.0
    a, b = s.to_dict(), s2.to_dict()
    changed = {k for k in a if a[k] != b[k]}
    assert changed <= {"walls", "fluids"}
    assert next(f for f in s2.fluids if f.kind == "gas").flow_value == pytest.approx(100.0 / 3600)

    # Klonen mit und ohne Ergebnisse
    p = cht.project
    run = p.new_run_dir()
    (run / "daten.bin").write_bytes(b"y" * 50)
    (run / "studie.json").write_text(json.dumps({"runs": [run.name]}), encoding="utf-8")
    p.save()
    name = w.clone_project({"name": "Variante", "results": True, "folder": None})
    assert name == p.active_sim == "Variante" and len(p.runs_of("Variante")) == 1
    copy = p.runs_dir() / p.runs_of("Variante")[0]
    assert copy.name != run.name and (copy / "daten.bin").read_bytes() == b"y" * 50
    assert json.loads((copy / "studie.json").read_text(encoding="utf-8"))["runs"] == [copy.name]
    assert p.runs_of("Simulation 1") == [run.name] and cht.current_setup().walls[0].htc == 6.0
    w.clone_project({"name": "Leer", "results": False, "folder": None})
    assert p.active_sim == "Leer" and p.runs_of() == []
    assert cp.load(p.path).sim_names() == ["Simulation 1", "Variante", "Leer"]

    menu = cht.build_tree_menu(cht.tree.topLevelItem(0))
    assert [a.text() for a in menu.actions()][:3] == ["Ausführen …", "Neue parametrische Studie …", "Projekt klonen …"]


def test_general_template_applies_to_existing_assembly_and_keeps_boundaries(assembly_step):
    from cfd_studio.geometry.cht_geometry import analyze_assembly
    from cfd_studio.solver.cht_case import default_setup

    geo = analyze_assembly(assembly_step, assembly_step.parent / "geo")
    base = default_setup(geo)
    assert all(f.inlet for f in base.fluids)
    tpl = ct.general_template("X", ps.ProjectSetup(heat_conduction=True, solid="copper", aluminium_by_name=False,
                                                   wall_kind="convection", wall_htc=4.0))
    out = ct.apply_template(tpl, geo, False, base)
    assert [f.inlet for f in out.fluids] == [f.inlet for f in base.fluids]
    assert out.walls[0].htc == 4.0
    assert ct.template_setup(tpl, False).heat_conduction
    assert ct.template_setup(ct.STANDARD, False).heat_conduction is False
    assert ct.template_setup(ct.STANDARD, True).heat_conduction is True
