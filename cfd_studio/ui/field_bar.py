"""Umschaltleiste über der Ergebnisgrafik: welche Größe gezeigt wird – auch während der Rechnung."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton, QWidget

FIELD_BAR = (("T", "Temperatur"), ("U_mag", "Geschwindigkeit"), ("p_pa", "Druck"), ("k", "Turbulenz"))


class FieldBar(QWidget):
    chosen = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 3, 6, 3)
        self.state = QLabel("")
        lay.addWidget(QLabel("Anzeigen:"))
        self.buttons: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        for key, label in FIELD_BAR:
            b = QPushButton(label)
            b.setCheckable(True)
            group.addButton(b)
            b.clicked.connect(lambda _=False, k=key: self.chosen.emit(k))
            lay.addWidget(b)
            self.buttons[key] = b
        lay.addStretch(1)
        lay.addWidget(self.state)
        self.hide()

    def sync(self, available: set[str], current: str, state: str = "") -> None:
        """``available``: Größen, die das geladene Ergebnis hat; ``state``: z. B. „Live – Iteration 150“."""
        for key, b in self.buttons.items():
            b.setEnabled(key in available)
            b.setToolTip("" if key in available else "Diese Größe gibt es in diesem Stand noch nicht.")
        if current in self.buttons:
            self.buttons[current].setChecked(True)
        self.state.setText(state)
        self.setVisible(bool(available))
