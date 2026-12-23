"""Linke Spalte wie in SolidWorks Flow: Klick öffnet die Eigenschaften, ✓ übernimmt, ✗ stellt wieder her."""

from __future__ import annotations

import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")
from PySide6 import QtCore, QtTest  # noqa: E402

from cfd_studio.app.config import AppSettings  # noqa: E402
from cfd_studio.core import cht_project as cp  # noqa: E402
from cfd_studio.core import project_manager as pm  # noqa: E402
from cfd_studio.tests.test_gui import HW, STEP  # noqa: E402
from cfd_studio.tests.test_simulations import _geo  # noqa: E402
from cfd_studio.ui.cht_panel import ChtPanel  # noqa: E402
from cfd_studio.ui.main_window import PAGE_INDEX, MainWindow  # noqa: E402
from cfd_studio.ui.property_manager import CollapsibleGroup  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(app, tmp_path):
    w = MainWindow(AppSettings(), settings_file=tmp_path / "settings.json", backend_factory=lambda s: None,
                   hardware=HW)
    w.resize(1366, 768)
    w.show()
    w._load_project_into_ui(pm.create_project(tmp_path, "Bogen"))
    w.import_step(STEP)
    app.processEvents()
    yield w
    w.modified = False
    w.close()
    w.deleteLater()
    app.processEvents()


@pytest.fixture
def panel(app, tmp_path):
    p = ChtPanel(AppSettings(view3d="static"), lambda s: None)
    p.project = cp.create(tmp_path, "T")
    p.geo = _geo()
    p._load_into_ui()
    p._show_user_features = lambda: True
    p.resize(1366, 768)
    p.show()
    app.processEvents()
    yield p
    p.close()
    p.deleteLater()
    app.processEvents()


def items(tree):
    it = QtWidgets.QTreeWidgetItemIterator(tree)
    while it.value():
        yield it.value()
        it += 1


def find(tree, start):
    return next(i for i in items(tree) if i.text(0).startswith(start))


def click(tree, item):
    """Echter Mausklick auf den Text des Eintrags."""
    tree.scrollToItem(item)
    pos = tree.visualItemRect(item).center()
    QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.LeftButton, pos=pos)


def poke(root):
    """Jedes erreichbare Eingabefeld unter ``root`` verstellen."""
    n = 0
    for w in root.findChildren(QtWidgets.QWidget):
        if w.objectName() in ("pmGroup", "helpButton") or not w.isEnabledTo(root):
            continue
        if isinstance(w.parentWidget(), (QtWidgets.QComboBox, QtWidgets.QAbstractSpinBox)):
            continue
        if isinstance(w, QtWidgets.QComboBox) and w.count() > 1:
            w.setCurrentIndex((w.currentIndex() + 1) % w.count())
        elif isinstance(w, QtWidgets.QAbstractSpinBox):
            w.setValue(w.value() + w.singleStep() if w.value() < w.maximum() else w.minimum())
        elif isinstance(w, QtWidgets.QCheckBox):
            w.toggle()
        elif isinstance(w, QtWidgets.QLineEdit):
            w.setText(w.text() + "x")
            w.editingFinished.emit()
        else:
            continue
        n += 1
    return n


# ------------------------------------------------------------------ Umschalten
def test_mouse_click_opens_properties_and_check_returns_to_tree(window):
    bar = window.sidebar
    assert not bar.properties_visible() and window.tree.isVisible()
    click(window.tree, find(window.tree, "Vernetzung"))
    assert bar.properties_visible() and not window.tree.isVisible()
    assert window.pages.currentIndex() == PAGE_INDEX["mesh"] and bar.title.text() == "Vernetzung"
    window.mesh_panel.cells_per_d.setValue(11.0)
    bar.ok_btn.click()
    assert not bar.properties_visible() and window.tree.isVisible()
    assert window.mesh_panel.settings().cells_per_diameter == 11.0
    click(window.tree, find(window.tree, "Vernetzung"))               # derselbe Eintrag geht wieder auf
    assert bar.properties_visible()


def test_keyboard_and_code_keep_tree(window):
    window.tree.select_page("mesh")
    assert not window.sidebar.properties_visible()
    window.tree.setFocus()
    QtTest.QTest.keyClick(window.tree, QtCore.Qt.Key_Down)
    assert not window.sidebar.properties_visible()


def test_folders_and_runs_keep_tree(window, panel):
    panel.settings.tree_folders = {"sims": True}                # bei einer Simulation sonst nicht im Baum (Flow)
    panel._refresh_tree()
    for text in ("Dateneingabe", "Läufe", "Ergebnisse"):
        click(window.tree, find(window.tree, text))
        assert not window.sidebar.properties_visible(), text
    for text in ("Simulationen", "Dateneingabe", "Läufe", "Schnittdarstellungen", "Ergebnisse"):
        click(panel.tree, find(panel.tree, text))
        assert not panel.sidebar.properties_visible(), text


