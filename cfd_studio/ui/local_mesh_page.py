"""„Lokales Netz“ als Eigenschaftenseite mit Stufenreglern – wie der PropertyManager in SolidWorks Flow.

* ``LocalMeshPage``: Baugruppe (:class:`ChtLocalMesh`). Der Vernetzer der Baugruppe kann Bauteile und Quader.
* ``RefinementPage``: Einzelfluid (:class:`LocalRefinement`): Flächen, Quader, Zylinder, Kugel.

Jede Änderung wirkt sofort; ✗ stellt den Stand beim Öffnen wieder her. Geschrieben wird nur das geänderte Feld,
damit Öffnen und ✓ vorhandene Werte nicht rundet."""

from __future__ import annotations

import copy

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QRadioButton, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from cfd_studio.meshing.mesh_settings import KIND_LABELS, MAX_LEVEL, LocalRefinement
from cfd_studio.solver.cht_case import ChtLocalMesh
from cfd_studio.ui.icons import icon
from cfd_studio.ui.property_manager import CollapsibleGroup
from cfd_studio.ui.tree_help import page_heading
from cfd_studio.ui.widgets import double_spin, info_label

MAX_CHT_LEVEL = 9           # Stufen 0 … 9 wie in SolidWorks Flow
DRAG_HINT = ("In der Grafik ziehen: Pfeile an den Flächen ändern die Größe, Kugel und Achspfeile in der Mitte "
             "verschieben den Quader. Esc bricht das Ziehen ab.")


class _NoWheel(QObject):
    """Das Mausrad scrollt die Seite; Werte ändert es nur in dem Feld, das den Fokus hat."""

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 – Qt
        if event.type() == QEvent.Wheel and not obj.hasFocus():
            event.ignore()
            return True
        return False


def _keep_wheel(*fields: QWidget) -> None:
    for field in fields:
        field.setFocusPolicy(Qt.StrongFocus)          # das Rad allein gibt keinen Fokus
        field.installEventFilter(_NoWheel(field))


class LevelSlider(QWidget):
    """Regler für eine Verfeinerungsstufe: Beschriftung, darunter „min ——o—— max“ und die Zellgröße."""

    valueChanged = Signal(int)

    def __init__(self, title: str, low: int = 0, high: int = MAX_CHT_LEVEL, tip: str = ""):
        super().__init__()
        self._cell = 0.0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 4)
        lay.setSpacing(1)
        self.title = QLabel(title)
        self.title.setWordWrap(True)
        lay.addWidget(self.title)
        row = QHBoxLayout()
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(low, high)
        self.slider.setPageStep(1)
        self.slider.setTickPosition(QSlider.TicksBelow)
        self.slider.setTickInterval(1)
        self.slider.setAccessibleName(title)
        _keep_wheel(self.slider)
        row.addWidget(QLabel(str(low)))
        row.addWidget(self.slider, 1)
        row.addWidget(QLabel(str(high)))
        lay.addLayout(row)
        self.info = info_label()
        lay.addWidget(self.info)
        if tip:
            self.setToolTip(tip)
        self.slider.valueChanged.connect(self._changed)
        self._show()

    def value(self) -> int:
        return self.slider.value()

    def setValue(self, value: int) -> None:  # noqa: N802 – wie bei den Qt-Feldern
        self.slider.setValue(int(value))
        self._show()

    def set_cell(self, cell_mm: float) -> None:
        """Größe der Grundzelle, für die Anzeige „Zelle ≈ …“."""
        self._cell = float(cell_mm)
        self._show()

    def _changed(self, value: int) -> None:
        self._show()
        self.valueChanged.emit(value)

    def _show(self) -> None:
        v = self.slider.value()
        size = f" · Zelle ≈ {self._cell / 2 ** v:.3g} mm".replace(".", ",") if self._cell else ""
        self.info.setText(f"Stufe {v}{size}")


def _spin_mm(value_m: float = 0.0, decimals: int = 3, prefix: str = "") -> QDoubleSpinBox:
    w = double_spin(-1e6, 1e6, 1000.0 * value_m, decimals, "mm", 1.0)
    w.setPrefix(prefix)
    return w


def _radios(labels: list[tuple[str, str]], layout) -> dict[str, QRadioButton]:
    group = QButtonGroup(layout.parentWidget())
    out = {}
    for key, text in labels:
        out[key] = button = QRadioButton(text)
        group.addButton(button)
        layout.addWidget(button)
    return out


