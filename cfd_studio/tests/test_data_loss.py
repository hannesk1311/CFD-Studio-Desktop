"""Nichts geht still verloren: Rückfrage bei ungespeicherten Eingaben, „Speichern unter“ als vollständige
Kopie, ein gescheiterter Import lässt das alte Modell stehen, beschädigte Dateien werden gemeldet."""

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from cfd_studio.app.config import AppSettings, load_settings  # noqa: E402
from cfd_studio.core import cht_project as cp  # noqa: E402
from cfd_studio.core import project_manager as pm  # noqa: E402
from cfd_studio.geometry.test_models import write_cht_test_assembly  # noqa: E402
from cfd_studio.ui.main_window import MainWindow  # noqa: E402
from tests.test_simulations import _geo  # noqa: E402

Box = QtWidgets.QMessageBox


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    w = MainWindow(AppSettings(), settings_file=tmp_path / "settings.json")
    yield w
    w.modified = False
    monkeypatch.setattr(Box, "question", lambda *a, **k: Box.Discard)
    w.close()
    w.deleteLater()
    app.processEvents()


def _assembly(parent: Path, name: str) -> pm.Project:
    """Baugruppenprojekt mit fertiger (erfundener) Zerlegung und einem Lauf."""
    project = pm.create_project(parent, name)
    project.analysis = "assembly"
    pm.save_project(project)
    cht = cp.ChtProject(name, path=project.directory / ("baugruppe" + cp.SUFFIX))
    cht.step_file = "baugruppe/modell.step"
    for folder in ("baugruppe", "netz", "laeufe/run-1"):
        (project.directory / folder).mkdir(parents=True)
    write_cht_test_assembly(project.directory / "baugruppe" / "modell.step")
    (project.directory / "geometrie").mkdir()
    _geo().save(project.directory / "geometrie")
    (project.directory / "netz" / "netz.txt").write_text("netz", encoding="utf-8")
    cht.save()
    return project


def _open(w, project):
    w.open_project(project.path)
    assert w.cht.geo is not None and w.cht.fluid_table.columnCount() == 2
    return w.cht


def _saved(project) -> dict:
    return cp.load(project.directory / ("baugruppe" + cp.SUFFIX)).setup


def test_unsaved_assembly_inputs_are_asked_for(window, tmp_path, monkeypatch):
    project = _assembly(tmp_path, "A")
    cht = _open(window, project)
    asked = []
    monkeypatch.setattr(Box, "question", lambda *a, **k: (asked.append(a[2]), Box.Cancel)[1])
    assert not cht.unsaved() and window._confirm_discard() and not asked     # nur geöffnet: keine Frage

    before = cht.iterations.value()
    cht.iterations.setValue(before + 100)
    assert cht.unsaved() and not window._confirm_discard() and len(asked) == 1

    assert window.save_project()
    assert not cht.unsaved() and _saved(project)["iterations"] == before + 100
    cht.iterations.setValue(before)                        # zurück auf den geladenen Wert, Datei sagt anderes
    assert cht.unsaved()

    monkeypatch.setattr(Box, "question", lambda *a, **k: Box.Save)
    assert window._confirm_discard() and _saved(project)["iterations"] == before


def test_save_as_copies_the_whole_project(window, tmp_path, monkeypatch):
    project = _assembly(tmp_path, "A")
    cht = _open(window, project)
    before = cht.iterations.value()
    target = tmp_path / "Ziel" / "Variante.cfdproj"
    target.parent.mkdir()
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    cht.iterations.setValue(before + 7)
    assert window.save_project_as()

    assert target.is_file() and window.project.path == target
    assert (target.parent / "netz" / "netz.txt").is_file() and (target.parent / "laeufe" / "run-1").is_dir()
    assert (target.parent / "baugruppe" / "modell.step").is_file()
    assert window.cht.project.path == target.parent / "baugruppe.cfdcht"
    assert cp.load(target.parent / "baugruppe.cfdcht").setup["iterations"] == before + 7
    original = _saved(project)
    assert original is None or original["iterations"] != before + 7        # Original wie zuletzt gespeichert
    window.cht.iterations.setValue(before + 8)
    assert window.save_project()
    assert cp.load(target.parent / "baugruppe.cfdcht").setup["iterations"] == before + 8
    assert _saved(project) == original


