"""Flächenauswahl mit Häkchen für Oberflächenparameter und Oberflächendarstellung."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QListWidget, QListWidgetItem


class AreaList(QListWidget):
    edited = Signal()                   # Häkchen vom Benutzer oder durch ``toggle`` geändert

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(170)
        self._keys: list[str] = []
        self.itemChanged.connect(self._on_item)

    def fill(self, ctx, keys: list[str], fluid: bool = False) -> None:
        """Flächen des gezeigten Laufs auflisten, mit ``fluid`` nur die an einem Fluid. Gewählte Flächen, die es
        hier nicht gibt, bleiben gemerkt."""
        self._keys = list(keys)
        self.blockSignals(True)
        self.clear()
        for a in ctx.areas if ctx is not None else []:
            if fluid and ctx.regions[a.region].data.solid:
                continue
            it = QListWidgetItem(a.label)
            it.setToolTip(a.label)
            it.setData(Qt.UserRole, a.key)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if a.key in keys else Qt.Unchecked)
            self.addItem(it)
        self.blockSignals(False)

    def keys(self) -> list[str]:
        return list(self._keys)

    def _on_item(self, _item=None) -> None:
        shown = {self.item(i).data(Qt.UserRole): self.item(i).checkState() == Qt.Checked for i in range(self.count())}
        self._keys = [k for k in self._keys if k not in shown] + [k for k, on in shown.items() if on]
        self.edited.emit()

    def toggle(self, key: str) -> bool:
        """Fläche an- oder abwählen; False, wenn es sie in der Liste nicht gibt."""
        for i in range(self.count()):
            it = self.item(i)
            if it.data(Qt.UserRole) == key:
                self.scrollToItem(it)
                it.setCheckState(Qt.Unchecked if it.checkState() == Qt.Checked else Qt.Checked)
                return True
        return False
