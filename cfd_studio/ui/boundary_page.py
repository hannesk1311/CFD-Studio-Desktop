"""Randbedingungen an Öffnungen wie „Boundary Condition“ in SolidWorks Flow Simulation.

* ``BoundaryPage``: die Eigenschaftenseite (Öffnung, Art, Werte, Thermik, Turbulenz, Profil und Drall).
* ``BoundaryMixin``: ihr Anschluss an ``ChtPanel`` (Daten, Baum, Grafik, Fluidtabelle).

Gespeichert wird so einfach wie möglich: Ein Massen- oder Volumenstrom-Einlass mit einem statischen Druck steht
wie bisher in den Feldern Einlass/Auslass der Fluidtabelle (ältere Programmversionen lesen das), alles andere
als Öffnungsliste in ``panel.openings``.
"""

from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, replace

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPlainTextEdit, QToolButton, QTreeWidgetItemIterator, QVBoxLayout, QWidget,
)

from cfd_studio.core import units
from cfd_studio.core.fan_curves import FAN_PRESETS
from cfd_studio.solver.cht_case import (
    FLOW_KINDS, OPENING_KINDS, PRESSURE_KINDS, TURBULENCE_INTENSITY, ChtOpening, gas_properties, setup_problems,
    speed_of_sound,
)
from cfd_studio.solver.goals import OPENING_QUANTITIES, QUANTITIES, ChtGoal
from cfd_studio.ui.property_manager import CollapsibleGroup
from cfd_studio.ui.tree_help import help_heading
from cfd_studio.ui.wall_boundary import WALL_TYPES, WallBoundaryMixin
from cfd_studio.ui.wall_flow import WallParameters, WallSelection
from cfd_studio.ui.widgets import CompactDoubleSpinBox

FLOW, PRESSURE, WALL = "flow", "pressure", "wall"
TYPE_LABELS = ((FLOW, "Strömungsöffnung"), (PRESSURE, "Drucköffnung"), (WALL, "Wand"))
CLASSIC_FLOW = ("mass_flow", "volume_flow")
SIDES = (("in", "Einlass"), ("out", "Auslass"))
PRESSURE_ORDER = ("environment", "pressure", "total_pressure", "fan")   # Reihenfolge wie in Flow
ARROW_RGB = {"inlet": "#1f6fd1", "outlet": "#d1361f"}          # wie die Flächenfarben für Ein- und Auslass
NO_OPENING = "– Öffnung wählen –"
ROW_TIP = "Die Bedingungen dieses Fluids werden unter „Randbedingungen“ gewählt."


# ------------------------------------------------------------------ Hilfsfunktionen
def unit_of(kind: str) -> tuple[str, float]:
    """(Einheit, Faktor SI → Anzeige) der Vorgabe einer Art – wie in den übrigen Seiten."""
    u = units.current()
    if kind == "mass_flow":
        return u.mass_flow, 1.0 / units.MASS_FLOW[u.mass_flow]
    if kind == "volume_flow":
        return u.volume_flow, 1.0 / units.VOLUME_FLOW[u.volume_flow]
    if kind == "velocity":
        return "m/s", 1.0
    if kind == "mach":
        return "", 1.0
    return "bar", 1e-5


@dataclass(frozen=True)
class FlowBasis:
    """Womit sich die Vorgabe einer Strömungsöffnung umrechnen lässt; Dichte und Schallgeschwindigkeit wie im
    Löser. ``area`` 0: noch keine Öffnung gewählt."""

    fluid: object
    area: float = 0.0

    def _gas(self) -> tuple[float, float]:
        """(Molmasse, c_p) des Gases, bei Abgas aus Brennstoff und Luftzahl."""
        f = self.fluid
        t_mean = f.t_mean if f.t_mean is not None else f.t_inlet
        if f.fuel and f.fuel != "custom":
            from cfd_studio.physics.combustion import flue_cp, flue_gas

            g = flue_gas(f.fuel, f.air_ratio, f.p_outlet)
            return g.molar_mass, flue_cp(t_mean, g)
        return f.molar_mass, f.cp if f.medium else gas_properties(t_mean)[0]

    def density(self, t: float) -> float:
        f = self.fluid
        if f.kind == "gas":
            return f.p_outlet / (8314.46 / self._gas()[0] * (t + 273.15))
        if f.table:
            from cfd_studio.physics import fluid_table

            return fluid_table.properties(f.table, f.t_mean if f.t_mean is not None else f.t_inlet)[0]
        return f.density

    def convert(self, value: float, old: str, new: str, t: float) -> float | None:
        """Gleicher Durchfluss in einer anderen Größe (SI); ``None``: nicht umrechenbar."""
        if old == new:
            return value
        if self.area <= 0 and {old, new} != {"mass_flow", "volume_flow"}:
            return None
        if "mach" in (old, new) and self.fluid.kind != "gas":
            return None
        per_volume = {"mass_flow": self.density, "volume_flow": lambda _t: 1.0, "velocity": lambda _t: 1 / self.area,
                      "mach": lambda _t: 1 / self.area / speed_of_sound(*self._gas(), _t)}     # Größe je m³/s
        return value / per_volume[old](t) * per_volume[new](t)


def value_text(c: ChtOpening) -> str:
    if c.kind == "mach":
        return f"Ma {c.value:.3g}"
    unit, factor = unit_of(c.kind)
    return f"{c.value * factor:.4g} {unit}"


def kind_title(c: ChtOpening) -> str:
    if c.is_flow:
        return f"{FLOW_KINDS[c.kind]} ({'Einlass' if c.direction == 'in' else 'Auslass'})"
    return PRESSURE_KINDS.get(c.kind, c.kind)


def condition_titles(fluids) -> dict[tuple[str, int], str]:
    """Namen wie in Flow („Massenstrom (Einlass) 1“, „Statischer Druck 2“): über alle Bedingungen
    durchgezählt. Schlüssel (Fluid, Nummer in ``conditions()``)."""
    out = {}
    for f in fluids:
        for i, c in enumerate(f.conditions()):
            out[(f.key, i)] = f"{kind_title(c)} {len(out) + 1}"
    return out


# Größe an einer Öffnung, wie sie im Namen des Ziels steht („SG Massenstrom (Einlass) 1 Totaldruck Mittelw.“)
GOAL_NAMES = {"p_in": "Statischer Druck Mittelw.", "p_total_in": "Totaldruck Mittelw.", "flow_out": "Volumenstrom",
              "t_out": "Temperatur Mittelw."}


def unique_name(name: str, goals) -> str:
    title, n = name, 2
    while any(g.name == title for g in goals):
        title, n = f"{name} {n}", n + 1
    return title


def opening_goal_name(setup, goals, fluid: str, opening: str, quantity: str) -> str:
    """Name eines Oberflächenziels wie in Flow: nach der Randbedingung, ohne eine nach der Öffnung."""
    titles = condition_titles(setup.fluids)
    place = next((titles[(f.key, i)] for f in setup.fluids if f.name == fluid
                  for i, c in enumerate(f.conditions()) if c.name == opening), opening)
    return unique_name(f"SG {place} {GOAL_NAMES[quantity]}", goals)


