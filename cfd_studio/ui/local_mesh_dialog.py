"""Fenster „Lokales Netz“ für Baugruppen – aufgebaut wie in SolidWorks Flow Simulation."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QRadioButton, QSpinBox, QVBoxLayout, QWidget,
)

from cfd_studio.solver.cht_case import ChtLocalMesh


def _level(value: int, tip: str) -> QSpinBox:
    w = QSpinBox()
    w.setRange(0, 9)
    w.setSpecialValueText("aus")
    w.setValue(int(value))
    w.setToolTip(tip)
    return w


class LocalMeshDialog(QDialog):
    """Bereich (Bauteile oder Quader) und Verfeinerung: Fluidzellen, Festkörperzellen,
    Fluid-Festkörper-Grenze, enge Kanäle."""

    def __init__(self, geo, mesh: ChtLocalMesh | None = None, selected: list[str] | None = None,
                 global_level: int = 2, cell_mm: float = 4.0, parent=None):
        super().__init__(parent)
        self.geo = geo
        self.selected = list(selected or [])
        m = mesh or ChtLocalMesh(bodies=list(self.selected), surface_level=global_level + 2)
        self.setWindowTitle("Lokales Netz")
        self.resize(560, 720)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(m.name)
        form.addRow("Name", self.name)
        self.enabled = QCheckBox("aktiv")
        self.enabled.setChecked(bool(m.enabled))
        form.addRow("", self.enabled)
        lay.addLayout(form)

        # ---- Auswahl
        sel = QGroupBox("Auswahl")
        sl = QVBoxLayout(sel)
        mode_row = QHBoxLayout()
        self.by_bodies = QRadioButton("Bauteile")
        self.by_box = QRadioButton("Quader (Raumbereich)")
        grp = QButtonGroup(self)
        grp.addButton(self.by_bodies)
        grp.addButton(self.by_box)
        (self.by_box if (m.box and not m.bodies) else self.by_bodies).setChecked(True)
        mode_row.addWidget(self.by_bodies)
        mode_row.addWidget(self.by_box)
        mode_row.addStretch()
        sl.addLayout(mode_row)
        self.bodies = QListWidget()
        for b in geo.bodies:
            it = QListWidgetItem(b.name)
            it.setData(Qt.UserRole, b.key)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if b.key in m.bodies else Qt.Unchecked)
            self.bodies.addItem(it)
        self.bodies.setMinimumHeight(140)
        sl.addWidget(self.bodies)
        take = QPushButton("In der Grafik markierte Bauteile übernehmen")
        take.setEnabled(bool(self.selected))
        take.clicked.connect(self._take_selection)
        sl.addWidget(take)
        self.box_w = QWidget()
        bl = QFormLayout(self.box_w)
        bl.setContentsMargins(0, 0, 0, 0)
        box = list(m.box) if m.box else list(self._hull(self.selected or [b.key for b in geo.bodies]))
        self.box_spins = []
        for i, lab in enumerate(("x min", "y min", "z min", "x max", "y max", "z max")):
            w = QDoubleSpinBox()
            w.setRange(-1e6, 1e6)
            w.setDecimals(1)
            w.setSuffix(" mm")
            w.setValue(box[i] * 1000.0)
            self.box_spins.append(w)
            bl.addRow(lab, w)
        hull = QPushButton("Hüllquader der markierten/gewählten Bauteile")
        hull.clicked.connect(self._box_from_bodies)
        bl.addRow("", hull)
        sl.addWidget(self.box_w)
        lay.addWidget(sel)
        self.by_bodies.toggled.connect(self._mode)
        self._mode()

        # ---- Verfeinerung (wie SolidWorks: Refining Cells)
        ref = QGroupBox("Verfeinerung der Zellen (Stufe: jede Stufe halbiert die Zellgröße)")
        rf = QFormLayout(ref)
        self.fluid_level = _level(m.fluid_level, "Fluidzellen in der Umgebung der Bauteile bzw. im Quader")
        self.fluid_dist = QDoubleSpinBox()
        self.fluid_dist.setRange(0.0, 1e4)
        self.fluid_dist.setDecimals(1)
        self.fluid_dist.setSuffix(" mm")
        self.fluid_dist.setSpecialValueText("1 Grundzelle")
        self.fluid_dist.setValue(m.fluid_distance * 1000.0)
        self.solid_level = _level(m.solid_level, "Zellen im Inneren der Bauteile (Wärmeleitung in dünnen Wänden)")
        self.surface_level = _level(m.surface_level, "Zellen an den Flächen der Bauteile (Fluid-Festkörper-Grenze)")
        fr = QWidget()
        frl = QHBoxLayout(fr)
        frl.setContentsMargins(0, 0, 0, 0)
        frl.addWidget(self.fluid_level)
        frl.addWidget(QLabel("im Abstand"))
        frl.addWidget(self.fluid_dist)
        rf.addRow("Fluidzellen", fr)
        rf.addRow("Festkörperzellen", self.solid_level)
        rf.addRow("Fluid-Festkörper-Grenze", self.surface_level)
        lay.addWidget(ref)

        # ---- Enge Kanäle
        ch = QGroupBox("Enge Kanäle (Spalte zwischen Rippen, dünne Kanäle)")
        cf = QFormLayout(ch)
        self.gap_cells = QSpinBox()
        self.gap_cells.setRange(0, 30)
        self.gap_cells.setSpecialValueText("aus")
        self.gap_cells.setValue(int(m.gap_cells))
        self.gap_cells.setToolTip("Mindestzahl Zellen über die Spaltweite (z. B. 4); verfeinert automatisch, "
                                  "bis der Spalt so viele Zellen hat oder die höchste Stufe erreicht ist")
        self.gap_max = QSpinBox()
        self.gap_max.setRange(1, 9)
        self.gap_max.setValue(int(m.gap_max_level or 4))
        cf.addRow("Zellen über die Spaltweite", self.gap_cells)
        cf.addRow("höchste Stufe", self.gap_max)
        lay.addWidget(ch)

        h = cell_mm
        hint = QLabel(f"Grundzelle {h:g} mm, globale Stufe {global_level} → Zelle an Flächen "
                      f"{h / 2 ** global_level:.2f} mm. Stufe 3 = {h / 8:.2f} mm, 4 = {h / 16:.2f} mm, "
                      f"5 = {h / 32:.2f} mm. Dünne Wände brauchen mindestens 2 Zellen über die Dicke.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: palette(mid);")
        lay.addWidget(hint)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _mode(self) -> None:
        b = self.by_bodies.isChecked()
        self.bodies.setEnabled(b)
        self.box_w.setVisible(not b)

    def _take_selection(self) -> None:
        for i in range(self.bodies.count()):
            it = self.bodies.item(i)
            it.setCheckState(Qt.Checked if it.data(Qt.UserRole) in self.selected else Qt.Unchecked)

    def _checked(self) -> list[str]:
        return [self.bodies.item(i).data(Qt.UserRole) for i in range(self.bodies.count())
                if self.bodies.item(i).checkState() == Qt.Checked]

    def _hull(self, keys: list[str]) -> tuple:
        bs = [b.bounds for b in self.geo.bodies if b.key in keys] or [self.geo.bounds]
        lo = [min(b[k] for b in bs) for k in range(3)]
        hi = [max(b[k + 3] for b in bs) for k in range(3)]
        return (*lo, *hi)

    def _box_from_bodies(self) -> None:
        for w, v in zip(self.box_spins, self._hull(self._checked() or self.selected)):
            w.setValue(v * 1000.0)

    def result_mesh(self) -> ChtLocalMesh:
        box = [w.value() / 1000.0 for w in self.box_spins] if self.by_box.isChecked() else None
        return ChtLocalMesh(
            name=self.name.text().strip() or "Lokales Netz",
            bodies=[] if box else self._checked(), box=box,
            fluid_level=self.fluid_level.value(), fluid_distance=self.fluid_dist.value() / 1000.0,
            solid_level=self.solid_level.value(), surface_level=self.surface_level.value(),
            gap_cells=self.gap_cells.value(), gap_max_level=self.gap_max.value(),
            enabled=self.enabled.isChecked())


__all__ = ["LocalMeshDialog"]
