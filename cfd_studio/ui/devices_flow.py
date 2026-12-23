"""Poröses Medium, Innenlüfter, feste Temperatur und Fluidteilraum als Eigenschaftenseiten wie in SolidWorks Flow.

* ``PorousPage``, ``FanPage``, ``FixedTemperaturePage``, ``SubdomainGroups``: die Seiten selbst.
* ``DevicesMixin``: ihr Anschluss an ``ChtPanel`` (Daten, Baum, Befehle, ✗).

Gespeichert wird in ``panel._kept`` (``porous_media``, ``internal_fans``, ``fixed_temperatures``; bei Lüftern
steht dort der Fluidschlüssel statt des Namens, damit Umbenennen nichts abhängt) und in ``panel.start_values``
(Anfangswerte je Fluidschlüssel). Das Öffnungsverhältnis bleibt in der Tabelle der Seite „Geometrie“.
"""

from __future__ import annotations

import copy
import re

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QLabel, QPlainTextEdit, QTreeWidgetItemIterator, QVBoxLayout,
    QWidget,
)

from cfd_studio.core.fan_curves import FAN_PRESETS, curve_problem
from cfd_studio.solver.cht_case import setup_problems
from cfd_studio.ui.boundary_page import curve_text, parse_curve
from cfd_studio.ui.property_manager import CollapsibleGroup
from cfd_studio.ui.tree_help import help_heading
from cfd_studio.ui.widgets import CompactDoubleSpinBox

AXES = "xyz"
DEVICE_PAGES = ("porous", "fan", "fixedT")
AXIS_ITEMS = (("x", "X"), ("y", "Y"), ("z", "Z"))
NO_BODY = "– Bauteil wählen –"


# ------------------------------------------------------------------ Hilfsfunktionen
def velocity_curve_text(curve) -> str:
    """Widerstandskurve als Zeilen „Geschwindigkeit in m/s   Druckverlust in Pa“ (ohne Umrechnung)."""
    return "\n".join(f"{v:.6g}   {dp:.6g}" for v, dp in curve or [])


def parse_velocity_curve(text: str) -> list[list[float]]:
    """Zeilen in ``[[v m/s, Δp Pa], …]``; unlesbare Zeilen ergeben eine leere Kurve."""
    out = []
    for line in text.splitlines():
        parts = [x for x in re.split(r"[;\s]+", line.strip().replace(",", ".")) if x]
        if not parts:
            continue
        try:
            v, dp = (float(x) for x in parts)
        except ValueError:
            return []
        out.append([v, dp])
    return out


def _spin(lo: float, hi: float, decimals: int, suffix: str = "") -> QDoubleSpinBox:
    w = CompactDoubleSpinBox()
    w.setDecimals(decimals)
    w.setRange(lo, hi)
    w.setKeyboardTracking(False)
    if suffix:
        w.setSuffix(" " + suffix)
    return w


def _combo(items) -> QComboBox:
    w = QComboBox()
    w.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    w.setMinimumContentsLength(12)
    for data, text in items:
        w.addItem(text, data)
    return w


def _keep(spin, old, factor: float = 1.0):
    """Unverändert angezeigte Werte behalten ihre volle Genauigkeit."""
    if old is not None and abs(spin.value() - old * factor) <= 0.51 * 10 ** -spin.decimals():
        return old
    return spin.value() / factor


def _label(text: str = "", color: str = "") -> QLabel:
    w = QLabel(text)
    w.setWordWrap(True)
    if color:
        w.setStyleSheet(f"color: {color};")
    return w


class _Page(QWidget):
    """Gemeinsames: Gruppen mit Formular, Meldungen, keine Signale beim Füllen."""

    changed = Signal()

    def __init__(self, title: str | None = None, on_help=None, parent=None):
        super().__init__(parent)
        self.loading = False
        self.lay = QVBoxLayout(self)
        if title:
            self.lay.addWidget(help_heading(title, on_help))
        else:
            self.lay.setContentsMargins(0, 0, 0, 0)

    def group(self, title: str) -> tuple[CollapsibleGroup, QFormLayout]:
        g = CollapsibleGroup(title)
        self.lay.addWidget(g)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        g.content.addLayout(form)
        return g, form

    def messages_label(self) -> None:
        self.messages = _label(color="#b3261e")
        self.lay.addWidget(self.messages)

    def set_messages(self, problems: list[str]) -> None:
        self.messages.setText("\n".join(f"• {p}" for p in problems))
        self.messages.setVisible(bool(problems))

    def emit_changed(self, *_a) -> None:
        if not self.loading:
            self.update_state()
            self.changed.emit()

    def update_state(self) -> None:
        pass