# ================================================================ Baugruppe
class LocalMeshPage(QWidget):
    """Lokales Netz einer Baugruppe: Bauteile oder Quader, getrennte Stufen, enge Kanäle."""

    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.mesh: ChtLocalMesh | None = None
        self.index = -1
        self._geo = None
        self._loading = False
        self._hooked = False
        self._drawn = False                  # ein Quader ist gerade in der Grafik
        self._typed: dict[int, float] = {}   # getippte Grenzen, die noch keinen gültigen Quader ergeben
        self._name = ""
        lay = QVBoxLayout(self)
        lay.addWidget(page_heading("Lokales Netz", "mesh", True))
        self.none_label = info_label("Kein lokales Netz gewählt. Einfügen → Lokales Netz.")
        lay.addWidget(self.none_label)
        self.content = QWidget()
        cl = QVBoxLayout(self.content)
        cl.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.content)

        sel = CollapsibleGroup("Auswahl")
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name")
        self.enabled = QCheckBox("aktiv")
        sel.content.addWidget(self.name)
        sel.content.addWidget(self.enabled)
        radios = _radios([("bodies", "Bauteile"), ("box", "Quader")], sel.content)
        self.by_bodies, self.by_box = radios["bodies"], radios["box"]
        self.shape_note = info_label("Zylinder und Kugel kann der Vernetzer der Baugruppe nicht vernetzen.")
        sel.content.addWidget(self.shape_note)
        self.bodies = QListWidget()
        self.bodies.setMinimumHeight(110)
        self.bodies.setMaximumHeight(170)
        sel.content.addWidget(self.bodies)
        self.pick_hint = info_label("Doppelklick auf ein Bauteil in der Grafik nimmt es auf oder heraus.")
        sel.content.addWidget(self.pick_hint)
        self.box_widget = QWidget()
        bl = QVBoxLayout(self.box_widget)
        bl.setContentsMargins(0, 0, 0, 0)
        self.box_spins = []
        for i, prefix in enumerate(("x min: ", "y min: ", "z min: ", "x max: ", "y max: ", "z max: ")):
            spin = _spin_mm(prefix=prefix)
            spin.valueChanged.connect(lambda v, i=i: self._on_box(i, v))
            self.box_spins.append(spin)
            bl.addWidget(spin)
        self.hull_btn = QPushButton("Hüllquader der Bauteile")
        self.hull_btn.setToolTip("Quader um die angehakten Bauteile (ohne Haken: um alle)")
        self.hull_btn.clicked.connect(self._set_hull)
        bl.addWidget(self.hull_btn)
        bl.addWidget(info_label(DRAG_HINT))
        sel.content.addWidget(self.box_widget)
        cl.addWidget(sel)

        ref = CollapsibleGroup("Zellenverfeinerung")
        self.fluid_level = LevelSlider("Fluidzellen")
        self.fluid_distance = double_spin(0.0, 1e4, 0.0, 2, "mm", 0.5)
        self.fluid_distance.setPrefix("Abstand: ")
        self.fluid_distance.setSpecialValueText("Abstand: 1 Grundzelle")
        self.fluid_distance.setToolTip("So weit um die Bauteile werden die Fluidzellen verfeinert")
        self.solid_level = LevelSlider("Festkörperzellen", tip="Zellen in den Bauteilen (dünne Wände)")
        self.surface_level = LevelSlider("Fluid-Festkörper-Grenze", tip="Zellen an den Flächen der Bauteile")
        for w in (self.fluid_level, self.fluid_distance, self.solid_level, self.surface_level):
            ref.content.addWidget(w)
        cl.addWidget(ref)

        gaps = CollapsibleGroup("Kanäle (enge Spalte)")
        self.gap_cells = QSpinBox()
        self.gap_cells.setRange(0, 30)
        self.gap_cells.setPrefix("Zellen über den Spalt: ")
        self.gap_cells.setSpecialValueText("Kanäle: aus")
        self.gap_max = LevelSlider("Höchste Stufe in Kanälen", low=1)
        gaps.content.addWidget(self.gap_cells)
        gaps.content.addWidget(self.gap_max)
        cl.addWidget(gaps)

        _keep_wheel(*self.box_spins, self.fluid_distance, self.gap_cells)
        self.warning = info_label()
        cl.addWidget(self.warning)
        self.estimate = info_label()
        cl.addWidget(self.estimate)
        lay.addStretch()

        self.name.editingFinished.connect(self._on_name)
        self.enabled.toggled.connect(lambda on: self._write("enabled", bool(on)))
        self.by_box.toggled.connect(self._on_mode)
        self.bodies.itemChanged.connect(self._on_bodies)
        self.fluid_level.valueChanged.connect(self._on_fluid_level)
        self.fluid_distance.valueChanged.connect(lambda v: self._write("fluid_distance", v / 1000.0))
        self.solid_level.valueChanged.connect(lambda v: self._write("solid_level", v))
        self.surface_level.valueChanged.connect(lambda v: self._write("surface_level", v))
        self.gap_cells.valueChanged.connect(lambda v: self._write("gap_cells", v))
        self.gap_max.valueChanged.connect(lambda v: self._write("gap_max_level", v))
        self.clear()

    # ---------------------------------------------------------------- Anzeigen
    def clear(self) -> None:
        self.mesh, self.index = None, -1
        self.content.setVisible(False)
        self.none_label.setVisible(True)

    def load(self, index: int) -> None:
        """Eintrag ``index`` der lokalen Netze anzeigen (ohne ihn zu ändern)."""
        mesh, geo = self.panel.local_meshes[index], self.panel.geo
        self.mesh, self.index, self._geo, self._name = mesh, index, geo, mesh.name
        self._typed = {}
        self._loading = True
        try:
            self.none_label.setVisible(False)
            self.content.setVisible(True)
            self.name.setText(mesh.name)
            self.enabled.setChecked(bool(mesh.enabled))
            self.bodies.clear()
            for b in geo.bodies if geo is not None else []:
                item = QListWidgetItem(b.name)
                item.setData(Qt.UserRole, b.key)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if b.key in mesh.bodies else Qt.Unchecked)
                self.bodies.addItem(item)
            box = bool(mesh.box) and not mesh.bodies
            (self.by_box if box else self.by_bodies).setChecked(True)
            self._fill_box(mesh.box if box else self._hull(mesh.bodies))
            self.fluid_distance.setValue(mesh.fluid_distance * 1000.0)
            self.gap_cells.setValue(int(mesh.gap_cells))
            self.gap_max.setValue(int(mesh.gap_max_level))
            self._fill_levels()
            for slider in (self.fluid_level, self.solid_level, self.surface_level, self.gap_max):
                slider.set_cell(self.panel.cell.value())
        finally:
            self._loading = False
        self._show_mode()

    def sync(self) -> None:
        """Die Liste der lokalen Netze hat sich geändert (Löschen, ✗, anderes Projekt)."""
        if self.mesh is None:
            return
        if self.panel.geo is None:
            self.clear()
            return
        meshes = self.panel.local_meshes
        here = next((i for i, m in enumerate(meshes) if m is self.mesh), None)
        if here is not None and self._geo is self.panel.geo:
            self.index = here
            return
        if 0 <= self.index < len(meshes):
            self.load(self.index)
        else:
            self.clear()
        if self._drawn or self.box():                  # der Quader in der Grafik gehörte zum alten Eintrag
            self.redraw()

    def showEvent(self, event) -> None:  # noqa: N802 – Qt
        self.sync()
        super().showEvent(event)

    def _fill_levels(self) -> None:
        m = self.mesh
        box = self.by_box.isChecked()
        # im Quader vernetzt der Kern alles mit der höchsten der drei Stufen
        self.fluid_level.setValue(max(m.fluid_level, m.solid_level, m.surface_level) if box else m.fluid_level)
        self.solid_level.setValue(m.solid_level)
        self.surface_level.setValue(m.surface_level)

    def _fill_box(self, box) -> None:
        for spin, v in zip(self.box_spins, box):
            spin.setValue(1000.0 * v)

    def _show_mode(self) -> None:
        box = self.by_box.isChecked()
        self.bodies.setVisible(not box)
        self.pick_hint.setVisible(not box)
        self.box_widget.setVisible(box)
        for w in (self.fluid_distance, self.solid_level, self.surface_level):
            w.setVisible(not box)
        self.fluid_level.title.setText("Alle Zellen im Quader" if box else "Fluidzellen")
        for w in (self.gap_cells, self.gap_max):
            w.setEnabled(not box)
        self._show_warning()

    def _show_warning(self) -> None:
        m = self.mesh
        if m is None:
            return
        problems = []
        if not m.bodies and not m.box:
            problems.append("Noch kein Bauteil gewählt – so wirkt das lokale Netz nicht.")
        elif not (m.fluid_level or m.solid_level or m.surface_level or (m.gap_cells and m.bodies)):
            problems.append("Alle Stufen 0: keine Verfeinerung.")
        if self._typed:
            problems.append("Noch nicht übernommen: Beim Quader muss das Maximum größer als das Minimum sein.")
        if max(m.fluid_level, m.solid_level, m.surface_level) >= 7:
            problems.append("Hohe Stufen erzeugen sehr viele Zellen – geschätzte Netzgröße beachten.")
        self.warning.setText("\n".join(problems))
        self.warning.setVisible(bool(problems))
        self.estimate.setText(self.panel.mesh_hint.text())

    # ---------------------------------------------------------------- Eingaben
    def _write(self, field: str, value) -> None:
        if self._loading or self.mesh is None:
            return
        setattr(self.mesh, field, value)
        self._changed()

    def _changed(self) -> None:
        self.panel._local_changed(self.index)
        self._show_warning()

    def _on_name(self) -> None:
        text = self.name.text().strip()
        if text != self._name:
            self._name = text or "Lokales Netz"
            self._write("name", self._name)

    def _checked(self) -> list[str]:
        return [self.bodies.item(i).data(Qt.UserRole) for i in range(self.bodies.count())
                if self.bodies.item(i).checkState() == Qt.Checked]

    def _on_bodies(self, *_args) -> None:
        if self.by_bodies.isChecked():
            self._write("bodies", self._checked())
            self.mark()

    def _on_fluid_level(self, value: int) -> None:
        if self._loading or self.mesh is None:
            return
        if self.by_box.isChecked():
            self.mesh.solid_level = self.mesh.surface_level = 0
        self._write("fluid_level", value)

    def _hull(self, keys) -> tuple:
        geo = self.panel.geo
        bounds = [b.bounds for b in geo.bodies if b.key in keys] or [b.bounds for b in geo.bodies] or [geo.bounds]
        return (*(min(b[k] for b in bounds) for k in range(3)), *(max(b[k + 3] for b in bounds) for k in range(3)))

    def _set_hull(self) -> None:
        if self.mesh is not None and self.by_box.isChecked():
            self.take_box(list(self._hull(self._checked())))

    def _on_box(self, index: int, value_mm: float) -> None:
        if self._loading or self.mesh is None or not self.by_box.isChecked() or not self.mesh.box:
            return
        self._typed[index] = value_mm / 1000.0
        box = [self._typed.get(i, v) for i, v in enumerate(self.mesh.box)]
        if any(box[k] >= box[k + 3] for k in range(3)):      # umgestülpt: erst mit der nächsten Eingabe gültig
            self._show_warning()
            return
        self._typed = {}
        self._write("box", box)
        self.redraw()

    def show_box(self, box) -> None:
        """Quader in die Felder schreiben, ohne ihn zu übernehmen (solange die Maus zieht)."""
        self._typed = {}
        loading, self._loading = self._loading, True
        self._fill_box(box)
        self._loading = loading

    def take_box(self, box) -> None:
        """Ganzen Quader auf einmal übernehmen (in der Grafik losgelassen, Hüllquader)."""
        self.show_box(box)
        self._write("box", list(box))
        self.redraw()

    def _on_mode(self, box: bool) -> None:
        if self._loading or self.mesh is None:
            self._show_mode()
            return
        self._typed = {}
        if box:
            values = list(self._hull(self.mesh.bodies))
            self._loading = True
            self._fill_box(values)
            self._loading = False
            self.mesh.box, self.mesh.bodies = values, []
        else:
            self.mesh.box, self.mesh.bodies = None, self._checked()
        self._loading = True
        self._fill_levels()
        self._loading = False
        self._show_mode()
        self._changed()
        self.mark()
        self.redraw()

    # ---------------------------------------------------------------- Grafik
    def active(self) -> bool:
        panel = self.panel
        return (self.mesh is not None and panel.sidebar.is_open()
                and panel.pages.currentIndex() == panel.page_index["local"])

    def box(self) -> list | None:
        """Quader zum Ziehen in der Grafik; ``None``, wenn die Seite zu oder das Netz weg ist."""
        if not self.active() or self._geo is not self.panel.geo or not self.mesh.box:
            return None
        return self.mesh.box if any(m is self.mesh for m in self.panel.local_meshes) else None

    def _left(self, *_args) -> None:
        """Seite geschlossen oder gewechselt: der Quader verschwindet aus der Grafik."""
        if self._drawn and not self.active():
            self.redraw()

    def mark(self) -> None:
        """Gewählte Bauteile in der Grafik gelb zeigen."""
        if self.panel.view3d.mode == "geometry" and self.mesh is not None:
            self.panel._mark_selection(("bodies", tuple(self.mesh.bodies)) if self.mesh.bodies else None)

    def redraw(self) -> None:
        if self.panel.view3d.mode == "geometry":
            self.panel._show_geometry(keep=True)

    def toggle_body(self, key: str) -> None:
        for i in range(self.bodies.count()):
            item = self.bodies.item(i)
            if item.data(Qt.UserRole) == key:
                item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)


