"""Fenster „Vergleichen“ wie in Flow: links die zu vergleichenden Daten, rechts die Projekte."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHBoxLayout, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from cfd_studio.postprocessing.cht_results import COMPARE_PARTS


class CompareDialog(QDialog):
    """``simulations``: (Name, letzter Lauf oder None, ist aktiv)."""

    def __init__(self, simulations: list[tuple[str, str | None, bool]], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Vergleichen")
        self.resize(640, 320)
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        lay.addLayout(row, 1)
        self.data = self._tree(["Zu vergleichende Daten"])
        self.projects = self._tree(["Zu vergleichende Projekte", ""])
        row.addWidget(self.data, 1)
        row.addWidget(self.projects, 2)
        for key, label in COMPARE_PARTS.items():
            self._add(self.data, [label], key, True)
        for name, run, active in simulations:
            item = self._add(self.projects, [name, f"Lauf {run}" if run else "Keine Ergebnisse"], name, bool(run))
            if not run:
                item.setDisabled(True)
            if active:
                font = item.font(0)
                font.setBold(True)
                item.setFont(0, font)
        self.projects.resizeColumnToContents(0)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.go = buttons.addButton("Vergleichen", QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        for tree in (self.data, self.projects):
            tree.itemChanged.connect(self._update)
        self._update()

    @staticmethod
    def _tree(headers: list[str]) -> QTreeWidget:
        tree = QTreeWidget()
        tree.setColumnCount(len(headers))
        tree.setHeaderLabels(headers)
        tree.setRootIsDecorated(False)
        return tree

    @staticmethod
    def _add(tree: QTreeWidget, texts: list[str], key: str, checked: bool) -> QTreeWidgetItem:
        item = QTreeWidgetItem(tree, texts)
        item.setData(0, Qt.UserRole, key)
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
        return item

    @staticmethod
    def _checked(tree: QTreeWidget) -> list[str]:
        items = (tree.topLevelItem(i) for i in range(tree.topLevelItemCount()))
        return [it.data(0, Qt.UserRole) for it in items if not it.isDisabled() and it.checkState(0) == Qt.Checked]

    def names(self) -> list[str]:
        return self._checked(self.projects)

    def parts(self) -> set[str]:
        return set(self._checked(self.data))

    def _update(self, *_a) -> None:
        self.go.setEnabled(len(self.names()) >= 2 and bool(self.parts()))
