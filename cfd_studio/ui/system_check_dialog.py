"""Dialog „Systemprüfung“: zeigt, was für eine Rechnung fehlt und wie man es behebt."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QHeaderView, QLabel, QPushButton,
    QStyle, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from cfd_studio.app.config import AppSettings
from cfd_studio.core.system_check import CheckItem, run_all
from cfd_studio.ui.widgets import info_label


class SystemCheckDialog(QDialog):
    def __init__(self, settings: AppSettings, parent=None, items: list[CheckItem] | None = None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Systemprüfung")
        self.resize(900, 520)
        lay = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setStyleSheet("font-weight: 600;")
        lay.addWidget(self.summary)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Prüfung", "Ergebnis", "Behebung"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setWordWrap(True)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        lay.addWidget(info_label(
            "Unter Windows rechnet CFD Studio in WSL2 (Ubuntu) oder mit OpenFOAM direkt unter Windows, "
            "je nach Extras → Einstellungen. Befehle in der Spalte „Behebung“ "
            "lassen sich mit Doppelklick kopieren und im Ubuntu-Fenster bzw. in der PowerShell "
            "einfügen."))
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.recheck = QPushButton("Erneut prüfen")
        buttons.addButton(self.recheck, QDialogButtonBox.ActionRole)
        buttons.rejected.connect(self.reject)
        self.recheck.clicked.connect(self.refresh)
        self.table.cellDoubleClicked.connect(self._copy_hint)
        lay.addWidget(buttons)
        if items is None:
            self.refresh()
        else:
            self.show_items(items)

    def refresh(self) -> None:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.show_items(run_all(self.settings))
        finally:
            QApplication.restoreOverrideCursor()

    def show_items(self, items: list[CheckItem]) -> None:
        self.items = items
        style = self.style()
        self.table.setRowCount(len(items))
        for row, it in enumerate(items):
            icon = (QStyle.SP_DialogApplyButton if it.ok else
                    QStyle.SP_MessageBoxWarning if it.optional else QStyle.SP_MessageBoxCritical)
            name = QTableWidgetItem(style.standardIcon(icon), it.name)
            self.table.setItem(row, 0, name)
            self.table.setItem(row, 1, QTableWidgetItem(it.detail))
            self.table.setItem(row, 2, QTableWidgetItem("" if it.ok else it.hint))
        self.table.resizeRowsToContents()
        errors = [i for i in items if not i.ok and not i.optional]
        self.summary.setText("Alles bereit – Rechnungen sind möglich." if not errors else
                             f"{len(errors)} Punkt(e) fehlen noch – siehe Spalte „Behebung“.")

    @property
    def ready(self) -> bool:
        return all(i.ok or i.optional for i in self.items)

    def _copy_hint(self, row: int, col: int) -> None:
        text = self.table.item(row, 2).text() if self.table.item(row, 2) else ""
        if text:
            QApplication.clipboard().setText(text)
            self.summary.setText(f"Kopiert: {text}")
