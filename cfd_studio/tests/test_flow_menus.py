"""Kontextmenüs wie in SolidWorks Flow (Projektname, Zielordner) und das Menü „Einfügen“."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

from pathlib import Path

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")

from cfd_studio.core import cht_project as cp  # noqa: E402
from cfd_studio.core import project_manager as pm  # noqa: E402
from cfd_studio.core.project_delete import plan_delete  # noqa: E402
from cfd_studio.tests.test_property_manager import app, find, panel, window  # noqa: E402,F401

ENTRIES = ["Ausführen …", "Neue parametrische Studie …", "Projekt klonen …", "Vorlage erstellen …", "Projekt löschen …", "Projektverzeichnis öffnen",
           "Basisnetz anzeigen", "Allgemeine Einstellungen …", "Baumstruktur anpassen …"]


def texts(menu):
    return [a.text() for a in menu.actions() if not a.isSeparator()]


def action(menu, text):
    return next(a for a in menu.actions() if a.text() == text)


def root_menu(tree_owner):
    tree = tree_owner.tree
    build = getattr(tree_owner, "build_tree_menu", None) or tree.build_menu
    return build(tree.topLevelItem(0))


def answer(monkeypatch, button):
    asked = []

    def question(_parent, _title, text, *args):
        asked.append(text)
        return button

    monkeypatch.setattr("cfd_studio.ui.main_window.QMessageBox.question", question)
    return asked


# --------------------------------------------------------------------------- Projektmenü
def test_project_menu_entries(window):
    menu = root_menu(window)
    assert texts(menu) == ENTRIES
    assert action(menu, "Projekt löschen …").isEnabled() and action(menu, "Projektverzeichnis öffnen").isEnabled()
    assert action(menu, "Ausführen …").isEnabled() == window.act_run.isEnabled()
    mesh = action(menu, "Basisnetz anzeigen")
    assert mesh.isCheckable() and not mesh.isChecked()


def test_project_menu_runs_the_commands(window, monkeypatch):
    called, opened = [], []
    monkeypatch.setattr(window, "open_run_dialog", lambda *a: called.append("run"))
    monkeypatch.setattr("cfd_studio.ui.main_window.QDesktopServices.openUrl",
                        lambda url: opened.append(url.toLocalFile()) or True)
    window.act_run.setEnabled(True)
    action(root_menu(window), "Ausführen …").trigger()
    action(root_menu(window), "Projektverzeichnis öffnen").trigger()
    action(root_menu(window), "Basisnetz anzeigen").trigger()
    assert called == ["run"] and Path(opened[0]) == window.project.directory
    assert window.act_base_mesh.isChecked() and action(root_menu(window), "Basisnetz anzeigen").isChecked()


def test_menu_bar_offers_delete_and_folder(window):
    assert window.act_delete_project in window.m_project.actions()
    assert window.act_open_folder in window.m_project.actions()


def _project_with_data(window):
    d = window.project.directory
    for name in ("geometry", "mesh", "runs/run-1"):
        (d / name).mkdir(parents=True, exist_ok=True)
        (d / name / "daten.txt").write_text("x", encoding="utf-8")
    return d, window.project.path


def test_delete_project_does_nothing_without_yes(window, monkeypatch):
    d, path = _project_with_data(window)
    before = sorted(p.relative_to(d) for p in d.rglob("*"))
    asked = answer(monkeypatch, QtWidgets.QMessageBox.No)
    action(root_menu(window), "Projekt löschen …").trigger()
    assert len(asked) == 1 and str(d) in asked[0] and path.name in asked[0]
    assert sorted(p.relative_to(d) for p in d.rglob("*")) == before and window.project.path == path


def test_delete_project_removes_the_folder(window, app, monkeypatch):
    d, path = _project_with_data(window)
    window._remember(path)
    window.mesh_panel.cells_per_d.setValue(window.mesh_panel.cells_per_d.value() + 1)     # ungespeichert
    answer(monkeypatch, QtWidgets.QMessageBox.Yes)
    assert window.delete_project()
    app.processEvents()
    assert not d.exists()
    assert window.project.path is None and window.project.name == "Unbenannt" and not window.modified
    assert str(path) not in window.settings.recent_projects
    window.close()
    app.processEvents()
    assert not d.exists()                                                       # nichts entsteht neu


def test_delete_project_keeps_foreign_files(window, monkeypatch):
    d, path = _project_with_data(window)
    (d / "Notizen.txt").write_text("behalten", encoding="utf-8")
    (d / "Bericht_Bogen_run-1.pdf").write_bytes(b"%PDF")
    answer(monkeypatch, QtWidgets.QMessageBox.Yes)
    assert window.delete_project()
    assert sorted(p.name for p in d.iterdir()) == ["Bericht_Bogen_run-1.pdf", "Notizen.txt"]


def test_shared_folder_keeps_the_data(tmp_path):
    """Zwei Projektdateien in einem Ordner teilen sich die Daten: nur die eine Datei wird gelöscht."""
    a = pm.create_project(tmp_path, "A")
    pm.save_project(a, a.directory / "Kopie.cfdproj")
    path = a.directory / "A.cfdproj"
    (a.directory / "runs").mkdir()
    plan = plan_delete(path)
    assert plan.files == [path] and not plan.folders and plan.kept


def test_foreign_folder_keeps_the_data(tmp_path):
    """„Speichern unter“ in irgendeinen Ordner: gleichnamige Unterordner gehören nicht sicher zum Projekt."""
    folder = tmp_path / "Dokumente"
    for name in ("geometry", "runs", "Urlaub"):
        (folder / name).mkdir(parents=True)
    project = pm.Project(name="x")
    pm.save_project(project, folder / "x.cfdproj")
    plan = plan_delete(project.path)
    assert plan.files == [project.path] and not plan.folders and plan.kept


def test_delete_assembly_project(app, tmp_path, monkeypatch):
    from cfd_studio.app.config import AppSettings
    from cfd_studio.ui.main_window import MainWindow

    w = MainWindow(AppSettings(view3d="static"), settings_file=tmp_path / "s.json", backend_factory=lambda s: None)
    project = pm.create_project(tmp_path, "HX")
    project.analysis = "assembly"
    pm.save_project(project)
    w._load_project_into_ui(project)
    d = project.directory
    (d / "geometrie").mkdir(exist_ok=True)
    (d / "laeufe").mkdir(exist_ok=True)
    assert list(d.glob("*" + cp.SUFFIX))
    menu = root_menu(w.cht)
    assert texts(menu)[:len(ENTRIES)] == ENTRIES
    answer(monkeypatch, QtWidgets.QMessageBox.Yes)
    action(menu, "Projekt löschen …").trigger()
    app.processEvents()
    assert not d.exists() and w.project.path is None and w.cht.project is None
    w.close()
    app.processEvents()
    assert not d.exists()


# --------------------------------------------------------------------------- Zielordner
def no_goals(panel):
    panel.goals, panel.equations = [], []
    panel._fill_goal_table()
    panel._refresh_tree()


def test_goal_menu_entries(panel):
    no_goals(panel)
    menu = panel.build_tree_menu(find(panel.tree, "Ziele"))
    assert {"Globale Ziele einfügen …", "Gleichungsziel einfügen …", "Standard-Ziele einfügen",
            "Oberflächenziele einfügen", "Alle löschen"} <= set(texts(menu))
    assert not action(menu, "Alle löschen").isEnabled()                          # noch kein Ziel


def test_goal_menu_inserts_an_opening_goal(panel):
    no_goals(panel)
    menu = panel.build_tree_menu(find(panel.tree, "Ziele"))
    openings = action(menu, "Oberflächenziele einfügen").menu()
    assert len(openings.actions()) == 4
    quantities = openings.actions()[0].menu()
    quantities.actions()[0].trigger()
    assert len(panel.goals) == 1 and panel.goals[0].opening == "Abgas_ein"
    again = action(panel.build_tree_menu(find(panel.tree, "Ziele")), "Oberflächenziele einfügen").menu()
    assert not again.actions()[0].menu().actions()[0].isEnabled()              # gibt es schon


def test_delete_all_goals_asks_first(panel, monkeypatch):
    panel.default_goals()
    assert panel.insert_equation()
    panel.sidebar.show_tree()
    count = len(panel.goals)
    assert count and panel.equations
    reply = [QtWidgets.QMessageBox.No]
    monkeypatch.setattr("cfd_studio.ui.project_menu.QMessageBox.question", lambda *a: reply[0])
    panel._refresh_tree()
    action(panel.build_tree_menu(find(panel.tree, "Ziele")), "Alle löschen").trigger()
    assert len(panel.goals) == count
    reply[0] = QtWidgets.QMessageBox.Yes
    action(panel.build_tree_menu(find(panel.tree, "Ziele")), "Alle löschen").trigger()
    assert panel.goals == [] and panel.equations == [] and panel.goal_table.rowCount() == 0


# --------------------------------------------------------------------------- Menü „Einfügen“
def insert_menu(window):
    menus = [a.menu() for a in window.menuBar().actions() if a.text().replace("&", "") == "Einfügen"]
    assert len(menus) == 1
    menus[0].aboutToShow.emit()
    return menus[0]


def test_insert_menu_single_fluid(window):
    menu = insert_menu(window)
    entries = [t.replace("&", "") for t in texts(menu)]
    assert {"Netzdarstellung", "Bericht erstellen (PDF) …", "Ergebnisse exportieren"} <= set(entries)
    visible = [a.text().replace("&", "") for a in menu.actions() if a.isVisible()]
    assert "Zieldarstellung" not in visible and "Animation" not in visible
    assert not action(menu, "&Netzdarstellung").isEnabled()                       # noch kein Netz
    assert not action(menu, "Ergebnisse exportieren").isEnabled()                 # noch kein Ergebnis


def test_insert_menu_assembly(app, tmp_path, monkeypatch):
    from cfd_studio.app.config import AppSettings
    from cfd_studio.ui.main_window import MainWindow

    w = MainWindow(AppSettings(view3d="static"), settings_file=tmp_path / "s.json", backend_factory=lambda s: None)
    project = pm.create_project(tmp_path, "HX")
    project.analysis = "assembly"
    pm.save_project(project)
    w._load_project_into_ui(project)
    menu = insert_menu(w)
    visible = [a.text().replace("&", "") for a in menu.actions() if a.isVisible() and not a.isSeparator()]
    assert {"Netzdarstellung", "Zieldarstellung", "Animation", "Ergebnisse exportieren"} <= set(visible)
    assert not action(menu, "Zieldarstellung").isEnabled()                        # noch kein Lauf
    called = []
    monkeypatch.setattr(w.cht, "current_run", "run-1")
    monkeypatch.setattr(w.cht, "_select_center_tab", called.append)
    monkeypatch.setattr(w.cht, "animate_cut", lambda: called.append("cut"))
    monkeypatch.setattr(w.cht, "export_results", lambda: called.append("csv"))
    menu = insert_menu(w)
    action(menu, "Zieldarstellung").trigger()
    action(menu, "Animation").menu().actions()[0].trigger()
    action(menu, "Ergebnisse exportieren").menu().actions()[0].trigger()
    assert called == ["Zielgrößen", "cut", "csv"]
    w.modified = False
    w.close()


def test_lone_assembly_settings_are_foreign_to_a_single_fluid_project(tmp_path):
    """Ein-Fluid-Projekt per „Speichern unter“ neben einer Baugruppe ohne .cfdproj: deren Daten bleiben."""
    folder = tmp_path / "WT"
    for name in ("baugruppe", "netz", "laeufe", "runs"):
        (folder / name).mkdir(parents=True)
    (folder / "WT.cfdcht").write_text("{}", encoding="utf-8")
    project = pm.Project(name="x")
    pm.save_project(project, folder / "x.cfdproj")
    plan = plan_delete(project.path, assembly=False)
    assert plan.files == [project.path] and not plan.folders and plan.kept


def test_other_assembly_settings_in_a_foreign_folder_are_kept(tmp_path):
    folder = tmp_path / "Dokumente"
    (folder / "laeufe").mkdir(parents=True)
    (folder / "WT.cfdcht").write_text("{}", encoding="utf-8")
    project = pm.Project(name="x")
    pm.save_project(project, folder / "x.cfdproj")
    plan = plan_delete(project.path, assembly=True)
    assert plan.files == [project.path] and not plan.folders and plan.kept


def test_question_names_all_simulations_and_runs(app, tmp_path, monkeypatch):
    from cfd_studio.app.config import AppSettings
    from cfd_studio.ui.main_window import MainWindow

    w = MainWindow(AppSettings(view3d="static"), settings_file=tmp_path / "s.json", backend_factory=lambda s: None)
    project = pm.create_project(tmp_path, "HX")
    project.analysis = "assembly"
    pm.save_project(project)
    w._load_project_into_ui(project)
    w.cht.project.add_sim("Klon", copy_active=True)
    w.cht.project.new_run_dir()
    asked = answer(monkeypatch, QtWidgets.QMessageBox.No)
    assert not w.delete_project()
    assert "2 Simulationen" in asked[0] and "1 Lauf" in asked[0]
    w.modified = False
    w.close()


def test_goal_order_like_flow(panel):
    from cfd_studio.solver.goals import ChtGoal

    fluid = panel._goal_fluids()[0]
    panel.goals = [ChtGoal("zeta", fluid, "v_max"), ChtGoal("Alpha", fluid, "v_mean")]
    panel._fill_goal_table()
    panel._refresh_tree()
    seen = []
    panel.goal_order_changed.connect(seen.append)

    def names():
        item = find(panel.tree, "Ziele")
        return [item.child(i).text(0) for i in range(item.childCount())]

    def order(text):
        menu = panel.build_tree_menu(find(panel.tree, "Ziele"))
        sub = action(menu, "Baumstrukturordnung").menu()
        action(sub, text).trigger()

    assert names() == ["zeta", "Alpha"]
    order("Alphabetisch")
    assert names() == ["Alpha", "zeta"] and panel.settings.goal_order == "alpha" and seen == ["alpha"]
    item = find(panel.tree, "Alpha")                  # der Eintrag gehört weiter zu seinem Ziel
    assert panel.rename_entry(item, "Beta") and [g.name for g in panel.goals] == ["zeta", "Beta"]
    order("Chronologisch")
    assert names() == ["zeta", "Beta"]