def _unique(meshes: list, start: str, first: int) -> str:
    names, n = {m.name for m in meshes}, first
    while f"{start} {n}" in names:
        n += 1
    return f"{start} {n}"


def snapshot(panel):
    """Funktion, die die lokalen Netze auf den jetzigen Stand zurückstellt (für ✗)."""
    before = copy.deepcopy(panel.local_meshes)

    def undo() -> None:
        if panel.local_meshes != before:
            panel.local_meshes = copy.deepcopy(before)
            panel._local_changed()
            panel._refresh_tree_keep()
        if panel.local_page._drawn:          # ✗ läuft vor „geschlossen“: den Quader hier wegnehmen
            panel.local_page.redraw()

    return undo


def edit(panel, index: int, undo=None) -> bool:
    """Eigenschaften des lokalen Netzes ``index`` öffnen. ``undo``: was ✗ tun soll (sonst Stand von jetzt)."""
    if panel.geo is None or not 0 <= index < len(panel.local_meshes):
        return False
    page = panel.local_page
    if not page._hooked:
        page._hooked = True
        panel.sidebar.closed.connect(page._left)
        panel.pages.currentChanged.connect(page._left)
        panel.view3d.boxes.connect_page(page.box, page.show_box, page.take_box)
    undo = undo or snapshot(panel)
    page.load(index)
    panel.local_list.setCurrentRow(index)
    panel.pages.setCurrentIndex(panel.page_index["local"])
    title = page.mesh.name if page.mesh.name.startswith("Lokales Netz") else f"Lokales Netz – {page.mesh.name}"
    panel.sidebar.open_properties(title, panel._icon("refine"), undo)
    if panel.project is not None:
        panel._show_geometry(keep=True)
    page.mark()
    return True