# ------------------------------------------------------------------ Poröses Medium
class PorousPage(_Page):
    part_chosen = Signal(str)

    def __init__(self, on_help, parent=None):
        super().__init__("Poröses Medium", on_help, parent)
        self._base: dict = {}
        _g, form = self.group("Auswahl")
        self.part = _combo(())
        self.part.setToolTip("Poröses Teil der Baugruppe")
        form.addRow("Bauteil", self.part)
        self.hint = _label()
        form.addRow(self.hint)

        _g, form = self.group("Widerstand")
        self.form = form
        self.kind = _combo((("ratio", "Öffnungsverhältnis (Lochblech)"), ("curve", "Messkurve Δp(v)"),
                            ("coefficients", "Beiwerte d und f")))
        form.addRow("Vorgabe", self.kind)
        self.ratio = _spin(1.0, 99.0, 1, "%")
        self.ratio.setToolTip("Offener Flächenanteil; ζ nach Idelchik")
        form.addRow("Offene Fläche", self.ratio)
        self.curve = QPlainTextEdit()
        self.curve.setFixedHeight(110)
        self.curve.setToolTip("Je Zeile: Anströmgeschwindigkeit in m/s und Druckverlust in Pa über das Bauteil")
        self.curve_label = _label("Geschwindigkeit [m/s]   Druckverlust [Pa]")
        form.addRow(self.curve_label)
        form.addRow(self.curve)
        self.d = _spin(0.0, 1e14, 3, "1/m²")
        self.d.setToolTip("Darcy-Beiwert d (zäher Anteil): Δp/Länge = μ·d·v + ½·ρ·f·v²")
        form.addRow("Darcy d", self.d)
        self.f = _spin(0.0, 1e9, 3, "1/m")
        self.f.setToolTip("Forchheimer-Beiwert f (Trägheitsanteil)")
        form.addRow("Forchheimer f", self.f)

        _g, form = self.group("Richtung")
        self.direction = _combo((("", "isotrop (alle Richtungen)"), ("x", "nur X"), ("y", "nur Y"), ("z", "nur Z")))
        self.direction.setToolTip("Durchströmrichtung; quer dazu ist der Widerstand tausendfach")
        form.addRow("Durchlässig", self.direction)
        self.messages_label()
        self.lay.addStretch()

        self.part.currentIndexChanged.connect(self._on_part)
        for w in (self.kind, self.direction):
            w.currentIndexChanged.connect(self.emit_changed)
        for w in (self.ratio, self.d, self.f):
            w.valueChanged.connect(self.emit_changed)
        self.curve.textChanged.connect(self.emit_changed)

    def load(self, parts: list[str], name: str | None, ratio: float, media: dict) -> None:
        self.loading = True
        self._base = copy.deepcopy(media)
        self.part.clear()
        for p in parts:
            self.part.addItem(p, p)
        self.part.setCurrentIndex(max(0, self.part.findData(name)) if parts else -1)
        kind = "curve" if "curve" in media else "coefficients" if "d" in media or "f" in media else "ratio"
        self.kind.setCurrentIndex(self.kind.findData(kind))
        self.ratio.setValue(100.0 * ratio)
        self.curve.setPlainText(velocity_curve_text(media.get("curve")))
        self.d.setValue(media.get("d", 0.0))
        self.f.setValue(media.get("f", 0.0))
        self.direction.setCurrentIndex(max(0, self.direction.findData(media.get("direction") or "")))
        self.hint.setText("" if parts else "Keine porösen Teile. Unter „Geometrie“ im Feld „Poröse Teile“ eintragen "
                                           "und die Geometrie neu prüfen.")
        self.hint.setVisible(not parts)
        self.loading = False
        self.update_state()

    def update_state(self) -> None:
        kind = self.kind.currentData()
        for w, on in ((self.ratio, kind == "ratio"), (self.curve, kind == "curve"),
                      (self.curve_label, kind == "curve"), (self.d, kind == "coefficients"),
                      (self.f, kind == "coefficients")):
            self.form.setRowVisible(w, on)
        for w in (self.kind, self.ratio, self.direction):
            w.setEnabled(self.part.count() > 0)

    def media(self) -> dict:
        """Eintrag für ``porous_media`` ({} = nur Öffnungsverhältnis, isotrop)."""
        kind, out = self.kind.currentData(), {}
        if kind == "curve":
            old = self._base.get("curve")
            out["curve"] = (old if old and self.curve.toPlainText() == velocity_curve_text(old)
                            else parse_velocity_curve(self.curve.toPlainText()))
        elif kind == "coefficients":
            out["d"], out["f"] = _keep(self.d, self._base.get("d")), _keep(self.f, self._base.get("f"))
        if self.direction.currentData():
            out["direction"] = self.direction.currentData()
        return out

    def _on_part(self, *_a) -> None:
        if not self.loading:
            self.part_chosen.emit(self.part.currentData() or "")


