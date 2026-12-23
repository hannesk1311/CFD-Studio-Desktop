"""Befehlsleiste wie in SolidWorks Flow: Überlauf, Auswahlmenüs, „Extras ▸ Flow Simulation“, Schnellzugriff."""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")
from PySide6 import QtCore, QtTest  # noqa: E402

from cfd_studio.tests.test_command_manager import assembly  # noqa: E402, F401
from cfd_studio.tests.test_property_manager import app, window  # noqa: E402, F401


@pytest.fixture(autouse=True)
def slot_errors(monkeypatch):
    """PySide meldet Fehler in Slots nur auf der Konsole – hier lassen sie den Test durchfallen."""
    errors: list = []
    monkeypatch.setattr(sys, "excepthook", lambda _type, value, _tb: errors.append(value))
    yield errors
    assert errors == []


def opened(menu):
    menu.aboutToShow.emit()
    return menu


def entries(menu) -> dict:
    return {a.text().replace("&", ""): a for a in menu.actions() if a.isVisible() and not a.isSeparator()}


def dropdown(w, key) -> dict:
    return entries(opened(w.commands.button(key).item.menu))


def walk(menu, depth=0):
    for a in entries(opened(menu)).values():
        if a.menu() is not None and depth < 3:
            walk(a.menu(), depth + 1)


def open_everything(w):
    for button in w.commands.ribbon.buttons.values():
        if button.item.menu is not None and button.wanted():
            walk(button.item.menu)
    walk(w.flow_commands.menus["extras"])


@pytest.mark.parametrize("width", [800, 1000, 1366, 1920])
def test_nothing_clipped(assembly, app, width):  # noqa: F811
    """Jeder Befehl steht ganz in der Leiste oder unter „Weitere“."""
    w = assembly
    w.resize(width, 800)
    app.processEvents()
    ribbon = w.commands.ribbon
    wanted = [b for b in ribbon.buttons.values() if b.wanted()]
    assert sorted(map(id, wanted)) == sorted(map(id, ribbon.placed + ribbon.overflowed))
    for b in ribbon.placed:
        assert not b.isHidden() and ribbon.rect().contains(b.geometry()), b.item.key
        assert b.width() >= b.hint(b.level)
    assert all(b.isHidden() for b in ribbon.overflowed)
    assert ribbon.more.isHidden() == (not ribbon.overflowed)
    if ribbon.overflowed:
        assert ribbon.rect().contains(ribbon.more.geometry())
    if width >= 1920:
        assert not ribbon.overflowed


def test_more_menu_reaches_the_rest(assembly, app):  # noqa: F811
    w = assembly
    w.resize(800, 800)
    app.processEvents()
    ribbon = w.commands.ribbon
    assert ribbon.overflowed
    for _ in range(2):                                   # zweimal: die gemeinsamen Aktionen bleiben heil
        ribbon.fill_more()
    listed = ribbon.more_menu.actions()
    assert len(listed) == len(ribbon.overflowed)
    for button, action in zip(ribbon.overflowed, listed):
        if button.item.menu is None:
            assert action is button.command or action == button.command
        else:
            assert action.menu() is not None and entries(opened(action.menu()))


@pytest.mark.parametrize("mode", ["single", "assembly"])
def test_menus_open_repeatedly(request, mode):
    w = request.getfixturevalue("window" if mode == "single" else "assembly")
    for _ in range(2):
        open_everything(w)
    # gemeinsame Aktionen dürfen beim Neuaufbau eines Menüs nicht verloren gehen
    assert w.act_view_tabs.text() and w.act_run.text() and w.insert_extras.goals.text()
    w._update_actions()


