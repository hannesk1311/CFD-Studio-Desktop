"""Dünne Schichten zwischen zwei Bauteilen (Dichtung, Lack, Klebstoff): Dicke und Werkstoff → Wärmewiderstand."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QTableWidget,
    QVBoxLayout,
)

from cfd_studio.solver.cht_case import SOLID_MATERIALS, layers_resistance, material_label


class LayerDialog(QDialog):
    """Schichten in Reihe; Gesamtwiderstand R = Σ Dicke/λ wird live angezeigt."""

    def __init__(self, title: str, layers: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Dünne Schichten – {title}")
        self.resize(560, 320)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Schichten zwischen den beiden Bauteilen, von Bauteil 1 nach Bauteil 2. "
                             "Wärmewiderstand je Schicht = Dicke / λ; die Schichten addieren sich."))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Werkstoff", "Dicke [mm]", "λ [W/(m·K)]"])
        self.table.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        add = QPushButton("Schicht hinzufügen")
        add.clicked.connect(lambda: self._add({"material": "gasket_graphite", "thickness_mm": 1.0,
                                               "conductivity": SOLID_MATERIALS["gasket_graphite"][1]}))
        rem = QPushButton("Schicht entfernen")
        rem.clicked.connect(self._remove)
        row.addWidget(add)
        row.addWidget(rem)
        row.addStretch()
        lay.addLayout(row)
        self.total = QLabel()
        lay.addWidget(self.total)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        for x in layers:
            self._add(x)
        self._update()

    def _add(self, layer: dict) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        combo = QComboBox()
        for key, vals in SOLID_MATERIALS.items():
            combo.addItem(vals[0], key)
        combo.addItem("eigene Wärmeleitfähigkeit", "")
        combo.setCurrentIndex(max(0, combo.findData(layer.get("material", ""))))
        thick = QDoubleSpinBox()
        thick.setRange(0.001, 100.0)
        thick.setDecimals(3)
        thick.setSingleStep(0.1)
        thick.setValue(float(layer["thickness_mm"]))
        lam = QDoubleSpinBox()
        lam.setRange(0.01, 500.0)
        lam.setDecimals(3)
        lam.setValue(float(layer["conductivity"]))

        def from_material(_i=None, combo=combo, lam=lam):
            key = combo.currentData()
            lam.setEnabled(not key)
            if key:
                lam.setValue(SOLID_MATERIALS[key][1])
            self._update()

        combo.currentIndexChanged.connect(from_material)
        thick.valueChanged.connect(self._update)
        lam.valueChanged.connect(self._update)
        self.table.setCellWidget(r, 0, combo)
        self.table.setCellWidget(r, 1, thick)
        self.table.setCellWidget(r, 2, lam)
        lam.setEnabled(not combo.currentData())
        self._update()

    def _remove(self) -> None:
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)
            self._update()

    def layers(self) -> list[dict]:
        out = []
        for r in range(self.table.rowCount()):
            out.append({"material": self.table.cellWidget(r, 0).currentData() or "",
                        "thickness_mm": self.table.cellWidget(r, 1).value(),
                        "conductivity": self.table.cellWidget(r, 2).value()})
        return out

    def _update(self, *_a) -> None:
        ls = self.layers()
        r = layers_resistance(ls) if ls else 0.0
        names = ", ".join(material_label(x["material"]) if x["material"] else f"λ {x['conductivity']:g}" for x in ls)
        self.total.setText(f"Gesamtwiderstand R = {r:.3g} m²·K/W" + (f"  ({names})" if ls else "  (keine Schicht)"))