def insert(panel, bodies: list[str] | None = None) -> bool:
    """Neues lokales Netz, vorbelegt mit der Auswahl in der Grafik; ✗ nimmt es wieder heraus."""
    if panel.geo is None:
        return False
    undo = snapshot(panel)
    selected = list(bodies if bodies is not None else panel._selected_bodies())
    name = _unique(panel.local_meshes, "Lokales Netz", len(panel.local_meshes) + 1)
    panel.local_meshes.append(ChtLocalMesh(name=name, bodies=selected,
                                           surface_level=min(panel.level.value() + 2, MAX_CHT_LEVEL)))
    panel.select_page("mesh")
    panel._local_changed(len(panel.local_meshes) - 1)
    return edit(panel, len(panel.local_meshes) - 1, undo)


def duplicate(panel, index: int) -> None:
    undo = snapshot(panel)
    new = copy.deepcopy(panel.local_meshes[index])
    n = 2
    while f"{new.name} ({n})" in {m.name for m in panel.local_meshes}:
        n += 1
    new.name = f"{new.name} ({n})"
    panel.local_meshes.append(new)
    panel._local_changed(len(panel.local_meshes) - 1)
    edit(panel, len(panel.local_meshes) - 1, undo)


def overlays(panel) -> list[dict]:
    """Quader des geöffneten lokalen Netzes für die Geometrieansicht."""
    page = getattr(panel, "local_page", None)
    if page is None:
        return []
    b = page.box()
    page._drawn = b is not None
    if b is None:
        return []
    import pyvista as pv

    from cfd_studio.postprocessing.visualization import REFINE_COLOR
    from cfd_studio.ui.box_tools import BODY, EDGES

    shape = pv.Box(bounds=(b[0], b[3], b[1], b[4], b[2], b[5]))
    return [{"mesh": shape, "color": REFINE_COLOR, "opacity": 0.3, "name": BODY, "region": True},
            {"mesh": shape.extract_feature_edges(45), "color": REFINE_COLOR, "width": 3, "name": EDGES}]