def is_classic_form(conditions) -> bool:
    """Lässt sich das in den Feldern Einlass/Auslass speichern? Höchstens ein Massen- oder Volumenstrom-Einlass
    und ein statischer Druck, ohne Turbulenz-, Profil- und Drallangaben."""
    flows = [c for c in conditions if c.is_flow]
    pressures = [c for c in conditions if not c.is_flow]
    if len(flows) > 1 or len(pressures) > 1 or len({c.name for c in conditions}) < len(conditions):
        return False
    if any(c.kind not in CLASSIC_FLOW or c.direction != "in" for c in flows):
        return False
    if any(c.kind != "pressure" for c in pressures):
        return False
    return all(c.intensity == TURBULENCE_INTENSITY and c.length is None and not c.profile and not c.swirl
               and not c.zeta for c in conditions)


def opening_symbol(c: ChtOpening, fluid) -> str:
    """„inlet“ oder „outlet“: Farbe, Symbol und Pfeilrichtung einer Bedingung."""
    return fluid.opening_side(c)


def opening_arrows(surf, names: list[str], specs) -> list[dict]:
    """Pfeile an den Öffnungen als ``overlays`` der Geometrieansicht. ``specs``: (Patch, hinein, Farbe, Punkt im
    Strömungsraum – legt fest, wo außen ist)."""
    import pyvista as pv

    if surf is None or not surf.n_cells or not specs:
        return []
    corners = np.asarray(surf.points)[surf.faces.reshape(-1, 4)[:, 1:]]
    face = np.asarray(surf.cell_data["face"])
    b = surf.bounds
    size = math.dist((b[0], b[2], b[4]), (b[1], b[3], b[5]))
    number = {n: i for i, n in enumerate(names)}
    out = []
    for patch, inward, color, inside in specs:
        tri = corners[face == number.get(patch, -1)]
        if not len(tri):
            continue
        cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        area = np.linalg.norm(cross, axis=1) / 2
        total = float(area.sum())
        if total <= 0:
            continue
        centre = (tri.mean(axis=1) * area[:, None]).sum(axis=0) / total
        cross = cross * np.where(cross @ cross[np.argmax(area)] < 0, -1.0, 1.0)[:, None]   # gleich orientieren
        normal = cross.sum(axis=0)
        normal /= np.linalg.norm(normal) or 1.0
        if normal @ (centre - np.asarray(inside, float)) < 0:
            normal = -normal
        length = float(np.clip(2.4 * math.sqrt(total / math.pi), 0.12 * size, 0.2 * size))
        gap = 0.04 * length
        start = centre + normal * (length + gap if inward else gap)
        arrow = pv.Arrow(start=start, direction=-normal if inward else normal, scale=length, tip_length=0.35, tip_radius=0.14,
                         shaft_radius=0.05)
        out.append({"mesh": arrow, "color": color, "opacity": 1.0})
    return out


def curve_text(curve) -> str:
    """Kennlinie als Zeilen „Volumenstrom in m³/h   Druckerhöhung in Pa“."""
    return "\n".join(f"{q * 3600:.6g}   {dp:.6g}" for q, dp in curve or [])


def parse_curve(text: str) -> list[list[float]]:
    """Zeilen wieder in ``[[Q m³/s, Δp Pa], …]``; unlesbare Zeilen ergeben eine leere Kennlinie."""
    out = []
    for line in text.splitlines():
        parts = [x for x in re.split(r"[;\s]+", line.strip().replace(",", ".")) if x]
        if not parts:
            continue
        try:
            q, dp = (float(x) for x in parts)
        except ValueError:
            return []
        out.append([q / 3600, dp])
    return out


def _same(spin, value: float, factor: float) -> bool:
    """Zeigt das Feld (gerundet) genau diesen Wert? Dann bleibt der ungerundete erhalten."""
    return abs(spin.value() - value * factor) <= 0.51 * 10 ** -spin.decimals()


def _spin(lo: float, hi: float, decimals: int, suffix: str = "") -> QDoubleSpinBox:
    w = CompactDoubleSpinBox()
    w.setDecimals(decimals)
    w.setRange(lo, hi)
    w.setKeyboardTracking(False)
    if suffix:
        w.setSuffix(" " + suffix)
    return w


