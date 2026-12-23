"""Seiten für Projekt-Assistent und „Allgemeine Einstellungen“ im Aufbau von SolidWorks Flow Simulation.

Links ein Bild zum Thema, in der Mitte die Angaben als Tabelle „Parameter | Wert“, rechts der einklappbare
Navigator mit allen Seiten. Alle Seiten lesen und schreiben denselben Datensatz
(:class:`cfd_studio.core.project_setup.ProjectSetup`).
"""

from __future__ import annotations

import html

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDoubleSpinBox, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QSlider, QStackedWidget, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from cfd_studio.core import project_setup as ps
from cfd_studio.core.project_setup import ProjectSetup
from cfd_studio.meshing.mesh_settings import LEVEL_HINTS
from cfd_studio.ui import icons, theme
from cfd_studio.ui.widgets import CompactDoubleSpinBox, info_label

KEY = Qt.UserRole


# ------------------------------------------------------------------ Bausteine
class ParameterTable(QTreeWidget):
    """Tabelle „Parameter | Wert“ mit einklappbaren Gruppen; die Werte sind normale Eingabefelder."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(2)
        self.setHeaderLabels(["Parameter", "Wert"])
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setFocusPolicy(Qt.NoFocus)
        self.setIndentation(14)
        self.setRootIsDecorated(True)
        self.header().setSectionsMovable(False)
        self.header().setSectionResizeMode(0, QHeaderView.Fixed)
        self.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.header().resizeSection(0, 232)
        self.setStyleSheet(f"QTreeView::item {{ border-bottom: 1px solid {theme.LINE}; min-height: 27px; }}"
                           f"QTreeView::item:hover {{ background: transparent; }}")
        self.rows: dict[str, QTreeWidgetItem] = {}

    def group(self, text: str, key: str = "", parent: QTreeWidgetItem | None = None) -> QTreeWidgetItem:
        item = QTreeWidgetItem([text])
        f = QFont(self.font())
        f.setBold(True)
        item.setFont(0, f)
        (parent.addChild if parent is not None else self.addTopLevelItem)(item)
        item.setExpanded(True)
        if key:
            self.rows[key] = item
        return item

    def row(self, text: str, editor: QWidget, key: str, parent: QTreeWidgetItem | None = None,
            tip: str = "") -> QWidget:
        item = QTreeWidgetItem([text])
        item.setToolTip(0, tip or text)
        (parent.addChild if parent is not None else self.addTopLevelItem)(item)
        if tip:
            editor.setToolTip(tip)
        editor.setAccessibleName(text)
        self.setItemWidget(item, 1, editor)
        self.rows[key] = item
        return editor

    def show_row(self, key: str, on: bool) -> None:
        self.rows[key].setHidden(not on)

    def row_visible(self, key: str) -> bool:
        return not self.rows[key].isHidden()


def double_spin(lo: float, hi: float, value: float, decimals: int, suffix: str, step: float) -> CompactDoubleSpinBox:
    """Zahlenfeld für die Wertspalte: Anzeige ohne überflüssige Nullen."""
    w = CompactDoubleSpinBox()
    w.setRange(lo, hi)
    w.setDecimals(decimals)
    w.setValue(value)
    w.setSuffix(f" {suffix}" if suffix else "")
    w.setSingleStep(step)
    w.setKeyboardTracking(False)
    return w


def _combo(items) -> QComboBox:
    c = QComboBox()
    for key, text in items:
        c.addItem(text, key)
    c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    c.setMinimumContentsLength(12)
    return c


def _name_column(tree: QTreeWidget, second: int) -> None:
    """Erste Spalte füllt die Breite, die zweite bleibt schmal: kein waagerechter Rollbalken."""
    h = tree.header()
    h.setStretchLastSection(False)
    h.setSectionResizeMode(0, QHeaderView.Stretch)
    h.setSectionResizeMode(1, QHeaderView.Fixed)
    h.resizeSection(1, second)


def _select(combo: QComboBox, key) -> None:
    combo.setCurrentIndex(max(0, combo.findData(key)))


class Picture(QWidget):
    """Themenbild links neben der Seite (gezeichnet, passt sich der Höhe an)."""

    TOP = {"config": "#0d2f63", "units": "#143a5e", "analysis": "#0b2b57", "fluids": "#071b52", "solid": "#26303f",
           "wall": "#0f3a72", "initial": "#0c355f", "resolution": "#0a2d66"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.key = "config"
        self.setFixedWidth(150)

    def set_page(self, key: str) -> None:
        self.key = key
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(150, 420)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0.0, QColor(self.TOP.get(self.key, "#0d2f63")))
        g.setColorAt(0.62, QColor("#3f86c9"))
        g.setColorAt(1.0, QColor("#cfe6f7"))
        p.fillRect(self.rect(), g)
        getattr(self, f"_draw_{self.key}", self._draw_config)(p, w, h)
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.drawLine(QPointF(w - 0.5, 0), QPointF(w - 0.5, h))
        p.end()

    @staticmethod
    def _line(p, color: str, width: float, alpha: int = 255) -> None:
        c = QColor(color)
        c.setAlpha(alpha)
        p.setPen(QPen(c, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)

    def _streams(self, p, w, h, y0: float, n: int = 7, bump: float = 26.0) -> None:
        from PySide6.QtGui import QPainterPath

        for i in range(n):
            y = y0 + i * 11
            path = QPainterPath(QPointF(-4, y))
            d = bump * (1 if i < n / 2 else -1) * (1 - abs(i - (n - 1) / 2) / n)
            path.cubicTo(QPointF(w * 0.3, y), QPointF(w * 0.35, y - d), QPointF(w * 0.5, y - d))
            path.cubicTo(QPointF(w * 0.68, y - d), QPointF(w * 0.7, y), QPointF(w + 4, y))
            self._line(p, "#ffffff", 1.6, 90 + 20 * i)
            p.drawPath(path)

    def _draw_config(self, p, w, h) -> None:
        self._streams(p, w, h, h * 0.62)
        self._line(p, "#ffffff", 3)
        for i, dx in enumerate((0, 14, 28)):               # gestapelte Blätter: Projekt mit Simulationen
            r = QRectF(30 + dx, h * 0.18 + dx, 58, 74)
            p.setBrush(QColor(255, 255, 255, 60 + 60 * i))
            p.drawRect(r)

    def _draw_units(self, p, w, h) -> None:
        y = h * 0.42
        self._line(p, "#ffffff", 2.4)
        p.setBrush(QColor(255, 255, 255, 50))
        p.drawRect(QRectF(16, y, w - 32, 46))
        for i in range(13):
            x = 24 + i * (w - 48) / 12
            p.drawLine(QPointF(x, y), QPointF(x, y + (24 if i % 4 == 0 else 13)))
        f = QFont(self.font())
        f.setPixelSize(20)
        f.setBold(True)
        p.setFont(f)
        for i, t in enumerate(("Pa", "°C", "kg/s", "W")):
            p.setPen(QColor(255, 255, 255, 225 - 30 * i))
            p.drawText(QRectF(20 + 26 * (i % 2), h * 0.10 + i * 28, w - 40, 26), Qt.AlignLeft, t)

    def _draw_analysis(self, p, w, h) -> None:
        y = h * 0.42
        self._streams(p, w, h, y - 33, 7, 0.0)
        self._line(p, "#ffffff", 5)
        p.drawLine(QPointF(0, y - 46), QPointF(w, y - 46))
        p.drawLine(QPointF(0, y + 46), QPointF(w, y + 46))
        p.setBrush(QColor("#ffffff"))
        p.drawPolygon(QPolygonF([QPointF(w - 40, y - 12), QPointF(w - 16, y), QPointF(w - 40, y + 12)]))

    def _draw_fluids(self, p, w, h) -> None:
        from PySide6.QtGui import QPainterPath, QRadialGradient

        p.setPen(Qt.NoPen)
        for x, y, r in ((52, h * 0.70, 26), (104, h * 0.78, 18), (92, h * 0.55, 12), (40, h * 0.88, 13),
                        (122, h * 0.92, 10)):
            g = QRadialGradient(x - r * 0.35, y - r * 0.4, r * 1.6)
            g.setColorAt(0, QColor(255, 255, 255, 235))
            g.setColorAt(0.5, QColor(150, 205, 245, 170))
            g.setColorAt(1, QColor(20, 60, 130, 150))
            p.setBrush(g)
            p.drawEllipse(QPointF(x, y), r, r * 0.82)
        x, y = w * 0.55, h * 0.24                          # fallender Tropfen
        path = QPainterPath(QPointF(x, y - 44))
        path.cubicTo(QPointF(x + 12, y - 16), QPointF(x + 26, y), QPointF(x + 22, y + 16))
        path.cubicTo(QPointF(x + 16, y + 34), QPointF(x - 16, y + 34), QPointF(x - 22, y + 16))
        path.cubicTo(QPointF(x - 26, y), QPointF(x - 12, y - 16), QPointF(x, y - 44))
        p.setBrush(QColor(255, 255, 255, 190))
        p.drawPath(path)

    def _draw_solid(self, p, w, h) -> None:
        x, y, a = w / 2, h * 0.36, 44.0
        dx, dy = a * 0.87, a * 0.5
        self._line(p, "#ffffff", 2.4)
        for poly, al in (([(0, -a), (dx, -dy), (0, 0), (-dx, -dy)], 190),
                         ([(-dx, -dy), (0, 0), (0, a), (-dx, dy)], 110),
                         ([(dx, -dy), (0, 0), (0, a), (dx, dy)], 60)):
            p.setBrush(QColor(255, 255, 255, al))
            p.drawPolygon(QPolygonF([QPointF(x + u, y + v) for u, v in poly]))

    def _draw_wall(self, p, w, h) -> None:
        p.setPen(Qt.NoPen)                                  # wie in Flow: Wand mit Doppelpfeil
        for i in range(9):
            p.setBrush(QColor(12, 40, 96, 60 + 18 * i))
            p.drawRect(QRectF(0, h * 0.62 + i * h * 0.043, w, h * 0.043 + 1))
        x, y0, y1 = w / 2, h * 0.24, h * 0.60
        p.setBrush(QColor("#ffffff"))
        p.drawPolygon(QPolygonF([QPointF(x, y0), QPointF(x + 24, y0 + 28), QPointF(x + 10, y0 + 28),
                                 QPointF(x + 10, y1 - 28), QPointF(x + 24, y1 - 28), QPointF(x, y1),
                                 QPointF(x - 24, y1 - 28), QPointF(x - 10, y1 - 28), QPointF(x - 10, y0 + 28),
                                 QPointF(x - 24, y0 + 28)]))

    def _draw_initial(self, p, w, h) -> None:
        x, y0, y1 = w * 0.62, h * 0.10, h * 0.62
        self._line(p, "#ffffff", 3)
        p.setBrush(QColor(255, 255, 255, 60))
        p.drawRoundedRect(QRectF(x - 9, y0, 18, y1 - y0), 9, 9)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QPointF(x, y1 + 8), 19, 19)
        p.drawRect(QRectF(x - 2, y0 + (y1 - y0) * 0.42, 4, (y1 - y0) * 0.58))
        self._line(p, "#ffffff", 2)
        for i in range(11):
            y = y0 + 14 + i * (y1 - y0 - 30) / 10
            p.drawLine(QPointF(x - (36 if i % 5 == 0 else 26), y), QPointF(x - 16, y))

    def _draw_resolution(self, p, w, h) -> None:
        x0, y0, s = 20.0, h * 0.20, w - 40.0
        self._line(p, "#ffffff", 1.6, 220)

        def cell(x, y, a, depth):
            p.drawRect(QRectF(x, y, a, a))
            if depth and x < x0 + s * 0.62 and y > y0 + s * 0.30:
                b = a / 2
                for i in range(2):
                    for j in range(2):
                        cell(x + i * b, y + j * b, b, depth - 1)
        for i in range(2):
            for j in range(2):
                cell(x0 + i * s / 2, y0 + j * s / 2, s / 2, 3)
        self._streams(p, w, h, h * 0.70, 5, 14)


# ---------------------------------------------------------------------- Seiten
class SetupPage(QWidget):
    """Eine Seite: ``load`` füllt die Felder aus dem Datensatz, ``store`` schreibt sie zurück."""

    key = ""
    title = ""
    icon = "options"
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(8)
        self._loading = False

    def _emit(self, *_a) -> None:
        if not self._loading:
            self.changed.emit()

    def load(self, s: ProjectSetup) -> None:
        self._loading = True
        try:
            self._load(s)
        finally:
            self._loading = False

    def _load(self, s: ProjectSetup) -> None: ...

    def store(self, s: ProjectSetup) -> None: ...

    def note(self, text: str) -> QLabel:
        lbl = info_label(text)
        self.lay.addWidget(lbl)
        return lbl


class AnalysisPage(SetupPage):
    key, title, icon = "analysis", "Analysetyp", "physics"

    def __init__(self, parent=None, lock_kind: bool = False):
        super().__init__(parent)
        from cfd_studio.solver.cht_case import GRAVITY_CHOICES, RADIATION_MODELS

        self.lock_kind = lock_kind          # vorhandenes Projekt: Betriebsart steht fest
        self.lock_reason = ""
        self.forced = ""                    # Grund, warum Wärmeleitung nicht abwählbar ist
        self.table = ParameterTable()
        self.lay.addWidget(self.table, 1)
        t = self.table
        kind = t.group("Analysetyp")
        self.kind = _combo([("internal", "Intern"), ("external", "Extern")])
        t.row("Art der Strömung", self.kind, "kind", kind,
              "Intern: Strömung in Rohren, Kanälen, Gehäusen. Extern: Luft strömt um die Bauteile (ohne "
              "Wärmeübertragung); der Berechnungsraum wird als Quader um sie angelegt.")
        self.direction = _combo([(f"{a}{s}", f"in {s}{a.upper()}-Richtung") for a in "xyz" for s in "+-"])
        t.row("Anströmrichtung", self.direction, "direction", kind)
        self.velocity = QDoubleSpinBox()
        self.velocity.setRange(0.1, 300.0)
        self.velocity.setSuffix(" m/s")
        self.velocity.setValue(10.0)
        t.row("Anströmgeschwindigkeit", self.velocity, "velocity", kind, "Luft, 20 °C, 1,013 bar")
        phys = t.group("Physikalische Eigenschaften")
        self.conduction = QCheckBox("Bauteile mitrechnen")
        t.row("Wärmeleitung in Festkörpern", self.conduction, "conduction", phys,
              "Ein: Baugruppe mit mehreren Fluiden und Werkstoffen, Wärme fließt durch die Bauteile. "
              "Aus: ein Fluid, die Wand bekommt eine Bedingung.")
        self.radiation = _combo(RADIATION_MODELS.items())
        t.row("Strahlung", self.radiation, "radiation", phys, "Wärmestrahlung im Gas, nur mit OpenFOAM")
        self.gravity = _combo(GRAVITY_CHOICES.items())
        t.row("Schwerkraft", self.gravity, "gravity", phys, "Auftrieb durch Dichteunterschiede, nur mit OpenFOAM")
        self.transient = QCheckBox("nicht verfügbar")
        self.transient.setEnabled(False)
        t.row("Zeitabhängig", self.transient, "transient", phys,
              "Gerechnet wird der stationäre Zustand. Aufheizen oder Abkühlen eines fertigen Laufs: "
              "Rechtsklick auf den Lauf → instationär.")
        self.rotation = QCheckBox("nicht verfügbar")
        self.rotation.setEnabled(False)
        t.row("Rotation", self.rotation, "rotation", phys, "Drehende Bauteile kann der Rechenkern nicht.")
        self.hint = self.note("")
        self.kind.currentIndexChanged.connect(self._toggled)
        self.direction.currentIndexChanged.connect(self._emit)
        self.velocity.valueChanged.connect(self._emit)
        self.conduction.toggled.connect(self._toggled)
        self.radiation.currentIndexChanged.connect(self._emit)
        self.gravity.currentIndexChanged.connect(self._emit)
        self._toggled()

    @property
    def external(self) -> bool:
        return self.kind.currentData() == "external"

    def _toggled(self, *_a) -> None:
        external = self.external
        self.table.show_row("direction", external)
        self.table.show_row("velocity", external)
        self.kind.setEnabled(not self.lock_kind)
        if external and self.conduction.isChecked():
            self.conduction.blockSignals(True)
            self.conduction.setChecked(False)
            self.conduction.blockSignals(False)
        on = self.conduction.isChecked()
        self.conduction.setEnabled(not self.lock_kind and not self.forced and not external)
        for key, w in (("radiation", self.radiation), ("gravity", self.gravity)):
            w.setEnabled(on)
            self.table.rows[key].setDisabled(not on)
        self.conduction.setToolTip(self.lock_reason or self.forced or self.table.rows["conduction"].toolTip(0))
        self.hint.setText("Extern: Die Bauteile sind Hindernisse in einem Luftstrom. Ausgewiesen werden "
                          "Widerstands- und Auftriebskraft." if external else self.lock_reason or self.forced or (
            "Mit Wärmeleitung: Hohlräume werden zu Fluidräumen, Bauteile zu Festkörpern mit Werkstoff." if on else
            "Ohne Wärmeleitung wird ein Fluid gerechnet. Strahlung und Schwerkraft gibt es nur mit Wärmeleitung "
            "in Festkörpern."))
        self._emit()

    def force_conduction(self, reason: str) -> None:
        """Modell verlangt die Baugruppen-Berechnung (z. B. Deckel): Haken gesetzt und gesperrt."""
        self.forced = reason
        if reason:
            self.conduction.setChecked(True)
        self._toggled()

    def _load(self, s: ProjectSetup) -> None:
        _select(self.kind, "external" if s.external else "internal")
        _select(self.direction, s.flow_direction)
        self.velocity.setValue(s.flow_velocity)
        self.conduction.setChecked(not s.external and (s.heat_conduction or bool(self.forced)))
        _select(self.radiation, s.radiation)
        _select(self.gravity, s.gravity)
        self._toggled()

    def store(self, s: ProjectSetup) -> None:
        on = self.conduction.isChecked()
        s.external = self.external
        s.flow_direction = self.direction.currentData()
        s.flow_velocity = self.velocity.value()
        s.heat_conduction = on
        s.radiation = self.radiation.currentData() if on else "off"
        s.gravity = self.gravity.currentData() if on else ""


class FluidsPage(SetupPage):
    key, title, icon = "fluids", "Fluide", "regions"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.conduction = False
        top = QHBoxLayout()
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Fluide", "Quelle"])
        _name_column(self.tree, 92)
        self.tree.itemDoubleClicked.connect(lambda item, _c: self.add(item.data(0, KEY)))
        self.tree.currentItemChanged.connect(lambda *_: self._buttons())
        top.addWidget(self.tree, 1)
        side = QVBoxLayout()
        self.new_button = QPushButton("Neu …")
        self.new_button.setToolTip("Eigenes Fluid in der Werkstoff- und Fluiddatenbank anlegen")
        self.new_button.clicked.connect(self._new_fluid)
        self.add_button = QPushButton("Hinzufügen")
        self.add_button.clicked.connect(lambda: self.add(self._tree_key()))
        self.remove_button = QPushButton("Entfernen")
        self.remove_button.clicked.connect(self._remove)
        side.addWidget(self.new_button)
        side.addStretch()
        side.addWidget(self.add_button)
        side.addWidget(self.remove_button)
        self.project = QTreeWidget()
        self.project.setHeaderLabels(["Projektfluide", "Standardfluid"])
        _name_column(self.project, 120)
        self.project.setRootIsDecorated(False)
        self.project.setMaximumHeight(110)
        self.project.itemChanged.connect(self._default_toggled)
        self.project.currentItemChanged.connect(lambda *_: self._buttons())
        self.lay.addLayout(top, 3)
        top.addLayout(side)
        self.lay.addWidget(self.project, 1)
        self.table = ParameterTable()
        self.table.setHeaderLabels(["Strömungseigenschaft", "Wert"])
        self.flow_type = _combo(ps.FLOW_TYPES.items())
        self.table.row("Strömungsart", self.flow_type, "flow_type",
                       tip="Automatisch: laminar oder turbulent nach der Reynolds-Zahl")
        self.condensation = QCheckBox("an Wänden unter dem Taupunkt")
        self.table.row("Kondensation", self.condensation, "condensation",
                       tip="Nur mit Verbrennungsabgas; rechnet Kondensatmenge und Kondensationswärme")
        self.air_ratio = double_spin(1.0, 10.0, 1.2, 2, "", 0.1)
        self.table.row("Luftzahl λ des Abgases", self.air_ratio, "air_ratio",
                       tip="1 = stöchiometrisch; bestimmt Zusammensetzung und Taupunkt")
        self.lay.addWidget(self.table)
        self.flow_type.currentIndexChanged.connect(self._emit)
        self.condensation.toggled.connect(self._emit)
        self.air_ratio.valueChanged.connect(self._emit)
        self.fluids: list[str] = []
        self.default = ""

    # ---- Baum
    def fill_tree(self) -> None:
        from cfd_studio.core.material_db import USER_PREFIX

        open_groups = {self.tree.topLevelItem(i).text(0) for i in range(self.tree.topLevelItemCount())
                       if self.tree.topLevelItem(i).isExpanded()}
        self.tree.clear()
        for name, entries in ps.fluid_tree(self.conduction):
            g = QTreeWidgetItem([name])
            f = QFont(self.font())
            f.setBold(True)
            g.setFont(0, f)
            self.tree.addTopLevelItem(g)
            for key, text in entries:
                it = QTreeWidgetItem([text, "eigene" if key[len(ps.DB):].startswith(USER_PREFIX) else "vordefiniert"])
                it.setData(0, KEY, key)
                it.setToolTip(0, text)
                g.addChild(it)
            g.setExpanded(name in open_groups)

    def _tree_key(self) -> str | None:
        it = self.tree.currentItem()
        return it.data(0, KEY) if it is not None else None

    def _buttons(self) -> None:
        key = self._tree_key()
        self.add_button.setEnabled(bool(key) and key not in self.fluids)
        self.remove_button.setEnabled(self.project.currentItem() is not None)

    def add(self, key: str | None) -> None:
        if not key or key in self.fluids:
            return
        self.fluids.append(key)
        self.default = self.default if self.default in self.fluids else key
        self._fill_project()
        self._emit()

    def remove(self, key: str) -> None:
        if key not in self.fluids:
            return
        self.fluids.remove(key)
        if self.default == key:
            self.default = self.fluids[0] if self.fluids else ""
        self._fill_project()
        self._emit()

    def _remove(self) -> None:
        it = self.project.currentItem()
        if it is not None:
            self.remove(it.data(0, KEY))

    def _fill_project(self) -> None:
        self.project.blockSignals(True)
        self.project.clear()
        for key in self.fluids:
            kind = "Gas" if ps.is_gas(key) else "Flüssigkeit"
            it = QTreeWidgetItem([f"{ps.fluid_name(key)} ({kind})", ""])
            it.setData(0, KEY, key)
            it.setCheckState(1, Qt.Checked if key == self.default else Qt.Unchecked)
            it.setToolTip(1, "Standardfluid für alle Strömungsräume gleicher Art" if self.conduction else
                          "Gerechnet wird das Standardfluid")
            self.project.addTopLevelItem(it)
        self.project.blockSignals(False)
        fuel = any(k.startswith(ps.FUEL) for k in self.fluids)
        self.table.show_row("condensation", self.conduction)
        self.table.show_row("air_ratio", self.conduction and fuel)
        self.table.setFixedHeight(32 + 29 * sum(self.table.row_visible(k) for k in self.table.rows))
        self.condensation.setEnabled(fuel)
        if not fuel:
            self.condensation.setChecked(False)
        self._buttons()

    def _default_toggled(self, item, column: int) -> None:
        if column == 1:                       # genau ein Standardfluid: Haken wirkt wie eine Auswahl
            self.default = item.data(0, KEY)
            self._fill_project()
            self._emit()

    def _new_fluid(self) -> None:
        from cfd_studio.ui.material_db_dialog import MaterialDbDialog

        dlg = MaterialDbDialog(self)
        if hasattr(dlg, "tabs"):
            dlg.tabs.setCurrentIndex(1)
        dlg.exec()
        self.fill_tree()

    def _load(self, s: ProjectSetup) -> None:
        if s.heat_conduction != self.conduction or not self.tree.topLevelItemCount():
            self.conduction = s.heat_conduction
            self.fill_tree()
        self.fluids, self.default = list(s.fluids), s.default_fluid
        _select(self.flow_type, s.flow_type)
        self.condensation.setChecked(s.condensation)
        self.air_ratio.setValue(s.air_ratio)
        self._fill_project()

    def store(self, s: ProjectSetup) -> None:
        s.fluids, s.default_fluid = list(self.fluids), self.default
        s.flow_type = self.flow_type.currentData()
        s.condensation = self.condensation.isChecked() and self.conduction
        s.air_ratio = self.air_ratio.value()


class SolidPage(SetupPage):
    key, title, icon = "solid", "Standard-Werkstoff", "material"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Festkörper", "λ [W/(m·K)]"])
        _name_column(self.tree, 110)
        self.lay.addWidget(self.tree, 1)
        self.current = QLabel()
        self.lay.addWidget(self.current)
        self.by_name = QCheckBox("Teile mit „Alu“ oder „Profil“ im Namen als Aluminium übernehmen")
        self.lay.addWidget(self.by_name)
        self.note("Der Standard-Werkstoff gilt für alle Bauteile. Einzelne Teile im Analysebaum unter "
                  "„Festkörpermaterialien“ ändern.")
        self.tree.currentItemChanged.connect(self._chosen)
        self.by_name.toggled.connect(self._emit)
        self.solid = ""

    def _fill(self) -> None:
        from cfd_studio.core.material_db import USER_PREFIX
        from cfd_studio.solver.cht_case import SOLID_MATERIALS

        self.tree.clear()
        groups: dict[str, QTreeWidgetItem] = {}
        for key, (name, lam, *_r) in SOLID_MATERIALS.items():
            g = ("Eigene" if key.startswith(USER_PREFIX) else "Dichtungen und Dämmung"
                 if key.startswith(("gasket", "ceramic")) else "Metalle und Kunststoffe")
            if g not in groups:
                groups[g] = QTreeWidgetItem([g])
                f = QFont(self.font())
                f.setBold(True)
                groups[g].setFont(0, f)
                self.tree.addTopLevelItem(groups[g])
                groups[g].setExpanded(g != "Dichtungen und Dämmung")
            it = QTreeWidgetItem([name, f"{lam:g}".replace(".", ",")])
            it.setData(0, KEY, key)
            groups[g].addChild(it)

    def _chosen(self, item, _old=None) -> None:
        key = item.data(0, KEY) if item is not None else None
        if key and not self._loading:
            self.solid = key
            self._show()
            self._emit()

    def _show(self) -> None:
        from cfd_studio.solver.cht_case import material_label

        self.current.setText(f"Standard-Werkstoff: <b>{html.escape(material_label(self.solid))}</b>" if self.solid
                             else "Standard-Werkstoff: noch nicht gewählt")

    def _load(self, s: ProjectSetup) -> None:
        self._fill()
        self.solid = s.solid
        self.by_name.setChecked(s.aluminium_by_name)
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            for j in range(g.childCount()):
                if g.child(j).data(0, KEY) == s.solid:
                    self.tree.setCurrentItem(g.child(j))
        self._show()

    def store(self, s: ProjectSetup) -> None:
        s.solid = self.solid
        s.aluminium_by_name = self.by_name.isChecked()


class WallPage(SetupPage):
    key, title, icon = "wall", "Wandbedingungen", "wall"

    def __init__(self, parent=None):
        super().__init__(parent)
        from cfd_studio.ui.physics_panel import ROUGHNESS_PRESETS

        self.conduction = False
        self.table = ParameterTable()
        self.lay.addWidget(self.table, 1)
        t = self.table
        self.kind = _combo(ps.WALL_TYPES.items())
        self.kind_item = t.row("Thermische Standard-Wandbedingung", self.kind, "kind")
        g = t.rows["kind"]
        g.setExpanded(True)
        self.htc = double_spin(0.01, 1e6, 10.0, 2, "W/(m²·K)", 1.0)
        t.row("Wärmeübergangskoeffizient", self.htc, "htc", g, "Ruhende Luft ≈ 5–10, gedämmt ≈ 0,5–2")
        self.ambient = double_spin(-100.0, 1500.0, 20.0, 1, "°C", 1.0)
        t.row("Umgebungstemperatur", self.ambient, "ambient", g)
        self.flux = double_spin(-1e7, 1e7, 1000.0, 1, "W/m²", 100.0)
        t.row("Wärmestromdichte", self.flux, "flux", g, "Positiv = Heizen, negativ = Kühlen")
        self.temp = double_spin(-100.0, 1500.0, 60.0, 1, "°C", 1.0)
        t.row("Wandtemperatur", self.temp, "temp", g)
        g.setExpanded(True)
        self.rough = QComboBox()
        self.rough.setEditable(True)
        for label, mm in ROUGHNESS_PRESETS:
            self.rough.addItem(label, mm)
        t.row("Rauheit k_s", self.rough, "rough", tip="Äquivalente Sandrauheit in mm, Auswahl oder eigener Wert")
        self.hint = self.note("")
        self.kind.currentIndexChanged.connect(self._kind)
        for w in (self.htc, self.ambient, self.flux, self.temp):
            w.valueChanged.connect(self._emit)
        self.rough.editTextChanged.connect(self._emit)
        self._kind()

    def _kind(self, *_a) -> None:
        k = self.kind.currentData()
        for key, on in (("htc", k == "convection"), ("ambient", k == "convection"), ("flux", k == "heat_flux"),
                        ("temp", k == "temperature")):
            self.table.show_row(key, on)
        self._emit()

    def roughness(self) -> float:
        i, text = self.rough.currentIndex(), self.rough.currentText().strip()
        if i >= 0 and text == self.rough.itemText(i):
            return float(self.rough.itemData(i))
        try:
            return max(0.0, float(text.split()[0].replace(",", ".")))
        except (ValueError, IndexError):
            return 0.0

    def _load(self, s: ProjectSetup) -> None:
        self.conduction = s.heat_conduction
        self.table.rows["kind"].setText(0, "Standardbedingung der Außenwand" if s.heat_conduction else
                                        "Thermische Standard-Wandbedingung")
        _select(self.kind, s.wall_kind)
        self.htc.setValue(s.wall_htc)
        self.ambient.setValue(s.wall_ambient)
        self.flux.setValue(s.wall_heat_flux)
        self.temp.setValue(s.wall_temperature)
        i = next((i for i in range(self.rough.count()) if abs(self.rough.itemData(i) - s.roughness_mm) < 1e-12), -1)
        if i >= 0:
            self.rough.setCurrentIndex(i)
        else:
            self.rough.setEditText(f"{s.roughness_mm:g}".replace(".", ","))
        self.table.show_row("rough", not s.heat_conduction)
        self.hint.setText(
            "Gilt für alle Außenflächen der Bauteile. Abweichungen je Fläche im Analysebaum unter "
            "„Randbedingungen“. Eine Wandrauheit kennt die Baugruppen-Berechnung nicht." if s.heat_conduction else
            "Gilt für alle Wände, die das Fluid berührt. Bei adiabater Wand wird kein Temperaturfeld gerechnet.")
        self._kind()

    def store(self, s: ProjectSetup) -> None:
        s.wall_kind = self.kind.currentData()
        s.wall_htc, s.wall_ambient = self.htc.value(), self.ambient.value()
        s.wall_heat_flux, s.wall_temperature = self.flux.value(), self.temp.value()
        s.roughness_mm = 0.0 if self.conduction else self.roughness()


class InitialPage(SetupPage):
    key, title, icon = "initial", "Anfangsbedingungen", "inputs"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.table = ParameterTable()
        self.lay.addWidget(self.table, 1)
        t = self.table
        g = t.group("Thermodynamische Parameter")
        self.p_gas = double_spin(0.05, 200.0, 1.01325, 5, "bar abs.", 0.1)
        t.row("Druck Gas", self.p_gas, "p_gas", g, "Absolutdruck; Vorbelegung für den Auslass")
        self.t_gas = double_spin(-100.0, 1500.0, 20.0, 1, "°C", 5.0)
        t.row("Temperatur Gas", self.t_gas, "t_gas", g, "Vorbelegung für den Einlass, bestimmt die Stoffwerte")
        self.p_liq = double_spin(0.05, 200.0, 3.0, 5, "bar abs.", 0.1)
        t.row("Druck Flüssigkeit", self.p_liq, "p_liq", g, "Absolutdruck; bestimmt die Siedetemperatur")
        self.t_liq = double_spin(-100.0, 400.0, 20.0, 1, "°C", 5.0)
        t.row("Temperatur Flüssigkeit", self.t_liq, "t_liq", g, "Vorbelegung für den Einlass")
        self.start = t.group("Startwerte der Rechnung", "start")
        self.own = QCheckBox("eigene Starttemperaturen")
        t.row("Startwerte", self.own, "own", self.start,
              "Aus: Die Rechnung startet mit einem schnellen Vorlauf oder dem letzten Lauf (empfohlen).")
        self.t_fluid = double_spin(-100.0, 1500.0, 20.0, 1, "°C", 5.0)
        t.row("Starttemperatur Fluide", self.t_fluid, "t_fluid", self.start)
        self.t_solid = double_spin(-100.0, 1500.0, 20.0, 1, "°C", 5.0)
        t.row("Starttemperatur Festkörper", self.t_solid, "t_solid", self.start)
        self.hint = self.note("")
        self.touched: set[str] = set()        # von Hand geänderte Temperaturen behalten ihren Wert
        for key, w in (("t_gas", self.t_gas), ("t_liquid", self.t_liq)):
            w.valueChanged.connect(lambda _v, k=key: self._user(k))
        for w in (self.p_gas, self.p_liq, self.t_fluid, self.t_solid):
            w.valueChanged.connect(self._emit)
        self.own.toggled.connect(self._own)
        self._own()

    def _user(self, key: str) -> None:
        if not self._loading:
            self.touched.add(key)
        self._emit()

    def _own(self, *_a) -> None:
        for key in ("t_fluid", "t_solid"):
            self.table.show_row(key, self.own.isChecked())
        self._emit()

    def _load(self, s: ProjectSetup) -> None:
        shown = s.fluids if s.heat_conduction else [s.default_fluid]
        gas = next((k for k in shown if ps.is_gas(k)), None)
        liq = next((k for k in shown if k and not ps.is_gas(k)), None)
        self.p_gas.setValue(s.pressure_gas)
        self.p_liq.setValue(s.pressure_liquid)
        self.t_gas.setValue(s.t_gas)
        self.t_liq.setValue(s.t_liquid)
        self.own.setChecked(s.own_start)
        self.t_fluid.setValue(s.t_start_fluid)
        self.t_solid.setValue(s.t_start_solid)
        for key, on in (("p_gas", gas), ("t_gas", gas), ("p_liq", liq and s.heat_conduction), ("t_liq", liq)):
            self.table.show_row(key, bool(on))
        self.table.rows["start"].setHidden(not s.heat_conduction)
        self.hint.setText(
            "Druck und Temperatur belegen Ein- und Auslässe vor, die noch nicht festgelegt sind. Startwerte ändern "
            "nur den Weg zur stationären Lösung, nicht das Ergebnis; sie wirken beim OpenFOAM-Löser."
            if s.heat_conduction else
            "Bei dieser Temperatur (Gas: auch bei diesem Druck) werden die Stoffwerte des Fluids bestimmt.")
        self._own()

    def store(self, s: ProjectSetup) -> None:
        s.pressure_gas, s.pressure_liquid = self.p_gas.value(), self.p_liq.value()
        s.t_gas, s.t_liquid = self.t_gas.value(), self.t_liq.value()
        s.own_start = self.own.isChecked() and s.heat_conduction
        s.t_start_fluid, s.t_start_solid = self.t_fluid.value(), self.t_solid.value()


class LevelScale(QWidget):
    """Regler 1 … 7 wie „Result resolution“ in Flow: Zahlen über dem Balken, links rot, rechts grün."""

    valueChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        nums = QHBoxLayout()
        nums.setContentsMargins(0, 0, 0, 0)
        self.labels = []
        for i in range(1, 8):
            lbl = QLabel(str(i))
            lbl.setAlignment(Qt.AlignLeft if i == 1 else Qt.AlignRight if i == 7 else Qt.AlignHCenter)
            nums.addWidget(lbl, 1 if i in (1, 7) else 2)
            self.labels.append(lbl)
        lay.addLayout(nums)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(1, 7)
        self.slider.setPageStep(1)
        self.slider.setAccessibleName("Ergebnisauflösung")
        self.slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 9px; border: 1px solid #7d8791; border-radius: 2px; "
            "background: #35b04a; }"
            "QSlider::sub-page:horizontal { background: #d23b2f; border: 1px solid #7d8791; border-radius: 2px; }"
            f"QSlider::handle:horizontal {{ background: #ffffff; border: 1px solid {theme.TEXT_2}; width: 9px; "
            "height: 20px; margin: -7px 0; border-radius: 2px; }"
            f"QSlider::handle:horizontal:focus {{ border: 2px solid {theme.FOCUS}; }}")
        self.slider.setMinimumHeight(28)
        lay.addWidget(self.slider)
        self.slider.valueChanged.connect(self._moved)
        self._moved(1)

    def _moved(self, v: int) -> None:
        for i, lbl in enumerate(self.labels, 1):
            lbl.setStyleSheet(f"font-weight: bold; color: {theme.TEXT};" if i == v else f"color: {theme.TEXT_2};")
        self.valueChanged.emit(v)

    def value(self) -> int:
        return self.slider.value()

    def setValue(self, v: int) -> None:
        self.slider.setValue(int(v))


class ResolutionPage(SetupPage):
    key, title, icon = "resolution", "Ergebnis- und Geometrieauflösung", "mesh"

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QGroupBox

        box = QGroupBox("Ergebnisauflösung")
        bl = QVBoxLayout(box)
        self.level = LevelScale()
        bl.addWidget(self.level)
        self.level_text = QLabel()
        bl.addWidget(self.level_text)
        self.lay.addWidget(box)
        gap = QGroupBox("Kleinste Spaltweite")
        gl = QVBoxLayout(gap)
        self.manual = QCheckBox("Kleinste Spaltweite von Hand vorgeben")
        gl.addWidget(self.manual)
        self.gap = double_spin(0.01, 1000.0, 2.0, 2, "mm", 0.5)
        self.gap.setMaximumWidth(200)
        gl.addWidget(self.gap)
        gl.addWidget(info_label(f"Engster Durchgang im Modell. Dort entstehen mindestens {ps.GAP_CELLS} Zellen über "
                                "den Spalt, soweit es die feinste Netzstufe zulässt."))
        self.lay.addWidget(gap)
        self.cells = self.note("")
        self.lay.addStretch(1)
        self.conduction = False
        self.level.valueChanged.connect(self._shown)
        self.manual.toggled.connect(self._shown)
        self.gap.valueChanged.connect(self._shown)

    def _shown(self, *_a) -> None:
        lv = self.level.value()
        self.gap.setEnabled(self.manual.isChecked())
        self.level_text.setText(f"Stufe {lv}: {LEVEL_HINTS[lv]}")
        what = ("Grundnetz: " + str(ps.CELLS_ACROSS[lv]) + " Zellen über die mittlere Modellabmessung, an den Flächen "
                "feiner. " if self.conduction else "")
        self.cells.setText(what + "Je Stufe mehr Zellen: genauer, aber länger. Die geschätzte Zellzahl steht nach dem "
                           "Import unter „Netz“. Belastbar wird ein Wert erst mit der Netzstudie (F7).")
        self._emit()

    def _load(self, s: ProjectSetup) -> None:
        self.conduction = s.heat_conduction
        self.level.setValue(s.level)
        self.manual.setChecked(s.min_gap_mm > 0)
        if s.min_gap_mm > 0:
            self.gap.setValue(s.min_gap_mm)
        self._shown()

    def store(self, s: ProjectSetup) -> None:
        s.level = self.level.value()
        s.min_gap_mm = self.gap.value() if self.manual.isChecked() else 0.0


# ---------------------------------------------------------------------- Fenster
class SetupDialog(QDialog):
    """Gemeinsamer Rahmen: Bild | Seite | Navigator, darunter die Knöpfe der Unterklasse."""

    help_topic = "projekt"

    def __init__(self, pages: list[SetupPage], setup: ProjectSetup, parent=None):
        super().__init__(parent)
        self.setup = setup
        self.pages = pages
        self.base_title = ""
        self.resize(920, 560)
        self.setMinimumSize(700, 470)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        body = QHBoxLayout()
        body.setSpacing(0)
        self.picture = Picture()
        body.addWidget(self.picture)
        self.stack = QStackedWidget()
        for p in pages:
            p.layout().setContentsMargins(12, 12, 12, 8)
            self.stack.addWidget(p)
        body.addWidget(self.stack, 1)
        self.nav_toggle = QToolButton()
        self.nav_toggle.setArrowType(Qt.RightArrow)
        self.nav_toggle.setToolTip("Navigator ein- oder ausblenden")
        self.nav_toggle.setAccessibleName("Navigator ein- oder ausblenden")
        self.nav_toggle.setFixedWidth(16)
        self.nav_toggle.setSizePolicy(self.nav_toggle.sizePolicy().horizontalPolicy(),
                                      self.stack.sizePolicy().verticalPolicy())
        self.nav_toggle.setStyleSheet(f"QToolButton {{ border: 0; border-left: 1px solid {theme.LINE}; "
                                      f"border-radius: 0; background: {theme.BG_2}; }}")
        self.nav_toggle.clicked.connect(lambda: self.show_navigator(not self.navigator.isVisibleTo(self)))
        body.addWidget(self.nav_toggle)
        self.navigator = QWidget()
        nl = QVBoxLayout(self.navigator)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.setSpacing(0)
        head = QLabel("Navigator")
        head.setStyleSheet(f"background: {theme.BG_2}; padding: 6px 8px; font-weight: bold;")
        nl.addWidget(head)
        self.nav = QListWidget()
        self.nav.setStyleSheet("QListWidget { border: 0; } QListWidget::item { min-height: 28px; padding-left: 4px; }")
        self.nav.setIconSize(QSize(18, 18))
        for p in pages:
            it = QListWidgetItem(icons.icon(p.icon), p.title)
            it.setData(KEY, p.key)
            self.nav.addItem(it)
        self.nav.currentRowChanged.connect(self._nav_row)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        bold = QFont(self.font())
        bold.setBold(True)
        self.navigator.setFixedWidth(max(QFontMetrics(bold).horizontalAdvance(p.title) for p in pages) + 52)
        nl.addWidget(self.nav, 1)
        body.addWidget(self.navigator)
        outer.addLayout(body, 1)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setStyleSheet(f"color: {theme.ERROR}; padding: 6px 12px; border-top: 1px solid {theme.LINE};")
        self.message.hide()
        outer.addWidget(self.message)
        self.buttons = QHBoxLayout()
        self.buttons.setContentsMargins(12, 10, 12, 12)
        line = QWidget()
        line.setObjectName("setupButtons")
        line.setStyleSheet(f"QWidget#setupButtons {{ border-top: 1px solid {theme.LINE}; }}")
        line.setLayout(self.buttons)
        outer.addWidget(line)
        self._row = -1
        for p in pages:
            p.changed.connect(self._changed)

    # ---- Seiten
    def page(self, key: str) -> SetupPage | None:
        return next((p for p in self.pages if p.key == key), None)

    def visible_rows(self) -> list[int]:
        return [i for i in range(self.nav.count()) if not self.nav.item(i).isHidden()]

    def go(self, key: str) -> None:
        self._show_row(next(i for i, p in enumerate(self.pages) if p.key == key))

    def _nav_row(self, row: int) -> None:
        if row >= 0 and row != self._row:
            self._show_row(row)

    def _show_row(self, row: int) -> None:
        if self._row >= 0:
            self.pages[self._row].store(self.setup)
        self._row = row
        page = self.pages[row]
        page.load(self.setup)
        self.stack.setCurrentWidget(page)
        self.picture.set_page(page.key)
        self.nav.setCurrentRow(row)
        self.setWindowTitle(f"{self.base_title} – {page.title}")
        self.refresh()

    def _changed(self) -> None:
        if self._row >= 0:
            self.pages[self._row].store(self.setup)
            self.refresh()

    def collect(self) -> ProjectSetup:
        if self._row >= 0:
            self.pages[self._row].store(self.setup)
        return self.setup

    def problems(self) -> dict[str, list[str]]:
        return ps.problems(self.setup)

    def refresh(self) -> None:
        """Navigator: Seiten ohne Bedeutung ausblenden, ⚠ bei fehlenden Angaben; Meldung zur aktuellen Seite."""
        bad = self.problems()
        for i, p in enumerate(self.pages):
            it = self.nav.item(i)
            it.setHidden(p.key == "solid" and not self.setup.heat_conduction)
            miss = bad.get(p.key)
            it.setIcon(icons.icon("warn" if miss else p.icon))
            it.setToolTip("\n".join(miss) if miss else p.title)
            f = it.font()
            f.setBold(i == self._row)
            it.setFont(f)
        here = bad.get(self.pages[self._row].key) if self._row >= 0 else None
        self.message.setVisible(bool(here))
        self.message.setText(" ".join(here or []))

    def show_navigator(self, on: bool) -> None:
        self.navigator.setVisible(on)
        self.nav_toggle.setArrowType(Qt.RightArrow if on else Qt.LeftArrow)

    def help(self) -> None:
        from cfd_studio.ui.help_window import show_help

        show_help(self.help_topic, self)


__all__ = ["ParameterTable", "Picture", "SetupPage", "AnalysisPage", "FluidsPage", "SolidPage", "WallPage",
           "InitialPage", "ResolutionPage", "LevelScale", "SetupDialog"]
