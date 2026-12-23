"""Fluid, Einlass und Strömungsmodell."""

from __future__ import annotations

import html

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QHeaderView, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from cfd_studio.physics.materials import Fluid, air, water
from cfd_studio.physics.models import FlowSettings, TurbulenceModel
from cfd_studio.physics.thermal import WALL_MODE_LABELS, ThermalSettings
from cfd_studio.ui import icons
from cfd_studio.ui.tree_help import page_heading
from cfd_studio.ui.widgets import double_spin, heading, info_label

WATER, AIR, CUSTOM, CUSTOM_GAS = "water", "air", "custom", "custom_gas"
# Richtwerte k_s in mm (Moody, VDI-Wärmeatlas, gerundet)
ROUGHNESS_PRESETS = (
    ("hydraulisch glatt (0 mm)", 0.0),
    ("Kunststoff, Glas (0,0015 mm)", 0.0015),
    ("Edelstahl, gezogen (0,015 mm)", 0.015),
    ("Stahl, neu (0,05 mm)", 0.05),
    ("Stahl, verzinkt (0,15 mm)", 0.15),
    ("Gusseisen (0,25 mm)", 0.25),
    ("Stahl, angerostet (0,5 mm)", 0.5),
)
TURBULENCE_LABELS = {
    TurbulenceModel.AUTO: "Automatisch (nach Reynolds-Zahl)",
    TurbulenceModel.LAMINAR: "Laminar",
    TurbulenceModel.K_OMEGA_SST: "Turbulent – k-ω SST",
    TurbulenceModel.K_EPSILON: "Turbulent – k-ε (realizable)",
}