# ------------------------------------------------------------------ Seite
class BoundaryPage(QWidget):
    """Eigenschaften einer Randbedingung. Meldet Eingaben mit ``changed`` und die Wahl einer Öffnung mit
    ``opening_chosen``; die Daten hält die Ansicht. Typ „Wand“ ohne Öffnung: Wandbedingung an Flächen
    (``selection``, ``wall_params``, ``wall_type_chosen``)."""

    changed = Signal()
    wall_type_chosen = Signal(str)
    opening_chosen = Signal(object)          # (Fluidschlüssel, Öffnungsname) oder None
    goal_changed = Signal(str, bool, bool)   # (Größe, Ziel anlegen, für Konvergenz verwenden)

    def __init__(self, on_help, parent=None):
        super().__init__(parent)
        self._loading = False
        self._base: ChtOpening | None = None
        self._values: dict[str, float] = {}
        self._kind_of = {FLOW: ("mass_flow", "in"), PRESSURE: ("pressure", "in")}
        self._liquid = False
        self._diameter = 0.0
        self._flow: FlowBasis | None = None     # zum Umrechnen beim Wechsel der Größe
        self._partner: float | None = None      # Temperatur des Einlasses, dem ein Druckauslass folgt
        lay = QVBoxLayout(self)
        lay.addWidget(help_heading("Randbedingung", on_help))

        def group(title: str) -> CollapsibleGroup:
            g = CollapsibleGroup(title)
            lay.addWidget(g)
            return g

        def form(g: CollapsibleGroup) -> QFormLayout:
            out = QFormLayout()
            out.setRowWrapPolicy(QFormLayout.WrapLongRows)
            g.content.addLayout(out)
            return out

        select = group("Auswahl")
        self.opening = QComboBox()
        self.opening.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.opening.setMinimumContentsLength(12)
        self.opening.setToolTip("Öffnung (Deckel) – oder die Fläche in der Grafik anklicken")
        select.content.addWidget(self.opening)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        select.content.addWidget(self.hint)
        self.selection = WallSelection()
        self.selection.setVisible(False)
        select.content.addWidget(self.selection)

        kind = group("Typ")
        row = QHBoxLayout()
        kind.content.addLayout(row)
        self.type_buttons: dict[str, QToolButton] = {}
        self._types = QButtonGroup(self)
        for key, text in TYPE_LABELS:
            button = self.type_buttons[key] = QToolButton()
            button.setText(text)
            button.setCheckable(True)
            self._types.addButton(button)
            row.addWidget(button)
        row.addStretch()
        self.types = QListWidget()
        self.types.setToolTip("Art der Randbedingung")
        kind.content.addWidget(self.types)

        self.wall_params = WallParameters()
        self.wall_params.setVisible(False)
        lay.addWidget(self.wall_params)

        self.flow_group = group("Strömungsparameter")
        self.value_row = QWidget()
        f = QFormLayout(self.value_row)
        f.setContentsMargins(0, 0, 0, 0)
        self.value = _spin(1e-9, 1e12, 6)
        self.value_label = QLabel("Wert")
        self.quantity = QComboBox()              # Strömungsöffnung: Größe hier umschalten, sonst steht der Name da
        self.quantity.setToolTip("Größe der Vorgabe. Beim Umschalten bleibt der Durchfluss gleich, der Wert wird "
                                 "umgerechnet.")
        head = QWidget()
        h = QHBoxLayout(head)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(self.value_label)
        h.addWidget(self.quantity)
        f.addRow(head, self.value)
        self.flow_group.content.addWidget(self.value_row)

        self.profile_group = QWidget()
        f = QFormLayout(self.profile_group)
        f.setContentsMargins(0, 0, 0, 0)
        f.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.profile = QLineEdit()
        self.profile.setPlaceholderText("leer = gleichmäßig")
        self.profile.setToolTip("Verteilung über die Fläche: Formel in x, y, z, r, R (z. B. 2*(1-(r/R)**2)) oder "
                                "Tabelle „r/R:Faktor; …“ (z. B. 0:1.5; 0.5:1.2; 1:0.6)")
        f.addRow("Profil", self.profile)
        self.swirl = _spin(-1e5, 1e5, 3, "rad/s")
        self.swirl.setToolTip("Drall um die Einströmrichtung durch die Mitte der Öffnung; 0 = ohne")
        f.addRow("Drall", self.swirl)
        self.flow_group.content.addWidget(self.profile_group)

        self.fan_group = group("Lüfterkennlinie")
        self.preset = QComboBox()
        self.preset.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.preset.setMinimumContentsLength(12)
        self.preset.addItem("eigene Kennlinie", None)
        for label, points in FAN_PRESETS.items():
            self.preset.addItem(label, points)
        self.preset.setToolTip("Typische Verläufe zum Ausprobieren, keine Herstellerdaten")
        self.fan_group.content.addWidget(self.preset)
        self.fan_group.content.addWidget(QLabel("Volumenstrom [m³/h]   Druckerhöhung [Pa]"))
        self.curve = QPlainTextEdit()
        self.curve.setFixedHeight(120)
        self.curve.setToolTip("Je Zeile ein Punkt, Volumenstrom steigend")
        self.fan_group.content.addWidget(self.curve)

        self.plate_group = group("Lochplatte an der Öffnung")
        f = form(self.plate_group)
        self.zeta = _spin(0.0, 1e6, 3)
        self.zeta.setToolTip("Widerstandsbeiwert ζ (Δp = ζ·ρ·v²/2, v über die ganze Öffnung); 0 = keine Platte")
        f.addRow("Widerstand ζ", self.zeta)

        self.thermal_group = group("Thermodynamische Parameter")
        self.pressure_box = QVBoxLayout()                   # bei Drucköffnungen steht der Druck (P) hier
        self.thermal_group.content.addLayout(self.pressure_box)
        f = form(self.thermal_group)
        self.temperature = _spin(-50.0, 1200.0, 1, "°C")
        self.temperature.setToolTip("Temperatur dessen, was durch diese Öffnung einströmt")
        f.addRow("Temperatur T", self.temperature)

        self.turbulence_group = group("Turbulenzparameter")
        f = form(self.turbulence_group)
        self.intensity = _spin(0.01, 100.0, 2, "%")
        f.addRow("Intensität", self.intensity)
        self.auto_length = QCheckBox("Mischungsweg automatisch (0,07·D)")
        f.addRow(self.auto_length)
        self.length = _spin(0.001, 1e6, 6, "mm")
        f.addRow("Mischungsweg", self.length)

        self.goal_group = group("Ziele")
        grid = QGridLayout()
        self.goal_group.content.addLayout(grid)
        grid.addWidget(QLabel("Parameter"), 0, 0)
        grid.addWidget(QLabel("Für Konvergenz"), 0, 1)
        self.goal_boxes: dict[str, QCheckBox] = {}
        self.conv_boxes: dict[str, QCheckBox] = {}
        for r, (q, text) in enumerate(OPENING_QUANTITIES.items(), 1):
            box = self.goal_boxes[q] = QCheckBox(text)
            conv = self.conv_boxes[q] = QCheckBox()
            grid.addWidget(box, r, 0)
            grid.addWidget(conv, r, 1)
            box.toggled.connect(lambda _on=False, key=q: self._on_goal(key, False))
            conv.toggled.connect(lambda _on=False, key=q: self._on_goal(key, True))

        self.messages = QLabel()
        self.messages.setWordWrap(True)
        self.messages.setStyleSheet("color: #b3261e;")
        lay.addWidget(self.messages)
        lay.addStretch()

        self.opening.currentIndexChanged.connect(self._on_opening)
        for button in self.type_buttons.values():
            button.clicked.connect(lambda _=False: self._on_type())
        self.types.currentRowChanged.connect(self._on_quantity)
        self.value.valueChanged.connect(self._on_value)
        self.quantity.currentIndexChanged.connect(self._on_quantity_box)
        self.preset.currentIndexChanged.connect(self._on_preset)
        self.curve.textChanged.connect(self._emit)
        for w in (self.temperature, self.intensity, self.length, self.swirl, self.zeta):
            w.valueChanged.connect(self._emit)
        self.auto_length.toggled.connect(self._emit)
        self.profile.editingFinished.connect(self._emit)

    # ---------------------------------------------------------- füllen
    def load(self, cond: ChtOpening | None, *, items, current, ptype: str, liquid: bool, diameter: float,
             defaults: dict[str, float], temperature: float, partner: float | None,
             flow: FlowBasis | None = None) -> None:
        """Felder aus ``cond`` füllen; ohne Bedingung Vorgaben der Art ``ptype``."""
        self._loading = True
        try:
            if cond is not None:
                ptype = FLOW if cond.is_flow else PRESSURE
            self._base = cond
            self._liquid, self._diameter, self._partner, self._flow = liquid, diameter, partner, flow
            self._values = dict(defaults)
            self._kind_of = {FLOW: ("mass_flow", "in"), PRESSURE: ("pressure", "in")}
            if cond is not None:
                self._values[cond.kind] = cond.value
                self._kind_of[ptype] = (cond.kind, cond.direction)
            base = cond or ChtOpening("", temperature=temperature)
            self.set_items(items, current)
            self.type_buttons[ptype].setChecked(True)
            self._fill_quantities(ptype)
            self.temperature.setValue(base.temperature)
            self.intensity.setValue(base.intensity * 100)
            self.auto_length.setChecked(base.length is None)
            self.length.setValue((base.length if base.length is not None else 0.07 * diameter) * 1000)
            self.profile.setText(base.profile)
            self.swirl.setValue(base.swirl)
            self.zeta.setValue(base.zeta)
            broken = cond is not None and cond.kind == "fan" and not cond.curve
            points = [] if broken else base.curve or FAN_PRESETS[list(FAN_PRESETS)[-1 if liquid else 1]]
            self.preset.setCurrentIndex(max(0, next((i for i in range(1, self.preset.count())
                                                     if self.preset.itemData(i) == points), 0)))
            self.curve.setPlainText(curve_text(points))
        finally:
            self._loading = False
        self._update_state()

    def set_items(self, items, current) -> None:
        """Auswahlliste der Öffnungen: ``items`` = [(Text, (Fluid, Öffnung))]."""
        loading, self._loading = self._loading, True
        try:
            self.opening.clear()
            self.opening.addItem(NO_OPENING, None)
            for text, data in items:
                self.opening.addItem(text, data)
                if current is not None and tuple(data) == tuple(current):
                    self.opening.setCurrentIndex(self.opening.count() - 1)
        finally:
            self._loading = loading

    def set_context(self, *, liquid: bool, diameter: float, partner: float | None,
                    flow: FlowBasis | None = None) -> None:
        self._liquid, self._diameter, self._partner, self._flow = liquid, diameter, partner, flow
        self._update_state()

    def set_messages(self, problems: list[str]) -> None:
        self.messages.setText("\n".join(f"• {p}" for p in problems))
        self.messages.setVisible(bool(problems))

    def choose(self, fluid_key: str, name: str) -> None:
        """Öffnung wählen wie mit der Auswahlliste."""
        for i in range(self.opening.count()):
            data = self.opening.itemData(i)
            if data and tuple(data) == (fluid_key, name):
                self.opening.setCurrentIndex(i)
                return

    def set_goals(self, goals: dict[str, bool] | None) -> None:
        """Haken der Ziele an der gewählten Öffnung: ``{Größe: für Konvergenz}``; ``None`` ohne Öffnung."""
        self.goal_group.setEnabled(goals is not None)
        for q, box in self.goal_boxes.items():
            conv = self.conv_boxes[q]
            on = bool(goals) and q in goals
            for w, checked in ((box, on), (conv, on and goals[q])):
                w.blockSignals(True)
                w.setChecked(checked)
                w.blockSignals(False)
            conv.setEnabled(on and QUANTITIES[q][2])

    def show_wall(self, current: str) -> None:
        """Typliste der Wandbedingung zeigen (Reale, Ideale, Außenwand)."""
        self.types.blockSignals(True)
        self.types.clear()
        for row, (key, text) in enumerate(WALL_TYPES):
            item = QListWidgetItem(text, self.types)
            item.setData(Qt.UserRole, (key, WALL))
            if key == current:
                self.types.setCurrentRow(row)
        self.types.setFixedHeight(len(WALL_TYPES) * max(self.types.sizeHintForRow(0), 18)
                                  + 2 * self.types.frameWidth())
        self.types.setVisible(True)
        self.types.blockSignals(False)
        self._update_state()

    # ---------------------------------------------------------- Typ
    def kind(self) -> str | None:
        item = self.types.currentItem()
        return item.data(Qt.UserRole)[0] if item else None

    def direction(self) -> str:
        item = self.types.currentItem()
        return item.data(Qt.UserRole)[1] if item else "in"

    def set_kind(self, kind: str, direction: str | None = None) -> None:
        """Eintrag der Typliste wählen wie mit der Maus."""
        direction = direction or self.direction()
        rows = [(i, tuple(self.types.item(i).data(Qt.UserRole))) for i in range(self.types.count())]
        row = next((i for i, d in rows if d == (kind, direction)), None)
        if row is None:
            row = next((i for i, d in rows if d[0] == kind), None)
        assert row is not None, kind
        self.types.setCurrentRow(row)

    # ---------------------------------------------------------- lesen
    def ptype(self) -> str:
        return next((k for k, b in self.type_buttons.items() if b.isChecked()), WALL)

    def condition(self, name: str, area: float) -> ChtOpening | None:
        """Die eingegebene Bedingung für die Öffnung ``name`` (``None``: Wand). Unveränderte Felder behalten
        ihren genauen Wert."""
        ptype = self.ptype()
        if ptype == WALL:
            return None
        base = self._base
        kind = self.kind()

        def read(spin, old, factor):
            return old if old is not None and _same(spin, old, factor) else spin.value() / factor

        fan = kind == "fan"
        direction = self.direction() if ptype == FLOW or fan else "in"
        flow_in = ptype == FLOW and direction == "in"
        curve = None
        if fan:                                      # unveränderter Text behält die genauen Werte
            curve = (base.curve if base is not None and base.curve and self.curve.toPlainText() == curve_text(base.curve)
                     else parse_curve(self.curve.toPlainText()))
        temperature = (self._partner if self._follows()
                       else read(self.temperature, base and base.temperature, 1.0))
        length = None if self.auto_length.isChecked() else read(self.length, base and base.length, 1000.0)
        return ChtOpening(name, kind, self._values[kind], direction, temperature,
                          read(self.intensity, base and base.intensity, 100.0), length, area,
                          self.profile.text().strip() if flow_in else "",
                          read(self.swirl, base and base.swirl, 1.0) if flow_in else 0.0, curve,
                          read(self.zeta, base and base.zeta, 1.0) if kind == "pressure" else 0.0)

    # ---------------------------------------------------------- intern
    def _fill_quantities(self, ptype: str) -> None:
        self.types.blockSignals(True)
        self.types.clear()
        if ptype != WALL:
            current = self._kind_of[ptype]
            if ptype == FLOW:
                entries = [(f"{label} ({side})", (key, d)) for d, side in SIDES for key, label in FLOW_KINDS.items()
                           if not (key == "mach" and self._liquid and current != (key, d))]
            else:
                entries = []
                for key in PRESSURE_ORDER:
                    if key == "fan":                        # nur beim Lüfter zählt die Förderrichtung
                        entries += [(f"{PRESSURE_KINDS[key]} ({side})", (key, d)) for d, side in SIDES]
                    else:
                        entries.append((PRESSURE_KINDS[key], (key, "in")))
            for row, (text, data) in enumerate(entries):
                item = QListWidgetItem(text, self.types)
                item.setData(Qt.UserRole, data)
                if data == current:
                    self.types.setCurrentRow(row)
            if self.types.currentRow() < 0:
                self.types.setCurrentRow(0)
            self.types.setFixedHeight(min(len(entries), 7) * max(self.types.sizeHintForRow(0), 18)
                                      + 2 * self.types.frameWidth())
        self.types.setVisible(ptype != WALL)
        self.types.blockSignals(False)
        self._show_value()

    def _show_value(self) -> None:
        kind = self.kind()
        if kind not in OPENING_KINDS:
            return
        flow = kind in FLOW_KINDS
        self.value_label.setText("" if flow else "Druck P")
        self.value_label.setVisible(not flow)
        self.quantity.setVisible(flow)
        if flow:                                     # gleiche Größen wie in der Typliste
            self.quantity.blockSignals(True)
            self.quantity.clear()
            shown = {self.types.item(i).data(Qt.UserRole)[0] for i in range(self.types.count())}
            for key, label in FLOW_KINDS.items():
                if key in shown:
                    self.quantity.addItem(label, key)
            self.quantity.setCurrentIndex(self.quantity.findData(kind))
            self.quantity.blockSignals(False)
        unit, factor = unit_of(kind)
        self.value.blockSignals(True)
        self.value.setRange(*((0.1, 100.0) if kind in PRESSURE_KINDS else (1e-9, 1e9)))     # wie die Fluidtabelle
        self.value.setSuffix(f" {unit}" if unit else "")
        self.value.setValue(self._values.get(kind, 1.0) * factor)
        self.value.setToolTip(OPENING_KINDS[kind] + (" (absolut)" if kind in PRESSURE_KINDS else ""))
        self.value.blockSignals(False)

    def _follows(self) -> bool:
        """Ein statischer Druck neben einem Durchfluss-Einlass hat (klassisch) keine eigene Temperatur."""
        return (self._partner is not None and self.ptype() == PRESSURE and self.kind() == "pressure"
                and _same(self.intensity, TURBULENCE_INTENSITY, 100.0) and self.auto_length.isChecked())

    def _update_state(self) -> None:
        ptype = self.ptype()
        out = ptype == FLOW and self.direction() == "out"
        for g in (self.thermal_group, self.turbulence_group):
            g.setVisible(ptype != WALL)
        self.flow_group.setVisible(ptype == FLOW)
        target = self.pressure_box if ptype == PRESSURE else self.flow_group.content
        if target.indexOf(self.value_row) < 0:
            target.insertWidget(0, self.value_row)
        self.profile_group.setVisible(ptype == FLOW and not out)
        kind = self.kind()
        self.fan_group.setVisible(ptype == PRESSURE and kind == "fan")
        self.plate_group.setVisible(ptype == PRESSURE and kind == "pressure")
        follows = self._follows()
        self.temperature.setEnabled(not out and not follows)
        if follows:
            self.temperature.blockSignals(True)
            self.temperature.setValue(self._partner)
            self.temperature.blockSignals(False)
        self.length.setEnabled(not self.auto_length.isChecked())
        self.auto_length.setText("Mischungsweg automatisch (0,07·D"
                                 + (f" = {70 * self._diameter:.3g} mm)" if self._diameter else ")"))
        wall_mode = ptype == WALL and self.opening.currentData() is None      # Bedingung an Wandflächen
        lay = self.layout()                   # Meldungen zur Wandbedingung oben, sonst wie bisher unten
        lay.removeWidget(self.messages)
        lay.insertWidget(1 if wall_mode else lay.count() - 1, self.messages)
        self.selection.setVisible(ptype == WALL)
        self.wall_params.setVisible(wall_mode)
        self.goal_group.setVisible(not wall_mode)
        if wall_mode:
            self.hint.setText("Flächen in der Grafik doppelklicken (nochmals nimmt sie heraus) oder ein Bauteil "
                              "hinzufügen.")
        elif self.opening.currentData() is None:
            self.hint.setText("Öffnung in der Liste wählen oder die Fläche in der Grafik anklicken.")
        elif ptype == WALL:
            self.hint.setText("Wand: an dieser Öffnung steht keine Bedingung.")
        else:
            self.hint.setText("Temperatur wie am Einlass." if follows else "")
        self.hint.setVisible(bool(self.hint.text()))

    def _emit(self, *_a) -> None:
        if self._loading:
            return
        self._update_state()
        self.changed.emit()

    def _on_value(self, *_a) -> None:
        if self._loading:
            return
        kind = self.kind()
        _unit, factor = unit_of(kind)
        base = self._base
        old = base.value if base is not None and base.kind == kind else None
        self._values[kind] = old if old is not None and _same(self.value, old, factor) else self.value.value() / factor
        self._emit()

    def _on_quantity(self, *_a) -> None:
        if self._loading or self.kind() is None:
            return
        if self.ptype() == WALL:
            self.wall_type_chosen.emit(self.kind())
            return
        old, new = self._kind_of[self.ptype()][0], self.kind()
        if old != new and old in FLOW_KINDS and new in FLOW_KINDS:
            self._convert(old, new)
        self._kind_of[self.ptype()] = (new, self.direction())
        self._show_value()
        self._emit()

    def _on_quantity_box(self, *_a) -> None:
        """Größe in den Strömungsparametern umgeschaltet: wie in der Typliste, Ein- oder Auslass bleibt."""
        if not self._loading and self.quantity.currentData() is not None:
            self.set_kind(self.quantity.currentData(), self.direction())

    def _convert(self, old: str, new: str) -> None:
        """Den gezeigten Durchfluss in die neue Größe umrechnen; ohne Öffnung bleibt der Vorschlagswert."""
        if self._flow is None:
            return
        t = self.temperature.value() if self.direction() == "in" else self._flow.fluid.t_inlet
        value = self._flow.convert(self._values[old], old, new, t)
        if value is None:
            return
        base = self._base                            # hin und zurück: wieder genau der gespeicherte Wert
        exact = base is not None and base.kind == new and math.isclose(value, base.value, rel_tol=1e-9)
        self._values[new] = base.value if exact else value

    def _on_goal(self, quantity: str, from_conv: bool) -> None:
        box, conv = self.goal_boxes[quantity], self.conv_boxes[quantity]
        iterative = QUANTITIES[quantity][2]
        if not from_conv and box.isChecked():
            conv.blockSignals(True)
            conv.setChecked(iterative)                       # neues Ziel: gleich für die Konvergenz, wenn möglich
            conv.blockSignals(False)
        elif not box.isChecked():
            conv.blockSignals(True)
            conv.setChecked(False)
            conv.blockSignals(False)
        conv.setEnabled(box.isChecked() and iterative)
        self.goal_changed.emit(quantity, box.isChecked(), conv.isChecked())

    def _on_preset(self, *_a) -> None:
        points = self.preset.currentData()
        if not self._loading and points:
            self.curve.setPlainText(curve_text(points))

    def _on_type(self) -> None:
        loading, self._loading = self._loading, True
        self._fill_quantities(self.ptype())
        self._loading = loading
        self._emit()

    def _on_opening(self, *_a) -> None:
        if self._loading:
            return
        data = self.opening.currentData()
        self.opening_chosen.emit(tuple(data) if data else None)