def test_enter_accepts_and_escape_discards(window):
    bar = window.sidebar
    click(window.tree, find(window.tree, "Vernetzung"))
    spin = window.mesh_panel.cells_per_d
    before = spin.value()
    spin.setFocus()
    spin.setValue(before + 3)
    QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Escape)
    assert not bar.properties_visible() and spin.value() == before
    click(window.tree, find(window.tree, "Vernetzung"))
    spin.setFocus()
    spin.setValue(before + 3)
    QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Return)
    assert not bar.properties_visible() and spin.value() == before + 3


def test_checkbox_toggles_visibility_without_opening(window):
    window.insert_feature("cut")
    window.sidebar.ok_btn.click()
    item = find(window.tree, "Schnittdarstellung 1")
    window.tree.scrollToItem(item)
    opt = QtWidgets.QStyleOptionViewItem()
    window.tree.initViewItemOption(opt)
    opt.rect = window.tree.visualItemRect(item)
    opt.features |= QtWidgets.QStyleOptionViewItem.HasCheckIndicator
    box = window.tree.style().subElementRect(QtWidgets.QStyle.SE_ItemViewItemCheckIndicator, opt, window.tree)
    QtTest.QTest.mouseClick(window.tree.viewport(), QtCore.Qt.LeftButton, pos=box.center())
    assert not window.project.result_features[0].visible
    assert not window.sidebar.properties_visible()


def test_properties_tab_without_entry_can_be_discarded(window):
    window.tree.select_page("solver")
    window.sidebar.tabs.button(1).click()
    assert window.sidebar.properties_visible() and window.sidebar.is_open()
    before = window.solver_panel.controls()
    window.solver_panel.max_iter.setValue(777)
    window.sidebar.cancel_btn.click()
    assert window.solver_panel.controls() == before


def test_peeking_at_tree_keeps_entry_open(window):
    click(window.tree, find(window.tree, "Rechensteuerung"))
    before = window.solver_panel.controls()
    window.solver_panel.max_iter.setValue(777)
    window.sidebar.tabs.button(0).click()
    assert window.tree.isVisible() and window.sidebar.is_open()
    window.sidebar.tabs.button(1).click()
    window.sidebar.cancel_btn.click()
    assert window.solver_panel.controls() == before


# --------------------------------------------------------------- ✗ je Seitenart
def single_state(w):
    return (w._physics_values(), w.mesh_panel.settings(), w.solver_panel.controls(),
            w.solver_panel.selected_profile(), w.geometry_panel.roles(), w.regions_panel.wall())


@pytest.mark.parametrize("key, text", [("geometry", "Geometrie"), ("physics", "Randbedingungen"),
                                       ("mesh", "Vernetzung"), ("solver", "Rechensteuerung"),
                                       ("regions", "Fluidteilräume")])
def test_cancel_restores_single_fluid_pages(window, key, text):
    before = single_state(window)
    window._set_modified(False)
    click(window.tree, find(window.tree, text))
    assert poke(window.pages.currentWidget().widget()) > 0
    assert single_state(window) != before
    window.sidebar.cancel_btn.click()
    assert single_state(window) == before
    assert not window.modified and not window.sidebar.properties_visible()


@pytest.mark.parametrize("key, text", [("geometry", "Geometrie"), ("fluids", "Fluidteilräume"),
                                       ("solids", "Festkörpermaterial"), ("mesh", "Vernetzung"), ("solver", "Rechensteuerung"),
                                       ("goals", "Ziele"), ("results", "Stromlinien")])
def test_cancel_restores_assembly_pages(panel, key, text):
    page = panel.pages.widget(panel.page_index[key]).widget()

    def state():
        return (panel.current_setup().to_dict(), panel.symmetry.currentData(), panel.ignore.text(),
                panel.view_combo.currentData(), panel.cut_pos.value())

    panel.settings.tree_folders = {"geometry": True, "solver": True}     # nicht in Flows Baum, über „Baum anpassen“
    panel._refresh_tree()
    click(panel.tree, find(panel.tree, text))
    assert panel.sidebar.properties_visible() and panel.pages.currentIndex() == panel.page_index[key]
    before = copy.deepcopy(state())
    assert poke(page) > 0
    assert state() != before
    panel.sidebar.cancel_btn.click()
    assert state() == before
    assert not panel.sidebar.properties_visible()


def test_cancel_restores_walls_and_local_meshes(panel):
    from cfd_studio.solver.cht_case import ChtLocalMesh

    panel.add_wall()
    panel.local_meshes.append(ChtLocalMesh("Lokal", ["body1"], surface_level=3))
    panel._local_changed()
    panel._refresh_tree()
    before = copy.deepcopy(panel.walls)
    click(panel.tree, find(panel.tree, "Wand 1"))
    poke(panel.wall_editor)
    panel.add_wall()
    assert panel.walls != before
    panel.sidebar.cancel_btn.click()
    assert panel.walls == before and panel.wall_list.count() == 1
    meshes = copy.deepcopy(panel.local_meshes)
    click(panel.tree, find(panel.tree, "Lokal"))
    panel.remove_local_mesh()
    assert not panel.local_meshes
    panel.sidebar.cancel_btn.click()
    assert panel.local_meshes == meshes and panel.local_list.count() == 1


