"""Analysebaum wie in SolidWorks Flow: Gliederung, Warnsymbole, einheitliches Kontextmenü."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")
from PySide6 import QtCore, QtTest  # noqa: E402

from cfd_studio.tests.test_command_manager import assembly  # noqa: E402, F401
from cfd_studio.tests.test_property_manager import app, window  # noqa: E402, F401
from cfd_studio.ui.icons import icon  # noqa: E402


def children(item):
    return [item.child(i) for i in range(item.childCount())]


def find(tree, start):
    it = QtWidgets.QTreeWidgetItemIterator(tree)
    while it.value():
        if it.value().text(0).startswith(start):
            return it.value()
        it += 1
    raise AssertionError(start)


def menu_texts(menu):
    return [a.text() for a in menu.actions() if not a.isSeparator()]


def is_warn(item):
    return item.icon(0).cacheKey() == icon("warn").cacheKey()


def test_assembly_order(assembly):  # noqa: F811
    tree = assembly.cht.tree
    assert [c.text(0) for c in children(find(tree, "Dateneingabe"))] == [          # ohne STEP-Datei: mit Geometrie
        "Berechnungsraum", "Geometrie", "Fluidteilräume", "Festkörpermaterial", "Randbedingungen", "Ziele",
        "Vernetzung"]
    assert [c.text(0) for c in children(find(tree, "Ergebnisse"))] == [
        "Vernetzung", "Schnittdarstellungen", "Oberflächendarstellungen", "ISO-Flächen", "Stromlinien",
        "Partikelstudien", "Punktparameter", "Oberflächenparameter", "Volumenparameter", "XY-Darstellungen",
        "Zieldarstellungen", "Bericht", "Animationen", "Export", "Kennwerte und Diagramme", "Läufe"]


def test_single_fluid_order(window):  # noqa: F811
    t = window.tree
    assert [c.text(0) for c in children(find(t, "Dateneingabe"))] == [
        "Berechnungsraum", "Geometrie", "Fluidteilräume", "Randbedingungen", "Vernetzung", "Rechensteuerung"]
    fluid = children(t._page_items["regions"])
    assert len(fluid) == 1 and fluid[0].text(0).startswith("Fluid: ")
    t.setCurrentItem(fluid[0])
    window._open_item(fluid[0])
    from cfd_studio.ui.main_window import PAGE_INDEX
    assert window.pages.currentIndex() == PAGE_INDEX["physics"]


def test_missing_boundary_has_warning(assembly, window):  # noqa: F811
    p = assembly.cht
    p.fluid_table.cellWidget(2, 0).setCurrentIndex(0)
    if p.fluid_table.cellWidget(2, 0).currentData():
        pytest.skip("keine Auswahl „nicht gewählt“")
    p._refresh_tree()
    item = find(p.tree, "Einlass")
    assert "nicht gewählt" in item.text(0) and is_warn(item)
    assert item.data(0, p.ROLE + 1) == "inlet"                       # Art des Eintrags bleibt erkennbar


def test_single_fluid_missing_outlet_has_warning(window):  # noqa: F811
    roles = {t: r for t, r in window.geometry_panel.roles().items() if r != "outlet"}
    window.geometry_panel.set_roles(roles)
    window._on_changed()
    item = find(window.tree, "Auslass")
    assert "nicht gewählt" in item.text(0) and is_warn(item)
    window.tree.setCurrentItem(item)
    window._open_item(item)
    from cfd_studio.ui.main_window import PAGE_INDEX
    assert window.pages.currentIndex() == PAGE_INDEX["geometry"]


def test_opening_opens_boundary_page(assembly):  # noqa: F811
    """Einlass öffnen: die Seite „Randbedingung“ wie in Flow; der Ordner zeigt die ganze Fluidtabelle."""
    p = assembly.cht
    t = p.fluid_table
    item = find(p.tree, "Einlass " + p._goal_fluids()[1])
    p.tree.setCurrentItem(item)
    p._open_item(item)
    assert p.pages.currentIndex() == p.page_index["boundary"] and p.boundary_page.ptype() == "flow"
    p._open_item(find(p.tree, "Auslass " + p._goal_fluids()[1]))
    assert p.boundary_page.ptype() == "pressure"
    p.sidebar.ok_btn.click()
    folder = find(p.tree, "Randbedingungen")
    p.tree.setCurrentItem(folder)
    p._open_item(folder)
    assert not any(t.isColumnHidden(c) for c in range(2)) and not any(t.isRowHidden(r) for r in range(t.rowCount()))


def test_uniform_menu_and_actions(assembly):  # noqa: F811
    p = assembly.cht
    p.add_wall()
    p.goals = []
    p.add_goal()
    p.insert_feature("cut")
    p._refresh_tree()
    for start in ("Wand 1", p.goals[0].name, p.features()[0].name):
        texts = menu_texts(p.build_tree_menu(find(p.tree, start)))
        assert texts[:1] == ["Definition bearbeiten …"], start
        assert [t for t in texts if t in ("Umbenennen …", "Duplizieren", "Löschen")] == [
            "Umbenennen …", "Duplizieren", "Löschen"], start
    assert "Ausblenden" in menu_texts(p.build_tree_menu(find(p.tree, p.features()[0].name)))
    for folder, text in (("Randbedingungen", "Randbedingung einfügen"), ("Ziele", "Globale Ziele einfügen …"),
                         ("Vernetzung", "Lokales Netz einfügen …")):
        assert text in menu_texts(p.build_tree_menu(find(p.tree, folder))), folder

    assert p.rename_entry(find(p.tree, "Wand 1"), "Mantel") and p.walls[0].name == "Mantel"
    wall = find(p.tree, "Mantel")
    targets = list(p.walls[0].targets)
    p.duplicate_entry(wall)
    assert len(p.walls) == 2 and p.walls[1].name != "Mantel"
    assert p.walls[0].targets == targets and p.walls[1].targets == []     # keine Fläche doppelt belegt
    assert p.sidebar.properties_visible()
    p.sidebar.cancel_btn.click()
    assert len(p.walls) == 1

    assert p.rename_entry(find(p.tree, p.goals[0].name), "dp heiß") and p.goals[0].name == "dp heiß"
    assert p.rename_entry(find(p.tree, p.features()[0].name), "Mitte") and p.features()[0].name == "Mitte"
    p.duplicate_entry(find(p.tree, "Mitte"))
    assert len(p.features()) == 2
    fluid = p._goal_fluids()[0]
    assert p.rename_entry(next(i for i in children(find(p.tree, "Fluidteilräume"))
                               if i.text(0).startswith(fluid)), "rauchgas")
    assert p._goal_fluids()[0] == "rauchgas" and find(p.tree, "rauchgas")


def test_delete_and_rename_keys(assembly, monkeypatch):  # noqa: F811
    p = assembly.cht
    p.add_wall()
    p._refresh_tree()
    p.sidebar.show_tree()
    p.tree.setCurrentItem(find(p.tree, "Wand 1"))
    p.tree.setFocus()
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", lambda *a, **k: ("Deckel", True))
    QtTest.QTest.keyClick(p.tree, QtCore.Qt.Key_F2)
    assert p.walls[0].name == "Deckel"
    p.tree.setCurrentItem(find(p.tree, "Deckel"))
    QtTest.QTest.keyClick(p.tree, QtCore.Qt.Key_Delete)
    assert p.walls == []
    p.tree.setCurrentItem(find(p.tree, "Geometrie"))
    QtTest.QTest.keyClick(p.tree, QtCore.Qt.Key_Delete)                  # Ordner lassen sich nicht löschen
    assert find(p.tree, "Geometrie")


def test_single_fluid_menu(window):  # noqa: F811
    w = window
    w.insert_feature("cut")
    w.sidebar.show_tree()
    item = find(w.tree, w.project.result_features[0].name)
    assert menu_texts(w.tree.build_menu(item))[:2] == ["Definition bearbeiten …", "Umbenennen …"]
    assert {"Duplizieren", "Löschen", "Ausblenden"} <= set(menu_texts(w.tree.build_menu(item)))
    for page in ("geometry", "regions", "physics", "mesh", "solver"):
        assert "Definition bearbeiten …" in menu_texts(w.tree.build_menu(w.tree._page_items[page])), page


def test_result_mesh_entry(assembly, monkeypatch):  # noqa: F811
    p = assembly.cht
    calls = []
    monkeypatch.setattr(p, "show_mesh", lambda *a, **k: calls.append(1))
    item = next(c for c in children(find(p.tree, "Ergebnisse")) if c.text(0) == "Vernetzung")
    monkeypatch.setattr(p, "_mesh_ready", lambda: True)
    p.tree.setCurrentItem(item)
    assert calls == [1]
    p._open_item(item)
    assert not p.sidebar.properties_visible()