def pick(panel, patch: str) -> bool:
    """Doppelklick in der Grafik, während die Seite offen ist: Bauteil aufnehmen oder herausnehmen."""
    page = getattr(panel, "local_page", None)
    if page is None or not page.active():
        return False
    from cfd_studio.postprocessing.assembly_view import patch_info

    body = patch_info(patch, panel.geo, panel.current_setup())["body"]
    if body and page.by_bodies.isChecked():
        page.toggle_body(body)
    return True


# ================================================================ Einzelfluid
class RefinementPage(QWidget):
    """Lokales Netz bei einem Fluid: Flächen, Quader, Zylinder oder Kugel mit einer Stufe."""

    def __init__(self, window):
        super().__init__()
        self.window_ = window
        self.values: dict = {}
        self.current: LocalRefinement | None = None
        self._defaults: dict = {}
        self._new = False
        self._loading = False
        self._hooked = False
        lay = QVBoxLayout(self)
        lay.addWidget(page_heading("Lokales Netz", "mesh"))

        sel = CollapsibleGroup("Auswahl")
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name")
        sel.content.addWidget(self.name)
        self.kinds = _radios(list(KIND_LABELS.items()), sel.content)
        self.faces = QListWidget()
        self.faces.setMinimumHeight(140)
        sel.content.addWidget(self.faces)
        self.pick_hint = info_label("Doppelklick auf eine Fläche in der Grafik nimmt sie auf oder heraus.")
        sel.content.addWidget(self.pick_hint)
        self.shape_form = QFormLayout()
        self.shape_form.setRowWrapPolicy(QFormLayout.WrapAllRows)
        self.points = {}
        for key, title in (("point1", "Minimum"), ("point2", "Maximum")):
            box = QWidget()
            bl = QVBoxLayout(box)
            bl.setContentsMargins(0, 0, 0, 0)
            spins = [_spin_mm(prefix=f"{a}: ") for a in "xyz"]
            for i, spin in enumerate(spins):
                spin.valueChanged.connect(lambda v, k=key, i=i: self._on_point(k, i, v))
                bl.addWidget(spin)
            label = QLabel(title)
            self.shape_form.addRow(label, box)
            self.points[key] = (label, box, spins)
        self.radius = _spin_mm()
        self.radius.setMinimum(0.0)
        self.radius_label = QLabel("Radius")
        self.shape_form.addRow(self.radius_label, self.radius)
        sel.content.addLayout(self.shape_form)
        self.drag_hint = info_label(DRAG_HINT)
        sel.content.addWidget(self.drag_hint)
        lay.addWidget(sel)

        ref = CollapsibleGroup("Zellenverfeinerung")
        self.level = LevelSlider("Verfeinerungsstufe", low=1, high=MAX_LEVEL)
        self.distance = double_spin(0.5, 50.0, 3.0, 1, "Zellen", 0.5)
        self.distance.setPrefix("Dicke der Zone: ")
        ref.content.addWidget(self.level)
        ref.content.addWidget(self.distance)
        lay.addWidget(ref)
        _keep_wheel(*(s for _label, _box, spins in self.points.values() for s in spins), self.radius, self.distance)
        self.problem = info_label()
        lay.addWidget(self.problem)
        lay.addStretch()

        self.name.editingFinished.connect(lambda: self._set("name", self.name.text().strip()))
        for key, button in self.kinds.items():
            button.toggled.connect(lambda on, k=key: on and self._on_kind(k))
        self.faces.itemChanged.connect(lambda _it: self._set("faces", self._checked()))
        self.radius.valueChanged.connect(lambda v: self._set("radius", v / 1000.0))
        self.level.valueChanged.connect(lambda v: self._set("level", v))
        self.distance.valueChanged.connect(lambda v: self._set("distance_cells", v))

    def kind(self) -> str:
        return self.values.get("kind", "")

    def title(self) -> str:
        """Überschrift der Eigenschaftenseite."""
        label = self.current.label if self.current is not None else KIND_LABELS[self.kind()]
        return label if label.startswith("Lokales Netz") else f"Lokales Netz – {label}"

    # ---------------------------------------------------------------- Anzeigen
    def load(self, kind: str, existing: LocalRefinement | None) -> None:
        """Vorhandenes Netz zeigen oder (``existing=None``) ein neues der Art ``kind`` anlegen."""
        from cfd_studio.ui.refinement_dialog import RefinementDialog

        w = self.window_
        self._defaults = {}
        for k in ("box", "cylinder", "sphere"):    # Vorschlagswerte wie bisher aus dem Fenster
            built = RefinementDialog(k, w.step_model, w.geometry_panel.roles(), w.mesh_panel.settings(),
                                     w.geometry.diameter).build()
            self._defaults[k] = {"point1": built.point1, "point2": built.point2, "radius": built.radius}
        self.current, self._new = existing, existing is None
        if existing is not None:
            self.values = {f: getattr(existing, f) for f in
                           ("kind", "level", "name", "faces", "distance_cells", "point1", "point2", "radius")}
        else:
            self.values = {"kind": kind, "level": 2, "name": "", "faces": (), "distance_cells": 3.0,
                           "point1": (0.0, 0.0, 0.0), "point2": (0.0, 0.0, 0.0), "radius": 0.0,
                           **self._defaults.get(kind, {})}
        self._fill()
        self.problem.setText("")
        if existing is None:
            self._apply()

    def _fill(self) -> None:
        from cfd_studio.ui.refinement_dialog import FACE_KIND_LABELS, ROLE_LABELS

        w, v = self.window_, self.values
        self._loading = True
        try:
            self.name.setText(v["name"])
            self.name.setPlaceholderText(KIND_LABELS[v["kind"]])
            self.kinds[v["kind"]].setChecked(True)
            roles = w.geometry_panel.roles()
            self.faces.clear()
            for f in w.step_model.faces:
                item = QListWidgetItem(f"F{f.tag}  –  {FACE_KIND_LABELS.get(f.kind, f.kind)}, "
                                       f"{f.area * 1e4:.4g} cm², {ROLE_LABELS[roles.get(f.tag, 'wall')]}")
                item.setData(Qt.UserRole, f.tag)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if f.tag in v["faces"] else Qt.Unchecked)
                self.faces.addItem(item)
            self._fill_shape()
            self.level.set_cell(1000.0 * w.mesh_panel.settings().base_cell_size(w.geometry.diameter))
            self.level.setValue(v["level"])
            self.distance.setValue(v["distance_cells"])
        finally:
            self._loading = False
        self._show_kind()

    def _fill_shape(self) -> None:
        loading, self._loading = self._loading, True
        for key, (_label, _box, spins) in self.points.items():
            for spin, value in zip(spins, self.values[key]):
                spin.setValue(1000.0 * value)
        self.radius.setValue(1000.0 * self.values["radius"])
        self._loading = loading

    def _show_kind(self) -> None:
        kind = self.kind()
        faces = kind == "faces"
        self.faces.setVisible(faces)
        self.pick_hint.setVisible(faces)
        self.distance.setVisible(faces)
        self.drag_hint.setVisible(kind == "box")
        titles = {"box": ("Minimum", "Maximum"), "cylinder": ("Achse Anfang", "Achse Ende"),
                  "sphere": ("Mittelpunkt", "")}.get(kind, ("", ""))
        for (label, box, _spins), title in zip(self.points.values(), titles):
            label.setText(title)
            label.setVisible(bool(title))
            box.setVisible(bool(title))
        for w in (self.radius, self.radius_label):
            w.setVisible(kind in ("cylinder", "sphere"))

    # ---------------------------------------------------------------- Eingaben
    def _checked(self) -> tuple:
        return tuple(self.faces.item(i).data(Qt.UserRole) for i in range(self.faces.count())
                     if self.faces.item(i).checkState() == Qt.Checked)

    def _on_point(self, key: str, index: int, value_mm: float) -> None:
        if not self._loading:
            point = list(self.values[key])
            point[index] = value_mm / 1000.0
            self._set(key, tuple(point))

    def _on_kind(self, kind: str) -> None:
        if self._loading:
            return
        self.values["kind"] = kind
        self.values.update(self._defaults.get(kind, {}))
        self.name.setPlaceholderText(KIND_LABELS[kind])
        self._fill_shape()
        self._show_kind()
        self._apply()

    def _set(self, field: str, value) -> None:
        if self._loading or self.values.get(field) == value:
            return
        self.values[field] = value
        self._apply()

    def _apply(self) -> None:
        """Gültige Eingaben sofort übernehmen; sonst sagen, was fehlt."""
        try:
            new = LocalRefinement(**self.values)
        except ValueError as exc:
            self.problem.setText(f"Noch nicht übernommen: {exc}")
            return
        self.problem.setText("")
        meshes = self.window_.mesh_panel.refinements
        index = next((i for i, r in enumerate(meshes) if r is self.current), None)
        if index is None and not self._new:
            return                                     # inzwischen gelöscht
        self.current, self._new = new, False
        self.window_.mesh_panel.put_refinement(new, index)
        if self.active():
            self.window_.sidebar.title.setText(self.title())

    def toggle_face(self, tag: int) -> None:
        for i in range(self.faces.count()):
            item = self.faces.item(i)
            if item.data(Qt.UserRole) == tag:
                item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)

    def active(self) -> bool:
        w = self.window_
        return w.sidebar.is_open() and w.pages.currentWidget().widget() is self

    # ---------------------------------------------------------------- Quader in der Grafik ziehen
    def box(self) -> list | None:
        """Quader zum Ziehen (immer der zuletzt gültige); ``None``, wenn die Seite zu oder das Netz weg ist."""
        r = self.current
        if r is None or r.kind != "box" or not self.active():
            return None
        return [*r.point1, *r.point2] if any(m is r for m in self.window_.mesh_panel.refinements) else None

    def show_box(self, box) -> None:
        """Quader in die Felder schreiben, ohne ihn zu übernehmen (solange die Maus zieht)."""
        self.values.update(point1=tuple(box[:3]), point2=tuple(box[3:]))
        self._fill_shape()

    def take_box(self, box) -> None:
        """In der Grafik losgelassen: übernehmen."""
        self.show_box(box)
        self._apply()

    def _left(self, *_args) -> None:
        """Seite geschlossen oder gewechselt: die Griffe verschwinden aus der Grafik."""
        view = self.window_.view3d
        if view.boxes.grips and view.boxes.bounds() is None and view.mode == "geometry":
            view.render()