def test_restore_survives_tree_rebuild_while_editing(panel):
    click(panel.tree, find(panel.tree, "Vernetzung"))
    before = panel.current_setup().to_dict()
    panel.cell.setValue(panel.cell.value() + 2)
    panel._refresh_tree_keep()                       # läuft sonst 400 ms nach jeder Eingabe
    assert panel.sidebar.properties_visible()
    panel.sidebar.cancel_btn.click()
    assert panel.current_setup().to_dict() == before


def test_cancel_restores_feature_and_removes_new_one(window, panel):
    window.insert_feature("cut")
    assert window.sidebar.properties_visible()
    window.sidebar.cancel_btn.click()                # neu eingefügt und verworfen
    assert window.project.result_features == []
    window.insert_feature("cut")
    window.sidebar.ok_btn.click()
    old = copy.deepcopy(window.project.result_features[0].to_dict())
    click(window.tree, find(window.tree, "Schnittdarstellung 1"))
    window.feature_editor.position.setValue(12)
    window.feature_editor.name.setText("Anders")
    window.feature_editor._commit()
    assert window.project.result_features[0].to_dict() != old
    window.sidebar.cancel_btn.click()
    assert window.project.result_features[0].to_dict() == old and find(window.tree, old["name"])

    f = panel.insert_feature("iso")
    panel.sidebar.ok_btn.click()
    old = copy.deepcopy(f.to_dict())
    click(panel.tree, find(panel.tree, f.name))
    panel.feature_editor.opacity.setValue(33)
    assert f.to_dict() != old
    panel.sidebar.cancel_btn.click()
    assert f.to_dict() == old and panel.project.result_features[0] == old


def test_new_wall_and_goal_can_be_discarded(panel):
    panel.insert_wall()
    assert panel.sidebar.properties_visible() and len(panel.walls) == 1
    panel.sidebar.cancel_btn.click()
    assert panel.walls == []
    n = len(panel.goals)
    panel.insert_goal()
    panel.sidebar.cancel_btn.click()
    assert len(panel.goals) == n


def test_import_makes_old_assignment_unrestorable(window):
    click(window.tree, find(window.tree, "Geometrie"))
    window._set_step(STEP, {1: "wall", 2: "outlet", 3: "wall", 4: "wall", 5: "inlet"})
    window.sidebar.cancel_btn.click()                # schließt nur
    assert window.geometry_panel.roles()[2] == "outlet"


# ------------------------------------------------------------------- Gruppen
def test_pages_are_split_into_collapsible_groups(window, panel):
    def titles(root):
        return [g.title() for g in root.findChildren(CollapsibleGroup)]

    assert titles(window.feature_editor) == [                  # je Art sichtbar, siehe test_result_pages
        "Auswahl", "Startpunkte", "Anzeige", "Darstellung", "Erscheinungsbild", "Zwangsbedingungen", "Konturen",
        "Isolinien", "Vektoren", "Stromlinien", "Optionen", "Bereichsausschnitt"]
    assert titles(window.physics_panel) == ["Fluid", "Einlass", "Strömungsmodell", "Wärmeübertragung"]
    assert "Globales Netz" in titles(panel.pages.widget(panel.page_index["mesh"]))
    walls = titles(panel.pages.widget(panel.page_index["walls"]))
    assert walls[:2] == ["Typ", "Thermodynamik"]
    click(window.tree, find(window.tree, "Randbedingungen"))
    g = window.physics_panel.findChildren(CollapsibleGroup)[0]
    assert window.physics_panel.fluid.isVisible()
    g.header.click()
    assert not window.physics_panel.fluid.isVisible() and not g.expanded()
    g.header.click()
    assert window.physics_panel.fluid.isVisible()


def test_header_help_opens_topic_of_page(window, monkeypatch):
    from cfd_studio.ui import help_window as hw

    shown = []
    monkeypatch.setattr(hw, "show_help", lambda topic=None, parent=None: shown.append(topic))
    click(window.tree, find(window.tree, "Vernetzung"))
    window.sidebar.help_btn.click()
    assert shown == [hw.context_topic("mesh", False)]


def test_growing_text_in_a_group_moves_the_rest_down(app):  # noqa: F811
    """Wird ein Text in einer Gruppe länger, rückt das Feld darunter nach (früher: überlappt)."""
    from PySide6 import QtWidgets as W

    from cfd_studio.ui.property_manager import group_page
    from cfd_studio.ui.widgets import heading

    page = W.QWidget()
    lay = W.QVBoxLayout(page)
    lay.addWidget(heading("Gruppe"))
    text, below = W.QLabel("kurz"), W.QPushButton("darunter")
    text.setWordWrap(True)
    lay.addWidget(text)
    lay.addWidget(below)
    group_page(page)
    area = W.QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(page)
    area.resize(300, 200)
    area.show()
    app.processEvents()
    text.setText("ein viel längerer Text " * 20)
    for _ in range(5):
        app.processEvents()
    assert text.height() >= text.heightForWidth(text.width()) and below.y() >= text.y() + text.height()
    area.close()