def test_dropdowns_assembly(assembly):  # noqa: F811
    w = assembly
    assert list(dropdown(w, "conditions")) == [
        "Strömungsöffnung …", "Drucköffnung …", "Wandbedingung …", "Fluidteilraum …", "Poröses Medium …",
        "Innenlüfter …", "Werkstoffe der Bauteile …"]
    assert list(dropdown(w, "sources")) == ["Oberflächenquelle (Wärmestrom) …",
                                            "Volumenquelle (Wärmequelle im Bauteil) …", "Feste Temperatur …"]
    assert {"Globale Ziele einfügen …", "Gleichungsziel einfügen …", "Standard-Ziele einfügen"} <= set(dropdown(w, "goals"))
    assert list(dropdown(w, "mesh")) == ["Globales Netz …", "Lokales Netz …", "Basisnetz anzeigen", "Netzvorschau im Schnitt …"]
    assert list(dropdown(w, "project")) == ["Einheiten …", "Modellneuaufbau", "Alle Beschreibungen anzeigen",
                                            "Vorlage erstellen …", "Projekt löschen …",
                                            "Projektverzeichnis öffnen"]
    assert list(dropdown(w, "display")) == ["Modellgeometrie", "Farblegende", "Globale Minimal-/Maximalwerte",
                                            "Transparenz", "Beschriftungen am Modell"]
    insert = list(dropdown(w, "insert"))
    assert insert.index("Schnittdarstellung") < insert.index("Punktparameter") < insert.index("XY-Diagramm") \
        < insert.index("Zieldarstellung") < insert.index("Bericht erstellen (PDF) …")
    assert {"Netzdarstellung", "Partikelstudie …", "Animation", "Ergebnisse exportieren"} <= set(insert)
    assert {"Deckel erstellen …", "Leckage suchen …", "Optionen …",
            "Ergebnisse für Simulation exportieren …"} <= set(dropdown(w, "tools"))


def test_single_fluid_has_no_assembly_entries(window):  # noqa: F811
    assert list(dropdown(window, "conditions")) == ["Randbedingung …", "Teilgebiet …", "Material …"]
    assert list(dropdown(window, "tools")) == ["Optionen …"]
    assert "Modellneuaufbau" not in dropdown(window, "project")
    assert "Kennlinie (Druckverlust über Volumenstrom) …" in dropdown(window, "solve")
    assert not window.flow_commands.components.isVisible()


def test_extras_flow_simulation(assembly):  # noqa: F811
    w = assembly
    extras = next(a.menu() for a in w.menuBar().actions() if a.text().replace("&", "") == "Extras")
    flow = entries(extras)["Flow Simulation"].menu()
    assert list(entries(opened(flow))) == [
        "Projekt", "Einfügen", "Allgemeine Einstellungen …", "Einheiten …", "Berechnungsraum …", "Globales Netz …",
        "Komponentensteuerung …", "Berechnungsoptionen …", "Berechnung", "Ergebnisse", "Werkzeuge"]
    project = list(entries(opened(entries(flow)["Projekt"].menu())))
    assert project == ["Neu …", "Assistent …", "Modellneuaufbau", "Alle Beschreibungen anzeigen",
                       "Basisnetz anzeigen", "Projekt klonen …", "Vorlage erstellen …", "Projekt löschen …",
                       "Projektverzeichnis öffnen"]
    insert = entries(opened(entries(flow)["Einfügen"].menu()))
    assert {"Bedingungen", "Quellen", "Ziele", "Netz", "Schnittdarstellung"} <= set(insert)


def test_surface_source_is_a_heat_flow_wall(assembly):  # noqa: F811
    p = assembly.cht
    dropdown(assembly, "sources")["Oberflächenquelle (Wärmestrom) …"].trigger()
    assert len(p.walls) == 1 and p.walls[0].kind == "heat_flow"
    assert p.pages.currentIndex() == p.page_index["walls"] and p.sidebar.properties_visible()


def test_volume_source_opens_heat_column(assembly):  # noqa: F811
    p = assembly.cht
    dropdown(assembly, "sources")["Volumenquelle (Wärmequelle im Bauteil) …"].trigger()
    assert p.pages.currentIndex() == p.page_index["solids"] and p.sidebar.properties_visible()
    assert p.solid_table.currentColumn() == 3


def test_domain_and_global_mesh_open_their_page(assembly):  # noqa: F811
    w, p = assembly, assembly.cht
    for command, page in ((w.flow_commands.domain, "domain"), (w.flow_commands.global_mesh, "mesh")):
        assert command.isEnabled()
        command.trigger()
        assert p.sidebar.properties_visible() and p.pages.currentIndex() == p.page_index[page], page
        p.sidebar.ok_btn.click()


def test_domain_and_global_mesh_single_fluid(window):  # noqa: F811
    from cfd_studio.ui.main_window import PAGE_INDEX

    for command, page in ((window.flow_commands.domain, "domain"), (window.flow_commands.global_mesh, "mesh")):
        command.trigger()
        assert window.pages.currentIndex() == PAGE_INDEX[page], page
        window.sidebar.ok_btn.click()


