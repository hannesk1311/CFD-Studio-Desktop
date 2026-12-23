"""Kontextmenüs wie in SolidWorks Flow: Rechtsklick auf den Projektnamen und auf den Ordner „Ziele“."""

from __future__ import annotations

from PySide6.QtWidgets import QMenu, QMessageBox

from cfd_studio.solver.goals import OPENING_QUANTITIES, QUANTITIES, ChtGoal
from cfd_studio.ui.boundary_page import opening_goal_name

# Rechtsklick auf den Projektnamen (None: Trennlinie)
PROJECT_ACTIONS = (("run", "Ausführen …"), ("study", "Neue parametrische Studie …"), ("clone", "Projekt klonen …"),
                   ("template", "Vorlage erstellen …"), ("delete", "Projekt löschen …"),
                   ("folder", "Projektverzeichnis öffnen"), None,
                   ("base_mesh", "Basisnetz anzeigen"), None,
                   ("general", "Allgemeine Einstellungen …"), ("tree", "Baumstruktur anpassen …"))


def fill_project_menu(menu: QMenu, emit, state=None) -> None:
    """``emit(Schlüssel)`` führt aus; ``state(Schlüssel)`` liefert (bedienbar, angehakt oder None)."""
    for entry in PROJECT_ACTIONS:
        if entry is None:
            menu.addSeparator()
            continue
        key, text = entry
        action = menu.addAction(text)
        enabled, checked = state(key) if state is not None else (True, None)
        if key == "base_mesh":
            action.setCheckable(True)
            action.setChecked(bool(checked))
        action.setEnabled(enabled)
        action.triggered.connect(lambda *_, k=key: emit(k))


# ---------------------------------------------------------------- Ordner „Ziele“ (Baugruppe)
def _openings(panel) -> list[tuple[str, str]]:
    """(Fluidname, Öffnungsname) aller Öffnungen."""
    if panel.geo is None:
        return []
    names = {f.key: f.name for f in panel.current_setup().fluids}
    return [(names[f.key], o.name) for f in panel.geo.fluids if f.key in names for o in f.openings]


def _add_opening_goal(panel, fluid: str, opening: str, quantity: str) -> None:
    title = opening_goal_name(panel.current_setup(), panel.goals, fluid, opening, quantity)
    panel.goals.append(ChtGoal(title, fluid, quantity, convergence=QUANTITIES[quantity][2], opening=opening))
    _goals_changed(panel)


def _goals_changed(panel) -> None:
    panel._fill_goal_table()
    panel.select_page("goals")
    panel._tree_timer.stop()
    panel._refresh_tree_keep()


def _delete_all(panel) -> None:
    count = len(panel.goals) + len(panel.equations)
    answer = QMessageBox.question(panel, "CFD Studio", f"Alle Ziele ({count}) löschen?",
                                  QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
    if answer != QMessageBox.Yes:
        return
    panel.sidebar.show_tree()
    panel.goals, panel.equations = [], []
    _goals_changed(panel)


GOAL_ORDERS = (("chrono", "Chronologisch"), ("alpha", "Alphabetisch"))


def _set_goal_order(panel, order: str) -> None:
    panel.settings.goal_order = order
    panel._refresh_tree_keep()
    panel.goal_order_changed.emit(order)


def fill_goal_menu(panel, menu: QMenu, folder: bool) -> None:
    """Ziele einfügen wie in Flow; ``folder``: Rechtsklick auf den Ordner selbst (dann auch „Alle löschen“)."""
    ready = panel.geo is not None
    menu.addAction("Globale Ziele einfügen …", panel.insert_goal).setEnabled(ready)
    surface = menu.addMenu("Oberflächenziele einfügen")
    openings = _openings(panel)
    surface.setEnabled(bool(openings))
    for fluid, opening in openings:
        sub = surface.addMenu(f"{opening} ({fluid})")
        used = {g.quantity for g in panel.goals if (g.fluid, g.opening) == (fluid, opening)}
        for quantity, text in OPENING_QUANTITIES.items():
            action = sub.addAction(text)
            action.setEnabled(quantity not in used)
            action.triggered.connect(
                lambda *_, f=fluid, o=opening, q=quantity: _add_opening_goal(panel, f, o, q))
    menu.addAction("Gleichungsziel einfügen …", panel.insert_equation).setEnabled(ready and bool(panel.goals))
    menu.addAction("Standard-Ziele einfügen", panel.default_goals).setEnabled(ready)
    if folder:
        menu.addSeparator()
        action = menu.addAction("Alle löschen")
        action.setEnabled(bool(panel.goals or panel.equations) and not panel._busy())
        action.triggered.connect(lambda *_: _delete_all(panel))
        order = menu.addMenu("Baumstrukturordnung")
        for key, text in GOAL_ORDERS:
            a = order.addAction(text)
            a.setCheckable(True)
            a.setChecked(panel.settings.goal_order == key)
            a.triggered.connect(lambda *_, k=key: _set_goal_order(panel, k))


__all__ = ["PROJECT_ACTIONS", "fill_goal_menu", "fill_project_menu"]