# ------------------------------------------------------------------ Innenlüfter
class FanPage(_Page):
    def __init__(self, on_help, parent=None):
        super().__init__("Innenlüfter", on_help, parent)
        self._base: dict = {}
        self._bounds: dict[str, tuple] = {}

        _g, form = self.group("Auswahl")
        self.fluid = _combo(())
        form.addRow("Fluidteilraum", self.fluid)

        _g, form = self.group("Lage")
        self.axis = _combo(AXIS_ITEMS)
        self.axis.setToolTip("Achse des Lüfters; die Lüfterscheibe liegt quer dazu")
        form.addRow("Achse", self.axis)
        self.position = _spin(-1e4, 1e4, 4, "m")
        form.addRow("Position", self.position)
        self.range = _label()
        form.addRow(self.range)
        self.direction = _combo(((1, "+1: in Achsrichtung"), (-1, "−1: gegen die Achsrichtung")))
        form.addRow("Förderrichtung", self.direction)

        g, _form = self.group("Lüfterkennlinie")
        self.preset = _combo([(None, "eigene Kennlinie")] + [(v, k) for k, v in FAN_PRESETS.items()])
        self.preset.setToolTip("Typische Verläufe zum Ausprobieren, keine Herstellerdaten")
        g.content.addWidget(self.preset)
        g.content.addWidget(_label("Volumenstrom [m³/h]   Druckerhöhung [Pa]"))
        self.curve = QPlainTextEdit()
        self.curve.setFixedHeight(110)
        g.content.addWidget(self.curve)

        _g, form = self.group("Querschnitt")
        self.form = form
        self.thickness = _spin(0.0, 1e4, 2, "mm")
        self.thickness.setToolTip("Dicke der Lüfterscheibe; 0 = automatisch (mindestens 1,5 Zellen)")
        self.thickness.setSpecialValueText("automatisch")
        form.addRow("Dicke", self.thickness)
        self.limit = QCheckBox("Querschnitt begrenzen")
        self.limit.setToolTip("Sonst wirkt der Lüfter auf den ganzen Querschnitt des Fluids an dieser Stelle")
        form.addRow(self.limit)
        self.section = [_spin(-1e4, 1e4, 4, "m") for _ in range(4)]
        self.section_labels = [QLabel() for _ in range(4)]
        for label, spin in zip(self.section_labels, self.section):
            form.addRow(label, spin)
        self.messages_label()
        self.lay.addStretch()

        for w in (self.fluid, self.direction):
            w.currentIndexChanged.connect(self.emit_changed)
        self.axis.currentIndexChanged.connect(self._on_axis)
        self.preset.currentIndexChanged.connect(self._on_preset)
        for w in (self.position, self.thickness, *self.section):
            w.valueChanged.connect(self.emit_changed)
        self.curve.textChanged.connect(self.emit_changed)
        self.limit.toggled.connect(self.emit_changed)

    def load(self, fluids: list[tuple[str, str, tuple]], fan: dict) -> None:
        """``fluids``: (Schlüssel, Name, Hüllquader in m); ``fan``: Eintrag mit Fluidschlüssel."""
        self.loading = True
        self._base = copy.deepcopy(fan)
        self._bounds = {key: tuple(b) for key, _n, b in fluids}
        self.fluid.clear()
        for key, name, _b in fluids:
            self.fluid.addItem(name, key)
        self.fluid.setCurrentIndex(self.fluid.findData(fan.get("fluid")))
        self.axis.setCurrentIndex(max(0, self.axis.findData(fan.get("axis"))))
        self.position.setValue(float(fan.get("position", 0.0)))
        self.direction.setCurrentIndex(0 if fan.get("direction", 1) >= 0 else 1)
        points = fan.get("curve") or []
        self.preset.setCurrentIndex(next((i for i in range(1, self.preset.count())
                                          if self.preset.itemData(i) == points), 0))
        self.curve.setPlainText(curve_text(points))
        self.thickness.setValue(1000.0 * float(fan.get("thickness") or 0.0))
        self.limit.setChecked(bool(fan.get("bounds")))
        self._fill_section(fan.get("bounds"))
        self.loading = False
        self.update_state()

    def _axes(self) -> tuple[int, int, int]:
        i = AXES.index(self.axis.currentData() or "x")
        a, b = (k for k in range(3) if k != i)
        return i, a, b

    def _fill_section(self, bounds=None) -> None:
        _i, a, b = self._axes()
        src = bounds or self._bounds.get(self.fluid.currentData()) or (0, 0, 0, 0, 0, 0)
        for spin, k in zip(self.section, (a, a + 3, b, b + 3)):
            spin.setValue(src[k])

    def update_state(self) -> None:
        i, a, b = self._axes()
        for label, text in zip(self.section_labels, (f"{AXES[a].upper()} von", f"{AXES[a].upper()} bis",
                                                     f"{AXES[b].upper()} von", f"{AXES[b].upper()} bis")):
            label.setText(text)
        for spin in self.section:
            self.form.setRowVisible(spin, self.limit.isChecked())
        box = self._bounds.get(self.fluid.currentData())
        self.range.setText(f"Fluidraum in {AXES[i].upper()}: {box[i]:.4g} … {box[i + 3]:.4g} m" if box else "")
        if not self.limit.isChecked():
            loading, self.loading = self.loading, True
            self._fill_section()
            self.loading = loading

    def fan(self) -> dict:
        base = self._base
        i, a, b = self._axes()
        old_curve = base.get("curve")
        curve = (old_curve if old_curve and self.curve.toPlainText() == curve_text(old_curve)
                 else parse_curve(self.curve.toPlainText()))
        out = {k: v for k, v in base.items() if k not in ("thickness", "bounds")}
        out.update(fluid=self.fluid.currentData() or base.get("fluid", ""), axis=AXES[i],
                   position=_keep(self.position, base.get("position")), direction=self.direction.currentData(),
                   curve=curve)
        if self.thickness.value() > 0:
            out["thickness"] = _keep(self.thickness, base.get("thickness"), 1000.0)
        if self.limit.isChecked():
            old = base.get("bounds")
            bounds = [-1e3] * 3 + [1e3] * 3            # entlang der Achse ohne Grenze
            for spin, k in zip(self.section, (a, a + 3, b, b + 3)):
                bounds[k] = _keep(spin, old[k] if old else None)
            out["bounds"] = bounds
        return out

    def outside(self) -> bool:
        i = self._axes()[0]
        box = self._bounds.get(self.fluid.currentData())
        return bool(box) and not box[i] <= self.position.value() <= box[i + 3]

    def _on_axis(self, *_a) -> None:
        if self.loading:
            return
        i = self._axes()[0]
        box = self._bounds.get(self.fluid.currentData())
        self.loading = True
        if box and not box[i] <= self.position.value() <= box[i + 3]:
            self.position.setValue((box[i] + box[i + 3]) / 2)
        self._fill_section()
        self.loading = False
        self.emit_changed()

    def _on_preset(self, *_a) -> None:
        points = self.preset.currentData()
        if not self.loading and points:
            self.curve.setPlainText(curve_text(points))


