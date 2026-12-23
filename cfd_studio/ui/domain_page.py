"""Eigenschaftenseite „Rechengebiet“ (Computational Domain wie in SolidWorks Flow)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QHeaderView, QLabel, QPushButton, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from cfd_studio.ui.widgets import heading, info_label


class DomainPage(QWidget):
    """Größe des Rechengebiets, Quader ein/aus und Symmetrie. ``box_toggled``: Quader zeigen oder nicht."""

    box_toggled = Signal(bool)
    symmetry_requested = Signal()

    def __init__(self, header: QWidget | None = None, symmetry: bool = True, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        if header is not None:
            lay.addWidget(header)
        lay.addWidget(heading("Typ"))
        lay.addWidget(info_label("Innenströmung, dreidimensional. Gerechnet wird in den Strömungsräumen des Modells"
                                 + (" und in den Bauteilen" if symmetry else "")
                                 + ". Die Größe ergibt sich deshalb aus der Geometrie."))
        lay.addWidget(heading("Größe"))
        t = self.table = QTableWidget(3, 3)
        t.setHorizontalHeaderLabels(["von", "bis", "Länge"])
        t.setVerticalHeaderLabels(["X", "Y", "Z"])
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        t.setSelectionMode(QTableWidget.NoSelection)
        t.setFocusPolicy(Qt.NoFocus)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.verticalHeader().setDefaultSectionSize(26)
        t.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)          # sonst verteilt die Seite Leerraum darum
        t.setFixedHeight(3 * 26 + t.horizontalHeader().sizeHint().height() + 6)
        lay.addWidget(t)
        self.box = QCheckBox("Quader in der Grafik zeigen")
        self.box.toggled.connect(self.box_toggled)
        lay.addWidget(self.box)
        self.symmetry = QLabel()
        self.symmetry.setWordWrap(True)
        if symmetry:
            lay.addWidget(heading("Symmetrie"))
            lay.addWidget(self.symmetry)
            b = self.symmetry_btn = QPushButton("Symmetrie ändern …")
            b.clicked.connect(self.symmetry_requested)
            lay.addWidget(b)
        lay.addStretch()

    def set_domain(self, bounds, shown: bool, symmetry: str = "") -> None:
        """``bounds``: (x0, x1, y0, y1, z0, z1) in Metern oder ``None``."""
        for r in range(3):
            lo, hi = (bounds[2 * r] * 1000, bounds[2 * r + 1] * 1000) if bounds is not None else (None, None)
            for c, v in enumerate((lo, hi, None if lo is None else hi - lo)):
                text = "–" if v is None else f"{v + 0.0:.1f} mm".replace(".", ",").replace("-0,0 ", "0,0 ")
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(r, c, item)
        self.box.blockSignals(True)
        self.box.setChecked(shown)
        self.box.setEnabled(bounds is not None)
        self.box.blockSignals(False)
        self.symmetry.setText(symmetry)


__all__ = ["DomainPage"]
