"""Analysebaum wie in SolidWorks Flow: Rechengebiet, Gleichungsziele, „Baum anpassen“."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import numpy as np
import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")

from cfd_studio.solver.cht_case import ChtContact, ChtSetup  # noqa: E402
from cfd_studio.solver.equation_goals import EquationGoal  # noqa: E402
from cfd_studio.tests.test_analysis_tree import children, find, is_warn, menu_texts  # noqa: E402
from cfd_studio.tests.test_command_manager import assembly  # noqa: E402, F401
from cfd_studio.tests.test_property_manager import app, window  # noqa: E402, F401


def texts(item):
    return [c.text(0) for c in children(item)]


# --------------------------------------------------------------------------------- Rechengebiet
def test_domain_is_first_and_shows_size(window):  # noqa: F811
    w = window
    item = children(find(w.tree, "Dateneingabe"))[0]
    assert item.text(0) == "Berechnungsraum"
    w.tree.setCurrentItem(item)
    w._open_item(item)
    b = w.surface.bounds
    assert w.pages.currentWidget().widget() is w.domain_page
    assert w.domain_page.table.item(0, 2).text() == f"{(b[1] - b[0]) * 1000:.1f} mm".replace(".", ",")
    assert w.view3d.domain_box == pytest.approx(tuple(b))


def test_domain_box_switch_is_saved(window, tmp_path):  # noqa: F811
    from cfd_studio.app.config import load_settings

    w = window
    assert w.settings.domain_box
    w.domain_page.box.setChecked(False)
    assert w.view3d.domain_box is None and not load_settings(tmp_path / "settings.json").domain_box
    menu = w.tree.build_menu(w.tree._page_items["domain"])
    act = next(a for a in menu.actions() if a.text() == "Quader einblenden")
    act.trigger()
    assert w.view3d.domain_box is not None and w.domain_page.box.isChecked()


def test_box_is_drawn_outside_the_model():
    import pyvista as pv

    from cfd_studio.postprocessing import visualization as vis

    p = pv.Plotter(off_screen=True)
    vis.add_domain_box(p, (0, 1, 0, 2, 0, 3))
    b = np.array(p.actors["rechengebiet"].bounds)
    assert (b[::2] < 0).all() and (b[1::2] > [1, 2, 3]).all() and (b[1::2] < [1.1, 2.1, 3.1]).all()
    assert p.actors["rechengebiet"].mapper.dataset.n_cells == 12
    p.close()


# ------------------------------------------------------------------------------- Gleichungsziele
def test_equation_goal_in_the_tree(assembly):  # noqa: F811
    p = assembly.cht
    first = p.goals[0].name
    assert p.insert_equation()
    page = p.equation_page
    assert p.pages.currentIndex() == p.page_index["equation"] and page.goals.count() == len(p.goals)
    assert "Formel" in page.note.text()                                          # leer: Hinweis
    page.goals.itemClicked.emit(page.goals.item(0))
    page.keys["*"].click()
    page.keys["2"].click()
    page.unit.setCurrentText("Pa")
    e = p.equations[0]
    assert e.expression.split() == ("{" + first + "} * 2").split() and e.unit == "Pa"
    assert page.note.text() == "Die Formel ist gültig."
    p._refresh_tree()
    item = find(p.tree, "Gleichungsziel 1")
    assert item.text(0) == "Gleichungsziel 1 [Pa]" and item.parent().text(0).startswith("Ziele") and not is_warn(item)
    assert p.current_setup().equation_goals == [e] and p.current_setup().equation_goals[0] is not e


def test_equation_keys_delete_whole_reference(assembly):  # noqa: F811
    p = assembly.cht
    p.insert_equation()
    page = p.equation_page
    page.keys["max"].click()
    page.goals.itemClicked.emit(page.goals.item(0))
    page.keys["⌫"].click()
    assert page.text.toPlainText() == "max("
    page.keys["⌫"].click()
    assert page.text.toPlainText() == "max"


def test_goal_rename_reaches_the_formula(assembly):  # noqa: F811
    p = assembly.cht
    old = p.goals[0].name
    p.equations = [EquationGoal("E1", "{" + old + "} / 2"), EquationGoal("E2", "{E1} + 1")]
    p._refresh_tree()
    p.rename_entry(find(p.tree, old), "Neuer Name")
    assert p.equations[0].expression == "{Neuer Name} / 2"
    p.rename_entry(find(p.tree, "E1"), "Halb")
    assert p.equations[1].expression == "{Halb} + 1"


def test_equation_copy_delete_and_broken_formula(assembly):  # noqa: F811
    p = assembly.cht
    p.equations = [EquationGoal("E1", "{" + p.goals[0].name + "}"), EquationGoal("E2", "{E1} + 1")]
    p._refresh_tree()
    p.duplicate_entry(find(p.tree, "E1"))
    assert [e.name for e in p.equations] == ["E1", "E2", "E1 (2)"]
    p.delete_entry(find(p.tree, "E1"))
    p._refresh_tree()
    assert [e.name for e in p.equations][0] == "E2"
    item = find(p.tree, "E2")
    assert is_warn(item) and "E1" in item.toolTip(0)


def test_cancel_takes_new_equation_back(assembly):  # noqa: F811
    p = assembly.cht
    p.insert_equation()
    p.equation_page.insert("1")
    assert len(p.equations) == 1
    p.sidebar.reject()
    assert p.equations == []


def test_equations_are_saved_and_shown_for_old_runs(assembly, monkeypatch):  # noqa: F811
    from cfd_studio.core import cht_workflow

    p = assembly.cht
    goal = p.goals[0]
    p.equations = [EquationGoal("Doppelt", "{" + goal.name + "} * 2", "Pa")]
    p.save()
    assert ChtSetup.from_dict(p.project.setup).equation_goals == p.equations
    run = p.project.new_run_dir()
    run.mkdir(parents=True, exist_ok=True)
    row = {"name": goal.name, "fluid": goal.fluid, "unit": "Pa", "value": 5.0, "mean": 5.0, "min": 5.0, "max": 5.0,
           "spread": 0.0, "history": [[1, 2], [5.0, 5.0]], "convergence": True, "converged": True}
    monkeypatch.setattr(cht_workflow, "read_cht", lambda d: {"goals": [dict(row)], "fluids": {}})
    from cfd_studio.postprocessing import cht_results

    monkeypatch.setattr(cht_results, "evaluate", lambda *a, **k: {})
    goals = p._run_data(run.name)[0]["goals"]
    assert [g["name"] for g in goals] == [goal.name, "Doppelt"] and goals[1]["value"] == pytest.approx(10.0)
    p.equations[0].expression = "{" + goal.name + "} * 3"
    assert p._run_data(run.name)[0]["goals"][1]["value"] == pytest.approx(15.0)      # Formel gilt auch für alte Läufe


def test_template_carries_equations(assembly):  # noqa: F811
    from cfd_studio.core.cht_templates import apply_template, template_from_setup

    p = assembly.cht
    p.equations = [EquationGoal("Doppelt", "{" + p.goals[0].name + "} * 2", "Pa")]
    t = template_from_setup("V", p.current_setup(), p.geo, False)
    assert apply_template(t, p.geo, False).equation_goals == p.equations


def test_monitor_iteration_ignores_equations(app):  # noqa: F811
    from cfd_studio.ui.solver_monitor import SolverMonitor

    m = SolverMonitor()
    goal = {"name": "a", "fluid": "Wasser", "value": 1.0, "history": [[10], [1.0]]}
    m.set_goals([goal, {"name": "b", "fluid": "", "equation": "{a}", "value": 1.0, "history": [[7], [1.0]]}])
    assert m.info["iteration"].text() == "10" and m.table.rowCount() == 2
    m.deleteLater()


# --------------------------------------------------------------------------------- Baum anpassen
def test_empty_folders_hidden_until_first_entry(assembly):  # noqa: F811
    p = assembly.cht
    inputs = texts(find(p.tree, "Dateneingabe"))
    assert not {"Wärmequellen", "Kontaktwiderstände", "Poröse Medien"} & set(inputs)
    setup = p.current_setup()
    setup.heat_sources = {"body1": 12.0}
    setup.contacts = [ChtContact("body1", "body2", 1e-4)]
    p._fill_tables(setup)
    p._refresh_tree()
    inputs = texts(find(p.tree, "Dateneingabe"))
    assert "Wärmequellen" in inputs and "Poröse Medien" not in inputs
    assert inputs.index("Wärmequellen") < next(i for i, t in enumerate(inputs) if t.startswith("Ziele"))
    assert "12 W" in texts(find(p.tree, "Wärmequellen"))[0]


def test_customize_tree_assembly(assembly):  # noqa: F811
    p = assembly.cht
    assert "ISO-Flächen" in texts(find(p.tree, "Ergebnisse"))
    assert assembly.customize_tree({"heat": True, "contacts": True, "porous": True, "iso": False})
    inputs, results = texts(find(p.tree, "Dateneingabe")), texts(find(p.tree, "Ergebnisse"))
    i = inputs.index("Wärmequellen")
    assert {"Kontaktwiderstände", "Poröse Medien"} <= set(inputs) and inputs[i + 1:] and "ISO-Flächen" not in results


def test_customize_tree_single_fluid(window, tmp_path):  # noqa: F811
    from cfd_studio.app.config import load_settings

    group = window.tree._group_items["iso"]
    assert not group.isHidden()
    window.customize_tree({"iso": False})
    assert window.tree._group_items["iso"].isHidden()
    assert load_settings(tmp_path / "settings.json").tree_folders == {"iso": False}
    window.insert_feature("iso")
    assert not window.tree._group_items["iso"].isHidden()                       # mit Eintrag immer sichtbar


def test_project_menu_offers_customize(window):  # noqa: F811
    menu = window.tree.build_menu(window.tree.topLevelItem(0))
    assert "Baumstruktur anpassen …" in menu_texts(menu)


def test_dialog_lists_folders_of_the_mode(app):  # noqa: F811
    from cfd_studio.app.config import AppSettings
    from cfd_studio.ui.tree_folders import TreeFoldersDialog

    s = AppSettings(tree_folders={"heat": True})
    d = TreeFoldersDialog(s, True)
    assert d.boxes["heat"].isChecked() and not d.boxes["porous"].isChecked() and "surface" not in d.boxes
    e = TreeFoldersDialog(s, False)
    assert set(e.boxes) == {"surface", "iso", "trajectories", "xy", "point", "area", "volume"} and e.values()["surface"]
    d.deleteLater()
    e.deleteLater()
