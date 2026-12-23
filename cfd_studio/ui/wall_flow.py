"""Bausteine der Wandbedingungen: Strömungseigenschaften auf der Seite „Wandbedingungen“, Auswahl und
Wandparameter auf der Seite „Randbedingung“ (wie „Real/Ideal/Outer Wall“ in SolidWorks Flow) und die Auswahl
einzelner CAD-Flächen durch Anklicken."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QToolButton,
    QVBoxLayout, QWidget,
)

from cfd_studio.solver.cht_case import patch_place
from cfd_studio.solver.patch_split import PREFIX
from cfd_studio.ui.property_manager import CollapsibleGroup
from cfd_studio.ui.widgets import CompactDoubleSpinBox


def _spin(lo: float, hi: float, decimals: int, suffix: str) -> CompactDoubleSpinBox:
    w = CompactDoubleSpinBox()
    w.setDecimals(decimals)
    w.setRange(lo, hi)
    w.setKeyboardTracking(False)
    w.setSuffix(" " + suffix)
    return w


def _rough_spin() -> CompactDoubleSpinBox:
    w = _spin(0.0, 1e5, 1, "µm")
    w.setToolTip("Rauheit Rz; als Sandrauheit k_s = Rz angesetzt (Näherung). 0 = glatt")
    return w


def _velocity_row() -> tuple[QWidget, list]:
    """Drei Felder für die Geschwindigkeit einer bewegten Wand."""
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    spins = [_spin(-1e4, 1e4, 3, "m/s") for _ in range(3)]
    for axis, spin in zip("xyz", spins):
        spin.setToolTip(f"Geschwindigkeit der Wand in {axis}-Richtung")
        row.addWidget(spin)
    return box, spins


class WallFlowGroup(QWidget):
    """Gruppen „Strömung an der Wand“ und „Einzelne Flächen“ der Wandseite. ``changed``: Eingabe geändert."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loading = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        flow = CollapsibleGroup("Strömung an der Wand")
        lay.addWidget(flow)
        f = QFormLayout()
        f.setRowWrapPolicy(QFormLayout.WrapLongRows)
        flow.content.addLayout(f)
        self.kind = QComboBox()
        self.kind.addItem("Haftwand (real)", False)
        self.kind.addItem("reibungsfrei (ideal)", True)
        f.addRow("Wandart", self.kind)
        self.rough = _rough_spin()
        f.addRow("Rauheit Rz", self.rough)
        self.moving = QCheckBox("bewegte Wand")
        f.addRow(self.moving)
        self.velocity_box, self.velocity = _velocity_row()
        f.addRow(self.velocity_box)
        note = QLabel("Wirkt nur auf benetzte Flächen (Fluidwände oder angeklickte Flächen) und nur mit dem "
                      "Löser OpenFOAM.")
        note.setWordWrap(True)
        flow.content.addWidget(note)

        faces = CollapsibleGroup("Einzelne Flächen")
        lay.addWidget(faces)
        self.pick = QPushButton("Fläche in der Grafik wählen")
        self.pick.setCheckable(True)
        self.pick.setToolTip("Eingeschaltet: Doppelklick auf eine Fläche nimmt sie in diese Bedingung auf "
                             "bzw. wieder heraus")
        faces.content.addWidget(self.pick)

        self.kind.currentIndexChanged.connect(self._emit)
        for spin in (self.rough, *self.velocity):
            spin.valueChanged.connect(self._emit)
        self.moving.toggled.connect(self._emit)
        self.velocity_box.setVisible(False)

    def _emit(self, *_a) -> None:
        self.velocity_box.setVisible(self.moving.isChecked())
        if not self._loading:
            self.changed.emit()

    def load(self, wall) -> None:
        self._loading = True
        try:
            self.kind.setCurrentIndex(1 if wall is not None and wall.slip else 0)
            self.rough.setValue(wall.roughness if wall is not None else 0.0)
            velocity = wall.velocity if wall is not None else None
            self.moving.setChecked(velocity is not None)
            for spin, v in zip(self.velocity, velocity or (0.0, 0.0, 0.0)):
                spin.setValue(v)
            self.velocity_box.setVisible(velocity is not None)
        finally:
            self._loading = False

    def store(self, wall) -> None:
        wall.slip = bool(self.kind.currentData())
        wall.roughness = 0.0 if wall.slip else self.rough.value()
        wall.velocity = [s.value() for s in self.velocity] if self.moving.isChecked() and not wall.slip else None


