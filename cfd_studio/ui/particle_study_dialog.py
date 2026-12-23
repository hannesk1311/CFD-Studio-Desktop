"""Partikelstudie wie in SolidWorks Flow: Teilchen von den Startflächen verfolgen, Weglänge, Verweilzeit und
Verbleib je Teilchen; darunter die Ergebnisse der trägheitsbehafteten Partikel aus der Rechnung, falls vorhanden."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QSpinBox,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from cfd_studio.postprocessing import excel, particle_study
from cfd_studio.postprocessing.features import ResultFeature
from cfd_studio.postprocessing.paths import export as write_csv


def _number(x: float) -> str:
    return f"{x:.4g}".replace(".", ",")


class ParticleStudyDialog(QDialog):
    def __init__(self, datasets: list, context, features: list, solver_results: list, parent=None):
        """``features``: Ergebnis-Objekte, die Bahnen darunter liefern wählbare Startflächen; ``solver_results``:
        (Fluidname, Ergebnis der Partikelrechnung) je Fluid."""
        super().__init__(parent)
        self.setWindowTitle("Partikelstudie")
        self.datasets, self.context = datasets, context
        self.rows: list[dict] = []
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Start"))
        self.source = QComboBox()
        self.source.addItem("Einlass", None)
        for f in features:
            if f.kind == "trajectories":
                self.source.addItem(f.name, f)
        self.source.setCurrentIndex(self.source.count() - 1 if self.source.count() > 1 else 0)
        top.addWidget(self.source, 1)
        top.addWidget(QLabel("Anzahl Teilchen"))
        self.count = QSpinBox()
        self.count.setRange(5, 2000)
        self.count.setKeyboardTracking(False)
        chosen = self.source.currentData()
        self.count.setValue(int(chosen.params.get("count", 60)) if chosen is not None else 60)
        top.addWidget(self.count)
        layout.addLayout(top)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.table = self._table(particle_study.table([])[0])
        layout.addWidget(self.table, 3)
        self.solver_label = QLabel("<b>Partikel mit Trägheit</b> (aus der Rechnung)")
        layout.addWidget(self.solver_label)
        self.solver_table = self._table(["Fluid", "Durchmesser [µm]", "abgeschieden", "noch im Gebiet"])
        layout.addWidget(self.solver_table, 1)
        self._fill_solver(solver_results)
        bottom = QHBoxLayout()
        self.csv_btn = QPushButton("Als CSV speichern …")
        self.excel_btn = QPushButton("Als Excel speichern …")
        self.excel_btn.setEnabled(excel.available())
        if not excel.available():
            self.excel_btn.setToolTip("Dafür fehlt das Paket openpyxl (CFD_Studio_aktualisieren.bat)")
        self.csv_btn.clicked.connect(lambda: self.export_csv())
        self.excel_btn.clicked.connect(lambda: self.export_excel())
        bottom.addWidget(self.csv_btn)
        bottom.addWidget(self.excel_btn)
        bottom.addStretch()
        box = QDialogButtonBox(QDialogButtonBox.Close)
        box.rejected.connect(self.reject)
        bottom.addWidget(box)
        layout.addLayout(bottom)
        self.source.currentIndexChanged.connect(self.compute)
        self.count.valueChanged.connect(self.compute)
        self.resize(620, 620)
        self.compute()

    @staticmethod
    def _table(header: list[str]) -> QTableWidget:
        t = QTableWidget(0, len(header))
        t.setHorizontalHeaderLabels(header)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.verticalHeader().hide()
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        return t

    @staticmethod
    def _set(table: QTableWidget, row: int, values: list[str], text_columns=(0,)) -> None:
        for col, text in enumerate(values):
            item = QTableWidgetItem(text)
            item.setTextAlignment((Qt.AlignLeft if col in text_columns else Qt.AlignRight) | Qt.AlignVCenter)
            table.setItem(row, col, item)

    def _feature(self) -> ResultFeature:
        chosen = self.source.currentData()
        params = dict(chosen.params) if chosen is not None else {"field": "U_mag"}
        params.update(count=self.count.value(), max_length=None, max_time=None)
        return ResultFeature("trajectories", "Partikelstudie", params=params)

    def compute(self) -> None:
        try:
            self.rows, summary = particle_study.study(self.datasets, self._feature(), self.context)
            problem = ""
        except (RuntimeError, ValueError, KeyError) as exc:
            self.rows, summary, problem = [], {"particles": 0, "fates": {}, "time": None, "length": None}, str(exc)
        self._show(self.rows, summary, problem)

    def _show(self, rows: list, summary: dict, problem: str) -> None:
        self.rows = rows
        self.table.setRowCount(len(self.rows))
        for i, row in enumerate(particle_study.table(self.rows)[1]):
            self._set(self.table, i, [str(row[0]), row[1], _number(row[2]), _number(row[3]), row[4]], (0, 1, 4))
        for b in (self.csv_btn, self.excel_btn):
            b.setEnabled(bool(self.rows) and (b is self.csv_btn or excel.available()))
        if not summary["particles"]:
            self.summary.setText(problem or "Keine Teilchen: kein Strömungsergebnis geladen.")
            return
        lines = [f"{summary['particles']} Teilchen (masselos, folgen der Strömung)."]
        for part in summary.get("fluids") or [summary]:
            fates = ", ".join(f"{k}: {v}" for k, v in sorted(part["fates"].items(), key=lambda kv: -kv[1]))
            name = f"<b>{part['fluid']}</b> – " if part.get("fluid") else ""
            lines.append(f"{name}{fates}.")
            t, s = part["time"], part["length"]
            if t and s:
                lines.append(f"Verweilzeit bis zum Auslass {_number(t['min'])} … {_number(t['max'])} s, Mittel "
                             f"{_number(t['mean'])} s. Weglänge {_number(1000 * s['min'])} … "
                             f"{_number(1000 * s['max'])} mm, Mittel {_number(1000 * s['mean'])} mm.")
        if summary["fates"].get("Wand"):
            lines.append("„Wand“: Die Bahn bricht vor dem Auslass ab (Genauigkeit von Netz und Bahnberechnung). Sie "
                         "zählt nicht zur Verweilzeit.")
        self.summary.setText("<br>".join(lines))

    def _fill_solver(self, results: list) -> None:
        rows = []
        for fluid, res in results:
            for c in res.get("classes") or []:
                share = c.get("fraction")
                moving = c["in_domain"] / c["mass_in"] if c.get("mass_in") else None
                rows.append([fluid, _number(c["diameter_um"]),
                             "–" if share is None or share != share else f"{100 * share:.3g} %".replace(".", ","),
                             "–" if moving is None or moving != moving else f"{100 * moving:.3g} %".replace(".", ",")])
        self.solver_table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            self._set(self.solver_table, i, row)
        self.solver_label.setVisible(bool(rows))
        self.solver_table.setVisible(bool(rows))

    def _ask(self, path, name: str, pattern: str):
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Partikelstudie speichern", name, pattern)
        return Path(path) if path else None

    def export_csv(self, path=None) -> Path | None:
        path = self._ask(path, "partikelstudie.csv", "CSV (*.csv)")
        return write_csv(path, *particle_study.table(self.rows)) if path else None

    def export_excel(self, path=None) -> Path | None:
        path = self._ask(path, "partikelstudie.xlsx", "Excel (*.xlsx)")
        if not path:
            return None
        return excel.write_workbook(path, [("Partikelstudie", *particle_study.table(self.rows))])
