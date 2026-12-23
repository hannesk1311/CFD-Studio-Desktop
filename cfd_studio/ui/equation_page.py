"""Eigenschaftenseite „Gleichungsziel“: Formel aus vorhandenen Zielen, mit Zielliste und Rechentasten wie in Flow."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QGridLayout, QLineEdit, QListWidget, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from cfd_studio.solver import equation_goals as eg
from cfd_studio.ui import theme
from cfd_studio.ui.geometry_tools import NoteLabel
from cfd_studio.ui.widgets import heading, info_label

UNITS = ("", "Pa", "bar", "m/s", "m³/h", "kg/s", "°C", "K", "W", "kW", "%")
KEYS = (("7", "8", "9", "/", "(", ")"), ("4", "5", "6", "*", "^", ";"), ("1", "2", "3", "-", "sqrt", "abs"),
        ("0", ",", "pi", "+", "ln", "exp"), ("min", "max", "sin", "cos", "log", "⌫"))


class EquationPage(QWidget):
    """Bearbeitet ein :class:`EquationGoal` direkt; ``changed`` nach jeder Eingabe, ``renamed`` mit altem Namen."""

    changed = Signal()
    renamed = Signal(str, str)

    def __init__(self, header: QWidget | None = None, parent=None):
        super().__init__(parent)
        self.equation: eg.EquationGoal | None = None
        self.available: list[dict | str] = []
        lay = QVBoxLayout(self)
        if header is not None:
            lay.addWidget(header)
        form = QFormLayout()
        self.name = QLineEdit()
        form.addRow("Name", self.name)
        lay.addLayout(form)
        lay.addWidget(heading("Formel"))
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("z. B. {Δp_t abgas} / {Δp_t wasser}")
        self.text.setMinimumHeight(64)
        self.text.setMaximumHeight(96)
        self.text.setTabChangesFocus(True)
        lay.addWidget(self.text)
        self.note = NoteLabel()
        lay.addWidget(self.note)
        lay.addWidget(info_label("Vorhandene Ziele (anklicken fügt sie ein):"))
        self.goals = QListWidget()
        self.goals.setMinimumHeight(110)
        self.goals.itemClicked.connect(lambda it: self.insert(eg.reference(it.text())))
        lay.addWidget(self.goals)
        grid = QGridLayout()
        grid.setSpacing(4)
        self.keys: dict[str, QPushButton] = {}
        for r, line in enumerate(KEYS):
            for c, key in enumerate(line):
                b = self.keys[key] = QPushButton(key)
                b.setMinimumWidth(30)
                b.setStyleSheet("padding: 4px 2px;")
                b.clicked.connect(lambda _c=False, k=key: self._key(k))
                grid.addWidget(b, r, c)
        self.keys["⌫"].setToolTip("Letztes Zeichen oder Ziel löschen")
        self.keys[";"].setToolTip("Trennt mehrere Werte, z. B. max(1,5; 2)")
        lay.addLayout(grid)
        lay.addWidget(heading("Einheit"))
        self.unit = QComboBox()
        self.unit.setEditable(True)
        self.unit.addItems(UNITS)
        lay.addWidget(self.unit)
        lay.addWidget(info_label("Die Einheit ist nur Beschriftung, das Programm rechnet nichts um. Gleichungsziele "
                                 "werden beobachtet; über das Ende der Rechnung entscheiden sie nicht."))
        lay.addStretch()
        self.name.editingFinished.connect(self._name_done)
        self.text.textChanged.connect(self._store)
        self.unit.currentTextChanged.connect(lambda _t: self._store())

    def set_goal(self, equation: eg.EquationGoal, available: list) -> None:
        """``available``: Ziele, die in der Formel stehen dürfen, als Zusammenfassung (dict, mit Wert) oder Name."""
        self.equation, self.available = None, list(available)
        self.name.setText(equation.name)
        self.text.setPlainText(equation.expression)
        self.unit.setCurrentText(equation.unit)
        self.goals.clear()
        self.goals.addItems([g if isinstance(g, str) else g["name"] for g in available])
        self.equation = equation
        self._describe()

    def insert(self, text: str) -> None:
        self.text.insertPlainText(text)
        self.text.setFocus()

    def _key(self, key: str) -> None:
        if key == "⌫":
            cur = self.text.textCursor()
            before = self.text.toPlainText()[:cur.position()]
            n = len(before) - before.rfind("{") if before.endswith("}") and "{" in before else 1
            for _ in range(n):
                cur.deletePreviousChar()
            self.text.setFocus()
        elif key in eg.FUNCTIONS:
            self.insert(key + "(")
        else:
            self.insert(f" {key} " if key in "+-*/" else "; " if key == ";" else key)

    def _name_done(self) -> None:
        new = self.name.text().strip()
        if self.equation is None or new == self.equation.name:
            return
        if not new:
            self.name.setText(self.equation.name)
            return
        old, self.equation.name = self.equation.name, new
        self.renamed.emit(old, new)

    def _store(self) -> None:
        if self.equation is None:
            return
        self.equation.expression = self.text.toPlainText().replace("\n", " ").strip()
        self.equation.unit = self.unit.currentText().strip()
        self._describe()
        self.changed.emit()

    def _describe(self) -> None:
        e = self.equation
        problem = eg.check(e.expression, self.available)
        text = problem
        if not problem:
            r = eg.results([e], [g for g in self.available if isinstance(g, dict)])[0]
            text = ("Die Formel ist gültig." if r["value"] is None else
                    f"Wert mit dem gezeigten Lauf: {r['value']:.5g} {e.unit}".rstrip())
        self.note.setStyleSheet(f"color: {theme.ERROR};" if problem else "")
        self.note.setText(text)


__all__ = ["EquationPage", "UNITS"]
