"""3D-Ansicht: Geometrievorschau, Netz und Ergebnisse (PyVista in Qt).

Interaktiv über ``pyvistaqt.QtInteractor`` (drehen, verschieben, zoomen).
Steht kein OpenGL-Fenster zur Verfügung (ältere Grafiktreiber, Fernzugriff,
automatische Tests), zeigt das Panel stattdessen ein offscreen gerendertes
Bild derselben Szene. Mit ``CFDSTUDIO_3D=static`` lässt sich der Bildmodus
erzwingen.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QPoint, Qt, Signal, QTimer
from PySide6.QtGui import QAction, QActionGroup, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel, QMenu, QMessageBox, QSizePolicy,
    QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from cfd_studio.ui.mouse_style import (
    CLICK_TOLERANCE, MouseOptions, camera_state, fit_view, model_center, restore_camera, rotate_about, set_projection,
    view_along, view_vectors,
)
from cfd_studio.ui.overlays import ColorbarOverlay

# Kontextmenü „Farbe nach“: Kategorie → Felder (nur die, die das Ergebnis tatsächlich enthält)
COLOR_CATEGORIES = (
    ("Druck", ("p_pa", "p_total", "p_abs")),
    ("Geschwindigkeit", ("U_mag", "U_z", "vx", "vy", "vz", "vorticity")),
    ("Temperatur", ("T", "wallHeatFlux")),
    ("Turbulenz", ("k", "nut")),
)

try:  # PyVista ist optional – ohne sie bleibt die Oberfläche nutzbar
    import pyvista as pv

    from cfd_studio.postprocessing import visualization as vis
except ImportError:  # pragma: no cover
    pv = None
    vis = None

MODE_NONE, MODE_GEOMETRY, MODE_MESH, MODE_RESULT = "none", "geometry", "mesh", "result"
MODE_CUSTOM = "custom"      # beliebige Szene (z. B. Bereiche einer Baugruppe)


def probe_text(datasets: list, point) -> str:
    """Werte der Ergebnisgrößen am Punkt (nächstgelegener Bereich, der den Punkt enthält)."""
    import numpy as np

    if vis is None:
        return ""
    pt = pv.PolyData(np.asarray(point, dtype=float).reshape(1, 3))
    for data in datasets:
        probe = pt.sample(data.internal)
        if not bool(np.asarray(probe["vtkValidPointMask"])[0]):
            continue
        parts = []
        for key in ("U_mag", "p_pa", "T", "k"):
            if key in probe.point_data:
                info = vis.FIELDS[key]
                parts.append(f"{info.label.replace(' |U|', '')} {float(probe[key][0]):.4g} {info.unit}")
        x, y, z = (np.asarray(point, dtype=float) * 1000)
        return f"Punkt ({x:.1f}; {y:.1f}; {z:.1f}) mm: " + " · ".join(parts)
    return ""


def pick_position(renderer, x: int, y: int, outline: bool = False, flatten: bool = False):
    """Weltpunkt der vordersten Fläche unter der Bildschirmposition (oder ``None``). Die durchscheinende
    Modellhülle zählt nur mit ``outline`` oder wenn sonst nichts getroffen wird. ``flatten``: auf einem
    ausgelenkten 3D-Profil die zugehörige Stelle in der Schnittebene (dort gelten die Werte)."""
    import numpy as np
    import vtk

    from cfd_studio.postprocessing.features import FLAT, OUTLINE

    hull = [a for n, a in renderer.actors.items() if n.startswith(OUTLINE)]

    def pick():
        picker = vtk.vtkCellPicker()
        picker.SetTolerance(0.0005)
        if not (picker.Pick(x, y, 0, renderer) and picker.GetCellId() >= 0):
            return None
        at = picker.GetPickPosition()
        data = picker.GetDataSet() if flatten else None
        plane = data.GetFieldData().GetArray(FLAT) if data is not None else None
        if plane is None:
            return at
        origin, normal = np.reshape([plane.GetValue(i) for i in range(6)], (2, 3))
        return tuple(np.asarray(at) - np.dot(np.asarray(at) - origin, normal) * normal)

    hit = None if outline else pick()
    if hit is None and (hull or outline):
        for a in hull:
            a.SetPickable(True)
        try:
            hit = pick()
        finally:
            for a in hull:
                a.SetPickable(False)
    return hit


def _legend_html(entries: list[tuple[str, str]]) -> str:
    return "&nbsp;&nbsp;".join(
        f'<span style="color:{c}; font-size:14pt;">■</span>&nbsp;{n}' for n, c in entries
    )


AXES = (0.16, 0.24)          # Anteil der Grafik, den das Achsenkreuz unten links einnimmt


def axes_viewport(view: tuple[int, int], bar: tuple[int, int] | None) -> tuple[float, float, float, float]:
    """Platz des Achsenkreuzes: unten links, in niedriger Grafik rechts neben der Farbskala.
    ``view``: Breite und Höhe der Grafik, ``bar``: rechter und unterer Rand der Farbskala darin (Pixel)."""
    w, h = max(view[0], 1), max(view[1], 1)
    x = min(bar[0] / w, 1 - AXES[0]) if bar is not None and bar[1] > (1 - AXES[1]) * h else 0.0
    return x, 0.0, x + AXES[0], AXES[1]


def add_axes(plotter) -> None:
    """Koordinatensystem unten links (x rot, y grün, z blau) – dreht mit der Ansicht; nur einmal anlegen."""
    try:
        if getattr(plotter.renderer, "axes_widget", None) is None:
            plotter.add_axes(line_width=4, labels_off=False, color="black", interactive=False,
                            viewport=(0.0, 0.0, *AXES))
        elif not plotter.renderer.axes_widget.GetEnabled():
            plotter.renderer.axes_widget.EnabledOn()
    except Exception:  # noqa: BLE001 – Darstellung ohne Achsen
        pass


class View3DPanel(QWidget):
    face_picked = Signal(int)          # Doppelklick auf eine Geometriefläche
    point_probed = Signal(str)         # Doppelklick im Ergebnis: Werte am Punkt (Text)
    point_picked = Signal(object)      # Doppelklick im Ergebnis: Stelle in m
    snapshot_requested = Signal()      # „Für Bericht festhalten“
    field_chosen = Signal(str, str)    # andere Größe gewählt: (neu, bisher)
    scale_shown = Signal()             # Farbskala nach dem Zeichnen gesetzt oder ausgeblendet
    flow_stopped = Signal()            # Stromlinien-Animation von selbst oder beim Speichern beendet

    def __init__(self, parent=None, static: bool = False, mouse: str = "solidworks", mouse_opts=None):
        super().__init__(parent)
        self.mouse = mouse            # solidworks | vtk (Maussteuerung)
        self.mouse_opts = mouse_opts  # mouse_style.MouseOptions (None = Standard)
        self._mouse_style = None
        self.loose_fit = False        # Film: rundum Platz lassen statt formatfüllend einzupassen
        self.navigation = None        # Fensterteil der Maussteuerung (ui.view_navigation), mit dem Plotter angelegt
        self.mode = MODE_NONE
        self.data = None            # Ergebnis
        self.extra_data: list = []  # weitere Fluidbereiche (Wärmetauscher)
        self.parameter_context: Callable = lambda: None     # Bereiche und Modellflächen für Ergebnisparameter
        self.wants_face = lambda: False           # True: Doppelklick wählt eine Fläche, auch auf der Modellhülle
        self.mesh_data = None       # Netz
        self.surface = None         # Geometrievorschau
        self.domain_box: tuple | None = None        # Quader des Rechengebiets (Geometrie- und Netzansicht)
        self.base_grid = None                       # Linien des Basisnetzes („Basisnetz anzeigen“)
        self.highlight: int | None = None
        self.last_face: int | None = None           # zuletzt angeklickte Modellfläche
        self.refinements: tuple = ()
        self.selected_refinement: int | None = None
        self.plotter = None
        self.features = None        # Liste von ResultFeature (Ergebnis-Objekte); None = Schnellansicht
        self.feature_notes: list[str] = []
        self._camera_view = "iso"   # Standardansicht nach dem Laden
        self._keep_camera = False
        self._user_camera = False   # Standardansicht vom Anwender gewählt (gilt auch für Geometrie/Netz)
        self._pixmap: QPixmap | None = None
        self._static = static or os.environ.get("CFDSTUDIO_3D", "").lower() == "static"
        self._tmpdir = tempfile.TemporaryDirectory(prefix="cfdstudio3d_")

        layout = QVBoxLayout(self)
        layout.setSpacing(4)
        layout.addLayout(self._build_toolbar())
        from cfd_studio.ui.result_probe import ResultProbe

        self.probe = ResultProbe(self)               # Sonde, Min/Max, Transparenz (Ergebnisse)
        layout.addWidget(self.probe.bar)
        from cfd_studio.ui.box_tools import BoxTools
        from cfd_studio.ui.cut_tools import CutTools

        self.cuts = CutTools(self)                   # Schnittebene auf Fläche legen und ziehen
        self.boxes = BoxTools(self)                  # Quader eines lokalen Netzes ziehen
        self.callouts: dict = {}                    # Fahnen: Flächennummer → (Text, Art, hervorgehoben)
        self.field_source: Callable[[], list] = self._available_fields      # Größen für die Farbskala
        self._adopted = False                       # Skala dieser Zeichnung stammt aus der Szene
        self.colorbars: list[ColorbarOverlay] = []       # eine Farbskala je gezeigter Größe, links oben
        self.colorbar = self._add_colorbar()
        self.iteration_label = QLabel(self)          # „Iteration = 56“ oben links in der Grafik, wie in Flow
        self.iteration_label.setStyleSheet("color: #1c1c1c; background: transparent; font-size: 10pt;")
        self.iteration_label.hide()

        # Ergebnis-Steuerung
        self.result_bar = QWidget()
        rb = QVBoxLayout(self.result_bar)
        rb.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.view = QComboBox()
        self.field = QComboBox()
        self.auto_scale = QCheckBox("Achse auto")
        self.auto_scale.setChecked(True)
        self.scale = QSpinBox()
        self.scale.setRange(1, 500)
        self.scale.setPrefix("1:")
        self.scale.setToolTip("Stauchung der Rohrachse für die Darstellung (nur gerades Rohr)")
        self.scale.setEnabled(False)
        self.position = QSlider(Qt.Horizontal)
        self.position.setRange(0, 100)
        self.position.setValue(50)
        self.position.setToolTip("Querschnitt: Lage entlang der Strömung · Längsschnitt/Vektoren: "
                                 "Ebene quer verschieben (Mitte = 50 %) · Isofläche: Wert zwischen Min. und Max.")
        self.view.setMinimumWidth(230)
        self.field.setMinimumWidth(260)
        self.position.setMinimumWidth(160)
        for w in (QLabel("Ansicht"), self.view, QLabel("Größe"), self.field):
            bar.addWidget(w)
        bar.addStretch()
        bar2 = QHBoxLayout()
        self.fixed_clim = QCheckBox("Feste Farbskala")
        self.fixed_clim.setToolTip("Gleiche Farbskala für mehrere Bilder/Läufe (Vergleich)")
        self.clim_min = QDoubleSpinBox()
        self.clim_max = QDoubleSpinBox()
        for w in (self.clim_min, self.clim_max):
            w.setRange(-1e9, 1e9)
            w.setDecimals(4)
            w.setKeyboardTracking(False)
            w.setEnabled(False)
            w.setMinimumWidth(95)
        for w in (self.auto_scale, self.scale, QLabel("Schnitt bei"), self.position, self.fixed_clim,
                  self.clim_min, QLabel("…"), self.clim_max):
            bar2.addWidget(w)
        bar2.addStretch()
        rb.addLayout(bar)
        rb.addLayout(bar2)
        layout.addWidget(self.result_bar)

        # Netz-Steuerung
        self.mesh_bar = QWidget()
        mb = QHBoxLayout(self.mesh_bar)
        mb.setContentsMargins(0, 0, 0, 0)
        self.mesh_position = QSlider(Qt.Horizontal)
        self.mesh_position.setRange(0, 100)
        self.mesh_position.setValue(50)
        self.mesh_position.setMinimumWidth(200)
        self.mesh_orientation = QComboBox()
        self.mesh_orientation.addItem("Längsschnitt", "longitudinal")
        self.mesh_orientation.addItem("Querschnitt (Grenzschicht)", "cross")
        self.mesh_color = QComboBox()
        self.mesh_color.addItem("Zelltyp", "cell_type")
        self.mesh_color.addItem("Verfeinerungsstufe", "refine_level")
        mb.addWidget(QLabel("Netzschnitt"))
        mb.addWidget(self.mesh_orientation)
        mb.addWidget(QLabel("Färbung"))
        mb.addWidget(self.mesh_color)
        mb.addWidget(QLabel("Lage"))
        mb.addWidget(self.mesh_position)
        mb.addStretch()
        layout.addWidget(self.mesh_bar)

        # Geometrie: Schnitt, um innere Flächen zu sehen und per Doppelklick zu wählen
        self.section_bar = QWidget()
        sb = QHBoxLayout(self.section_bar)
        sb.setContentsMargins(0, 0, 0, 0)
        self.section_axis = QComboBox()
        for a in ("x", "y", "z"):
            self.section_axis.addItem(f"Ebene ⟂ {a}", a)
        self.section_pos = QSlider(Qt.Horizontal)
        self.section_pos.setRange(0, 100)
        self.section_pos.setValue(50)
        self.section_pos.setMinimumWidth(180)
        self.section_flip = QCheckBox("Seite wechseln")
        for w in (QLabel("Schnitt"), self.section_axis, QLabel("Lage"), self.section_pos, self.section_flip):
            sb.addWidget(w)
        sb.addStretch()
        self.section_on.toggled.connect(self._on_section)
        self.section_axis.currentIndexChanged.connect(self._on_section)
        self.section_flip.toggled.connect(self._on_section)
        self.section_pos.valueChanged.connect(self._on_section)
        layout.addWidget(self.section_bar)

        bottom = QHBoxLayout()
        self.title = QLabel()
        self.title.setStyleSheet("font-weight: 600;")
        self.title.setWordWrap(True)
        bottom.addWidget(self.title, 1)
        self.legend = QLabel()
        bottom.addWidget(self.legend)

        self.message = QLabel("Noch keine Geometrie importiert.\n\nZum Ausprobieren: Hilfe → Beispielprojekt öffnen (90°-Rohrbogen).")
        self.message.setAlignment(Qt.AlignCenter)
        self.message.setWordWrap(True)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setMinimumSize(200, 150)
        self.image.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.image.hide()
        layout.addWidget(self.message, 1)
        layout.addWidget(self.image, 1)
        self._view_layout = layout
        self._bottom_layout = bottom
        layout.addLayout(bottom)

        if vis is not None:
            for v, label in vis.VIEW_LABELS.items():
                self.view.addItem(label, v.value)
        else:
            self.message.setText("PyVista ist nicht installiert – 3D-Ansicht nicht verfügbar.")

        self.view.currentIndexChanged.connect(self._on_view_changed)
        self.field.currentIndexChanged.connect(self._on_field_changed)
        self.fixed_clim.toggled.connect(self._on_fixed_clim)
        self.clim_min.valueChanged.connect(self.render)
        self.clim_max.valueChanged.connect(self.render)
        self.auto_scale.toggled.connect(self._on_auto_scale)
        self.scale.valueChanged.connect(self.render)
        self.position.sliderReleased.connect(self.render)
        self.position.valueChanged.connect(lambda: None if self.position.isSliderDown() else self.render())
        self.mesh_position.sliderReleased.connect(self.render)
        self.mesh_orientation.currentIndexChanged.connect(self.render)
        self.mesh_color.currentIndexChanged.connect(self._on_mesh_color)
        self.mesh_position.valueChanged.connect(
            lambda: None if self.mesh_position.isSliderDown() else self.render())
        self._set_mode(MODE_NONE)

    def _build_toolbar(self) -> QHBoxLayout:
        """Ansichtsleiste oben mittig: Einpassen, Ansichten, Schnitt, Kanten, Fahnen, Bild. Es stehen nur die
        Knöpfe da, die zur gezeigten Darstellung passen."""
        from cfd_studio.ui.view_toolbar import ViewToolbar

        t = self.toolbar = ViewToolbar()
        self.fit_btn = t.add_button("fit", "Einpassen", "ganzes Modell zeigen, Blickrichtung bleibt (F)", self.fit)
        self.area_btn = t.add_button("zoom_area", "Ausschnitt vergrößern", "Rechteck mit der linken Taste aufziehen",
                                     lambda: self._on_area_zoom(), checkable=True)
        self.previous_btn = t.add_button("view_previous", "Vorherige Ansicht", "Drehen und Zoomen zurücknehmen "
                                         "(Strg+Umschalt+Z)", lambda: self.navigation and
                                         self.navigation.previous_view())
        self.view_buttons = {}
        for key, label, tip in (("iso", "Isometrisch", "Blick schräg von oben (Strg+7)"),
                                ("front", "Vorne", "Strg+1"), ("top", "Oben", "Strg+5"),
                                ("right", "Rechts", "Strg+4")):
            self.view_buttons[key] = t.add_button(f"view_{key}", label, tip, lambda k=key: self.set_camera(k))
        t.add_separator()
        self.section_on = t.add_button("cut", "Schnittansicht", "Modell aufschneiden, innere Flächen (Rippen, "
                                       "Kanalwände, Kontakte) werden sichtbar und wählbar", checkable=True)
        self.edges_btn = t.add_button("edges", "Modellkanten", "ein- oder ausblenden", lambda: self.render(),
                                      checkable=True, checked=True)
        self.callouts_btn = t.add_button("callout", "Fahnen", "Werte der Randbedingungen am Modell zeigen",
                                         lambda: self.render(), checkable=True, checked=True)
        self.model_btn = t.add_button("geometry", "Modell", "Umriss des Modells im Ergebnis ein- oder ausblenden",
                                      lambda: self.render(), checkable=True, checked=True)
        self.options_btn = t.add_button("options", "Darstellung einstellen", "Lage, Größe und Färbung",
                                        lambda: self._update_bars(), checkable=True)
        self._middle_separator = t.add_separator()
        self.save_btn = t.add_button("image", "Bild speichern", "aktuelle Ansicht als PNG",
                                     lambda: self.save_image())
        self.snapshot_btn = t.add_button("report", "Für Bericht festhalten", "Standbild der aktuellen Darstellung, "
                                         "erscheint im PDF-Bericht des angezeigten Laufs",
                                         self.snapshot_requested.emit)
        self.snapshot_btn.hide()
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(t)
        row.addStretch()
        return row

    def _update_bars(self) -> None:
        """Knöpfe und aufgeklappte Regler zur Betriebsart; ohne Auswahl belegen die Regler keinen Platz."""
        geometry, quick = self.mode == MODE_GEOMETRY, self.mode == MODE_RESULT and self.features is None
        for b in (self.section_on, self.edges_btn, self.callouts_btn):
            b.setVisible(geometry)
        self.model_btn.setVisible(self.mode == MODE_RESULT and self.features is not None)
        self.options_btn.setVisible(quick or self.mode == MODE_MESH)
        self._middle_separator.setVisible(self.mode != MODE_NONE)       # sonst zwei Striche nebeneinander
        opened = self.options_btn.isChecked()
        self.result_bar.setVisible(quick and opened)
        self.mesh_bar.setVisible(self.mode == MODE_MESH and opened)
        self.section_bar.setVisible(geometry and self.section_on.isChecked())
        if hasattr(self, "probe"):
            self.probe.update_bars(self.mode == MODE_RESULT)
        if hasattr(self, "cuts"):
            self.cuts.update_bars(self.mode == MODE_RESULT and self.features is not None)
        for b in (self.fit_btn, self.save_btn, *self.view_buttons.values()):
            b.setEnabled(self.mode != MODE_NONE)
        for b in (self.area_btn, self.previous_btn):         # nur im bedienbaren Fenster, nicht im Bildmodus
            b.setVisible(not self._static)
            b.setEnabled(self.mode != MODE_NONE)

    # ------------------------------------------------------------ Betriebsarten
    @property
    def interactive(self) -> bool:
        return self.plotter is not None

    def _set_mode(self, mode: str) -> None:
        # Ansicht (Drehung, Zoom) bleibt beim Ändern von Einstellungen und beim Wechsel
        # Geometrie ↔ Netz ↔ Ergebnis erhalten; zurückgesetzt nur ohne Inhalt und für die
        # Schnellansicht mit gestreckter Achse (andere Koordinaten)
        legacy = (mode == MODE_RESULT and self.features is None) != (
            self.mode == MODE_RESULT and self.features is None)
        if mode != self.mode and (mode == MODE_NONE or legacy):
            self._keep_camera = False
            self._user_camera = False
        self.mode = mode
        self.ensure_mouse()
        self._update_bars()
        self._update_iteration()
        if vis is not None:
            legends = {
                MODE_GEOMETRY: list(zip(vis.ROLE_NAMES, vis.ROLE_COLORS)) + [
                    ("Auswahl", "#ffd400"), ("Lokales Netz", vis.REFINE_COLOR)],
                MODE_MESH: (list(zip(vis.LEVEL_NAMES, vis.LEVEL_COLORS))
                            if self.mesh_color.currentData() == "refine_level"
                            else list(zip(vis.CELL_TYPE_NAMES[:3], vis.CELL_TYPE_COLORS[:3]))),
            }
            self.legend.setText(_legend_html(legends.get(mode, [])))
        self._update_title()

    def set_caption(self, text: str) -> None:
        """Kurzinfo zum geladenen Ergebnis (Lauf und Kernwerte) in der Titelzeile."""
        self.caption = text
        self._update_title()

    def _update_title(self) -> None:
        base = {MODE_GEOMETRY: "Geometrie", MODE_MESH: "Netz", MODE_RESULT: "Ergebnis",
                MODE_CUSTOM: getattr(self, "_custom_title", "")}.get(self.mode, "")
        cap = getattr(self, "caption", "")
        self.title.setText(f"{base} – {cap}" if base and cap and self.mode == MODE_RESULT else base)

    def _ensure_plotter(self) -> None:
        if self.plotter is not None or self._static or vis is None:
            return
        try:
            from pyvistaqt import QtInteractor

            self.plotter = QtInteractor(self)
            from cfd_studio.ui import theme
            theme.style_plotter(self.plotter)
            self.plotter.interactor.customContextMenuRequested.connect(self._show_context_menu)
            from cfd_studio.ui.view_navigation import Navigation

            self.navigation = Navigation(self)
            self.navigation.attach()
            self.plotter.interactor.installEventFilter(self.cuts)     # zuletzt installiert = zuerst gefragt
            self.plotter.interactor.installEventFilter(self.boxes)
            self._view_layout.insertWidget(self._view_layout.indexOf(self.image), self.plotter.interactor, 1)
            try:   # Doppelklick im Ergebnis: Werte am Punkt
                self.plotter.track_click_position(callback=self._on_double_click, side="left", double=True)
            except Exception:  # noqa: BLE001 – ältere PyVista-Versionen
                pass
            try:   # einfacher Klick (ohne Ziehen) in der Geometrie: Fläche wählen
                iren = self.plotter.iren.interactor
                iren.AddObserver("LeftButtonPressEvent", self._on_press, 10.0)
                iren.AddObserver("LeftButtonReleaseEvent", self._on_release, 10.0)
                iren.AddObserver("MouseMoveEvent", self.probe.on_move)
            except Exception:  # noqa: BLE001
                pass
            self.set_mouse(self.mouse)
        except Exception:  # noqa: BLE001 – ohne OpenGL auf Bildmodus ausweichen
            self.plotter = None
            self._static = True

    def clear(self, text: str = "Noch keine Geometrie importiert.\n\nZum Ausprobieren: "
                                "Hilfe → Beispielprojekt öffnen (90°-Rohrbogen).") -> None:
        self.data = self.mesh_data = self.surface = None
        self.probe.forget()
        if self.plotter is not None:
            self.plotter.clear()
        self.image.hide()
        self._pixmap = None
        self._hide_colorbars()        # Farbskala und Titel der vorigen Darstellung nicht neben der Meldung stehen lassen
        self.caption = ""
        self.message.setText(text)
        self.message.show()
        self._set_mode(MODE_NONE)
        self.scale_shown.emit()

    def section(self):
        """Aktueller Schnitt (Achse 0…2, Lage 0…1, Seite wechseln) oder None."""
        if not self.section_on.isChecked():
            return None
        return (self.section_axis.currentIndex(), self.section_pos.value() / 100.0, self.section_flip.isChecked())

    def _on_section(self, *_args) -> None:
        self._update_bars()
        if self.mode == MODE_GEOMETRY:
            self._keep_camera = True
            self.render()

    def show_geometry(self, surface, highlight: int | None = None, refinements=(),
                      selected_refinement: int | None = None, extra_surfaces: tuple = (),
                      labels: dict | None = None, callouts: dict | None = None, overlays: tuple = (),
                      ghost: bool = False) -> None:
        if vis is None:
            return
        self.overlays, self.ghost = tuple(overlays), ghost
        self.labels = labels
        self.callouts = dict(callouts or {})
        self.extra_surfaces = tuple(extra_surfaces)
        if surface is not self.surface:          # neue Geometrie: Ansicht neu einpassen
            if self.surface is not None:
                self.probe.forget()
            self.last_face = None
            self._keep_camera = False
            self._user_camera = False
        self.surface = surface
        self.highlight = highlight
        self.refinements = tuple(refinements)
        self.selected_refinement = selected_refinement
        self._set_mode(MODE_GEOMETRY)
        self._ensure_plotter()
        self.render()

    def set_domain_box(self, bounds: tuple | None) -> None:
        """Quader des Rechengebiets zeigen (``None``: ausblenden)."""
        if bounds != self.domain_box:
            self.domain_box = bounds
            if self.mode in (MODE_GEOMETRY, MODE_MESH):
                self.render()

    def set_base_grid(self, lines) -> None:
        """Basisnetz als Linien zeigen (``None``: ausblenden)."""
        changed = lines is not self.base_grid
        self.base_grid = lines
        if changed and self.mode in (MODE_GEOMETRY, MODE_MESH):
            self.render()

    def set_highlight(self, face: int | None) -> None:
        self.highlight = face
        if self.mode == MODE_GEOMETRY:
            self.render()

    def show_mesh(self, case_dir: Path) -> bool:
        if vis is None:
            return False
        try:
            self.mesh_data = vis.load_mesh(Path(case_dir))
        except Exception as exc:  # noqa: BLE001
            self.message.setText(f"Netz konnte nicht geladen werden:\n{exc}")
            self.message.show()
            return False
        self._set_mode(MODE_MESH)
        self._ensure_plotter()
        self.render()
        return True

    def load_many(self, case_dirs: list, densities: list) -> bool:
        """Mehrere Bereiche gemeinsam darstellen (erster als Hauptergebnis).
        Dichte ``None`` = Festkörper (nur Temperatur)."""
        if vis is None or not case_dirs:
            return False

        def one(d, rho):
            data = vis.load_solid_result(Path(d)) if rho is None else vis.load_case_result(Path(d), rho)
            data.region = Path(d).name
            return data

        try:
            extra = [one(d, rho) for d, rho in zip(case_dirs[1:], densities[1:])]
        except Exception as exc:  # noqa: BLE001
            self.message.setText(f"Ergebnis konnte nicht geladen werden:\n{exc}")
            self.message.show()
            return False
        ok = self.load(case_dirs[0], densities[0], keep_extra=True)
        self.extra_data = extra
        if ok:
            self.data.region = Path(case_dirs[0]).name
            self.render()
        return ok

    def load(self, case_dir: Path, density: float, keep_extra: bool = False) -> bool:
        """Ergebnis eines Laufs laden. Liefert False, wenn nichts darstellbar ist."""
        if not keep_extra:
            self.extra_data = []
        if vis is None:
            return False
        try:
            self.data = (vis.load_solid_result(Path(case_dir)) if density is None
                         else vis.load_case_result(Path(case_dir), density))
        except Exception as exc:  # noqa: BLE001 – Fehler gehören in die Anzeige
            self.data = None
            self.image.hide()
            self._update_iteration()
            self.message.setText(f"Ergebnis konnte nicht geladen werden:\n{exc}")
            self.message.show()
            return False
        return self._show_loaded()

    def show_result(self, data, extra: list | None = None) -> bool:
        """Bereits (z. B. im Hintergrund) geladene Ergebnisse darstellen – für Zwischenstände während der
        Rechnung, damit das Lesen großer Netze die Oberfläche nicht anhält."""
        if vis is None or data is None:
            return False
        self.data, self.extra_data = data, list(extra or [])
        return self._show_loaded()

    def _show_loaded(self) -> bool:
        current = self.field.currentData()
        self.field.blockSignals(True)
        self.field.clear()
        for key in self.data.fields:
            info = vis.FIELDS[key]
            self.field.addItem(f"{info.label} [{info.unit}]", key)
        idx = self.field.findData(current)
        self.field.setCurrentIndex(idx if idx >= 0 else 0)
        self.field.blockSignals(False)
        self.scale.blockSignals(True)
        self.scale.setValue(max(1, round(1.0 / self.data.default_axial_scale())))
        self.scale.blockSignals(False)
        straight = not self.data.generic and self.data.centerline.straight
        self.auto_scale.setVisible(straight)
        self.scale.setVisible(straight)
        self._set_mode(MODE_RESULT)
        self._ensure_plotter()
        self.render()
        return True

    # ----------------------------------------------------------------- Zeichnen
    def show_scene(self, scene: Callable, title: str = "") -> None:
        """Eigene Szene zeichnen: ``scene(plotter)``; Ansicht bleibt beim Neuzeichnen erhalten."""
        if vis is None:
            return
        self._custom_scene = scene
        self._custom_title = title
        self._set_mode(MODE_CUSTOM)
        self._ensure_plotter()
        self.render()

    def _scene(self) -> Callable | None:
        if self.mode == MODE_CUSTOM and getattr(self, "_custom_scene", None) is not None:
            return self._custom_scene
        if self.mode == MODE_GEOMETRY and self.surface is not None:
            from cfd_studio.ui.box_tools import BODY, EDGES

            box = self.boxes.bounds()                 # dieser Bereich bekommt Namen und lässt sich ziehen
            names = {i: (BODY, EDGES) for i, r in enumerate(self.refinements)
                     if box is not None and r.kind == "box" and [*r.point1, *r.point2] == box}
            pulling = box is not None and self.interactive      # Fahnen lägen über den Griffen
            return lambda p: vis.build_geometry_scene(
                p, self.surface, self.highlight, refinements=self.refinements,
                selected=self.selected_refinement, extra_surfaces=getattr(self, "extra_surfaces", ()),
                section=self.section(), labels={} if pulling else getattr(self, "labels", None),
                show_edges=self.edges_btn.isChecked(),
                callouts=self.callouts if self.callouts_btn.isChecked() and not pulling else None,
                overlays=getattr(self, "overlays", ()), ghost=getattr(self, "ghost", False),
                names=names)
        if self.mode == MODE_MESH and self.mesh_data is not None:
            pos = self.mesh_position.value() / 100.0
            orient = self.mesh_orientation.currentData()
            color = self.mesh_color.currentData()
            return lambda p: vis.build_mesh_scene(p, self.mesh_data, pos, orient, color)
        if self.mode == MODE_RESULT and self.data is not None and self.features is not None:
            from cfd_studio.postprocessing.features import render_features

            def scene(p):
                self._flows = []                    # bewegte Teilchen der Stromlinien, je Neuzeichnen neu
                self.feature_notes = render_features(p, [self.data] + self.extra_data, self.features,
                                                     show_outline=self.model_btn.isChecked(),
                                                     context=self.parameter_context(),
                                                     bar_ranges=self._bar_ranges(), flows=self._flows)
            return scene
        if self.mode == MODE_RESULT and self.data is not None and self.field.currentData():
            args = self._scene_args()
            if args["view"] is vis.View.WALL and (
                self.data.wall is None or args["field"] not in self.data.wall.point_data
            ):
                raise KeyError("Diese Größe liegt auf der Wand nicht vor (z. B. Druck wählen).")
            return lambda p: vis.build_scene(p, self.data, **args)
        return None

    def _scene_args(self) -> dict:
        field = self.field.currentData()
        wall_only = field in vis.FIELDS and vis.FIELDS[field].wall_only
        self.view.setEnabled(not wall_only)
        return {
            "view": vis.View.WALL if wall_only else vis.View(self.view.currentData()),
            "field": field,
            "axial_scale": None if self.auto_scale.isChecked() else 1.0 / self.scale.value(),
            "position": self.position.value() / 100.0,
            "clim": ((self.clim_min.value(), self.clim_max.value())
                     if self.fixed_clim.isChecked() and self.clim_max.value() > self.clim_min.value() else None),
        }

    def _adopt_scalar_bars(self, plotter) -> None:
        """Eine in der Szene gezeichnete Farbskala (PyVista/VTK) durch die verschiebbare Skala der Oberfläche
        ersetzen und die Einstellungen des Nutzers (Farbverlauf, Bereich) auf die Szene anwenden."""
        bars = dict(getattr(plotter, "scalar_bars", {}) or {})
        if not bars:
            if self.mode == MODE_RESULT and self.features is not None:      # nur Netz, einfarbige Isofläche …
                self._adopted = True
                self._hide_colorbars()
            return
        from cfd_studio.postprocessing.features import bar_title

        fields = {bar_title(k, r): k for r in self._scale_regions() for k in vis.FIELDS} if vis is not None else {}
        self._adopted = True
        for t in list(bars):
            try:
                plotter.remove_scalar_bar(t)
            except Exception:  # noqa: BLE001 – Skala schon weg
                pass
        while len(self.colorbars) < len(bars):
            self._add_colorbar()
        self._bar_changed([f"{self.mode}:{title}" for title in bars])
        self._hide_colorbars(len(bars))
        for i, (ov, (title, actor)) in enumerate(zip(self.colorbars, bars.items())):
            lut = actor.GetLookupTable()
            lo, hi = lut.GetTableRange()
            ov.field = fields.get(title)
            ov.set_scale(str(actor.GetTitle() or title), "viridis", lo, hi,
                         list(self.feature_notes) if i == 0 else [], colors=self._bar_colors(lut, lo, hi))
            ov.show()
            if ov.has_overrides():
                self._apply_bar_overrides(plotter, lo, hi, ov)
        self._place_colorbar()

    @staticmethod
    def _bar_colors(lut, lo: float, hi: float) -> list:
        from PySide6.QtGui import QColor

        cols = []
        for i in range(64):
            rgb = [0.0, 0.0, 0.0]
            lut.GetColor(lo + (hi - lo) * i / 63, rgb)
            cols.append(QColor.fromRgbF(*rgb))
        return cols

    def _add_colorbar(self) -> ColorbarOverlay:
        ov = ColorbarOverlay(self)
        ov.changed.connect(lambda: self.render())
        ov.title_clicked.connect(lambda pos, o=ov: self.field_menu(field=o.field).exec(pos))
        self.colorbars.append(ov)
        return ov

    def _hide_colorbars(self, first: int = 0) -> None:
        for ov in self.colorbars[first:]:
            ov.hide()

    def _scale_regions(self) -> list[str]:
        """Bereiche, die eine eigene Farbskala haben können; „“ ist die gemeinsame Skala."""
        from cfd_studio.postprocessing.features import region_names

        return [""] + (region_names([self.data] + list(self.extra_data), self.parameter_context())
                       if self.data is not None else [])

    def _bar_ranges(self) -> dict:
        """An den Farbskalen gewählte Bereiche je Größe bzw. (Größe, Fluid), auch von gerade nicht gezeigten
        Skalen."""
        from cfd_studio.postprocessing.features import bar_title

        chosen = {key: v.get("range_override") for (slot, key), v in self.__dict__.get("_bar_saved", {}).items()
                  if slot == "scene"}
        for (slot, i), key in self.__dict__.get("_bar_keys", {}).items():
            if slot == "scene" and key is not None:
                chosen[key] = self.colorbars[i].range_override
        ranges = {(k, r) if r else k: chosen.get(f"{self.mode}:{bar_title(k, r)}")
                  for r in self._scale_regions() for k in vis.FIELDS}
        return {k: r for k, r in ranges.items() if r}

    def _bar_changed(self, keys: str | list[str], slot: str = "scene") -> None:
        """Andere Größe gezeigt → Einstellungen der Farbskala zurücksetzen. Sie werden je Größe und Quelle gemerkt:
        zurück zur Temperatur → alte Skala, auch wenn sie dann an anderer Stelle steht."""
        keys = [keys] if isinstance(keys, str) else keys
        shown = self.__dict__.setdefault("_bar_keys", {})
        saved = self.__dict__.setdefault("_bar_saved", {})
        for i, ov in enumerate(self.colorbars):               # erst alles merken, dann neu verteilen
            if shown.get((slot, i)) is not None:
                saved[(slot, shown[(slot, i)])] = ov.settings()
        for i, ov in enumerate(self.colorbars):
            key = keys[i] if i < len(keys) else None
            if key != shown.get((slot, i)):
                shown[(slot, i)] = key
                ov.reset_overrides()
                for n, v in saved.get((slot, key), {}).items():
                    setattr(ov, n, v)

    def _apply_bar_overrides(self, plotter, lo: float, hi: float, ov: ColorbarOverlay) -> None:
        """Gewählten Farbverlauf und Wertebereich auf alle Flächen mit dieser Skala anwenden."""
        import pyvista as pv

        from cfd_studio.postprocessing.colormaps import register

        register()
        nlo, nhi = ov.range_override or (lo, hi)
        log = False
        if ov.log:                              # logarithmisch: positive Untergrenze (siehe shown_range)
            ov.lo, ov.hi = lo, hi
            if ov.log_active():
                (nlo, nhi), log = ov.shown_range(), True
        cmap = ov.cmap_override
        own = None if ov.colors is None else [ov.colors[i].getRgb()[:3] for i in (0, len(ov.colors) // 2, -1)]
        for actor in plotter.renderer.actors.values():
            mapper = getattr(actor, "GetMapper", lambda: None)()
            lut = mapper.GetLookupTable() if mapper is not None and hasattr(mapper, "GetLookupTable") else None
            if lut is None or not mapper.GetScalarVisibility():
                continue
            a, b = lut.GetTableRange()
            if abs(a - lo) > 1e-9 * max(1.0, abs(lo)) or abs(b - hi) > 1e-9 * max(1.0, abs(hi)):
                continue
            if own is not None:                 # gleicher Bereich, aber die Skala eines anderen Fluids
                cols = self._bar_colors(lut, a, b)
                if own != [cols[i].getRgb()[:3] for i in (0, len(cols) // 2, -1)]:
                    continue
            if cmap is not None:
                new = pv.LookupTable(cmap=ov.cmap_override)
                new.scalar_range = (nlo, nhi)
                mapper.SetLookupTable(new)
                lut = new
            else:
                lut.SetTableRange(nlo, nhi)
            if ov.reverse:
                vals = [lut.GetTableValue(i) for i in range(lut.GetNumberOfTableValues())]
                for i, v in enumerate(reversed(vals)):
                    lut.SetTableValue(i, *v)
            if log:
                lut.SetScaleToLog10()
                lut.SetTableRange(nlo, nhi)
            mapper.SetScalarRange(nlo, nhi)

    def render(self) -> None:
        self._adopted = False
        self.probe.hide_tip()                       # der Wert gehörte zum alten Bild
        self._update_colorbar()
        try:
            scene = self._scene()
            if scene is None:
                return
            inner = scene

            def scene(p, _inner=inner):  # noqa: F811 – Szene plus Farbskala der Oberfläche
                _inner(p)
                self._adopt_scalar_bars(p)
                if self.mode == MODE_RESULT:
                    self.probe.decorate(p)
                    self.cuts.draw(p)
                if self.interactive:                  # im Bildmodus gibt es nichts zu ziehen
                    self.boxes.draw(p)
                if self.domain_box is not None and self.mode in (MODE_GEOMETRY, MODE_MESH):
                    vis.add_domain_box(p, self.domain_box)
                if self.base_grid is not None and self.mode in (MODE_GEOMETRY, MODE_MESH):
                    p.add_mesh(self.base_grid, color="#3b6ea8", line_width=1.0, lighting=False, name="basisnetz",
                               pickable=False, show_scalar_bar=False)
            if self.interactive:
                self._apply_projection(self.plotter)
                camera = camera_state(self.plotter.renderer.camera) if self._keep_camera else None
                self.plotter.suppress_rendering = True     # sonst zeichnet PyVista nach jedem Teil die ganze Szene
                try:
                    scene(self.plotter)
                    if camera is not None:
                        self.plotter.camera_position = camera[:3]
                        restore_camera(self.plotter.renderer, camera)     # auch die Größe im Bild
                    elif (self.features is not None and self.mode == MODE_RESULT) or self._user_camera:
                        self._apply_camera(self.plotter, self._camera_view)
                    self._keep_camera = True
                    add_axes(self.plotter)
                    if self.mode == MODE_RESULT:
                        self.probe.align(self.plotter)
                    self.ensure_mouse()
                    control = getattr(self._mouse_style, "control", None)
                    if control is not None:               # die Markierung ist mit der alten Szene verschwunden
                        control.entity = None
                finally:
                    self.plotter.suppress_rendering = False
                self.plotter.render()
                self.message.hide()
            else:
                path = Path(self._tmpdir.name) / "view.png"
                self._render_offscreen(path, scene)
                self._pixmap = QPixmap(str(path))
                self.message.hide()
                self.image.show()
                self._fit_pixmap()
        except Exception as exc:  # noqa: BLE001
            self.image.hide()
            self.message.setText(f"Darstellung nicht möglich: {exc}")
            self.message.show()
        finally:
            several = self.mode == MODE_RESULT and sum(len(items) for _c, items in self.field_source()) > 1
            for ov in self.colorbars:
                ov.choices = several
            self._update_colorbar()       # Notizen (Ergebnis-Objekte) stehen erst nach dem Zeichnen fest
            self._update_iteration()
            self.scale_shown.emit()

    def _render_offscreen(self, path: Path, scene: Callable, size=(1200, 760)) -> None:
        plotter = pv.Plotter(off_screen=True, window_size=size)
        self._apply_projection(plotter)
        try:
            scene(plotter)
            if (self.features is not None and self.mode == MODE_RESULT) or self._user_camera:
                self._apply_camera(plotter, self._camera_view)
            self._animation_camera(plotter)
            add_axes(plotter)
            plotter.screenshot(str(path))
        finally:
            plotter.close()

    def set_mouse(self, mouse: str, options=None) -> None:
        """Maussteuerung: ``solidworks`` (Mausradtaste dreht, Rad zurück zoomt heran) oder ``vtk``."""
        self.mouse = mouse
        if options is not None:
            self.mouse_opts = options
        if self.plotter is None:
            return
        self._apply_projection(self.plotter)
        # SolidWorks: Menü erst beim Loslassen ohne Ziehen (macht die Maussteuerung), sonst wie vom System gemeldet
        if self.navigation is not None:
            self.plotter.interactor.setContextMenuPolicy(
                Qt.PreventContextMenu if mouse == "solidworks" else Qt.CustomContextMenu)
        if mouse == "solidworks":
            from cfd_studio.ui.mouse_style import install

            self._mouse_style = install(self.plotter, self.mouse_opts, self.navigation)
        else:
            try:
                self.plotter.reset_key_events()
                self.plotter.enable_trackball_style()
            except Exception:  # noqa: BLE001
                pass
            self._mouse_style = None

    def _apply_projection(self, plotter) -> None:
        """Darstellung ohne Perspektive und Hochachse wie in SolidWorks (einstellbar).

        Hier wie überall über ``renderer.camera``: ``plotter.camera`` setzt die Ansicht nach ``view_isometric``
        beim ersten Zugriff zurück."""
        opts = self.mouse_opts or MouseOptions()
        set_projection(plotter.renderer.camera, self.mouse == "vtk" or opts.perspective)
        for theme in (plotter.theme, pv.global_theme):        # global: Bilder für Bericht und Export
            theme.camera.position, theme.camera.viewup = view_vectors("iso", opts.up_axis)

    def _animation_camera(self, plotter) -> None:
        """Bilder einer Animation: um das Modell drehen bzw. auf den Querschnitt zoomen."""
        azimuth, zoom = getattr(self, "camera_azimuth", 0.0), getattr(self, "camera_zoom", 1.0)
        if azimuth:
            up = view_vectors("iso", (self.mouse_opts or MouseOptions()).up_axis)[1]
            rotate_about(plotter.renderer.camera, model_center(plotter.renderer), up, azimuth)
            plotter.renderer.ResetCameraClippingRange()
        if zoom != 1.0:
            plotter.renderer.camera.zoom(zoom)

    def _on_area_zoom(self) -> None:
        if self.navigation is not None:
            self.navigation.set_area_zoom(self.area_btn.isChecked())

    def showEvent(self, event) -> None:  # noqa: N802 – Qt
        super().showEvent(event)
        self.ensure_mouse()
        self._fit_pixmap()

    def ensure_mouse(self) -> None:
        """Eingestellte Maussteuerung wiederherstellen, falls sie (z. B. nach einer Rechnung beim Laden
        des Ergebnisses) durch die Standardsteuerung ersetzt wurde."""
        if self.plotter is None:
            return
        try:
            current = self.plotter.iren.interactor.GetInteractorStyle()
        except Exception:  # noqa: BLE001
            return
        if self.mouse == "solidworks":
            if self._mouse_style is None or current is not self._mouse_style:
                self.set_mouse("solidworks")
        elif self._mouse_style is not None:
            self.set_mouse(self.mouse)

    def enable_report_snapshots(self, on: bool = True) -> None:
        """Knopf „Für Bericht festhalten“ anzeigen (der Besitzer verbindet ``snapshot_requested``)."""
        self.snapshot_btn.setVisible(on)

    def caption_text(self) -> str:
        """Aktuelle Überschrift der Darstellung (Vorschlag für die Bildunterschrift)."""
        return self.title.text().strip()

    def _picture(self, min_width: int):
        """Grafik samt Farbskalen als ``QImage``, für mindestens ``min_width`` Pixel schärfer als am Bildschirm."""
        import math

        import numpy as np
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor, QImage, QPainter

        area = self.plotter.interactor
        scale = min(4, max(1, math.ceil(min_width / max(area.width() * area.devicePixelRatioF(), 1))))
        pixels = np.ascontiguousarray(np.asarray(self.plotter.screenshot(None, return_img=True, scale=scale))[:, :, :3])
        h, w = pixels.shape[:2]
        img = QImage(pixels.data, w, h, 3 * w, QImage.Format_RGB888).convertToFormat(QImage.Format_RGB32)
        p = QPainter(img)
        p.scale(w / max(area.width(), 1), h / max(area.height(), 1))
        for ov in self.colorbars:
            if not ov.isHidden():
                p.save()
                p.translate(area.mapFrom(self, ov.pos()))
                ov.paint(p)
                p.restore()
        label = self.iteration_label
        if not label.isHidden():
            at = area.mapFrom(self, label.pos())
            p.setFont(label.font())
            p.setPen(QColor("#1c1c1c"))
            p.drawText(QRectF(at.x(), at.y(), label.width() + 40, label.height()), Qt.AlignLeft | Qt.AlignVCenter,
                       label.text())
        p.end()
        return img

    def save_image(self, path: Path | None = None, min_width: int = 1900) -> Path | None:
        try:
            scene = self._scene()
        except KeyError:
            return None
        if scene is None:
            return None
        auto = False
        if path is None:
            from cfd_studio.ui import outputs

            path = outputs.auto_path(outputs.IMAGES, self.caption_text() or "Ansicht", ".png")
            auto = path is not None
        if path is None:                  # ohne Projekt: nach dem Ort fragen
            fname, _ = QFileDialog.getSaveFileName(self, "Bild speichern", "ansicht.png", "PNG (*.png)")
            if not fname:
                return None
            path = Path(fname)
        if self.interactive:
            camera = camera_state(self.plotter.renderer.camera)
            self._animation_camera(self.plotter)
            self.plotter.render_window.Render()
            self._picture(min_width).save(str(path))
            if camera_state(self.plotter.renderer.camera) != camera:
                restore_camera(self.plotter.renderer, camera)
                self.plotter.render()
        else:
            self._render_offscreen(Path(path), scene, size=(1920, 1200))
            self._stamp_iteration(Path(path))
        if auto:
            outputs.open_file(path)
        return Path(path)

    # ------------------------------------------------------------- Auswahl
    CLICK_TOLERANCE = CLICK_TOLERANCE          # Pixel: weiter bewegt = Drehen/Verschieben, keine Auswahl

    def _on_double_click(self, _near) -> None:
        """``_near`` ist nur der nächste Netzpunkt; gebraucht wird die Stelle unter dem Mauszeiger."""
        x, y = self.plotter.iren.get_event_position()
        if self.mode != MODE_GEOMETRY and self.navigation.axis_at(x, y) is None:      # Geometrie: schon beim Klick
            point = self.pick_point(x, y)
            if point is not None:
                self.handle_pick(point)

    def _on_press(self, obj, _event) -> None:
        self._press_pos = obj.GetEventPosition()

    def _on_release(self, obj, _event) -> None:
        start = getattr(self, "_press_pos", None)
        self._press_pos = None
        x, y = obj.GetEventPosition()
        if start is None or abs(x - start[0]) > self.CLICK_TOLERANCE or abs(y - start[1]) > self.CLICK_TOLERANCE:
            return
        axis = self.navigation.axis_at(x, y)           # Pfeil im Achsenkreuz: Ansicht wechseln wie in SolidWorks
        if axis is not None and self.mode != MODE_NONE:
            self.navigation.click_axis(axis, bool(obj.GetShiftKey()), bool(obj.GetAltKey()), bool(obj.GetControlKey()))
            return
        if self.probe.active():                         # Sonde: Klick heftet die Werte an
            point = self.pick_point(x, y)
            if point is not None:
                QTimer.singleShot(0, lambda: self.probe.pin(point))     # nicht während des VTK-Ereignisses zeichnen
            return
        if self.mode != MODE_GEOMETRY or self.surface is None:
            return
        point = self.pick_point(x, y)
        if point is not None:
            self.handle_pick(point)

    def pick_point(self, x: int, y: int):
        """Weltpunkt der sichtbaren Fläche unter der Bildschirmposition (oder None)."""
        try:
            return pick_position(self.plotter.renderer, x, y, outline=self.wants_face(), flatten=True)
        except Exception:  # noqa: BLE001
            return None

    def _face_tag(self, point) -> int:
        """Nummer der Modellfläche an einer Stelle (Geometrieansicht)."""
        import numpy as np

        centres = getattr(self, "_surface_centres", None)
        if centres is None or len(centres) != self.surface.n_cells:
            centres = np.asarray(self.surface.cell_centers().points)
            self._surface_centres = centres
        dist = np.linalg.norm(centres - point, axis=1)
        sec = self.section()
        if sec is not None:                # weggeschnittene Flächen nicht wählen
            b = self.surface.bounds
            for _n, x in getattr(self, "extra_surfaces", ()):
                b = [min(b[i], x.bounds[i]) if i % 2 == 0 else max(b[i], x.bounds[i]) for i in range(6)]
            keep = vis.section_keep(centres, vis.section_plane(b, sec))
            dist = np.where(keep, dist, np.inf)
        return int(np.asarray(self.surface.cell_data["face"])[int(np.argmin(dist))])

    def _face_surface(self, tag: int):
        import numpy as np

        ids = np.flatnonzero(np.asarray(self.surface.cell_data["face"]) == tag)
        return self.surface.extract_cells(ids).extract_surface(algorithm="dataset_surface") if len(ids) else None

    def face_cells(self, point):
        """Modellfläche an ``point`` als eigenes Netz (nur in der Geometrieansicht, sonst ``None``)."""
        if self.mode != MODE_GEOMETRY or self.surface is None:
            return None
        return self._face_surface(self._face_tag(point))

    def chosen_face(self):
        """Die in der Geometrieansicht gewählte Fläche oder ``None``."""
        tag = self.highlight if self.highlight is not None else self.last_face
        if self.mode != MODE_GEOMETRY or self.surface is None or tag is None:
            return None
        return self._face_surface(tag)

    def handle_pick(self, point) -> str | int | None:
        """Doppelklick an ``point`` (Weltkoordinaten): Fläche oder Werte am Punkt."""
        import numpy as np

        point = np.asarray(point, dtype=float)
        if self.mode == MODE_GEOMETRY and self.surface is not None:
            tag = self.last_face = self._face_tag(point)
            self.last_pick = point                     # genaue Stelle, z. B. für die Leckagesuche
            self.face_picked.emit(tag)
            return tag
        if self.mode == MODE_RESULT and self.data is not None:
            self.point_picked.emit(point)
            text = probe_text([self.data] + list(self.extra_data), point)
            if text:
                self.point_probed.emit(text)
                if self.interactive:
                    self.plotter.add_text(text, position="lower_left", font_size=10, color="#1f4e79",
                                          name="probe")
                    self.plotter.render()
            return text
        return None

    # ------------------------------------------------------------- Animation der Stromlinien
    FLOW_FRAMES = 12                    # Bilder, bis jedes Teilchen die Stelle des nächsten erreicht hat
    FLOW_FPS = 12

    def _flow_frame(self, phase: float) -> None:
        for actor, frame in self._flows:
            mesh = frame(phase)
            actor.SetVisibility(bool(mesh.n_points))
            if mesh.n_points:
                actor.mapper.dataset = mesh

    def can_play_flow(self) -> bool:
        return bool(self.interactive and self.mode == MODE_RESULT and getattr(self, "_flows", None))

    def play_flow(self, on: bool) -> bool:
        """Stromlinien abspielen oder anhalten; True, wenn die Animation läuft."""
        timer = self.__dict__.get("_flow_timer")
        if not on or not self.can_play_flow():
            if timer is not None and timer.isActive():
                timer.stop()
                self.flow_stopped.emit()
                self.render()               # wieder das stehende Bild
            return False
        if timer is None:
            timer = self._flow_timer = QTimer(self)
            timer.timeout.connect(self._flow_tick)
        self._flow_phase = 0.0
        timer.start(1000 // self.FLOW_FPS)
        return True

    def _flow_tick(self) -> None:
        if not self.can_play_flow():        # Darstellung ausgeblendet oder andere Ansicht
            self._flow_timer.stop()
            self.flow_stopped.emit()
            return
        self._flow_phase = (self._flow_phase + 1.0 / self.FLOW_FRAMES) % 1.0
        self._flow_frame(self._flow_phase)
        self.plotter.render()

    def save_flow_animation(self, path: Path | None = None) -> Path | None:
        """Eine Schleife der Stromlinien-Animation als GIF oder MP4 speichern."""
        import io

        from PIL import Image
        from PySide6.QtCore import QBuffer, QIODevice

        from cfd_studio.ui import outputs
        from cfd_studio.ui.cht_panel import save_animation

        if not self.can_play_flow():
            QMessageBox.information(self, "CFD Studio", "Zuerst Stromlinien in den Ergebnissen anzeigen.")
            return None
        auto = False
        if path is None:
            path = outputs.auto_path(outputs.ANIMATIONS, "Stromlinien", ".gif")
            auto = path is not None
        if path is None:
            name, _ = QFileDialog.getSaveFileName(self, "Animation speichern", "stromlinien.gif",
                                                  "GIF (*.gif);;Video MP4 (*.mp4)")
            if not name:
                return None
            path = Path(name)
        self.play_flow(False)
        images = []
        for i in range(self.FLOW_FRAMES):
            self._flow_frame(i / self.FLOW_FRAMES)
            self.plotter.render_window.Render()
            buffer = QBuffer()
            buffer.open(QIODevice.WriteOnly)
            self._picture(0).save(buffer, "PNG")
            images.append(Image.open(io.BytesIO(bytes(buffer.data()))).convert("RGB"))
        if path.suffix.lower() == ".mp4":
            images = images * 6                 # ein Video wiederholt nicht von selbst
        save_animation(images, Path(path), fps=self.FLOW_FPS)
        self.render()
        if auto:
            outputs.open_file(path)
        return Path(path)

    def export_paths(self, feature, path=None) -> Path | None:
        """Die Stromlinien eines Objekts im gezeigten Lauf als CSV speichern."""
        from cfd_studio.postprocessing import paths
        from cfd_studio.postprocessing.features import trajectory_lines

        if self.data is None or feature is None:
            return None
        try:
            parts = [lines for d in [self.data] + list(self.extra_data)
                     if (lines := trajectory_lines(d, feature, self.parameter_context())) is not None
                     and lines.n_lines]
        except (RuntimeError, ValueError) as exc:
            parts, problem = [], str(exc)
        else:
            problem = "Es gibt keine Stromlinien zum Speichern."
        if not parts:
            if self.isVisible():
                QMessageBox.information(self, "Bahnen exportieren", problem)
            return None
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Stromlinien speichern", "stromlinien.csv",
                                                  "CSV (*.csv)")
        return paths.export(Path(path), *paths.table(parts)) if path else None

    # ------------------------------------------------------- Ergebnis-Objekte
    def set_features(self, features) -> None:
        """Ergebnis-Objekte (Schnitte, Bahnen …) für die Darstellung setzen und neu zeichnen."""
        self.features = features
        self._set_mode(self.mode)
        if self.mode == MODE_RESULT:
            self.render()

    def _apply_camera(self, plotter, key: str) -> None:
        plotter.view_vector(*view_vectors(key, (self.mouse_opts or MouseOptions()).up_axis))
        if self.loose_fit:                    # das Modell dreht sich noch bzw. es wird gezielt herangezoomt
            plotter.reset_camera()
        else:
            fit_view(plotter.renderer, self._label_room())

    def _label_room(self) -> tuple[int, int]:
        """Pixel, die beim Einpassen je Seite für Fahnen frei bleiben (sie ragen über das Modell hinaus)."""
        flags = self.mode == MODE_GEOMETRY and self.callouts and self.callouts_btn.isChecked()
        return (150, 30) if flags else (0, 0)

    def _remember_view(self) -> None:
        if self.navigation is not None:
            self.navigation.before_change()

    def view_along(self, axis: int) -> None:
        """Blick entlang der Koordinatenachse 0, 1 oder 2 (senkrecht auf einen Schnitt)."""
        self.set_camera(view_along(axis, (self.mouse_opts or MouseOptions()).up_axis))

    def set_camera(self, key: str) -> None:
        """Standardansicht: front, back, left, right, top, bottom oder iso."""
        self._camera_view = key
        self._user_camera = True
        if self.interactive and self.mode != MODE_NONE:
            self._remember_view()
            self._apply_camera(self.plotter, key)
            self.plotter.render()
            self._keep_camera = True
        else:
            self._keep_camera = False
            self.render()

    def fit(self) -> None:
        """Modell einpassen, Blickrichtung behalten."""
        if self.interactive and self.mode != MODE_NONE:
            self._remember_view()
            fit_view(self.plotter.renderer, self._label_room())
            self.plotter.render()
            self._keep_camera = True
        else:
            self.render()

    # ------------------------------------------------------------------ Sonstiges
    def _on_view_changed(self) -> None:
        if self.view.currentData() == "wall":
            idx = self.field.findData("p_pa")
            if idx >= 0:
                self.field.blockSignals(True)
                self.field.setCurrentIndex(idx)
                self.field.blockSignals(False)
        self.render()

    def _field_range(self) -> tuple[float, float] | None:
        """Wertebereich der gewählten Größe (Zellwerte bzw. Wand)."""
        key = self.field.currentData()
        if self.data is None or not key:
            return None
        info = vis.FIELDS.get(key)
        getattr(self.data, "ensure", lambda _k: None)(key)        # abgeleitete Größe erst rechnen
        src = self.data.wall if (info and info.wall_only and self.data.wall is not None) else self.data.internal
        arr = src.cell_data[key] if key in src.cell_data else src.point_data.get(key)
        if arr is None or len(arr) == 0:
            return None
        import numpy as np

        return float(np.min(arr)), float(np.max(arr))

    def _fill_clim(self) -> None:
        rng = self._field_range()
        if rng is None:
            return
        for w, v in ((self.clim_min, rng[0]), (self.clim_max, rng[1])):
            w.blockSignals(True)
            w.setValue(v)
            w.blockSignals(False)

    def _on_fixed_clim(self, on: bool) -> None:
        self.clim_min.setEnabled(on)
        self.clim_max.setEnabled(on)
        if on:
            self._fill_clim()
        self.render()

    def _on_field_changed(self) -> None:
        if self.fixed_clim.isChecked():   # andere Größe: Skala neu vorbelegen
            self._fill_clim()
        self.render()

    def _on_mesh_color(self) -> None:
        self._set_mode(self.mode)
        self.render()

    def _on_auto_scale(self, on: bool) -> None:
        self.scale.setEnabled(not on)
        self.render()

    def _fit_pixmap(self) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            return
        size = self.image.size()
        if size.width() < 50 or size.height() < 50:
            self.image.setPixmap(self._pixmap)
        else:
            self.image.setPixmap(self._pixmap.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_pixmap()
        self._place_colorbar()

    def _place_colorbar(self) -> None:
        """Oben links in der Grafik, wie die Farbskala in SolidWorks."""
        ref = self.plotter.interactor if self.plotter is not None else self.image
        x = 16
        for i, ov in enumerate(self.colorbars):
            ov.fit(ref.height() - 16)
            ov.move(ov.user_pos if ov.user_pos is not None else ref.mapTo(self, QPoint(x, 16)))
            ov.raise_()
            if i and ov.isHidden():
                break
            if ov.user_pos is None:                      # verschobene Skala macht ihren Platz frei
                x += ov.needed_width() + 8
        self._place_axes()
        self._place_iteration()

    # ------------------------------------------------------- Iteration
    def iteration_info(self) -> tuple[str, str]:
        """(„Iteration = N“, Hinweis) zum gezeigten Ergebnis. N ist der letzte Schritt der stationären Rechnung,
        bei mehreren Fluiden der größte (Hinweis: je Fluid); Festkörper haben keinen eigenen Stand."""
        if self.mode != MODE_RESULT or self.data is None:
            return "", ""
        fluids = [d for d in [self.data] + list(self.extra_data)
                  if not getattr(d, "solid", False) and getattr(d, "time", 0) > 0]
        if not fluids:
            return "", ""

        def number(t: float) -> str:
            return f"{t:.0f}" if float(t).is_integer() else f"{t:g}"

        text = f"Iteration = {number(max(d.time for d in fluids))}"
        if len({d.time for d in fluids}) == 1:
            return text, ""
        context = self.parameter_context()
        names = [next((r.name for r in context.regions if r.data is d), "") if context is not None else ""
                 for d in fluids]
        return text, "Je Fluid: " + " · ".join(
            f"{name or f'Bereich {i + 1}'} {number(d.time)}" for i, (name, d) in enumerate(zip(names, fluids)))

    def _update_iteration(self) -> None:
        if not hasattr(self, "iteration_label"):
            return
        text, tip = self.iteration_info()
        self.iteration_label.setVisible(bool(text))
        if text:
            self.iteration_label.setText(text)
            self.iteration_label.setToolTip(tip)
            self.iteration_label.adjustSize()
            self._place_iteration()

    def _place_iteration(self) -> None:
        """Rechts neben den Farbskalen, sonst ganz links oben."""
        label = getattr(self, "iteration_label", None)
        if label is None or label.isHidden():
            return
        ref = self.plotter.interactor if self.plotter is not None else self.image
        x = 16 + sum(ov.needed_width() + 8 for ov in self.colorbars if not ov.isHidden() and ov.user_pos is None)
        label.move(ref.mapTo(self, QPoint(x, 16)))
        label.raise_()

    def _stamp_iteration(self, path: Path) -> None:
        """„Iteration = N“ in ein ohne Fenster gezeichnetes Bild schreiben (unter etwaige Hinweise der Szene)."""
        from PySide6.QtGui import QColor, QImage, QPainter

        text = self.iteration_info()[0]
        img = QImage(str(path))
        if not text or img.isNull():
            return
        img = img.convertToFormat(QImage.Format_RGB32)
        p = QPainter(img)
        p.setPen(QColor("#1c1c1c"))
        font = p.font()
        font.setPixelSize(max(12, img.height() // 55))
        p.setFont(font)
        p.drawText(img.width() // 80, (2 + 2 * len(self.feature_notes)) * font.pixelSize(), text)
        p.end()
        img.save(str(path))

    def _place_axes(self) -> None:
        axes = getattr(self.plotter.renderer, "axes_widget", None) if self.plotter is not None else None
        if axes is None:
            return
        view, bar = self.plotter.interactor, None
        row = [b for b in self.colorbars if b.isVisible() and b.user_pos is None]
        if row:                                       # rechts neben der letzten Farbskala
            at = row[-1].geometry()
            corner = view.mapFrom(self, QPoint(at.right() + 1, at.bottom() + 1))
            bar = (corner.x(), corner.y())
        axes.SetViewport(*axes_viewport((view.width(), view.height()), bar))

    def _update_colorbar(self) -> None:
        """Farbskala auf die gewählte Größe setzen; ohne Ergebnis ausblenden."""
        if self._adopted:
            return
        key = self.field.currentData() if self.field.count() else None
        info = vis.FIELDS.get(key) if (vis is not None and key) else None
        self._hide_colorbars(1)
        if self.mode != MODE_RESULT or self.data is None or info is None:
            self.colorbar.hide()
            return
        if self.fixed_clim.isChecked():
            lo, hi = self.clim_min.value(), self.clim_max.value()
        else:
            rng = self._field_range()
            if rng is None:
                self.colorbar.hide()
                return
            lo, hi = rng
        self._bar_changed(f"field:{key}", "field")
        self.colorbar.field = key
        self.colorbar.set_scale(f"{info.label} [{info.unit}]", info.cmap, lo, hi, list(self.feature_notes))
        self.colorbar.show()
        self._place_colorbar()

    def _available_fields(self) -> list[tuple[str, list[tuple[str, str]]]]:
        """Kategorien mit den Feldern, die das geladene Ergebnis hat: [(Kategorie, [(key, label)])]."""
        if self.data is None or vis is None:
            return []
        present = set(self.data.fields)
        out = []
        for cat, keys in COLOR_CATEGORIES:
            items = [(k, f"{vis.FIELDS[k].label} [{vis.FIELDS[k].unit}]") for k in keys
                     if k in present and k in vis.FIELDS]
            if items:
                out.append((cat, items))
        return out

    def current_field(self) -> str | None:
        """Schlüssel der Größe, nach der gerade gefärbt wird."""
        if self.mode != MODE_RESULT:
            return None
        if self.features is None:
            return self.field.currentData() if self.field.count() else None
        from cfd_studio.postprocessing.features import shown_field

        return next((key for f in self.features if f.visible and (key := shown_field(f))), None)

    def field_menu(self, title: str = "", parent=None, field: str | None = None) -> QMenu:
        """Liste der Größen, nach denen gefärbt werden kann. ``field``: Größe, die ersetzt wird (sonst die erste)."""
        menu = QMenu(title, parent or self)
        group = QActionGroup(menu)
        shown = {ov.field for ov in self.colorbars if not ov.isHidden()}
        cur = field if field in shown else self.current_field()
        for i, (_cat, items) in enumerate(self.field_source() if self.mode == MODE_RESULT else []):
            if i:
                menu.addSeparator()
            for key, label in items:
                act = QAction(label, menu)
                act.setCheckable(True)
                act.setChecked(key == cur)
                act.triggered.connect(lambda _c=False, k=key: self.choose_field(k, cur))
                group.addAction(act)
                menu.addAction(act)
        return menu

    def choose_field(self, key: str, old: str | None = None) -> None:
        """Andere Größe zeigen: Schnellansicht direkt, Ergebnis-Objekte über ihren Besitzer."""
        old = old or self.current_field()
        if self.features is None:
            self._set_field_key(key)
        elif key != old:
            self.field_chosen.emit(key, old or "")

    def _show_context_menu(self, pos) -> None:
        """Rechtsklick in der Grafik: Farbe nach Größe, Ansicht, Bild speichern."""
        menu = QMenu(self)
        if self.mode == MODE_RESULT:
            color_menu = self.field_menu("Farbe nach", menu)
            color_menu.setEnabled(not color_menu.isEmpty())
            menu.addMenu(color_menu)
            menu.addSeparator()
        menu.addMenu(self.navigation.view_menu("Ansicht", menu))
        save = menu.addAction("Bild speichern …")
        save.triggered.connect(lambda: self.save_image())
        save.setEnabled(self.mode != MODE_NONE)
        menu.exec(self.plotter.interactor.mapToGlobal(pos))

    def _set_field_key(self, key: str) -> None:
        idx = self.field.findData(key)
        if idx >= 0:
            self.field.setCurrentIndex(idx)

    def closeEvent(self, event) -> None:
        if self.plotter is not None:
            self.plotter.close()
        super().closeEvent(event)