# ------------------------------------------------------------------ Feste Temperatur
class FixedTemperaturePage(_Page):
    body_chosen = Signal(str)

    def __init__(self, on_help, parent=None):
        super().__init__("Feste Temperatur", on_help, parent)
        _g, form = self.group("Auswahl")
        self.body = _combo(())
        self.body.setToolTip("Bauteil, dessen ganzes Volumen die Temperatur hält")
        form.addRow("Bauteil", self.body)
        _g, form = self.group("Parameter")
        self.temperature = _spin(-50.0, 3000.0, 1, "°C")
        form.addRow("Temperatur T", self.temperature)
        self.messages_label()
        self.lay.addStretch()
        self.body.currentIndexChanged.connect(self._on_body)
        self.temperature.valueChanged.connect(self.emit_changed)

    def load(self, bodies: list[tuple[str, str]], key: str | None, temperature: float) -> None:
        self.loading = True
        self.body.clear()
        self.body.addItem(NO_BODY, "")
        for k, name in bodies:
            self.body.addItem(name, k)
        self.body.setCurrentIndex(max(0, self.body.findData(key or "")))
        self.temperature.setValue(temperature)
        self.temperature.setEnabled(bool(self.body.currentData()))
        self.loading = False

    def _on_body(self, *_a) -> None:
        if not self.loading:
            self.body_chosen.emit(self.body.currentData() or "")


# ------------------------------------------------------------------ Fluidteilraum
class SubdomainGroups(_Page):
    """Gruppen eines Fluidteilraums auf der Seite „Fluide“: Fluid, Anfangsgeschwindigkeit, Anfangstemperatur."""

    kind_chosen = Signal(str)
    medium_chosen = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.key: str | None = None
        self._base: tuple = (None, None)

        _g, form = self.group("Auswahl")
        self.name = _label()
        form.addRow("Fluidteilraum", self.name)
        _g, form = self.group("Fluid")
        self.fluid_kind = _combo((("gas", "Gas"), ("liquid", "Flüssigkeit")))
        form.addRow("Fluidtyp", self.fluid_kind)
        self.medium = _combo(())
        form.addRow("Fluid", self.medium)
        _g, form = self.group("Strömungsparameter (Anfangswerte)")
        self.own_velocity = QCheckBox("Eigene Anfangsgeschwindigkeit")
        form.addRow(self.own_velocity)
        self.velocity = [_spin(-1e4, 1e4, 4, "m/s") for _ in AXES]
        for axis, spin in zip(AXES, self.velocity):
            form.addRow(f"V{axis}", spin)
        _g, form = self.group("Thermodynamische Parameter (Anfangswerte)")
        self.own_temperature = QCheckBox("Eigene Anfangstemperatur")
        form.addRow(self.own_temperature)
        self.temperature = _spin(-50.0, 1200.0, 1, "°C")
        form.addRow("Temperatur T", self.temperature)
        self.note = _label(color="#8a5300")
        self.lay.addWidget(self.note)

        for w in (self.own_velocity, self.own_temperature):
            w.toggled.connect(self.emit_changed)
        for w in (*self.velocity, self.temperature):
            w.valueChanged.connect(self.emit_changed)
        self.fluid_kind.currentIndexChanged.connect(
            lambda _i: self.loading or self.kind_chosen.emit(self.fluid_kind.currentData()))
        self.medium.currentIndexChanged.connect(
            lambda _i: self.loading or self.medium_chosen.emit(self.medium.currentData() or ""))

    def load(self, key: str, name: str, kind: str, media: list[tuple], medium: str, values: tuple,
             default_t: float) -> None:
        self.loading = True
        self.key, self._base = key, values
        t, u = values
        self.name.setText(name)
        self.fluid_kind.setCurrentIndex(self.fluid_kind.findData(kind))
        self.medium.clear()
        for data, text in media:
            self.medium.addItem(text, data)
        self.medium.setCurrentIndex(max(0, self.medium.findData(medium)))
        self.own_velocity.setChecked(u is not None)
        for spin, value in zip(self.velocity, u or (0.0, 0.0, 0.0)):
            spin.setValue(value)
        self.own_temperature.setChecked(t is not None)
        self.temperature.setValue(default_t if t is None else t)
        self.loading = False
        self.update_state()

    def update_state(self) -> None:
        for spin in self.velocity:
            spin.setEnabled(self.own_velocity.isChecked())
        self.temperature.setEnabled(self.own_temperature.isChecked())

    def values(self) -> tuple:
        """(t_start | None, [Vx, Vy, Vz] | None)"""
        t, u = self._base
        temperature = _keep(self.temperature, t) if self.own_temperature.isChecked() else None
        velocity = ([_keep(s, u[i] if u else None) for i, s in enumerate(self.velocity)]
                    if self.own_velocity.isChecked() else None)
        return temperature, velocity

    def set_solver(self, solver: str) -> None:
        self.note.setText("Der Löser „CFD Studio“ rechnet die Temperatur stationär: Die Anfangstemperatur wird "
                          "ignoriert, die Anfangsgeschwindigkeit gilt." if solver == "own" else
                          "Eigene Anfangswerte ersetzen die Startwerte aus Vorlauf bzw. letztem Lauf.")


