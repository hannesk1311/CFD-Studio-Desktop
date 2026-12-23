"""Dialog „Fallstudie“: mehrere Parameter/Randbedingungen variieren, Kreuzprodukt, Liste oder Optimierung."""

from __future__ import annotations

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox,
                               QTableWidget, QVBoxLayout)

from cfd_studio.core import cht_cases as cc


def parse_values(text: str, kind: str) -> list:
    """„1; 2,5; 3“ → Zahlen bzw. Texte (bei Auswahlgrößen)."""
    parts = [x.strip() for x in text.replace("\n", ";").split(";") if x.strip()]
    if kind == "wahl":
        return parts
    return [float(x.replace(",", ".")) for x in parts]


class CaseStudyDialog(QDialog):
    """Ergebnis nach ``exec()``: :meth:`result_spec` – ``{"mode", "table", "objective", "n_eval", "fixed"}``."""

    def __init__(self, setup, kpis: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Fallstudie – mehrere Parameter")
        self.resize(760, 640)
        self.catalog = {c["key"]: c for c in cc.parameter_catalog(setup)}
        lay = QVBoxLayout(self)
        intro = QLabel("Jede Zeile ist ein Parameter mit seinen Werten (durch Semikolon getrennt, Dezimalkomma "
                       "erlaubt). Jeder Fall ist eine eigene Rechnung auf demselben Netz.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.mode = QComboBox()
        self.mode.addItem("Kreuzprodukt – jede Kombination der Werte", "grid")
        self.mode.addItem("Liste – 1. Wert aller Parameter = Fall 1, usw.", "list")
        self.mode.addItem("Optimierung – eine Größe (Werte: von; bis)", "opt")
        form = QFormLayout()
        form.addRow("Art", self.mode)
        lay.addLayout(form)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Parameter", "Werte"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        lay.addWidget(self.table, 2)
        row = QHBoxLayout()
        add = QPushButton("Parameter hinzufügen")
        add.clicked.connect(lambda: self.add_row())
        rem = QPushButton("Entfernen")
        rem.clicked.connect(self.remove_row)
        row.addWidget(add)
        row.addWidget(rem)
        row.addStretch()
        lay.addLayout(row)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        lay.addWidget(self.info)

        box = QGroupBox("Ziel (für Rangfolge und Optimierung)")
        bf = QFormLayout(box)
        self.kpi = QComboBox()
        self.kpi.setEditable(True)
        self.kpi.addItems(kpis)
        self.sense = QComboBox()
        self.sense.addItem("größer ist besser (maximieren)", "max")
        self.sense.addItem("kleiner ist besser (minimieren)", "min")
        self.limits = QPlainTextEdit()
        self.limits.setFixedHeight(54)
        self.limits.setPlaceholderText("Grenzen, eine je Zeile, z. B.\nabgas: Δp [Pa] <= 50\n"
                                       "Festkörper T max [°C] <= 400")
        self.n_eval = QSpinBox()
        self.n_eval.setRange(3, 30)
        self.n_eval.setValue(8)
        bf.addRow("Größe", self.kpi)
        bf.addRow("Ziel", self.sense)
        bf.addRow("Grenzen", self.limits)
        bf.addRow("Rechnungen (Optimierung)", self.n_eval)
        lay.addWidget(box)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.mode.currentIndexChanged.connect(self._update_info)
        self.table.cellChanged.connect(lambda *_: self._update_info())
        self.add_row()
        self._update_info()

    def add_row(self, key: str | None = None, values: str = "") -> None:
        r = self.table.rowCount()
        self.table.blockSignals(True)
        self.table.insertRow(r)
        combo = QComboBox()
        for k, c in self.catalog.items():
            combo.addItem(c["label"], k)
        if key is not None:
            combo.setCurrentIndex(max(0, combo.findData(key)))
        self.table.setCellWidget(r, 0, combo)
        item = QLineEdit()
        item.setText(values)
        self.table.setCellWidget(r, 1, item)
        combo.currentIndexChanged.connect(lambda *_: self._suggest(combo, item))
        item.textChanged.connect(lambda *_: self._update_info())
        if not values:
            self._suggest(combo, item)
        self.table.blockSignals(False)
        self._update_info()

    def _suggest(self, combo: QComboBox, edit: QLineEdit) -> None:
        c = self.catalog[combo.currentData()]
        cur = c.get("current")
        if c["kind"] == "wahl":
            edit.setText("; ".join(c.get("choices") or [])[:200])
            edit.setToolTip("Möglich: " + ", ".join(c.get("choices") or []))
        elif isinstance(cur, (int, float)) and cur:
            edit.setText("; ".join(f"{cur * k:.4g}" for k in (0.5, 1.0, 1.5)))
        else:
            edit.setText("")

    def remove_row(self) -> None:
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)
            self._update_info()

    def _table(self) -> dict:
        out = {}
        for r in range(self.table.rowCount()):
            key = self.table.cellWidget(r, 0).currentData()
            kind = self.catalog[key]["kind"]
            out[key] = parse_values(self.table.cellWidget(r, 1).text(), kind)
        return out

    def _update_info(self) -> None:
        try:
            t = self._table()
            mode = self.mode.currentData()
            if mode == "grid":
                n = 1
                for v in t.values():
                    n *= max(len(v), 0)
                text = f"{n} Rechnungen" + (" – das dauert; ggf. weniger Werte wählen." if n > 12 else ".")
            elif mode == "list":
                n = {len(v) for v in t.values()}
                text = f"{n.pop()} Rechnungen." if len(n) == 1 else \
                    "<font color='#b3261e'>Alle Parameter brauchen gleich viele Werte.</font>"
            else:
                text = f"Optimierung der ersten Zeile, {self.n_eval.value()} Rechnungen."
        except ValueError:
            text = "<font color='#b3261e'>Werte bitte als Zahlen mit Semikolon trennen.</font>"
        self.info.setText(text)

    def _accept(self) -> None:
        try:
            self.result_spec()
        except (ValueError, cc.CaseError) as exc:
            self.info.setText(f"<font color='#b3261e'>{exc}</font>")
            return
        self.accept()

    def result_spec(self) -> dict:
        table = self._table()
        if not table:
            raise ValueError("Mindestens einen Parameter angeben")
        mode = self.mode.currentData()
        cons = []
        for line in self.limits.toPlainText().splitlines():
            line = line.strip()
            if not line:
                continue
            for op in ("<=", ">="):
                if op in line:
                    name, _, lim = line.partition(op)
                    cons.append([name.strip(), op, float(lim.replace(",", "."))])
                    break
            else:
                raise ValueError(f"Grenze „{line}“: erwartet <= oder >=")
        obj = cc.Objective(self.kpi.currentText().strip(), self.sense.currentData(), cons)
        if mode == "opt":
            key, vals = next(iter(table.items()))
            if self.catalog[key]["kind"] != "zahl" or len(vals) != 2:
                raise ValueError("Optimierung: erste Zeile muss ein Zahlenparameter mit zwei Werten (von; bis) sein")
            return {"mode": "opt", "key": key, "lo": vals[0], "hi": vals[1], "objective": obj,
                    "n_eval": self.n_eval.value(), "fixed": {}}
        cases = cc.grid_cases(table) if mode == "grid" else cc.list_cases(table)
        return {"mode": mode, "cases": cases, "objective": obj}