def snapshot_single(window):
    """✗ für das Einzelfluid: lokale Netze wie jetzt."""
    before, modified = window.mesh_panel.refinements, window.modified

    def undo() -> None:
        panel = window.mesh_panel
        if panel.refinements == before:
            return
        while len(panel.refinements) > len(before):
            panel.remove_refinement(len(panel.refinements) - 1)
        for i, r in enumerate(before):
            if i >= len(panel.refinements):
                panel.put_refinement(r, None)
            elif panel.refinements[i] != r:
                panel.put_refinement(r, i)
        window._set_modified(modified)

    return undo


def edit_single(window, kind: str, index: int | None, page_index: int) -> None:
    """Eigenschaften eines lokalen Netzes öffnen; ``index=None`` fügt ein neues der Art ``kind`` ein."""
    undo = snapshot_single(window)
    existing = window.mesh_panel.refinements[index] if index is not None else None
    page = window.local_page
    if not page._hooked:
        page._hooked = True
        window.sidebar.closed.connect(page._left)
        window.pages.currentChanged.connect(page._left)
        window.view3d.boxes.connect_page(page.box, page.show_box, page.take_box)
    window.tree.select_page("mesh")
    page.load(kind, existing)
    window.pages.setCurrentIndex(page_index)
    number = next((i for i, r in enumerate(window.mesh_panel.refinements) if r is page.current), None)
    window.sidebar.open_properties(page.title(), icon("refine"), undo)
    window._show_refinements(number)


__all__ = ["LevelSlider", "LocalMeshPage", "MAX_CHT_LEVEL", "RefinementPage", "duplicate", "edit", "edit_single",
           "insert", "overlays", "pick", "snapshot", "snapshot_single"]
