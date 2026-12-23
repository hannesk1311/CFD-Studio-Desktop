"""Dialog für ein lokales Netz (Flächen oder Bereich Quader/Zylinder/Kugel)."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QVBoxLayout, QWidget,
)

from cfd_studio.geometry.cad_import import ROLE_LABELS, StepModel
from cfd_studio.meshing.mesh_settings import KIND_LABELS, MAX_LEVEL, LocalRefinement, SnappySettings
from cfd_studio.ui.geometry_panel import KIND_LABELS as FACE_KIND_LABELS
from cfd_studio.ui.widgets import double_spin, info_label, int_spin


class _VecEdit(QWidget):
    """Drei Koordinaten in mm."""

    def __init__(self, values_m=(0.0, 0.0, 0.0)):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.spins = []
        for axis, v in zip("xyz", values_m):
            s = double_spin(-1e6, 1e6, 1000 * v, 2, "mm", 1.0)
            s.setMinimumWidth(110)
            s.setPrefix(f"{axis}: ")
            lay.addWidget(s)
            self.spins.append(s)

    def value(self) -> tuple[float, float, float]:
        return tuple(s.value() / 1000.0 for s in self.spins)


class RefinementDialog(QDialog):
    def __init__(self, kind: str, model: StepModel, roles: dict[int, str], settings: SnappySettings,
                 diameter: float, existing: LocalRefinement | None = None, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.settings = settings
        self.diameter = diameter
        self.result_refinement: LocalRefinement | None = None
        self.setWindowTitle(f"Lokales Netz – {KIND_LABELS[kind]}")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(existing.name if existing else "")
        self.name.setPlaceholderText(KIND_LABELS[kind])
        self.level = int_spin(1, MAX_LEVEL, existing.level if existing else 2)
        self.size_label = info_label()
        form.addRow("Bezeichnung", self.name)
        form.addRow("Verfeinerungsstufe", self.level)
        form.addRow("", self.size_label)

        lo, hi = map(np.array, model.bounds)
        centre = (lo + hi) / 2
        ext = hi - lo
        long_ax = int(np.argmax(ext))
        if kind == "faces":
            self.faces = QListWidget()
            chosen = set(existing.faces) if existing else set()
            for f in model.faces:
                item = QListWidgetItem(
                    f"F{f.tag}  –  {FACE_KIND_LABELS.get(f.kind, f.kind)}, {f.area * 1e4:.4g} cm², "
                    f"{ROLE_LABELS[roles.get(f.tag, 'wall')]}")
                item.setData(Qt.UserRole, f.tag)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if f.tag in chosen else Qt.Unchecked)
                self.faces.addItem(item)
            self.faces.setMinimumHeight(160)
            self.distance = double_spin(0.5, 50.0, existing.distance_cells if existing else 3.0, 1,
                                        "Zellen", 0.5)
            form.addRow("Flächen", self.faces)
            form.addRow("Dicke der Zone", self.distance)
            lay.addLayout(form)
            lay.addWidget(info_label(
                "Die Zellen an den gewählten Flächen werden bis zur angegebenen Stufe verfeinert – "
                "geeignet für Bereiche mit starken Gradienten (Umlenkungen, Kanten, Spalte)."))
        elif kind == "box":
            p1 = existing.point1 if existing else tuple(centre - ext / 4)
            p2 = existing.point2 if existing else tuple(centre + ext / 4)
            self.p1, self.p2 = _VecEdit(p1), _VecEdit(p2)
            form.addRow("Minimum", self.p1)
            form.addRow("Maximum", self.p2)
            lay.addLayout(form)
        elif kind == "cylinder":
            a = centre.copy()
            b = centre.copy()
            a[long_ax] -= ext[long_ax] / 4
            b[long_ax] += ext[long_ax] / 4
            self.p1 = _VecEdit(existing.point1 if existing else tuple(a))
            self.p2 = _VecEdit(existing.point2 if existing else tuple(b))
            self.radius = double_spin(0.01, 1e6, 1000 * (existing.radius if existing else 0.6 * diameter),
                                      2, "mm", 1.0)
            form.addRow("Achse Anfang", self.p1)
            form.addRow("Achse Ende", self.p2)
            form.addRow("Radius", self.radius)
            lay.addLayout(form)
        else:
            self.p1 = _VecEdit(existing.point1 if existing else tuple(centre))
            self.radius = double_spin(0.01, 1e6, 1000 * (existing.radius if existing else diameter),
                                      2, "mm", 1.0)
            form.addRow("Mittelpunkt", self.p1)
            form.addRow("Radius", self.radius)
            lay.addLayout(form)
        if kind != "faces":
            lay.addWidget(info_label(
                f"Alle Fluidzellen im Bereich werden verfeinert. Geometrie: x {1000 * lo[0]:.4g} … "
                f"{1000 * hi[0]:.4g}, y {1000 * lo[1]:.4g} … {1000 * hi[1]:.4g}, z {1000 * lo[2]:.4g} … "
                f"{1000 * hi[2]:.4g} mm."))

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.level.valueChanged.connect(self._update_size)
        self._update_size()

    def _update_size(self) -> None:
        h = self.settings.cell_size_at(self.diameter, self.level.value())
        self.size_label.setText(
            f"Zellkantenlänge im lokalen Netz ≈ {1000 * h:.3g} mm "
            f"(Grundzelle {1000 * self.settings.base_cell_size(self.diameter):.3g} mm)")

    def build(self) -> LocalRefinement:
        common = {"kind": self.kind, "level": self.level.value(), "name": self.name.text().strip()}
        if self.kind == "faces":
            faces = tuple(self.faces.item(i).data(Qt.UserRole) for i in range(self.faces.count())
                          if self.faces.item(i).checkState() == Qt.Checked)
            return LocalRefinement(**common, faces=faces, distance_cells=self.distance.value())
        if self.kind == "box":
            return LocalRefinement(**common, point1=self.p1.value(), point2=self.p2.value())
        if self.kind == "cylinder":
            return LocalRefinement(**common, point1=self.p1.value(), point2=self.p2.value(),
                                   radius=self.radius.value() / 1000.0)
        return LocalRefinement(**common, point1=self.p1.value(), radius=self.radius.value() / 1000.0)

    def _accept(self) -> None:
        try:
            self.result_refinement = self.build()
        except ValueError as exc:
            QMessageBox.warning(self, "Lokales Netz", str(exc))
            return
        self.accept()


__all__ = ["RefinementDialog"]