# ------------------------------------------------------------------ Anschluss an ChtPanel
class DevicesMixin:
    """Poröse Medien, Innenlüfter, feste Temperaturen und Anfangswerte in ``ChtPanel``."""

    # ---------------------------------------------------------- Aufbau
    def _build_porous_page(self) -> QWidget:
        self._porous_part: str | None = None
        self.porous_page = PorousPage(lambda: self._page_help("porous"))
        self.porous_page.changed.connect(self._porous_edited)
        self.porous_page.part_chosen.connect(self._porous_show)
        return self.porous_page

    def _build_fan_page(self) -> QWidget:
        self._fan_index: int | None = None
        self.fan_page = FanPage(lambda: self._page_help("fan"))
        self.fan_page.changed.connect(self._fan_edited)
        return self.fan_page

    def _build_fixed_page(self) -> QWidget:
        self._fixed_body: str | None = None
        self.fixed_page = FixedTemperaturePage(lambda: self._page_help("fixedT"))
        self.fixed_page.changed.connect(self._fixed_edited)
        self.fixed_page.body_chosen.connect(self._fixed_choose)
        return self.fixed_page

    def _build_subdomain(self) -> QWidget:
        self.start_values: dict[str, tuple] = {}
        self.subdomain = SubdomainGroups()
        self.subdomain.changed.connect(self._subdomain_edited)
        self.subdomain.kind_chosen.connect(lambda kind: self._subdomain_table(1, kind))
        self.subdomain.medium_chosen.connect(lambda key: self._subdomain_table(7, key))
        self.fluid_table.itemChanged.connect(self._subdomain_renamed)
        self.subdomain.hide()
        return self.subdomain

    # ---------------------------------------------------------- Daten
    def _devices_reset(self, setup) -> None:
        """Für ``_fill_tables``: Angaben aus dem Setup übernehmen."""
        self._kept = copy.deepcopy({k: getattr(setup, k)
                                    for k in ("porous_media", "internal_fans", "fixed_temperatures")})
        keys = {f.name: f.key for f in setup.fluids}
        for fan in self._kept["internal_fans"]:
            fan["fluid"] = keys.get(fan.get("fluid"), fan.get("fluid"))
        self.start_values = {f.key: (f.t_start, copy.copy(f.u_start)) for f in setup.fluids}

    def _devices_apply(self, setup):
        """Für ``current_setup``: Anfangswerte an die Fluide, Lüfter auf den jetzigen Fluidnamen."""
        for f in setup.fluids:
            t, u = self.start_values.get(f.key, (None, None))
            f.t_start, f.u_start = t, copy.copy(u)
        names = {f.key: f.name for f in setup.fluids}
        for fan in setup.internal_fans:
            fan["fluid"] = names.get(fan.get("fluid"), fan.get("fluid"))
        return setup

    def _device_data(self, key: str) -> dict:
        if not hasattr(self, "_kept"):
            self._kept = {"porous_media": {}, "internal_fans": [], "fixed_temperatures": {}}
        return self._kept[key]

    def _devices_changed(self) -> None:
        self._tree_timer.start()

    def _device_problems(self, *words: str) -> list[str]:
        return [p for p in setup_problems(self.current_setup()) if any(w in p for w in words)]

    # ---------------------------------------------------------- ✗
    def _devices_snapshot(self, key: str):
        """Stand für ✗ der Seiten dieses Moduls und der Seite „Fluide“; sonst ``None``."""
        if key not in (*DEVICE_PAGES, "fluids") or self.geo is None:
            return None
        return (copy.deepcopy(getattr(self, "_kept", {})), copy.deepcopy(self.start_values), self.current_porous())

    def _devices_hold(self, on: bool) -> None:
        """Beim Zurückstellen der Felder dürfen die Seiten nicht in die Daten schreiben."""
        self.subdomain.loading = on

    def _devices_restore(self, state) -> None:
        if state is None:
            return
        self._kept, self.start_values, shares = copy.deepcopy(state)
        t = self.porous_table
        for r in range(t.rowCount()):
            name = t.item(r, 0).text()
            if name in shares and abs(self.current_porous()[name] - shares[name]) > 1e-9:
                t.cellWidget(r, 1).setValue(100.0 * shares[name])
        self._devices_reload()
        self._refresh_tree_keep()

    def _devices_reload(self) -> None:
        """Seiten auf den gespeicherten Stand bringen (nach ✗ oder neu gefüllten Tabellen)."""
        self.subdomain.loading = False
        if self.geo is None:
            return
        self._porous_show(self._porous_part)
        self._fan_show(self._fan_index)
        self._fixed_show(self._fixed_body)
        self._subdomain_reload()

    # ---------------------------------------------------------- Poröses Medium
    def _porous_show(self, name: str | None) -> None:
        parts = list(self.current_porous())
        name = name if name in parts else (parts[0] if parts else None)
        self._porous_part = name
        media = self._device_data("porous_media").get(name, {}) if name else {}
        self.porous_page.load(parts, name, self.current_porous().get(name, 0.4), media)
        self.porous_page.set_messages(self._device_problems(f"{name}:") if name else [])

    def _porous_edited(self) -> None:
        name, page = self._porous_part, self.porous_page
        if not name:
            return
        media = self._device_data("porous_media")
        entry = page.media()
        if entry:
            media[name] = entry
        else:
            media.pop(name, None)
        t = self.porous_table
        for r in range(t.rowCount()):
            if t.item(r, 0).text() == name:
                t.cellWidget(r, 1).setValue(page.ratio.value())
        page.set_messages(self._device_problems(f"{name}:"))
        self._devices_changed()

    # ---------------------------------------------------------- Innenlüfter
    def _fan_fluids(self) -> list[tuple]:
        return [(f.key, f.name, self._geo_fluid(f.key).bounds) for f in self.current_setup().fluids
                if self._geo_fluid(f.key) is not None]

    def _fan_show(self, index: int | None) -> None:
        fans = self._device_data("internal_fans")
        if index is None or not 0 <= index < len(fans):
            index = 0 if fans else None
        self._fan_index = index
        self.fan_page.setEnabled(index is not None)
        if index is None:
            return
        self.fan_page.load(self._fan_fluids(), fans[index])
        self._fan_messages()

    def _fan_messages(self) -> None:
        page, out = self.fan_page, []
        fan = page.fan()
        if not fan["fluid"]:
            out.append("Fluidteilraum wählen")
        if curve_problem(fan["curve"]):
            out.append(curve_problem(fan["curve"]))
        if page.outside():
            out.append("Die Position liegt außerhalb des Fluidraums")
        b = fan.get("bounds")
        if b and any(b[k] >= b[k + 3] for k in range(3)):
            out.append("Querschnitt: „von“ muss kleiner als „bis“ sein")
        if self.solver.currentData() == "own":
            out.append("Der Löser „CFD Studio“ kennt keine Innenlüfter. Unter „Rechensteuerung“ „OpenFOAM“ wählen")
        page.set_messages(out)

    def _fan_edited(self) -> None:
        fans = self._device_data("internal_fans")
        if self._fan_index is None:
            return
        fans[self._fan_index] = self.fan_page.fan()
        self._fan_messages()
        self._devices_changed()

    def _new_fan(self) -> dict:
        key, _name, box = self._fan_fluids()[0]
        i = max(range(3), key=lambda k: box[k + 3] - box[k])        # längste Richtung des Fluidraums
        used = {f.get("name") for f in self._device_data("internal_fans")}
        n = 1
        while f"Innenlüfter {n}" in used:
            n += 1
        points = list(FAN_PRESETS.values())[1]
        return {"name": f"Innenlüfter {n}", "fluid": key, "axis": AXES[i], "position": (box[i] + box[i + 3]) / 2,
                "direction": 1, "curve": copy.deepcopy(points)}

    # ---------------------------------------------------------- Feste Temperatur
    def _fixed_bodies(self) -> list[tuple[str, str]]:
        solids = self.current_setup().solids
        return [(k, self.geo.body(k).name) for s in solids for k in s.bodies]

    def _fixed_show(self, key: str | None) -> None:
        bodies = self._fixed_bodies()
        key = key if key in dict(bodies) else None
        self._fixed_body = key
        value = self._device_data("fixed_temperatures").get(key, 20.0)
        self.fixed_page.load(bodies, key, value)
        self._fixed_messages()

    def _fixed_messages(self) -> None:
        self.fixed_page.set_messages(
            ["Feste Temperaturen rechnet nur der Löser „OpenFOAM“"]
            if self.solver.currentData() == "own" else [])

    def _fixed_choose(self, key: str) -> None:
        values = self._device_data("fixed_temperatures")
        old, page = self._fixed_body, self.fixed_page
        if key and key not in values:          # neue Angabe, bzw. die gezeigte wandert dorthin
            values[key] = values.pop(old) if old in values else page.temperature.value()
        self._fixed_show(key or None)
        if key:
            self._mark_selection(("body", key))
        self._devices_changed()

    def _fixed_edited(self) -> None:
        if not self._fixed_body:
            return
        self._device_data("fixed_temperatures")[self._fixed_body] = self.fixed_page.temperature.value()
        self._devices_changed()

    # ---------------------------------------------------------- Fluidteilraum
    def _subdomain_show(self, col: int | None) -> None:
        if col is None or self.geo is None or not 0 <= col < self.fluid_table.columnCount():
            self.subdomain.key = None
            self.subdomain.hide()
            self.fluid_table.setMinimumHeight(0)
            return
        f = self.current_setup().fluids[col]
        combo = self.fluid_table.cellWidget(7, col)
        media = [(combo.itemData(i), combo.itemText(i)) for i in range(combo.count())]
        self.subdomain.load(f.key, self.fluid_table.item(0, col).text(), f.kind, media, f.medium,
                            self.start_values.get(f.key, (None, None)), f.t_inlet)
        self.subdomain.set_solver(self.solver.currentData())
        self.subdomain.show()
        t = self.fluid_table                   # alle Zeilen zeigen, gerollt wird die ganze Seite
        rows = sum(t.rowHeight(r) for r in range(t.rowCount()) if not t.isRowHidden(r))
        t.setMinimumHeight(rows + t.horizontalHeader().sizeHint().height() + 2 * t.frameWidth())

    def _subdomain_renamed(self, item) -> None:
        if item.row() == 0 and self.subdomain.key and item.column() == self._fluid_column(self.subdomain.key):
            self.subdomain.name.setText(item.text())

    def _subdomain_reload(self) -> None:
        if self.subdomain.key is not None:
            self._subdomain_show(self._fluid_column(self.subdomain.key))

    def _subdomain_edited(self) -> None:
        key = self.subdomain.key
        if key is None:
            return
        self.start_values[key] = self.subdomain.values()
        self._devices_changed()

    def _subdomain_table(self, row: int, data) -> None:
        """Fluidtyp bzw. Stoff: gespeichert in der Fluidtabelle."""
        col = self._fluid_column(self.subdomain.key) if self.subdomain.key else None
        if col is None:
            return
        self._set_row_data(row, col, data)
        self._subdomain_show(col)
        self._devices_changed()

    # ---------------------------------------------------------- Befehle
    def _open_device(self, page: str, title: str, symbol: str, show) -> None:
        undo = self._snapshot(page)
        self.select_page(page)
        show()
        self.open_page(title, self._icon(symbol), undo)

    def insert_porous(self) -> None:
        if self.geo is None:
            return
        self._open_device("porous", "Poröses Medium", "porous", lambda: self._porous_show(self._porous_part))

    def insert_fan(self) -> None:
        if self.geo is None or not self._fan_fluids():
            return

        def show() -> None:
            fans = self._device_data("internal_fans")
            fans.append(self._new_fan())
            self._fan_show(len(fans) - 1)
            self._devices_changed()

        self._open_device("fan", "Innenlüfter", "fan", show)

    def insert_fixed_temperature(self) -> None:
        if self.geo is None:
            return
        sel = getattr(self, "_selection", None)

        def show() -> None:
            self._fixed_show(None)
            if sel and sel[0] == "body":
                i = self.fixed_page.body.findData(sel[1])
                if i > 0:
                    self.fixed_page.body.setCurrentIndex(i)

        self._open_device("fixedT", "Feste Temperatur", "heat", show)

    def insert_subdomain(self) -> None:
        """Ersten Fluidteilraum im Baum öffnen (Fluid und Anfangswerte)."""
        if self.geo is None:
            return
        it = QTreeWidgetItemIterator(self.tree)
        while it.value():
            item = it.value()
            page, data = item.data(0, self.ROLE) or (None, None)
            if page == "fluids" and isinstance(data, int):
                self.tree.setCurrentItem(item)
                self._open_item(item)
                return
            it += 1

    def device_choices(self) -> list[tuple]:
        """Befehle „Einfügen“: (Text, Symbol, Funktion)."""
        return [("Fluidteilraum …", "regions", self.insert_subdomain),
                ("Poröses Medium …", "porous", self.insert_porous),
                ("Innenlüfter …", "fan", self.insert_fan),
                ("Feste Temperatur …", "heat", self.insert_fixed_temperature)]

    def _devices_menu(self, menu) -> None:
        sub = menu.addMenu("Bauteile und Medien einfügen")
        for text, symbol, fn in self.device_choices():
            sub.addAction(self._icon(symbol), text, fn)

    # ---------------------------------------------------------- Baum
    def _devices_item(self, data) -> None:
        """Eintrag (oder Ordner) im Baum gewählt."""
        kind, key = data if isinstance(data, (list, tuple)) and len(data) == 2 else (None, None)
        page = self.pages.currentIndex()
        if page == self.page_index["porous"]:
            self._porous_show(key if kind == "porous" else self._porous_part)
        elif page == self.page_index["fan"]:
            self._fan_show(key if kind == "fan" else self._fan_index)
        elif page == self.page_index["fixedT"]:
            self._fixed_show(key if kind == "fixedT" else self._fixed_body)
            if kind == "fixedT":
                self._mark_selection(("body", key))

    def _devices_region_text(self, f) -> str:
        t, u = self.start_values.get(f.key, (None, None))
        parts = [] if t is None else [f"{t:g} °C"]
        if u is not None:
            parts.append("v = (" + "; ".join(f"{x:g}" for x in u) + ") m/s")
        return " – Start: " + ", ".join(parts) if parts else ""

    def _devices_tree(self, inputs, gb, setup) -> None:
        from cfd_studio.ui.tree_folders import shown

        def folder(key: str, title: str, page: str, symbol: str, filled) -> object:
            if not filled and not shown(self.settings, key):
                return None
            item = self._item(inputs, title, page, symbol, ("folder", key))
            self._place_before(item, gb)
            return item

        shares, media = self.current_porous(), self._device_data("porous_media")
        po = folder("porous", "Poröse Medien", "porous", "porous", shares)
        for name, share in shares.items():
            m = media.get(name, {})
            text = ("Messkurve" if "curve" in m else f"d = {m.get('d', 0):g} 1/m², f = {m.get('f', 0):g} 1/m"
                    if "d" in m or "f" in m else f"Öffnungsverhältnis {share * 100:.3g} %")
            if m.get("direction"):
                text += f", nur {m['direction'].upper()}"
            self._item(po, f"{name}: {text}", "porous", "porous", ("porous", name))
        fans = self._device_data("internal_fans")
        fl = folder("fans", "Innenlüfter", "fan", "fan", fans)
        names = {f.key: f.name for f in setup.fluids} if setup else {}
        for i, fan in enumerate(fans):
            axis = str(fan.get("axis", "?")).upper()
            self._item(fl, f"{fan.get('name', 'Innenlüfter')}: {names.get(fan.get('fluid'), fan.get('fluid'))}, "
                           f"{axis} = {fan.get('position', 0):g} m, {'+' if fan.get('direction', 1) >= 0 else '−'}"
                           f"{axis}", "fan", "fan", ("fan", i))
        fixed = self._device_data("fixed_temperatures")
        ft = folder("fixedT", "Feste Temperaturen", "fixedT", "heat", fixed)
        for key, t in fixed.items():
            body = next((b.name for b in self.geo.bodies if b.key == key), key)
            self._item(ft, f"{body}: {t:g} °C", "fixedT", "heat", ("fixedT", key))

    # ---------------------------------------------------------- Umbenennen, Duplizieren, Löschen
    def _devices_entry(self, data) -> tuple | None:
        if not (isinstance(data, (list, tuple)) and len(data) == 2):
            return None
        kind, key = data
        known = {"porous": "porous_media", "fixedT": "fixed_temperatures"}
        if kind == "fan":
            return (kind, key) if key < len(self._device_data("internal_fans")) else None
        if kind in known and (kind == "porous" or key in self._device_data(known[kind])):
            return kind, key
        return None

    def _devices_rename(self, kind: str, index, new: str | None) -> bool:
        from PySide6.QtWidgets import QInputDialog

        if kind != "fan":
            return False
        fan = self._device_data("internal_fans")[index]
        if new is None:
            new, ok = QInputDialog.getText(self, "Umbenennen", "Neuer Name:", text=fan.get("name", ""))
            if not ok:
                return False
        if not new.strip() or new.strip() == fan.get("name"):
            return False
        fan["name"] = new.strip()
        self._fan_show(index)
        self._refresh_tree_keep()
        return True

    def _devices_duplicate(self, index: int) -> None:
        def show() -> None:
            fans = self._device_data("internal_fans")
            new = copy.deepcopy(fans[index])
            new["name"] = f"{new.get('name', 'Innenlüfter')} (Kopie)"
            fans.append(new)
            self._fan_show(len(fans) - 1)
            self._devices_changed()

        self._open_device("fan", "Innenlüfter", "fan", show)

    def _devices_delete(self, kind: str, key) -> None:
        self.sidebar.show_tree()
        if kind == "fan":
            del self._device_data("internal_fans")[key]
            self._fan_index = None
        else:       # poröses Medium: zurück zum Öffnungsverhältnis; feste Temperatur: entfällt
            self._device_data({"porous": "porous_media", "fixedT": "fixed_temperatures"}[kind]).pop(key, None)
            self._fixed_body = None
        self._devices_reload()
        self._refresh_tree_keep()
