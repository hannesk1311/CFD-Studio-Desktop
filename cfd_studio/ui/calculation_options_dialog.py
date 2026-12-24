"""Fenster „Berechnungsoptionen“ wie in SolidWorks Flow: Reiter Beenden, Netzverfeinerung, Lösen, Speichern.

Es zeigt nur Einstellungen, die bei der gewählten Betriebsart und dem gewählten Löser etwas bewirken. Ein Feld von
:class:`CalcOptions`, das ``None`` ist, gibt es dort nicht. :func:`open_for` (Baugruppe) und :func:`open_for_fluid`
(Strömung eines Fluids) holen die Werte aus der Oberfläche und schreiben sie bei OK zurück."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field, replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDoubleSpinBox, QHBoxLayout, QHeaderView, QPushButton, QSpinBox,
    QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from cfd_studio.solver.goals import QUANTITIES, stops_run
from cfd_studio.ui import icons
from cfd_studio.ui.solver_panel import DECADES
from cfd_studio.ui.widgets import CompactDoubleSpinBox, decade_combo, info_label

TABS = ("Beenden", "Netzverfeinerung", "Lösen", "Speichern")
MIN_WINDOW = 50             # Ziele entstehen alle 10 Iterationen; darunter ist „stabil“ keine Aussage
MIN_SAVE = 10
MIN_MONITOR = 100           # Einzelfluid: Δp-Stabilität aus den letzten drei Zwischenständen


@dataclass
class CalcOptions:
    """Werte des Fensters. ``None``: gibt es in dieser Betriebsart nicht."""

    max_iterations: int | None = None
    # Strömung eines Fluids
    residual_p: float | None = None
    residual_u: float | None = None
    residual_turbulence: float | None = None
    turbulent: bool | None = None               # None: noch nicht bekannt, beide Residuenziele zeigen
    monitor_interval: int | None = None
    # Baugruppe
    solver: str | None = None
    solvers: list[tuple[str, str]] = field(default_factory=list)
    stop_on_goals: bool | None = None
    analysis_window: int | None = None          # 0 = automatisch
    goals: list | None = None                   # ChtGoal
    open_fluids: tuple[str, ...] = ()           # Fluide mit Öffnungsliste (liefern auch den Volumenstrom)
    map_previous: bool | None = None
    own_start: bool | None = None
    t_start_fluid: float = 20.0
    t_start_solid: float = 20.0
    second_order: bool | None = None
    save_interval: int | None = None            # 0 = automatisch


class CalculationOptionsDialog(QDialog):
    def __init__(self, values: CalcOptions, parent=None, help_topic: str = "berechnungsoptionen"):
        super().__init__(parent)
        self.values, self.help_topic = values, help_topic
        self.items: dict[str, QTreeWidgetItem] = {}
        self.widgets: dict[str, QWidget] = {}
        self.trees: dict[str, QTreeWidget] = {}
        self.notes: dict[str, object] = {}
        self.setWindowTitle("Berechnungsoptionen")
        self.setWindowIcon(icons.icon("solver"))
        self.setMinimumSize(700, 500)

        root = QHBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)
        for name in TABS:
            page = QWidget()
            lay = QVBoxLayout(page)
            tree = QTreeWidget()
            tree.setColumnCount(2)
            tree.setHeaderLabels(["Parameter", "Wert"])
            tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
            tree.header().setSectionResizeMode(1, QHeaderView.Fixed)
            tree.header().setStretchLastSection(False)
            tree.setColumnWidth(1, 260)
            tree.setSelectionMode(QAbstractItemView.NoSelection)
            tree.setIndentation(14)
            lay.addWidget(tree, 1)
            note = info_label("")
            lay.addWidget(note)
            self.tabs.addTab(page, name)
            self.trees[name], self.notes[name] = tree, note

        self._build_end(self.trees["Beenden"])
        self._build_refinement(self.trees["Netzverfeinerung"])
        self._build_solve(self.trees["Lösen"])
        self._build_save(self.trees["Speichern"])

        right = QVBoxLayout()
        root.addLayout(right)
        self.ok_button = QPushButton("OK")
        cancel, help_ = QPushButton("Abbrechen"), QPushButton("Hilfe")
        for b, slot in ((self.ok_button, self.accept), (cancel, self.reject), (help_, self.help)):
            b.clicked.connect(slot)
            b.setAutoDefault(False)
            b.setMinimumWidth(110)
            right.addWidget(b)
        self.ok_button.setDefault(True)
        right.addStretch(1)
        self._update()

    # ------------------------------------------------------------------ Zeilen
    def _group(self, tree: QTreeWidget, key: str, title: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem(tree, [title])
        font = item.font(0)
        font.setBold(True)
        item.setFont(0, font)
        item.setFirstColumnSpanned(True)
        item.setExpanded(True)
        item.setFlags(Qt.ItemIsEnabled)
        self.items[key] = item
        return item

    def _row(self, parent, key: str, label: str, widget: QWidget | None = None, text: str = "",
             tip: str = "") -> QTreeWidgetItem:
        item = QTreeWidgetItem(parent, [label, text])
        item.setFlags(Qt.ItemIsEnabled)
        for column in (0, 1):
            item.setToolTip(column, tip)
        if widget is not None:
            widget.setToolTip(tip)
            (item.treeWidget()).setItemWidget(item, 1, widget)
            self.widgets[key] = widget
        self.items[key] = item
        return item

    def _check(self, parent, key: str, label: str, checked: bool, widget: QWidget | None = None,
               tip: str = "") -> QTreeWidgetItem:
        item = self._row(parent, key, label, widget, tip=tip)
        item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
        item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
        return item

    @staticmethod
    def _int(low: int, high: int, value: int, step: int = 100, special: str = "") -> QSpinBox:
        w = QSpinBox()
        w.setRange(min(low, value), high)
        w.setSingleStep(step)
        w.setSpecialValueText(special)
        w.setValue(value)
        return w

    # ------------------------------------------------------------------ Reiter
    def _build_end(self, tree: QTreeWidget) -> None:
        v = self.values
        box = self._group(tree, "group_end", "Beendigungsbedingungen")
        if v.max_iterations is not None:
            self._row(box, "max_iterations", "Maximale Iterationen",
                      self._int(100 if v.solver else 10, 100_000, v.max_iterations, 500 if v.solver else 100))
        if v.stop_on_goals is not None:
            self._check(box, "stop_on_goals", "Bei konvergierten Zielen beenden", v.stop_on_goals,
                        tip="Aus: Die Rechnung läuft bis zur Höchstzahl der Iterationen.")
        if v.analysis_window is not None:
            w = self._int(0, 5000, v.analysis_window, 50, "Automatisch (20 %, 50 bis 300)")
            self._row(box, "analysis_window", "Analyseintervall (Iterationen)", w,
                      tip="So lange muss ein Ziel stabil sein, um als konvergiert zu gelten.")
        for key, label, tip in (("residual_p", "Residuenziel Druck p", "Druckgleichung"),
                                ("residual_u", "Residuenziel Geschwindigkeit U", "wirkt bei laminarer Strömung"),
                                ("residual_turbulence", "Residuenziel Turbulenz k, ω", "wirkt bei turbulenter Strömung")):
            value = getattr(v, key)
            if value is not None:
                self._row(box, key, label, decade_combo(DECADES, value), tip=tip)
        if v.goals:
            group = self._group(tree, "group_goals", "Ziele für die Konvergenz (Toleranz)")
            for i, g in enumerate(v.goals):
                tol = QDoubleSpinBox()
                tol.setRange(min(0.01, g.tolerance * 100.0), max(50.0, g.tolerance * 100.0))
                tol.setDecimals(2)
                tol.setSingleStep(0.1)
                tol.setSuffix(" %")
                tol.setValue(g.tolerance * 100.0)
                label = QUANTITIES[g.quantity][0] + (f" – {g.opening}" if g.opening else "")
                self._check(group, f"goal{i}", g.name, g.convergence, tol, tip=f"{label}, Fluid {g.fluid}")

    def _build_refinement(self, tree: QTreeWidget) -> None:
        self._row(tree, "refinement", "Verfeinerung während der Rechnung", text="nicht vorhanden")
        self.notes["Netzverfeinerung"].setText(
            "CFD Studio verfeinert das Netz nicht während der Rechnung. Das Netz entsteht vorher: Feinheit auf der "
            "Seite „Netz“, örtlich feiner mit „Lokales Netz“. Ob es fein genug ist, zeigt die Netzstudie.")

    def _build_solve(self, tree: QTreeWidget) -> None:
        v = self.values
        if v.solver is None:
            self._row(tree, "method", "Verfahren", text="stationär, SIMPLE (OpenFOAM)")
            self.notes["Lösen"].setText("Das Turbulenzmodell steht unter „Randbedingungen“, die Zahl der Kerne im "
                                        "Fenster „Ausführen“.")
            return
        box = self._group(tree, "group_solver", "Löser")
        combo = QComboBox()
        for key, label in v.solvers:
            combo.addItem(label.split(" (")[0], key)                  # Erläuterung in Klammern: als Tooltip
            combo.setItemData(combo.count() - 1, label, Qt.ToolTipRole)
        combo.setCurrentIndex(max(0, combo.findData(v.solver)))
        combo.currentIndexChanged.connect(self._update)
        self._row(box, "solver", "Löser", combo)
        if v.second_order is not None:
            self._check(box, "second_order", "Energie: Konvektion 2. Ordnung", v.second_order)
        start = self._group(tree, "group_start", "Startwerte")
        if v.map_previous is not None:
            self._check(start, "map_previous", "Vorherige Ergebnisse heranziehen", v.map_previous,
                        tip="Start aus den Feldern des letzten passenden Laufs, auch nach einer Netzänderung.")
        if v.own_start is not None:
            self._check(start, "own_start", "Eigene Starttemperaturen", v.own_start)
            for key, label in (("t_start_fluid", "Starttemperatur Fluide"),
                               ("t_start_solid", "Starttemperatur Festkörper")):
                w = CompactDoubleSpinBox()
                w.setRange(-100.0, 1500.0)
                w.setDecimals(1)
                w.setSuffix(" °C")
                w.setValue(getattr(v, key))
                self._row(start, key, label, w)
            tree.itemChanged.connect(lambda *_a: self._update())

    def _build_save(self, tree: QTreeWidget) -> None:
        v = self.values
        box = self._group(tree, "group_save", "Sicherungskopien")
        if v.save_interval is not None:
            w = self._int(0, 100_000, v.save_interval, 50, "Automatisch (50)")
            self._row(box, "save_interval", "Speichern höchstens alle … Iterationen", w,
                      tip="Von hier rechnet „Berechnung fortsetzen“ weiter. Die letzten zwei Stände bleiben.")
        if v.monitor_interval is not None:
            w = self._int(MIN_MONITOR, 100_000, v.monitor_interval, 50)
            self._row(box, "monitor_interval", "Speichern alle … Iterationen", w,
                      tip="Zwischenstände während der Rechnung; die letzten drei bleiben.")
        if v.solver is not None:
            self._row(box, "own_save", "Zwischenstand der Strömung", text="alle 100 Iterationen (fest)")

    # ------------------------------------------------------------------ Zustand
    def _solver(self) -> str | None:
        combo = self.widgets.get("solver")
        return combo.currentData() if combo is not None else None

    def _checked(self, key: str) -> bool:
        return self.items[key].checkState(0) == Qt.Checked

    def _hide(self, key: str, hidden: bool) -> None:
        if key in self.items:
            self.items[key].setHidden(hidden)

    def _update(self, *_a) -> None:
        v, solver = self.values, self._solver()
        own = solver is not None and solver != "openfoam"
        for key in ("max_iterations", "own_start", "t_start_fluid", "t_start_solid", "save_interval"):
            self._hide(key, own)
        for key in ("second_order", "own_save"):
            self._hide(key, not own)
        if solver is not None:
            shown = 0
            for i, g in enumerate(v.goals or []):
                useful = stops_run(g, solver, g.fluid in v.open_fluids)
                self._hide(f"goal{i}", not useful)
                shown += useful
            self._hide("group_goals", not shown)
        else:
            self._hide("residual_u", v.turbulent is True)
            self._hide("residual_turbulence", v.turbulent is False)
        if "own_start" in self.items:
            for key in ("t_start_fluid", "t_start_solid"):
                self.widgets[key].setEnabled(self._checked("own_start"))
        if solver is None:
            text = ("Die Rechnung endet außerdem früher, wenn die Residuen nicht mehr sinken oder die Zielgrößen "
                    "stabil sind.")
        elif own:
            text = ("Jede Strömung rechnet höchstens 2000 Iterationen. Haken und Toleranzen der Ziele wirken, sobald "
                    "eine Strömung neu gerechnet wird; unveränderte Strömungen kommen aus dem letzten Lauf.")
        else:
            text = ("Die Rechnung endet bei der Höchstzahl der Iterationen oder früher, wenn alle angekreuzten Ziele "
                    "stabil sind (frühestens nach 200, bei druckgetriebener Strömung nach 800 Iterationen).")
        self.notes["Beenden"].setText(text)

    def options(self) -> CalcOptions:
        v = self.values
        out = replace(v, goals=copy.deepcopy(v.goals))
        for key in ("max_iterations", "monitor_interval", "t_start_fluid", "t_start_solid"):
            if key in self.widgets:
                setattr(out, key, self.widgets[key].value())
        for key in ("residual_p", "residual_u", "residual_turbulence", "solver"):
            if key in self.widgets:
                setattr(out, key, self.widgets[key].currentData())
        for key in ("stop_on_goals", "map_previous", "own_start", "second_order"):
            if key in self.items:
                setattr(out, key, self._checked(key))
        for key, low in (("analysis_window", MIN_WINDOW), ("save_interval", MIN_SAVE)):
            if key in self.widgets:
                n = self.widgets[key].value()
                setattr(out, key, max(n, low) if n else 0)
        for i, g in enumerate(out.goals or []):
            if f"goal{i}" not in self.items:
                continue
            g.convergence = self._checked(f"goal{i}")
            value = self.widgets[f"goal{i}"].value()
            if abs(value - round(g.tolerance * 100.0, 2)) > 1e-9:       # unverändert: Zahl nicht runden
                g.tolerance = value / 100.0
        return out

    def help(self) -> None:
        from cfd_studio.ui.help_window import show_help

        show_help(self.help_topic, self)

    def keyPressEvent(self, event) -> None:  # noqa: N802 – Qt
        if event.key() == Qt.Key_F1:
            self.help()
            return
        super().keyPressEvent(event)


def _ask(values: CalcOptions, parent) -> CalcOptions | None:
    dlg = CalculationOptionsDialog(values, parent)
    try:
        return dlg.options() if dlg.exec() else None
    finally:
        dlg.deleteLater()


# -------------------------------------------------------------------------- Baugruppe
def panel_options(panel) -> CalcOptions:
    """Werte aus der Seite „Rechensteuerung“ und den Zielen einer Baugruppe."""
    setup = panel.current_setup()
    return CalcOptions(
        max_iterations=panel.iterations.value(), solver=setup.solver,
        solvers=[(panel.solver.itemData(i), panel.solver.itemText(i)) for i in range(panel.solver.count())
                 if panel.solver.model().item(i).isEnabled()],
        stop_on_goals=setup.stop_on_goals, analysis_window=setup.analysis_window,
        goals=copy.deepcopy(setup.active_goals()),
        open_fluids=tuple(f.name for f in setup.fluids if f.openings is not None and not f.periodic_pair),
        map_previous=panel.map_previous.isChecked(), own_start=panel.own_start.isChecked(),
        t_start_fluid=panel.t_start_fluid.value(), t_start_solid=panel.t_start_solid.value(),
        second_order=panel.second_order.isChecked(), save_interval=setup.save_interval)


def apply_to_panel(panel, before: CalcOptions, after: CalcOptions) -> None:
    panel.solver.setCurrentIndex(max(0, panel.solver.findData(after.solver)))
    panel.iterations.setValue(after.max_iterations)
    panel.map_previous.setChecked(after.map_previous)
    panel.own_start.setChecked(after.own_start)
    panel.t_start_fluid.setValue(after.t_start_fluid)
    panel.t_start_solid.setValue(after.t_start_solid)
    panel.second_order.setChecked(after.second_order)
    panel._kept.update(stop_on_goals=after.stop_on_goals, analysis_window=after.analysis_window,
                       save_interval=after.save_interval)
    if after.goals != before.goals:             # nur dann: ohne eigene Ziele gelten weiter die Standardziele
        changed = {g.name: g for g in after.goals}
        panel.goals = panel.goals or copy.deepcopy(before.goals)
        for g in panel.goals:
            if g.name in changed:
                g.convergence, g.tolerance = changed[g.name].convergence, changed[g.name].tolerance
        panel._fill_goal_table()
    panel._tree_timer.start()
    panel.save()


def open_for(panel, values: CalcOptions | None = None) -> bool:
    """Berechnungsoptionen der Baugruppe (``panel``: ChtPanel); ``values``: ohne Fenster übernehmen."""
    if panel.geo is None or panel._busy():
        return False
    before = panel_options(panel)
    after = values if values is not None else _ask(before, panel.window())
    if after is None:
        return False
    if after != before:                         # sonst würde jedes OK das Projekt neu schreiben
        apply_to_panel(panel, before, after)
    return True


# -------------------------------------------------------------------- Strömung eines Fluids
def fluid_options(window) -> CalcOptions:
    """Werte der Rechensteuerung eines Einzelfluid-Projekts."""
    from cfd_studio.core import step_workflow as wf
    from cfd_studio.physics.models import TurbulenceModel

    c = window.solver_panel.controls()
    turbulent = None
    if window.geometry is not None:
        try:
            setup = wf.flow_setup(window.geometry, window._physics_values())
            turbulent = setup.resolved_turbulence is not TurbulenceModel.LAMINAR
        except ValueError:                      # Eingaben noch unvollständig
            pass
    return CalcOptions(max_iterations=c.max_iterations, residual_p=c.residual_p, residual_u=c.residual_u,
                       residual_turbulence=c.residual_turbulence, turbulent=turbulent,
                       monitor_interval=c.monitor_interval)


def open_for_fluid(window, values: CalcOptions | None = None) -> bool:
    after = values if values is not None else _ask(fluid_options(window), window)
    if after is None:
        return False
    before = window.solver_panel.controls()
    controls = replace(before, max_iterations=after.max_iterations, residual_p=after.residual_p,
                       residual_u=after.residual_u, residual_turbulence=after.residual_turbulence,
                       monitor_interval=after.monitor_interval)
    if controls != before:                      # sonst gälte das Projekt nach jedem OK als geändert
        window.solver_panel.apply(controls)
    return True


__all__ = ["CalcOptions", "CalculationOptionsDialog", "apply_to_panel", "fluid_options", "open_for",
           "open_for_fluid", "panel_options"]