class WallSelection(QWidget):
    """Auswahl einer Wandbedingung: gewählte Flächen und Bauteile, „Bauteil hinzufügen“ und „Entfernen“."""

    added = Signal(str)
    removed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.setToolTip("Flächen und Bauteile dieser Wandbedingung")
        lay.addWidget(self.list)
        row = QHBoxLayout()
        self.add = QComboBox()
        self.add.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.add.setMinimumContentsLength(12)
        row.addWidget(self.add, 1)
        self.remove = QPushButton("Entfernen")
        row.addWidget(self.remove)
        lay.addLayout(row)
        self.note = QLabel()
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        self.add.currentIndexChanged.connect(self._on_add)
        self.remove.clicked.connect(self._on_remove)

    def load(self, items: list[tuple[str, str]], choices: list[tuple[str, str]], note: str) -> None:
        self.list.clear()
        for target, text in items:
            item = QListWidgetItem(text, self.list)
            item.setData(Qt.UserRole, target)
            item.setToolTip(text)
        if items:                                      # nur so hoch wie nötig
            self.list.setFixedHeight(min(len(items), 5) * max(self.list.sizeHintForRow(0), 18)
                                     + 2 * self.list.frameWidth())
        self.list.setVisible(bool(items))
        self.remove.setVisible(bool(items))
        self.add.blockSignals(True)
        self.add.clear()
        self.add.addItem("Bauteil hinzufügen …", None)
        for target, text in choices:
            self.add.addItem(text, target)
        self.add.blockSignals(False)
        self.set_note(note)

    def set_note(self, text: str) -> None:
        self.note.setText(text)
        self.note.setVisible(bool(text))

    def _on_add(self, *_a) -> None:
        if self.add.currentData():
            self.added.emit(self.add.currentData())

    def _on_remove(self) -> None:
        item = self.list.currentItem() or (self.list.item(0) if self.list.count() == 1 else None)
        if item is not None:
            self.removed.emit(item.data(Qt.UserRole))


def _toggle(text: str, tip: str) -> QToolButton:
    b = QToolButton()
    b.setText(text)
    b.setToolTip(tip)
    b.setCheckable(True)
    b.setMinimumWidth(34)
    return b


