"""Ansichtsleiste oben mittig über der Grafik, wie die Ansichtssymbole in SolidWorks."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QToolButton

from cfd_studio.ui import theme
from cfd_studio.ui.icons import icon


class ViewToolbar(QFrame):
    """Reihe von Symbolknöpfen. Schalter bleiben gedrückt; Regler dazu klappen darunter auf."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("viewToolbar")
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(4, 2, 4, 2)
        self._row.setSpacing(1)

    def add_button(self, symbol: str, text: str, tip: str, slot: Callable[[], None] | None = None,
                   checkable: bool = False, checked: bool = False) -> QToolButton:
        b = QToolButton()
        b.setObjectName("viewButton")
        b.setIcon(icon(symbol))
        b.setIconSize(QSize(20, 20))
        b.setToolTip(f"{text}: {tip}" if tip else text)
        b.setAccessibleName(text)
        b.setCheckable(checkable)
        b.setChecked(checked)
        b.setFocusPolicy(Qt.TabFocus)
        if slot is not None:
            b.clicked.connect(lambda _=False: slot())
        self._row.addWidget(b)
        return b

    def add_separator(self) -> QFrame:
        line = QFrame()
        line.setObjectName("viewSeparator")
        line.setFixedSize(1, 18)
        self._row.addSpacing(3)
        self._row.addWidget(line)
        self._row.addSpacing(3)
        return line


def stylesheet() -> str:
    """Regeln für die Ansichtsleiste; ``theme.apply`` hängt sie an."""
    return f"""
QFrame#viewToolbar {{ background: {theme.BG_0}; border: 1px solid {theme.LINE}; border-radius: 3px; }}
QFrame#viewSeparator {{ background: {theme.LINE}; border: 0; }}
QToolButton#viewButton {{ background: transparent; border: 1px solid transparent; border-radius: 2px;
    padding: 3px; }}
QToolButton#viewButton:hover {{ background: {theme.BG_2}; border-color: {theme.LINE}; }}
QToolButton#viewButton:checked {{ background: {theme.SEL}; border-color: {theme.FOCUS}; }}
QToolButton#viewButton:focus {{ border-color: {theme.FOCUS}; }}
"""