def test_descriptions_switch_the_callouts(window):  # noqa: F811
    button = window.view3d.callouts_btn
    command = window.flow_commands.callouts
    window._update_actions()
    assert command.isChecked() == button.isChecked() is True
    command.trigger()
    assert not button.isChecked()
    command.trigger()
    assert button.isChecked()


def test_transparency_of_the_model(assembly):  # noqa: F811
    p = assembly.cht
    p.view3d.mode = "geometry"
    dropdown(assembly, "display")["Transparenz"].trigger()
    assert p.transparent_bodies == {b.key for b in p.geo.bodies}
    action = dropdown(assembly, "display")["Transparenz"]
    assert action.isChecked()
    action.trigger()
    assert not p.transparent_bodies


def test_hidden_legend_stays_hidden(assembly):  # noqa: F811
    w = assembly
    view = w.cht.view3d
    view._add_colorbar()
    view.colorbars[0].show()
    view.colorbars[0].field = "T"
    view.mode = "result"
    dropdown(w, "display")["Farblegende"].trigger()
    assert view.colorbars[0].isHidden()
    assert view.probe.keys() == ["T"]                    # Sonde und Min/Max bleiben bei der gezeigten Größe
    view.colorbars[0].show()                             # jedes Zeichnen zeigt sie wieder …
    view.scale_shown.emit()
    assert view.colorbars[0].isHidden()                  # … und sie wird gleich wieder ausgeblendet
    action = dropdown(w, "display")["Farblegende"]
    assert action.isEnabled() and not action.isChecked()


def test_runs_are_listed_under_results(assembly, monkeypatch):  # noqa: F811
    w = assembly
    name = w.cht.project.new_run_dir().name
    shown = []
    monkeypatch.setattr(w.cht.project, "runs_of", lambda sim=None: [name])
    monkeypatch.setattr(w.cht, "show_run", shown.append)
    dropdown(w, "results")[f"Lauf „{name}“ anzeigen"].trigger()
    assert shown == [name]


def test_cancel_only_while_computing(assembly, monkeypatch):  # noqa: F811
    w = assembly
    button = w.commands.button("cancel")
    assert button.isHidden()
    monkeypatch.setattr(w, "_busy", lambda: True)
    w._update_actions()
    assert button.wanted() and button.isEnabled()
    assert w.commands.button("solve").isEnabled()
    assert all(w.commands.button(k).isEnabled() for k in ("insert", "display", "probes"))
    assert not w.commands.button("conditions").isEnabled()


def test_units_open_the_settings(window, monkeypatch):  # noqa: F811
    from cfd_studio.ui.settings_dialog import SettingsDialog

    seen = []
    monkeypatch.setattr(SettingsDialog, "exec", lambda dlg: seen.append(dlg.focusWidget() is dlg.unit_preset) or 0)
    window.flow_commands.units.trigger()
    window.act_settings.trigger()
    assert seen == [True, False]


def test_save_image_button_is_split(assembly, app, monkeypatch):  # noqa: F811
    """Oben speichern, am Pfeil die Auswahl."""
    w = assembly
    w.resize(1920, 800)
    app.processEvents()
    button = w.commands.button("image")
    saved, popped = [], []
    monkeypatch.setattr(w.cht.view3d, "save_image", lambda *a: saved.append(True))
    monkeypatch.setattr(button, "showMenu", lambda: popped.append(True))
    w._update_actions()
    QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton, pos=QtCore.QPoint(button.width() // 2, 12))
    assert saved == [True] and not popped
    QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton, pos=button.arrow_rect().center())
    assert saved == [True] and popped == [True]
    assert list(dropdown(w, "image")) == ["Bild speichern …", "Für Bericht festhalten", "Bilder für den Bericht …"]


def test_quick_access_in_the_menu_bar(window):  # noqa: F811
    bar = window.menuBar().cornerWidget()
    assert bar is not None
    shown = [b.defaultAction() for b in bar.findChildren(QtWidgets.QToolButton)]
    assert shown == [window.act_new, window.act_open, window.act_save, window.act_import, window.act_report]
    assert not any(a.icon().isNull() for a in shown)