class WallParameters(QWidget):
    """„Wandparameter“ und „Wandbewegung“. ``changed`` nennt das geänderte Feld – nur dieses wird übernommen,
    alle anderen Angaben der Bedingung bleiben, wie sie sind."""

    changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loading = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        self.group = CollapsibleGroup("Wandparameter")
        lay.addWidget(self.group)
        self.form = f = QFormLayout()
        f.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.group.content.addLayout(f)
        self.tw_on = _toggle("Tw", "Wandtemperatur vorgeben")
        self.tw = _spin(-200.0, 2000.0, 2, "°C")
        f.addRow(self.tw_on, self.tw)
        self.alpha_on = _toggle("α", "Wärmeübergang an die Umgebung: α und Umgebungstemperatur")
        self.alpha = _spin(0.0, 1e6, 2, "W/(m²·K)")
        f.addRow(self.alpha_on, self.alpha)
        self.natural = QCheckBox("natürliche Konvektion (α wird berechnet)")
        f.addRow(self.natural)
        self.ambient = _spin(-100.0, 1000.0, 2, "°C")
        f.addRow("Umgebung T", self.ambient)
        self.rough = _rough_spin()
        f.addRow("Rauheit Rz", self.rough)

        self.motion = CollapsibleGroup("Wandbewegung")
        lay.addWidget(self.motion)
        self.moving = QCheckBox("Wandbewegung")
        self.motion.content.addWidget(self.moving)
        self.velocity_box, self.velocity = _velocity_row()
        self.motion.content.addWidget(self.velocity_box)

        self.extra = QLabel()
        self.extra.setWordWrap(True)
        lay.addWidget(self.extra)
        self.more = QPushButton("Alle Angaben (Seite Wandbedingungen) …")
        self.more.setToolTip("Wärmestrom, Strahlung, Dämmung, Übergangswiderstand, Vorlagen")
        lay.addWidget(self.more)

        self.tw_on.toggled.connect(lambda on: self._on_switch("tw_on", on, self.alpha_on))
        self.alpha_on.toggled.connect(lambda on: self._on_switch("alpha_on", on, self.tw_on))
        for name, spin in (("tw", self.tw), ("alpha", self.alpha), ("ambient", self.ambient), ("rough", self.rough)):
            spin.valueChanged.connect(lambda _v, n=name: self._emit(n))
        self.natural.toggled.connect(lambda _on: self._emit("natural"))
        self.moving.toggled.connect(lambda _on: self._emit("motion"))
        for spin in self.velocity:
            spin.valueChanged.connect(lambda _v: self._emit("motion"))

    def load(self, wall, wall_type: str, extra: str) -> None:
        """Felder aus der Bedingung ``wall`` füllen; ``wall_type``: „real“, „ideal“ oder „outer“."""
        self._loading = True
        try:
            self.tw_on.setChecked(wall.kind == "temperature")
            self.alpha_on.setChecked(wall.kind == "convection")
            self.tw.setValue(wall.temperature)
            self.alpha.setValue(wall.htc)
            self.natural.setChecked(wall.natural)
            self.ambient.setValue(wall.ambient)
            self.rough.setValue(wall.roughness)
            self.moving.setChecked(wall.velocity is not None)
            for spin, v in zip(self.velocity, wall.velocity or (0.0, 0.0, 0.0)):
                spin.setValue(v)
        finally:
            self._loading = False
        self.group.setVisible(wall_type != "ideal")
        self.form.setRowVisible(self.rough, wall_type == "real")
        self.motion.setVisible(wall_type == "real")
        self.extra.setText(extra)
        self.extra.setVisible(bool(extra))
        self._state()

    def _state(self) -> None:
        convection = self.alpha_on.isChecked()
        self.tw.setEnabled(self.tw_on.isChecked())
        self.alpha.setEnabled(convection and not self.natural.isChecked())
        self.natural.setEnabled(convection)
        self.ambient.setEnabled(convection)
        self.velocity_box.setVisible(self.moving.isChecked())

    def _on_switch(self, name: str, on: bool, other: QToolButton) -> None:
        if self._loading:
            return
        if on:                                    # Tw und α schließen sich aus
            other.blockSignals(True)
            other.setChecked(False)
            other.blockSignals(False)
        self._emit(name)

    def _emit(self, name: str) -> None:
        if not self._loading:
            self._state()
            self.changed.emit(name)


def nearest_face(triangles: dict, point) -> str | None:
    """CAD-Fläche, deren Dreiecke der Stelle ``point`` am nächsten liegen."""
    from cfd_studio.solver.patch_split import _surface

    best = None
    for face, tri in triangles.items():
        if not len(tri):
            continue
        surf = _surface(tri)
        _cell, closest = surf.find_closest_cell(np.asarray(point, float), return_closest_point=True)
        d = float(np.linalg.norm(np.asarray(closest) - point))
        if best is None or d < best[0]:
            best = (d, face)
    return best[1] if best else None


def face_label(geo, face: str, fluids: dict[str, str] | None = None) -> str:
    """„Fläche f12 – Gehäuse, Außenfläche (23 cm²)“. ``fluids``: Schlüssel → Name."""
    info = next((x for x in getattr(geo, "cad_faces", None) or [] if x["id"] == face), None)
    if info is None:
        return f"Fläche {face}"
    return f"Fläche {face} – {patch_place(geo, fluids or {}, info['patch'])} ({info['area'] * 1e4:.0f} cm²)"


def face_overlays(triangles: dict, targets, color=(224, 79, 143)) -> list[dict]:
    """Gewählte CAD-Flächen als Überlagerung der Geometrieansicht, beidseitig leicht angehoben – genau auf der
    Oberfläche würde die Farbe flimmern."""
    from cfd_studio.solver.patch_split import _surface

    out = []
    chosen = [triangles.get(t[len(PREFIX):]) for t in targets or () if t.startswith(PREFIX)]
    chosen = [np.asarray(tri, float) for tri in chosen if tri is not None and len(tri)]
    if not chosen:
        return out
    points = np.concatenate([np.asarray(tri, float).reshape(-1, 3) for tri in triangles.values() if len(tri)])
    gap = 0.002 * float(np.linalg.norm(np.ptp(points, axis=0)))
    for tri in chosen:
        normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        lift = gap * normal / np.maximum(np.linalg.norm(normal, axis=1), 1e-30)[:, None]
        mesh = _surface(np.concatenate([tri + lift[:, None, :], tri - lift[:, None, :]]))
        out.append({"mesh": mesh, "color": color, "opacity": 1.0})
    return out
