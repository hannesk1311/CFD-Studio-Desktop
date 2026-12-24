"""Kleine Eigenschaftsseiten des Analysebaums."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from cfd_studio.postprocessing.features import GROUP_LABELS, KINDS
from cfd_studio.ui.widgets import heading, info_label

GROUP_HINTS = {
    "cut": "Schnittdarstellungen zeigen eine Größe (Geschwindigkeit, Druck, Temperatur …) auf einer Ebene "
           "durch das Fluid – als Farbkonturen, Pfeile oder beides.",
    "surface": "Oberflächendarstellungen färben die Wände nach einer Größe, z. B. Wanddruck oder Wärmestromdichte.",
    "iso": "Isoflächen verbinden alle Punkte gleichen Werts, z. B. eine Geschwindigkeit (Totwassergebiete) "
           "oder eine Temperatur (Ausbreitung warmen Fluids).",
    "trajectories": "Stromlinien folgen dem Fluid ab dem Einlass und zeigen Wirbel und Umlenkungen.",
    "xy": "XY-Darstellungen zeigen eine Größe entlang einer geraden Linie durch das Modell.",
    "point": "Punktparameter zeigen alle Größen an einer Stelle.",
    "area": "Oberflächenparameter zeigen Mittelwert, Grenzen und Wärmestrom auf gewählten Flächen.",
    "volume": "Volumenparameter zeigen Mittelwert und Grenzen in einem Fluid oder Festkörper.",
}


class GroupPanel(QWidget):
    """Seite einer Gruppe im Ergebnisbaum (z. B. „Schnittdarstellungen“)."""

    insert_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.kind = "cut"
        layout = QVBoxLayout(self)
        self.title = heading("")
        self.hint = info_label()
        self.button = QPushButton()
        self.button.clicked.connect(lambda: self.insert_requested.emit(self.kind))
        layout.addWidget(self.title)
        layout.addWidget(self.hint)
        layout.addWidget(self.button)
        layout.addWidget(info_label("Tipp: Rechtsklick auf die Gruppe im Analysebaum → „Einfügen …“. "
                                    "Häkchen am Objekt blendet es ein oder aus; mehrere Objekte werden "
                                    "gemeinsam dargestellt."))
        layout.addStretch()
        self.set_kind("cut")

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        self.title.setText(f"<b>{GROUP_LABELS[kind]}</b>")
        self.hint.setText(GROUP_HINTS[kind])
        self.button.setText(f"{KINDS[kind]} einfügen")


class RegionsPanel(QWidget):
    """Fluidbereiche: Hauptbereich (Seite „Geometrie“) und weitere Fluidvolumen
    mit eigenem Fluid, Einlass und Einlasstemperatur; dazu die Trennwand."""

    changed = Signal()
    add_requested = Signal()
    remove_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import (
            QComboBox, QFormLayout, QHBoxLayout, QHeaderView, QListWidget, QTableWidget,
        )

        from cfd_studio.solver.heat_exchanger import WALL_MATERIALS
        from cfd_studio.ui.widgets import double_spin

        self.regions = []            # Referenzen auf Project.regions
        self.current = None
        layout = QVBoxLayout(self)
        layout.addWidget(heading("Fluid-Teilgebiete"))
        layout.addWidget(info_label(
            "Ein Fluidbereich ist ein eigenes Fluidvolumen (eigene STEP-Datei) mit eigenem Fluid, Einlass und "
            "Auslass. Bereiche, deren Wände sich gegenüberliegen, tauschen über diese Trennwand Wärme aus – "
            "so wird z. B. ein Doppelrohr- oder Rohrbündel-Wärmetauscher berechnet. Der Hauptbereich wird auf "
            "den Seiten „Geometrie“ und „Randbedingungen“ eingestellt."))
        self.list = QListWidget()
        self.list.setMaximumHeight(110)
        layout.addWidget(self.list)
        row = QHBoxLayout()
        self.add_btn = QPushButton("Fluidbereich hinzufügen (STEP) …")
        self.remove_btn = QPushButton("Entfernen")
        row.addWidget(self.add_btn)
        row.addWidget(self.remove_btn)
        layout.addLayout(row)

        self.editor = QWidget()
        ed = QVBoxLayout(self.editor)
        ed.setContentsMargins(0, 0, 0, 0)
        self.step_label = info_label()
        ed.addWidget(self.step_label)
        self.roles = QTableWidget(0, 3)
        self.roles.setHorizontalHeaderLabels(["Fläche", "Fläche [cm²]", "Zuordnung"])
        self.roles.verticalHeader().setVisible(False)
        self.roles.horizontalHeader().setStretchLastSection(True)
        self.roles.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        ed.addWidget(self.roles)
        form = QFormLayout()
        self.fluid = QComboBox()
        self.fluid.addItem("Wasser", "water")
        self.fluid.addItem("Luft", "air")
        self.temp_props = double_spin(-50.0, 400.0, 20.0, 1, "°C", 5.0)
        self.inlet_kind = QComboBox()
        self.inlet_kind.addItem("Geschwindigkeit", "velocity")
        self.inlet_kind.addItem("Volumenstrom", "flow_rate")
        self.inlet_value = double_spin(1e-6, 1e6, 0.5, 4, "", 0.1)
        self.t_inlet = double_spin(-50.0, 400.0, 20.0, 1, "°C", 1.0)
        form.addRow("Fluid", self.fluid)
        form.addRow("Stoffwerte bei", self.temp_props)
        form.addRow("Einlassvorgabe", self.inlet_kind)
        form.addRow("Wert", self.inlet_value)
        form.addRow("Einlasstemperatur", self.t_inlet)
        ed.addLayout(form)
        ed.addWidget(info_label("Äußere Wände dieses Bereichs (nicht an einer Trennwand) sind adiabat."))
        layout.addWidget(self.editor)

        layout.addWidget(heading("Trennwand zwischen den Bereichen"))
        form2 = QFormLayout()
        self.material = QComboBox()
        for name, lam in WALL_MATERIALS.items():
            self.material.addItem(f"{name} (λ = {lam:g} W/(m·K))", name)
        self.material.addItem("benutzerdefiniert", "custom")
        self.conductivity = double_spin(0.01, 2000.0, 50.0, 2, "W/(m·K)", 1.0)
        self.max_gap = double_spin(0.1, 100.0, 5.0, 2, "mm", 0.5)
        self.max_gap.setToolTip("Größter Abstand gegenüberliegender Wände, die als Trennwand gelten "
                                "(etwas mehr als die Wanddicke). Die Wanddicke selbst wird aus dem Abstand bestimmt.")
        form2.addRow("Werkstoff", self.material)
        form2.addRow("Wärmeleitfähigkeit", self.conductivity)
        form2.addRow("Max. Wandabstand", self.max_gap)
        layout.addLayout(form2)
        layout.addStretch()

        self.add_btn.clicked.connect(self.add_requested)
        self.remove_btn.clicked.connect(
            lambda: self.remove_requested.emit(self.current.name) if self.current is not None else None)
        self.list.currentRowChanged.connect(self._on_row)
        for w in (self.fluid, self.inlet_kind, self.material):
            w.currentIndexChanged.connect(self._commit)
        for w in (self.temp_props, self.inlet_value, self.t_inlet, self.conductivity, self.max_gap):
            w.valueChanged.connect(self._commit)
        self._loading = False
        self._wall = {"material": "Stahl", "conductivity": 50.0, "max_gap": 0.005}
        self.editor.hide()

    # ------------------------------------------------------------------ Daten
    def set_regions(self, regions: list, models: dict, wall: dict) -> None:
        """``regions``: Project.regions (werden direkt bearbeitet); ``models``: Name → StepModel."""
        self.regions, self.models = regions, models
        self._loading = True
        self._wall = dict(wall)
        self.material.setCurrentIndex(max(0, self.material.findData(wall["material"])))
        self.conductivity.setValue(wall["conductivity"])
        self.max_gap.setValue(wall["max_gap"] * 1000.0)
        self.conductivity.setEnabled(wall["material"] == "custom")
        current = self.current.name if self.current is not None else None
        self.list.clear()
        self.list.addItem("Hauptbereich (Seiten „Geometrie“ und „Randbedingungen“)")
        for r in regions:
            self.list.addItem(r.name)
        self._loading = False
        names = [r.name for r in regions]
        self.list.setCurrentRow(names.index(current) + 1 if current in names else 0)

    def wall(self) -> dict:
        return dict(self._wall)

    def _on_row(self, row: int) -> None:
        self.current = self.regions[row - 1] if 1 <= row <= len(self.regions) else None
        self.remove_btn.setEnabled(self.current is not None)
        self.editor.setVisible(self.current is not None)
        if self.current is None:
            return
        self._loading = True
        reg = self.current
        model = self.models.get(reg.name)
        self.step_label.setText(f"STEP: {reg.step_file}" + (
            f" · Volumen {model.volume * 1e6:.4g} cm³" if model is not None else ""))
        self.roles.setRowCount(0)
        if model is not None:
            from PySide6.QtWidgets import QComboBox, QTableWidgetItem

            self.roles.setRowCount(len(model.faces))
            for i, f in enumerate(model.faces):
                self.roles.setItem(i, 0, QTableWidgetItem(f"F{f.tag} ({f.kind})"))
                self.roles.setItem(i, 1, QTableWidgetItem(f"{f.area * 1e4:.4g}"))
                combo = QComboBox()
                for key, label in (("wall", "Wand"), ("inlet", "Einlass"), ("outlet", "Auslass")):
                    combo.addItem(label, key)
                combo.setCurrentIndex(max(0, combo.findData(reg.face_roles.get(f.tag, "wall"))))
                combo.currentIndexChanged.connect(self._commit)
                self.roles.setCellWidget(i, 2, combo)
            self.roles.setFixedHeight(min(28 * len(model.faces) + 30, 200))
        fl = reg.flow
        self.fluid.setCurrentIndex(1 if fl.fluid.is_gas else 0)
        self.temp_props.setValue(fl.fluid.temperature if fl.fluid.temperature is not None else 20.0)
        self.inlet_kind.setCurrentIndex(max(0, self.inlet_kind.findData(fl.inlet_kind)))
        factor = 6e4 if fl.inlet_kind == "flow_rate" else 1.0
        self.inlet_value.setSuffix(" l/min" if fl.inlet_kind == "flow_rate" else " m/s")
        self.inlet_value.setValue(fl.inlet_value * factor)
        self.t_inlet.setValue(fl.thermal.inlet_temperature if fl.thermal else 20.0)
        self._loading = False

    def _commit(self) -> None:
        if self._loading:
            return
        from dataclasses import replace

        from cfd_studio.physics.materials import air, water
        from cfd_studio.physics.thermal import ThermalSettings
        from cfd_studio.solver.heat_exchanger import WALL_MATERIALS

        mat = self.material.currentData()
        self.conductivity.setEnabled(mat == "custom")
        if mat != "custom":
            self.conductivity.blockSignals(True)
            self.conductivity.setValue(WALL_MATERIALS[mat])
            self.conductivity.blockSignals(False)
        self._wall = {"material": mat, "conductivity": self.conductivity.value(),
                      "max_gap": self.max_gap.value() / 1000.0}
        reg = self.current
        if reg is not None:
            model = self.models.get(reg.name)
            if model is not None:
                reg.face_roles = {f.tag: self.roles.cellWidget(i, 2).currentData()
                                  for i, f in enumerate(model.faces) if self.roles.cellWidget(i, 2) is not None}
            try:
                fluid = (air(self.temp_props.value()) if self.fluid.currentData() == "air"
                         else water(min(max(self.temp_props.value(), 0.0), 100.0)))
            except ValueError:
                fluid = reg.flow.fluid
            kind = self.inlet_kind.currentData()
            self.inlet_value.setSuffix(" l/min" if kind == "flow_rate" else " m/s")
            value = self.inlet_value.value() / (6e4 if kind == "flow_rate" else 1.0)
            thermal = replace(reg.flow.thermal or ThermalSettings(wall_mode="adiabatic"),
                              inlet_temperature=self.t_inlet.value(), wall_mode="adiabatic")
            reg.flow = replace(reg.flow, fluid=fluid, inlet_kind=kind, inlet_value=value, thermal=thermal)
        self.changed.emit()


class StartPage(QWidget):
    """Startseite: Assistent, Öffnen, zuletzt geöffnete Projekte, Beispiele."""

    action_requested = Signal(str)        # "wizard", "template", "open", "example", "example_bundle", "cht", "guide"
    recent_requested = Signal(str)        # Pfad eines zuletzt geöffneten Projekts

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtCore import QSize, Qt
        from PySide6.QtWidgets import QGridLayout, QListWidget, QToolButton

        from cfd_studio.ui.icons import icon

        outer = QVBoxLayout(self)
        outer.setContentsMargins(40, 30, 40, 30)
        title = heading("<span style='font-size:20pt'>CFD Studio</span>")
        outer.addWidget(title)
        outer.addWidget(info_label("Strömung und Wärmeübertragung für STEP-Geometrien – mit OpenFOAM."))
        grid = QGridLayout()
        grid.setSpacing(14)
        buttons = (
            ("wizard", "Neues Projekt\n(Assistent)", "wizard"),
            ("template", "Neu aus Vorlage …", "report"),
            ("open", "Projekt öffnen …", "project"),
            ("example", "Beispiel:\n90°-Rohrbogen", "geometry"),
            ("example_bundle", "Beispiel:\nRohrbündel-Wärmetauscher", "regions"),
            ("guide", "Erste Schritte\n(Anleitung)", "inputs"),
        )
        self.buttons = {}
        for i, (key, text, ic) in enumerate(buttons):
            b = QToolButton()
            b.setText(text)
            b.setIcon(icon(ic))
            b.setIconSize(QSize(48, 48))
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setMinimumSize(132, 110)
            b.clicked.connect(lambda _=False, k=key: self.action_requested.emit(k))
            grid.addWidget(b, 0, i)
            self.buttons[key] = b
        outer.addLayout(grid)
        outer.addSpacing(16)
        outer.addWidget(heading("Zuletzt geöffnet"))
        self.recent = QListWidget()
        self.recent.setMaximumHeight(180)
        self.recent.itemActivated.connect(lambda item: self.recent_requested.emit(item.text()))
        self.recent.itemDoubleClicked.connect(lambda item: self.recent_requested.emit(item.text()))
        outer.addWidget(self.recent)
        outer.addStretch()

    def set_recent(self, paths: list[str]) -> None:
        self.recent.clear()
        for p in paths:
            self.recent.addItem(p)
        if not paths:
            self.recent.addItem("– noch keine –")
            self.recent.item(0).setFlags(self.recent.item(0).flags() & ~self.recent.item(0).flags())
