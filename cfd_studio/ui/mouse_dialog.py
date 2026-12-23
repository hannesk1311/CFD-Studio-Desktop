"""Maussteuerung der 3D-Ansicht ausprobieren: Das Fenster bleibt offen, jede Änderung gilt sofort."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QPlainTextEdit,
    QPushButton, QVBoxLayout,
)

from cfd_studio.ui.mouse_style import LEFT_CHOICES, MIDDLE_CHOICES, PRESETS, UP_CHOICES, MouseOptions


class MouseDialog(QDialog):
    """``apply(style, options)`` setzt die Steuerung in allen 3D-Ansichten; ``save()`` sichert die Einstellungen."""

    def __init__(self, settings, apply, save, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Maussteuerung ausprobieren")
        self.setWindowModality(Qt.NonModal)          # Grafik daneben weiter bedienbar
        self.setMinimumWidth(430)
        self.settings, self._apply, self._save = settings, apply, save
        self._loading = False
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Änderungen gelten sofort in der 3D-Ansicht – einfach daneben ausprobieren."))
        form = QFormLayout()
        self.preset = QComboBox()
        self.preset.addItem("– Vorlage wählen –", None)
        for name in PRESETS:
            self.preset.addItem(name, name)
        form.addRow("Vorlage", self.preset)
        self.left = QComboBox()
        for k, v in LEFT_CHOICES.items():
            self.left.addItem(v, k)
        self.middle = QComboBox()
        for k, v in MIDDLE_CHOICES.items():
            self.middle.addItem(v, k)
        form.addRow("Linke Maustaste", self.left)
        form.addRow("Mausradtaste gedrückt", self.middle)
        self.invert = QCheckBox("Mausrad umkehren (vor = heranzoomen)")
        self.at_cursor = QCheckBox("Heranzoomen holt die Stelle unter dem Mauszeiger zur Bildmitte")
        self.dbl = QCheckBox("Doppelklick der drehenden Taste passt die Ansicht ein")
        self.gestures = QCheckBox("Mausgesten: rechte Taste ziehen wählt Oben, Rechts, Unten oder Links")
        self.perspective = QCheckBox("Perspektive (SolidWorks: aus)")
        for w in (self.invert, self.at_cursor, self.dbl, self.gestures, self.perspective):
            form.addRow(w)
        self.up_axis = QComboBox()
        for k, v in UP_CHOICES.items():
            self.up_axis.addItem(v, k)
        self.up_axis.setToolTip("Hochachse der Standardansichten")
        form.addRow("Im Bild oben", self.up_axis)
        self.factor = QDoubleSpinBox()
        self.factor.setRange(1.02, 2.0)
        self.factor.setSingleStep(0.01)
        self.factor.setDecimals(2)
        form.addRow("Zoom je Radraste", self.factor)
        self.speed = QDoubleSpinBox()
        self.speed.setRange(0.1, 5.0)
        self.speed.setSingleStep(0.1)
        self.speed.setDecimals(1)
        form.addRow("Drehgeschwindigkeit", self.speed)
        lay.addLayout(form)
        lay.addWidget(QLabel("Strg + Taste: verschieben · Umschalt + Taste: zoomen · Alt + Taste: rollen"))
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setMaximumHeight(90)
        lay.addWidget(self.text)
        row = QHBoxLayout()
        self.btn_copy = QPushButton("Einstellung als Text kopieren")
        self.btn_copy.setToolTip("Zum Weitergeben, wenn du die Einstellung als Standard festlegen möchtest")
        self.btn_reset = QPushButton("Zurücksetzen")
        btn_close = QPushButton("Schließen")
        row.addWidget(self.btn_copy)
        row.addWidget(self.btn_reset)
        row.addStretch(1)
        row.addWidget(btn_close)
        lay.addLayout(row)

        self.load(settings.mouse, MouseOptions.from_dict(getattr(settings, "mouse_opts", {})))
        self.preset.activated.connect(self._preset_chosen)
        for c in (self.left, self.middle, self.up_axis):
            c.currentIndexChanged.connect(self._changed)
        for c in (self.invert, self.at_cursor, self.dbl, self.gestures, self.perspective):
            c.toggled.connect(self._changed)
        for c in (self.factor, self.speed):
            c.valueChanged.connect(self._changed)
        self.btn_copy.clicked.connect(self.copy_text)
        self.btn_reset.clicked.connect(lambda: self.load(*PRESETS["SolidWorks (Standard)"], apply=True))
        btn_close.clicked.connect(self.close)

    # ---- Zustand
    def options(self) -> MouseOptions:
        return MouseOptions(left=self.left.currentData(), middle=self.middle.currentData(),
                            invert_wheel=self.invert.isChecked(), zoom_at_cursor=self.at_cursor.isChecked(),
                            wheel_factor=self.factor.value(), rotate_speed=self.speed.value(),
                            double_click_fit=self.dbl.isChecked(), gestures=self.gestures.isChecked(),
                            perspective=self.perspective.isChecked(), up_axis=self.up_axis.currentData())

    def style(self) -> str:
        return self._style

    def load(self, style: str, o: MouseOptions, apply: bool = False) -> None:
        self._loading = True
        self._style = style
        self.left.setCurrentIndex(max(0, self.left.findData(o.left)))
        self.middle.setCurrentIndex(max(0, self.middle.findData(o.middle)))
        self.invert.setChecked(o.invert_wheel)
        self.at_cursor.setChecked(o.zoom_at_cursor)
        self.dbl.setChecked(o.double_click_fit)
        self.gestures.setChecked(o.gestures)
        self.perspective.setChecked(o.perspective)
        self.up_axis.setCurrentIndex(max(0, self.up_axis.findData(o.up_axis)))
        self.factor.setValue(o.wheel_factor)
        self.speed.setValue(o.rotate_speed)
        for w in (self.left, self.middle, self.invert, self.at_cursor, self.dbl, self.gestures, self.perspective,
                  self.factor, self.speed):
            w.setEnabled(style != "vtk")             # der VTK-Standard hat keine Feineinstellung
        self._loading = False
        if apply:
            self._changed()
        else:
            self._refresh_text()

    def _preset_chosen(self, i: int) -> None:
        name = self.preset.itemData(i)
        if name:
            style, opts = PRESETS[name]
            self.load(style, opts, apply=True)

    def _changed(self, *_a) -> None:
        if self._loading:
            return
        self.settings.mouse, self.settings.mouse_opts = self._style, self.options().to_dict()
        self._apply(self._style, self.options())
        self._save()
        self._refresh_text()

    def _refresh_text(self) -> None:
        if self._style == "vtk":
            self.text.setPlainText("Maussteuerung: VTK-Standard (linke Taste dreht, Rad vor = heranzoomen)")
        else:
            self.text.setPlainText(self.options().describe())

    def copy_text(self) -> None:
        QApplication.clipboard().setText(self.text.toPlainText())