class PhysicsPanel(QWidget):
    changed = Signal()
    face_selected = Signal(object)     # STEP-Fläche (Zeile in Einlass-/Wandtabelle) oder None

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)

        layout.addWidget(page_heading("Fluid", "physics"))
        form = QFormLayout()
        self.fluid = QComboBox()
        self.fluid.addItem("Wasser", WATER)
        self.fluid.addItem("Luft", AIR)
        self.fluid.addItem("Benutzerdefinierte Flüssigkeit", CUSTOM)
        self.fluid.addItem("Benutzerdefiniertes Gas", CUSTOM_GAS)
        self.refresh_database()
        self.temperature = double_spin(-50.0, 400.0, 20.0, 1, "°C", 5.0)
        self.pressure = double_spin(0.05, 200.0, 1.01325, 4, "bar (abs.)", 0.1)
        self.density = double_spin(0.001, 30_000.0, 998.2, 4, "kg/m³")
        self.viscosity = double_spin(1e-4, 1e6, 1.002, 5, "mPa·s", 0.01)
        self.sound = double_spin(10.0, 5000.0, 343.0, 1, "m/s", 10.0)
        self.cp = double_spin(100.0, 20_000.0, 4182.0, 0, "J/(kg·K)", 10.0)
        self.conductivity = double_spin(0.001, 500.0, 0.598, 4, "W/(m·K)", 0.01)
        form.addRow("Stoff", self.fluid)
        form.addRow("Temperatur", self.temperature)
        form.addRow("Druck", self.pressure)
        form.addRow("Dichte ρ", self.density)
        form.addRow("Dyn. Viskosität μ", self.viscosity)
        form.addRow("Schallgeschwindigkeit", self.sound)
        form.addRow("Wärmekapazität c_p", self.cp)
        form.addRow("Wärmeleitfähigkeit λ", self.conductivity)
        layout.addLayout(form)
        self.fluid_info = info_label()
        layout.addWidget(self.fluid_info)
        self._form = form

        layout.addWidget(heading("Einlass"))
        form2 = QFormLayout()
        self.inlet_kind = QComboBox()
        self.inlet_kind.addItem("– bitte wählen –", "")            # neues Projekt: Einlass noch offen
        self.inlet_kind.model().item(0).setEnabled(False)
        self.inlet_kind.addItem("Geschwindigkeit (Velocity Inlet)", "velocity")
        self.inlet_kind.addItem("Volumenstrom (Flow Rate Inlet)", "flow_rate")
        self.inlet_kind.addItem("Massenstrom (Mass Flow Inlet)", "mass_flow")
        self.inlet_kind.addItem("Druck (Pressure Inlet, Totaldruck)", "pressure")
        self.inlet_kind.setCurrentIndex(1)
        self.velocity = double_spin(1e-6, 1000.0, 1.0, 4, "m/s", 0.1)
        self.flow_rate = double_spin(1e-6, 1e7, 117.8, 3, "l/min", 1.0)
        self.mass_flow = double_spin(1e-7, 1e5, 1.96, 5, "kg/s", 0.1)
        self.pressure_in = double_spin(1e-3, 1e8, 500.0, 2, "Pa", 10.0)
        self.intensity = double_spin(0.1, 30.0, 5.0, 1, "%", 0.5)
        form2.addRow("Vorgabe", self.inlet_kind)
        form2.addRow("Mittlere Geschwindigkeit", self.velocity)
        form2.addRow("Volumenstrom (gesamt)", self.flow_rate)
        form2.addRow("Massenstrom (gesamt)", self.mass_flow)
        form2.addRow("Totaldruck über Auslass", self.pressure_in)
        form2.addRow("Turbulenzgrad", self.intensity)
        self.roughness = QComboBox()
        self.roughness.setEditable(True)
        for label, mm in ROUGHNESS_PRESETS:
            self.roughness.addItem(label, mm)
        self.roughness.setToolTip("Äquivalente Sandrauheit k_s der Wand in mm. Auswahl oder eigener Wert (z. B. 0,08).")
        form2.addRow("Wandrauheit k_s", self.roughness)
        layout.addLayout(form2)
        layout.addWidget(info_label(
            "Einlass: Anströmung senkrecht zur Einlassfläche. Bei Druckvorgabe ergibt sich der "
            "Volumenstrom aus der Rechnung. Auslass: statischer Druck 0 Pa (Pressure Outlet), "
            "Rückströmung unterbunden. Wand: Haftbedingung, Rauheit wie gewählt (wirkt nur turbulent)."
        ))

        layout.addWidget(heading("Strömungsmodell"))
        form3 = QFormLayout()
        self.turbulence = QComboBox()
        for model, label in TURBULENCE_LABELS.items():
            self.turbulence.addItem(label, model.value)
        form3.addRow("Modell", self.turbulence)
        layout.addLayout(form3)
        self.reynolds = info_label()
        layout.addWidget(self.reynolds)
        layout.addWidget(info_label("Stationär, inkompressibel, Newtonsches Fluid."))

        layout.addWidget(heading("Wärmeübertragung"))
        self.thermal_on = QCheckBox("Wärmeübertragung berechnen (Temperaturfeld)")
        layout.addWidget(self.thermal_on)
        form4 = QFormLayout()
        self.t_inlet = double_spin(-50.0, 400.0, 20.0, 1, "°C", 1.0)
        self.wall_mode = QComboBox()
        for key, label in WALL_MODE_LABELS.items():
            self.wall_mode.addItem(label, key)
        self.t_wall = double_spin(-50.0, 400.0, 60.0, 1, "°C", 1.0)
        self.q_wall = double_spin(-1e7, 1e7, 10_000.0, 0, "W/m²", 500.0)
        self.t_amb = double_spin(-50.0, 400.0, 20.0, 1, "°C", 1.0)
        self.u_ext = double_spin(0.01, 1e6, 10.0, 2, "W/(m²·K)", 1.0)
        self.u_ext.setToolTip("Äußerer Wärmedurchgangskoeffizient: Rohrwand, Dämmung und äußerer Wärmeübergang "
                              "zusammengefasst (z. B. ruhende Luft ≈ 5–10, gedämmt ≈ 0,5–2, Wasserbad ≈ 500)")
        form4.addRow("Einlasstemperatur", self.t_inlet)
        form4.addRow("Wand", self.wall_mode)
        form4.addRow("Wandtemperatur", self.t_wall)
        form4.addRow("Wärmestromdichte", self.q_wall)
        form4.addRow("Umgebungstemperatur", self.t_amb)
        form4.addRow("Wärmedurchgang außen U", self.u_ext)
        layout.addLayout(form4)
        self._form4 = form4
        self.inlet_table = QTableWidget(0, 2)
        self.inlet_table.setHorizontalHeaderLabels(["Einlass", "Temperatur"])
        self.inlet_table.verticalHeader().setVisible(False)
        self.inlet_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.inlet_table.horizontalHeader().setStretchLastSection(True)
        self.inlet_table.setToolTip("Mehrere Einlässe: Temperatur je Einlassfläche, z. B. Mischen warm/kalt")
        layout.addWidget(self.inlet_table)
        self._inlet_tags: list[int] = []
        self._inlet_values: dict[int, float] = {}
        self.wall_table = QTableWidget(0, 3)
        self.wall_table.setHorizontalHeaderLabels(["Wandfläche", "Bedingung", "Wert"])
        self.wall_table.verticalHeader().setVisible(False)
        self.wall_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.wall_table.horizontalHeader().setStretchLastSection(True)
        self.wall_table.setToolTip("Abweichende Bedingung je Wandfläche, z. B. nur den Bogen beheizen. "
                                   "„wie oben“ übernimmt die Wandbedingung darüber.")
        layout.addWidget(self.wall_table)
        self.inlet_table.currentCellChanged.connect(
            lambda row, *_: self.face_selected.emit(self._inlet_tags[row] if 0 <= row < len(self._inlet_tags)
                                                    else None))
        self.wall_table.currentCellChanged.connect(
            lambda row, *_: self.face_selected.emit(self._wall_tags[row] if 0 <= row < len(self._wall_tags)
                                                    else None))
        self._wall_tags: list[int] = []
        self._wall_values: dict[int, tuple[str | None, float]] = {}
        self.thermal_info = info_label(
            "Wärmestromdichte positiv = Heizen, negativ = Kühlen. Berechnet wird die erzwungene "
            "Konvektion auf dem Strömungsfeld mit konstanten Stoffwerten (bei der Fluidtemperatur oben); "
            "Auftrieb und Wärmeleitung in der Rohrwand werden nicht berücksichtigt.")
        layout.addWidget(self.thermal_info)
        layout.addStretch()

        self._form2 = form2
        self.fluid.currentIndexChanged.connect(self._on_fluid)
        self.temperature.valueChanged.connect(self._on_fluid)
        self.pressure.valueChanged.connect(self._on_fluid)
        self.sound.valueChanged.connect(self.changed)
        self.thermal_on.toggled.connect(self._on_thermal)
        self.wall_mode.currentIndexChanged.connect(self._on_thermal)
        for w in (self.cp, self.conductivity, self.t_inlet, self.t_wall, self.q_wall, self.t_amb, self.u_ext):
            w.valueChanged.connect(self.changed)
        self.inlet_kind.currentIndexChanged.connect(self._on_inlet_kind)
        for w in (self.density, self.viscosity, self.velocity, self.flow_rate, self.mass_flow,
                  self.pressure_in, self.intensity):
            w.valueChanged.connect(self.changed)
        self.turbulence.currentIndexChanged.connect(self.changed)
        self.roughness.currentIndexChanged.connect(self.changed)
        self.roughness.lineEdit().editingFinished.connect(self.changed)
        self._update_fluid_rows()
        self._on_inlet_kind()
        self._show_thermal_rows()

    def _show_thermal_rows(self) -> None:
        on = self.thermal_on.isChecked()
        mode = self.wall_mode.currentData()
        multi = len(self._inlet_tags) > 1
        self._form4.setRowVisible(self.t_inlet, on and not multi)
        self._form4.setRowVisible(self.wall_mode, on)
        self.inlet_table.setVisible(on and multi)
        self.wall_table.setVisible(on and len(self._wall_tags) > 1)
        self._form4.setRowVisible(self.t_wall, on and mode == "temperature")
        self._form4.setRowVisible(self.q_wall, on and mode == "heat_flux")
        self._form4.setRowVisible(self.t_amb, on and mode == "convection")
        self._form4.setRowVisible(self.u_ext, on and mode == "convection")
        self.thermal_info.setVisible(on)

    def set_inlets(self, tags: list[int]) -> None:
        """Einlassflächen der Geometrie (für Temperaturen je Einlass)."""
        tags = sorted(int(x) for x in tags)
        self._store_inlet_values()
        if tags == self._inlet_tags:
            return
        self._inlet_tags = tags
        for row in range(self.inlet_table.rowCount()):
            w = self.inlet_table.cellWidget(row, 1)
            if w is not None:
                self.inlet_table.removeCellWidget(row, 1)
                w.deleteLater()
        self.inlet_table.setRowCount(0)
        self.inlet_table.setRowCount(len(tags))
        for row, tag in enumerate(tags):
            self.inlet_table.setItem(row, 0, QTableWidgetItem(f"F{tag}"))
            spin = double_spin(-50.0, 400.0, self._inlet_values.get(tag, self.t_inlet.value()), 1, "°C", 1.0)
            spin.valueChanged.connect(self.changed)
            self.inlet_table.setCellWidget(row, 1, spin)
        self.inlet_table.resizeRowsToContents()
        rows_h = sum(self.inlet_table.rowHeight(r) for r in range(len(tags)))
        self.inlet_table.setFixedHeight(self.inlet_table.horizontalHeader().height() + rows_h + 4)
        self._show_thermal_rows()

    FACE_MODE_ITEMS = (("wie oben", None), ("Wandtemperatur", "temperature"),
                       ("Wärmestromdichte", "heat_flux"), ("adiabat", "adiabatic"))

    def set_walls(self, tags: list[int]) -> None:
        """Wandflächen der Geometrie (für Bedingungen je Fläche)."""
        tags = sorted(int(x) for x in tags)
        self._store_wall_values()
        if tags == self._wall_tags:
            return
        self._wall_tags = tags
        for row in range(self.wall_table.rowCount()):
            for col in (1, 2):
                w = self.wall_table.cellWidget(row, col)
                if w is not None:
                    self.wall_table.removeCellWidget(row, col)
                    w.deleteLater()
        self.wall_table.setRowCount(0)
        self.wall_table.setRowCount(len(tags))
        for row, tag in enumerate(tags):
            mode, value = self._wall_values.get(tag, (None, 60.0))
            self.wall_table.setItem(row, 0, QTableWidgetItem(f"F{tag}"))
            combo = QComboBox()
            for label, key in self.FACE_MODE_ITEMS:
                combo.addItem(label, key)
            combo.setCurrentIndex(max(0, combo.findData(mode)))
            spin = double_spin(-1e7, 1e7, value, 1, "", 1.0)
            spin.setMinimumWidth(110)
            combo.currentIndexChanged.connect(lambda _=0, c=combo, s=spin: self._on_face_mode(c, s))
            spin.valueChanged.connect(self.changed)
            self.wall_table.setCellWidget(row, 1, combo)
            self.wall_table.setCellWidget(row, 2, spin)
            self._style_face_spin(combo, spin)
        self.wall_table.resizeRowsToContents()
        rows_h = sum(self.wall_table.rowHeight(r) for r in range(len(tags)))
        self.wall_table.setFixedHeight(min(self.wall_table.horizontalHeader().height() + rows_h + 4, 260))
        self._show_thermal_rows()

    @staticmethod
    def _style_face_spin(combo, spin) -> None:
        mode = combo.currentData()
        spin.setEnabled(mode in ("temperature", "heat_flux"))
        spin.setSuffix({"temperature": " °C", "heat_flux": " W/m²"}.get(mode, ""))

    def _on_face_mode(self, combo, spin) -> None:
        self._style_face_spin(combo, spin)
        self.changed.emit()

    def _store_wall_values(self) -> None:
        for row, tag in enumerate(self._wall_tags):
            combo, spin = self.wall_table.cellWidget(row, 1), self.wall_table.cellWidget(row, 2)
            if combo is not None and spin is not None:
                self._wall_values[tag] = (combo.currentData(), spin.value())

    def _store_inlet_values(self) -> None:
        for row, tag in enumerate(self._inlet_tags):
            w = self.inlet_table.cellWidget(row, 1)
            if w is not None:
                self._inlet_values[tag] = w.value()

    def _on_thermal(self) -> None:
        self._show_thermal_rows()
        self.changed.emit()

    DB_PREFIX = "db:"

    def refresh_database(self) -> None:
        """Fluide der Werkstoff- und Fluiddatenbank in die Auswahl übernehmen."""
        from cfd_studio.core.material_db import all_fluids

        current = self.fluid.currentData()
        self.fluid.blockSignals(True)
        for i in reversed(range(self.fluid.count())):
            if str(self.fluid.itemData(i)).startswith(self.DB_PREFIX):
                self.fluid.removeItem(i)
        for key, m in all_fluids().items():
            self.fluid.addItem(f"{m.name} (Datenbank)", self.DB_PREFIX + key)
        idx = self.fluid.findData(current)
        self.fluid.setCurrentIndex(idx if idx >= 0 else 0)
        self.fluid.blockSignals(False)

    def _db_fluid(self, key: str) -> Fluid | None:
        from cfd_studio.core.project_setup import make_fluid

        try:
            return make_fluid(key, self.temperature.value(), self.pressure.value())
        except ValueError:                             # Stoff steht nicht mehr in der Datenbank
            return None

    def _computed(self) -> Fluid | None:
        """Stoffwerte für Wasser/Luft aus Temperatur und Druck, Datenbankstoffe mit festen Werten."""
        kind = self.fluid.currentData()
        if str(kind).startswith(self.DB_PREFIX):
            return self._db_fluid(kind)
        try:
            if kind == WATER:
                return water(self.temperature.value())
            if kind == AIR:
                return air(self.temperature.value(), self.pressure.value() * 1e5)
        except ValueError as exc:
            self.fluid_info.setText(f"{icons.inline_html('warn')}&nbsp;{html.escape(str(exc))}")
        return None

    def _update_fluid_rows(self) -> None:
        kind = self.fluid.currentData()
        custom = kind in (CUSTOM, CUSTOM_GAS)
        db_fluid = self._computed() if str(kind).startswith(self.DB_PREFIX) else None
        self._form.setRowVisible(self.temperature, kind in (WATER, AIR) or db_fluid is not None)
        self._form.setRowVisible(self.pressure, kind == AIR or (db_fluid is not None and db_fluid.is_gas))
        self._form.setRowVisible(self.sound, kind == CUSTOM_GAS)
        self.density.setEnabled(custom)
        self.viscosity.setEnabled(custom)
        self.cp.setEnabled(custom)
        self.conductivity.setEnabled(custom)
        if kind == WATER:
            self.temperature.setRange(0.0, 100.0)
        elif kind == AIR:
            self.temperature.setRange(-50.0, 400.0)
        elif db_fluid is not None:
            self.temperature.setRange(-100.0, 1000.0)
        f = self._computed()
        if f is not None:
            for w, v in ((self.density, f.density), (self.viscosity, f.dynamic_viscosity * 1000.0),
                         (self.cp, f.cp), (self.conductivity, f.conductivity)):
                w.blockSignals(True)
                w.setValue(v)
                w.blockSignals(False)
            extra = f" · Schallgeschwindigkeit {f.speed_of_sound:.0f} m/s" if f.is_gas else ""
            self.fluid_info.setText(
                f"ρ = {f.density:.4g} kg/m³ · μ = {f.dynamic_viscosity * 1000:.4g} mPa·s · "
                f"ν = {f.kinematic_viscosity * 1e6:.4g} mm²/s · Pr = {f.prandtl:.3g}{extra}"
                + (" (ideales Gas, Sutherland)" if f.is_gas else " (1 bar)"))
        elif custom:
            self.fluid_info.setText("Konstante Stoffwerte. Gas: Schallgeschwindigkeit für die Machzahl-Prüfung.")

    def _on_fluid(self) -> None:
        self._update_fluid_rows()
        self.changed.emit()

    def _inlet_widgets(self) -> dict:
        """Art → (Eingabefeld, Faktor zur SI-Einheit)."""
        return {"velocity": (self.velocity, 1.0), "flow_rate": (self.flow_rate, 1 / 6e4),
                "mass_flow": (self.mass_flow, 1.0), "pressure": (self.pressure_in, 1.0)}

    @property
    def inlet_set(self) -> bool:
        """False, solange die Einlassvorgabe eines neuen Projekts noch nicht gewählt ist."""
        return bool(self.inlet_kind.currentData())

    def open_inlet(self) -> None:
        """Neues Projekt aus dem Assistenten: Einlass bewusst wählen lassen (wie in Flow)."""
        self.inlet_kind.blockSignals(True)
        self.inlet_kind.setCurrentIndex(0)
        self.inlet_kind.blockSignals(False)
        self._show_inlet_rows()

    def _show_inlet_rows(self) -> None:
        kind = self.inlet_kind.currentData()
        for k, (w, _) in self._inlet_widgets().items():
            self._form2.setRowVisible(w, k == kind)

    def _on_inlet_kind(self) -> None:
        self._show_inlet_rows()
        self.changed.emit()

    def show_reynolds(self, text: str) -> None:
        self.reynolds.setText(text)

    def set_flow(self, f: FlowSettings) -> None:
        widgets = (self.fluid, self.temperature, self.pressure, self.sound, self.density, self.viscosity,
                   self.inlet_kind, self.velocity, self.flow_rate, self.mass_flow, self.pressure_in,
                   self.intensity, self.turbulence, self.cp, self.conductivity, self.thermal_on,
                   self.t_inlet, self.wall_mode, self.t_wall, self.q_wall, self.t_amb, self.u_ext)
        for w in widgets:
            w.blockSignals(True)
        fl = f.fluid
        if fl.name.startswith("Wasser") and not fl.is_gas:   # auch ältere Projekte ohne Temperatur
            key = WATER
        elif fl.name.startswith("Luft") and fl.is_gas:
            key = AIR
        else:
            key = CUSTOM_GAS if fl.is_gas else CUSTOM
            from cfd_studio.core.material_db import all_fluids

            for k, m in all_fluids().items():          # Stoff aus der Datenbank
                if m.name == fl.name and (m.kind == "gas") == fl.is_gas:
                    key = self.DB_PREFIX + k
        self.fluid.setCurrentIndex(max(0, self.fluid.findData(key)))
        self.temperature.setRange(-50.0, 400.0)
        self.temperature.setValue(fl.temperature if fl.temperature is not None else 20.0)
        if fl.pressure is not None:
            self.pressure.setValue(fl.pressure / 1e5)
        if fl.speed_of_sound is not None:
            self.sound.setValue(fl.speed_of_sound)
        self.density.setValue(fl.density)
        self.viscosity.setValue(fl.dynamic_viscosity * 1000.0)
        if fl.cp is not None:
            self.cp.setValue(fl.cp)
        if fl.conductivity is not None:
            self.conductivity.setValue(fl.conductivity)
        th = f.thermal
        self.thermal_on.setChecked(th is not None)
        if th is not None:
            self.t_inlet.setValue(th.inlet_temperature)
            self._inlet_values = dict(th.inlet_temperatures)
            self._wall_values = {f: (m, v) for f, m, v in th.wall_overrides}
            for row, tag in enumerate(self._wall_tags):
                combo, spin = self.wall_table.cellWidget(row, 1), self.wall_table.cellWidget(row, 2)
                if combo is not None:
                    mode, value = self._wall_values.get(tag, (None, spin.value()))
                    for w in (combo, spin):
                        w.blockSignals(True)
                    combo.setCurrentIndex(max(0, combo.findData(mode)))
                    spin.setValue(value)
                    self._style_face_spin(combo, spin)
                    for w in (combo, spin):
                        w.blockSignals(False)
            for row, tag in enumerate(self._inlet_tags):
                w = self.inlet_table.cellWidget(row, 1)
                if w is not None:
                    w.blockSignals(True)
                    w.setValue(self._inlet_values.get(tag, th.inlet_temperature))
                    w.blockSignals(False)
            self.wall_mode.setCurrentIndex(max(0, self.wall_mode.findData(th.wall_mode)))
            self.t_wall.setValue(th.wall_temperature)
            self.q_wall.setValue(th.wall_heat_flux)
            self.t_amb.setValue(th.ambient_temperature)
            self.u_ext.setValue(th.external_htc)
        self.inlet_kind.setCurrentIndex(max(0, self.inlet_kind.findData(f.inlet_kind)))
        widget, factor = self._inlet_widgets()[f.inlet_kind]
        widget.setValue(f.inlet_value / factor)
        self.intensity.setValue(f.turbulence_intensity * 100.0)
        self.turbulence.setCurrentIndex(self.turbulence.findData(f.turbulence.value))
        self.set_roughness_mm(f.wall_roughness * 1000.0)
        for w in widgets:
            w.blockSignals(False)
        self._show_inlet_rows()
        self._update_fluid_rows()
        self._show_thermal_rows()

    def values(self) -> dict:
        """Teilwerte für :class:`FlowSettings` (ohne Solvereinstellungen)."""
        key = self.fluid.currentData()
        fluid = self._computed()
        if fluid is None:
            gas = key == CUSTOM_GAS
            fluid = Fluid("Benutzerdefiniertes Gas" if gas else "Benutzerdefinierte Flüssigkeit",
                          self.density.value(), self.viscosity.value() / 1000.0,
                          "gas" if gas else "liquid",
                          speed_of_sound=self.sound.value() if gas else None,
                          cp=self.cp.value(), conductivity=self.conductivity.value())
        kind = self.inlet_kind.currentData() or "velocity"         # offen: Start ist gesperrt, Wert ohne Bedeutung
        widget, factor = self._inlet_widgets()[kind]
        return {
            "fluid": fluid,
            "inlet_kind": kind,
            "inlet_value": widget.value() * factor,
            "turbulence": TurbulenceModel(self.turbulence.currentData()),
            "turbulence_intensity": self.intensity.value() / 100.0,
            "thermal": self.thermal(),
            "wall_roughness": self.roughness_mm() / 1000.0,
        }

    def roughness_mm(self) -> float:
        """k_s in mm aus Auswahl oder freier Eingabe (Dezimalkomma erlaubt; ungültig → 0)."""
        idx = self.roughness.currentIndex()
        text = self.roughness.currentText().strip()
        if idx >= 0 and text == self.roughness.itemText(idx):
            return float(self.roughness.itemData(idx))
        try:
            return max(0.0, float(text.split()[0].replace(",", ".")))
        except (ValueError, IndexError):
            return 0.0

    def set_roughness_mm(self, mm: float) -> None:
        self.roughness.blockSignals(True)
        idx = next((i for i in range(self.roughness.count()) if abs(self.roughness.itemData(i) - mm) < 1e-12), -1)
        if idx >= 0:
            self.roughness.setCurrentIndex(idx)
        else:
            self.roughness.setEditText(f"{mm:g}".replace(".", ","))
        self.roughness.blockSignals(False)

    def thermal(self) -> ThermalSettings | None:
        if not self.thermal_on.isChecked():
            return None
        per_inlet = ()
        t_in = self.t_inlet.value()
        if len(self._inlet_tags) > 1:
            self._store_inlet_values()
            per_inlet = tuple((tag, self._inlet_values.get(tag, t_in)) for tag in self._inlet_tags)
            t_in = per_inlet[0][1]
        return ThermalSettings(inlet_temperature=t_in, wall_mode=self.wall_mode.currentData(),
                               wall_temperature=self.t_wall.value(), wall_heat_flux=self.q_wall.value(),
                               ambient_temperature=self.t_amb.value(), external_htc=self.u_ext.value(),
                               inlet_temperatures=per_inlet, wall_overrides=self._wall_overrides())

    def _wall_overrides(self) -> tuple:
        if len(self._wall_tags) <= 1:
            return ()
        self._store_wall_values()
        return tuple((tag, mode, value) for tag, (mode, value) in sorted(self._wall_values.items())
                     if mode and tag in self._wall_tags)
