"""Eigenschaften eines Ergebnis-Objekts (Schnitt, Oberfläche, Isofläche, Bahnen).

Entspricht dem PropertyManager in SolidWorks Flow: Änderungen wirken sofort
auf die 3D-Ansicht.
"""

from __future__ import annotations

import itertools

import numpy as np
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPushButton,
    QSizePolicy, QSlider, QSpinBox, QToolButton, QVBoxLayout, QWidget,
)

from cfd_studio.postprocessing.features import (
    CUT_ORIENTATIONS, DIRECTIONS, KINDS, LAYERS, MARKER_STYLES, PARAMETER_KINDS, PATH_STYLES, ResultFeature,
    cut_axis, layers, set_layers,
)
from cfd_studio.ui import theme
from cfd_studio.ui.area_list import AreaList
from cfd_studio.ui.feature_layout import CROP_SIDES, PLAN, GroupedRows
from cfd_studio.ui.icons import icon
from cfd_studio.ui.parameter_editor import ParameterEditor
from cfd_studio.ui.tree_help import help_heading
from cfd_studio.ui.widgets import heading, info_label

HINTS = {
    "cut": "Ebene durch das Fluid: eine Bezugsebene (vorne, oben, rechts), Längs- oder Querschnitt oder auf "
           "einer Fläche des Modells. „Quer zur Strömung“ folgt dem Strömungsweg (0 % Einlass, 100 % Auslass); sonst "
           "verschieben Zahlenfeld und Schieber die Ebene. Unter „Anzeige“ lassen sich Konturen, Isolinien, "
           "Vektoren, Stromlinien und Vernetzung beliebig kombinieren.",
    "surface": "Größe auf den Wänden, z. B. Druck oder Wandwärmestromdichte. Ohne „Alle Flächen“ nur auf den "
               "angekreuzten; ein Doppelklick in der Grafik wählt eine Fläche an oder ab. Vektoren und Stromlinien "
               "zeigen die Strömung direkt neben der Wand (auf der Wand selbst steht das Fluid); bei „Alle Flächen“ "
               "verdecken die äußeren Flächen die inneren.",
    "iso": "Fläche gleichen Werts, z. B. Bereiche mit kleiner Geschwindigkeit (Totwasser) oder eine Temperatur. "
           "Mit „Farbe nach“ zeigt sie zusätzlich eine zweite Größe.",
    "trajectories": "Stromlinien, gefärbt nach der gewählten Größe. Die Symbole wählen die Startpunkte: auf "
                    "Flächen (Einlass oder angekreuzte; ein Doppelklick in der Grafik wählt eine an oder ab), an "
                    "Koordinaten (Doppelklick: Punkt dazu) oder entlang einer Linie (Doppelklick: abwechselnd Anfang "
                    "und Ende). Ab Einlass folgen sie immer der Strömung.",
}
LAYER_TIPS = {
    "contours": "Farbige Flächen nach der Größe",
    "isolines": "Linien gleichen Werts: farbig, über Konturen schwarz",
    "vectors": "Pfeile in Strömungsrichtung (nur in Fluiden; auf Wänden: Strömung direkt daneben)",
    "streamlines": "Linien, die der Strömung in der Fläche folgen (nur in Fluiden; auf Wänden: direkt daneben)",
    "mesh": "Netzzellen in dieser Fläche",
}


PATH_COLORS = (("Nach der Größe", None), ("Schwarz", "#1b1f23"), ("Blau", "#1f6fd1"), ("Rot", "#d0362a"),
               ("Grün", "#2b8a3e"), ("Grau", "#8a939c"))


