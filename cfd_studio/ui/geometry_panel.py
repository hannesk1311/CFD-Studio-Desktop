"""Geometrie: STEP-Import und Zuordnung der Flächen (Wand/Einlass/Auslass)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHeaderView, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from cfd_studio.geometry.cad_import import ROLE_LABELS, ROLES, StepModel
from cfd_studio.ui import icons
from cfd_studio.ui.tree_help import page_heading
from cfd_studio.ui.widgets import heading, info_label

KIND_LABELS = {
    "Plane": "Ebene", "Cylinder": "Zylinder", "Torus": "Torus", "Cone": "Kegel",
    "Sphere": "Kugel", "BSpline surface": "Freiform", "Bezier surface": "Freiform",
    "Surface of Revolution": "Rotationsfläche", "Surface of Extrusion": "Extrusionsfläche",
}


class GeometryPanel(QWidget):
    import_requested = Signal()
    roles_changed = Signal()
    face_selected = Signal(object)     # Flächennummer oder None

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.addWidget(page_heading("Geometrie – STEP-Fluidvolumen", "geometry"))
        self.import_btn = QPushButton("STEP-Datei importieren …")
        layout.addWidget(self.import_btn)
        self.file_label = QLabel("Noch keine Geometrie importiert.")
        self.file_label.setWordWrap(True)
        layout.addWidget(self.file_label)
        self.info = info_label()
        layout.addWidget(self.info)

        layout.addWidget(heading("Flächen zuordnen"))
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Fläche", "Typ", "Fläche [cm²]", "Zuordnung"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        hdr = self.table.horizontalHeader()
        for i in range(3):
            hdr.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        hdr.setStretchLastSection(True)
        self.table.setMinimumHeight(180)
        layout.addWidget(self.table, 1)
        self.hint = info_label(
            "Die STEP-Datei muss das Fluidvolumen enthalten, also den Raum, den das Fluid "
            "ausfüllt (in SolidWorks z. B. über „Kavität“). Ebene Flächen werden als Öffnungen "
            "vorgeschlagen: die erste als Einlass, weitere als Auslass. Bitte prüfen."
        )
        layout.addWidget(self.hint)

        self.import_btn.clicked.connect(self.import_requested)
        self.table.itemSelectionChanged.connect(self._on_select)
        self._model: StepModel | None = None
        self._combos: dict[int, QComboBox] = {}

    def clear(self) -> None:
        self._model = None
        self._combos = {}
        self.table.setRowCount(0)
        self.file_label.setText("Noch keine Geometrie importiert.")
        self.info.setText("")

    def set_model(self, model: StepModel, roles: dict[int, str], display_name: str) -> None:
        self._model = model
        self.file_label.setText(f"<b>{display_name}</b>")
        lo, hi = model.bounds
        size = [1000 * (h - lo_) for lo_, h in zip(lo, hi)]
        self.info.setText(
            f"{len(model.faces)} Flächen · Fluidvolumen {model.volume * 1e6:.4g} cm³ · "
            f"Abmessungen {size[0]:.0f} × {size[1]:.0f} × {size[2]:.0f} mm"
            + ("" if model.n_volumes == 1 else f" · {icons.inline_html('warn')}&nbsp;{model.n_volumes} Volumenkörper")
        )
        self.table.setRowCount(len(model.faces))
        self._combos = {}
        for row, face in enumerate(model.faces):
            item = QTableWidgetItem(f"F{face.tag}")
            item.setData(Qt.UserRole, face.tag)
            self.table.setItem(row, 0, item)
            self.table.setItem(row, 1, QTableWidgetItem(KIND_LABELS.get(face.kind, face.kind)))
            area = QTableWidgetItem(f"{face.area * 1e4:.4g}")
            area.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(row, 2, area)
            combo = QComboBox()
            for r in ROLES:
                combo.addItem(ROLE_LABELS[r], r)
            combo.setCurrentIndex(combo.findData(roles.get(face.tag, "wall")))
            combo.currentIndexChanged.connect(self.roles_changed)
            self.table.setCellWidget(row, 3, combo)
            self._combos[face.tag] = combo

    def select_face(self, tag: int) -> bool:
        """Zeile der Fläche ``tag`` auswählen (z. B. nach Doppelklick in der 3D-Ansicht)."""
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.UserRole) == tag:
                self.table.selectRow(row)
                self.table.scrollToItem(item)
                return True
        return False

    def roles(self) -> dict[int, str]:
        return {tag: c.currentData() for tag, c in self._combos.items()}

    def set_roles(self, roles: dict[int, str]) -> None:
        """Zuordnung aller Flächen auf einmal setzen (``roles_changed`` kommt danach einmal)."""
        for tag, combo in self._combos.items():
            combo.blockSignals(True)
            combo.setCurrentIndex(max(0, combo.findData(roles.get(tag, "wall"))))
            combo.blockSignals(False)
        self.roles_changed.emit()

    def set_editable(self, on: bool) -> None:
        self.import_btn.setEnabled(on)
        for c in self._combos.values():
            c.setEnabled(on)

    def _on_select(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        tag = self.table.item(rows[0].row(), 0).data(Qt.UserRole) if rows else None
        self.face_selected.emit(tag)
