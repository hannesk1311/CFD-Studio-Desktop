"""Einstellungsdialog: Verbindung zum Berechnungssystem."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QLineEdit, QPushButton, QVBoxLayout,
)

from cfd_studio.app.config import AppSettings
from cfd_studio.ui.widgets import info_label


class SettingsDialog(QDialog):
    def __init__(self, settings: AppSettings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Einstellungen")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.backend = QComboBox()
        self.backend.addItem("Automatisch (WSL2, falls eingerichtet, sonst Windows direkt)", "auto")
        self.backend.addItem("WSL2", "wsl")
        self.backend.addItem("Windows direkt (ohne WSL)", "windows")
        self.backend.addItem("Lokal (Linux)", "local")
        self.backend.setCurrentIndex(max(0, self.backend.findData(settings.backend)))
        self.distribution = QLineEdit(settings.wsl_distribution)
        self.wsl_bashrc = QLineEdit(settings.wsl_bashrc)
        self.local_bashrc = QLineEdit(settings.local_bashrc)
        self.local_bashrc.setPlaceholderText("leer = automatisch suchen")
        self.windows_dir = QLineEdit(settings.windows_openfoam_dir)
        self.windows_dir.setPlaceholderText("leer = automatisch suchen")
        self.windows_browse = QPushButton("Ordner …")
        self.windows_browse.clicked.connect(self._browse_windows_dir)
        self.windows_info = info_label("")
        row = QHBoxLayout()
        row.addWidget(self.windows_dir, 1)
        row.addWidget(self.windows_browse)
        form.addRow("Berechnungssystem", self.backend)
        form.addRow("OpenFOAM für Windows", row)
        form.addRow("", self.windows_info)
        form.addRow("WSL-Distribution", self.distribution)
        form.addRow("OpenFOAM-bashrc in WSL", self.wsl_bashrc)
        form.addRow("OpenFOAM-bashrc lokal", self.local_bashrc)
        self.view3d = QComboBox()
        self.view3d.addItem("Interaktiv (drehen, zoomen)", "interactive")
        self.view3d.addItem("Bild (falls die 3D-Ansicht leer bleibt)", "static")
        self.view3d.setCurrentIndex(max(0, self.view3d.findData(settings.view3d)))
        form.addRow("3D-Ansicht", self.view3d)
        self.mouse = QComboBox()
        self.mouse.addItem("Wie SolidWorks (Mausradtaste drehen, Rad zurück = heranzoomen)", "solidworks")
        self.mouse.addItem("VTK-Standard (linke Taste drehen, Rad vor = heranzoomen)", "vtk")
        self.mouse.setCurrentIndex(max(0, self.mouse.findData(getattr(settings, "mouse", "solidworks"))))
        form.addRow("Maussteuerung", self.mouse)
        layout.addLayout(form)
        layout.addWidget(self._units_box(settings))
        layout.addWidget(info_label(
            "Tipp für WSL2: Projekte im Linux-Dateisystem ablegen "
            "(\\\\wsl.localhost\\Ubuntu-24.04\\home\\…). Unter C:\\ ist die Berechnung "
            "deutlich langsamer. Bei „Windows direkt“ gehört das Projekt dagegen auf ein "
            "Windows-Laufwerk. Festigkeitsrechnungen (CalculiX) brauchen WSL2."
        ))
        self.windows_dir.editingFinished.connect(self._show_windows_state)
        self.backend.currentIndexChanged.connect(self._show_windows_state)
        self._show_windows_state()
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse_windows_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Ordner mit OpenFOAM für Windows", self.windows_dir.text())
        if folder:
            self.windows_dir.setText(folder)
            self._show_windows_state()

    def _show_windows_state(self, *_args) -> None:
        """Unter dem Ordnerfeld zeigen, ob OpenFOAM für Windows gefunden wird (nur bei dieser Auswahl)."""
        from cfd_studio.solver.openfoam_manager import detect_windows_openfoam

        text = ""
        if self.backend.currentData() == "windows":
            found = detect_windows_openfoam(self.windows_dir.text().strip())
            text = f"Gefunden: {found.version} in {found.install_dir}" if found else "OpenFOAM hier nicht gefunden."
        self.windows_info.setText(text)
        self.windows_info.setVisible(bool(text))

    def _units_box(self, settings: AppSettings) -> QGroupBox:
        from cfd_studio.core import units as un

        box = QGroupBox("Einheiten der Ergebnisse (Tabellen, CSV, Bericht)")
        f = QFormLayout(box)
        u = un.UnitSystem.from_dict(settings.units)
        self.unit_preset = QComboBox()
        self.unit_preset.addItem("– Vorlage –", None)
        for name in un.PRESETS:
            self.unit_preset.addItem(name, name)
        f.addRow("Vorlage", self.unit_preset)
        self.unit_combos = {}
        for key, label, options in (("pressure", "Druck", list(un.PRESSURE)),
                                    ("temperature", "Temperatur", list(un.TEMPERATURE)),
                                    ("mass_flow", "Massenstrom", list(un.MASS_FLOW)),
                                    ("volume_flow", "Volumenstrom", list(un.VOLUME_FLOW)),
                                    ("heat", "Wärmestrom", ["auto", *un.HEAT])):
            c = QComboBox()
            for o in options:
                c.addItem("W, ab 10 kW in kW" if o == "auto" else o, o)
            c.setCurrentIndex(max(0, c.findData(getattr(u, key))))
            f.addRow(label, c)
            self.unit_combos[key] = c

        def preset(i):
            name = self.unit_preset.itemData(i)
            if name:
                for k, c in self.unit_combos.items():
                    c.setCurrentIndex(c.findData(getattr(un.PRESETS[name], k)))

        self.unit_preset.activated.connect(preset)
        return box

    def apply_to(self, settings: AppSettings) -> None:
        settings.units = {k: c.currentData() for k, c in self.unit_combos.items()}
        settings.mouse = self.mouse.currentData()
        settings.backend = self.backend.currentData()
        settings.windows_openfoam_dir = self.windows_dir.text().strip()
        settings.wsl_distribution = self.distribution.text().strip() or "Ubuntu-24.04"
        settings.wsl_bashrc = self.wsl_bashrc.text().strip()
        settings.local_bashrc = self.local_bashrc.text().strip()
        settings.view3d = self.view3d.currentData()