class FeatureEditor(QWidget):
    changed = Signal()            # Eigenschaften geändert (Objekt bereits angepasst)
    face_requested = Signal()     # Schnittebene: nächster Klick in der Grafik wählt die Fläche
    face_cancelled = Signal()     # Seite verlassen oder anderes Objekt: nicht mehr auf den Klick warten
    export_requested = Signal()   # Stromlinien als CSV speichern
    delete_requested = Signal()
    play_requested = Signal(bool)     # Stromlinien abspielen / anhalten
    animation_requested = Signal()    # Stromlinien als GIF/MP4 speichern

    def __init__(self, parent=None):
        super().__init__(parent)
        self.feature: ResultFeature | None = None
        self._fields: list[tuple[str, str]] = []      # (Schlüssel, Anzeigename)
        self._ranges: dict[str, tuple[float, float]] = {}
        self._bounds: tuple | None = None              # Abmessungen des Ergebnisses (m), für die Lage in mm
        self._position = 0.5                           # genaue Lage; der Schieber zeigt sie gerundet
        self._last_plane = "long"                      # Ebene, zu der „Ebene“ von einer Fläche zurückkehrt
        self._offset_span: tuple[float, float] | None = None       # Bereich des Versatz-Schiebers (mm)
        layout = QVBoxLayout(self)
        self.help_topic = "darstellungen"              # die Baugruppen-Ansicht setzt ihr eigenes Thema
        head = help_heading("", self._open_help)
        self.title = head.label
        layout.addWidget(head)
        top = QFormLayout()
        self.name = QLineEdit()
        self.visible = QCheckBox("Anzeigen")
        top.addRow("Name", self.name)
        top.addRow("", self.visible)
        layout.addLayout(top)
        self._build_fields()
        self._rows = GroupedRows(layout, self._row_list())
        self.groups, self._form_of = self._rows.groups, self._rows.form_of
        self._arranged = "cut"
        self.parameter = ParameterEditor()             # Punkt-, Flächen-, Volumenparameter, XY-Diagramm
        self.parameter.changed.connect(self.changed)
        self.parameter.hide()
        layout.addWidget(self.parameter)
        self.hint = info_label()
        layout.addWidget(self.hint)
        self.flow_row = QWidget()
        flow = QHBoxLayout(self.flow_row)
        flow.setContentsMargins(0, 0, 0, 0)
        self.play_btn = QPushButton("▶ Abspielen")
        self.play_btn.setCheckable(True)
        self.play_btn.setToolTip("Teilchen wandern mit der Strömung entlang der Bahnen")
        self.anim_btn = QPushButton("Animation speichern …")
        flow.addWidget(self.play_btn)
        flow.addWidget(self.anim_btn)
        flow.addStretch()
        layout.addWidget(self.flow_row)
        row = QHBoxLayout()
        self.export_btn = QPushButton("Bahnen als CSV exportieren …")
        row.addWidget(self.export_btn)
        row.addStretch()
        self.delete_btn = QPushButton("Löschen")
        row.addWidget(self.delete_btn)
        layout.addLayout(row)
        layout.addStretch()

        self.name.editingFinished.connect(self._commit)
        self.visible.toggled.connect(self._commit)
        for combo in (self.field, self.orientation, self.color_field, self.path_style):
            combo.currentIndexChanged.connect(self._commit)
        for key, b in self.direction_buttons.items():
            b.clicked.connect(lambda _on, k=key: self._choose_direction(k))
        for key, b in self.seed_buttons.items():
            b.clicked.connect(lambda _on, k=key: self._choose_source(k))
        self.mesh_based.toggled.connect(self._commit)
        self.spacing.valueChanged.connect(self._commit)
        self.point_add.clicked.connect(lambda: self._add_point([w.value() / 1000 for w in self.point_fields]))
        self.point_remove.clicked.connect(self._remove_point)
        for end, fields in enumerate(self.line_fields):
            for w in fields:
                w.valueChanged.connect(lambda _v, e=end: self._on_line(e))
        for b in self.layer_buttons.values():
            b.toggled.connect(self._commit)
        self.all_faces.toggled.connect(self._on_all_faces)
        self.areas.edited.connect(self._commit)
        self.profile.toggled.connect(self._commit)
        for w in (self.iso_count, self.vector_spacing, self.vector_min, self.vector_max, self.stream_count,
                  self.path_width, self.max_time, self.profile_height):
            w.valueChanged.connect(self._commit)
        for slot, w in self.crop.items():
            w.valueChanged.connect(lambda mm, i=slot: self._on_crop(i, mm))
        self.crop_reset.clicked.connect(self._reset_crop)
        self.levels.valueChanged.connect(self._sync_levels)
        self.level_slider.valueChanged.connect(self.levels.setValue)
        self.place.valueChanged.connect(self._on_place)
        self.face_btn.clicked.connect(lambda: self.face_requested.emit())
        self.select_plane.clicked.connect(self._choose_plane)
        self.select_face.clicked.connect(self._choose_face)
        self.offset.valueChanged.connect(self._commit)
        self.offset_slider.valueChanged.connect(self._on_offset_slider)
        self.offset_slider.sliderReleased.connect(self._commit)
        self.position.valueChanged.connect(self._on_position)
        self.position.sliderReleased.connect(self._commit)
        self.position.valueChanged.connect(lambda: None if self.position.isSliderDown() else self._commit())
        self.opacity.sliderReleased.connect(self._commit)
        self.opacity.valueChanged.connect(lambda: None if self.opacity.isSliderDown() else self._commit())
        self.value.valueChanged.connect(self._commit)
        self.value2.valueChanged.connect(self._commit)
        self.second.toggled.connect(self._on_second)
        self.grid.toggled.connect(self._commit)
        self.count.valueChanged.connect(self._commit)
        self.arrows.toggled.connect(self._commit)
        self.max_length.valueChanged.connect(self._commit)
        self.path_color.currentIndexChanged.connect(self._commit)
        self.export_btn.clicked.connect(lambda: self.export_requested.emit())
        self.play_btn.toggled.connect(self._on_play)
        self.anim_btn.clicked.connect(lambda: self.animation_requested.emit())
        self.region.currentIndexChanged.connect(self._commit)
        self.own_scales.toggled.connect(self._commit)
        self.fixed.toggled.connect(self._on_fixed)
        self.clim_min.valueChanged.connect(self._commit)
        self.clim_max.valueChanged.connect(self._commit)
        self.levels.valueChanged.connect(self._commit)
        self.delete_btn.clicked.connect(self.delete_requested)
        self._loading = False

    def _build_fields(self) -> None:
        self.field = QComboBox()
        self.orientation = QComboBox()
        for key, label in CUT_ORIENTATIONS.items():
            self.orientation.addItem(label, key)
        self.position = QSlider(Qt.Horizontal)
        self.position.setRange(0, 100)
        self.position_label = QLabel("50 %")
        self._pos_row = self._row(self.position, self.position_label)
        self.place = self._number(3, " mm", -1e6, 1e6)
        self.place.setToolTip("Genaue Lage der Ebene in den Koordinaten des Modells")
        self.face_btn = QPushButton("Fläche in der Grafik anklicken")
        self.offset = self._number(3, " mm", -1e6, 1e6)
        self.offset.setToolTip("Abstand der Ebene zur Fläche, ins Gebiet hinein")
        self.offset_slider = QSlider(Qt.Horizontal)
        self.offset_slider.setRange(0, 1000)
        self.offset_slider.setAccessibleName("Versatz zur Fläche")
        self.select_plane = self._tool("sel_plane", "Ebene")
        self.select_face = self._tool("sel_face", "Fläche des Modells: nächster Klick in der Grafik")
        self.select_row = self._icon_row(self.select_plane, self.select_face)
        self.all_faces = QCheckBox("Alle Flächen verwenden")
        self.areas = AreaList()
        self.layer_row = QWidget()
        self.layer_row.setStyleSheet(
            "QPushButton { text-align: left; padding: 3px 8px; background: transparent; "
            "border: 1px solid transparent; }"
            f"QPushButton:hover {{ background: {theme.BG_2}; border-color: {theme.LINE}; }}"
            f"QPushButton:checked {{ background: {theme.SEL}; border-color: {theme.ACCENT}; }}"
            f"QPushButton:focus {{ border-color: {theme.FOCUS}; }}")
        column = QVBoxLayout(self.layer_row)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        self.layer_buttons = {}
        for key, label in LAYERS.items():                  # untereinander mit Symbol, wie in Flow
            b = QPushButton(icon(f"layer_{key}"), label)
            b.setCheckable(True)
            b.setToolTip(LAYER_TIPS[key])
            b.setIconSize(QSize(20, 20))
            column.addWidget(b)
            self.layer_buttons[key] = b
        self.profile = QCheckBox("3D-Profil")
        self.profile.setIcon(icon("profile_3d"))
        self.profile.setIconSize(QSize(20, 20))
        self.profile.setToolTip("Die Ebene nach der dargestellten Größe auslenken (nur Darstellung)")
        self.profile_height = self._number(2, " mm", 0.0, 1e5, "automatisch")
        self.profile_height.setToolTip("Auslenkung beim größten Wert der Farbskala; 0 = ein Zehntel der Modellgröße")
        self.iso_count = QSpinBox()
        self.iso_count.setRange(1, 100)
        self.iso_count.setKeyboardTracking(False)
        self.iso_count.setToolTip("Gleichmäßig über den Bereich der Farbskala verteilt")
        self.vector_spacing = self._number(2, " mm", 0.0, 1e5, "automatisch")
        self.vector_spacing.setToolTip("Abstand der Pfeile; 0 = automatisch")
        self.vector_min = self._number(3, " m/s", 0.0, 1e5, "automatisch")
        self.vector_min.setToolTip("Langsamere Pfeile werden so lang gezeichnet wie bei diesem Wert, "
                                   "z. B. um tote Ecken zu sehen; 0 = aus")
        self.vector_max = self._number(3, " m/s", 0.0, 1e5, "automatisch")
        self.vector_max.setToolTip("Schnellere Pfeile werden so lang gezeichnet wie bei diesem Wert; "
                                   "0 = größte Geschwindigkeit im Schnitt")
        self.stream_count = QSpinBox()
        self.stream_count.setRange(10, 500)
        self.stream_count.setKeyboardTracking(False)
        self.stream_count.setToolTip("Ungefähre Zahl der Stromlinien in der Ebene")
        self.value = QDoubleSpinBox()
        self.value.setDecimals(4)
        self.value.setRange(-1e12, 1e12)
        self.value.setKeyboardTracking(False)
        self.second = QCheckBox("Zweiter Wert")
        self.value2 = self._number(4, "", -1e12, 1e12)
        self.color_field = QComboBox()
        self.grid = QCheckBox("Als Gitter zeichnen")
        self.opacity = QSlider(Qt.Horizontal)
        self.opacity.setRange(10, 100)
        self.count = QSpinBox()
        self.count.setRange(5, 400)
        self.count.setKeyboardTracking(False)
        self.spacing = self._number(2, " mm", 0.0, 1e5, "nach Anzahl")
        self.spacing.setToolTip("Abstand der Startpunkte statt ihrer Anzahl; 0 = nach Anzahl")
        self.mesh_based = QCheckBox("Netzbasierte Punkterstellung")
        self.mesh_based.setToolTip("Eine Stromlinie je Netzfläche der Startflächen (höchstens 2000)")
        self.seed_buttons = {key: self._tool(f"seed_{key}", tip) for key, tip in (
            ("faces", "Startpunkte auf Flächen"), ("points", "Startpunkte an Koordinaten"),
            ("line", "Startpunkte entlang einer Linie"))}
        self.source_row = self._icon_row(*self.seed_buttons.values())
        self._build_points()
        self.direction_buttons = {key: self._tool(f"dir_{key}", DIRECTIONS[key]) for key in DIRECTIONS}
        self.direction = self._icon_row(*self.direction_buttons.values())
        self.path_style = QComboBox()
        for key, label in PATH_STYLES.items():
            self.path_style.addItem(label, key)
        self.path_width = self._number(2, " mm", 0.0, 1e5, "automatisch")
        self.path_width.setToolTip("Durchmesser der Rohre und Kugeln, Breite der Bänder und Pfeile; 0 = automatisch")
        self.arrows = QCheckBox("Pfeile in Strömungsrichtung")
        self.path_color = QComboBox()
        for label, value in PATH_COLORS:
            self.path_color.addItem(label, value)
        self.max_length = self._number(1, " mm", 0.0, 1e7, "automatisch")
        self.max_time = self._number(3, " s", 0.0, 1e7, "keine Grenze")
        self.max_time.setToolTip("Jede Stromlinie endet nach dieser Laufzeit ab ihrem Start; 0 = keine Grenze")
        self.region = QComboBox()
        self.region.setToolTip("Nur diesen Bereich schneiden. Mit mehreren Schnitten bekommt jedes Fluid seine "
                               "eigene Ebene, Größe und Farbskala.")
        self.own_scales = QCheckBox("Eigene Farbskala je Fluid")
        self.own_scales.setToolTip("Jedes Fluid bekommt eine eigene Farbskala; Festkörper teilen sich die Skala mit "
                                   "dem Fluid, dessen Werte am weitesten auseinanderliegen")
        self.fixed = QCheckBox("Feste Farbskala")
        self.clim_min = QDoubleSpinBox()
        self.clim_max = QDoubleSpinBox()
        for w in (self.clim_min, self.clim_max):
            w.setRange(-1e12, 1e12)
            w.setDecimals(4)
            w.setKeyboardTracking(False)
            w.setMinimumWidth(80)
        self._clim_row = self._row(self.clim_min, QLabel("…"), self.clim_max)
        self.levels = QSpinBox()
        self.levels.setRange(0, 64)
        self.levels.setSpecialValueText("stufenlos")
        self.levels.setToolTip("Anzahl der Farbstufen (gestufte Konturen); 0 = stufenlos")
        self.levels.setKeyboardTracking(False)
        self.level_slider = QSlider(Qt.Horizontal)
        self.level_slider.setRange(0, 64)
        self.level_slider.setAccessibleName("Anzahl der Farbstufen")
        self.levels_row = QWidget()
        stack = QVBoxLayout(self.levels_row)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(2)
        stack.addWidget(self.levels)
        stack.addWidget(self.level_slider)
        self.crop = {}                                     # Platz in params["crop"] → Feld
        for _label, slot in CROP_SIDES:
            self.crop[slot] = self._number(3, " mm", -1e9, 1e9)
        self.crop_reset = QPushButton("Ausschnitt zurücksetzen")

    def _xyz(self) -> tuple[QWidget, list[QDoubleSpinBox]]:
        """Drei Felder für x, y, z in mm."""
        fields = [self._number(1, "", -1e7, 1e7) for _axis in "xyz"]
        for axis, w in zip("xyz", fields):
            w.setPrefix(f"{axis} ")
            w.setToolTip(f"{axis} in mm")
            w.setMinimumWidth(60)                  # sonst bestimmt der größte Wertebereich die Seitenbreite
        return self._row(*fields), fields

    def _build_points(self) -> None:
        """Eingaben für Startpunkte an Koordinaten und entlang einer Linie."""
        self.points_box = QWidget()
        box = QVBoxLayout(self.points_box)
        box.setContentsMargins(0, 0, 0, 0)
        self.points_list = QListWidget()
        self.points_list.setMaximumHeight(110)
        box.addWidget(QLabel("Startpunkte in mm (Doppelklick in der Grafik fügt einen hinzu)", wordWrap=True))
        box.addWidget(self.points_list)
        row, self.point_fields = self._xyz()
        box.addWidget(row)
        self.point_add, self.point_remove = QPushButton("Hinzufügen"), QPushButton("Entfernen")
        box.addWidget(self._row(self.point_add, self.point_remove))
        self.line_box = QWidget()
        form = QFormLayout(self.line_box)
        form.setContentsMargins(0, 0, 0, 0)
        self.line_fields = []
        for label in ("Anfang", "Ende"):
            row, fields = self._xyz()
            form.addRow(label, row)
            self.line_fields.append(fields)
        for widget in (self.points_box, self.line_box):          # freie Höhe nicht auf diese Zeilen verteilen
            widget.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self._next_end = 0                          # Doppelklick setzt abwechselnd Anfang (0) und Ende (1)

    @staticmethod
    def _tool(name: str, tip: str) -> QToolButton:
        """Umschaltknopf nur mit Symbol, wie die Knopfleisten auf Flows Seiten."""
        b = QToolButton()
        b.setIcon(icon(name))
        b.setIconSize(QSize(22, 22))
        b.setCheckable(True)
        b.setToolTip(tip)
        b.setAccessibleName(tip)
        return b

    @staticmethod
    def _icon_row(*buttons) -> QWidget:
        row = QWidget()
        row.setStyleSheet(
            "QToolButton { padding: 3px; background: transparent; border: 1px solid " + theme.LINE + "; }"
            f"QToolButton:hover {{ background: {theme.BG_2}; }}"
            f"QToolButton:checked {{ background: {theme.SEL}; border-color: {theme.ACCENT}; }}"
            f"QToolButton:focus {{ border-color: {theme.FOCUS}; }}")
        box = QHBoxLayout(row)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        for b in buttons:
            box.addWidget(b)
        box.addStretch()
        return row

    def _row_list(self) -> list[tuple]:
        """(Name, Beschriftung oder None für die ganze Breite, Feld) für :class:`GroupedRows`."""
        rows = [("select_row", None, self.select_row), ("region", "Bereich", self.region),
                ("orientation", "Ebene", self.orientation),
                ("pos_row", "Lage", self._pos_row), ("place", "Koordinate", self.place),
                ("face_btn", "Fläche", self.face_btn), ("offset", "Versatz", self.offset),
                ("offset_slider", "", self.offset_slider), ("areas", None, self.areas), ("all_faces", None, self.all_faces),
                ("layer_row", None, self.layer_row), ("value", "Wert", self.value), ("second", "", self.second),
                ("value2", "Wert 2", self.value2), ("color_field", "Farbe nach", self.color_field),
                ("grid", "", self.grid), ("opacity", "Deckkraft", self.opacity), ("count", "Anzahl", self.count),
                ("direction", "Richtung", self.direction), ("path_style", "Zeichnen als", self.path_style),
                ("source_row", None, self.source_row), ("points_box", None, self.points_box),
                ("line_box", None, self.line_box), ("mesh_based", None, self.mesh_based),
                ("spacing", "Abstand", self.spacing),
                ("width", "Breite", self.path_width), ("arrows", "", self.arrows), ("path_color", "Farbe", self.path_color),
                ("max_length", "Höchstlänge", self.max_length), ("max_time", "Höchstzeit", self.max_time),
                ("field", "Größe", self.field), ("levels_row", "Farbstufen", self.levels_row),
                ("own_scales", "", self.own_scales), ("fixed", "", self.fixed), ("clim_row", "Min … Max", self._clim_row),
                ("profile", "", self.profile), ("profile_height", "Höhe", self.profile_height),
                ("iso_count", "Anzahl", self.iso_count), ("vector_spacing", "Abstand", self.vector_spacing),
                ("vector_min", "Länge ab", self.vector_min), ("vector_max", "Länge bis", self.vector_max),
                ("stream_count", "Anzahl", self.stream_count), ("crop_reset", "", self.crop_reset)]
        rows += [(f"crop_{slot}", label, self.crop[slot]) for label, slot in CROP_SIDES]
        return rows

    @staticmethod
    def _row(*widgets) -> QWidget:
        row = QWidget()
        box = QHBoxLayout(row)
        box.setContentsMargins(0, 0, 0, 0)
        for w in widgets:
            box.addWidget(w, 0 if isinstance(w, QLabel) else 1)
        return row

    @staticmethod
    def _number(decimals: int, suffix: str, lo: float, hi: float, zero: str = "") -> QDoubleSpinBox:
        """Zahlenfeld; ``zero``: Text beim kleinsten Wert (nicht gesetzt)."""
        w = QDoubleSpinBox()
        w.setDecimals(decimals)
        w.setRange(lo, hi)
        w.setSuffix(suffix)
        w.setSpecialValueText(zero)
        w.setKeyboardTracking(False)
        return w

    def _open_help(self) -> None:
        from cfd_studio.ui.help_window import show_help

        show_help(self.help_topic, self.window())

    def _on_play(self, on: bool) -> None:
        self.play_btn.setText("⏸ Anhalten" if on else "▶ Abspielen")
        self.play_requested.emit(on)

    def set_playing(self, on: bool) -> None:
        """Knopf an den Zustand der Grafik angleichen, ohne erneut zu melden."""
        self.play_btn.blockSignals(True)
        self.play_btn.setChecked(on)
        self.play_btn.setText("⏸ Anhalten" if on else "▶ Abspielen")
        self.play_btn.blockSignals(False)

    def set_fields(self, fields: list[tuple[str, str]], ranges: dict[str, tuple[float, float]],
                   bounds: tuple | None = None) -> None:
        """Verfügbare Größen des geladenen Ergebnisses, ihre Wertebereiche und die Abmessungen (m)."""
        self._bounds = bounds
        self._fields = list(fields)
        self._ranges = dict(ranges)
        if self.feature is not None:
            self.set_feature(self.feature)

    def _on_walls(self, fields: list[tuple[str, str]]) -> list[tuple[str, str]]:
        """Nur Größen, die auf einer Wand des gezeigten Laufs vorliegen (ohne Lauf: alle)."""
        ctx = self.parameter.context()
        walls = [r.data for r in ctx.regions if r.data.wall is not None] if ctx is not None else []
        if not walls:
            return fields
        return [(k, label) for k, label in fields if any(d.on_wall(k) for d in walls)]

    def lacks_range(self) -> bool:
        """Die gezeigte Größe hat noch keinen Wertebereich (erst beim Zeichnen gerechnet, z. B. Wirbelstärke)."""
        key = self.feature.params.get("field") if self.feature is not None else None
        return bool(key) and bool(getattr(self, "_fields", None)) and key not in self._ranges

    def hideEvent(self, event) -> None:  # noqa: N802 – Qt
        self.face_cancelled.emit()                  # ✓, ✗, Löschen, anderer Eintrag
        super().hideEvent(event)

    def set_feature(self, feature: ResultFeature) -> None:
        if feature is not self.feature:
            self.face_cancelled.emit()
        self._loading = True
        self.feature = feature
        p = feature.params
        kind = feature.kind
        self.title.setText(f"<b>{KINDS[kind]}</b>")
        self.name.setText(feature.name)
        self.visible.setChecked(feature.visible)
        is_parameter = kind in PARAMETER_KINDS
        self.visible.setText("In der Grafik markieren" if is_parameter else "Anzeigen")
        self.visible.setVisible(kind != "volume")          # ein ganzer Bereich hat keine Markierung
        self.parameter.setVisible(is_parameter)
        self.hint.setVisible(not is_parameter)
        self.export_btn.setVisible(kind == "trajectories")
        self.flow_row.setVisible(kind == "trajectories")
        if is_parameter:
            self._rows.show_groups(None)
            self._loading = False
            self.parameter.set_feature(feature)
            return
        self.parameter.feature = None
        if kind != self._arranged:                         # nur beim Wechsel der Art: Zeilen umziehen
            self._rows.arrange(kind)
            self._arranged = kind
        self.field.clear()
        fields = self._fields or [(p.get("field", "U_mag"), p.get("field", "U_mag"))]
        if kind == "surface":
            fields = self._on_walls(fields)
        for key, label in fields:
            if kind != "surface" and key == "wallHeatFlux":
                continue
            self.field.addItem(label, key)
        idx = self.field.findData(p.get("field"))
        if idx < 0:
            self.field.addItem(p.get("field", ""), p.get("field"))
            idx = self.field.count() - 1
        self.field.setCurrentIndex(idx)
        self.orientation.setCurrentIndex(max(0, self.orientation.findData(p.get("orientation", "long"))))
        self._last_plane = p.get("orientation") if p.get("orientation") not in (None, "face") else "long"
        self._position = float(p.get("position", 0.5))
        self.offset.setValue(1000 * float(p.get("offset") or 0.0))
        shown = layers(p)
        for key, b in self.layer_buttons.items():
            b.setChecked(key in shown)
        if kind == "trajectories":
            self._show_seeds()
        if kind in ("surface", "trajectories"):
            self.all_faces.setText("Alle Flächen verwenden" if kind == "surface" else "Ab Einlass")
            self.all_faces.setChecked(p["areas"] is None)
            self._fill_areas(p["areas"] or [])
        if kind == "trajectories":
            self._sync_direction()
            self.mesh_based.setChecked(bool(p.get("mesh_based")))
            self.spacing.setValue(1000 * float(p.get("spacing") or 0.0))
            style = "lines_arrows" if p["style"] == "lines" and p.get("arrows") else p["style"]
            self.path_style.setCurrentIndex(max(0, self.path_style.findData(style)))
            self.path_color.setCurrentIndex(max(0, self.path_color.findData(p.get("color"))))
            self.arrows.setChecked(bool(p.get("arrows")))
            self.path_width.setValue(1000 * float(p.get("width") or 0.0))
            self.max_length.setValue(1000 * float(p.get("max_length") or 0.0))
            self.max_time.setValue(float(p.get("max_time") or 0.0))
        self.stream_count.setValue(int(p.get("stream_count") or 60))
        self.profile.setChecked(bool(p.get("profile")))
        self.profile_height.setValue(1000 * float(p.get("profile_height") or 0.0))
        self._show_crop()
        self.iso_count.setValue(int(p.get("iso_count") or 10))
        self.vector_spacing.setValue(1000 * float(p.get("vector_spacing") or 0.0))
        self.vector_min.setValue(float(p.get("vector_min") or 0.0))
        self.vector_max.setValue(float(p.get("vector_max") or 0.0))
        rng = self._ranges.get(p.get("field"))
        if rng:
            self.value.setRange(rng[0], rng[1])
        val = p.get("value")
        self.value.setValue(val if val is not None else (0.5 * (rng[0] + rng[1]) if rng else 0.0))
        if kind == "iso":
            if rng:
                self.value2.setRange(rng[0], rng[1])
            self.second.setChecked(p["value2"] is not None)
            self.value2.setEnabled(p["value2"] is not None)
            if p["value2"] is not None:
                self.value2.setValue(p["value2"])
            self.color_field.clear()
            self.color_field.addItem("Einfarbig", None)
            for k, label in fields:
                if k != "wallHeatFlux":                 # gibt es nur auf der Wand
                    self.color_field.addItem(label, k)
            self.color_field.setCurrentIndex(max(0, self.color_field.findData(p["color_field"])))
            self.grid.setChecked(bool(p["grid"]))
        self.opacity.setValue(int(round(100 * float(p.get("opacity", 1.0)))))
        self.count.setValue(int(p.get("count", 60)))
        if kind == "cut":
            self._fill_regions(p.get("region") or "")
        self.own_scales.setChecked(bool(p.get("own_scales")))
        clim = p.get("clim")
        self.fixed.setChecked(bool(clim))
        rng = self._ranges.get(p.get("field"), (0.0, 1.0))
        self.clim_min.setValue(float(clim[0]) if clim else rng[0])
        self.clim_max.setValue(float(clim[1]) if clim else rng[1])
        self.clim_min.setEnabled(bool(clim))
        self.clim_max.setEnabled(bool(clim))
        self.levels.setValue(int(p.get("levels") or 0))
        self._sync_levels()
        self._show_rows()
        self._show_position()                       # „Quer zur Strömung“ hat keine Koordinate
        self._show_groups()
        self.hint.setText(HINTS[kind])
        self._loading = False

    def _fill_regions(self, chosen: str) -> None:
        ctx = self.parameter.context()
        names = [r.name for r in ctx.regions] if ctx is not None else []
        if chosen and chosen not in names:                 # Lauf nicht geladen oder Bereich umbenannt
            names.append(chosen)
        self.region.clear()
        self.region.addItem("Alle Bereiche", "")
        for name in names:
            self.region.addItem(name, name)
        self.region.setCurrentIndex(max(0, self.region.findData(chosen)))

    def _show_rows(self) -> None:
        """Die Zeilen der Art zeigen, außer den gerade nicht sinnvollen."""
        p, kind = self.feature.params, self.feature.kind
        hidden = set()
        source = p.get("source") or "faces"
        if self.region.count() < 3:                        # nur ein Bereich: nichts zu wählen
            hidden.add("region")
        if kind == "surface" and p["areas"] is None:
            hidden.add("areas")
        if kind == "trajectories":
            if source == "faces":
                hidden |= {"points_box", "line_box"}
                if p["areas"] is None:
                    hidden |= {"areas", "direction"}               # ab Einlass nur stromab
            else:
                hidden |= {"areas", "all_faces", "mesh_based"}
                hidden |= {"line_box", "count", "spacing"} if source == "points" else {"points_box"}
            per_cell = bool(p.get("mesh_based")) and source == "faces"
            self.spacing.setEnabled(not per_cell)
            self.count.setEnabled(not per_cell and not p.get("spacing"))
            if p["style"] == "lines":
                hidden.add("width")                                # Linien sind immer gleich dünn
            if p["style"] == "lines" or p["style"] in MARKER_STYLES:
                hidden.add("arrows")                               # steckt schon in der Darstellung
        for _title, names in PLAN[kind]:
            for name in names:
                w = self._rows.widgets[name]
                self._form_of[w].setRowVisible(w, name not in hidden)
        if kind == "cut":
            self._show_profile()

    def _show_profile(self) -> None:
        """Die Höhe gehört nur zum eingeschalteten 3D-Profil."""
        self._form_of[self.profile_height].setRowVisible(self.profile_height, bool(self.feature.params.get("profile")))

    def _commit(self) -> None:
        if self._loading or self.feature is None:
            return
        f = self.feature
        f.name = self.name.text().strip() or f.name
        f.visible = self.visible.isChecked()
        if f.kind in PARAMETER_KINDS:
            self.changed.emit()
            return
        p = f.params
        old_field = p.get("field")
        p["field"] = self.field.currentData() or old_field
        if f.kind == "cut":
            p["region"] = self.region.currentData() or ""
            p["orientation"] = self.orientation.currentData()
            if p["orientation"] != "face":
                self._last_plane = p["orientation"]
            p["position"] = self._position
            p["offset"] = self.offset.value() * 1e-3
            self._show_position()                # andere Ebene: Koordinate auf der neuen Achse
            p["profile"] = self.profile.isChecked()
            p["profile_height"] = self.profile_height.value() / 1000 or None
            self._show_profile()
        if f.kind in ("cut", "surface"):
            for key, w, factor in (("vector_spacing", self.vector_spacing, 1e-3), ("vector_min", self.vector_min, 1.0),
                                   ("vector_max", self.vector_max, 1.0)):
                p[key] = w.value() * factor if w.value() > 0 else None
            p["stream_count"] = self.stream_count.value()
            set_layers(p, [key for key, b in self.layer_buttons.items() if b.isChecked()])
            p["iso_count"] = self.iso_count.value()
            self._show_groups()
        if f.kind == "iso":
            if p["field"] != old_field:          # andere Größe: Wert auf deren Mitte setzen
                p["value"] = p["value2"] = None
                self.set_feature(f)
            else:
                p["value"] = self.value.value()
                p["value2"] = self.value2.value() if self.second.isChecked() else None
            p["color_field"] = self.color_field.currentData()
            p["grid"] = self.grid.isChecked()
            p["opacity"] = self.opacity.value() / 100.0
        elif f.kind in ("cut", "surface"):
            p["opacity"] = self.opacity.value() / 100.0
        elif f.kind == "trajectories":
            p["count"] = self.count.value()
            p["color"] = self.path_color.currentData()
            p["spacing"] = self.spacing.value() / 1000 or None
            p["mesh_based"] = self.mesh_based.isChecked()
            p["opacity"] = self.opacity.value() / 100.0
            self._commit_style(p)
            p["width"] = self.path_width.value() / 1000 or None
            p["max_length"] = self.max_length.value() / 1000 or None
            p["max_time"] = self.max_time.value() or None
        if f.kind in ("surface", "trajectories"):
            p["areas"] = None if self.all_faces.isChecked() else self.areas.keys()
        if f.kind != "iso":
            if p["field"] != old_field:         # andere Größe: feste Skala aufheben
                self.fixed.blockSignals(True)
                self.fixed.setChecked(False)
                self.fixed.blockSignals(False)
            p["clim"] = [self.clim_min.value(), self.clim_max.value()] if self.fixed.isChecked() else None
            p["levels"] = self.levels.value()
            p["own_scales"] = self.own_scales.isChecked()
            if p["field"] != old_field:          # Skalenfelder mit dem Bereich der neuen Größe füllen
                self.set_feature(f)
        if f.kind == "trajectories":
            self._show_rows()                    # je nach Darstellung andere Felder
        self.changed.emit()

    def _commit_style(self, p: dict) -> None:
        """Auswahl „Zeichnen als“ in ``style`` und ``arrows``; „Linien mit Pfeilen“ sind Linien mit Pfeilen."""
        chosen = self.path_style.currentData()
        was_lines = p["style"] == "lines"
        if chosen in ("lines", "lines_arrows"):
            p["style"], p["arrows"] = "lines", chosen == "lines_arrows"
        else:
            p["style"] = chosen
            p["arrows"] = False if was_lines else self.arrows.isChecked()
        self.arrows.blockSignals(True)
        self.arrows.setChecked(p["arrows"])
        self.arrows.blockSignals(False)

    def _show_groups(self) -> None:
        """„Isolinien“, „Vektoren“ und „Stromlinien“ nur zeigen, wenn sie eingeschaltet sind."""
        kind = self.feature.kind
        self._rows.show_groups(kind, layers(self.feature.params) if kind in ("cut", "surface") else ())

    def _sync_levels(self, *_args) -> None:
        self.level_slider.blockSignals(True)
        self.level_slider.setValue(self.levels.value())
        self.level_slider.blockSignals(False)

    # ------------------------------------------------------------- Bereichsausschnitt
    def _show_crop(self) -> None:
        """Felder auf die Abmessungen des Ergebnisses begrenzen; unbeschnittene Seiten zeigen den Rand."""
        crop = self.feature.params.get("crop") or [None] * 6
        for slot, w in self.crop.items():
            w.blockSignals(True)
            w.setEnabled(self._bounds is not None)
            if self._bounds is not None:
                lo, hi = 1000 * self._bounds[slot - slot % 2], 1000 * self._bounds[slot - slot % 2 + 1]
                w.setRange(lo, hi)
                w.setSingleStep(max((hi - lo) / 50, 0.001))
                edge = hi if slot % 2 else lo
                w.setValue(edge if crop[slot] is None else 1000 * crop[slot])
            w.blockSignals(False)

    def _on_crop(self, slot: int, mm: float) -> None:
        if self._loading or self.feature is None:
            return
        w = self.crop[slot]
        edge = w.maximum() if slot % 2 else w.minimum()
        crop = list(self.feature.params.get("crop") or [None] * 6)
        crop[slot] = None if abs(mm - edge) < 0.002 else mm / 1000        # am Rand: nicht beschnitten
        self.feature.params["crop"] = crop if any(v is not None for v in crop) else None
        self.changed.emit()

    def _reset_crop(self) -> None:
        if self.feature is None or self.feature.params.get("crop") is None:
            return
        self.feature.params["crop"] = None
        self._show_crop()
        self.changed.emit()

    # ------------------------------------------------------------- Isofläche
    def _on_second(self, on: bool) -> None:
        self.value2.setEnabled(on)
        if on and not self._loading:                  # Vorschlag: auf der freien Seite des ersten Werts
            lo, hi = self.value2.minimum(), self.value2.maximum()
            v = self.value.value()
            self.value2.blockSignals(True)
            self.value2.setValue((v + hi) / 2 if hi - v >= v - lo else (v + lo) / 2)
            self.value2.blockSignals(False)
        self._commit()

    # ------------------------------------------------------------- Flächen
    def _fill_areas(self, keys: list[str]) -> None:
        self.areas.fill(self.parameter.context(), keys, fluid=self.feature.kind == "trajectories")

    def _show_areas(self, on: bool) -> None:
        self._form_of[self.areas].setRowVisible(self.areas, on)
        if self.feature.kind == "trajectories":
            self._form_of[self.direction].setRowVisible(self.direction, on)

    # ------------------------------------------------------------- Startpunkte und Richtung
    def _choose_direction(self, key: str) -> None:
        if self.feature is not None and self.feature.kind == "trajectories":
            self.feature.params["direction"] = key
            self._sync_direction()
            self.changed.emit()

    def _sync_direction(self) -> None:
        for key, b in self.direction_buttons.items():
            b.setChecked(key == self.feature.params.get("direction", "both"))

    def _choose_source(self, key: str) -> None:
        if self.feature is None or self.feature.kind != "trajectories":
            return
        p = self.feature.params
        changed = key != (p.get("source") or "faces")
        p["source"] = key
        if key == "line" and not p.get("line") and self._bounds is not None:
            b = np.array(self._bounds, dtype=float).reshape(3, 2)     # Vorschlag: längs durch die Mitte
            axis = int(np.argmax(b[:, 1] - b[:, 0]))
            start, end = b.mean(axis=1), b.mean(axis=1)
            start[axis] = b[axis, 0] + 0.05 * (b[axis, 1] - b[axis, 0])
            end[axis] = b[axis, 1] - 0.05 * (b[axis, 1] - b[axis, 0])
            p["line"] = [[round(float(v), 6) for v in start], [round(float(v), 6) for v in end]]
        self._show_seeds()
        self._show_rows()
        if changed:
            self.changed.emit()

    def _show_seeds(self) -> None:
        """Gewählte Art der Startpunkte, Punktliste und Linie anzeigen."""
        p = self.feature.params
        for key, b in self.seed_buttons.items():
            b.setChecked(key == (p.get("source") or "faces"))
        self.points_list.clear()
        for point in p.get("points") or []:
            self.points_list.addItem(" · ".join(f"{axis} {1000 * v:.1f}" for axis, v in zip("xyz", point)))
        line = p.get("line") or [None, None]
        for fields, end in zip(self.line_fields, line):
            for w, value in zip(fields, end if end is not None else (0.0, 0.0, 0.0)):
                w.blockSignals(True)
                w.setValue(1000 * float(value))
                w.blockSignals(False)

    def _add_point(self, point) -> None:
        if self.feature is None:
            return
        p = self.feature.params
        p["points"] = list(p.get("points") or []) + [[round(float(v), 6) for v in point]]
        self._show_seeds()
        self.points_list.setCurrentRow(self.points_list.count() - 1)
        self.changed.emit()

    def _remove_point(self) -> None:
        row = self.points_list.currentRow()
        points = list(self.feature.params.get("points") or []) if self.feature is not None else []
        if not points:
            return
        del points[row if 0 <= row < len(points) else -1]
        self.feature.params["points"] = points
        self._show_seeds()
        self.changed.emit()

    def _on_line(self, end: int) -> None:
        if self._loading or self.feature is None:
            return
        self.feature.params["line"] = [[w.value() / 1000 for w in fields] for fields in self.line_fields]
        self.changed.emit()

    def _on_all_faces(self, everything: bool) -> None:
        if self._loading or self.feature is None:
            return
        self._show_areas(not everything)
        self._commit()

    def wants_face(self) -> bool:
        """Wählt ein Doppelklick in der Grafik gerade Flächen aus?"""
        if self.feature is not None and self.feature.kind == "trajectories" \
                and (self.feature.params.get("source") or "faces") != "faces":
            return False                             # Startpunkt: die sichtbare Stelle, nicht die Modellhülle
        return self.feature is not None and self.feature.kind in ("surface", "trajectories", "area")

    def take_point(self, point) -> bool:
        """Doppelklick in der Grafik: Stelle oder Fläche für das offene Objekt. False: hier nicht gebraucht."""
        if self.feature is None or self.feature.kind not in ("surface", "trajectories"):
            return self.parameter.take_point(point)
        source = self.feature.params.get("source") or "faces"
        if self.feature.kind == "trajectories" and source == "points":
            self._add_point(point)
            return True
        if self.feature.kind == "trajectories" and source == "line":
            for w, value in zip(self.line_fields[self._next_end], point):
                w.blockSignals(True)
                w.setValue(1000 * float(value))
                w.blockSignals(False)
            self._on_line(self._next_end)
            self._next_end = 1 - self._next_end
            return True
        ctx = self.parameter.context()
        area = ctx.area_at(point) if ctx is not None else None
        if area is None:
            return False
        if self.all_faces.isChecked():               # aus „alle“ wird genau diese
            self._fill_areas([])
            self.all_faces.blockSignals(True)
            self.all_faces.setChecked(False)
            self.all_faces.blockSignals(False)
            self._show_areas(True)
        return self.areas.toggle(area.key)

    # ------------------------------------------------------------- Lage der Schnittebene
    def _axis(self):
        return cut_axis(self.orientation.currentData(), self._bounds)

    def _show_position(self) -> None:
        """Schieber und Koordinate auf die genaue Lage stellen."""
        axis = self._axis()
        for w in (self.position, self.place):
            w.blockSignals(True)
        self.position.setValue(int(round(100 * self._position)))
        orientation = self.orientation.currentData()
        if axis is not None:
            i, lo, hi = axis                   # Bezugsebene durch den Ursprung: der Versatz ist die Koordinate
            self.place.setPrefix("xyz"[i] + " = " if orientation == "long" else "")
            self.place.setRange(1000 * lo, 1000 * hi)
            self.place.setValue(1000 * (lo + self._position * (hi - lo)))
        for w in (self.position, self.place):
            w.blockSignals(False)
        self.position_label.setText(f"{self.position.value()} %")
        is_cut = self.feature.kind == "cut"
        on_face = is_cut and orientation == "face"
        self._rows.set_label("place", "Koordinate" if orientation == "long" else "Versatz")
        self._rows.set_label("pos_row", "Lage" if orientation == "flow" else "")
        self._form_of[self.place].setRowVisible(self.place, axis is not None and is_cut)
        self._form_of[self._pos_row].setRowVisible(self._pos_row, is_cut and not on_face)
        self._form_of[self.offset].setRowVisible(self.offset, on_face)
        self._form_of[self.offset_slider].setRowVisible(self.offset_slider, on_face)
        self._form_of[self.face_btn].setRowVisible(self.face_btn, on_face)
        self._sync_select()
        self._sync_offset_slider()

    def _sync_select(self) -> None:
        """Angehakt ist, was gewählt ist – nicht das Warten auf den Klick (Esc in der Grafik bricht es ab)."""
        on_face = self.orientation.currentData() == "face"
        self.select_plane.setChecked(not on_face)
        self.select_face.setChecked(on_face)

    def _choose_face(self) -> None:
        self._sync_select()
        if self.feature is not None and self.feature.kind == "cut":
            self.face_requested.emit()

    def _choose_plane(self) -> None:
        self.face_cancelled.emit()
        if self.orientation.currentData() == "face":
            self.orientation.setCurrentIndex(self.orientation.findData(self._last_plane))
        self._sync_select()

    def _sync_offset_slider(self) -> None:
        """Schieber von der Fläche bis zum gegenüberliegenden Rand des Modells."""
        p, span = self.feature.params, None
        if p.get("face_origin") and p.get("face_normal") and self._bounds is not None:
            corners = np.array(list(itertools.product(*np.reshape(self._bounds, (3, 2)))), dtype=float)
            normal = np.asarray(p["face_normal"], dtype=float)
            along = 1000 * (corners - np.asarray(p["face_origin"], dtype=float)) @ normal / np.linalg.norm(normal)
            lo = float(min(0.0, along.min(), self.offset.value()))
            hi = float(max(0.0, along.max(), self.offset.value()))
            span = (lo, hi) if hi > lo else None
        self._offset_span = span
        self.offset_slider.setEnabled(span is not None)
        if span is not None:
            self.offset_slider.blockSignals(True)
            self.offset_slider.setValue(int(round(1000 * (self.offset.value() - span[0]) / (span[1] - span[0]))))
            self.offset_slider.blockSignals(False)

    def _on_offset_slider(self, step: int) -> None:
        if self._loading or self.feature is None or self._offset_span is None:
            return
        lo, hi = self._offset_span
        self.offset.blockSignals(True)
        self.offset.setValue(lo + step / 1000 * (hi - lo))
        self.offset.blockSignals(False)
        if not self.offset_slider.isSliderDown():
            self._commit()

    def _on_position(self, percent: int) -> None:
        if self._loading or self.feature is None:
            return
        self._position = percent / 100.0
        self._show_position()

    def _on_place(self, mm: float) -> None:
        axis = self._axis()
        if self._loading or self.feature is None or axis is None or axis[2] <= axis[1]:
            return
        self._position = min(1.0, max(0.0, (mm / 1000 - axis[1]) / (axis[2] - axis[1])))
        self._show_position()
        self._commit()

    def _on_fixed(self, on: bool) -> None:
        self.clim_min.setEnabled(on)
        self.clim_max.setEnabled(on)
        if on and self.feature is not None:      # mit dem Wertebereich der Größe vorbelegen
            rng = self._ranges.get(self.feature.params.get("field"))
            if rng:
                for w, v in ((self.clim_min, rng[0]), (self.clim_max, rng[1])):
                    w.blockSignals(True)
                    w.setValue(v)
                    w.blockSignals(False)
        self._commit()
