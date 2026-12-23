"""Analysebaum (links oben) nach dem Vorbild des SolidWorks-Flow-Analysebaums.

::

    Projekt
    ├─ Dateneingabe
    │   ├─ Berechnungsraum
    │   ├─ Geometrie
    │   ├─ Fluidteilräume
    │   ├─ Randbedingungen
    │   ├─ Netz
    │   └─ Rechensteuerung
    └─ Ergebnisse
        ├─ Läufe                      (je Lauf ein Eintrag, Klick = laden)
        ├─ Schnittdarstellungen       (Rechtsklick → Einfügen …)
        ├─ Oberflächendarstellungen
        ├─ ISO-Flächen
        ├─ Stromlinien
        └─ Kennwerte und Diagramme

Ergebnis-Objekte haben ein Häkchen für die Sichtbarkeit; ein Klick öffnet
ihre Eigenschaften anstelle des Baums.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QMenu, QTreeWidget, QTreeWidgetItem

from cfd_studio.core.project_manager import Project
from cfd_studio.postprocessing.features import GROUP_LABELS, KINDS
from cfd_studio.ui.icons import icon
from cfd_studio.ui.project_menu import fill_project_menu

PAGE_ROLE = Qt.UserRole
RUN_ROLE = Qt.UserRole + 1
FEATURE_ROLE = Qt.UserRole + 2     # Index in Project.result_features
GROUP_ROLE = Qt.UserRole + 3       # Art der Ergebnis-Objekte (cut, surface …)
ACTION_ROLE = Qt.UserRole + 5      # Eintrag, der etwas auslöst (Doppelklick oder Kontextmenü), z. B. „report“
INPUT_ROLE = Qt.UserRole + 4       # (Seite, Nutzdaten) eines Eingabe-Eintrags (Randbedingung, lokales Netz …)

EXPORT_ACTIONS = (("excel", "Ergebnisse als Excel …"), ("image", "Bild der Ansicht …"))
ACTION_TEXTS = {"report": "Bericht erstellen …", "mesh": "Netz zeigen", "particles": "Partikelstudie …",
                "excel": "Als Excel speichern …", "image": "Bild speichern …"}
INPUT_PAGES = [
    ("domain", "Berechnungsraum"),
    ("geometry", "Geometrie"),
    ("regions", "Fluidteilräume"),
    ("physics", "Randbedingungen"),
    ("mesh", "Vernetzung"),
    ("solver", "Rechensteuerung"),
]
STATUS_LABELS = {
    "converged": "konvergiert", "goal_converged": "Zielgröße stabil", "max_iterations": "Iterationsgrenze", "user_stopped": "abgebrochen (gespeichert)",
    "diverged": "divergiert", "failed": "Fehler", "cancelled": "abgebrochen", "blocked": "blockiert",
    "running": "läuft", "created": "angelegt", "independent": "netzunabhängig", "dependent": "netzabhängig",
    "curve": "Kennlinie", "curve_incomplete": "Kennlinie unvollständig", "hx": "Wärmetauscher",
}
PAGES = INPUT_PAGES + [("results", "Läufe"), ("values", "Kennwerte und Diagramme")]


ICON_OF = {"domain": "domain", "geometry": "geometry", "regions": "regions", "physics": "physics", "mesh": "mesh",
           "solver": "solver", "results": "runs", "values": "values", "cut": "cut", "surface": "surface",
           "iso": "iso", "trajectories": "trajectories", "xy": "xy", "point": "point", "area": "area",
           "volume": "volume", "report": "report", "particles": "trajectories", "excel": "report",
           "image": "image"}


def _entry_icon(page: str, text: str, payload) -> str:
    if page == "physics":
        return "inlet" if text.startswith("Einlass") else "outlet" if text.startswith("Auslass") else "wall"
    if page == "mesh":
        return "mesh" if payload == "global" else "refine"
    return ICON_OF.get(page, "")


class ProjectPanel(QTreeWidget):
    page_selected = Signal(str)       # Seitenschlüssel
    project_action = Signal(str)      # Schlüssel aus PROJECT_ACTIONS
    run_selected = Signal(str)        # Name des Laufs
    delete_requested = Signal(str)    # Lauf löschen
    folder_requested = Signal(str)    # Ordner des Laufs öffnen
    note_requested = Signal(str)      # Notiz bearbeiten
    feature_selected = Signal(int)    # Ergebnis-Objekt gewählt (Index)
    feature_toggled = Signal(int, bool)
    feature_insert = Signal(str)      # neues Ergebnis-Objekt dieser Art
    feature_delete = Signal(int)
    feature_duplicate = Signal(int)
    input_selected = Signal(str, object)    # Eingabe-Eintrag gewählt: Seite, Nutzdaten
    report_requested = Signal()             # „Bericht“ angeklickt
    action_requested = Signal(str)          # „mesh“, „particles“, „excel“, „image“
    domain_box_changed = Signal(bool)       # Quader des Rechengebiets zeigen oder nicht
    input_insert = Signal(str, str)         # Seite, Art (z. B. ("mesh", "box") → lokales Netz einfügen)
    input_edit = Signal(str, object)        # Dialog des Eintrags öffnen (lokales Netz)
    project_state = None                    # Schlüssel → (bedienbar, angehakt); setzt das Hauptfenster
    input_delete = Signal(str, object)      # Eintrag löschen (lokales Netz)
    edit_requested = Signal(object)         # „Definition bearbeiten“: Eintrag, dessen Eigenschaften aufgehen
    rename_requested = Signal()             # F2: Namen des gewählten Objekts bearbeiten

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setMinimumWidth(200)
        self.itemSelectionChanged.connect(self._on_selection)
        self.itemChanged.connect(self._on_item_changed)
        self.itemDoubleClicked.connect(lambda item, _c: self._trigger(item.data(0, ACTION_ROLE)))
        self._results_item: QTreeWidgetItem | None = None
        self._page_items: dict[str, QTreeWidgetItem] = {}
        self._group_items: dict[str, QTreeWidgetItem] = {}
        self._labels: dict[str, tuple[str, str]] = {}
        self.hide_empty: set[str] = set()       # „Baumstruktur anpassen“: Arten, deren leerer Ordner nicht zu sehen ist
        self.domain_box = True                  # Text im Kontextmenü des Rechengebiets
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)

    # ------------------------------------------------------------------ Aufbau
    def set_project(self, project: Project) -> None:
        self.blockSignals(True)
        self.clear()
        root = QTreeWidgetItem([project.name])
        root.setIcon(0, icon("project"))
        root.setToolTip(0, project.comment or project.name)
        root.setFlags(root.flags() & ~Qt.ItemIsSelectable)
        self.addTopLevelItem(root)
        self._page_items, self._group_items, self._labels = {}, {}, {}
        inputs = QTreeWidgetItem(["Dateneingabe"])
        inputs.setIcon(0, icon("inputs"))
        inputs.setFlags(inputs.flags() & ~Qt.ItemIsSelectable)
        root.addChild(inputs)
        for key, label in INPUT_PAGES:
            self._page_items[key] = self._child(inputs, label, PAGE_ROLE, key)
        results = QTreeWidgetItem(["Ergebnisse"])
        results.setIcon(0, icon("results"))
        results.setFlags(results.flags() & ~Qt.ItemIsSelectable)
        root.addChild(results)
        self._results_item = self._page_items["results"] = self._child(results, "Läufe", PAGE_ROLE, "results")
        for run in project.runs:
            self._add_run_item(run.name, run.status, run.note)
        for kind, label in GROUP_LABELS.items():
            self._group_items[kind] = self._child(results, label, GROUP_ROLE, kind)
        self._child(results, "Vernetzung", ACTION_ROLE, "mesh")
        self._child(results, "Partikelstudien", ACTION_ROLE, "particles")
        self._child(results, "Bericht", ACTION_ROLE, "report")
        export = QTreeWidgetItem(["Export"])
        export.setIcon(0, icon("report"))
        export.setFlags(export.flags() & ~Qt.ItemIsSelectable)
        results.addChild(export)
        for key, label in EXPORT_ACTIONS:
            self._child(export, label, ACTION_ROLE, key)
        self._page_items["values"] = self._child(results, "Kennwerte und Diagramme", PAGE_ROLE, "values")
        self.set_features(project.result_features)
        self.expandAll()
        self.blockSignals(False)
        self.select_page("geometry")

    @staticmethod
    def _child(parent: QTreeWidgetItem, text: str, role, value) -> QTreeWidgetItem:
        item = QTreeWidgetItem([text])
        item.setIcon(0, icon(ICON_OF.get(value, "")))
        item.setData(0, role, value)
        parent.addChild(item)
        return item

    def set_features(self, features: list) -> None:
        """Ergebnis-Objekte unter ihren Gruppen anzeigen (mit Sichtbarkeits-Häkchen)."""
        blocked = self.blockSignals(True)
        for group in self._group_items.values():
            group.takeChildren()
        for i, feat in enumerate(features):
            group = self._group_items.get(feat.kind)
            if group is None:
                continue
            item = QTreeWidgetItem([feat.name])
            item.setIcon(0, icon(feat.kind))
            item.setData(0, FEATURE_ROLE, i)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(0, Qt.Checked if feat.visible else Qt.Unchecked)
            item.setToolTip(0, feat.describe())
            group.addChild(item)
            group.setExpanded(True)
        for kind, group in self._group_items.items():
            group.setHidden(kind in self.hide_empty and not group.childCount())
        self.blockSignals(blocked)

    def set_input_entries(self, page: str, entries: list[tuple]) -> None:
        """Einträge unter einer Eingabeseite: (Text, Nutzdaten, Tooltip[, Symbol, Seite]). Symbol und Seite
        nur, wenn der Eintrag auf eine andere Seite führt (z. B. fehlender Auslass → Geometrie)."""
        parent = self._page_items.get(page)
        if parent is None:
            return
        blocked = self.blockSignals(True)
        current = self.currentItem()
        cur_key = current.data(0, INPUT_ROLE) if current is not None else None
        parent.takeChildren()
        for text, payload, tip, *other in entries:
            symbol, target = other or (_entry_icon(page, text, payload), page)
            item = QTreeWidgetItem([text])
            item.setIcon(0, icon(symbol))
            item.setData(0, INPUT_ROLE, (target, payload))
            item.setToolTip(0, tip)
            parent.addChild(item)
            if cur_key == (target, payload):
                self.setCurrentItem(item)
        parent.setExpanded(True)
        self.blockSignals(blocked)

    def select_feature(self, index: int) -> None:
        for group in self._group_items.values():
            for i in range(group.childCount()):
                if group.child(i).data(0, FEATURE_ROLE) == index:
                    self.setCurrentItem(group.child(i))
                    return

    # -------------------------------------------------------------------- Läufe
    def _label(self, name: str) -> str:
        status, note = self._labels.get(name, ("", ""))
        status = STATUS_LABELS.get(status, status)
        return f"{name}  ({status})" + (f" – {note}" if note else "")

    def set_note(self, name: str, note: str) -> None:
        status, _ = self._labels.get(name, ("", ""))
        self._labels[name] = (status, note)
        for i in range(self._results_item.childCount()):
            child = self._results_item.child(i)
            if child.data(0, RUN_ROLE) == name:
                child.setText(0, self._label(name))
                child.setToolTip(0, note)

    def _add_run_item(self, name: str, status: str, note: str = "") -> QTreeWidgetItem:
        self._labels[name] = (status, note)
        item = QTreeWidgetItem([self._label(name)])
        item.setIcon(0, icon("run"))
        item.setToolTip(0, note)
        item.setData(0, PAGE_ROLE, "results")
        item.setData(0, RUN_ROLE, name)
        self._results_item.addChild(item)
        return item

    def update_run(self, name: str, status: str) -> None:
        for i in range(self._results_item.childCount()):
            child = self._results_item.child(i)
            if child.data(0, RUN_ROLE) == name:
                self._labels[name] = (status, self._labels.get(name, ("", ""))[1])
                child.setText(0, self._label(name))
                return
        self._add_run_item(name, status)
        self._results_item.setExpanded(True)

    def remove_run(self, name: str) -> None:
        for i in range(self._results_item.childCount()):
            child = self._results_item.child(i)
            if child.data(0, RUN_ROLE) == name:
                self._results_item.removeChild(child)
                return

    def select_page(self, key: str) -> None:
        item = self._page_items.get(key)
        if item:
            self.setCurrentItem(item)

    # ---------------------------------------------------------------- Ereignisse
    def _context_menu(self, pos) -> None:
        item = self.itemAt(pos)
        menu = self.build_menu(item) if item is not None else None
        if menu is not None and menu.actions():
            menu.exec(self.viewport().mapToGlobal(pos))

    def build_menu(self, item: QTreeWidgetItem) -> QMenu:
        """Kontextmenü eines Eintrags: oben für alle gleich (bearbeiten, umbenennen, ein-/ausblenden,
        duplizieren, löschen), darunter „… einfügen“."""
        menu = QMenu(self)
        run = item.data(0, RUN_ROLE)
        group = item.data(0, GROUP_ROLE)
        feat = item.data(0, FEATURE_ROLE)
        page = (item.data(0, INPUT_ROLE) or (item.data(0, PAGE_ROLE),))[0]
        payload = (item.data(0, INPUT_ROLE) or (None, None))[1]
        local = page == "mesh" and isinstance(payload, int)
        if item is self.topLevelItem(0):
            fill_project_menu(menu, self.project_action.emit, self.project_state)
            return menu
        if run:
            menu.addAction("Notiz …", lambda: self.note_requested.emit(run))
            menu.addAction("Ordner öffnen", lambda: self.folder_requested.emit(run))
            menu.addSeparator()
            menu.addAction("Lauf löschen …", lambda: self.delete_requested.emit(run)).setShortcut("Del")
            return menu
        if local:
            menu.addAction("Definition bearbeiten …", lambda: self.input_edit.emit("mesh", payload))
        elif feat is not None or page not in (None, "results", "values"):
            menu.addAction("Definition bearbeiten …", lambda: self.edit_requested.emit(item))
        if feat is not None:
            visible = item.checkState(0) == Qt.Checked
            menu.addAction("Umbenennen …", lambda: self._rename(item)).setShortcut("F2")
            menu.addAction("Ausblenden" if visible else "Einblenden",
                           lambda: item.setCheckState(0, Qt.Unchecked if visible else Qt.Checked))
            menu.addAction("Duplizieren", lambda: self.feature_duplicate.emit(feat))
            menu.addAction("Löschen", lambda: self.feature_delete.emit(feat)).setShortcut("Del")
        if local:
            menu.addAction("Löschen", lambda: self.input_delete.emit("mesh", payload)).setShortcut("Del")
        if menu.actions():
            menu.addSeparator()
        action = item.data(0, ACTION_ROLE)
        if action:
            menu.addAction(ACTION_TEXTS[action], lambda: self._trigger(action))
        elif group:
            menu.addAction(f"{KINDS[group]} einfügen …", lambda: self.feature_insert.emit(group))
        elif page == "mesh":
            from cfd_studio.meshing.mesh_settings import KIND_LABELS

            sub = menu.addMenu("Lokales Netz einfügen")
            for kind, label in KIND_LABELS.items():
                sub.addAction(label, lambda k=kind: self.input_insert.emit("mesh", k))
        elif page == "domain":
            menu.addAction("Quader ausblenden" if self.domain_box else "Quader einblenden",
                           lambda: self.domain_box_changed.emit(not self.domain_box))
        elif page == "physics":
            menu.addAction("Randbedingung einfügen … (Fläche zuordnen)",
                           lambda: self.input_insert.emit("physics", "boundary"))
        return menu

    def _trigger(self, action: str | None) -> None:
        if action == "report":
            self.report_requested.emit()
        elif action:
            self.action_requested.emit(action)

    def _rename(self, item: QTreeWidgetItem) -> None:
        self.setCurrentItem(item)
        self.feature_selected.emit(int(item.data(0, FEATURE_ROLE)))
        self.rename_requested.emit()

    def keyPressEvent(self, event) -> None:
        """Entf: Ergebnis-Objekt bzw. Lauf löschen · F2: Objekt bearbeiten · Leertaste: ein-/ausblenden."""
        item = self.currentItem()
        feat = item.data(0, FEATURE_ROLE) if item is not None else None
        run = item.data(0, RUN_ROLE) if item is not None else None
        inp = (item.data(0, INPUT_ROLE) if item is not None else None) or (None, None)
        key = event.key()
        if key == Qt.Key_Delete and feat is not None:
            self.feature_delete.emit(int(feat))
        elif key == Qt.Key_Delete and run:
            self.delete_requested.emit(run)
        elif key == Qt.Key_Delete and inp[0] == "mesh" and isinstance(inp[1], int):
            self.input_delete.emit("mesh", inp[1])
        elif key == Qt.Key_F2 and feat is not None:
            self._rename(item)
        elif key == Qt.Key_Space and feat is not None:
            item.setCheckState(0, Qt.Unchecked if item.checkState(0) == Qt.Checked else Qt.Checked)
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        feat = item.data(0, FEATURE_ROLE)
        if feat is not None:
            self.feature_toggled.emit(int(feat), item.checkState(0) == Qt.Checked)

    def _on_selection(self) -> None:
        items = self.selectedItems()
        if not items:
            return
        item = items[0]
        run = item.data(0, RUN_ROLE)
        page = item.data(0, PAGE_ROLE)
        feat = item.data(0, FEATURE_ROLE)
        group = item.data(0, GROUP_ROLE)
        inp = item.data(0, INPUT_ROLE)
        if run:
            self.run_selected.emit(run)
        elif inp is not None:
            self.input_selected.emit(inp[0], inp[1])
        elif feat is not None:
            self.feature_selected.emit(int(feat))
        elif group:
            self.page_selected.emit(f"group:{group}")
        elif page:
            self.page_selected.emit(page)