def test_save_as_takes_no_foreign_files_from_a_shared_folder(window, tmp_path, monkeypatch):
    shared = tmp_path / "Dokumente"
    project = _assembly(tmp_path, "Alt")
    project.directory.rename(shared)
    (shared / "privat.txt").write_text("gehört nicht dazu", encoding="utf-8")
    (shared / "Urlaub").mkdir()
    window.open_project(shared / "Alt.cfdproj")
    target = tmp_path / "Neu" / "Kopie.cfdproj"
    target.parent.mkdir()
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    assert window.save_project_as()
    assert (target.parent / "laeufe" / "run-1").is_dir() and (target.parent / "baugruppe.cfdcht").is_file()
    assert not (target.parent / "privat.txt").exists() and not (target.parent / "Urlaub").exists()


def test_failed_decomposition_of_a_new_step_keeps_the_old_model(window, tmp_path, monkeypatch):
    cht = _open(window, _assembly(tmp_path, "A"))
    cht.iterations.setValue(cht.iterations.value() + 5)
    iterations = cht.iterations.value()
    old_step = cht.project.step_path().read_bytes()
    new = tmp_path / "neu" / "modell.step"                  # gleicher Dateiname wie das alte Modell
    new.parent.mkdir()
    new.write_bytes(old_step + b"\n/* neu */\n")
    monkeypatch.setattr(cht, "_start", lambda *a, **k: None)
    monkeypatch.setattr(cht, "start_preview", lambda *a, **k: None)
    assert cht.import_assembly(new)
    assert cht.project.setup["iterations"] == iterations     # die Eingaben gehen mit zur Zerlegung
    (cht.project.geometry_dir() / "cht_geometry.json").write_text("halb geschrieben", encoding="utf-8")
    cht.job_kind = "analyze"
    cht._on_failed("RuntimeError: Die Datei enthält keine Körper")

    assert cht.geo is not None and cht.project.step_path().read_bytes() == old_step
    assert cht.iterations.value() == iterations
    saved = cp.load(cht.project.path)
    assert saved.setup["iterations"] == iterations and saved.step_file == "baugruppe/modell.step"
    json.loads((cht.project.geometry_dir() / "cht_geometry.json").read_text(encoding="utf-8"))


def test_damaged_settings_file_is_reported_and_the_open_project_stays(window, tmp_path, monkeypatch):
    a, b = _assembly(tmp_path, "A"), _assembly(tmp_path, "B")
    _open(window, a)
    (b.directory / "baugruppe.cfdcht").write_text("{halb", encoding="utf-8")
    shown = []
    monkeypatch.setattr(Box, "critical", lambda *a, **k: shown.append(a[2]))
    window.open_project(b.path)
    assert shown and window.project.path == a.path and window.cht.project.path.parent == a.directory


@pytest.mark.parametrize("text", ["[1, 2]", "null", '{"backend": 5, "recent_projects": "x"}', "{kaputt"])
def test_damaged_program_settings_do_not_stop_the_start(tmp_path, text):
    f = tmp_path / "settings.json"
    f.write_text(text, encoding="utf-8")
    s = load_settings(f)
    assert s.backend == AppSettings().backend and s.recent_projects == AppSettings().recent_projects


def test_help_works_again_after_the_dialog_it_came_from_is_gone(app):
    import shiboken6

    from cfd_studio.ui import help_window

    dialog = QtWidgets.QDialog()
    help_window.show_help(parent=dialog).close()
    shiboken6.delete(dialog)
    again = help_window.show_help("projekt")
    assert shiboken6.isValid(again) and again.isVisible()
    again.close()


def test_result_actions_without_a_project_do_nothing(window):
    for name in ("mesh", "particles", "excel", "report"):
        window._on_tree_action(name)
    assert window.project.path is None