# ------------------------------------------------------------------ Anschluss an ChtPanel
class BoundaryMixin(WallBoundaryMixin):
    """Randbedingungen an Öffnungen in ``ChtPanel``. Quelle der Wahrheit: die Fluidtabelle, bei Fluiden mit
    Öffnungsliste zusätzlich ``self.openings[Fluidschlüssel]``."""

    def _build_boundary_page(self) -> BoundaryPage:
        self.openings: dict[str, list] = {}
        self._bc: tuple[str, str] | None = None          # gerade bearbeitet: (Fluid, Öffnung)
        self._bc_fluid: str | None = None
        self.boundary_page = BoundaryPage(lambda: self._page_help("walls" if self._wall_mode() else "boundary"))
        self._init_wall_boundary()
        self.boundary_page.changed.connect(self._boundary_edited)
        self.boundary_page.opening_chosen.connect(self._boundary_choose)
        self.boundary_page.goal_changed.connect(self._boundary_goal)
        return self.boundary_page

    # ---------------------------------------------------------- Daten
    def _fluid_key(self, col: int) -> str:
        return self.fluid_table.item(0, col).data(Qt.UserRole)

    def _fluid_column(self, key: str) -> int | None:
        return next((c for c in range(self.fluid_table.columnCount()) if self._fluid_key(c) == key), None)

    def _geo_fluid(self, key: str):
        return next((f for f in self.geo.fluids if f.key == key), None) if self.geo is not None else None

    def _geo_opening(self, key: str, name: str):
        space = self._geo_fluid(key)
        return next((o for o in (space.openings if space else []) if o.name == name), None)

    def _conditions(self, key: str, setup=None) -> list:
        """Bedingungen eines Fluids als eigene Kopie."""
        if key in self.openings:
            return copy.deepcopy(self.openings[key])
        setup = setup or self.current_setup()
        return next((f.conditions() for f in setup.fluids if f.key == key), [])

    def _apply_openings(self, f, space) -> None:
        """Für ``current_setup``: Öffnungsliste an das Fluid hängen und die Hauptfelder ableiten."""
        listed = self.openings.get(f.key)
        if listed is None:
            return
        areas = {o.name: o.area for o in space.openings}
        f.openings = [replace(c, area=areas.get(c.name, c.area)) for c in listed]
        f.sync_main()

    def _load_openings(self, f):
        """Für ``_fill_tables``: Liste merken oder, wenn sie ein klassisches Paar ist, in die Felder schreiben."""
        if f.openings is None:
            return f
        g = copy.deepcopy(f)
        if not is_classic_form(g.openings):
            self.openings[g.key] = copy.deepcopy(g.openings)
            g.sync_main()
            return g
        flow = next((c for c in g.openings if c.is_flow), None)
        press = next((c for c in g.openings if not c.is_flow), None)
        g.inlet, g.outlet = flow.name if flow else "", press.name if press else ""
        if flow:
            g.flow_kind, g.flow_value, g.t_inlet, g.inlet_area = flow.kind, flow.value, flow.temperature, flow.area
        elif press:
            g.t_inlet = press.temperature
        if press:
            g.p_outlet = press.value
        g.openings = None
        return g

    def _write_conditions(self, key: str, conds: list) -> None:
        col = self._fluid_column(key)
        space = self._geo_fluid(key)
        if col is None or space is None:
            return
        areas = {o.name: o.area for o in space.openings}
        conds = [replace(c, area=areas.get(c.name, c.area)) for c in conds]
        if not is_classic_form(conds):
            self.openings[key] = conds
            self._sync_fluid_rows(col)
        else:
            self.openings.pop(key, None)
            flow = next((c for c in conds if c.is_flow), None)
            press = next((c for c in conds if not c.is_flow), None)
            self._set_row_data(2, col, flow.name if flow else "")
            self._set_row_data(3, col, press.name if press else "")
            if flow:
                self._set_row_data(4, col, flow.kind)
                self._set_row_value(5, col, flow.value, unit_of(flow.kind)[1])
                self._set_row_value(6, col, flow.temperature, 1.0)
            elif press:
                self._set_row_value(6, col, press.temperature, 1.0)
            if press:
                self._set_row_value(13, col, press.value, 1e-5)
        self._fluid_row_state(col)

    def _set_row_data(self, row: int, col: int, data) -> None:
        combo = self.fluid_table.cellWidget(row, col)
        i = combo.findData(data)
        if i >= 0 and i != combo.currentIndex():
            combo.setCurrentIndex(i)

    def _set_row_value(self, row: int, col: int, value: float, factor: float) -> None:
        spin = self.fluid_table.cellWidget(row, col)
        if not _same(spin, value, factor):
            spin.setValue(value * factor)

    # ---------------------------------------------------------- Fluidtabelle bei Öffnungslisten
    def _sync_fluid_rows(self, col: int) -> None:
        """Hauptwerte der Liste in der Fluidtabelle anzeigen."""
        t = self.fluid_table
        f = self.current_setup().fluids[col]
        widgets = {row: t.cellWidget(row, col) for row in (2, 3, 4, 5, 6, 13)}
        for w in widgets.values():
            w.blockSignals(True)
        for row, data in ((2, f.inlet), (3, f.outlet), (4, f.flow_kind)):
            widgets[row].setCurrentIndex(max(0, widgets[row].findData(data)))
        widgets[5].setValue(f.flow_value * unit_of(f.flow_kind)[1])
        widgets[6].setValue(f.t_inlet)
        widgets[13].setValue(f.p_outlet / 1e5)
        for w in widgets.values():
            w.blockSignals(False)

    def _opening_row_state(self, col: int) -> None:
        t = self.fluid_table
        if t.cellWidget(13, col) is None:
            return
        listed = self.openings.get(self._fluid_key(col))
        for row in (2, 3, 4):
            t.cellWidget(row, col).setEnabled(listed is None)
            t.cellWidget(row, col).setToolTip("" if listed is None else ROW_TIP)
        source = None
        if listed is not None:
            flows = [c for c in listed if c.is_flow]
            source = next((c for c in flows if c.direction == "in"), flows[0] if flows else None)
        # der Wert lässt sich nur vorgeben, wenn er auch so gespeichert ist (nicht aus Drücken oder m/s geschätzt)
        t.cellWidget(5, col).setEnabled(listed is None or (source is not None and source.kind in CLASSIC_FLOW))

    def _connect_fluid_values(self, col: int) -> None:
        for row, field in ((5, "flow_value"), (6, "t_inlet"), (13, "p_outlet")):
            self.fluid_table.cellWidget(row, col).valueChanged.connect(
                lambda _v, c=col, r=row, name=field: self._fluid_value_edited(c, r, name))

    def _fluid_value_edited(self, col: int, row: int, field: str) -> None:
        """Wert in der Fluidtabelle geändert: bei einer Öffnungsliste an die zugehörige Öffnung geben."""
        key = self._fluid_key(col)
        if key not in self.openings:
            return                                          # klassisch: die Tabelle selbst ist der Speicher
        spin = self.fluid_table.cellWidget(row, col)
        value = spin.value()
        f = self.current_setup().fluids[col]
        factor = {"flow_value": unit_of(f.flow_kind)[1], "t_inlet": 1.0, "p_outlet": 1e-5}[field]
        if abs(value - getattr(f, field) * factor) <= 0.51 * 10 ** -spin.decimals():
            return
        try:
            f.set_main(**{field: value / factor})
        except ValueError as exc:
            self.log.appendPlainText(str(exc))
            self._sync_fluid_rows(col)
            return
        self.openings[key] = f.openings

    # ---------------------------------------------------------- Seite
    def _partner(self, conds: list, name) -> float | None:
        others = [c for c in conds if c.name != name]
        if len(others) == 1 and others[0].is_flow and is_classic_form(others):
            return others[0].temperature
        return None

    def _boundary_items(self, setup) -> list[tuple]:
        titles = condition_titles(setup.fluids)
        out = []
        for f in setup.fluids:
            space = self._geo_fluid(f.key)
            used = {c.name: titles[(f.key, i)] for i, c in enumerate(f.conditions())}
            for o in space.openings if space else []:
                text = f"{f.name}: {o.name}" + (f" ({used[o.name]})" if o.name in used else "")
                out.append((text, (f.key, o.name)))
        return out

    @staticmethod
    def _fluid_problems(setup, f) -> list[str]:
        return [p for p in setup_problems(setup) if p.startswith((f"{f.name}:", f"{f.name},"))]

    def _defaults(self, f) -> dict[str, float]:
        """Vorschlagswerte je Art (SI) für neue Bedingungen dieses Fluids."""
        rho = f.density
        if f.kind == "gas":
            rho = f.p_outlet / (8314.46 / f.molar_mass * (f.t_inlet + 273.15))
        mass = f.flow_value if f.flow_kind == "mass_flow" else f.flow_value * rho
        volume = f.flow_value if f.flow_kind == "volume_flow" else f.flow_value / max(rho, 1e-9)
        return {"mass_flow": mass, "volume_flow": volume, "velocity": 1.0 if f.kind == "liquid" else 10.0,
                "mach": 0.1, "pressure": f.p_outlet, "total_pressure": f.p_outlet, "environment": f.p_outlet,
                "fan": f.p_outlet}

    def _boundary_show(self, key: str, name: str | None, ptype: str | None = None,
                       template: ChtOpening | None = None) -> None:
        """Seite mit der Bedingung an ``name`` füllen (ohne ``name``: neue, noch ohne Öffnung)."""
        setup = self.current_setup()
        f = next((x for x in setup.fluids if x.key == key), None)
        if f is None:
            return
        conds = self._conditions(key, setup)
        cond = next((c for c in conds if c.name == name), None) if name else None
        self._bc = (key, name) if name else None
        self._bc_fluid = key
        opening = self._geo_opening(key, name) if name else None
        self.boundary_page.load(
            cond or template, items=self._boundary_items(setup), current=self._bc, ptype=ptype or WALL,
            liquid=f.kind == "liquid", diameter=opening.diameter if opening else 0.0, defaults=self._defaults(f),
            temperature=f.t_inlet, partner=self._partner(conds, name),
            flow=FlowBasis(f, opening.area if opening else 0.0))
        self._boundary_show_goals()
        self.boundary_page.set_messages(self._fluid_problems(setup, f))
        self._wall_reset()
        if self._wall_mode():
            self._wall_fill()

    def _boundary_reload(self) -> None:
        """Seite nach ✗ oder neu gefüllten Tabellen auf den gespeicherten Stand bringen: Alte Eingaben dürfen
        nicht beim nächsten Ändern zurückgeschrieben werden."""
        if self.geo is None or self._bc_fluid is None or self._fluid_column(self._bc_fluid) is None:
            self._bc = None
            return
        if self._wall_mode():
            index = self._wall_index()
            self._boundary_show(self._bc_fluid, None, WALL)
            if index is not None:
                self._wall_show(index)
            return
        if self._bc is not None and any(c.name == self._bc[1] for c in self._conditions(self._bc[0])):
            self._boundary_show(*self._bc)
        else:
            self._boundary_show(self._bc_fluid, None, self.boundary_page.ptype())

    def _boundary_edited(self) -> None:
        """Eingabe auf der Seite: sofort übernehmen (✗ stellt wieder her)."""
        if self._bc is None:
            if self._wall_mode():                        # Knopf „Wand“: Wandbedingung an Flächen
                self._wall_fill()
            elif self.boundary_page.selection.list.count():
                self.boundary_page.set_messages([])      # Meldungen der Wandbedingung gelten hier nicht
                if self.sidebar.properties_visible():
                    self.sidebar.title.setText(dict(TYPE_LABELS)[self.boundary_page.ptype()])
                if self.view3d.mode == "geometry":
                    self._show_geometry(keep=True)
            return
        key, name = self._bc
        conds = self._conditions(key)
        opening = self._geo_opening(key, name)
        new = self.boundary_page.condition(name, opening.area if opening else 0.0)
        i = next((k for k, c in enumerate(conds) if c.name == name), None)
        if new is None:
            if i is None:
                return
            del conds[i]
        elif i is None:
            conds.append(new)
        else:
            conds[i] = new
        self._write_conditions(key, conds)
        self._boundary_changed()

    # ---------------------------------------------------------- Ziele je Öffnung
    def _boundary_fluid_name(self) -> str:
        key = self._bc[0]
        return next(f.name for f in self.current_setup().fluids if f.key == key)

    def _boundary_show_goals(self) -> None:
        if self._bc is None:
            self.boundary_page.set_goals(None)
            return
        fluid, name = self._boundary_fluid_name(), self._bc[1]
        self.boundary_page.set_goals({g.quantity: g.convergence for g in self.goals
                                      if g.opening == name and g.fluid == fluid})

    def _boundary_goal(self, quantity: str, on: bool, convergence: bool) -> None:
        """Haken in der Gruppe „Ziele“: Ziel an der gewählten Öffnung anlegen, ändern oder entfernen."""
        if self._bc is None:
            return
        fluid, name = self._boundary_fluid_name(), self._bc[1]
        found = [g for g in self.goals if (g.fluid, g.opening, g.quantity) == (fluid, name, quantity)]
        if on and not found:
            title = opening_goal_name(self.current_setup(), self.goals, fluid, name, quantity)
            self.goals.append(ChtGoal(title, fluid, quantity, convergence=convergence, opening=name))
        elif on:
            found[0].convergence = convergence
        else:
            self.goals = [g for g in self.goals if g not in found]
        self._fill_goal_table()
        self._tree_timer.start()

    def _boundary_choose(self, target) -> None:
        """Andere Öffnung gewählt: Hat sie eine Bedingung, wird diese bearbeitet; sonst wandert die gezeigte
        dorthin (bzw. eine neue entsteht dort)."""
        if target is None or target == self._bc or self.geo is None:
            return
        key, name = target
        page = self.boundary_page
        if any(c.name == name for c in self._conditions(key)):
            self._boundary_show(key, name)
            self._mark_boundary()
            return
        ptype = page.ptype()
        if self._bc is None and key != self._bc_fluid:           # noch nichts angelegt: Vorgaben dieses Fluids
            self._boundary_show(key, None, ptype)
        opening = self._geo_opening(key, name)
        new = page.condition(name, opening.area if opening else 0.0)
        old = self._bc
        conds = self._conditions(key)
        i = next((k for k, c in enumerate(conds) if old and old[0] == key and c.name == old[1]), None)
        if old is not None and old[0] != key:                    # in ein anderes Fluid verschoben
            before = self._conditions(old[0])
            if any(c.name == old[1] for c in before):
                self._write_conditions(old[0], [c for c in before if c.name != old[1]])
            target_fluid = self.current_setup().fluids[self._fluid_column(key)]
            if new is not None and new.kind == "mach" and target_fluid.kind != "gas":
                new = replace(new, kind="mass_flow", value=self._defaults(target_fluid)["mass_flow"])
        if new is not None:
            if i is None:
                conds.append(new)
            else:
                conds[i] = new
            self._write_conditions(key, conds)
        self._boundary_show(key, name, ptype)
        self._boundary_changed()
        self._mark_boundary()

    def _boundary_changed(self) -> None:
        """Nach jeder Änderung: Hinweise und Auswahlliste der Seite, Baum, Fahnen und Pfeile."""
        self._boundary_show_goals()
        if self._bc is not None:
            setup = self.current_setup()
            key, name = self._bc
            f = next((x for x in setup.fluids if x.key == key), None)
            if f is not None:
                opening = self._geo_opening(key, name)
                self.boundary_page.set_items(self._boundary_items(setup), self._bc)
                self.boundary_page.set_context(liquid=f.kind == "liquid",
                                               diameter=opening.diameter if opening else 0.0,
                                               partner=self._partner(self._conditions(key, setup), name),
                                               flow=FlowBasis(f, opening.area if opening else 0.0))
                self.boundary_page.set_messages(self._fluid_problems(setup, f))
                title = next((condition_titles(setup.fluids)[(key, i)] for i, c in enumerate(f.conditions())
                              if c.name == name), None)
                if title and self.sidebar.is_open():
                    self.sidebar.title.setText(title)
        self._refresh_tree_keep()
        if self.view3d.mode == "geometry":
            self._show_geometry(keep=True)

    def _mark_boundary(self) -> None:
        patch = self._opening_patch(*self._bc) if self._bc and self.geo is not None else None
        if patch is not None:
            self._mark_selection(("patch", patch))

    # ---------------------------------------------------------- Befehle
    def _picked_free_opening(self) -> tuple[str, str] | None:
        """In 3D gewählte Öffnung ohne Bedingung."""
        sel = getattr(self, "_selection", None)
        if not sel or sel[0] != "patch" or self.geo is None:
            return None
        for space in self.geo.fluids:
            for o in space.openings:
                if o.patch == sel[1] and self._fluid_column(space.key) is not None:
                    return None if any(c.name == o.name for c in self._conditions(space.key)) else (space.key, o.name)
        return None

    def _open_boundary(self, title: str, symbol: str, show) -> None:
        """Seite „Randbedingung“ öffnen; ✗ stellt den Stand von vorher her."""
        undo = self._snapshot("boundary")
        self.select_page("boundary")
        show()
        self.open_page(title, self._icon(symbol), undo)

    def insert_boundary(self, ptype: str) -> None:
        """Neue Strömungs- oder Drucköffnung; angelegt wird sie, sobald eine Öffnung gewählt ist."""
        if self.geo is None or not self.fluid_table.columnCount():
            return
        picked = self._picked_free_opening()

        def show() -> None:
            self._boundary_show(picked[0] if picked else self._fluid_key(0), None, ptype)
            if picked:
                self._boundary_choose(picked)

        self._open_boundary(dict(TYPE_LABELS)[ptype], "inlet" if ptype == FLOW else "outlet", show)

    def edit_boundary(self, key: str, name: str) -> None:
        def show() -> None:
            self._boundary_show(key, name)
            self._mark_boundary()

        self._open_boundary(f"Randbedingung {name}", "physics", show)

    def delete_boundary(self, key: str, name: str) -> None:
        self.sidebar.show_tree()
        self._write_conditions(key, [c for c in self._conditions(key) if c.name != name])
        self._bc = None
        self._boundary_changed()
        self._boundary_reload()

    def duplicate_boundary(self, key: str, name: str) -> None:
        """Gleiche Angaben für eine weitere Öffnung: erst mit ihrer Wahl entsteht die Kopie."""
        cond = next((c for c in self._conditions(key) if c.name == name), None)
        if cond is not None:
            self._open_boundary(f"Kopie von {name}", "inlet" if cond.is_flow else "outlet",
                                lambda: self._boundary_show(key, None, template=cond))

    # ---------------------------------------------------------- Baum
    def _boundary_tree(self, folder, setup) -> None:
        """Einträge je Bedingung im Ordner „Randbedingungen“; fehlende klassische Bedingungen mit Warnzeichen."""
        titles = condition_titles(setup.fluids)
        problems = []
        for f in setup.fluids:
            conds = list(enumerate(f.conditions()))

            def entry(i, c, f=f):
                tip = f"{titles[(f.key, i)]}: {f.name}, {c.name} – {value_text(c)}"
                if (c.is_flow and c.direction == "in") or (f.openings is not None and not c.is_flow
                                                           and c.kind != "pressure"):
                    tip += f", {c.temperature:g} °C"
                item = self._item(folder, titles[(f.key, i)], "boundary", opening_symbol(c, f),
                                  ("opening", f.key, c.name))           # wie in Flow nur der Name
                item.setToolTip(0, tip)

            if f.openings is None:
                for side, label, is_flow in (("inlet", "Einlass", True), ("outlet", "Auslass", False)):
                    found = next(((i, c) for i, c in conds if c.is_flow == is_flow), None)
                    if found:
                        entry(*found)
                    else:
                        item = self._item(folder, f"{label} {f.name}: nicht gewählt", "boundary", side,
                                          ("missing", f.key, side))
                        self._mark_missing(item, f"{label} wählen – ohne ihn lässt sich nicht rechnen")
            else:
                for i, c in conds:
                    entry(i, c)
                problems += self._fluid_problems(setup, f)
        if problems:
            self._mark_missing(folder, "\n".join(problems))

    def _boundary_tree_item(self, data) -> None:
        """Eintrag im Baum gewählt: Seite füllen und Fläche markieren."""
        if isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "wall":
            self._wall_show_entry(int(data[1]))
            return
        if not isinstance(data, (list, tuple)) or len(data) != 3:
            return
        what, key, last = data
        if what == "opening":
            self._boundary_show(key, last)
            self._mark_boundary()
        else:
            self._boundary_show(key, None, FLOW if last == "inlet" else PRESSURE)

    def _select_condition(self, key: str, name: str) -> bool:
        if self._tree_timer.isActive():                  # Baum folgt der Tabelle sonst erst verzögert
            self._tree_timer.stop()
            self._refresh_tree_keep()
            self._update_callouts()
        it = QTreeWidgetItemIterator(self.tree)
        while it.value():
            item = it.value()
            data = (item.data(0, self.ROLE) or (None, None))[1]
            if isinstance(data, (list, tuple)) and list(data) == ["opening", key, name]:
                self.tree.setCurrentItem(item)
                self.tree.scrollToItem(item)
                return True
            it += 1
        return False

    # ---------------------------------------------------------- Grafik
    def _boundary_pick(self, info: dict, setup) -> bool:
        """Klick in 3D, während die Seite offen ist: Öffnung übernehmen. Sonst ``False``."""
        if not self.sidebar.properties_visible() or self.pages.currentIndex() != self.page_index["boundary"]:
            return False
        if self.boundary_page.ptype() == WALL and info["kind"] != "opening":
            self._wall_pick(info)
            return True
        f = next((x for x in setup.fluids if x.name == info["fluid"]), None)
        if info["kind"] == "opening" and f is not None:
            self._boundary_choose((f.key, info["opening"]))
            self._mark_boundary()
        return True

    def _boundary_roles(self, names: list[str], setup, roles) -> None:
        """Öffnungen über das Hauptpaar hinaus ebenfalls blau bzw. rot färben."""
        from cfd_studio.postprocessing.assembly_view import ROLE_INLET, ROLE_MARKED, ROLE_OUTLET

        number = {n: i for i, n in enumerate(names)}
        for f in setup.fluids:
            for c in f.openings or []:
                i = number.get(self._opening_patch(f.key, c.name))
                if i is not None and roles[i] != ROLE_MARKED:
                    roles[i] = ROLE_INLET if opening_symbol(c, f) == "inlet" else ROLE_OUTLET

    def _boundary_overlays(self, surf, names: list[str], setup) -> list[dict]:
        specs = []
        for f in setup.fluids:
            space = self._geo_fluid(f.key)
            for c in f.conditions() if space else []:
                patch = self._opening_patch(f.key, c.name)
                if patch is not None:
                    symbol = opening_symbol(c, f)
                    specs.append((patch, symbol == "inlet", ARROW_RGB[symbol], space.point))
        return opening_arrows(surf, names, specs) + self._wall_boundary_overlays()

    def _boundary_callouts(self, f, titles, number: dict, sel, out: dict) -> None:
        """Fahnen eines Fluids mit Öffnungsliste."""
        for i, c in enumerate(f.openings):
            patch = self._opening_patch(f.key, c.name)
            if patch in number:
                text = f"{titles[(f.key, i)]} {f.name}\n{value_text(c)}"
                if c.is_flow and c.direction == "in":
                    text += f", {c.temperature:g} °C"
                out[number[patch]] = (text, opening_symbol(c, f), sel == ("patch", patch))

    # ---------------------------------------------------------- Studien
    @staticmethod
    def _study_problem(setup, study) -> str | None:
        """Warum sich die Studie nicht rechnen lässt (z. B. Durchfluss folgt aus Drücken)."""
        try:
            study.setup_for(setup, study.values[0])
        except ValueError as exc:
            return str(exc)
        return None
