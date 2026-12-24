"""Aufbau der Eigenschaftenseite einer Darstellung wie in SolidWorks Flow Simulation: je Art eigene Gruppen mit
Flows Namen und in Flows Reihenfolge. Jedes Feld gibt es nur einmal; beim Wechsel der Art ziehen seine Zeilen um."""

from __future__ import annotations

from PySide6.QtWidgets import QFormLayout, QLabel, QVBoxLayout, QWidget

from cfd_studio.ui.property_manager import CollapsibleGroup

# alle Gruppen in der Reihenfolge, in der sie auf der Seite liegen
GROUPS = ("Auswahl", "Startpunkte", "Anzeige", "Darstellung", "Erscheinungsbild", "Zwangsbedingungen", "Konturen",
          "Isolinien", "Vektoren", "Stromlinien", "Optionen", "Bereichsausschnitt")
COLLAPSED = ("Optionen", "Bereichsausschnitt")          # wie in Flow zunächst zugeklappt
# Gruppen, die nur erscheinen, wenn die zugehörige Anzeige eingeschaltet ist
SWITCHED = {"Isolinien": "isolines", "Vektoren": "vectors", "Stromlinien": "streamlines"}
# Felder des Bereichsausschnitts (Reihenfolge wie in Flow: erst „max“) und ihr Platz in ``params["crop"]``
CROP_SIDES = (("X max", 1), ("X min", 0), ("Y max", 3), ("Y min", 2), ("Z max", 5), ("Z min", 4))
_CROP = tuple(f"crop_{i}" for _label, i in CROP_SIDES) + ("crop_reset",)
_SCALE = ("field", "levels_row", "own_scales", "fixed", "clim_row")

PLAN = {
    "cut": (("Auswahl", ("region", "select_row", "orientation", "face_btn", "place", "pos_row", "offset", "offset_slider")),
            ("Anzeige", ("layer_row",)),
            ("Konturen", _SCALE + ("profile", "profile_height")),
            ("Isolinien", ("iso_count",)),
            ("Vektoren", ("vector_spacing", "vector_min", "vector_max")),
            ("Stromlinien", ("stream_count",)),
            ("Optionen", ("opacity",)),
            ("Bereichsausschnitt", _CROP)),
    "surface": (("Auswahl", ("areas", "all_faces")),
                ("Anzeige", ("layer_row",)),
                ("Konturen", _SCALE),
                ("Isolinien", ("iso_count",)),
                ("Vektoren", ("vector_spacing", "vector_min", "vector_max")),
                ("Stromlinien", ("stream_count",)),
                ("Optionen", ("opacity",)),
                ("Bereichsausschnitt", _CROP)),
    "trajectories": (("Startpunkte", ("source_row", "areas", "all_faces", "points_box", "line_box", "mesh_based",
                                      "count", "spacing")),
                     ("Erscheinungsbild", ("path_style", "width", "arrows", "path_color") + _SCALE + ("opacity",)),
                     ("Zwangsbedingungen", ("direction", "max_length", "max_time")),
                     ("Bereichsausschnitt", _CROP)),
    "iso": (("Auswahl", ("field",)),
            ("Darstellung", ("value", "second", "value2", "color_field", "grid", "opacity"))),
}


class GroupedRows:
    """Die Zeilen der Seite in einklappbaren Gruppen. ``rows``: (Name, Beschriftung oder None für die ganze
    Breite, Feld). ``form_of`` nennt zu jedem Feld das Formular, in dem es gerade liegt."""

    def __init__(self, layout: QVBoxLayout, rows: list[tuple[str, str | None, QWidget]]):
        self.groups: dict[str, CollapsibleGroup] = {}
        self._forms: dict[str, QFormLayout] = {}
        for title in GROUPS:
            group = CollapsibleGroup(title)
            form = QFormLayout()
            group.content.addLayout(form)
            if title in COLLAPSED:
                group.set_expanded(False)
            layout.addWidget(group)
            self.groups[title], self._forms[title] = group, form
        self.widgets = {name: widget for name, _label, widget in rows}
        self._labels = {name: None if text is None else QLabel(text) for name, text, _widget in rows}
        self._home: dict[str, str] = {}
        for plan in PLAN.values():
            for title, names in plan:
                for name in names:
                    self._home.setdefault(name, title)
        self.form_of: dict[QWidget, QFormLayout] = {}
        self.arrange("cut")

    def arrange(self, kind: str) -> None:
        """Zeilen für diese Art verteilen; alle übrigen liegen unsichtbar in ihrer Stammgruppe."""
        for form in self._forms.values():
            while form.rowCount():
                form.takeRow(0)
        placed = set()
        for title, names in PLAN[kind]:
            for name in names:
                self._add(title, name)
                placed.add(name)
        for name in self.widgets:
            if name not in placed:
                self._add(self._home[name], name)
                self._forms[self._home[name]].setRowVisible(self.widgets[name], False)

    def _add(self, title: str, name: str) -> None:
        form, widget, label = self._forms[title], self.widgets[name], self._labels[name]
        if label is None:
            form.addRow(widget)
        else:
            form.addRow(label, widget)
        form.setRowVisible(widget, True)
        self.form_of[widget] = form

    def set_label(self, name: str, text: str) -> None:
        if self._labels[name] is not None:
            self._labels[name].setText(text)

    def show_groups(self, kind: str | None, layers: tuple[str, ...] = ()) -> None:
        """Gruppen dieser Art zeigen (None: keine, z. B. bei Ergebnisparametern)."""
        wanted = {title for title, _names in PLAN.get(kind, ())}
        for title, group in self.groups.items():
            group.setVisible(title in wanted and (title not in SWITCHED or SWITCHED[title] in layers))