def test_cancelled_wizard_leaves_no_half_project(window, tmp_path, monkeypatch):
    a = _assembly(tmp_path, "A")
    _open(window, a)
    monkeypatch.setattr(window, "_import_as_assembly", lambda *a, **k: False)        # „Was ist er?“ → Abbrechen
    step = a.directory / "baugruppe" / "modell.step"
    values = {"folder": str(tmp_path), "name": "Neu", "step": str(step), "setup": {}, "body": ""}
    assert window.run_wizard(dict(values)) is None
    assert not (tmp_path / "Neu").exists() and window.project.path == a.path
    assert str(tmp_path / "Neu" / "Neu.cfdproj") not in window.settings.recent_projects
    monkeypatch.setattr(window, "_import_as_assembly", lambda *a, **k: True)          # der Name ist wieder frei
    assert window.run_wizard(dict(values)) is not None and (tmp_path / "Neu" / "Neu.cfdproj").is_file()


def test_menu_entries_without_effect_are_disabled(window):
    window._update_actions()
    for action in (window.act_clone, window.act_general, window.act_template, window.act_report,
                   window.act_report_as, window.act_base_mesh):
        assert not action.isEnabled(), action.text()
    for key in ("general", "template", "clone", "base_mesh", "folder", "delete"):
        assert not window.project_action_state(key)[0], key


def test_surface_goal_follows_the_fluid_to_its_own_opening(window, tmp_path):
    from cfd_studio.solver.goals import ChtGoal
    from cfd_studio.ui.boundary_page import opening_goal_name

    cht = _open(window, _assembly(tmp_path, "A"))
    gas, water = cht.current_setup().fluids
    for row, (inlet, outlet) in enumerate((("Abgas_ein", "Abgas_aus"), ("Wasser_ein", "Wasser_aus"))):
        for table_row, name in ((2, inlet), (3, outlet)):
            box = cht.fluid_table.cellWidget(table_row, row)
            box.setCurrentIndex(box.findData(name))
    gas, water = cht.current_setup().fluids
    assert (gas.inlet, water.inlet) == ("Abgas_ein", "Wasser_ein")
    name = opening_goal_name(cht.current_setup(), [], gas.name, "Abgas_ein", "p_total_in")
    cht.goals = [ChtGoal(name, gas.name, "p_total_in", opening="Abgas_ein")]
    cht._fill_goal_table()
    box = cht.goal_table.cellWidget(0, 1)
    box.setCurrentIndex(box.findData(water.name))
    goal = cht.goals[0]
    assert goal.fluid == water.name and goal.opening == "Wasser_ein"
    assert goal.name == opening_goal_name(cht.current_setup(), [], water.name, "Wasser_ein", "p_total_in")


def test_closing_the_window_asks_before_inputs_are_lost(window, tmp_path, monkeypatch):
    cht = _open(window, _assembly(tmp_path, "A"))
    cht.iterations.setValue(cht.iterations.value() + 100)
    window.show()
    asked = []
    monkeypatch.setattr(Box, "question", lambda *a, **k: (asked.append(a[2]), Box.Cancel)[1])
    assert not window.close() and window.isVisible() and len(asked) == 1
    monkeypatch.setattr(Box, "question", lambda *a, **k: (asked.append(a[2]), Box.Discard)[1])
    assert window.close() and len(asked) == 2
    assert window.close() and len(asked) == 2              # schon zu: keine zweite Frage


def test_save_as_is_refused_while_a_job_runs(window, tmp_path, monkeypatch):
    """Die Rechnung schreibt weiter in den alten Ordner: Die Kopie bekäme das Ergebnis nie."""
    project = _assembly(tmp_path, "A")
    _open(window, project)
    told = []
    monkeypatch.setattr(Box, "information", lambda *a, **k: told.append(a[2]))
    monkeypatch.setattr(window, "_busy", lambda: True)
    window._update_actions()
    assert not window.act_save_as.isEnabled()
    assert not window.save_project_as() and told and window.project.path == project.path


def test_save_as_into_a_foreign_subfolder_stays_there(window, tmp_path, monkeypatch):
    shared = tmp_path / "Dokumente"
    _assembly(tmp_path, "Alt").directory.rename(shared)
    (shared / "Unterordner").mkdir()
    window.open_project(shared / "Alt.cfdproj")
    target = shared / "Unterordner" / "Neu.cfdproj"
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    assert window.save_project_as() and window.project.path == target
    assert (target.parent / "laeufe" / "run-1").is_dir()


