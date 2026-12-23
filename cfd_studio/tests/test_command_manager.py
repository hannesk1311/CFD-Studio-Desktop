"""Befehlsleiste „Flow Simulation“: beide Betriebsarten, Reihenfolge wie in Flow, nichts dauerhaft grau."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")
from PySide6 import QtCore  # noqa: E402

from cfd_studio.core import project_manager as pm  # noqa: E402
from cfd_studio.tests.test_gui import STEP  # noqa: E402
from cfd_studio.tests.test_property_manager import app, window  # noqa: E402, F401
from cfd_studio.tests.test_simulations import _geo  # noqa: E402


@pytest.fixture
def assembly(window, tmp_path, app):  # noqa: F811
    project = pm.create_project(tmp_path / "bg", "Baugruppe")
    project.analysis = "assembly"
    pm.save_project(project)
    window._load_project_into_ui(project)
    window.cht.geo = _geo()
    window.cht._load_into_ui()
    window.cht._show_user_features = lambda: True
    app.processEvents()
    return window


def wanted(w):
    """Schlüssel der Knöpfe, die in dieser Betriebsart in der Leiste stehen (Reihenfolge wie angezeigt)."""
    return [key for key, b in w.commands.ribbon.buttons.items() if b.wanted()]


FLOW_ORDER = ["assistant", "new", "clone", "general", "components", "domain", "project", "conditions", "sources",
              "goals", "mesh", "run", "batch", "solve", "results", "insert", "display", "probes", "image", "check",
              "database", "tools"]


def test_one_tab_and_shared_actions(window):  # noqa: F811
    c = window.commands
    assert [c.tab_bar.tabText(i) for i in range(c.tab_bar.count())] == ["Flow Simulation"]
    assert c.button("run").command is window.act_run and window.act_run.shortcut().toString() == "F5"
    assert window.act_run in window.m_run.actions()


def test_order_as_in_flow(assembly):
    assert wanted(assembly) == FLOW_ORDER


def test_button_follows_its_action(assembly):
    w = assembly
    button = w.commands.button("batch")
    w.act_batch.setEnabled(False)
    assert not button.isEnabled()
    w.act_batch.setEnabled(True)
    w.act_batch.setVisible(False)
    assert button.isHidden() and "batch" not in wanted(w)
    w.act_batch.setVisible(True)
    assert "batch" in wanted(w)


def test_nothing_permanently_grey(assembly):
    """Baugruppe mit einem Lauf: jeder Knopf der Leiste geht."""
    w = assembly
    assert not any(a.isEnabled() for a in w.act_insert.values())          # noch kein Lauf
    run = w.cht.project.new_run_dir()
    run.mkdir(parents=True, exist_ok=True)
    w.cht.current_run = run.name
    w._update_actions()
    grey = [key for key in wanted(w) if not w.commands.button(key).isEnabled()]
    assert grey == []
    assert w.act_param.isVisible() and w.act_fem.isVisible() and not w.act_curve.isVisible()


def test_single_fluid_hides_assembly_commands(window):  # noqa: F811
    assert not window.act_fem.isVisible() and not window.act_input["goal"].isVisible()
    assert window.act_curve.isVisible()
    assert wanted(window) == [k for k in FLOW_ORDER if k not in ("components", "sources", "goals", "check")]
    grey = [key for key in wanted(window) if not window.commands.button(key).isEnabled()]
    assert grey == []


def test_insert_feature_reaches_assembly(assembly):
    w = assembly
    n = len(w.project.result_features)
    w.act_insert["cut"].setEnabled(True)
    w.act_insert["cut"].trigger()
    assert len(w.cht.features()) == 1 and len(w.project.result_features) == n
    assert w.cht.sidebar.properties_visible()


def test_input_commands_open_matching_page(assembly):
    w, p = assembly, assembly.cht
    for key, page in (("region", "fluids"), ("material", "solids"), ("goal", "goals")):
        w.act_input[key].trigger()
        assert p.sidebar.properties_visible() and p.pages.currentIndex() == p.page_index[page], key
        p.sidebar.ok_btn.click()
    choices = {text: fn for text, _sym, fn in p.boundary_choices()}
    assert list(choices) == ["Strömungsöffnung …", "Drucköffnung …", "Wandbedingung …"]
    choices["Drucköffnung …"]()
    assert p.pages.currentIndex() == p.page_index["boundary"] and p.boundary_page.ptype() == "pressure"
    assert p.sidebar.title.text() == "Drucköffnung"
    p.sidebar.ok_btn.click()
    choices["Wandbedingung …"]()
    assert len(p.walls) == 1 and p.pages.currentIndex() == p.page_index["walls"]


def test_single_fluid_input_commands(window):  # noqa: F811
    from cfd_studio.ui.main_window import PAGE_INDEX

    for key, page in (("region", "regions"), ("material", "physics"), ("boundary", "geometry")):
        window.act_input[key].trigger()
        assert window.sidebar.properties_visible() and window.pages.currentIndex() == PAGE_INDEX[page], key
        window.sidebar.ok_btn.click()


def test_ribbon_follows_the_mode(assembly, tmp_path):
    w = assembly
    assert "goals" in wanted(w)
    w._load_project_into_ui(pm.create_project(tmp_path, "Neu"))           # zurück zu einem Fluid
    assert "goals" not in wanted(w) and w.commands.button("goals").isHidden()
    assert not w.commands.button("conditions").isEnabled()               # noch keine Geometrie
    w.import_step(STEP)
    assert w.commands.button("conditions").isEnabled()


def test_assembly_callouts_follow_selection(assembly):
    """Fahnen nennen die Werte; ein Klick auf den Einlass im Baum hebt genau seine Fahne hervor."""
    p = assembly.cht
    for col, (a, b) in enumerate((("Abgas_ein", "Abgas_aus"), ("Wasser_ein", "Wasser_aus"))):
        p._set_opening(col, 2, a)
        p._set_opening(col, 3, b)
    p.add_wall()
    p.walls[0].targets = ["body1__aussen"]
    names = [o.patch for f in p.geo.fluids for o in f.openings] + p.walls[0].targets
    out = p._callouts_of(names, p.current_setup())
    texts = [t for t, _k, _s in out.values()]
    assert sum(t.startswith("Einlass ") for t in texts) == 2 and any(t.startswith("Wand 1\n") for t in texts)
    f = p.current_setup().fluids[0]
    p._selection = ("patch", p._opening_patch(f.key, f.inlet))
    strong = [t for t, _k, s in p._callouts_of(names, p.current_setup()).values() if s]
    assert len(strong) == 1 and strong[0].startswith(f"Einlass {f.name}\n") and "°C" in strong[0]
    p.view3d.mode = "geometry"
    netz = next(i for i in p.tree.findItems("Vernetzung", QtCore.Qt.MatchRecursive) if i.data(0, p.ROLE)[0] == "mesh")
    p._on_tree_item(netz)                                     # andere Seite: Randbedingung nicht mehr hervorgehoben
    assert p._selection is None
