"""„Export“ und „Partikelstudie“ im Ergebnisbaum: gemeinsame Teile beider Arbeitsbereiche."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMessageBox, QTableWidget

from cfd_studio.postprocessing import excel


def table_sheet(name: str, table: QTableWidget) -> tuple[str, list, list]:
    """Inhalt einer angezeigten Tabelle als Blatt."""
    def text(row: int, col: int) -> str:
        item = table.item(row, col)
        return item.text() if item is not None else ""

    header = [table.horizontalHeaderItem(c).text() if table.horizontalHeaderItem(c) else ""
              for c in range(table.columnCount())]
    return name, header, [[text(r, c) for c in range(table.columnCount())] for r in range(table.rowCount())]


def parameter_sheet(features: list, context) -> list:
    """Blatt „Ergebnisparameter“, leer ohne Parameter."""
    from cfd_studio.postprocessing.parameters import report_rows

    rows = report_rows(features, context)
    return [("Ergebnisparameter", rows[0], rows[1:])] if rows else []


def goal_sheet(goals: list) -> list:
    """Blatt „Zielgrößen“: Verlauf je Iteration."""
    goals = [g for g in goals if g.get("history")]
    if not goals:
        return []
    columns = [dict(zip(*g["history"])) for g in goals]
    iterations = sorted({x for g in goals for x in g["history"][0]})
    return [("Zielgrößen", ["Iteration"] + [f"{g['name']} [{g['unit']}]" for g in goals],
             [[i] + [c.get(i) for c in columns] for i in iterations])]


def save_excel(parent, sheets: list, default: Path, path=None) -> Path | None:
    """Arbeitsmappe speichern; ohne ``path`` mit Dateiauswahl. Meldet fehlendes openpyxl."""
    if not sheets:
        QMessageBox.information(parent, "Excel-Export", "Zuerst einen Lauf unter „Ergebnisse“ anzeigen.")
        return None
    if not excel.available():
        QMessageBox.information(parent, "Excel-Export", "Dafür fehlt das Paket openpyxl. Bitte "
                                "CFD_Studio_aktualisieren.bat ausführen.")
        return None
    if path is None:
        path, _ = QFileDialog.getSaveFileName(parent, "Als Excel-Datei speichern", str(default), "Excel (*.xlsx)")
        if not path:
            return None
    try:
        return excel.write_workbook(Path(path), sheets)
    except OSError as exc:                       # z. B. Datei gerade in Excel geöffnet
        QMessageBox.warning(parent, "Excel-Export", f"Die Datei konnte nicht gespeichert werden:\n{exc}")
        return None