def test_save_as_inside_the_project_folder_asks_first(window, tmp_path, monkeypatch):
    project = _assembly(tmp_path, "A")
    _open(window, project)
    target = project.directory / "netz" / "B.cfdproj"
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    monkeypatch.setattr(Box, "question", lambda *a, **k: Box.Cancel)
    assert not window.save_project_as() and window.project.path == project.path and not (tmp_path / "B").exists()


def test_assistant_does_not_discard_unsaved_fields(window, tmp_path):
    project = _assembly(tmp_path, "A")
    cht = _open(window, project)
    cht.iterations.setValue(cht.iterations.value() + 123)
    value = cht.iterations.value()
    assert window._assistant_conflict(project.directory)
    assert window.show_assistant_project(project.directory / ("baugruppe" + cp.SUFFIX))
    assert window.cht.iterations.value() == value


def test_assistant_may_reload_after_its_own_change(window, tmp_path, app):
    """Der Assistent ändert die Projektdatei: Das ist nichts Ungespeichertes des Nutzers. Gefragt wird aus seinem
    Thread, gelesen im Thread der Oberfläche."""
    import threading
    import time

    project = _assembly(tmp_path, "A")
    cht = _open(window, project)
    path = project.directory / ("baugruppe" + cp.SUFFIX)
    got = []
    t = threading.Thread(target=lambda: got.append(window._assistant_conflict(project.directory)))
    t.start()
    end = time.monotonic() + 10
    while t.is_alive() and time.monotonic() < end:
        app.processEvents()
    assert got == [None]
    changed = cp.load(path)
    changed.setup = {**cht.current_setup().to_dict(), "iterations": 777}
    changed.save()
    assert window.show_assistant_project(path) is None and window.cht.iterations.value() == 777

    assert window._assistant_conflict(project.directory) is None
    window.cht.iterations.setValue(778)                    # Nutzer tippt, während der Assistent arbeitet
    changed.setup["iterations"] = 900
    changed.save()
    assert window.show_assistant_project(path) and window.cht.iterations.value() == 778


def test_batch_skips_a_damaged_project(window, tmp_path, monkeypatch):
    from cfd_studio.ui.batch_dialog import BatchRunner

    good, bad = _assembly(tmp_path, "Gut"), _assembly(tmp_path, "Kaputt")
    (bad.directory / ("baugruppe" + cp.SUFFIX)).write_text("{ kaputt", encoding="utf-8")
    _open(window, good)
    monkeypatch.setattr(Box, "critical", lambda *a, **k: pytest.fail("Fenster hält die Stapelrechnung an"))
    monkeypatch.setattr(window, "start_run", lambda: pytest.fail("vorheriges Projekt würde gerechnet"))
    runner = BatchRunner(window, [bad.path])
    runner.start()
    assert "Fehler beim Start" in runner.results[0][1]


def test_failed_import_keeps_the_flow_volume_choice(window, tmp_path, monkeypatch):
    from cfd_studio.geometry.cht_geometry import flow_volume_mode, set_flow_volume

    project = _assembly(tmp_path, "A")
    cht = _open(window, project)
    old = cht.project.step_path()
    set_flow_volume(cht.project.geometry_dir(), old, True)
    monkeypatch.setattr(cht, "start_analysis", lambda *a, **k: None)
    new = write_cht_test_assembly(tmp_path / "neu.step")
    assert cht.import_assembly(new, before=lambda: window._set_body_mode(new, False))
    cht.job_kind = "analyze"
    cht._on_failed("ValueError: geht nicht")
    assert flow_volume_mode(cht.project.geometry_dir(), cht.project.step_path())


def test_damaged_program_settings_are_kept_aside(tmp_path):
    from cfd_studio.app.config import load_settings, save_settings

    f = tmp_path / "settings.json"
    f.write_text('{"backend": "windows", ', encoding="utf-8")
    save_settings(load_settings(f), f)
    assert "windows" in (tmp_path / "settings.json.defekt").read_text(encoding="utf-8")
    assert load_settings(f).backend == "auto" and not (tmp_path / "settings.json.tmp").exists()
