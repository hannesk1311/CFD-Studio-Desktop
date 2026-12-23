"""Solver- und Ressourceneinstellungen."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QFormLayout, QVBoxLayout, QWidget

from cfd_studio.core.resource_manager import Profile
from cfd_studio.physics.models import SolverControls
from cfd_studio.ui.tree_help import page_heading
from cfd_studio.ui.widgets import decade_combo, heading, info_label, int_spin

DECADES = [1e-3, 1e-4, 1e-5, 1e-6, 1e-7, 1e-8]
PROFILE_LABELS = {
    Profile.BACKGROUND: "Hintergrund – andere Programme bleiben flüssig",
    Profile.BALANCED: "Ausgeglichen",
    Profile.MAXIMUM: "Maximale Leistung",
}


class SolverPanel(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._controls = SolverControls()        # Werte ohne eigenes Feld (Speicherabstand) bleiben erhalten
        layout = QVBoxLayout(self)
        layout.addWidget(page_heading("Solver (SIMPLE, stationär)", "solver"))
        form = QFormLayout()
        self.max_iter = int_spin(10, 100_000, 2000)
        self.res_p = decade_combo(DECADES, 1e-5)
        self.res_u = decade_combo(DECADES, 1e-6)
        self.res_turb = decade_combo(DECADES, 1e-6)
        form.addRow("Max. Iterationen", self.max_iter)
        form.addRow("Residuenziel p", self.res_p)
        form.addRow("Residuenziel U (laminar)", self.res_u)
        form.addRow("Residuenziel k, ω (turbulent)", self.res_turb)
        layout.addLayout(form)

        layout.addWidget(heading("Rechenleistung"))
        form2 = QFormLayout()
        self.profile = QComboBox()
        for p, label in PROFILE_LABELS.items():
            self.profile.addItem(label, p.value)
        self.profile.setCurrentIndex(1)
        form2.addRow("Profil", self.profile)
        layout.addLayout(form2)
        self.hardware = info_label()
        layout.addWidget(self.hardware)
        layout.addStretch()

        self.max_iter.valueChanged.connect(self.changed)
        for w in (self.res_p, self.res_u, self.res_turb, self.profile):
            w.currentIndexChanged.connect(self.changed)

    def show_hardware(self, text: str) -> None:
        self.hardware.setText(text)

    def set_values(self, c: SolverControls, profile: Profile) -> None:
        widgets = (self.max_iter, self.res_p, self.res_u, self.res_turb, self.profile)
        self._controls = c
        for w in widgets:
            w.blockSignals(True)
        self.max_iter.setValue(c.max_iterations)
        for combo, v in ((self.res_p, c.residual_p), (self.res_u, c.residual_u),
                         (self.res_turb, c.residual_turbulence)):
            combo.setCurrentIndex(min(range(len(DECADES)), key=lambda i: abs(DECADES[i] - v)))
        self.profile.setCurrentIndex(self.profile.findData(profile.value))
        for w in widgets:
            w.blockSignals(False)

    def apply(self, c: SolverControls) -> None:
        """Werte aus den Berechnungsoptionen übernehmen (meldet die Änderung wie eine Eingabe)."""
        self.set_values(c, self.selected_profile())
        self.changed.emit()

    def controls(self) -> SolverControls:
        return replace(
            self._controls,
            max_iterations=self.max_iter.value(),
            residual_p=self.res_p.currentData(),
            residual_u=self.res_u.currentData(),
            residual_turbulence=self.res_turb.currentData(),
        )

    def selected_profile(self) -> Profile:
        return Profile(self.profile.currentData())
