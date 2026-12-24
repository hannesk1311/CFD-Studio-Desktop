"""Analyse „Baugruppe mit Fluiden und Festkörpern“ im Hauptfenster.

Das Hauptfenster zeigt diese Fläche statt der Einzelfluid-Eingaben, sobald ein
Projekt eine Baugruppe mit Deckeln enthält (``Project.analysis == "assembly"``).
Werkzeugleiste, Protokoll und Statusleiste bleiben die des Hauptfensters.

Ablauf wie in SolidWorks Flow Simulation mit „Wärmeleitung in Festkörpern“:

1. Baugruppe (STEP) mit Deckeln an den Öffnungen importieren und zerlegen
   (Strömungsräume, Festkörper; optional Halbmodell mit Symmetrie).
2. Je Fluid: Art (Gas/Flüssigkeit), Ein-/Auslass, Massen- oder Volumenstrom,
   Eintrittstemperatur. Je Festkörper: Werkstoff.
3. Netz erzeugen (alle Bereiche gemeinsam), Berechnung starten.
4. Ergebnisse: Austrittstemperaturen, Wärmestrom, Druckverluste, ε/NTU,
   Temperatur im Längsschnitt.
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

from cfd_studio.core.step_file import DIALOG_FILTER as STEP_FILTER

import numpy as np
from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QDialog, QTreeWidgetItemIterator,
    QCheckBox, QComboBox, QDoubleSpinBox, QListWidget, QListWidgetItem, QFileDialog, QFormLayout, QHeaderView, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QSplitter, QTableWidget,
    QTableWidgetItem, QTabWidget, QTreeWidget, QTreeWidgetItem, QStackedWidget, QMenu, QVBoxLayout, QWidget,
)

from cfd_studio.postprocessing import colormaps  # noqa: F401  – meldet die Farbskala „solidworks“ an
from cfd_studio.postprocessing.views import look_along
from cfd_studio.core import cht_project as cp
from cfd_studio.geometry.cht_geometry import name_matches, parse_stage
from cfd_studio.solver.cht_case import (SAVE_EVERY,
    CONTACT_PRESETS, FOULING_PRESETS, SOLID_MATERIALS, WALL_KINDS, ChtContact, ChtFluidSetup, ChtSetup, ChtWallCondition,
    contact_pairs, default_setup, material_label, solid_groups, wall_targets,
)
from cfd_studio.ui import outputs, theme
from cfd_studio.ui.icons import status_icon
from cfd_studio.ui.boundary_page import FLOW, PRESSURE, BoundaryMixin, condition_titles, unique_name
from cfd_studio.ui.devices_flow import DEVICE_PAGES, DevicesMixin
from cfd_studio.solver import equation_goals as eg
from cfd_studio.ui.fem_panel import FemMixin
from cfd_studio.ui.flow_tools import FlowMixin
from cfd_studio.ui.geometry_tools import GeometryMixin
from cfd_studio.ui.overlays import GraphicsTabs, graphics_stage
from cfd_studio.ui.property_manager import FlowSidebar, WidgetState, group_page, split_form
from cfd_studio.ui.run_worker import JobWorker
from cfd_studio.ui.tree_folders import shown as folder_shown
from cfd_studio.ui import local_mesh_page
from cfd_studio.ui.project_menu import fill_goal_menu, fill_project_menu
from cfd_studio.ui.shrink import fit_pages
from cfd_studio.ui.tree_help import help_heading, help_topic_for
from cfd_studio.ui.view3d_panel import View3DPanel
from cfd_studio.ui.widgets import CompactDoubleSpinBox, heading, info_label
from cfd_studio.ui.wall_boundary import wall_target_text
from cfd_studio.ui.wall_flow import WallFlowGroup, face_overlays, nearest_face

NOT_COMPUTED = "nicht rechnen"
LIVE_INTERVAL_MS = 15000        # Abstand der Zwischenstände während der Rechnung


def _load_live_of(run_dir, latest, fluids: dict, solids: list) -> list:
    """Zwischenstand eines OpenFOAM-Mehrbereichslaufs lesen (Hintergrund-Thread)."""
    from cfd_studio.postprocessing import visualization as vis

    return vis.load_cht_live(Path(run_dir), Path(latest), fluids, solids)


def _load_live(dirs: list, densities: list) -> list:
    """Zwischenstand lesen (läuft im Hintergrund-Thread; nur Lesen, kein Zeichnen)."""
    from cfd_studio.postprocessing import visualization as vis

    return [vis.load_solid_result(Path(d)) if rho is None else vis.load_case_result(Path(d), rho)
            for d, rho in zip(dirs, densities)]
FLOW_UNITS = {"mass_flow": ("Massenstrom", "kg/h", 3600.0), "volume_flow": ("Volumenstrom", "m³/h", 3600.0)}


def save_animation(images: list, path: Path, fps: int = 8) -> Path:
    """Einzelbilder (PIL) als GIF oder – bei Endung .mp4 – als Video (H.264 über imageio-ffmpeg). Fehlt der
    Video-Baustein, entsteht stattdessen ein GIF; zurück kommt die wirklich geschriebene Datei."""
    from PIL import Image

    path = Path(path)
    if path.suffix.lower() == ".mp4":
        try:
            import imageio_ffmpeg

            imageio_ffmpeg.get_ffmpeg_exe()
        except (ImportError, RuntimeError):
            path = path.with_suffix(".gif")
    if path.suffix.lower() == ".mp4":
        import imageio.v2 as imageio

        w = max(im.width for im in images)
        h = max(im.height for im in images)
        w, h = w + w % 2, h + h % 2                       # H.264: gerade Abmessungen
        with imageio.get_writer(str(path), fps=fps, codec="libx264", quality=8,
                                macro_block_size=1) as writer:
            for im in images:
                canvas = Image.new("RGB", (w, h), "white")
                canvas.paste(im.convert("RGB"), (0, 0))
                writer.append_data(np.asarray(canvas))
        return path
    pal = [im.convert("P", palette=Image.ADAPTIVE, colors=255) for im in images]
    pal[0].save(path, save_all=True, append_images=pal[1:], duration=int(1000 / fps), loop=0)
    return path


def flow_unit(kind: str) -> tuple[str, str, float]:
    """(Bezeichnung, Einheit, Faktor SI → Anzeige) für Massen-/Volumenstrom nach dem Einheitensystem."""
    from cfd_studio.core import units

    u = units.current()
    if kind == "mass_flow":
        return "Massenstrom", u.mass_flow, 1.0 / units.MASS_FLOW[u.mass_flow]
    return "Volumenstrom", u.volume_flow, 1.0 / units.VOLUME_FLOW[u.volume_flow]


def _spin(lo: float, hi: float, value: float, decimals: int, suffix: str = "") -> QDoubleSpinBox:
    # Viele Nachkommastellen nur für die Eingabe, angezeigt ohne Nullen (72.0 statt 72.000000).
    w = CompactDoubleSpinBox() if decimals >= 5 else QDoubleSpinBox()
    w.setRange(lo, hi)
    w.setDecimals(decimals)
    w.setValue(value)
    if suffix:
        w.setSuffix(" " + suffix)
    w.setKeyboardTracking(False)
    return w


def format_remaining(seconds: float) -> str:
    if seconds < 15:
        return "gleich fertig"
    if seconds < 90:
        return f"noch ca. {round(seconds / 5) * 5:.0f} s"
    return f"noch ca. {max(1, round(seconds / 60)):.0f} min"


def _mouse_options(settings):
    from cfd_studio.ui.mouse_style import MouseOptions

    return MouseOptions.from_dict(getattr(settings, "mouse_opts", {}))


class StageProgress:
    """Fortschritt aus Stufenmeldungen (``parse_stage``): Anteil 0…1 und Restzeit.

    Innerhalb einer Stufe wächst der Anteil mit der Zeit; dauert sie länger als
    geschätzt, wird die Schätzung (auch für die restlichen Stufen) gestreckt."""

    def __init__(self):
        self.stage: tuple[float, float, float, str] | None = None
        self.t_stage = self.t_start = time.monotonic()

    def start_stage(self, stage: tuple[float, float, float, str], now: float | None = None) -> None:
        self.stage = stage
        self.t_stage = time.monotonic() if now is None else now

    def state(self, now: float | None = None) -> tuple[float, float | None, str]:
        """(Anteil, Restzeit in s oder None, Stufentext)."""
        if self.stage is None:
            return 0.0, None, ""
        f0, f1, est, text = self.stage
        elapsed = (time.monotonic() if now is None else now) - self.t_stage
        est_eff = max(est, elapsed * 1.05)
        frac = f0 + (f1 - f0) * min(elapsed / est_eff, 1.0)
        later = (1.0 - f1) / max(f1 - f0, 1e-6) * est_eff
        return frac, max(est_eff - elapsed, 0.0) + later, text


NOT_CHOSEN = "– nicht gewählt –"


def _decimal_comma(text: str) -> str:
    """Dezimalpunkt zwischen Ziffern durch Komma ersetzen (nur Anzeige; wie im PDF-Bericht).
    Gilt für die Ergebniszeilen, die keine Tausenderpunkte enthalten."""
    return re.sub(r"(\d)\.(\d)", r"\1,\2", text) if text else text


class ChtPanel(DevicesMixin, BoundaryMixin, GeometryMixin, FlowMixin, FemMixin, QWidget):
    """Eingaben, Analysebaum, Grafik und Ergebnisse einer Baugruppen-Analyse.

    ``backend_factory(settings)`` liefert das OpenFOAM-Backend; ``log`` ist das
    Protokollfeld des Hauptfensters (sonst ein eigenes)."""

    # Ergebnis-Reiter nach Aufgaben gruppiert (Gruppenknöpfe links neben den Reitern)
    TAB_GROUPS = [
        ("Ergebnisse", ["Grafik", "Ergebnisse", "Maximaltemperaturen", "Flächen", "Temperaturverlauf",
                        "Zeitverlauf"]),
        ("Qualität", ["Zielgrößen", "Wand y⁺", "Konvergenz"]),
        ("Studien", ["Netzstudie", "Parameterstudie", "Fallstudie"]),
        ("Vergleich / FEM", ["Vergleich", "Varianten", "Festigkeit"]),
    ]

    state_changed = Signal()                 # beschäftigt/frei, Geometrie vorhanden …
    stage_changed = Signal(str)              # Text für die Statusleiste
    progress_changed = Signal(float, str)    # Anteil 0…1 (−1: unbestimmt, −2: ausblenden), Text
    project_changed = Signal()               # Einstellungen geändert/gespeichert
    project_state = None                     # Schlüssel → (bedienbar, angehakt); setzt das Hauptfenster
    project_action = Signal(str)             # Rechtsklick auf den Projektnamen: "general", "template", "clone"
    step_done = Signal(str)                  # Arbeitsschritt fertig → passender Reiter der Befehlsleiste
    run_started = Signal(dict)               # Rechnung gestartet: Angaben für den Rechenmonitor
    run_data = Signal(list, dict)            # Zwischenstand: Ziele, Residuen je Fluid
    run_ended = Signal(str)                  # Rechnung beendet: Text für den Rechenmonitor
    report_requested = Signal()              # „Bericht“ im Baum
    run_requested = Signal()                 # „Berechnung starten …“ im Baum: Startdialog öffnen
    run_done = Signal(str, dict)             # Lauf fertig: Name und Wünsche aus dem Startdialog
    domain_box_changed = Signal(bool)        # Quader des Rechengebiets zeigen oder nicht
    goal_order_changed = Signal(str)         # „Baumstrukturordnung“ der Ziele gewählt (Einstellung merken)
    _preview_ready = Signal(int, object, str)      # Vorschau des CAD, siehe geometry_tools
    _leak_ready = Signal(int, object, str)
    _stage_line = Signal(str)                # Stufenmeldung aus dem Arbeitsthread (sofort, ungepuffert)

    def __init__(self, settings, backend_factory, log: QPlainTextEdit | None = None, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.backend_factory = backend_factory
        self.project: cp.ChtProject | None = None
        self.geo = None
        self.current_run: str | None = None
        self._derived_cache: dict = {}
        self.thread: QThread | None = None
        self.external_busy = lambda: False      # vom Hauptfenster gesetzt (KI-Assistent rechnet)
        # Rückmeldung für den KI-Assistenten, der Schritte wie ein Knopfdruck startet: (Art, ok, Text)
        self.job_listener = None
        self.transparent_bodies: set[str] = set()      # Bauteile, die in der Grafik durchsichtig gezeigt werden
        self.last_result = None
        self._fail_text = ""
        self.worker: JobWorker | None = None
        self.job_kind = ""
        self._progress = StageProgress()
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(500)
        self._progress_timer.timeout.connect(self._tick_progress)
        # Zwischenstände während der Rechnung (Strömungsbild, Zielgrößen, Temperaturen)
        self._live_timer = QTimer(self)
        self._live_timer.setInterval(LIVE_INTERVAL_MS)
        self._live_timer.timeout.connect(self._live_tick)
        # Ziele und Residuen für den Rechenmonitor, auch wenn die Zwischenstände in der Grafik aus sind
        self._monitor_timer = QTimer(self)
        self._monitor_timer.setInterval(LIVE_INTERVAL_MS)
        self._monitor_timer.timeout.connect(self._monitor_tick)
        self._live = None                     # {"run_dir", "setup", "openfoam"} des laufenden Laufs
        self._live_goals = None               # Zielgrößen-Verläufe bis zur aktuellen Iteration
        self._live_sig = None
        self._live_future = None
        self._live_pool = None
        self._stage_line.connect(self._on_stage_line)

        # ---------------------------------------------------------- Seiten links
        self.pages = QStackedWidget()
        self._init_geometry_tools()
        self._init_flow_tools()
        self._add_page(self._build_geometry_page())

        fl_page = QWidget()
        fl = QVBoxLayout(fl_page)
        fl.addWidget(self._hh("Fluide", "fluids"))
        # Eigenschaften als Zeilen, je Fluid eine Spalte (passt in den schmalen Eigenschaftenbereich)
        self.fluid_table = QTableWidget(len(self.FLUID_ROWS), 0)
        self.fluid_table.itemChanged.connect(self._fluid_renamed)
        self.fluid_table.setVerticalHeaderLabels(self.FLUID_ROWS)
        self.fluid_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        fl.addWidget(self._build_subdomain())      # Fluidteilraum wie in Flow, über der Tabelle
        fl.addWidget(self.fluid_table)
        self.fluid_info = info_label(
            "Stoff: Luft/Abgas bzw. Wasser mit temperaturabhängigen Werten oder ein Stoff aus der Datenbank "
            "(Extras → Werkstoff- und Fluiddatenbank). Verschmutzung: Belag auf allen Wänden dieses Fluids "
            "(Ruß, Kalk). Brennstoff und Luftzahl λ ergeben den Taupunkt des Abgases – die Auswertung zeigt, wo "
            "Kondensat entsteht.")
        fl.addWidget(self.fluid_info)
        self._add_page(fl_page)

        so_page = QWidget()
        sl = QVBoxLayout(so_page)
        sl.addWidget(self._hh("Festkörper", "solids"))
        self.solid_table = QTableWidget(0, 5)
        self.solid_table.setHorizontalHeaderLabels(["Bauteil", "Volumen", "Werkstoff", "Wärmequelle", "Belag R_f"])
        self.solid_table.horizontalHeaderItem(3).setToolTip(
            "Wärmeleistung im Bauteil, z. B. Katalysator oder Heizpatrone (Halbmodell: Hälfte eingeben)")
        self.solid_table.horizontalHeaderItem(4).setToolTip(
            "Belag (Ruß, Kalk) nur auf diesem Bauteil, m²·K/W – ersetzt dort die Verschmutzung des Fluids; 0 = Fluidwert")
        self.solid_table.currentCellChanged.connect(self._on_solid_row)
        self.solid_table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)   # Spalten mit der Maus ziehen
        self.solid_table.horizontalHeader().setStretchLastSection(False)
        self.solid_table.setHorizontalScrollMode(QTableWidget.ScrollPerPixel)
        self.solid_table.setWordWrap(False)
        sl.addWidget(self.solid_table, 3)
        sl.addWidget(heading("Kontakte zwischen Bauteilen"))
        self.contact_table = QTableWidget(0, 5)
        self.contact_table.setHorizontalHeaderLabels(["Bauteile", "Fläche", "Kontakt", "R [m²·K/W]",
                                                      "Dünne Schichten"])
        self.contact_table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)   # Spalten mit der Maus ziehen
        self.contact_table.horizontalHeader().setStretchLastSection(False)
        self.contact_table.setHorizontalScrollMode(QTableWidget.ScrollPerPixel)
        self.contact_table.setWordWrap(False)
        self.contact_table.verticalHeader().hide()
        self.contact_table.currentCellChanged.connect(self._on_contact_row)
        sl.addWidget(self.contact_table, 2)
        sl.addWidget(info_label(
            "Berührende Bauteile sind ohne Angabe ideal verbunden (wie verschweißt). Für verschraubte oder "
            "gedichtete Verbindungen einen Kontaktwiderstand wählen, z. B. Flansch/Dichtung „Metall/Dichtung, "
            "verpresst“. Die Dichtung selbst bekommt oben ihren Werkstoff. Bauteile mit Kontaktwiderstand werden "
            "eigene Bereiche – das Netz wird dann neu erzeugt. Sehr dünne Teile, die das Netz nicht auflöst, "
            "werden nicht gerechnet."))
        self._add_page(so_page)

        mr_page = QWidget()
        ml = QVBoxLayout(mr_page)
        ml.addWidget(self._hh("Netz", "mesh"))
        mf = QFormLayout()
        self.cell = _spin(0.2, 100.0, 4.0, 2, "mm")
        self.level = QSpinBox()
        self.level.setRange(0, 5)
        self.level.setValue(2)
        self.stretch = _spin(1.0, 8.0, 1.0, 1, "×")
        self.processes = QSpinBox()
        from cfd_studio.core.resource_manager import process_limits

        p_max, p_default, p_tip = process_limits()
        self.processes.setRange(1, p_max)
        self.processes.setValue(p_default)
        self.processes.setToolTip(p_tip)
        mf.addRow("Grundzelle", self.cell)
        mf.addRow("Verfeinerung an Flächen", self.level)
        mf.addRow("Streckung längs", self.stretch)
        self.layers = QSpinBox()
        self.layers.setRange(0, 10)
        self.layers.setValue(0)
        self.layers.setSpecialValueText("aus")
        self.layers.setToolTip("Grenzschichtzellen: dünne, wandparallele Zellschichten an allen Fluidwänden "
                               "(snappyHexMesh „addLayers“). Genauerer Wärmeübergang und Druckverlust; "
                               "Kontrolle über y⁺ in den Ergebnissen.")
        self.layer_expansion = _spin(1.0, 2.0, 1.2, 2, "")
        self.layer_expansion.setToolTip("Wachstumsrate: jede Schicht ist so viel dicker als die vorige")
        self.layer_final = _spin(0.1, 1.0, 0.4, 2, "")
        self.layer_final.setToolTip("Dicke der äußersten Schicht relativ zur angrenzenden Netzzelle")
        mf.addRow("Grenzschichtzellen", self.layers)
        mf.addRow("Wachstumsrate", self.layer_expansion)
        mf.addRow("Äußerste Schicht (rel.)", self.layer_final)
        for g in split_form(mf, [("Globales Netz", [self.cell, self.level, self.stretch]),
                                 ("Grenzschicht", [self.layers, self.layer_expansion, self.layer_final])])[0]:
            ml.addWidget(g)
        self.mesh_hint = info_label("")
        ml.addWidget(self.mesh_hint)
        preview = QPushButton("Netzvorschau im Schnitt …")
        preview.setToolTip("Ungefähre Zellgrößen ansehen, bevor vernetzt wird")
        preview.clicked.connect(self.show_mesh_preview)
        ml.addWidget(preview)
        ml.addWidget(heading("Lokale Netze"))
        self.local_list = QListWidget()
        self.local_list.setMaximumHeight(110)
        self.local_list.itemDoubleClicked.connect(lambda _it: self.edit_local_mesh())
        self.local_list.currentRowChanged.connect(self._on_local_row)
        ml.addWidget(self.local_list)
        lrow = QHBoxLayout()
        for text, fn in (("Hinzufügen …", lambda: self.add_local_mesh()), ("Bearbeiten …", lambda: self.edit_local_mesh()),
                         ("Entfernen", lambda: self.remove_local_mesh())):
            b = QPushButton(text)
            b.clicked.connect(fn)
            lrow.addWidget(b)
        lrow.addStretch()
        ml.addLayout(lrow)
        self.local_meshes = []
        ml.addWidget(heading("Netz je Bereich"))
        self.mesh_table = QTableWidget(0, 5)
        self.mesh_table.setHorizontalHeaderLabels(["Bereich", "Zellen", "Nichtorthog. max", "Schiefe max",
                                                   "Bewertung"])
        self.mesh_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.mesh_table.horizontalHeader().setStretchLastSection(True)
        self.mesh_table.verticalHeader().hide()
        self.mesh_table.setMinimumHeight(120)
        ml.addWidget(self.mesh_table)
        self.mesh_verdict = QLabel("")
        self.mesh_verdict.setWordWrap(True)
        ml.addWidget(self.mesh_verdict)
        top = QHBoxLayout()
        self.mesh_view_btn = QPushButton("Netz anzeigen")
        self.mesh_view_btn.setToolTip("Netz aller Bereiche mit Zellkanten – beim Halbmodell auf der Symmetrieebene, "
                                      "sonst im Längsschnitt durch die Mitte")
        self.mesh_view_btn.clicked.connect(lambda: self.show_mesh())
        top.addWidget(self.mesh_view_btn)
        self.mesh_section_opt = QCheckBox("Schnitt selbst einstellen")
        top.addWidget(self.mesh_section_opt)
        self.mesh_context_opt = QCheckBox("Bauteil dahinter zeigen")
        self.mesh_context_opt.setChecked(True)
        self.mesh_context_opt.setToolTip("Hinter dem Netzschnitt die Bauteile als durchscheinende Fläche zeigen "
                                         "(zur Orientierung; per Maus drehen)")
        top.addStretch()
        ml.addLayout(top)
        ml.addWidget(self.mesh_context_opt)          # eigene Zeile: sonst breiter als die Spalte
        self.mesh_section_row = QWidget()
        mv = QHBoxLayout(self.mesh_section_row)
        mv.setContentsMargins(0, 0, 0, 0)
        mv.addWidget(QLabel("Netzschnitt:"))
        self.mesh_view_axis = QComboBox()
        for key, label in (("long", "Längsschnitt"), ("cross", "Querschnitt")):
            self.mesh_view_axis.addItem(label, key)
        mv.addWidget(self.mesh_view_axis)
        self.mesh_view_pos = _spin(0.0, 100.0, 50.0, 1, " %")
        self.mesh_view_pos.setToolTip("Lage des Schnitts (Längsschnitt beim Halbmodell: an der Symmetrieebene)")
        mv.addWidget(self.mesh_view_pos)
        sec_btn = QPushButton("Anzeigen")
        sec_btn.clicked.connect(lambda: self.show_mesh())
        mv.addWidget(sec_btn)
        ml.addWidget(self.mesh_section_row)
        self.mesh_section_row.setVisible(False)
        self.mesh_section_opt.toggled.connect(self.mesh_section_row.setVisible)
        self.check_btn = QPushButton("Netzqualität prüfen")
        self.check_btn.setToolTip("checkMesh für jeden Bereich (Fluide und Festkörper)")
        self.check_btn.clicked.connect(lambda: self.start_mesh_check())
        ml.addWidget(self.check_btn)
        qrow = QHBoxLayout()
        qrow.addWidget(QLabel("Netzdarstellung:"))
        self.mesh_quality_view = QComboBox()
        self.mesh_quality_view.addItem("Bereiche (Zellkanten)", "")
        from cfd_studio.core.cht_workflow import QUALITY_FIELDS as _QF
        for key, label in _QF.items():
            self.mesh_quality_view.addItem(f"Qualität: {label}", key)
        for key, label in _QF.items():
            self.mesh_quality_view.addItem(f"Schlechteste 1 % der Zellen: {label}", "bad:" + key)
        self.mesh_quality_view.setToolTip("Zellen nach Qualität einfärben (blau = gut, rot = schlecht). "
                                          "Die Daten schreibt checkMesh beim Vernetzen.")
        self.mesh_quality_view.currentIndexChanged.connect(
            lambda: self._mesh_ready() and self.show_mesh())
        qrow.addWidget(self.mesh_quality_view, 1)
        ml.addLayout(qrow)
        self.island_btn = QPushButton("Vorschlag gegen abgetrennte Bauteile übernehmen")
        self.island_btn.setToolTip("Legt ein lokales Netz für die im Netz abgetrennten Bauteile und ihre "
                                   "Kontaktpartner an (zwei Stufen feiner). Danach neu vernetzen.")
        self.island_btn.clicked.connect(lambda: self.apply_island_suggestion())
        self.island_btn.setVisible(False)
        ml.addWidget(self.island_btn)
        ml.addWidget(info_label(
            "Zellgröße an den Flächen = Grundzelle / 2^Verfeinerung. In engen Spalten mindestens 3 Zellen. "
            "„Streckung längs“ > 1 verlängert die Zellen entlang der längsten Achse (lange gerade Kanäle). "
            "Grenzschichtzellen (z. B. 3) verbessern den Wärmeübergang an den Wänden; ob sie reichen, zeigt "
            "y⁺ in den Ergebnissen (Mitte, Reiter „Wand y⁺“)."))
        ml.addStretch()
        self._add_page(mr_page)
        res_page = QWidget()
        rl = QVBoxLayout(res_page)
        rl.addWidget(self._hh("Ergebnis", "results"))
        self.run_label = QLabel("Noch keine Berechnung.")
        self.run_label.setWordWrap(True)
        rl.addWidget(self.run_label)
        # Rechenmonitor während der Rechnung (wie „Solver Monitor“ in SolidWorks Flow)
        self.live_monitor = QLabel()
        self.live_monitor.setWordWrap(True)
        self.live_monitor.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.live_monitor.setStyleSheet("QLabel { background: #f3f7fb; border: 1px solid #c9d6e3; "
                                        "border-radius: 3px; padding: 4px; }")
        self.live_monitor.setVisible(False)
        rl.addWidget(self.live_monitor)
        self.view_combo = QComboBox()
        for key, label in (("cut", "Längsschnitt (Fluide und Festkörper)"),
                           ("solid_surface", "Festkörperoberflächen"),
                           ("wall_flux", "Wandwärmestromdichte (Fluidwände)"),
                           ("dew", "Taupunkt: Wandflächen mit Kondensat (Gas)"),
                           ("yplus", "Wand y⁺ (Grenzschichtauflösung)"),
                           ("streamlines", "Stromlinien (alle Fluide)")):
            self.view_combo.addItem(label, key)
        self.view_combo.currentIndexChanged.connect(self._on_result_view)
        self.field_combo = QComboBox()
        for key, label in (("T", "Temperatur"), ("U_mag", "Geschwindigkeit"), ("p_pa", "Druck"),
                           ("k", "Turbulenz (k)")):
            self.field_combo.addItem(label, key)
        self.field_combo.currentIndexChanged.connect(self._on_result_field)
        self.own_scales = QCheckBox("Eigene Farbskala je Fluid")
        self.own_scales.setChecked(True)
        self.own_scales.setToolTip("Jedes Fluid bekommt eine eigene Farbskala: Auch kleine Unterschiede im Wasser "
                                   "neben heißem Gas werden sichtbar. Festkörper teilen sich die Skala mit dem "
                                   "Fluid, dessen Werte am weitesten auseinanderliegen.")
        self.own_scales.toggled.connect(self._on_result_field)
        self.cut_pos = QDoubleSpinBox()
        self.cut_pos.setRange(0.0, 100.0)
        self.cut_pos.setDecimals(1)
        self.cut_pos.setSuffix(" %")
        self.cut_pos.setValue(50.0)
        self.cut_pos.setToolTip("Lage der Schnittebene quer zur kleinsten Ausdehnung (Halbmodell: an der Symmetrieebene)")
        self.cut_pos.editingFinished.connect(self._on_result_field)
        ff = QFormLayout()
        ff.addRow("Darstellung", self.view_combo)
        ff.addRow("Größe im Schnitt", self.field_combo)
        ff.addRow("Lage des Schnitts", self.cut_pos)
        ff.addRow("", self.own_scales)
        # Farbskala: Minimum/Maximum der gezeigten Größe (z. B. Temperatur) fest vorgeben – gleich wie
        # Rechtsklick auf die Skala in der Grafik; bleibt beim Wechsel von Lauf und Darstellung erhalten
        srow = QHBoxLayout()
        self.scale_min, self.scale_max = CompactDoubleSpinBox(), CompactDoubleSpinBox()
        for w, tip in ((self.scale_min, "Unteres Ende der Farbskala"), (self.scale_max, "Oberes Ende der Farbskala")):
            w.setDecimals(4)
            w.setRange(-1e12, 1e12)
            w.setKeyboardTracking(False)
            w.setToolTip(tip + " (Eingabe mit Enter übernehmen)")
            w.setMinimumWidth(90)
            w.editingFinished.connect(self._on_scale_edited)
        self.scale_auto = QPushButton("Automatisch")
        self.scale_auto.setToolTip("Farbskala wieder aus dem kleinsten und größten Wert des Ergebnisses")
        self.scale_auto.clicked.connect(lambda: self.view3d.colorbar.set_range(None))
        srow.addWidget(QLabel("Min"))
        srow.addWidget(self.scale_min, 1)
        srow.addWidget(QLabel("Max"))
        srow.addWidget(self.scale_max, 1)
        self.scale_label = QLabel("Farbskala")
        ff.addRow(self.scale_label, srow)
        ff.addRow("", self.scale_auto)
        rl.addLayout(ff)
        self.live_check = QCheckBox("Zwischenstände während der Rechnung zeigen")
        self.live_check.setChecked(True)
        self.live_check.setToolTip(
            f"Alle {LIVE_INTERVAL_MS // 1000} s den neuesten gespeicherten Stand zeigen: Längsschnitt der Strömung "
            "(Größe wie oben), Zielgrößen-Verläufe und – sobald die Energierechnung läuft – Temperaturen")
        self.live_check.toggled.connect(self._on_live_toggled)
        rl.addWidget(self.live_check)
        rl.addWidget(info_label("Festkörper werden im Schnitt mit ihrer Temperatur gezeigt (bei Geschwindigkeit und "
                                "Druck grau). Alle Kennwerte stehen in der Tabelle „Ergebnisse“ (Mitte)."))
        bl = QHBoxLayout()
        self.export_btn = QPushButton("Tabelle exportieren (CSV)…")
        self.export_btn.clicked.connect(self.export_results)
        self.compare_btn = QPushButton("Läufe vergleichen")
        self.compare_btn.clicked.connect(lambda: self.compare_runs())
        bl.addWidget(self.export_btn)
        bl.addWidget(self.compare_btn)
        rl.addLayout(bl)
        self.paraview_btn = QPushButton("Für ParaView speichern")
        self.paraview_btn.setToolTip("Angezeigten Lauf als eine VTK-Datei (.vtm) speichern: je Fluid, Fluidwand und "
                                     "Festkörper ein Block, Temperatur in °C, Druck in Pa. In ParaView mit "
                                     "„File > Open“ öffnen. Der Ordner wird danach geöffnet.")
        self.paraview_btn.clicked.connect(lambda: self.export_paraview())
        rl.addWidget(self.paraview_btn)
        self.ref_btn = QPushButton("Referenzwerte (SolidWorks, Messung) …")
        self.ref_btn.setToolTip("Vergleichswerte eingeben – jeder Lauf zeigt dann die Abweichung (Tabelle und Bericht)")
        self.ref_btn.clicked.connect(lambda: self.edit_references())
        self.meas_btn = QPushButton("Messwerte importieren (CSV) …")
        self.meas_btn.setToolTip("Prüfstandsdaten (Größe;Wert[;Unsicherheit]) laden und mit der Rechnung "
                                 "vergleichen – Toleranz = Messunsicherheit, sonst 5 K bzw. 10 %")
        self.meas_btn.clicked.connect(lambda: self.import_measurements())
        rl.addWidget(self.ref_btn)
        rl.addWidget(self.meas_btn)
        self.images_btn = QPushButton("Bilder für den Bericht …")
        self.images_btn.setToolTip("Mit „Für Bericht festhalten“ (unter der 3D-Ansicht) gespeicherte Standbilder "
                                   "ordnen, beschriften, löschen")
        self.images_btn.clicked.connect(self.manage_images)
        rl.addWidget(self.images_btn)
        self.anim_btn = QPushButton("Animation: Querschnitt (GIF) …")
        self.anim_btn.setToolTip("Schnittebene wandert entlang der längsten Achse; Größe wie unter „Größe im Schnitt“")
        self.anim_btn.clicked.connect(lambda: self.animate_cut())
        rl.addWidget(self.anim_btn)
        self.orbit_btn = QPushButton("Animation: Rundumsicht (MP4/GIF) …")
        self.orbit_btn.setToolTip("Dreht die gewählte Darstellung (z. B. Stromlinien, Hotspots) einmal um das Modell")
        self.orbit_btn.clicked.connect(lambda: self.animate_orbit())
        rl.addWidget(self.orbit_btn)
        rl.addStretch()
        self._add_page(res_page)
        self._add_page(self._build_wall_page())
        self._add_page(self._build_goal_page())
        self.solver = QComboBox()
        self.solver.addItem("OpenFOAM chtMultiRegionSimpleFoam (Standard, temperaturabhängig)", "openfoam")
        self.solver.addItem("CFD Studio (derzeit nicht verwendet)", "own")
        self.solver.model().item(1).setEnabled(False)        # im Programm vorhanden, aber nicht wählbar
        self.iterations = QSpinBox()
        self.iterations.setRange(100, 100000)
        self.iterations.setValue(3000)
        self.iterations.setSingleStep(500)
        sv_page = QWidget()
        svl = QVBoxLayout(sv_page)
        svl.addWidget(self._hh("Rechensteuerung", "solver"))
        sf = QFormLayout()
        sf.addRow("Löser", self.solver)
        sf.addRow("Prozesse (Kerne)", self.processes)
        sf.addRow("Iterationen (OpenFOAM)", self.iterations)
        self.map_previous = QCheckBox("Startwerte vom vorherigen Netz übernehmen")
        self.map_previous.setChecked(True)
        self.map_previous.setToolTip(
            "Die Rechnung startet aus den Ergebnissen des letzten Laufs statt aus der Ruhe – auch nach einer "
            "Neuvernetzung (feineres Netz, Grenzschichtzellen): die Felder werden mit OpenFOAM mapFields auf das "
            "neue Netz übertragen. Spart Iterationen; gilt für beide Löser. Passt der letzte Lauf nicht "
            "(andere Bereiche), startet die Rechnung normal.")
        sf.addRow("Startwerte", self.map_previous)
        self.own_start = QCheckBox("Eigene Starttemperaturen (OpenFOAM)")
        self.own_start.setToolTip("Fluide und Festkörper starten mit diesen Temperaturen statt mit denen des Vorlaufs. "
                                  "Ändert nur den Weg zur stationären Lösung, nicht das Ergebnis.")
        sf.addRow("", self.own_start)
        self.t_start_fluid = CompactDoubleSpinBox()
        self.t_start_solid = CompactDoubleSpinBox()
        for w, text in ((self.t_start_fluid, "Starttemperatur Fluide"), (self.t_start_solid, "Starttemperatur Festkörper")):
            w.setRange(-100.0, 1500.0)
            w.setDecimals(1)
            w.setValue(20.0)
            w.setSuffix(" °C")
            w.setEnabled(False)
            sf.addRow(text, w)
            self.own_start.toggled.connect(w.setEnabled)
        self.temp_dep = QCheckBox("Temperaturabhängige Stoffwerte je Zelle (c_p, λ, μ)")
        self.temp_dep.setChecked(True)
        self.temp_dep.setToolTip("CFD-Studio-Löser: Stoffwerte von Abgas/Luft und Wasser in jeder Zelle aus ihrer "
                                 "Temperatur statt bei der mittleren Temperatur – genauer bei großen "
                                 "Temperaturunterschieden (z. B. Abgas 320 → 90 °C), etwas längere Rechnung.")
        sf.addRow("Physik", self.temp_dep)
        self.solid_temp_dep = QCheckBox("Festkörper: Wärmeleitfähigkeit λ(T)")
        self.solid_temp_dep.setChecked(True)
        self.solid_temp_dep.setToolTip("Werkstoffe mit Temperaturtabelle (Datenbank, eigene Werkstoffe): λ je Zelle aus "
                                       "dem Temperaturfeld, iterativ. Aus: fester Wert. OpenFOAM: λ bei der mittleren "
                                       "Eintrittstemperatur. Edelstahl 1.4301: λ steigt von 15 auf 25 W/(m·K) bis 700 °C.")
        sf.addRow("", self.solid_temp_dep)
        self.second_order = QCheckBox("Energie: Konvektion 2. Ordnung (genauer)")
        self.second_order.setChecked(True)
        self.second_order.setToolTip("Begrenztes Verfahren 2. Ordnung (verzögerte Korrektur) statt Aufwind 1. Ordnung: "
                                     "Temperaturfronten werden weniger verschmiert, Ergebnisse hängen weniger vom Netz ab. "
                                     "Etwas längere Energierechnung.")
        sf.addRow("", self.second_order)
        self.condensation = QCheckBox("Kondensation des Wasserdampfs im Abgas rechnen")
        self.condensation.setToolTip("Wände unter dem Taupunkt: Kondensatmenge und frei werdende Verdampfungswärme "
                                     "(nur Gas mit Wasserdampf). Aus: nur Warnung (Taupunkt-Auswertung).\n"
                                     "Mit OpenFOAM rechnet eine eigene Bibliothek die Wandkondensation direkt mit "
                                     "(Dampftransport, Massensenke an der Wand). Für OpenFOAM direkt unter Windows liegt "
                                     "sie fertig bei, in WSL2 und Linux wird sie beim ersten Lauf übersetzt (braucht "
                                     "wmake und g++). Filmdicke, Abtropfen und Ablauf sind nicht abgebildet.")
        sf.addRow("", self.condensation)
        self.cond_start = QSpinBox()
        self.cond_start.setRange(0, 1_000_000)
        self.cond_start.setSingleStep(100)
        self.cond_start.setValue(500)
        self.cond_start.setToolTip("Nur OpenFOAM: bis zu dieser Iteration wird trocken eingeschwungen, erst dann "
                                   "beginnt die Kondensation.")
        sf.addRow("Kondensation ab Iteration", self.cond_start)
        self.cond_ramp = QSpinBox()
        self.cond_ramp.setRange(0, 100_000)
        self.cond_ramp.setSingleStep(50)
        self.cond_ramp.setValue(200)
        self.cond_ramp.setToolTip("Nur OpenFOAM: über so viele Iterationen wird die Kondensation eingeblendet. Die "
                                  "Rechnung braucht danach noch mindestens 300 Iterationen.")
        sf.addRow("Rampe (Iterationen)", self.cond_ramp)
        self.bridge_islands = QCheckBox("Abgetrennte Bauteilteile ankoppeln")
        self.bridge_islands.setChecked(True)
        self.bridge_islands.setToolTip("CFD-Studio-Löser: Geht im Netz eine dünne Wand verloren, hängt ein Teil eines "
                                       "Bauteils (z. B. eine Kappe) frei im Fluid. Ein: Es wird über die Kontaktfläche "
                                       "aus dem CAD wärmeleitend angekoppelt (Ergebnisqualität: Warnung). Aus: Es "
                                       "tauscht nur mit dem Fluid Wärme (Temperatur meist viel zu hoch).")
        sf.addRow("", self.bridge_islands)
        from cfd_studio.solver.cht_case import GRAVITY_CHOICES

        self.gravity = QComboBox()
        for key, label in GRAVITY_CHOICES.items():
            self.gravity.addItem(label, key)
        self.gravity.setToolTip("Auftrieb/natürliche Konvektion, z. B. Wasserseite bei stehender Pumpe (Volumenstrom 0). "
                                "Nur mit dem OpenFOAM-Löser; Flüssigkeiten dann mit Boussinesq-Näherung.")
        sf.addRow("Schwerkraft", self.gravity)
        from cfd_studio.solver.cht_case import TURBULENCE_MODELS

        self.turbulence = QComboBox()
        for key, label in TURBULENCE_MODELS.items():
            self.turbulence.addItem(label, key)
        self.turbulence.setToolTip("Turbulenzmodell der Strömung. Nur mit dem OpenFOAM-Löser; der CFD-Studio-Löser "
                                   "rechnet mit seinem eigenen Modell. Zum Gegenprüfen eines Ergebnisses ein "
                                   "zweites Modell rechnen und beide Läufe vergleichen.")
        sf.addRow("Turbulenzmodell", self.turbulence)
        from cfd_studio.solver.cht_case import RADIATION_MODELS

        self.radiation = QComboBox()
        for key, label in RADIATION_MODELS.items():
            self.radiation.addItem(label, key)
        self.radiation.setToolTip("Wärmestrahlung im Gas (nur OpenFOAM-Löser). P1: schnell, für optisch dicke Gase; "
                                  "fvDOM: genauer, aber deutlich langsamer. Strahlung zwischen Gas und Wand, "
                                  "kein Strahlungsaustausch zwischen Wänden (viewFactor ist nicht eingebaut).")
        sf.addRow("Strahlung", self.radiation)
        self.wall_emissivity = QDoubleSpinBox()
        self.wall_emissivity.setRange(0.0, 1.0)
        self.wall_emissivity.setSingleStep(0.05)
        self.wall_emissivity.setDecimals(2)
        self.wall_emissivity.setToolTip("Emissionsgrad der Wände (Stahl blank ca. 0,3, oxidiert/lackiert 0,8–0,9).")
        sf.addRow("Emissionsgrad Wand", self.wall_emissivity)
        self.gas_absorption = QDoubleSpinBox()
        self.gas_absorption.setRange(0.0, 100.0)
        self.gas_absorption.setDecimals(3)
        self.gas_absorption.setSuffix(" 1/m")
        self.gas_absorption.setToolTip("Absorptionskoeffizient des Gases. Richtwert: reiner Luft ≈ 0, Abgas mit "
                                       "CO₂/H₂O je nach Weglänge ca. 0,1–1 1/m – bitte für das Gas prüfen.")
        sf.addRow("Absorption Gas", self.gas_absorption)
        self.heat_tol = QDoubleSpinBox()
        self.heat_tol.setRange(0.0, 10.0)
        self.heat_tol.setDecimals(2)
        self.heat_tol.setSingleStep(0.1)
        self.heat_tol.setSuffix(" %")
        self.heat_tol.setValue(0.5)
        self.heat_tol.setSpecialValueText("aus")
        self.heat_tol.setToolTip("OpenFOAM: Die Rechnung endet vorzeitig, wenn sich der Wärmestrom jedes Fluids im "
                                 "Analysefenster (letzte 20 % der Iterationen, 50 bis 300) um weniger als diesen Wert "
                                 "ändert – zusätzlich zu Druckverlust und Geschwindigkeit. „aus“: nur diese beiden. "
                                 "Eigene Zielgrößen im Analysebaum haben Vorrang.")
        sf.addRow("Wärmestrom konvergiert bei", self.heat_tol)
        self.options_btn = QPushButton("Berechnungsoptionen …")
        self.options_btn.setToolTip("Beenden, Lösen und Speichern in einem Fenster")
        self.options_btn.clicked.connect(lambda: self.open_calculation_options())
        svl.addWidget(self.options_btn, 0, Qt.AlignLeft)
        for g in split_form(sf, [
                ("Löser", [self.solver, self.processes, self.iterations, self.map_previous, self.own_start,
                            self.t_start_fluid, self.t_start_solid, self.heat_tol]),
                ("Physik", [self.temp_dep, self.solid_temp_dep, self.second_order, self.condensation,
                            self.cond_start, self.cond_ramp, self.bridge_islands, self.gravity, self.turbulence]),
                ("Strahlung", [self.radiation, self.wall_emissivity, self.gas_absorption])])[0]:
            svl.addWidget(g)
        self.solver_hint = info_label("")
        svl.addWidget(self.solver_hint)
        self.selftest_btn = QPushButton("Selbsttest: Beispiel klein durchrechnen …")
        self.selftest_btn.setToolTip("Prüft auf diesem Rechner Zerlegung, Netz und beide Löser am Beispiel-"
                                     "Wärmetauscher (etwa 5 Minuten). Ergebnis: „Alles OK“ oder der genaue Fehler.")
        self.selftest_btn.clicked.connect(lambda: self.start_selftest())
        svl.addWidget(self.selftest_btn, 0, Qt.AlignLeft)
        self.resume_btn = QPushButton("Abgebrochene OpenFOAM-Rechnung fortsetzen …")
        self.resume_btn.setToolTip("Rechnet einen abgebrochenen OpenFOAM-Lauf (Absturz, „wsl --shutdown“, "
                                   "Abbruch) ab dem letzten gespeicherten Zwischenstand weiter (Abstand: "
                                   "Berechnungsoptionen, Reiter Speichern).")
        self.resume_btn.clicked.connect(lambda: self.resume_openfoam())
        svl.addWidget(self.resume_btn, 0, Qt.AlignLeft)
        self.solver.currentIndexChanged.connect(self._update_solver_hint)
        self.condensation.toggled.connect(self._update_solver_hint)
        self._update_solver_hint()
        svl.addStretch()
        self._add_page(sv_page)
        from cfd_studio.ui.feature_editor import FeatureEditor

        self.feature_editor = FeatureEditor()
        self.feature_editor.changed.connect(self._on_feature_changed)
        self.feature_editor.face_requested.connect(
            lambda: self.view3d.cuts.request_face(self.feature_editor.feature))
        self.feature_editor.export_requested.connect(
            lambda: self.view3d.export_paths(self.feature_editor.feature))
        self.feature_editor.play_requested.connect(
            lambda on: self.feature_editor.set_playing(self.view3d.play_flow(on)))
        self.feature_editor.animation_requested.connect(lambda: self.view3d.save_flow_animation())
        self.feature_editor.face_cancelled.connect(
            lambda: self.view3d.cuts.cancel() if hasattr(self, "view3d") else None)
        self.feature_editor.parameter.context = self._editor_context
        self.feature_editor.delete_requested.connect(lambda: self.delete_feature(self.feature_editor.feature))
        self._add_page(self.feature_editor)
        self._add_page(self._build_lid_page())
        self._add_page(self._build_leak_page())
        self._add_page(self._build_domain_page())
        self._add_page(self._build_equation_page())
        self._add_page(self._build_boundary_page())
        for build in (self._build_porous_page, self._build_fan_page, self._build_fixed_page):
            self._add_page(build())
        self.local_page = local_mesh_page.LocalMeshPage(self)
        self._add_page(self.local_page)
        self.page_index = {"geometry": 0, "fluids": 1, "solids": 2, "mesh": 3, "results": 4, "walls": 5, "goals": 6,
                           "solver": 7, "feature": 8, "lids": 9, "leak": 10, "domain": 11, "equation": 12,
                           "boundary": 13, "porous": 14, "fan": 15, "fixedT": 16, "local": 17}

        # Analysebaum wie in SolidWorks Flow Simulation
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        self.tree.currentItemChanged.connect(self._on_tree_item)
        self.tree.itemDoubleClicked.connect(self._on_tree_double)
        self.tree.itemChanged.connect(self._on_tree_check)
        for key, fn in (("F2", self.rename_entry), ("Del", self.delete_entry)):
            QShortcut(QKeySequence(key), self.tree, activated=lambda f=fn: f(self.tree.currentItem()),
                      context=Qt.WidgetShortcut)
        # Baum oben, Eigenschaften darunter. Die Seiten scrollen, damit eine lange Seite (z. B.
        # Rechensteuerung) auf kleinen Bildschirmen den Baum nicht zusammendrückt.
        # Wie SolidWorks Flow Simulation: feste linke Spalte mit Icon-Leiste, Analysebaum und Eigenschaften.
        self.tree.setMinimumHeight(0)
        for key in ("geometry", "solids", "mesh", "solver", "lids", "domain", "equation"):
            group_page(self.pages.widget(self.page_index[key]).widget(),
                       "Bauteile" if key in ("geometry", "solids") else "")
        group_page(self.wall_editor)
        fit_pages(self.pages)                     # große Schrift: nichts breiter als die Spalte
        left = self.sidebar = FlowSidebar(self.tree, self.pages, 400)
        left.item_opened.connect(self._open_item)
        left.page_opened.connect(lambda: self.open_page())
        left.closed.connect(self._on_sidebar_closed)
        for w in (self.cell, self.stretch):
            w.valueChanged.connect(self._update_mesh_hint)
        self.level.valueChanged.connect(self._update_mesh_hint)
        self.layers.valueChanged.connect(self._update_mesh_hint)

        # ---------------------------------------------------------- Mitte/rechts
        self.view3d = View3DPanel(static=getattr(settings, "view3d", "interactive") == "static",
                                  mouse=getattr(settings, "mouse", "solidworks"),
                                  mouse_opts=_mouse_options(settings))
        self.view3d.parameter_context = self.parameter_context
        self.view3d.flow_stopped.connect(lambda: self.feature_editor.set_playing(False))
        self.view3d.point_picked.connect(self.take_point)
        self.view3d.wants_face = lambda: self.feature_open() and self.feature_editor.wants_face()
        self.view3d.cuts.moved.connect(self._on_cut_moved)
        self.view3d.enable_report_snapshots(True)
        self.view3d.snapshot_requested.connect(lambda: self.snapshot())
        self.view3d.face_picked.connect(self._on_face_picked)
        self.view3d.scale_shown.connect(self._sync_scale)
        from cfd_studio.ui.field_bar import FieldBar

        self.field_bar = FieldBar()
        self.field_bar.chosen.connect(self._choose_bar_field)
        self.view3d.layout().insertWidget(0, self.field_bar)
        self.view3d.scale_shown.connect(self._sync_field_bar)
        self.view3d.field_source = self._field_choices
        self.view3d.field_chosen.connect(self._on_field_chosen)
        self.view3d.colorbar.changed.connect(self._sync_scale)
        self._sync_scale()
        self.results = QTableWidget(0, 3)
        self.results.setHorizontalHeaderLabels(["Größe", "Wert", "Bemerkung"])
        self.results.verticalHeader().hide()
        self.results.verticalHeader().setDefaultSectionSize(22)
        self.result_rows: list[tuple[str, str, str, str]] = []
        self.compare = QTableWidget(0, 1)
        self.compare.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.compare.verticalHeader().hide()
        self.compare.verticalHeader().setDefaultSectionSize(22)
        self.results.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.results.horizontalHeader().setStretchLastSection(True)
        self.center = GraphicsTabs(self.view3d)     # Grafik bleibt immer sichtbar, Reiter darunter
        self.center.addTab(self.view3d, "Grafik")
        self.center.addTab(self.results, "Ergebnisse")
        self.center.addTab(self._build_max_tab(), "Maximaltemperaturen")
        self.center.addTab(self._build_surface_tab(), "Flächen")
        self.center.addTab(self._build_profile_tab(), "Temperaturverlauf")
        self.center.addTab(self._build_goal_tab(), "Zielgrößen")
        self.center.addTab(self._build_yplus_tab(), "Wand y⁺")
        self.center.addTab(self._build_transient_tab(), "Zeitverlauf")
        self.center.addTab(self._build_mesh_study_tab(), "Netzstudie")
        self.center.addTab(self._build_conv_tab(), "Konvergenz")
        self.center.addTab(self._build_study_tab(), "Parameterstudie")
        self.center.addTab(self._build_case_tab(), "Fallstudie")
        self.center.tall.update({self.center.widget(self.center.count() - 1), self.center.widget(self.center.count() - 2)})
        self.center.addTab(self.compare, "Vergleich")
        self.center.addTab(self._build_variant_tab(), "Varianten")
        self.center.addTab(self._build_fem_tab(), "Festigkeit")
        self.center.set_groups(self.TAB_GROUPS)
        self.center.currentChanged.connect(self._on_center_tab)
        split = QSplitter(Qt.Horizontal)
        split.setHandleWidth(0)
        split.setChildrenCollapsible(False)
        if log is None:                     # eigenständig (Tests): eigenes Protokoll unter der Grafik
            log = QPlainTextEdit()
            log.setReadOnly(True)
            right = QSplitter(Qt.Vertical)
            right.addWidget(graphics_stage(self.view3d, self.center, left))
            right.addWidget(log)
            split.addWidget(right)
        else:
            split.addWidget(graphics_stage(self.view3d, self.center, left))
        self.log = log
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)
        self._tree_timer = QTimer(self)
        self._tree_timer.setSingleShot(True)
        self._tree_timer.setInterval(400)
        self._tree_timer.timeout.connect(self._on_tree_timer)
        for w in (self.cell, self.stretch, self.layer_expansion, self.layer_final):
            w.valueChanged.connect(self._tree_timer.start)
        for w in (self.level, self.layers, self.processes, self.iterations):
            w.valueChanged.connect(self._tree_timer.start)
        self.solver.currentIndexChanged.connect(self._tree_timer.start)
        self.temp_dep.toggled.connect(self._tree_timer.start)
        self.solid_temp_dep.toggled.connect(self._tree_timer.start)
        self.condensation.toggled.connect(self._tree_timer.start)
        self.cond_start.valueChanged.connect(self._tree_timer.start)
        self.cond_ramp.valueChanged.connect(self._tree_timer.start)
        self.gravity.currentIndexChanged.connect(self._tree_timer.start)
        self.turbulence.currentIndexChanged.connect(self._tree_timer.start)
        self.heat_tol.valueChanged.connect(self._tree_timer.start)
        self.turbulence.currentIndexChanged.connect(self._update_solver_hint)
        self.radiation.currentIndexChanged.connect(self._tree_timer.start)
        self.radiation.currentIndexChanged.connect(self._update_solver_hint)
        self.wall_emissivity.valueChanged.connect(self._tree_timer.start)
        self.gas_absorption.valueChanged.connect(self._tree_timer.start)
        self.map_previous.toggled.connect(self._tree_timer.start)
        self.own_start.toggled.connect(self._tree_timer.start)
        self.t_start_fluid.valueChanged.connect(self._tree_timer.start)
        self.t_start_solid.valueChanged.connect(self._tree_timer.start)
        self.second_order.toggled.connect(self._tree_timer.start)
        self.bridge_islands.toggled.connect(self._tree_timer.start)
        self.gravity.currentIndexChanged.connect(self._update_solver_hint)
        self._update_actions()
        self._update_mesh_hint()

    # ---------------------------------------------------- Zielgrößen (Goals)
    def _build_goal_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.addWidget(self._hh("Zielgrößen (Goals)", "goals"))
        lay.addWidget(info_label(
            "Die Zielgrößen werden in jeder Iteration aufgezeichnet. Sind alle mit "
            "„Konvergenz“ markierten in ihrem Analysefenster stabil (Schwankung kleiner als die Toleranz), endet "
            "die Strömungsrechnung. Temperaturgrößen entstehen in der Energierechnung und werden als Endwert "
            "ausgewiesen. Ohne Eintrag gelten Totaldruckverlust und mittlere Geschwindigkeit je Fluid."))
        self.goal_table = QTableWidget(0, 5)
        self.goal_table.setHorizontalHeaderLabels(["Name", "Fluid", "Größe", "Konvergenz", "Toleranz"])
        self.goal_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.goal_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.goal_table.verticalHeader().hide()
        lay.addWidget(self.goal_table, 1)
        self.goal_table.itemChanged.connect(lambda item: self._store_goal(item.row()))
        row = QHBoxLayout()
        for text, fn in (("Neu", lambda: self.add_goal()), ("Gleichung …", lambda: self.insert_equation()),
                         ("Löschen", self.remove_goal), ("Standard", self.default_goals)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        self.goals: list = []
        return page

    def _goal_fluids(self) -> list[str]:
        names = []
        for c in range(self.fluid_table.columnCount()):
            it = self.fluid_table.item(0, c)
            if it is not None:
                names.append("".join(ch for ch in it.text().strip().lower() if ch.isalnum()) or f"fluid{c + 1}")
        return names

    def _fluid_renamed(self, item) -> None:
        """Ziele und Wandbedingungen nennen Fluide beim Namen: nach dem Umbenennen nachführen."""
        if item.row() != 0:
            return
        moved, t = {}, self.fluid_table
        for col, name in enumerate(self._goal_fluids()):
            it = t.item(0, col)
            old = it.data(Qt.UserRole + 1) if it is not None else None
            if old and old != name:
                moved[old] = name
                t.blockSignals(True)
                it.setData(Qt.UserRole + 1, name)
                t.blockSignals(False)
        if not moved:
            return
        for g in self.goals:
            g.fluid = moved.get(g.fluid, g.fluid)
        for w in self.walls:
            w.targets = [f"fluid:{moved[x[6:]]}" if x.startswith("fluid:") and x[6:] in moved else x
                         for x in w.targets]
        self._fill_goal_table()
        self._refresh_wall_list()
        self._tree_timer.start()

    def _fill_goal_table(self) -> None:
        from cfd_studio.solver.goals import QUANTITIES

        t = self.goal_table
        t.blockSignals(True)
        t.setRowCount(0)
        fluids = self._goal_fluids()
        for g in self.goals:
            r = t.rowCount()
            t.insertRow(r)
            t.setItem(r, 0, QTableWidgetItem(g.name))
            fc = QComboBox()
            for n in fluids:
                fc.addItem(n, n)
            if g.fluid not in fluids:
                fc.addItem(g.fluid, g.fluid)
            fc.setCurrentIndex(fc.findData(g.fluid))
            qc = QComboBox()
            for key, (label, unit, iterative) in QUANTITIES.items():
                qc.addItem(f"{label} [{unit}]" + ("" if iterative else " – Endwert"), key)
            qc.setCurrentIndex(max(0, qc.findData(g.quantity)))
            conv = QCheckBox()
            conv.setChecked(g.convergence)
            tol = _spin(0.01, 50.0, g.tolerance * 100, 2, "%")
            t.setCellWidget(r, 1, fc)
            t.setCellWidget(r, 2, qc)
            t.setCellWidget(r, 3, conv)
            t.setCellWidget(r, 4, tol)

            def changed(*_a, r=r):
                self._store_goal(r)

            fc.currentIndexChanged.connect(changed)
            qc.currentIndexChanged.connect(changed)
            conv.toggled.connect(changed)
            tol.valueChanged.connect(changed)
        t.blockSignals(False)

    def _store_goal(self, r: int) -> None:
        from cfd_studio.solver.goals import QUANTITIES

        if not 0 <= r < len(self.goals):
            return
        t = self.goal_table
        g = self.goals[r]
        old = g.name
        new = (t.item(r, 0).text().strip() if t.item(r, 0) else "") or old
        if new != old:
            g.name = unique_name(new, [x for x in self.goals if x is not g] + self.equations)
            eg.rename(self.equations, old, g.name)
            if g.name != new:
                t.blockSignals(True)
                t.item(r, 0).setText(g.name)
                t.blockSignals(False)
        fluid = t.cellWidget(r, 1).currentData()
        if g.opening and fluid != g.fluid:
            self._move_opening_goal(r, g, fluid)
        g.fluid = fluid
        g.quantity = t.cellWidget(r, 2).currentData()
        g.convergence = t.cellWidget(r, 3).isChecked() and QUANTITIES[g.quantity][2]
        g.tolerance = t.cellWidget(r, 4).value() / 100.0
        self._tree_timer.start()

    def _move_opening_goal(self, r: int, goal, fluid: str) -> None:
        """Flächenziel nach einem Fluidwechsel: die Öffnung des alten Fluids gibt es beim neuen nicht. Es
        wandert an dessen entsprechenden Ein- bzw. Auslass, sonst gilt es für das ganze Fluid."""
        from cfd_studio.ui.boundary_page import GOAL_NAMES, opening_goal_name

        setup = self.current_setup()
        fluids = {f.name: f for f in setup.fluids}
        old, new = fluids.get(goal.fluid), fluids.get(fluid)
        opening = ""
        if old is not None and new is not None and goal.opening in (old.inlet, old.outlet):
            opening = new.inlet if goal.opening == old.inlet else new.outlet
        others = [x for x in self.goals if x is not goal] + self.equations
        automatic = old is not None and goal.quantity in GOAL_NAMES and re.sub(r" \d+$", "", goal.name) == re.sub(
            r" \d+$", "", opening_goal_name(setup, [], goal.fluid, goal.opening, goal.quantity))
        goal.opening = opening
        if automatic and opening:                  # nach der alten Öffnung benannt: Name geht mit
            name = opening_goal_name(setup, others, fluid, opening, goal.quantity)
            eg.rename(self.equations, goal.name, name)
            goal.name = name
            self.goal_table.blockSignals(True)
            self.goal_table.item(r, 0).setText(name)
            self.goal_table.blockSignals(False)

    def add_goal(self, quantity: str = "dp_total", fluid: str | None = None):
        from cfd_studio.solver.goals import QUANTITIES, ChtGoal

        fluids = self._goal_fluids()
        if not fluids:
            return None
        fluid = fluid or fluids[0]
        g = ChtGoal(unique_name(f"GG {QUANTITIES[quantity][0]} {fluid}", self.goals), fluid, quantity,
                    convergence=QUANTITIES[quantity][2])
        self.goals.append(g)
        self._fill_goal_table()
        self.select_page("goals")
        self._tree_timer.start()
        return g

    def remove_goal(self) -> None:
        r = self.goal_table.currentRow()
        if 0 <= r < len(self.goals):
            del self.goals[r]
            self._fill_goal_table()
            self._tree_timer.start()

    def default_goals(self) -> None:
        from cfd_studio.solver.goals import default_goals

        self.goals = default_goals(self._goal_fluids())
        self._fill_goal_table()
        self._tree_timer.start()

    # ---------------------------------------------------- Wand-Randbedingungen
    # Vorlagen: (Beschriftung, Felder)
    WALL_PRESETS = (
        ("Ruhende Luft, Stahl blank (frei, ε = 0,3)", dict(kind="convection", natural=True, emissivity=0.3)),
        ("Ruhende Luft, lackiert (frei, ε = 0,9)", dict(kind="convection", natural=True, emissivity=0.9)),
        ("Ruhende Luft, Edelstahl/Alu blank (frei, ε = 0,1)", dict(kind="convection", natural=True,
                                                               emissivity=0.1)),
        ("Wind ca. 3 m/s (h = 20, ε = 0,9)", dict(kind="convection", natural=False, htc=20.0, emissivity=0.9)),
        ("Gedämmt: 30 mm Mineralwolle, ruhende Luft", dict(kind="convection", natural=True, emissivity=0.9,
                                                           ins_thickness=0.03, ins_conductivity=0.04)),
        ("Adiabat (keine Wärmeabgabe)", dict(kind="adiabatic")),
    )

    def _build_wall_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.addWidget(self._hh("Wand-Randbedingungen (Außenflächen)", "walls"))
        lay.addWidget(info_label("Außenflächen ohne Bedingung sind adiabat. Eine Bedingung gilt für alle "
                                 "angehakten Flächen; gibt es mehrere für dieselbe Fläche, gilt die untere."))
        row = QHBoxLayout()
        self.wall_list = QListWidget()
        self.wall_list.setMaximumHeight(110)
        self.wall_list.currentRowChanged.connect(self._on_wall_selected)
        row.addWidget(self.wall_list, 1)
        col = QVBoxLayout()
        b_add = QPushButton("Neu")
        b_add.clicked.connect(lambda: self.add_wall())
        b_del = QPushButton("Löschen")
        b_del.clicked.connect(self.remove_wall)
        col.addWidget(b_add)
        col.addWidget(b_del)
        col.addStretch()
        row.addLayout(col)
        lay.addLayout(row)

        self.wall_editor = QWidget()
        ed = QVBoxLayout(self.wall_editor)
        ed.setContentsMargins(0, 0, 0, 0)
        f = QFormLayout()
        self.w_name = QLineEdit()
        self.w_preset = QComboBox()
        self.w_preset.addItem("– Vorlage übernehmen –", None)
        for label, values in self.WALL_PRESETS:
            self.w_preset.addItem(label, values)
        self.w_preset.activated.connect(self._apply_wall_preset)
        self.w_kind = QComboBox()
        for key, label in WALL_KINDS.items():
            self.w_kind.addItem(label, key)
        self.w_temp = _spin(-200.0, 2000.0, 20.0, 5, "°C")
        self.w_flux = _spin(-1e7, 1e7, 0.0, 5, "W/m²")
        self.w_flow = _spin(-1e7, 1e7, 0.0, 5, "W")
        self.w_natural = QCheckBox("natürliche Konvektion in Luft (h wird berechnet)")
        self.w_htc = _spin(0.0, 1e6, 10.0, 5, "W/(m²·K)")
        self.w_length = _spin(1.0, 10000.0, 100.0, 0, "mm")
        self.w_amb = _spin(-100.0, 1000.0, 20.0, 5, "°C")
        self.w_eps = _spin(0.0, 1.0, 0.0, 2, "")
        self.w_ins = _spin(0.0, 500.0, 0.0, 1, "mm")
        self.w_ins_k = _spin(0.001, 100.0, 0.04, 3, "W/(m·K)")
        self.w_ins_d = _spin(0.0, 20000.0, 0.0, 1, "mm")
        self.w_ins_d.setSpecialValueText("ebene Wand")
        self.w_ins_d.setToolTip("Nur bei Rohren: Außendurchmesser des Rohrs unter der Dämmung. Die Dämmung wird "
                                "dann als Zylinderschale gerechnet (mehr Wärmeverlust als eine ebene Schicht). "
                                "Dafür nur die Mantelflächen anhaken. 0 = ebene Wand.")
        self.w_contact = _spin(0.0, 10.0, 0.0, 5, "m²·K/W")
        self.w_contact.setToolTip("Zusätzlicher Übergangswiderstand, z. B. Spalt, Lack- oder Rußschicht")
        self.w_length.setToolTip("Höhe einer senkrechten Wand bzw. Durchmesser eines liegenden Rohrs")
        f.addRow("Name", self.w_name)
        f.addRow("Vorlage", self.w_preset)
        f.addRow("Art", self.w_kind)
        self._wall_rows = {}
        for key, label, w in (("temp", "Temperatur", self.w_temp), ("flux", "Wärmestromdichte (+ hinein)", self.w_flux),
                              ("flow", "Wärmestrom gesamt (+ hinein)", self.w_flow), ("natural", "", self.w_natural),
                              ("htc", "Wärmeübergang h", self.w_htc), ("length", "Charakt. Länge", self.w_length),
                              ("amb", "Umgebungstemperatur", self.w_amb), ("eps", "Emissionsgrad ε", self.w_eps),
                              ("ins", "Dämmdicke", self.w_ins), ("ins_k", "Wärmeleitfähigkeit Dämmung", self.w_ins_k),
                              ("ins_d", "Rohr-Außendurchmesser", self.w_ins_d),
                              ("contact", "Übergangswiderstand", self.w_contact)):
            f.addRow(label, w)
            self._wall_rows[key] = w
        rows = self._wall_rows
        groups, self._wall_form_of = split_form(f, [
            ("Typ", [self.w_name, self.w_preset, self.w_kind]),
            ("Thermodynamik", [rows[k] for k in ("temp", "flux", "flow", "natural", "htc", "length", "amb", "eps")]),
            ("Dämmung und Übergang", [rows[k] for k in ("ins", "ins_k", "ins_d", "contact")])])
        for g in groups:
            ed.addWidget(g)
        self.w_hint = info_label("")
        ed.addWidget(self.w_hint)
        self.w_problems = info_label("")
        self.w_problems.setStyleSheet("color: #b3261e;")
        self.w_problems.setVisible(False)
        ed.addWidget(self.w_problems)
        self.w_flow_group = WallFlowGroup()
        self.w_flow_group.changed.connect(self._store_wall)
        ed.addWidget(self.w_flow_group)
        ed.addWidget(heading("Auswahl: Außenflächen"))
        tr = QHBoxLayout()
        b_all = QPushButton("Alle")
        b_all.clicked.connect(lambda: self._check_all_targets(True))
        b_none = QPushButton("Keine")
        b_none.clicked.connect(lambda: self._check_all_targets(False))
        b_show = QPushButton("In 3D zeigen")
        b_show.clicked.connect(self._show_wall_targets)
        for b in (b_all, b_none, b_show):
            tr.addWidget(b)
        ed.addLayout(tr)
        self.w_targets = QListWidget()
        self.w_targets.setMinimumHeight(120)
        ed.addWidget(self.w_targets)
        lay.addWidget(self.wall_editor)
        lay.addStretch()
        self.walls: list[ChtWallCondition] = []
        self._wall_loading = False
        self._wall_auto = None                   # (Zeile, Flächen) einer unberührten neuen Bedingung
        for w in (self.w_temp, self.w_flux, self.w_flow, self.w_htc, self.w_length, self.w_amb, self.w_eps,
                  self.w_ins, self.w_ins_k, self.w_ins_d, self.w_contact):
            w.valueChanged.connect(self._store_wall)
        self.w_natural.toggled.connect(self._store_wall)
        self.w_kind.currentIndexChanged.connect(self._store_wall)
        self.w_name.editingFinished.connect(self._store_wall)
        self.w_targets.itemChanged.connect(self._store_wall)
        self.wall_editor.setEnabled(False)
        return page

    def _wall_fields_visible(self) -> None:
        kind = self.w_kind.currentData()
        conv = kind == "convection"
        nat = conv and self.w_natural.isChecked()
        show = {"temp": kind == "temperature", "flux": kind == "heat_flux", "flow": kind == "heat_flow",
                "natural": conv, "htc": conv and not nat, "length": nat, "amb": conv, "eps": conv,
                "ins": conv, "ins_k": conv and self.w_ins.value() > 0,
                "ins_d": conv and self.w_ins.value() > 0, "contact": kind != "adiabatic"}
        for key, w in self._wall_rows.items():
            w.setVisible(show[key])
            lab = self._wall_form_of[w].labelForField(w)
            if lab is not None:
                lab.setVisible(show[key])
        hints = {
            "adiabatic": "Keine Wärme über diese Flächen (Voreinstellung für alle Außenflächen).",
            "temperature": "Die Oberfläche hat überall diese Temperatur (z. B. gekühlter Flansch).",
            "heat_flux": "Fester Wärmestrom je m² (+ = Heizen, − = Kühlen).",
            "heat_flow": "Fester Gesamtwärmestrom, gleichmäßig auf die Flächen verteilt (z. B. Heizband). "
                         "Halbmodell: Wert für die Hälfte eingeben.",
            "convection": "Wärmeabgabe an die Umgebung: h außen = Konvektion + Strahlung, eine Dämmung liegt "
                          "davor. Frei: h nach VDI-Näherung für Luft. Der eigene Löser führt h mit der "
                          "Oberflächentemperatur nach; OpenFOAM rechnet mit einem vorab geschätzten, festen h "
                          "(bei Gas innen eher zu hoch).",
        }
        self.w_hint.setText(hints.get(kind, ""))

    def _fill_wall_targets(self, w: ChtWallCondition | None) -> None:
        self.w_targets.blockSignals(True)
        self.w_targets.clear()
        if self.geo is not None:
            setup = self.current_setup()
            for target, label, area in wall_targets(self.geo, setup):
                other = [x.name for x in self.walls if x is not w and target in x.targets]
                text = f"{label} – {area * 1e4:.0f} cm²" + (f"  (auch: {', '.join(other)})" if other else "")
                it = QListWidgetItem(text)
                it.setData(Qt.UserRole, target)
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked if w is not None and target in w.targets else Qt.Unchecked)
                self.w_targets.addItem(it)
            fluids = {f.key: f.name for f in setup.fluids}
            listed = {self.w_targets.item(i).data(Qt.UserRole) for i in range(self.w_targets.count())}
            for target in (w.targets if w is not None else []):    # Einzelflächen und alles Übrige behalten
                if target not in listed:
                    it = QListWidgetItem(wall_target_text(self.geo, fluids, target))
                    it.setData(Qt.UserRole, target)
                    it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                    it.setCheckState(Qt.Checked)
                    self.w_targets.addItem(it)
        self.w_targets.blockSignals(False)

    def _refresh_wall_list(self, select: int | None = None) -> None:
        self.wall_list.blockSignals(True)
        row = self.wall_list.currentRow() if select is None else select
        self.wall_list.clear()
        for w in self.walls:
            self.wall_list.addItem(f"{w.name}: {w.describe()} ({len(w.targets)} Flächen)")
        self.wall_list.blockSignals(False)
        if self.walls:
            self.wall_list.setCurrentRow(max(0, min(row, len(self.walls) - 1)))
        self._on_wall_selected(self.wall_list.currentRow())

    def _on_wall_selected(self, row: int) -> None:
        w = self.walls[row] if 0 <= row < len(self.walls) else None
        self.wall_editor.setEnabled(w is not None)
        self._wall_loading = True
        if w is not None:
            self.w_name.setText(w.name)
            self.w_kind.setCurrentIndex(max(0, self.w_kind.findData(w.kind)))
            self.w_temp.setValue(w.temperature)
            self.w_flux.setValue(w.heat_flux)
            self.w_flow.setValue(w.heat_flow)
            self.w_natural.setChecked(w.natural)
            self.w_htc.setValue(w.htc)
            self.w_length.setValue(w.length * 1000)
            self.w_amb.setValue(w.ambient)
            self.w_eps.setValue(w.emissivity)
            self.w_ins.setValue(w.ins_thickness * 1000)
            self.w_ins_k.setValue(w.ins_conductivity)
            self.w_ins_d.setValue(w.ins_diameter * 1000)
            self.w_contact.setValue(w.contact_resistance)
        self.w_flow_group.load(w)
        self._fill_wall_targets(w)
        self._wall_loading = False
        self._wall_fields_visible()
        self._wall_page_sync()

    def _store_wall(self, *_args) -> None:
        self._wall_fields_visible()
        row = self.wall_list.currentRow()
        if self._wall_loading or not 0 <= row < len(self.walls):
            return
        w = self.walls[row]
        w.name = self.w_name.text().strip() or w.name
        w.kind = self.w_kind.currentData()
        w.temperature, w.heat_flux, w.heat_flow = self.w_temp.value(), self.w_flux.value(), self.w_flow.value()
        w.natural, w.htc = self.w_natural.isChecked(), self.w_htc.value()
        w.length, w.ambient, w.emissivity = self.w_length.value() / 1000, self.w_amb.value(), self.w_eps.value()
        w.ins_thickness, w.ins_conductivity = self.w_ins.value() / 1000, self.w_ins_k.value()
        w.contact_resistance = self.w_contact.value()
        w.ins_diameter = self.w_ins_d.value() / 1000
        self.w_flow_group.store(w)
        targets = [self.w_targets.item(i).data(Qt.UserRole) for i in range(self.w_targets.count())
                   if self.w_targets.item(i).checkState() == Qt.Checked]
        if targets != w.targets:
            self._wall_auto = None
        w.targets = targets
        self.wall_list.blockSignals(True)
        self.wall_list.item(row).setText(f"{w.name}: {w.describe()} ({len(w.targets)} Flächen)")
        self.wall_list.blockSignals(False)
        self._wall_page_sync()
        self._tree_timer.start()

    def _apply_wall_preset(self, index: int) -> None:
        values = self.w_preset.itemData(index)
        row = self.wall_list.currentRow()
        if not values or not 0 <= row < len(self.walls):
            return
        w = self.walls[row]
        base = ChtWallCondition(w.name, list(w.targets), ambient=w.ambient, length=w.length, slip=w.slip,
                                ins_diameter=w.ins_diameter,
                                roughness=w.roughness, velocity=w.velocity)
        for k, v in values.items():
            setattr(base, k, v)
        self.walls[row] = base
        self.w_preset.setCurrentIndex(0)
        self._refresh_wall_list(row)
        self._tree_timer.start()

    def add_wall(self, condition: ChtWallCondition | None = None) -> ChtWallCondition:
        """Neue Wandbedingung; ohne Vorgabe: ruhende Luft 20 °C an allen noch freien Außenflächen."""
        if condition is None:
            free = []
            if self.geo is not None:
                used = {t for w in self.walls for t in w.targets}
                free = [t for t, _, _ in wall_targets(self.geo, self.current_setup()) if t not in used]
            condition = ChtWallCondition(f"Wand {len(self.walls) + 1}", free, "convection", natural=True,
                                         emissivity=0.9)
            self._wall_auto = (len(self.walls), list(free))
        sidebar = getattr(self, "sidebar", None)
        keep = sidebar._restore if sidebar is not None and sidebar.properties_visible() else None
        self.walls.append(condition)
        self._refresh_wall_list(len(self.walls) - 1)
        self.select_page("walls")
        if keep is not None:                 # ✗ nimmt auch das zurück, was vor „Neu“ geändert wurde
            sidebar._restore = keep
        self._tree_timer.start()
        return condition

    def remove_wall(self) -> None:
        row = self.wall_list.currentRow()
        if 0 <= row < len(self.walls):
            del self.walls[row]
            self._refresh_wall_list(row)
            self._tree_timer.start()

    def _check_all_targets(self, on: bool) -> None:
        self.w_targets.blockSignals(True)
        for i in range(self.w_targets.count()):
            self.w_targets.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.w_targets.blockSignals(False)
        self._wall_auto = None                   # ausdrücklich gewählt
        self._store_wall()

    def _show_wall_targets(self) -> None:
        """Angehakte Flächen der gewählten Bedingung in 3D hervorheben."""
        row = self.wall_list.currentRow()
        if 0 <= row < len(self.walls):
            self._show_geometry(highlight=self.walls[row].targets)

    # ------------------------------------------------------------- Projekt
    def open_project(self, path: Path, name: str = "Baugruppe") -> None:
        """Einstellungsdatei ``path`` (.cfdcht) laden oder neu anlegen."""
        path = Path(path)
        if path.exists():
            self.project = cp.load(path)
        else:
            self.project = cp.ChtProject(name, path=path)
            self.project.save()
        self.geo = None
        self._whole_again = False
        self._check_error = ""
        self.stop_preview()
        geo_file = self.project.geometry_dir() / "cht_geometry.json"
        if geo_file.exists():
            from cfd_studio.geometry.cht_geometry import ChtGeometry

            try:
                self.geo = ChtGeometry.load(self.project.geometry_dir())
            except (OSError, ValueError, KeyError, TypeError):
                self.geo = None
        self._load_into_ui()
        if self.project.runs_of():
            self.show_run(self.project.runs_of()[-1])
        elif self.geo is None and self.project.step_file:
            self.view3d.clear("Modell wird geladen …")
            self.start_preview()
        elif self.geo is None:
            self.view3d.clear("Baugruppe importieren (Werkzeugleiste „STEP importieren“).")

    def _input_state(self, project=None) -> str:
        """Alle Eingaben als Text zum Vergleichen: aus den Feldern (``project`` None) oder aus einem Projekt."""
        if project is None:
            state = [self.current_setup().to_dict(), self.symmetry.currentData(),
                     [w.strip() for w in self.ignore.text().split(";") if w.strip()],
                     [w.strip() for w in self.porous_edit.text().split(";") if w.strip()]]
        else:
            state = [project.setup, project.symmetry, project.ignore, project.porous]
        return json.dumps(json.loads(json.dumps(state, default=str)), sort_keys=True)

    def unsaved(self) -> bool:
        """Stehen in den Feldern Angaben, die noch nicht in der Projektdatei sind?"""
        if (self.project is None or self.geo is None or not self.fluid_table.columnCount()
                or not self.project.path.exists()):
            return False
        box = QApplication.focusWidget()
        if isinstance(box, QAbstractSpinBox):
            box.interpretText()                    # die Zahl, die gerade getippt wird, zählt mit
        try:
            now, saved = self._input_state(), self._input_state(cp.load(self.project.path))
            return now != saved and (now, saved) != getattr(self, "_loaded_state", None)
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def save(self) -> None:
        """Einstellungen aus den Tabellen ins Projekt schreiben."""
        if self.project is None:
            return
        self.project.symmetry = self.symmetry.currentData()
        self.project.ignore = [w.strip() for w in self.ignore.text().split(";") if w.strip()]
        self.project.porous = [w.strip() for w in self.porous_edit.text().split(";") if w.strip()]
        if self.geo is not None and self.fluid_table.columnCount():
            self.project.setup = self.current_setup().to_dict()
        self.project.save()

    def _load_into_ui(self) -> None:
        p = self.project
        self.sidebar.show_tree()                   # anderes Projekt oder andere Zerlegung: nichts mehr offen
        self.symmetry.setCurrentIndex(max(0, self.symmetry.findData(p.symmetry)))
        self.ignore.setText("; ".join(p.ignore))
        self.porous_edit.setText("; ".join(getattr(p, "porous", [])))
        if self.geo is not None:
            setup = ChtSetup.from_dict(p.setup) if p.setup else self._initial_setup()
            self._fill_tables(setup)
            self._show_geometry()
        else:
            self.fluid_table.setColumnCount(0)
            self.solid_table.setRowCount(0)
            self.contact_table.setRowCount(0)
            self.walls, self.openings, self._bc = [], {}, None
            self._refresh_wall_list(0)
            self.goals, self.equations = [], []
            self._fill_goal_table()
        self._fill_mesh_table()
        self._fill_part_tree()
        self._describe_geometry()
        self._refresh_tree()
        self._update_actions()
        # Vergleichsstand für „ungespeicherte Änderungen“: Felder und Datei, so wie sie gerade geladen wurden
        self._loaded_state = None
        if self.geo is not None and self.fluid_table.columnCount():
            self._loaded_state = (self._input_state(), self._input_state(p))

    def _carried(self, old: ChtSetup, old_geo) -> ChtSetup:
        """Einstellungen nach einer neuen Zerlegung behalten, auch in den übrigen Simulationen."""
        from cfd_studio.core.setup_carry import carry_setup, whole_flows

        whole, self._whole_again = self._whole_again, False
        for name, sim in self.project.simulations.items():
            if sim.get("setup"):
                sim["setup"] = carry_setup(ChtSetup.from_dict(sim["setup"]), old_geo, self.geo,
                                           default_setup(self.geo, with_boundaries=False))[0].to_dict()
        setup, lost = carry_setup(old, old_geo, self.geo, self._initial_setup())
        if whole and old_geo.symmetry and not self.geo.symmetry:
            for sim in self.project.simulations.values():
                if sim.get("setup"):
                    s = ChtSetup.from_dict(sim["setup"])
                    whole_flows(s, old_geo, self.geo)
                    sim["setup"] = s.to_dict()
            doubled, kept_flows = whole_flows(setup, old_geo, self.geo)
            self.log.appendPlainText(
                "Ganzes statt halbes Modell: "
                + (f"Durchsatz verdoppelt an {', '.join(doubled)}. " if doubled else "")
                + (f"Durchsatz unverändert an {', '.join(kept_flows)}, bitte prüfen. " if kept_flows else "")
                + "Wärmeströme an Wänden, Wärmequellen und Innenlüfter bitte prüfen.")
        if lost:
            self.log.appendPlainText("Nach dem Prüfen entfallen, weil es sie im Modell nicht mehr gibt: "
                                     + ", ".join(lost) + ".")
        return setup

    def _initial_setup(self) -> ChtSetup:
        """Einstellungen nach dem Zerlegen: Angaben aus dem Assistenten, sonst der Vorschlag des Programms.
        Ein- und Auslässe bleiben offen. Die Angaben stehen im Projekt und gelten auch nach einer
        fehlgeschlagenen oder wiederholten Zerlegung."""
        from cfd_studio.core.project_setup import ProjectSetup, to_cht

        general = self.project.general if self.project is not None else None
        if not general:
            return default_setup(self.geo, with_boundaries=False)
        if general.get("template"):                       # Wärmetauscher-Vorlage mit Durchsätzen und Werkstoffen
            from cfd_studio.core.cht_templates import apply_template

            return apply_template(general["template"], self.geo, bool(self.geo.symmetry),
                                  base=default_setup(self.geo, with_boundaries=False))
        return to_cht(ProjectSetup.from_dict(general), self.geo)

    def apply_project_setup(self, setup: "ProjectSetup", keys: set[str] | None = None) -> None:
        """Projekteinstellungen in die aktive Simulation übernehmen; ``keys``: nur geänderte Angaben."""
        from cfd_studio.core.project_setup import to_cht

        self.project.general = setup.to_dict()
        if self.geo is not None:
            base = self.current_setup() if keys is not None and self.fluid_table.columnCount() else None
            self._fill_tables(to_cht(setup, self.geo, base, keys))
            self.project.setup = self.current_setup().to_dict()
            self._refresh_tree()
        self.project.save()
        self._update_actions()

    def open_example(self, step: Path, setup: dict | None = None, symmetry: str = "") -> bool:
        """Beispiel: Baugruppe importieren, Modell (Halbmodell) setzen, nach dem Zerlegen die fertigen
        Einstellungen übernehmen."""
        if self.project is None:
            return False
        self.project.symmetry = symmetry or "none"
        self.symmetry.setCurrentIndex(max(0, self.symmetry.findData(self.project.symmetry)))
        self._pending_setup = setup
        return self.import_assembly(step)

    _whole_again = False        # Import hat ein Halbmodell auf das ganze Modell zurückgestellt
    import_handler = None       # setzt das Hauptfenster: fragt bei einem einzelnen Körper, was er ist

    def pending_from_geometry(self, make) -> None:
        """``make(geo)`` liefert die Einstellungen, sobald die nächste Zerlegung fertig ist."""
        self._pending_setup = make

    def import_assembly(self, path: Path | None = None, before=None) -> bool:
        """``before``: wird nach der Sicherung des alten Modells und vor dem Import aufgerufen."""
        if self.project is None:
            return False
        if path is None:
            f, _ = QFileDialog.getOpenFileName(self, "Baugruppe (STEP)", "", STEP_FILTER)
            if not f:
                return False
            path = Path(f)
        previous = None
        if self.geo is not None and self.fluid_table.columnCount():
            try:
                p = self.project
                old_step = p.step_path()
                previous = {"geo": self.geo, "step_file": p.step_file, "setup": self.current_setup().to_dict(),
                            "simulations": copy.deepcopy(p.simulations), "mesh_signature": p.mesh_signature,
                            "discs": list(p.discs), "symmetry": p.symmetry}
                # Scheitert die Zerlegung, kommt beides zurück: die Datei (auch bei gleichem Namen) und die Zerlegung
                previous["files"] = tempfile.TemporaryDirectory(prefix="cfdstudio_modell_")
                backup = Path(previous["files"].name)
                if old_step is not None and old_step.is_file():
                    shutil.copy2(old_step, backup / "modell.step")
                if p.geometry_dir().is_dir():
                    shutil.copytree(p.geometry_dir(), backup / "geometrie")
            except Exception:  # noqa: BLE001 – Tabellen unvollständig: nichts zu übertragen
                previous = None
        self._previous_model = previous
        try:
            if before is not None:
                before()
            old_file = self.project.step_file
            self.project.import_step(Path(path))
        except Exception:
            self._restore_previous_model()
            raise
        self._whole_again = False
        # Ein Halbmodell gilt nur für das Modell, für das es eingestellt wurde; ein anderes wird ganz gerechnet
        if old_file and self.project.step_file != old_file and self.symmetry.currentData() != "none":
            self._whole_again = True
            self.project.symmetry = "none"
            self.symmetry.setCurrentIndex(max(0, self.symmetry.findData("none")))
            self.log.appendPlainText("Neues Modell: Es wird ganz gerechnet. Ein Halbmodell bei Bedarf unter "
                                     "„Geometrie“ → „Modell“ wieder einstellen.")
        if self.project.discs:                     # Deckel liegen an den Öffnungen des alten Modells
            self.log.appendPlainText(f"{len(self.project.discs)} selbst erstellte Deckel gehörten zum alten Modell und "
                                     "sind entfernt.")
            self.project.discs = []
        self.project.save()
        self.geo = None
        self._check_error = ""
        self.stop_preview()
        self._describe_geometry()
        self.start_analysis()
        return True

    # ------------------------------------------------------------- Tabellen
    FLUID_ROWS = ["Name", "Art", "Einlass", "Auslass", "Vorgabe", "Wert", "Eintrittstemperatur", "Stoff",
                  "Verschmutzung", "R_f [m²·K/W]", "Brennstoff (Taupunkt)", "Luftzahl λ", "H₂O-Anteil [%]",
                  "Druck am Auslass [bar abs.]", "Partikel (Lagrange)"]

    def _particle_button(self, settings: dict | None, fluid_name: str) -> QPushButton:
        """Knopf der Fluidtabelle: zeigt den Stand der Partikel-Einstellungen und öffnet den Dialog."""
        from cfd_studio.ui.particle_dialog import summary_text

        b = QPushButton(summary_text(settings))
        b.setProperty("settings", settings)
        b.setToolTip("Lagrange-Partikel (Ruß, Staub): Abscheidung an der Wand im Strömungsfeld dieses Fluids.")

        def edit(_c=False, b=b):
            from cfd_studio.ui.particle_dialog import ParticleDialog

            name = self.fluid_table.item(0, next((i for i in range(self.fluid_table.columnCount())
                                                  if self.fluid_table.cellWidget(14, i) is b), 0)).text()
            dlg = ParticleDialog(self, b.property("settings"), name)
            if dlg.exec():
                s = dlg.result_settings()
                b.setProperty("settings", s)
                b.setText(summary_text(s))
                self._tree_timer.start()

        b.clicked.connect(edit)
        return b

    def _fill_medium(self, combo: QComboBox, kind: str, current: str, current_name: str = "") -> None:
        from cfd_studio.core.material_db import all_fluids

        combo.blockSignals(True)
        combo.clear()
        combo.addItem("Luft/Abgas (temperaturabhängig)" if kind == "gas" else "Wasser (temperaturabhängig)", "")
        for key, m in all_fluids(kind=kind).items():
            combo.addItem(m.name, key)
        if current and combo.findData(current) < 0:
            combo.addItem(f"{current_name or current} (nur im Projekt)", current)
        combo.setCurrentIndex(max(0, combo.findData(current)))
        combo.blockSignals(False)

    def _fluid_row_state(self, col: int) -> None:
        """Felder ein-/ausblenden je nach Art und Brennstoff."""
        t = self.fluid_table
        kind = t.cellWidget(1, col).currentData()
        fuel = t.cellWidget(10, col).currentData()
        t.cellWidget(10, col).setEnabled(kind == "gas")
        t.cellWidget(11, col).setEnabled(kind == "gas" and fuel not in ("", "custom"))
        t.cellWidget(12, col).setEnabled(kind == "gas" and fuel == "custom")
        self._opening_row_state(col)

    def _opening_changed(self, *_a) -> None:
        """Ein-/Auslass gewählt: Öffnung in der Geometrieansicht blau/rot einfärben."""
        if getattr(self, "_filling", False) or self.geo is None or self.project is None:
            return
        if self.view3d.mode == "geometry":
            self._show_geometry(keep=True)

    def _fill_tables(self, setup: ChtSetup) -> None:
        g = self.geo
        # Angaben ohne eigene Eingabe in der Oberfläche unverändert durchreichen, sonst gingen sie beim Speichern verloren
        self._devices_reset(setup)
        self._kept.update({k: getattr(setup, k) for k in ("stop_on_goals", "analysis_window", "save_interval")})
        self.walls = [ChtWallCondition(**{**vars(w), "targets": list(w.targets)}) for w in setup.walls]
        self.fluid_table.setColumnCount(0)
        self._known_fluids = {}
        self.openings = {}
        for f in setup.fluids:
            fs = next((x for x in g.fluids if x.key == f.key), None)
            if fs is None:
                continue
            f = self._load_openings(f)
            r = self.fluid_table.columnCount()
            self.fluid_table.insertColumn(r)
            self.fluid_table.setHorizontalHeaderItem(r, QTableWidgetItem(f.name))
            item = QTableWidgetItem(f.name)
            item.setData(Qt.UserRole, f.key)
            item.setData(Qt.UserRole + 1, f.name)
            self.fluid_table.setItem(0, r, item)
            kind = QComboBox()
            kind.addItem("Gas", "gas")
            kind.addItem("Flüssigkeit", "liquid")
            kind.setCurrentIndex(kind.findData(f.kind))
            self.fluid_table.setCellWidget(1, r, kind)
            for col, value in ((2, f.inlet), (3, f.outlet)):
                c = QComboBox()
                c.addItem(NOT_CHOSEN, "")                 # keine Vorbelegung: Randbedingung bewusst wählen
                for o in fs.openings:
                    c.addItem(o.name, o.name)
                c.setCurrentIndex(max(0, c.findData(value or "")))
                c.currentIndexChanged.connect(self._tree_timer.start)
                c.currentIndexChanged.connect(self._opening_changed)
                self.fluid_table.setCellWidget(col, r, c)
            fk = QComboBox()
            for key in FLOW_UNITS:
                label, unit, _ = flow_unit(key)
                fk.addItem(f"{label} [{unit}]", key)
            fk.setCurrentIndex(fk.findData(f.flow_kind))
            self.fluid_table.setCellWidget(4, r, fk)
            self.fluid_table.setCellWidget(5, r, _spin(1e-9, 1e9, f.flow_value * flow_unit(f.flow_kind)[2], 6))
            self.fluid_table.setCellWidget(6, r, _spin(-50.0, 1200.0, f.t_inlet, 1, "°C"))
            from cfd_studio.physics.combustion import FUELS

            med = QComboBox()
            self._fill_medium(med, f.kind, f.medium, f.medium_name)
            self.fluid_table.setCellWidget(7, r, med)
            self._known_fluids[f.medium] = f
            foul = QComboBox()
            for name, val in FOULING_PRESETS:
                foul.addItem(name, val)
            foul.addItem("benutzerdefiniert", None)
            self.fluid_table.setCellWidget(8, r, foul)
            rf = CompactDoubleSpinBox()
            rf.setDecimals(6)
            rf.setRange(0.0, 1.0)
            rf.setSingleStep(1e-4)
            rf.setValue(f.fouling)
            self.fluid_table.setCellWidget(9, r, rf)

            def sync_foul(_v=None, foul=foul, rf=rf):
                i = next((k for k in range(foul.count() - 1)
                          if abs(foul.itemData(k) - rf.value()) <= 1e-12 * max(rf.value(), 1.0)), foul.count() - 1)
                foul.blockSignals(True)
                foul.setCurrentIndex(i)
                foul.blockSignals(False)

            sync_foul()
            foul.currentIndexChanged.connect(lambda i, foul=foul, rf=rf: foul.itemData(i) is not None
                                             and rf.setValue(foul.itemData(i)))
            rf.valueChanged.connect(sync_foul)
            fuel = QComboBox()
            fuel.addItem("keiner (kein Taupunkt)", "")
            for key, (label, *_x) in FUELS.items():
                fuel.addItem(label, key)
            fuel.addItem("Wasserdampfanteil vorgeben", "custom")
            fuel.setCurrentIndex(max(0, fuel.findData(f.fuel)))
            self.fluid_table.setCellWidget(10, r, fuel)
            self.fluid_table.setCellWidget(11, r, _spin(1.0, 20.0, f.air_ratio, 2))
            air = self.fluid_table.cellWidget(11, r)
            med.currentIndexChanged.connect(lambda _i, m=med, b=fuel, a=air: self._sync_exhaust(m, b, a))
            if kind.currentData() == "gas" and not f.fuel:
                self._sync_exhaust(med, fuel, air)
            else:                               # geladenes Abgas merken, sonst bliebe es beim Wechsel auf Luft
                med.setProperty("exhaust", f.medium)
            self.fluid_table.setCellWidget(12, r, _spin(0.0, 99.0, f.water_fraction * 100.0, 1, "%"))
            pout = _spin(0.1, 100.0, f.p_outlet / 1e5, 5, "bar")
            pout.setToolTip("Absolutdruck am Auslass: Abgas ins Freie ≈ 1,013 bar, Heizungswasser z. B. 3 bar. "
                            "Bestimmt die Gasdichte und beim Wasser die Siedetemperatur.")
            pout.valueChanged.connect(self._tree_timer.start)
            self.fluid_table.setCellWidget(13, r, pout)
            self.fluid_table.setCellWidget(14, r, self._particle_button(f.particles, f.name))
            kind.currentIndexChanged.connect(
                lambda _i, med=med, kind=kind, b=fuel, a=air: (self._fill_medium(med, kind.currentData(), ""),
                                                               self._sync_exhaust(med, b, a)))
            for col in (1, 2, 3, 4, 7, 10):
                self.fluid_table.cellWidget(col, r).currentIndexChanged.connect(self._tree_timer.start)
            for col in (1, 10):
                self.fluid_table.cellWidget(col, r).currentIndexChanged.connect(
                    lambda _i, c=r: self._fluid_row_state(c))
            for col in (5, 6, 9, 11, 12):
                self.fluid_table.cellWidget(col, r).valueChanged.connect(self._tree_timer.start)
            self._connect_fluid_values(r)
            self._fluid_row_state(r)
        self.solid_table.setRowCount(0)
        material_of = {b: s.material for s in setup.solids for b in s.bodies}
        self._known_props = {s.material: s.props() for s in setup.solids}
        self._known_solids = {(s.material, frozenset(s.bodies)): s.name for s in setup.solids if self._meshed(s.name)}
        self._known_tables = {s.material: s.table for s in setup.solids if s.table}
        for b in g.bodies:
            r = self.solid_table.rowCount()
            self.solid_table.insertRow(r)
            item = QTableWidgetItem(b.name)
            item.setData(Qt.UserRole, b.key)
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.solid_table.setItem(r, 0, item)
            vol = QTableWidgetItem(f"{b.volume * 1e6:.1f} cm³")
            vol.setFlags(vol.flags() & ~Qt.ItemIsEditable)
            self.solid_table.setItem(r, 1, vol)
            c = QComboBox()
            for key, (label, *_rest) in SOLID_MATERIALS.items():
                c.addItem(label, key)
            c.addItem(NOT_COMPUTED, "")
            want = material_of.get(b.key, "" if b.point is None or b.key in setup.excluded_bodies else "steel")
            if want and c.findData(want) < 0:          # eigener Stoff, der nicht mehr in der Datenbank steht
                c.insertItem(c.count() - 1, f"{material_label(want)} (nur im Projekt)", want)
            c.setCurrentIndex(max(0, c.findData(want)))
            c.currentIndexChanged.connect(self._tree_timer.start)
            self.solid_table.setCellWidget(r, 2, c)
            q = _spin(-1e7, 1e7, float(setup.heat_sources.get(b.key, 0.0)), 1, "W")
            q.valueChanged.connect(self._tree_timer.start)
            self.solid_table.setCellWidget(r, 3, q)
            rf = CompactDoubleSpinBox()
            rf.setDecimals(5)
            rf.setRange(0.0, 1.0)
            rf.setSingleStep(1e-4)
            rf.setValue(float(setup.part_fouling.get(b.key, 0.0)))
            rf.valueChanged.connect(self._tree_timer.start)
            self.solid_table.setCellWidget(r, 4, rf)
        from cfd_studio.solver.cht_case import ChtLocalMesh

        self.local_meshes = [ChtLocalMesh(**vars(m)) for m in (setup.local_meshes or [])]
        for key, lvl in (setup.body_levels or {}).items():      # ältere Projekte: Netzstufe je Bauteil
            self.local_meshes.append(ChtLocalMesh(f"Lokal {g.body(key).name}", [key], surface_level=int(lvl)))
        self._fill_local_list()
        self._fill_contacts(setup.contacts)
        self._fit_table(self.solid_table)
        self._fit_table(self.contact_table)
        self._fill_porous(setup.porous)
        if setup.cell_size:
            self.cell.setValue(setup.cell_size * 1000)
        self.level.setValue(setup.surface_level)
        self.stretch.setValue(setup.axial_stretch)
        self.processes.setValue(setup.n_processes)
        self.layers.setValue(int(setup.layers))
        self.layer_expansion.setValue(float(setup.layer_expansion))
        self.layer_final.setValue(float(setup.layer_final))
        self.solver.setCurrentIndex(self.solver.findData("openfoam"))    # auch ältere Projekte mit eigenem Löser
        self.temp_dep.setChecked(bool(setup.temperature_dependent))
        self.solid_temp_dep.setChecked(bool(setup.solid_temperature_dependent))
        self.condensation.setChecked(bool(setup.condensation))
        self.cond_start.setValue(int(setup.condensation_start))
        self.cond_ramp.setValue(int(setup.condensation_ramp))
        self.gravity.setCurrentIndex(max(0, self.gravity.findData(setup.gravity or "")))
        self.turbulence.setCurrentIndex(max(0, self.turbulence.findData(setup.turbulence_model)))
        self.radiation.setCurrentIndex(max(0, self.radiation.findData(setup.radiation)))
        self.wall_emissivity.setValue(float(setup.wall_emissivity))
        self.gas_absorption.setValue(float(setup.gas_absorption))
        self.heat_tol.setValue(float(setup.heat_flow_tol) * 100.0)
        self.map_previous.setChecked(bool(setup.map_previous))
        self.own_start.setChecked(setup.t_start_fluid is not None or setup.t_start_solid is not None)
        for w, t in ((self.t_start_fluid, setup.t_start_fluid), (self.t_start_solid, setup.t_start_solid)):
            if t is not None:
                w.setValue(float(t))
        self.second_order.setChecked(bool(setup.energy_second_order))
        self.bridge_islands.setChecked(bool(setup.bridge_islands))
        self.iterations.setValue(int(setup.iterations))
        self._refresh_wall_list(0)
        from cfd_studio.solver.goals import ChtGoal

        self.goals = [ChtGoal(**vars(g)) for g in setup.goals] or [ChtGoal(**vars(g)) for g in setup.active_goals()]
        self.copy_equations(setup)
        self._fill_goal_table()
        self._update_mesh_hint()
        self._boundary_reload()
        self._devices_reload()

    @staticmethod
    def _fit_table(t) -> None:
        """Spalten nach Inhalt (Namen höchstens 260 px), voller Text als Tooltip; danach frei ziehbar."""
        for r in range(t.rowCount()):
            for c in range(t.columnCount()):
                it = t.item(r, c)
                if it is not None and it.text():
                    it.setToolTip(it.text())
        t.resizeColumnsToContents()
        for c in range(t.columnCount()):
            w = t.cellWidget(0, c) if t.rowCount() else None
            want = max(t.columnWidth(c), (w.sizeHint().width() + 8) if w is not None else 0)
            t.setColumnWidth(c, min(want, 150 if w is not None else 200))

    def _fill_porous(self, porous: dict) -> None:
        from cfd_studio.solver.cht_case import perforated_plate_zeta

        t = self.porous_table
        parts = list(getattr(self.geo, "porous", []) or [])
        t.setVisible(bool(parts))
        t.setRowCount(0)
        for r, part in enumerate(parts):
            t.insertRow(r)
            it = QTableWidgetItem(part["name"])
            it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            t.setItem(r, 0, it)
            sp = _spin(1.0, 99.0, 100.0 * porous.get(part["name"], 0.4), 1, "%")
            z = QTableWidgetItem(f"{perforated_plate_zeta(sp.value() / 100):.2f}")
            z.setFlags(z.flags() & ~Qt.ItemIsEditable)
            sp.valueChanged.connect(lambda v, z=z: z.setText(f"{perforated_plate_zeta(v / 100):.2f}"))
            sp.valueChanged.connect(self._tree_timer.start)
            t.setCellWidget(r, 1, sp)
            t.setItem(r, 2, z)

    def current_porous(self) -> dict:
        t = self.porous_table
        return {t.item(r, 0).text(): t.cellWidget(r, 1).value() / 100.0 for r in range(t.rowCount())
                if t.item(r, 0) is not None and t.cellWidget(r, 1) is not None}

    def _fill_contacts(self, contacts: list[ChtContact]) -> None:
        g = self.geo
        known = {tuple(sorted((c.body_a, c.body_b))): c.resistance for c in contacts}
        self._contact_layers = {tuple(sorted((c.body_a, c.body_b))): [dict(x) for x in c.layers]
                                for c in contacts if c.layers}
        t = self.contact_table
        t.setRowCount(0)
        for a, b, area in contact_pairs(g):
            r = t.rowCount()
            t.insertRow(r)
            item = QTableWidgetItem(f"{g.body(a).name} ↔ {g.body(b).name}")
            item.setData(Qt.UserRole, (a, b))
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            t.setItem(r, 0, item)
            ai = QTableWidgetItem(f"{area * 1e4:.1f} cm²")
            ai.setFlags(ai.flags() & ~Qt.ItemIsEditable)
            t.setItem(r, 1, ai)
            res = CompactDoubleSpinBox()
            res.setDecimals(6)
            res.setRange(0.0, 1000.0)
            res.setSingleStep(1e-4)
            res.setValue(known.get(tuple(sorted((a, b))), 0.0))
            combo = QComboBox()
            for name, val in CONTACT_PRESETS:
                combo.addItem(name, val)
            combo.addItem("benutzerdefiniert", None)

            def sync_combo(_v=None, combo=combo, res=res):
                i = next((k for k in range(combo.count() - 1)
                          if abs(combo.itemData(k) - res.value()) <= 1e-12 * max(res.value(), 1.0)),
                         combo.count() - 1)
                combo.blockSignals(True)
                combo.setCurrentIndex(i)
                combo.blockSignals(False)

            def from_combo(i, combo=combo, res=res):
                v = combo.itemData(i)
                if v is not None:
                    res.setValue(v)

            sync_combo()
            combo.currentIndexChanged.connect(from_combo)
            res.valueChanged.connect(sync_combo)
            res.valueChanged.connect(self._tree_timer.start)
            t.setCellWidget(r, 2, combo)
            t.setCellWidget(r, 3, res)
            pair = tuple(sorted((a, b)))
            btn = QPushButton()

            def show_layers(btn=btn, pair=pair):
                ls = self._contact_layers.get(pair) or []
                btn.setText(ChtContact(pair[0], pair[1], layers=ls).label() if ls else "Schichten …")

            def edit_layers(_c=False, btn=btn, res=res, pair=pair, name=item.text(), refresh=show_layers):
                from cfd_studio.ui.layer_dialog import LayerDialog

                dlg = LayerDialog(name, self._contact_layers.get(pair) or [], self)
                if dlg.exec() != QDialog.Accepted:
                    return
                ls = dlg.layers()
                if ls:
                    self._contact_layers[pair] = ls
                    res.blockSignals(True)                       # R aus den Schichten; Vorgabe-Auswahl nachführen
                    res.setValue(ChtContact(pair[0], pair[1], layers=ls).resistance)
                    res.blockSignals(False)
                    sync_combo()
                else:
                    self._contact_layers.pop(pair, None)
                refresh()
                self._tree_timer.start()

            def drop_layers(_v=None, pair=pair, refresh=show_layers):
                if pair in self._contact_layers:   # R von Hand geändert (oder Vorgabe gewählt): Schichten gelten nicht mehr
                    self._contact_layers.pop(pair, None)
                    refresh()

            btn.clicked.connect(edit_layers)
            res.valueChanged.connect(drop_layers)
            show_layers()
            t.setCellWidget(r, 4, btn)

    def current_contacts(self) -> list[ChtContact]:
        out = []
        for r in range(self.contact_table.rowCount()):
            a, b = self.contact_table.item(r, 0).data(Qt.UserRole)
            v = self.contact_table.cellWidget(r, 3).value()
            ls = (getattr(self, "_contact_layers", {}) or {}).get(tuple(sorted((a, b))))
            if ls:
                out.append(ChtContact(a, b, v, layers=ls))
            elif v > 0:
                out.append(ChtContact(a, b, v))
        return out

    def _apply_medium(self, f: ChtFluidSetup, key: str) -> None:
        """Stoffwerte eines Datenbank-Fluids in das Setup übernehmen."""
        if not key:
            return
        from cfd_studio.core.material_db import all_fluids

        m = all_fluids().get(key)
        if m is None:                          # nicht mehr in der Datenbank: Werte aus dem Projekt
            old = getattr(self, "_known_fluids", {}).get(key)
            if old is None:
                return
            m_vals = (old.density, old.viscosity, old.cp, old.conductivity, old.molar_mass, old.medium_name)
            table = old.table
        else:
            m_vals = (m.density, m.viscosity, m.cp, m.conductivity, m.molar_mass, m.name)
            table = [list(r) for r in m.table] if m.table else None
        f.medium = key
        f.density, f.viscosity, f.cp, f.conductivity, f.molar_mass, f.medium_name = m_vals
        f.table = table
        from cfd_studio.physics.combustion import EXHAUST_MEDIA

        if key in EXHAUST_MEDIA:               # Abgas: Zusammensetzung gehört zum Stoff (Taupunkt, c_p(T))
            f.fuel, f.air_ratio = EXHAUST_MEDIA[key]

    @staticmethod
    def _sync_exhaust(medium, fuel, air) -> None:
        """Brennstoff und λ dem gewählten Abgas nachführen; beim Wechsel weg vom Abgas wieder zurücknehmen."""
        from cfd_studio.physics.combustion import EXHAUST_MEDIA

        preset = EXHAUST_MEDIA.get(medium.currentData())
        old = EXHAUST_MEDIA.get(medium.property("exhaust"))
        if preset:
            fuel.setCurrentIndex(max(0, fuel.findData(preset[0])))
            air.setValue(preset[1])
        elif old and fuel.currentData() == old[0] and abs(air.value() - old[1]) < 1e-9:
            fuel.setCurrentIndex(0)
        medium.setProperty("exhaust", medium.currentData() if preset else "")

    def current_setup(self) -> ChtSetup:
        """Einstellungen aus den Tabellen lesen."""
        g = self.geo
        fluids = []
        names = set()
        for r in range(self.fluid_table.columnCount()):
            key = self.fluid_table.item(0, r).data(Qt.UserRole)
            name = "".join(ch for ch in self.fluid_table.item(0, r).text().strip().lower() if ch.isalnum()) or key
            if name in names:
                name = f"{name}{r + 1}"
            names.add(name)
            kind = self.fluid_table.cellWidget(1, r).currentData()
            fs = next(x for x in g.fluids if x.key == key)
            inlet = self.fluid_table.cellWidget(2, r).currentData() or ""
            area = next((o.area for o in fs.openings if o.name == inlet), 0.0)
            f = ChtFluidSetup(key, name, kind, inlet, self.fluid_table.cellWidget(3, r).currentData() or "",
                              self.fluid_table.cellWidget(4, r).currentData(),
                              self.fluid_table.cellWidget(5, r).value()
                              / flow_unit(self.fluid_table.cellWidget(4, r).currentData())[2],
                              self.fluid_table.cellWidget(6, r).value(), inlet_area=area)
            t = self.fluid_table
            if kind == "liquid":
                from cfd_studio.physics.materials import water

                w = water(min(max(f.t_inlet, 0.0), 100.0))
                f.p_outlet, f.density, f.viscosity, f.cp, f.conductivity = (3e5, w.density, w.dynamic_viscosity,
                                                                            w.cp, w.conductivity)
            if t.cellWidget(7, r) is not None:
                self._apply_medium(f, t.cellWidget(7, r).currentData() or "")
                f.fouling = t.cellWidget(9, r).value()
                if kind == "gas":
                    from cfd_studio.physics.combustion import EXHAUST_MEDIA

                    fuel = t.cellWidget(10, r).currentData() or ""
                    if fuel or f.medium not in EXHAUST_MEDIA:   # Abgas-Stoff bringt seine Zusammensetzung mit
                        f.fuel, f.air_ratio = fuel, t.cellWidget(11, r).value()
                    f.water_fraction = t.cellWidget(12, r).value() / 100.0
            if t.rowCount() > 13 and t.cellWidget(13, r) is not None:
                f.p_outlet = t.cellWidget(13, r).value() * 1e5
            if t.rowCount() > 14 and t.cellWidget(14, r) is not None:
                f.particles = t.cellWidget(14, r).property("settings") or None
            self._apply_openings(f, fs)
            fluids.append(f)
        materials, excluded = {}, []
        for r in range(self.solid_table.rowCount()):
            mat = self.solid_table.cellWidget(r, 2).currentData()
            key = self.solid_table.item(r, 0).data(Qt.UserRole)
            if mat and g.body(key).point is not None:
                materials[key] = mat
            elif not mat and g.body(key).point is not None:
                excluded.append(key)
        contacts = self.current_contacts() if hasattr(self, "contact_table") else []
        # nur Kontakte zwischen gerechneten Bauteilen
        contacts = [c for c in contacts if c.body_a in materials and c.body_b in materials]
        heat = {}
        for r in range(self.solid_table.rowCount()):
            w = self.solid_table.cellWidget(r, 3)
            key = self.solid_table.item(r, 0).data(Qt.UserRole)
            if w is not None and w.value() and key in materials:
                heat[key] = w.value()
        part_fouling = {}
        for r in range(self.solid_table.rowCount()):
            w = self.solid_table.cellWidget(r, 4)
            key = self.solid_table.item(r, 0).data(Qt.UserRole)
            if w is not None and w.value() > 0 and key in materials:
                part_fouling[key] = w.value()
        solids = solid_groups(g, materials, contacts, getattr(self, "_known_props", None), heat, part_fouling,
                              getattr(self, "_known_tables", None),
                              getattr(self, "_kept", {}).get("fixed_temperatures"))
        # Ist das Netz schon nach anderen Namen aufgeteilt (Kommandozeile, KI-Assistent), bleiben sie: Sonst gälte es
        # als veraltet
        names = [getattr(self, "_known_solids", {}).get((s.material, frozenset(s.bodies)), s.name) for s in solids]
        if len(set(names)) == len(names):
            for s, name in zip(solids, names):
                s.name = name
        walls = [ChtWallCondition(**vars(w)) for w in getattr(self, "walls", []) if w.targets]
        from cfd_studio.solver.goals import ChtGoal

        goal_list = [ChtGoal(**vars(g)) for g in getattr(self, "goals", [])]
        equations = [eg.EquationGoal(**vars(e)) for e in self.equations]
        import copy

        return self._devices_apply(ChtSetup(fluids, solids, self.cell.value() / 1000.0, self.level.value(),
                        **copy.deepcopy(getattr(self, "_kept", {})),
                        iterations=self.iterations.value(),
                        n_processes=self.processes.value(), axial_stretch=self.stretch.value(), walls=walls,
                        contacts=contacts, heat_sources=heat, goals=goal_list, excluded_bodies=excluded,
                        equation_goals=equations,
                        porous=self.current_porous() if hasattr(self, "porous_table") else {},
                        part_fouling=part_fouling, layers=self.layers.value(),
                        layer_expansion=self.layer_expansion.value(), layer_final=self.layer_final.value(),
                        solver=self.solver.currentData() or "openfoam",
                        temperature_dependent=self.temp_dep.isChecked(),
                        solid_temperature_dependent=self.solid_temp_dep.isChecked(),
                        condensation=self.condensation.isChecked(),
                        condensation_start=self.cond_start.value(), condensation_ramp=self.cond_ramp.value(),
                        gravity=self.gravity.currentData() or "",
                        turbulence_model=self.turbulence.currentData() or "kOmegaSST",
                        radiation=self.radiation.currentData() or "off",
                        wall_emissivity=self.wall_emissivity.value(),
                        gas_absorption=self.gas_absorption.value(),
                        heat_flow_tol=self.heat_tol.value() / 100.0,
                        map_previous=self.map_previous.isChecked(),
                        t_start_fluid=self.t_start_fluid.value() if self.own_start.isChecked() else None,
                        t_start_solid=self.t_start_solid.value() if self.own_start.isChecked() else None,
                        energy_second_order=self.second_order.isChecked(),
                        bridge_islands=self.bridge_islands.isChecked(),
                        local_meshes=list(getattr(self, "local_meshes", []))))

    def _fill_mesh_table(self) -> None:
        """Zellen und Netzqualität je Bereich aus cht_mesh.json."""
        from PySide6.QtGui import QBrush, QColor

        from cfd_studio.core.cht_workflow import mesh_info

        t = self.mesh_table
        t.setRowCount(0)
        info = mesh_info(self.project.mesh_dir()) if self.project is not None else None
        if not info:
            return
        quality = info.get("quality") or {}
        from cfd_studio.core.cht_workflow import quality_verdict

        word, vlines = quality_verdict(quality)
        color = {"gut": "#2e7d32", "brauchbar": "#b26a00", "schlecht": "#b3261e"}.get(word, "#555555")
        self.mesh_verdict.setText(f"<b>Netzqualität gesamt: <font color='{color}'>{word}</font></b>"
                                  + ("<br>" + "<br>".join(vlines) if word != "gut" else ""))
        for r, (name, n) in enumerate((info.get("cells") or {}).items()):
            q = quality.get(name) or {}
            t.insertRow(r)
            t.setItem(r, 0, QTableWidgetItem(name))
            t.setItem(r, 1, QTableWidgetItem(f"{n:,}".replace(",", ".")))
            if q and "error" not in q:
                t.setItem(r, 2, QTableWidgetItem(f"{q['max_non_ortho']:.0f}°"))
                t.setItem(r, 3, QTableWidgetItem(f"{q['max_skewness']:.2f}"))
                warn = []
                if q["max_non_ortho"] > 70:
                    warn.append("Nichtorthogonalität hoch")
                if q["max_skewness"] > 4.0:
                    warn.append("einzelne schiefe Zellen")
                bad = not q.get("ok")
                text = ("Fehler: " + "; ".join(q.get("problems") or [])) if bad else (
                    "brauchbar – " + ", ".join(warn) if warn else "gut")
                bad = bad or bool(warn)
                item = QTableWidgetItem(text)
                item.setForeground(QBrush(QColor("#b3261e" if bad else "#2e7d32")))
                t.setItem(r, 4, item)
            else:
                t.setItem(r, 4, QTableWidgetItem("nicht geprüft – „Netzqualität prüfen“"))
            lay = (info.get("layers") or {}).get(name)
            if lay and t.item(r, 4) is not None:
                cov = lay.get("coverage", 0.0)
                extra = f"; Grenzschicht {lay['requested']} Schichten auf {cov * 100:.0f} %"
                item = t.item(r, 4)
                item.setText(item.text() + extra)
                item.setToolTip("\n".join(f"{k}: {v['layers']:.1f} Schichten, {v['thickness'] * 1000:.3g} mm "
                                          f"({v['percent']:.0f} % der Solldicke)" for k, v in lay["patches"].items()))
                if cov < 0.7:
                    from PySide6.QtGui import QBrush as _B, QColor as _C
                    item.setForeground(_B(_C("#b3261e")))
        for isl in info.get("islands") or []:                # Bauteile ohne Festkörperverbindung im Netz
            from PySide6.QtGui import QBrush as _B, QColor as _C
            r = t.rowCount()
            t.insertRow(r)
            name = isl.get("body") or isl.get("region")
            cells = [QTableWidgetItem(str(name)), QTableWidgetItem(f"{isl['cells']:,}".replace(",", ".")),
                     QTableWidgetItem(""), QTableWidgetItem(""),
                     QTableWidgetItem("Insel: ohne Festkörperverbindung – Kontakt prüfen")]
            cells[0].setIcon(status_icon(None))
            for j, item in enumerate(cells):
                item.setForeground(_B(_C("#b3261e")))
                item.setToolTip("Dieses Bauteil hat im Netz keine Verbindung zu den übrigen Festkörpern (dünne "
                                "Kontaktfläche als Spalt vernetzt). Es tauscht Wärme nur mit dem Fluid aus – seine "
                                "Temperatur ist dann zu hoch bzw. zu niedrig. Abhilfe: Kontakt im CAD verbreitern, "
                                "Teile vereinigen oder Netz feiner/gröber wählen.")
                t.setItem(r, j, item)
        self.island_btn.setVisible(self._island_suggestion() is not None)
        total = sum((info.get("cells") or {}).values())
        self.check_btn.setText(f"Netzqualität prüfen ({total:,} Zellen)".replace(",", "."))

    def start_mesh_check(self) -> bool:
        from cfd_studio.core.cht_workflow import check_regions, mesh_info

        info = mesh_info(self.project.mesh_dir()) if self.project is not None else None
        if not info or self._busy():
            QMessageBox.information(self, "CFD Studio", "Zuerst das Netz erzeugen.")
            return False
        runner = self._runner()
        if runner is None:
            return False
        mdir, regions = self.project.mesh_dir(), list(info.get("cells") or {})

        def job(r, on_line):
            q = check_regions(mdir, regions, r, on_line)
            data = mesh_info(mdir) or {}
            data["quality"] = q
            (mdir / "cht_mesh.json").write_text(json.dumps(data, indent=2), encoding="utf-8", newline="\n")
            return q

        self.stage_changed.emit("Netzqualität wird geprüft …")
        self._start("check", job, runner)
        return True

    def estimated_cells(self) -> int | None:
        """Geschätzte Zellzahl des Netzes mit den aktuellen Einstellungen (vor dem Vernetzen)."""
        from cfd_studio.core.cht_workflow import estimate_cells_geometry

        if self.geo is None:
            return None
        try:
            return estimate_cells_geometry(self.geo, self.current_setup())
        except Exception:  # noqa: BLE001 – Tabellen noch nicht gefüllt
            return None

    def _update_mesh_hint(self) -> None:
        from cfd_studio.core import resource_manager as rm
        from cfd_studio.core.cht_workflow import CELL_UNCERTAINTY

        s = self.cell.value() / 2 ** self.level.value()
        st = self.stretch.value()
        text = f"Zellen an den Flächen: {s:.2f} × {s:.2f} × {s * st:.2f} mm"
        n = self.estimated_cells()
        if n:
            def mio(x):
                return f"{x / 1e6:.2f}".replace(".", ",") + " Mio." if x >= 1e5 else f"{x / 1e3:.0f}".replace(".", ",") + " Tsd."
            need = rm.estimate_memory_gb(n, self.processes.value())
            text += (f"<br><b>Geschätzte Netzgröße: ≈ {mio(n)} Zellen</b> ({mio(n * (1 - CELL_UNCERTAINTY))} … "
                     f"{mio(n * (1 + CELL_UNCERTAINTY))}), Arbeitsspeicher beim Vernetzen ≈ {need:.0f} GB")
            if not hasattr(self, "_hw_hint"):                # einmal abfragen (WSL-Aufruf dauert)
                self._hw_hint = self._hardware()
            hw = self._hw_hint
            total = getattr(hw, "memory_total_gb", None) if hw is not None else None
            if total and need > 0.8 * total:
                text += f" – <font color='#b3261e'>mehr als verfügbar ({total:.0f} GB): Grundzelle größer wählen</font>"
            from cfd_studio.core.cht_workflow import mesh_info

            info = mesh_info(self.project.mesh_dir()) if self.project is not None else None
            if info and info.get("cells"):
                text += f"<br>Vorhandenes Netz: {mio(sum(info['cells'].values()))} Zellen"
        self.mesh_hint.setText(text)

    def _update_solver_hint(self) -> None:
        own = self.solver.currentData() != "openfoam"
        self.iterations.setEnabled(not own)
        self.solver_hint.setText(
            "<b>CFD Studio</b>: schnelle Alternative. OpenFOAM rechnet die Strömung aller Fluide gleichzeitig, CFD Studio "
            "die gekoppelte Wärmeleitung in Fluiden und Festkörpern. Schnell, Stoffwerte bei der mittleren "
            "Temperatur (Gas wird bei Bedarf mit neuen Werten nachgerechnet). Iterationen der Strömung regelt "
            "die Konvergenz über die Zielgrößen."
            if own else
            "<b>OpenFOAM chtMultiRegionSimpleFoam</b> (Standard): Strömung und Wärme in einem gekoppelten Löser, "
            "temperaturabhängige Dichte (Auftrieb) – genauer bei großen Temperaturunterschieden, aber deutlich "
            "langsamer (Stunden bei großen Baugruppen). „Iterationen“ begrenzt die Rechnung.")
        if getattr(self, "cond_start", None) is not None:
            used = not own and self.condensation.isChecked()
            self.cond_start.setEnabled(used)
            self.cond_ramp.setEnabled(used)
        if not own and getattr(self, "condensation", None) is not None and self.condensation.isChecked():
            self.solver_hint.setText(self.solver_hint.text() + "<br>Kondensation: an den Gaswänden mit Festkörper "
                                     "dahinter, mit eigener OpenFOAM-Bibliothek. Startwerte "
                                     "kommen nur von OpenFOAM.")
        if own and getattr(self, "turbulence", None) is not None and self.turbulence.currentData() != "kOmegaSST":
            self.solver_hint.setText(self.solver_hint.text() + "<br><font color='#b3261e'>Das gewählte "
                                     "Turbulenzmodell wirkt nur mit dem OpenFOAM-Löser.</font>")
        if own and getattr(self, "radiation", None) is not None and self.radiation.currentData() != "off":
            self.solver_hint.setText(self.solver_hint.text() + "<br><font color='#b3261e'>Strahlung wirkt "
                                     "nur mit dem OpenFOAM-Löser.</font>")
        if own and getattr(self, "gravity", None) is not None and self.gravity.currentData():
            self.solver_hint.setText(self.solver_hint.text() + "<br><font color='#b3261e'>Schwerkraft/Auftrieb wirkt "
                                     "nur mit dem OpenFOAM-Löser.</font>")

    # ------------------------------------------------------------- Analysebaum
    ROLE = Qt.UserRole

    def _item(self, parent, text: str, page: str | None, icon_name: str, data=None) -> QTreeWidgetItem:
        from cfd_studio.ui.icons import icon

        it = QTreeWidgetItem(parent, [text])
        it.setIcon(0, icon(icon_name))
        it.setData(0, self.ROLE, (page, data))
        it.setData(0, self.ROLE + 1, icon_name)              # Art des Eintrags (Einlass, Auslass …)
        return it

    @staticmethod
    def _place_before(item, sibling) -> None:
        """Eintrag im Baum vor einen anderen desselben Ordners schieben."""
        parent = item.parent()
        parent.insertChild(parent.indexOfChild(sibling), parent.takeChild(parent.indexOfChild(item)))

    def _mark_missing(self, item, tip: str) -> None:
        """Pflichtangabe fehlt: Warnsymbol statt des Symbols der Art."""
        item.setIcon(0, self._icon("warn"))
        item.setToolTip(0, tip)

    @property
    def current_run(self) -> str | None:
        return getattr(self, "_current_run", None)

    @current_run.setter
    def current_run(self, name: str | None) -> None:
        self._current_run = name
        tree = getattr(self, "tree", None)                       # Überschrift „Ergebnisse (…)“ wie in Flow
        root = tree.topLevelItem(0) if tree is not None and tree.topLevelItemCount() else None
        for i in range(root.childCount() if root is not None else 0):
            item = root.child(i)
            if item.data(0, self.ROLE + 1) == "results":
                item.setText(0, self._results_title())

    def _results_title(self) -> str:
        return f"Ergebnisse ({self.current_run})" if self.current_run else "Ergebnisse (Nicht geladen)"

    def _refresh_tree(self) -> None:
        """Baum aus Projekt, Zerlegung und Einstellungen neu aufbauen – gegliedert und benannt wie in SolidWorks
        Flow (Dateneingabe: Berechnungsraum, Fluidteilräume, Festkörpermaterial, Randbedingungen, Ziele,
        Vernetzung; Ergebnisse: Darstellungen in Flow-Reihenfolge). Ordner ohne Gegenstück in Flow
        (Simulationen, Geometrie, Rechensteuerung) stehen nur bei Bedarf oder über „Baumstruktur anpassen“ da."""
        from cfd_studio.postprocessing.features import GROUP_LABELS, PARAMETER_KINDS

        self.tree.blockSignals(True)
        self.tree.clear()
        p = self.project
        if p is None:
            self.tree.blockSignals(False)
            return
        root = self._item(self.tree, p.name, "geometry", "project")
        groups = []                                  # wie in Flow zugeklappt: Bauteile unter ihrem Werkstoff
        if len(p.sim_names()) >= 2 or folder_shown(self.settings, "sims"):
            sims = self._item(root, "Simulationen", None, "runs", ("simfolder", None))
            for name in p.sim_names():
                n = len(p.runs_of(name))
                active = name == p.active_sim
                it = self._item(sims, f"{name}{' (aktiv)' if active else ''} – {n} {'Lauf' if n == 1 else 'Läufe'}",
                                None, "run" if active else "runs", ("sim", name))
                if active:
                    font = it.font(0)
                    font.setBold(True)
                    it.setFont(0, font)
            if len(p.sim_names()) >= 2:
                self._item(sims, "Simulationen vergleichen …", None, "results", ("simcompare", None))
        inputs = self._item(root, "Dateneingabe", "geometry", "inputs")
        if p.step_file or self.geo is not None:
            self._item(inputs, "Berechnungsraum", "domain", "domain")
        problem = ("Baugruppe importieren (Reiter „Projekt“)" if not p.step_file else
                   "Prüfung nicht bestanden: Klick zeigt den Grund" if self._check_error else
                   "Teile oder Deckel geändert: Geometrie neu prüfen" if self.geometry_stale() else "")
        # Körper ist selbst das Strömungsvolumen: kein Festkörper, sonst stünde das Bauteil nirgends im Baum
        flow_only = self.geo is not None and self.geo.flow_volume and not self.geo.bodies
        if problem or self.geo is None or flow_only or folder_shown(self.settings, "geometry"):
            gi = self._item(inputs, "Geometrie", "geometry", "geometry")
            step = Path(p.step_file).name if p.step_file else "keine Baugruppe"
            half = " (Halbmodell)" if self.geo is not None and self.geo.symmetry else ""
            geo_item = self._item(gi, f"Baugruppe: {step}{half}", "geometry", "geometry")
            if problem:
                self._mark_missing(geo_item, problem)
            if flow_only:
                part = self._item(geo_item, f"{Path(step).stem} (Strömungsvolumen)", "geometry", "geometry",
                                  ("bodies", tuple(f.key for f in self.geo.fluids)))
                part.setToolTip(0, "Dieser Körper ist das Fluid selbst. Ein Rohr oder Gehäuse darum wird nicht "
                                   "mitgerechnet.")
            if p.discs:
                self._item(gi, "Deckel: " + ", ".join(d["name"] for d in p.discs), "lids", "lid")
        fl = self._item(inputs, "Fluidteilräume", "fluids", "regions")
        so = self._item(inputs, "Festkörpermaterial", "solids", "material")
        if flow_only:
            self._item(so, "keine Festkörper (nur Strömung)", "solids", "material")
        bc = self._item(inputs, "Randbedingungen", "fluids", "physics")
        gb = self._item(inputs, "Ziele", "goals", "goal")
        mi = self._item(inputs, "Vernetzung", "mesh", "mesh")
        sv = (self._item(inputs, "Rechensteuerung", "solver", "solver")
              if folder_shown(self.settings, "solver") else None)
        if self.geo is not None:
            try:
                setup = self.current_setup()
            except Exception:  # noqa: BLE001 – Tabellen noch leer
                setup = None
            for row, f in enumerate(setup.fluids if setup else []):
                kind = "Gas" if f.kind == "gas" else "Flüssigkeit"
                extra = [f.medium_name] if f.medium else []
                if f.fouling > 0:
                    extra.append(f"R_f {f.fouling:.2g} m²·K/W")
                it = self._item(fl, f.name, "fluids", "regions", row)
                it.setToolTip(0, f"{f.name} ({kind}{', ' + ', '.join(extra) if extra else ''})"
                              + self._devices_region_text(f))
            if setup:
                self._boundary_tree(bc, setup)
            for i, w in enumerate(self.walls):
                it = self._item(bc, w.name, "boundary", "wall", ("wall", i))
                it.setToolTip(0, f"{w.name}: {w.describe()}")
            if not self.walls and folder_shown(self.settings, "walls"):
                self._item(bc, "Wand: alle Außenflächen adiabat", "walls", "wall")
            for s in setup.solids if setup else []:
                if len(s.bodies) == 1 and s.name != f"fest_{s.material}":
                    self._item(so, f"{self.geo.body(s.bodies[0]).name}: {material_label(s.material)}",
                               "solids", "material", ("body", s.bodies[0]))
                else:
                    grp = self._item(so, material_label(s.material), "solids", "material", ("bodies", tuple(s.bodies)))
                    grp.setToolTip(0, f"{material_label(s.material)}: {len(s.bodies)} "
                                      f"{'Teil' if len(s.bodies) == 1 else 'Teile'}")
                    groups.append(grp)
                    for key in s.bodies:               # jedes Bauteil einzeln (Auswahl in der Grafik)
                        self._item(grp, self.geo.body(key).name, "solids", "material", ("body", key))
            cts = self.current_contacts()
            if cts or folder_shown(self.settings, "contacts"):
                kt = self._item(inputs, "Kontaktwiderstände" + (f" ({len(cts)})" if cts else ""), "solids", "contact",
                                ("folder", "contacts"))
                for c in cts:
                    self._item(kt, f"{self.geo.body(c.body_a).name} ↔ {self.geo.body(c.body_b).name}: {c.label()}",
                               "solids", "contact", ("contact", (c.body_a, c.body_b)))
                self._place_before(kt, gb)
            n_off = sum(1 for r in range(self.solid_table.rowCount())
                        if not self.solid_table.cellWidget(r, 2).currentData())
            if n_off:
                self._item(so, f"nicht gerechnet: {n_off} Teile", "solids", "material")
            heat = setup.heat_sources if setup else {}
            if heat or folder_shown(self.settings, "heat"):
                hs = self._item(inputs, "Wärmequellen", "solids", "heat", ("folder", "heat"))
                for key, q in heat.items():
                    self._item(hs, f"{self.geo.body(key).name}: {q:g} W", "solids", "heat", ("body", key))
                self._place_before(hs, gb)
            self._devices_tree(inputs, gb, setup)
            it = self._item(mi, "Globales Netz", "mesh", "mesh")
            tip = f"Grundzelle {self.cell.value():g} mm, Stufe {self.level.value()}"
            if self.layers.value():
                tip += f", Grenzschicht {self.layers.value()} Schichten (Wachstum {self.layer_expansion.value():g})"
            it.setToolTip(0, tip)
            names = {b.key: b.name for b in self.geo.bodies}
            for i, m in enumerate(getattr(self, "local_meshes", [])):
                it = self._item(mi, m.name or f"Lokales Netz {i + 1}", "mesh", "refine", ("local", i))
                it.setToolTip(0, m.describe(names) + ("" if m.enabled else " (ausgeschaltet)"))
                if not m.enabled:                        # grau wie in Flow
                    it.setForeground(0, QBrush(QColor(theme.TEXT_2)))
            if sv is not None:
                solver = "CFD Studio" if self.solver.currentData() != "openfoam" else "OpenFOAM chtMultiRegionSimpleFoam"
                self._item(sv, f"Löser: {solver}, {self.processes.value()} Kerne", "solver", "solver")
                phys = [x for x, on in (("temperaturabhängige Stoffwerte", self.temp_dep.isChecked()),
                                        ("λ(T) der Festkörper", self.solid_temp_dep.isChecked()),
                                        ("Energie 2. Ordnung", self.second_order.isChecked()),
                                        ("Kondensation", self.condensation.isChecked()),
                                        ("Inseln ankoppeln", self.bridge_islands.isChecked()),
                                        (f"Schwerkraft {self.gravity.currentData()}", bool(self.gravity.currentData())))
                        if on]
                self._item(sv, "Physik: " + (", ".join(phys) if phys else "konstante Stoffwerte"), "solver", "physics")
                self._item(sv, "Startwerte: " + ("vom vorherigen Netz/Lauf übernehmen" if self.map_previous.isChecked()
                                                 else "aus der Ruhe")
                           + (f", Fluide {self.t_start_fluid.value():g} °C, Festkörper {self.t_start_solid.value():g} °C"
                              if self.own_start.isChecked() else ""), "solver", "solver")
            def ordered(entries):                 # die Nummer im Eintrag bleibt die der Liste
                pairs = list(enumerate(entries))
                if self.settings.goal_order == "alpha":
                    pairs.sort(key=lambda p: p[1].name.casefold())
                return pairs

            for i, g in ordered(self.goals):
                it = self._item(gb, g.name, "goals", "goal", ("goal", i))
                it.setToolTip(0, "Ziel für die Konvergenz" if g.convergence else "Ziel ohne Konvergenzprüfung")
            for i, e in ordered(self.equations):
                it = self._item(gb, e.name + (f" [{e.unit}]" if e.unit else ""), "equation", "equation",
                                ("equation", i))
                it.setToolTip(0, e.expression)
                problem = self._equation_problem(i)
                if problem:
                    self._mark_missing(it, problem)
        res = self._item(root, self._results_title(), "results", "results")
        net = self._item(res, "Vernetzung", "results", "mesh", ("mesh", None))
        self._item(net, "Vernetzung 1", "results", "mesh", ("mesh", None))
        # wie in Flow: leere Ordner, Darstellungen legt erst „Einfügen“ an
        cut = self._item(res, "Schnittdarstellungen", "results", "cut", ("group", "cut"))
        surf = self._item(res, "Oberflächendarstellungen", "results", "surface", ("group", "surface"))
        has_iso = any(f.kind == "iso" for f in self.features())
        iso = (self._item(res, "ISO-Flächen", "results", "iso", ("group", "iso"))
               if has_iso or folder_shown(self.settings, "iso") else res)
        traj = self._item(res, "Stromlinien", "results", "trajectories", ("view", "streamlines"))
        self._item(res, "Partikelstudien", "results", "trajectories", ("action", "particles"))
        parents = {"cut": cut, "surface": surf, "iso": iso, "trajectories": traj}
        for kind in ("point", "area", "volume", "xy"):                     # Reihenfolge wie in Flow
            used = any(f.kind == kind for f in self.features())
            parents[kind] = (self._item(res, GROUP_LABELS[kind], "results", kind, ("group", kind))
                             if used or folder_shown(self.settings, kind) else res)
        for i, f in enumerate(self.features()):
            parent = parents.get(f.kind, res)
            it = self._item(parent, f.name, "feature", f.kind, ("feature", i))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Checked if f.visible else Qt.Unchecked)
        self._item(res, "Zieldarstellungen", "results", "goal", ("tab", "Zielgrößen"))
        self._item(res, "Bericht", "results", "report", ("action", "report"))
        anim = self._item(res, "Animationen", "results", "animation", ("folder", "animation"))
        self._item(anim, "Querschnitt durchfahren", "results", "animation", ("action", "cut"))
        self._item(anim, "Rundumsicht", "results", "animation", ("action", "orbit"))
        export = self._item(res, "Export", "results", "report", ("folder", "export"))
        for text, key in (("Ergebnisse als Excel …", "excel"), ("Ergebnisse als CSV …", "csv"),
                          ("Bild der Ansicht …", "image"), ("ParaView …", "paraview")):
            self._item(export, text, "results", "report", ("action", key))
        self._item(res, "Kennwerte und Diagramme", "results", "values", ("tab", "Ergebnisse"))
        runs = self._item(res, "Läufe", "results", "runs")
        for name in reversed(p.runs_of()):
            label = name + (" (Störfall)" if (p.runs_dir() / name / "stoerfall.txt").exists() else "")
            run_item = self._item(runs, label, "results", "run", name)
            for work in self.fem_studies(name):          # Festigkeitsrechnungen (FEM) nach diesem Lauf
                self._item(run_item, f"Festigkeit {work.name[4:]}", "results", "values", ("fem", str(work)))
        if len(p.runs_of()) >= 2:
            self._item(runs, "Läufe vergleichen", "results", "results", "__compare__")
        for st in self.studies():
            self._item(runs, f"Parameterstudie {st[7:]}", "results", "results", ("study", st))
        for st in self.case_studies():
            self._item(runs, f"Fallstudie {st[5:]}", "results", "results", ("casestudy", st))
        for st in self.mesh_studies():
            self._item(runs, f"Netzstudie {st[11:]}", "results", "mesh", ("meshstudy", st))
        self.tree.expandAll()
        for grp in groups:
            grp.setExpanded(False)
        self.tree.blockSignals(False)

    def _on_tree_timer(self) -> None:
        if QApplication.activePopupWidget() is not None:
            self._tree_timer.start()               # offenes Kontextmenü zeigt noch auf die jetzigen Einträge
            return
        self._refresh_tree_keep()
        self._update_callouts()

    def _refresh_tree_keep(self) -> None:
        """Baum neu aufbauen, angezeigte Eigenschaftenseite beibehalten."""
        if hasattr(self, "case_list") and self.project is not None:
            self.refresh_case_list()
        page = self.pages.currentIndex()
        self._refresh_tree()
        self.pages.setCurrentIndex(page)

    def select_page(self, key: str) -> None:
        self.pages.setCurrentIndex(self.page_index[key])
        if key == "fluids":
            self._limit_fluid_fields()
        elif key == "domain":
            self.update_domain()

    # Zeilen der Fluidtabelle je Art des Baumeintrags (Einlass, Auslass, Teilgebiet)
    FLUID_PARTS = {"inlet": (2, 4, 5, 6), "outlet": (3, 13), "regions": (0, 8, 9, 10, 11, 12, 14)}       # Art, Stoff: Gruppen darüber

    def _limit_fluid_fields(self, col: int | None = None, kind: str = "") -> None:
        """Seite „Fluide“ auf ein Fluid und die Angaben eines Eintrags begrenzen (ohne ``col``: alles)."""
        t = self.fluid_table
        rows = self.FLUID_PARTS.get(kind) if col is not None else None
        for c in range(t.columnCount()):
            t.setColumnHidden(c, col is not None and c != col)
        for r in range(t.rowCount()):
            t.setRowHidden(r, rows is not None and r not in rows)
        self.fluid_info.setVisible(kind not in ("inlet", "outlet") or col is None)
        self._subdomain_show(col if kind == "regions" else None)

    # ----------------------------------------- Eigenschaften öffnen, übernehmen, verwerfen
    def _has_properties(self, item) -> bool:
        """Einträge mit eigenen Eigenschaften. Ordner, Läufe, Studien und Vergleiche laden nur ihre Ansicht."""
        page, data = item.data(0, self.ROLE) or (None, None)
        if not page or item.data(0, self.ROLE + 1) in ("project", "inputs"):
            return False
        if page == "results":
            return isinstance(data, tuple) and data[0] == "view" and item.childCount() == 0
        return True

    def _open_item(self, item) -> None:
        """Mausklick im Analysebaum: Eigenschaften statt des Baums zeigen (✓ übernimmt, ✗ verwirft)."""
        from cfd_studio.postprocessing.features import PARAMETER_KINDS

        if not self._has_properties(item):
            return
        page, data = item.data(0, self.ROLE)
        if page == "lids":
            self.open_lids()
            return
        if isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "local":
            local_mesh_page.edit(self, int(data[1]))
            return
        feats = self.features() if page == "feature" else []
        stale = page == "feature" and (data[1] >= len(feats) or self.feature_editor.feature is not feats[data[1]]
                                       or feats[data[1]].kind in PARAMETER_KINDS)      # Werte des gezeigten Laufs
        if stale or self.pages.currentIndex() != self.page_index[page]:
            self._on_tree_item(item)               # schon gewählter Eintrag, aber andere Seite offen
        elif page == "fluids":
            self._limit_fluid_fields(data if isinstance(data, int) else None, item.data(0, self.ROLE + 1))
        elif page == "boundary":
            self._boundary_tree_item(data)
        elif page in DEVICE_PAGES:
            self._devices_item(data)
        title = item.text(0).split(":")[0] if page == "boundary" else item.text(0)
        self.open_page(title, item.icon(0))

    def open_page(self, title: str = "", symbol=None, restore=None) -> None:
        """Eigenschaften der gewählten Seite öffnen. ``restore``: was ✗ tun soll (sonst Stand von jetzt)."""
        key = next(k for k, i in self.page_index.items() if i == self.pages.currentIndex())
        self.sidebar.open_properties(title, symbol, restore or self._snapshot(key))

    def _snapshot(self, key: str):
        """Funktion, die den jetzigen Stand der Seite ``key`` wiederherstellt (für ✗)."""
        import copy

        if key == "feature":
            feat = self.feature_editor.feature
            old = copy.deepcopy(feat.to_dict()) if feat is not None else None

            def undo_feature() -> None:
                if feat is None or feat not in self.features() or feat.to_dict() == old:
                    return
                self._assign_feature(feat, old)

            return undo_feature
        lists = {n: copy.deepcopy(getattr(self, n))
                 for n in ("walls", "goals", "equations", "local_meshes", "openings")}
        row = self.wall_list.currentRow()
        # Randbedingungen stehen in der Fluidtabelle (klassisch) und in ``openings``: beides zurückstellen
        source = "fluids" if key == "boundary" else key
        devices = self._devices_snapshot(key)               # Angaben ohne Feld in Tabellen (devices_flow)
        state = (None if key in ("walls", "goals", "equation", *DEVICE_PAGES)
                 else WidgetState(self.pages.widget(self.page_index[source])))

        def undo() -> None:
            boundaries = key == "boundary" or self.openings != lists["openings"]
            self.openings = lists["openings"]
            if state is not None:
                self._devices_hold(True)
                state.restore()
                self._devices_hold(False)
            self._devices_restore(devices)
            if boundaries:
                for col in range(self.fluid_table.columnCount()):
                    self._fluid_row_state(col)
            if self.walls != lists["walls"]:
                self.walls = lists["walls"]
                self._refresh_wall_list(row)
            if self.goals != lists["goals"]:
                self.goals = lists["goals"]
                self._fill_goal_table()
            if self.equations != lists["equations"]:
                self.equations = lists["equations"]
                self._equations_changed()
            if self.local_meshes != lists["local_meshes"]:
                self.local_meshes = lists["local_meshes"]
                self._local_changed()
            self._refresh_tree_keep()
            if boundaries and self.view3d.mode == "geometry":
                self._show_geometry(keep=True)
            if key == "boundary":
                self._boundary_reload()

        return undo

    def _assign_feature(self, feat, values: dict) -> None:
        import copy

        feat.name, feat.visible = values["name"], values["visible"]
        feat.params = copy.deepcopy(values["params"])
        self._save_features()
        self._refresh_tree_keep()
        self.feature_editor.set_feature(feat)
        self._show_user_features()

    def open_input(self, page: str, symbol: str) -> bool:
        """Ersten Baumeintrag dieser Seite mit diesem Symbol wählen und seine Eigenschaften öffnen."""
        it = QTreeWidgetItemIterator(self.tree)
        while it.value():
            item = it.value()
            if (item.data(0, self.ROLE) or (None,))[0] == page and item.data(0, self.ROLE + 1) == symbol:
                self.tree.setCurrentItem(item)
                self._open_item(item)
                return True
            it += 1
        title = {"solver": "Rechensteuerung", "geometry": "Geometrie", "walls": "Wand"}.get(page)
        if title is None or self.geo is None:
            return False
        self.select_page(page)                               # wie in Flow nicht im Baum: Seite direkt öffnen
        self.open_page(title, self._icon(symbol))
        return True

    def boundary_choices(self) -> list[tuple]:
        """Randbedingungen zum Einfügen wie in Flow: (Text, Symbol, Funktion)."""
        return [("Strömungsöffnung …", "inlet", lambda: self.insert_boundary(FLOW)),
                ("Drucköffnung …", "outlet", lambda: self.insert_boundary(PRESSURE)),
                ("Wandbedingung …", "wall", self.insert_wall)]

    def insert_wall(self) -> None:
        """Randbedingung „Wand“ einfügen und gleich bearbeiten; ✗ nimmt sie wieder heraus."""
        undo = self._snapshot("walls")
        wall = self.add_wall()
        self.open_page(wall.name, self._icon("wall"), undo)

    def insert_goal(self) -> None:
        """Zielgröße einfügen und gleich bearbeiten; ✗ nimmt sie wieder heraus."""
        undo = self._snapshot("goals")
        if self.add_goal() is not None:
            self.open_page("Zielgrößen", self._icon("values"), undo)

    @staticmethod
    def _icon(name: str):
        from cfd_studio.ui.icons import icon

        return icon(name)

    def _on_tree_item(self, item, _prev=None) -> None:
        if item is None:
            return
        page, data = item.data(0, self.ROLE) or (None, None)
        if page:
            self.select_page(page)
        if isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "body":
            self._select_body(data[1], 0)
            self._mark_selection(("body", data[1]))
        elif isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "contact":
            self._select_contact(list(data[1]))
            self._mark_selection(("contact", tuple(sorted(data[1]))))
        elif isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "feature":
            self.edit_feature(int(data[1]))
        elif isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "local":
            if 0 <= data[1] < self.local_list.count():
                self.local_list.setCurrentRow(data[1])
        elif isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "equation":
            self.edit_equation(int(data[1]))
        elif isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "bodies":
            self._mark_selection(("bodies", tuple(data[1])))
        elif page == "fluids" and isinstance(data, int):
            self._limit_fluid_fields(data, item.data(0, self.ROLE + 1))
            self.fluid_table.selectColumn(data)
        elif page == "boundary":
            self._boundary_tree_item(data)
        elif page in DEVICE_PAGES:
            self._devices_item(data)
        elif (page in ("mesh", "solver", "goals") and getattr(self, "_selection", None)
              and self._selection[0] in ("patch", "patches") and self.view3d.mode == "geometry"):
            self._mark_selection(None)             # Randbedingung ist nicht mehr gewählt: Fahne wieder normal
        if page == "walls" and isinstance(data, (list, tuple)) and len(data) == 2:
            self.wall_list.setCurrentRow(int(data[1]))
            self._mark_wall(int(data[1]))
        if page == "results" and isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "view":
            i = self.view_combo.findData(data[1])
            if i >= 0:
                self.view_combo.setCurrentIndex(i)
            if self.current_run is None and self.project is not None and self.project.runs_of():
                self.show_run(self.project.runs_of()[-1])
        elif page == "results" and isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "mesh":
            if self._mesh_ready():
                self.show_mesh()
            else:
                self.stage_changed.emit("Noch kein Netz vorhanden – Berechnung → Netz erzeugen")
        elif page == "results" and isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "tab":
            self._select_center_tab(data[1])
        elif page == "results" and isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "study":
            self.show_study(data[1])
        elif page == "results" and isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "casestudy":
            self.show_case_study(data[1])
        elif page == "results" and isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "meshstudy":
            self.show_mesh_study(data[1])
        elif page == "results" and isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "fem":
            self.show_fem(Path(data[1]))
        elif page == "results" and data == "__compare__":
            self.compare_runs()
        elif page == "results" and isinstance(data, str):
            self.show_run(data)

    def _on_tree_double(self, item, _col=0) -> None:
        page, data = item.data(0, self.ROLE) or (None, None)
        if isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "sim":
            QTimer.singleShot(0, lambda n=data[1]: self.switch_simulation(n))
        elif isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "simcompare":
            QTimer.singleShot(0, self.compare_simulations)
        elif isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "action":
            QTimer.singleShot(0, self._result_action(data[1])[1])
        elif page == "geometry" and self.geo is not None:
            self._show_geometry()
        elif page == "mesh" and self._mesh_ready():
            self.show_mesh()

    def _mesh_ready(self) -> bool:
        return (self.project is not None and self.geo is not None
                and (self.project.mesh_dir() / "cht_mesh.json").exists())

    def show_mesh(self, axis: str | None = None, position: float | None = None, quality: str | None = None) -> bool:
        """Schnitt durch das Netz aller Bereiche mit Zellkanten, Bereiche farbig (Fluide, Festkörper)."""
        from PySide6.QtGui import QGuiApplication

        from cfd_studio.postprocessing.visualization import load_mesh_regions, mesh_section

        if not self._mesh_ready():
            self.view3d.clear("Noch kein Netz – zuerst „Netz erzeugen“.")
            return False
        setup = self.current_setup()
        mdir = self.project.mesh_dir()
        key = (str(mdir), (mdir / "cht_mesh.json").stat().st_mtime)
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if getattr(self, "_mesh_grids_key", None) != key:
                self.stage_changed.emit("Netz wird geladen …")
                self._mesh_grids = load_mesh_regions(mdir, setup.region_names)
                self._mesh_surfaces = None
                self._mesh_grids_key = key
        finally:
            QGuiApplication.restoreOverrideCursor()
        grids = self._mesh_grids
        if not grids:
            self.view3d.clear("Netz konnte nicht gelesen werden.")
            return False
        custom = self.mesh_section_opt.isChecked()       # sonst einfach: Symmetrieebene bzw. Längsschnitt Mitte
        axis = axis or (self.mesh_view_axis.currentData() if custom else "long")
        frac = ((self.mesh_view_pos.value() if custom else 50.0) if position is None else position) / 100.0
        b = np.array([g.bounds for g in grids.values()])
        lo, hi = b[:, 0::2].min(axis=0), b[:, 1::2].max(axis=0)
        ext = hi - lo
        long_axis = int(np.argmax(ext))
        if axis == "cross":
            normal = long_axis
            pos = lo[normal] + frac * ext[normal]
        elif self.geo.symmetry:
            normal = "xyz".index(self.geo.symmetry[0])
            pos = -1e-4 * self.geo.symmetry[1] * float(ext.max()) if abs(frac - 0.5) < 1e-9 else lo[normal] + frac * ext[normal]
        else:
            normal = int(np.argmin(np.where(np.arange(3) == long_axis, np.inf, ext)))
            pos = lo[normal] + frac * ext[normal]
        quality = quality if quality is not None else (self.mesh_quality_view.currentData() or "")
        qtitle = ""
        worst = bool(quality) and quality.startswith("bad:")
        if worst:
            quality = quality[4:]
        if quality:
            from cfd_studio.core.cht_workflow import QUALITY_FIELDS
            from cfd_studio.postprocessing.visualization import attach_cell_field

            qgrids = attach_cell_field(grids, mdir, quality)
            if not qgrids:
                self.view3d.clear("Keine Qualitätsdaten – „Netzqualität prüfen“ ausführen (Netz ggf. neu erzeugen).")
                return False
            allv = np.concatenate([g.cell_data[quality] for g in qgrids.values()])
            qlo, qhi = float(allv.min()), float(allv.max())
            qtitle = f" – {QUALITY_FIELDS[quality]}, max. {qhi:.1f}"
            cut = mesh_section(qgrids, normal, float(pos))
            if worst:
                thr = float(np.percentile(allv, 99.0))
                cut = {}
                for name, g in qgrids.items():
                    sel = g.extract_cells(np.flatnonzero(g.cell_data[quality] >= thr))
                    if sel.n_cells:
                        cut[name] = sel
                qlo = thr
                qtitle = (f" – schlechteste 1 % der Zellen ({sum(m.n_cells for m in cut.values())}) nach "
                          f"{QUALITY_FIELDS[quality]}, ab {thr:.1f}, max. {qhi:.1f}")
                outlines = [g.outline() for g in qgrids.values()]
        else:
            cut = mesh_section(grids, normal, float(pos))
        fluids = {f.name for f in setup.fluids}
        fl_cols = ("#f2a65a", "#5aa0f2", "#6bc46b", "#d77fd0")
        so_cols = ("#c0c4cc", "#8a9099", "#a7a08f", "#9fb3c8")
        colors, fi, si = {}, 0, 0
        for name in grids:
            if name in fluids:
                colors[name] = fl_cols[fi % len(fl_cols)]
                fi += 1
            else:
                colors[name] = so_cols[si % len(so_cols)]
                si += 1
        n_cells = sum(g.n_cells for g in grids.values())
        context = {}
        if self.mesh_context_opt.isChecked():            # Bauteile hinter dem Schnitt (nur die Festkörper)
            from cfd_studio.postprocessing.visualization import mesh_context

            parts = [n for n in grids if n not in fluids] or list(grids)
            if getattr(self, "_mesh_surfaces", None) is None:
                self._mesh_surfaces = {}
            todo = [n for n in parts if n not in self._mesh_surfaces]
            if todo:
                QGuiApplication.setOverrideCursor(Qt.WaitCursor)
                try:
                    for n in todo:                            # nur die Bauteile; bleibt für weitere Schnitte erhalten
                        self._mesh_surfaces[n] = grids[n].extract_surface()
                finally:
                    QGuiApplication.restoreOverrideCursor()
            surfaces = {n: self._mesh_surfaces[n] for n in parts}
        else:
            surfaces = {}

        def scene(p):
            p.clear()
            p.set_background("white")
            if quality and worst:
                for o in outlines:
                    p.add_mesh(o, color="#808080", line_width=1)
                for i, (name, m) in enumerate(cut.items()):
                    p.add_mesh(m, scalars=quality, cmap="solidworks", clim=(qlo, qhi), show_edges=True,
                               edge_color="#202020", line_width=0.6, show_scalar_bar=(i == 0),
                               scalar_bar_args={"title": QUALITY_FIELDS[quality].split(" [")[0][:14], "vertical": True})
                p.view_isometric()
                p.reset_camera()
                return
            if quality:
                for i, (name, m) in enumerate(cut.items()):
                    p.add_mesh(m, scalars=quality, cmap="solidworks", clim=(qlo, qhi), show_edges=True,
                               edge_color="#404040", line_width=0.3, show_scalar_bar=(i == 0),
                               scalar_bar_args={"title": QUALITY_FIELDS[quality].split(" [")[0][:14], "vertical": True})
            else:
                for name, m in cut.items():
                    p.add_mesh(m, color=colors[name], show_edges=True, edge_color="#202020", line_width=0.5,
                               label=name)
                p.add_legend(bcolor="white", size=(0.16, 0.04 * max(len(cut), 1) + 0.02))
            look_along(p, normal)
            p.reset_camera()
            if surfaces:                      # Seite hinter dem Schnitt, von der Kamera aus gesehen
                near = 1.0 if p.camera_position[0][normal] >= float(pos) else -1.0
                for name, far in mesh_context(surfaces, normal, float(pos), near).items():
                    p.add_mesh(far, color=colors[name], opacity=0.3, show_edges=False, lighting=True)

        title = (f"Netz – {'Querschnitt' if axis == 'cross' else 'Längsschnitt'}, {n_cells / 1e6:.2f} Mio. Zellen "
                 + "(" + ", ".join(f"{k} {g.n_cells / 1e3:.0f} k" for k, g in grids.items()) + ")") + qtitle
        # eigene Blickrichtung senkrecht auf den Schnitt (keine gemerkte Kamera einer Ergebnisdarstellung)
        self.view3d._keep_camera = False
        self.view3d._user_camera = False
        self.view3d.features = None
        self.view3d.show_scene(scene, title)
        self.view3d.set_caption(title)
        self.center.setCurrentWidget(self.view3d)
        self.stage_changed.emit(title)
        return True

    # ------------------------------------------- Einträge umbenennen, duplizieren, löschen
    def _entry(self, item) -> tuple[str, int] | None:
        """(Art, Index) eines Eintrags, der dem Nutzer gehört: wall, goal, local, feature oder fluid; bei einer
        Öffnungsbedingung ("opening", (Fluid, Öffnung))."""
        page, data = item.data(0, self.ROLE) or (None, None) if item is not None else (None, None)
        if page == "fluids" and isinstance(data, int) and item.data(0, self.ROLE + 1) == "regions":
            return "fluid", data
        if isinstance(data, (list, tuple)) and len(data) == 3 and data[0] == "opening":
            return "opening", (data[1], data[2])
        if (device := self._devices_entry(data)) is not None:
            return device
        if not (isinstance(data, (list, tuple)) and len(data) == 2):
            return None
        known = {"wall": self.walls, "goal": self.goals, "equation": self.equations, "local": self.local_meshes,
                 "feature": self.features()}
        return (data[0], int(data[1])) if data[0] in known and int(data[1]) < len(known[data[0]]) else None

    def _entry_changed(self, kind: str, row: int = 0) -> None:
        """Listen und Baum nach dem Umbenennen, Duplizieren oder Löschen neu füllen."""
        if kind == "wall":
            self._refresh_wall_list(row)
        elif kind == "goal":
            self._fill_goal_table()
        elif kind == "equation":
            self._equations_changed()
        elif kind == "local":
            self._local_changed(row)
        elif kind == "feature":
            self._save_features()
        self._refresh_tree_keep()

    def rename_entry(self, item, new: str | None = None) -> bool:
        """Umbenennen (F2). ``new`` leer: Eingabefenster."""
        from PySide6.QtWidgets import QInputDialog

        page, data = item.data(0, self.ROLE) or (None, None) if item is not None else (None, None)
        if isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "sim":
            return self.rename_simulation(data[1], new) is not None
        entry = self._entry(item)
        if entry is None or entry[0] == "opening":          # Namen folgen aus Art und Reihenfolge
            return False
        kind, i = entry
        if kind in DEVICE_PAGES:
            return self._devices_rename(kind, i, new)
        lists = {"wall": self.walls, "goal": self.goals, "equation": self.equations, "local": self.local_meshes,
                 "feature": self.features()}
        old = self.fluid_table.item(0, i).text() if kind == "fluid" else lists[kind][i].name
        if new is None:
            new, ok = QInputDialog.getText(self, "Umbenennen", "Neuer Name:", text=old)
            if not ok:
                return False
        new = new.strip()
        if not new or new == old:
            return False
        if kind == "fluid":
            self.fluid_table.item(0, i).setText(new)
        else:
            if kind in ("goal", "equation"):
                new = unique_name(new, [x for x in self.goals + self.equations if x is not lists[kind][i]])
            lists[kind][i].name = new
            if kind in ("goal", "equation"):
                eg.rename(self.equations, old, new)
        self._entry_changed(kind, i)
        if kind == "feature" and self.feature_editor.feature is lists[kind][i]:
            self.feature_editor.set_feature(lists[kind][i])
        return True

    def duplicate_entry(self, item) -> None:
        """Kopie einfügen und gleich bearbeiten; ✗ nimmt sie wieder heraus."""
        import copy

        entry = self._entry(item)
        if entry is None or entry[0] == "fluid":
            return
        kind, i = entry
        if kind == "opening":
            self.duplicate_boundary(*i)
            return
        if kind in DEVICE_PAGES:
            if kind == "fan":
                self._devices_duplicate(i)
            return
        if kind == "local":
            local_mesh_page.duplicate(self, i)
            return
        symbol = item.icon(0)                      # der Eintrag selbst wird beim Neuaufbau des Baums gelöscht
        if kind == "feature":
            self.insert_feature(self.features()[i].kind, copy_of=i)
            return
        page = {"wall": "boundary", "goal": "goals", "equation": "equation", "local": "mesh"}[kind]
        self.select_page(page)
        undo = self._snapshot(page)
        source = {"wall": self.walls, "goal": self.goals, "equation": self.equations,
                  "local": self.local_meshes}[kind]
        new = copy.deepcopy(source[i])
        names = {x.name for x in source}
        n = 2
        while f"{source[i].name} ({n})" in names:
            n += 1
        new.name = f"{source[i].name} ({n})"
        if kind == "wall":
            new.targets = []                       # jede Fläche hat nur eine Bedingung: Flächen neu wählen
        source.append(new)
        if kind == "equation":
            self.edit_equation(len(source) - 1)
        self._entry_changed(kind, len(source) - 1)
        if kind == "wall":
            self._wall_show_entry(len(source) - 1)
        self.open_page(new.name, symbol, undo)

    def delete_entry(self, item) -> None:
        """Löschen (Entf)."""
        _page, data = item.data(0, self.ROLE) or (None, None) if item is not None else (None, None)
        if isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "sim":
            self.delete_simulation(data[1])
            return
        entry = self._entry(item)
        if entry is None or entry[0] == "fluid":
            return
        kind, i = entry
        if kind == "feature":
            self.delete_feature(self.features()[i])
            return
        if kind == "opening":
            self.delete_boundary(*i)
            return
        if kind in DEVICE_PAGES:
            self._devices_delete(kind, i)
            return
        del {"wall": self.walls, "goal": self.goals, "equation": self.equations, "local": self.local_meshes}[kind][i]
        self.sidebar.show_tree()
        self._entry_changed(kind, max(0, i - 1))

    def _edit_entry(self, item) -> None:
        entry = self._entry(item)
        if entry is not None and entry[0] == "local":
            self.local_list.setCurrentRow(entry[1])
            self.edit_local_mesh()
        else:
            self.tree.setCurrentItem(item)
            self._open_item(item)

    def _entry_actions(self, menu, item) -> None:
        """Oberer Teil des Kontextmenüs, für alle Einträge gleich."""
        entry = self._entry(item)
        if self._has_properties(item):
            menu.addAction("Definition bearbeiten …", lambda: self._edit_entry(item))
        if entry is not None:
            if entry[0] not in ("opening", "porous", "fixedT"):
                menu.addAction("Umbenennen …", lambda: self.rename_entry(item)).setShortcut("F2")
            if entry[0] == "feature":
                visible = item.checkState(0) == Qt.Checked
                menu.addAction("Ausblenden" if visible else "Einblenden",
                               lambda: item.setCheckState(0, Qt.Unchecked if visible else Qt.Checked))
            if entry[0] != "fluid":
                if entry[0] not in ("porous", "fixedT"):
                    menu.addAction("Duplizieren", lambda: self.duplicate_entry(item))
                menu.addAction("Löschen", lambda: self.delete_entry(item)).setShortcut("Del")
        if menu.actions():
            menu.addSeparator()

    def _boundary_menu(self, menu) -> None:
        sub = menu.addMenu("Randbedingung einfügen")
        sub.setEnabled(self.geo is not None)
        for text, symbol, fn in self.boundary_choices() if self.geo is not None else []:
            sub.addAction(self._icon(symbol), text, fn)

    def _tree_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is not None and self.project is not None:
            self.build_tree_menu(item).exec(self.tree.viewport().mapToGlobal(pos))

    def build_tree_menu(self, item) -> QMenu:
        """Kontextmenü eines Baumeintrags."""
        page, data = item.data(0, self.ROLE) or (None, None)
        menu = QMenu(self)
        if isinstance(data, (list, tuple)) and len(data) == 2 and data[0] in ("sim", "simfolder", "simcompare"):
            free = not self._busy()
            if data[0] == "sim":
                menu.addAction("Aktivieren", lambda: self.switch_simulation(data[1])).setEnabled(
                    free and data[1] != self.project.active_sim)
                menu.addAction("Umbenennen …", lambda: self.rename_simulation(data[1])).setEnabled(free)
                menu.addAction("Löschen …", lambda: self.delete_simulation(data[1])).setEnabled(
                    free and len(self.project.sim_names()) > 1)
                menu.addSeparator()
            menu.addAction("Neue Simulation (Kopie der aktiven) …", lambda: self.add_simulation(True)).setEnabled(
                free and self.geo is not None)
            menu.addAction("Neue leere Simulation …", lambda: self.add_simulation(False)).setEnabled(
                free and self.geo is not None)
            menu.addAction("Simulationen vergleichen …", self.compare_simulations).setEnabled(
                len(self.project.sim_names()) > 1)
            return menu
        if item is self.tree.topLevelItem(0):
            fill_project_menu(menu, self.project_action.emit, self.project_state)
            menu.addSeparator()
        if item.data(0, self.ROLE + 1) in ("project", "inputs") and self.geo is not None:
            # Was Flow nicht im Baum führt: hier und über „Baumstruktur anpassen“ erreichbar
            menu.addAction("Rechensteuerung und Physik …", lambda: self.open_input("solver", "solver"))
            menu.addAction("Geometrie und Bereiche …", lambda: self.open_input("geometry", "geometry"))
        else:
            self._entry_actions(menu, item)
        if self.geo is not None and item.data(0, self.ROLE + 1) in ("inputs", "porous", "fan", "heat"):
            self._devices_menu(menu)
        if page == "geometry":
            menu.addAction("Baugruppe importieren …", lambda: (self.import_handler or self.import_assembly)()
                           ).setEnabled(not self._busy())
            has_step = not self._busy() and self.project is not None and bool(self.project.step_file)
            menu.addAction("Geometrie prüfen (neu zerlegen)", self.start_analysis).setEnabled(has_step)
            menu.addAction("Deckel erstellen …", lambda: self.open_lids()).setEnabled(has_step)
            menu.addAction("Leckage suchen …", lambda: self.open_leak()).setEnabled(has_step)
            menu.addAction("Bereiche anzeigen", self._show_geometry).setEnabled(self.geo is not None)
            menu.addAction("Bauteile ausschließen oder zurückholen …", lambda: self.exclude_from_simulation()).setEnabled(
                bool(self._part_names()) and not self._busy())
            menu.addSeparator()
            menu.addAction("Vorlage anwenden …", lambda: self.apply_template()).setEnabled(
                self.geo is not None and not self._busy())
            menu.addAction("Als Vorlage speichern …", lambda: self.save_as_template()).setEnabled(self.geo is not None)
        elif page == "fluids":
            if item.data(0, self.ROLE + 1) != "regions":
                self._boundary_menu(menu)
            menu.addAction("Vorlage anwenden …", lambda: self.apply_template()).setEnabled(
                self.geo is not None and not self._busy())
            menu.addAction("Als Vorlage speichern …", lambda: self.save_as_template()).setEnabled(self.geo is not None)
        elif page == "mesh":
            menu.addAction("Netz erzeugen", self.start_mesh).setEnabled(self.can_mesh())
            menu.addAction("Netzstudie (3 Netze) …", lambda: self.start_mesh_study()).setEnabled(self.can_mesh())
            menu.addAction("Netz anzeigen", lambda: self.show_mesh()).setEnabled(self._mesh_ready())
            menu.addAction("Lokales Netz einfügen …", lambda: self.add_local_mesh()).setEnabled(self.geo is not None)
        elif page == "solver":
            menu.addAction("Berechnung starten …", self.run_requested.emit).setEnabled(self.can_run())
            menu.addAction("Berechnungsoptionen …", lambda: self.open_calculation_options()).setEnabled(
                self.can_run())
            menu.addAction("Abgebrochene OpenFOAM-Rechnung fortsetzen …", lambda: self.resume_openfoam()).setEnabled(
                not self._busy() and bool(self.resumable_openfoam_runs(limit=1)))
        elif page == "domain":
            on = bool(getattr(self.settings, "domain_box", True))
            menu.addAction("Quader ausblenden" if on else "Quader einblenden",
                           lambda: self.domain_box_changed.emit(not on))
        elif page in ("goals", "equation"):
            fill_goal_menu(self, menu, not isinstance(data, (list, tuple)))
        elif page in ("walls", "boundary"):
            self._boundary_menu(menu)
            if isinstance(data, (list, tuple)) and len(data) == 2:
                menu.addAction("Flächen in 3D zeigen", lambda: (self.wall_list.setCurrentRow(int(data[1])),
                                                                 self._show_wall_targets()))
        elif page == "results":
            menu.addAction("Berechnung starten …", self.run_requested.emit).setEnabled(self.can_run())
            menu.addAction("Parameterstudie …", lambda: self.start_study()).setEnabled(self.can_run())
            menu.addAction("Fallstudie (mehrere Parameter, Optimierung) …",
                           lambda: self.start_case_study()).setEnabled(self.can_run())
            menu.addAction("Netzstudie (3 Netze) …", lambda: self.start_mesh_study()).setEnabled(self.can_mesh())
            if data == ("mesh", None):
                menu.addAction("Netz anzeigen", lambda: self.show_mesh()).setEnabled(self._mesh_ready())
            if isinstance(data, str) and data != "__compare__":
                menu.addAction("Anzeigen", lambda: self.show_run(data))
                menu.addAction("Tabelle exportieren (CSV) …", lambda: (self.show_run(data), self.export_results()))
                menu.addAction("Berechnung fortsetzen …", lambda: self.continue_run(name=data)).setEnabled(
                    not self._busy())
                menu.addAction("Lastprofil (Anfahren/Last/Abfahren) …", lambda: self.start_load_profile(name=data)).setEnabled(
                    not self._busy())
                menu.addAction("Störfall: Pumpe/Gebläse aus …", lambda: self.start_transient(name=data)).setEnabled(
                    not self._busy())
                menu.addAction("Referenzwerte (SolidWorks, Messung) …", lambda: (self.show_run(data),
                                                                                  self.edit_references()))
                menu.addSeparator()
                menu.addAction("Festigkeit rechnen (FEM) …", lambda: self.start_fem(data)).setEnabled(
                    not self._busy())
            if isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "fem":
                menu.addAction("Festigkeit anzeigen", lambda: self.show_fem(Path(data[1])))
                menu.addAction("Einstellungen ändern und neu rechnen …",
                               lambda: self.start_fem(previous=Path(data[1]))).setEnabled(not self._busy())
                menu.addAction("Bilder-Ordner öffnen", lambda: (self.show_fem(Path(data[1])), self.open_fem_folder()))
            if len(self.project.runs_of()) >= 2:
                menu.addAction("Läufe vergleichen", self.compare_runs)
            menu.addAction("Varianten vergleichen (andere Projekte) …",
                           lambda: self.compare_variants()).setEnabled(bool(self.project.runs_of()))
        if isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "body":
            menu.addSeparator()
            act = menu.addAction("Bauteil transparent", lambda: self.toggle_body_transparent(data[1]))
            act.setCheckable(True)
            act.setChecked(data[1] in self.transparent_bodies)
            menu.addAction("Lokales Netz für dieses Bauteil …", lambda: self.add_local_mesh([data[1]]))
        if page in ("geometry", "solids") and self.geo is not None and not (
                isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "body"):
            menu.addSeparator()
            menu.addAction("Alle Bauteile transparent", lambda: self.set_all_transparent(True))
            menu.addAction("Alle Bauteile undurchsichtig", lambda: self.set_all_transparent(False))
        kind = item.data(0, self.ROLE + 1)
        from cfd_studio.postprocessing.features import KINDS

        if isinstance(data, (list, tuple)) and len(data) == 2 and data[0] == "action":
            text, slot = self._result_action(data[1])
            menu.addAction(text, slot).setEnabled(self.current_run is not None and not self._busy())
        if page in ("results", "feature") and kind in KINDS:
            menu.addSeparator()
            menu.addAction(f"{KINDS[kind]} einfügen …", lambda: self.insert_feature(kind)).setEnabled(
                bool(self.project and self.project.runs_of()))
        menu.addSeparator()
        menu.addAction("Hilfe zu dieser Seite (F1)", lambda: self._help(page))
        return menu

    def _result_action(self, key: str) -> tuple:
        """(Text, Funktion) der Einträge „Bericht“, „Partikelstudie“, „Animationen“ und „Export“."""
        return {"report": ("Bericht erstellen …", self.report_requested.emit),
                "particles": ("Partikelstudie …", lambda: self.open_particle_study()),
                "excel": ("Als Excel speichern …", lambda: self.export_excel()),
                "csv": ("Als CSV speichern …", lambda: self.export_results()),
                "image": ("Bild speichern …", lambda: self.view3d.save_image()),
                "paraview": ("Für ParaView bereitstellen …", lambda: self.export_paraview()),
                "cut": ("Animation als GIF erstellen …", lambda: self.animate_cut()),
                "orbit": ("Animation als MP4 oder GIF erstellen …", lambda: self.animate_orbit())}[key]

    def toggle_body_transparent(self, key: str) -> None:
        """Ein Bauteil durchsichtig/undurchsichtig zeigen (zum Hineinschauen und Auswählen innerer Flächen)."""
        self.transparent_bodies ^= {key}
        self._redraw_geometry()

    def set_all_transparent(self, on: bool) -> None:
        self.transparent_bodies = {b.key for b in self.geo.bodies} if on and self.geo is not None else set()
        self._redraw_geometry()

    def _redraw_geometry(self) -> None:
        if self.geo is not None and self.view3d.mode == "geometry":
            self._show_geometry(keep=True)

    def _page_help(self, key: str) -> None:
        """„?“ in der Überschrift einer Funktionsseite: Anleitung dazu öffnen. Ist im Baum ein Eintrag
        dieser Seite gewählt, kommt es genau zu dessen Thema, sonst zum Thema der Seite."""
        from cfd_studio.ui.help_window import context_topic, show_help

        topic = context_topic(key, True)
        item = self.tree.currentItem()
        if item is not None:
            page, data = item.data(0, self.ROLE) or (None, None)
            if page == key:
                topic = help_topic_for(item.text(0), page, data)
        show_help(topic, self.window())

    def _hh(self, text: str, key: str) -> QWidget:
        """Seitenüberschrift mit ?-Knopf."""
        return help_heading(text, lambda: self._page_help(key))

    def _help(self, page: str | None) -> None:
        from cfd_studio.ui.help_window import context_topic, show_help

        show_help(context_topic(page, True), self.window())

    # Darstellungen für den KI-Assistenten (Werkzeug „darstellung“)
    ASSISTANT_VIEWS = {"laengsschnitt": "cut", "strombahnen": "streamlines", "festkoerper": "solid_surface",
                       "wandwaermestrom": "wall_flux", "taupunkt": "dew", "yplus": "yplus"}
    ASSISTANT_FIELDS = {"temperatur": "T", "geschwindigkeit": "U_mag", "druck": "p_pa"}
    # Diagramme und Tabellen (Reiter unter der Grafik): Wert = (Reitertext, Figur-Attribut oder None)
    ASSISTANT_TABS = {"temperaturverlauf": ("Temperaturverlauf", "profile_figure"),
                      "zielgroessen": ("Zielgrößen", "goal_figure"), "konvergenz": ("Konvergenz", "conv_figure"),
                      "maximaltemperaturen": ("Maximaltemperaturen", None), "ergebnistabelle": ("Ergebnisse", None),
                      "flaechen": ("Flächen", None)}
    ASSISTANT_ALL = (("laengsschnitt", "temperatur"), ("laengsschnitt", "geschwindigkeit"),
                     ("laengsschnitt", "druck"), ("strombahnen", "temperatur"), ("festkoerper", None),
                     ("wandwaermestrom", None))

    def assistant_view(self, ansicht: str, groesse: str | None = None, lage: float | None = None,
                       bild: bool = False, lauf: str | None = None) -> str:
        """Darstellung einstellen wie über die Auswahlfelder unter „Ergebnis“; optional als Berichtsbild festhalten.
        ``ansicht="alle"``: mehrere Darstellungen nacheinander, jede mit Bild. Rückgabe: Text fürs Modell;
        ``ValueError`` mit Begründung, wenn es nicht geht."""
        from PySide6.QtWidgets import QApplication

        if self.project is None:
            raise ValueError("Kein Projekt in der Oberfläche geladen.")
        if ansicht in ("netz", "netzqualitaet"):
            if ansicht == "netzqualitaet":
                self.mesh_quality_view.blockSignals(True)
                self.mesh_quality_view.setCurrentIndex(max(1, self.mesh_quality_view.currentIndex()))
                self.mesh_quality_view.blockSignals(False)
            else:
                self.mesh_quality_view.blockSignals(True)
                self.mesh_quality_view.setCurrentIndex(0)
                self.mesh_quality_view.blockSignals(False)
            if not self.show_mesh():
                raise ValueError("Noch kein Netz – zuerst netz aufrufen.")
            if ansicht == "netzqualitaet":
                return "Netzqualität (Zellen nach Nichtorthogonalität eingefärbt) wird angezeigt."
            return "Netz (Schnitt durch alle Bereiche) wird angezeigt."
        if ansicht == "geometrie":
            self.select_page("geometry")
            self._show_geometry()
            return "Geometrie (Bauteile, Strömungsräume, Öffnungen) wird angezeigt."
        runs = list(self.project.runs_of())
        if lauf:
            if lauf not in runs:
                raise ValueError(f"Lauf „{lauf}“ gibt es nicht. Läufe: {', '.join(runs) or 'keine'}")
            if self.current_run != lauf:
                self.show_run(lauf)
        elif self.current_run is None:
            if not runs:
                raise ValueError("Es gibt noch keinen Lauf – zuerst rechnen aufrufen.")
            self.show_run(runs[-1])
        if ansicht == "vergleich":
            if len(runs) < 2:
                raise ValueError("Für einen Vergleich braucht es mindestens zwei Läufe.")
            self.compare_runs()
            return f"Vergleichstabelle aller {len(runs)} Läufe wird angezeigt (Reiter „Vergleich“)."
        if ansicht in self.ASSISTANT_TABS:
            return self._assistant_tab(ansicht, bild)
        if lage is not None:
            self.cut_pos.setValue(float(lage))
        todo = list(self.ASSISTANT_ALL) if ansicht == "alle" else [(ansicht, groesse)]
        done = []
        for view, field in todo:
            self.view_combo.blockSignals(True)
            self.view_combo.setCurrentIndex(max(0, self.view_combo.findData(self.ASSISTANT_VIEWS[view])))
            self.view_combo.blockSignals(False)
            if field:
                self.field_combo.blockSignals(True)
                self.field_combo.setCurrentIndex(max(0, self.field_combo.findData(self.ASSISTANT_FIELDS[field])))
                self.field_combo.blockSignals(False)
            self._on_result_view()                                     # Felder freischalten und zeichnen
            QApplication.processEvents()
            label = self.view_combo.currentText().split(" (")[0]
            if view in ("laengsschnitt", "strombahnen"):
                label += f" – {self.field_combo.currentText()}"
            if bild or ansicht == "alle":
                if self.snapshot(f"{self.current_run}: {label}") is None:
                    label += " (Bild nicht gespeichert)"
                else:
                    label += " (Bild festgehalten)"
            done.append(label)
        self.select_page("results")
        self.center.setCurrentWidget(self.results)
        return "Dargestellt: " + "; ".join(done) + "."

    def _assistant_tab(self, ansicht: str, bild: bool) -> str:
        """Diagramm/Tabelle unter der Grafik zeigen; Diagramme auf Wunsch als Berichtsbild festhalten."""
        from PySide6.QtWidgets import QApplication

        tab, fig_attr = self.ASSISTANT_TABS[ansicht]
        self.center.set_bar_visible(True)
        before = self.center.currentIndex()
        self._select_center_tab(tab)                 # füllt den Reiter (wie beim Anklicken)
        if self.center.tabText(self.center.currentIndex()) != tab:
            raise ValueError(f"Reiter „{tab}“ gibt es in dieser Ansicht nicht.")
        if self.center.currentIndex() == before:     # war schon offen: kein Wechselsignal → neu füllen
            self._on_center_tab(before)
        QApplication.processEvents()
        text = f"Reiter „{tab}“ ({self.current_run}) wird angezeigt."
        fig = getattr(self, fig_attr, None) if fig_attr else None
        if bild:
            if fig is None:
                return text + " Ein Bild gibt es nur für Diagramme (Temperaturverlauf, Zielgrößen, Konvergenz)."
            if not fig.axes or all(not ax.lines and not ax.collections for ax in fig.axes):
                return text + " Das Diagramm ist leer – kein Bild festgehalten."
            from cfd_studio.postprocessing import report_images as ri

            run_dir = self.project.runs_dir() / self.current_run
            path = ri.new_image_path(run_dir)
            fig.savefig(path, dpi=150, bbox_inches="tight")
            ri.add_image(run_dir, path, f"{self.current_run}: {tab}")
            text += " Diagramm als Bild für den Bericht festgehalten."
        return text

    def _on_scale_edited(self) -> None:
        """Min/Max eingegeben → Farbskala in der Grafik fest auf diesen Bereich setzen."""
        lo, hi = self.scale_min.value(), self.scale_max.value()
        ov = self.view3d.colorbar
        if ov.isHidden() or (lo, hi) == ov.shown_range():
            return
        if hi > lo:
            ov.set_range(lo, hi)
        else:
            self._sync_scale()              # unsinniger Bereich: Eingabe zurücksetzen

    def _sync_scale(self) -> None:
        """Min/Max-Felder an die gezeigte Farbskala angleichen (Wechsel der Größe, Rechtsklick auf die Skala)."""
        if not hasattr(self, "scale_min"):
            return
        ov = self.view3d.colorbar
        shown = not ov.isHidden()
        for w in (self.scale_min, self.scale_max):
            w.setEnabled(shown)
        self.scale_auto.setEnabled(shown and ov.range_override is not None)
        if not shown:
            self.scale_label.setText("Farbskala")
            return
        title = ov.title_override or ov.title or ""
        m = re.search(r"\[([^\]]*)\]\s*$", title)
        unit = f" {m.group(1)}" if m and m.group(1) not in ("-", "") else ""
        name = title[:m.start()].strip() if m else title
        self.scale_label.setText(f"Farbskala {name}".strip())
        lo, hi = ov.shown_range()
        span = abs(hi - lo) or abs(hi) or 1.0
        dec = int(min(4, max(0, 3 - np.floor(np.log10(span)))))      # 2 bis 4 gültige Stellen über die Spanne
        for w, v in ((self.scale_min, lo), (self.scale_max, hi)):
            w.blockSignals(True)
            w.setDecimals(dec)
            w.setSuffix(unit)
            w.setSingleStep(10.0 ** (-dec) * 10 if dec else max(1.0, round(span / 20)))
            w.setValue(v)
            w.blockSignals(False)

    def _own_features_shown(self) -> bool:
        """Die Grafik zeigt die eigenen Darstellungen des Projekts (nicht die Schnellansicht)."""
        mine = self.features()
        return bool(self.view3d.features) and all(any(f is m for m in mine) for f in self.view3d.features)

    def _field_choices(self) -> list:
        """Größen für den Titel der Farbskala; Schnellansichten mit fester Größe bieten keine an."""
        if self._own_features_shown():
            return self.view3d._available_fields()
        if self.view_combo.currentData() not in ("cut", "streamlines"):
            return []
        return [("", [(self.field_combo.itemData(i), self.field_combo.itemText(i))
                      for i in range(self.field_combo.count())])]

    def _on_field_chosen(self, key: str, old: str = "") -> None:
        """Größe an der Farbskala gewählt: gilt für alle sichtbaren Darstellungen mit der bisherigen Größe."""
        from cfd_studio.postprocessing.features import change_shown_field

        if not self._own_features_shown():
            self.field_combo.setCurrentIndex(self.field_combo.findData(key))
            return
        change_shown_field(self.features(), old or self.view3d.current_field(), key)
        if self.feature_editor.feature in self.features():
            self.feature_editor.set_feature(self.feature_editor.feature)
        self._save_features()
        self._show_user_features()

    def _choose_bar_field(self, key: str) -> None:
        i = self.field_combo.findData(key)
        if i < 0:
            return
        if i == self.field_combo.currentIndex():
            self._on_result_field()
        else:
            self.field_combo.setCurrentIndex(i)

    def _sync_field_bar(self) -> None:
        """Leiste über der Grafik: nur bei den Schnellansichten eines Ergebnisses."""
        data = self.view3d.data
        shown = (data is not None and self.view3d.mode == "result" and not self._own_features_shown()
                 and self.view_combo.currentData() in ("cut", "streamlines"))
        if not shown:
            self.field_bar.hide()
            return
        live = self._live is not None and self.worker is not None
        state = f"Live – Iteration {self._live_last_it:g}" if live and getattr(self, "_live_last_it", None) else ""
        self.field_bar.sync(set(data.fields), self.field_combo.currentData(), state)

    def _on_result_field(self) -> None:
        if self._live is not None and self.live_check.isChecked() and self.worker is not None:
            cached = getattr(self, "_live_data", None)
            if cached:                                 # sofort aus dem letzten Stand zeichnen
                data, st = cached
                self._show_live(data, st, self.field_combo.currentData() or "T")
                return
            self._live_sig = None
            self._live_tick()
            return
        if self.current_run:
            self._show_run_view()

    # ------------------------------------------------- Zwischenstände während der Rechnung
    def _on_live_toggled(self, on: bool) -> None:
        if not on:
            self._live_timer.stop()
            self._live_goals = None
        elif self._live is not None and self.worker is not None:
            self._live_sig = None
            self._live_timer.start()
            self._live_tick()

    def _monitor_tick(self) -> None:
        """Rechenmonitor nachführen; mit Zwischenständen übernimmt das schon ``_live_tick``."""
        if self._live is not None and self.worker is not None and not self._live_timer.isActive():
            self._read_monitor(self._live)

    def _read_monitor(self, live: dict, final: bool = False) -> tuple[list, dict]:
        """Ziele und Residuen des laufenden Laufs lesen und melden. ``final``: Der Lauf ist zu Ende, dann gelten
        die gespeicherten Zielwerte (die Zwischenwerte rechnen noch mit der geschätzten Anfangsdichte)."""
        from cfd_studio.postprocessing import live as lv

        setup = live["setup"]
        try:
            goals = lv.live_goals(live["run_dir"], setup, openfoam=live["openfoam"])
        except Exception:  # noqa: BLE001 – Datei wird gerade geschrieben: beim nächsten Mal
            goals = []
        if final:
            from cfd_studio.core.cht_workflow import read_cht

            saved = read_cht(live["run_dir"])
            if saved and saved.get("goals"):
                goals = eg.with_equations(saved["goals"], getattr(setup, "equation_goals", None) or [])
        try:                                       # Residuen und Δp_t bis jetzt (Reiter „Konvergenz“)
            hist = lv.live_convergence(live["run_dir"], [f.name for f in setup.fluids], goals)
        except Exception:  # noqa: BLE001 – Log wird gerade geschrieben
            hist = {}
        self.run_data.emit(goals, hist)
        return goals, hist

    def _live_tick(self) -> None:
        """Neuesten gespeicherten Stand des laufenden Laufs zeigen. Zielgrößen werden direkt gelesen (klein),
        die 3D-Felder im Hintergrund, damit große Netze die Oberfläche nicht anhalten."""
        from cfd_studio.postprocessing import live as lv

        live = self._live
        if live is None or self.worker is None:
            return
        setup = live["setup"]
        goals, hist = self._read_monitor(live)
        if goals:
            self._live_goals = goals
            self.show_goals()
        t0 = getattr(self, "_live_t0", None)
        self.live_monitor.setText(lv.monitor_text(goals, None, time.monotonic() - t0 if t0 else None)
                                  or "Rechnung läuft – noch kein Zwischenstand gespeichert.")
        self.live_monitor.setVisible(True)
        if self.conv_figure is not None and hist:
            from cfd_studio.postprocessing import cht_results

            cht_results.plot_convergence(hist, self.conv_figure)
            self.conv_canvas.draw_idle()
        if self._live_future is not None and not self._live_future.done():
            return
        if live["openfoam"]:            # Mehrbereichsfall: neuester gespeicherter Zeitschritt aller Bereiche
            self._live_tick_openfoam(live)
            return
        st = lv.live_state(live["run_dir"], [f.name for f in setup.fluids], [s.name for s in setup.solids])
        if not st.fluid_dirs or st.signature == self._live_sig:
            return
        self._live_sig = st.signature
        field = self.field_combo.currentData() or "T"
        if field == "T" and not st.has_temperature:
            field = "U_mag"                            # Temperatur gibt es erst mit der Energierechnung
        dirs = st.fluid_dirs + (st.solid_dirs if st.has_temperature else [])
        rhos = ([lv.start_density(setup, next(f for f in setup.fluids if f.name == n)) for n in st.fluid_names]
                + [None] * (len(dirs) - len(st.fluid_dirs)))
        if self._live_pool is None:
            from concurrent.futures import ThreadPoolExecutor

            self._live_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="live")
        self._live_future = self._live_pool.submit(_load_live, dirs, rhos)
        self._live_pending = (st, field)
        QTimer.singleShot(200, self._live_poll)

    def _live_tick_openfoam(self, live: dict) -> None:
        from types import SimpleNamespace

        from cfd_studio.postprocessing import live as lv

        setup, run_dir = live["setup"], Path(live["run_dir"])
        latest = lv._latest(run_dir, time.time())
        if latest is None:
            if not self._live_sig:
                self.view3d.set_caption("OpenFOAM rechnet – der erste Zwischenstand erscheint nach dem ersten "
                                        f"Speichern (höchstens alle {setup.save_interval or SAVE_EVERY} Iterationen)")
            return
        sig = (latest.parent.name, latest.name, round(lv._mtime(latest), 1))
        if sig == self._live_sig:
            return
        self._live_sig = sig
        field = self.field_combo.currentData() or "T"
        fluids = {f.name: (lv.start_density(setup, f), float(f.p_outlet)) for f in setup.fluids}
        if self._live_pool is None:
            from concurrent.futures import ThreadPoolExecutor

            self._live_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="live")
        self._live_future = self._live_pool.submit(_load_live_of, run_dir, latest, fluids,
                                                   [s.name for s in setup.solids])
        self._live_pending = (SimpleNamespace(iteration=float(latest.name), has_temperature=True), field)
        QTimer.singleShot(200, self._live_poll)

    def _live_poll(self) -> None:
        fut = self._live_future
        if fut is None:
            return
        if not fut.done():
            QTimer.singleShot(300, self._live_poll)
            return
        self._live_future = None
        if self._live is None or self.worker is None:
            return                                       # Rechnung inzwischen fertig: Endergebnis gilt
        try:
            data = fut.result()
        except Exception:  # noqa: BLE001 – halb geschriebener Zeitschritt: nächster Abruf
            self._live_sig = None
            return
        st, _field = self._live_pending
        self._live_data = (data, st)
        self._show_live(data, st, self.field_combo.currentData() or "T")     # inzwischen gewählte Größe

    def _show_live(self, data: list, st, field: str) -> None:
        from cfd_studio.postprocessing.features import ResultFeature

        if not data:                                  # noch kein Bereich lesbar
            return

        if field not in set(data[0].fields):               # Temperatur gibt es erst mit der Energierechnung
            field = "U_mag"
        params = {"field": field, "own_scales": self.own_scales.isChecked()}
        if self.geo is not None and self.geo.symmetry:
            axis, side = self.geo.symmetry
            pos = self.cut_pos.value() / 100.0
            params.update(orientation=axis, position=(0.998 if side < 0 else 0.002) if pos == 0.5 else pos)
            normal_axis = "xyz".index(axis)
        else:
            allb = np.array([dd.internal.bounds for dd in data]).reshape(len(data), 3, 2)
            normal_axis = int(np.argmin(allb[:, :, 1].max(axis=0) - allb[:, :, 0].min(axis=0)))
            params.update(position=self.cut_pos.value() / 100.0, orientation="xyz"[normal_axis])
        label = {"T": "Temperatur", "U_mag": "Geschwindigkeit", "p_pa": "Druck", "k": "Turbulenz"}.get(field, field)
        if getattr(self, "_live_axis", None) != normal_axis:   # Schnittrichtung gewechselt (z. B. zweites Fluid
            self._live_cam, self._live_axis = False, normal_axis  # mit Anschlüssen): Kamera neu auf den Schnitt
        self.view3d.features = [ResultFeature("cut", f"{label} Längsschnitt (Zwischenstand)", params=params)]
        if not self.view3d.show_result(data[0], data[1:]):
            return
        temp = " · mit Temperaturen" if st.has_temperature else " · Strömung (Temperatur folgt mit der Energierechnung)"
        last = getattr(self, "_live_last_it", None)
        if last is not None and st.iteration < last:           # neuer Strömungsdurchgang (Stoffwerte angepasst)
            temp += " · Strömung wird mit angepassten Stoffwerten nachgerechnet"
        self._live_last_it = st.iteration
        self._sync_field_bar()
        self.view3d.set_caption(f"Zwischenstand Iteration {st.iteration:g} · {label} im Längsschnitt{temp}")
        if not self._live_cam:                     # Kamera nur einmal setzen, danach darf man drehen
            self.view3d.view_along(normal_axis)
            self._live_cam = True

    def _on_result_view(self) -> None:
        cut = self.view_combo.currentData() == "cut"
        self.field_combo.setEnabled(cut or self.view_combo.currentData() == "streamlines")
        self.cut_pos.setEnabled(cut)
        self._on_result_field()

    # ------------------------------------------------------------- Darstellung
    # ------------------------------------------------------- Flächenwahl in 3D
    def _on_face_picked(self, index: int) -> None:
        """Klick auf eine Fläche: zugehöriges Bauteil (bzw. Öffnung) in der Grafik markieren und im
        Analysebaum auswählen."""
        if self.showing_preview():
            self._on_preview_face(index)
            return
        cached = getattr(self, "_asm_cache", None)
        if cached is None or self.view3d.surface is not cached[1] or not (0 <= index < len(cached[2])):
            return
        if (self.w_flow_group.pick.isChecked() and self.pages.currentIndex() == self.page_index["walls"]
                and self._pick_wall_face()):
            return
        from cfd_studio.postprocessing.assembly_view import patch_info

        if local_mesh_page.pick(self, cached[2][index]):
            return
        setup = self.current_setup()
        info = patch_info(cached[2][index], self.geo, setup)
        self.log.appendPlainText("Gewählt: " + info["label"])
        if self._boundary_pick(info, setup):
            return
        if info["kind"] == "opening":
            sel = ("patch", cached[2][index])
        elif info["body"]:
            sel = ("body", info["body"])
        else:
            sel = ("patch", cached[2][index])
        self._mark_selection(sel)
        self._select_tree_for(info)

    # ------------------------------------------------------------- Ergebnisdarstellungen (wie SolidWorks)
    def features(self) -> list:
        """Eigene Ergebnisdarstellungen des Projekts (ResultFeature)."""
        from cfd_studio.postprocessing.features import ResultFeature

        if self.project is None:
            return []
        cache = getattr(self, "_features", None)
        if cache is None or cache[0] is not self.project:
            self._features = (self.project, [ResultFeature.from_dict(d) for d in
                                             (getattr(self.project, "result_features", None) or [])])
        return self._features[1]

    def _save_features(self) -> None:
        if self.project is not None:
            self.project.result_features = [f.to_dict() for f in self.features()]
            self.project.save()

    def insert_feature(self, kind: str, copy_of: int | None = None):
        """Neue Darstellung einfügen (Schnitt, Oberfläche, Isofläche, Stromlinien) und bearbeiten."""
        import copy

        from cfd_studio.postprocessing.features import PARAMETER_KINDS, new_feature

        feats = self.features()
        feat = new_feature(kind, feats)
        if copy_of is not None and 0 <= copy_of < len(feats):
            feat.params = copy.deepcopy(feats[copy_of].params)
        elif kind not in PARAMETER_KINDS:
            feat.params["field"] = "T"                     # Wärmetauscher: Temperatur als Standardgröße
        if copy_of is None and kind == "cut":
            feat.params.update(self._cut_plane())
        feats.append(feat)
        self._save_features()
        self._refresh_tree()
        self.edit_feature(len(feats) - 1)
        self.open_page(feat.name, self._icon(kind), lambda: self.delete_feature(feat))   # ✗: nicht einfügen
        return feat

    def _cut_plane(self) -> dict:
        """Lage eines neuen Schnitts: beim Halbmodell die Symmetrieebene, sonst der Vorschlag des Programms."""
        if self.geo is None or not self.geo.symmetry:
            return {}
        axis, side = self.geo.symmetry
        return {"orientation": axis, "position": 0.998 if side < 0 else 0.002}

    def delete_feature(self, feat) -> None:
        feats = self.features()
        if feat in feats:
            feats.remove(feat)
            self.sidebar.show_tree()
            self._save_features()
            self.feature_editor.feature = None
            self._refresh_tree()
            self.select_page("results")
            self._show_user_features()

    def edit_feature(self, index: int) -> None:
        feats = self.features()
        if not 0 <= index < len(feats):
            return
        self.select_page("feature")
        self._show_user_features()
        self._refresh_feature_fields()
        self.feature_editor.set_feature(feats[index])

    def _refresh_feature_fields(self) -> None:
        from cfd_studio.postprocessing.features import ResultFeature, common_bounds, field_ranges
        from cfd_studio.postprocessing.visualization import FIELDS

        datas = [self.view3d.data] + list(self.view3d.extra_data) if self.view3d.data is not None else []
        keys = []
        for dd in datas:
            for k in dd.fields:
                if k not in keys:
                    keys.append(k)
            if dd.wall is not None and "wallHeatFlux" in dd.wall.point_data and "wallHeatFlux" not in keys:
                keys.append("wallHeatFlux")
        fields = [(k, f"{FIELDS[k].label} [{FIELDS[k].unit}]") for k in keys if k in FIELDS]
        probe = [ResultFeature("cut", "_", params={"field": k}) for k in keys
                 if k != "vorticity" or k in self.view3d.data.internal.point_data]     # teuer: erst, wenn gezeigt
        ranges = {}
        for dd in datas:
            for k, (a, b) in field_ranges(dd, probe).items():
                lo, hi = ranges.get(k, (a, b))
                ranges[k] = (min(lo, a), max(hi, b))
        self.feature_editor.set_fields(fields, ranges, common_bounds(datas) if datas else None)

    def _on_feature_changed(self) -> None:
        self._save_features()
        f = self.feature_editor.feature
        it = self.tree.currentItem()
        if f is not None and it is not None and (it.data(0, self.ROLE) or (None, None))[0] == "feature":
            self.tree.blockSignals(True)
            it.setText(0, f.name)
            self.tree.blockSignals(False)
        self._show_user_features()
        if self.feature_editor.lacks_range():
            self._refresh_feature_fields()

    def _on_cut_moved(self, feature) -> None:
        """Schnittebene wurde in der Grafik verschoben oder auf eine Fläche gelegt."""
        if feature not in self.features():
            return
        self._save_features()
        if self.feature_editor.feature is feature:
            self.feature_editor.set_feature(feature)

    def _on_tree_check(self, item, _col=0) -> None:
        page, data = item.data(0, self.ROLE) or (None, None)
        if page == "feature" and isinstance(data, (list, tuple)) and data[0] == "feature":
            feats = self.features()
            i = int(data[1])
            if 0 <= i < len(feats):
                vis = item.checkState(0) == Qt.Checked
                if feats[i].visible != vis:
                    feats[i].visible = vis
                    self._save_features()
                    self._show_user_features()

    def _show_user_features(self) -> bool:
        """Alle sichtbaren eigenen Darstellungen gemeinsam auf dem angezeigten Lauf (Fluide und Festkörper)."""
        from cfd_studio.postprocessing.features import PARAMETER_KINDS, ResultFeature

        if self.project is None or not self.project.runs_of():
            return False
        name = self.current_run or self.project.runs_of()[-1]
        data = self._run_data(name)
        if data is None:
            return False
        if self.current_run != name:
            self.current_run = name
        s, d = data
        run_dir = self.project.runs_dir() / name
        fluid_dirs = [run_dir / n for n in s["fluids"]]
        dens = [f["density"] for f in s["fluids"].values()]
        solid_dirs = [run_dir / n for n in d.get("solids", {}) if (run_dir / n / "0" / "T").exists()]
        visible = [f for f in self.features() if f.visible]
        if visible and all(f.kind in PARAMETER_KINDS for f in visible):
            # nur Markierungen: Schnitt dazu zeichnen, sonst ist innen nichts zu sehen und nichts anzuklicken
            field = self.field_combo.currentData() or "T"
            visible = [ResultFeature("cut", "Schnitt", params={"field": field, "own_scales": self.own_scales.isChecked(),
                                                                **self._cut_plane()})] + visible
        self._loaded_names, self._loaded_setup = [p.name for p in fluid_dirs + solid_dirs], s.get("setup")
        self.view3d.features = visible
        loaded = getattr(self, "_loaded_run", None) == name and self.view3d.data is not None
        if loaded:
            self.view3d.set_features(visible)
        elif self.view3d.load_many(fluid_dirs + solid_dirs, dens + [None] * len(solid_dirs)):
            self._loaded_run = name
        else:
            return False
        self.view3d.set_caption(f"{self.run_title(name, data[0])} · " + (
            ", ".join(f.name for f in visible if f.kind not in PARAMETER_KINDS) or "keine Darstellung sichtbar"))
        self.center.setCurrentWidget(self.view3d)
        return True

    # ------------------------------------------------------------- lokale Netze
    def _fill_local_list(self) -> None:
        names = {b.key: b.name for b in self.geo.bodies} if self.geo is not None else {}
        self.local_list.blockSignals(True)
        self.local_list.clear()
        for m in self.local_meshes:
            self.local_list.addItem(("" if m.enabled else "(aus) ") + m.describe(names))
        self.local_list.blockSignals(False)

    def _selected_bodies(self) -> list[str]:
        sel = getattr(self, "_selection", None)
        if sel and sel[0] == "body":
            return [sel[1]]
        if sel and sel[0] in ("bodies",):
            return list(sel[1])
        return []

    def _local_changed(self, row: int | None = None) -> None:
        self._fill_local_list()
        if row is not None and 0 <= row < self.local_list.count():
            self.local_list.setCurrentRow(row)
        self._update_mesh_hint()
        self._tree_timer.start()
        self.local_page.sync()

    def add_local_mesh(self, bodies: list[str] | None = None, mesh=None) -> bool:
        """Neues lokales Netz (ohne ``mesh``: Eigenschaftenseite, vorbelegt mit der Auswahl)."""
        if self.geo is None:
            return False
        if mesh is None:
            return local_mesh_page.insert(self, bodies)
        self.local_meshes.append(mesh)
        self.select_page("mesh")
        self._local_changed(len(self.local_meshes) - 1)
        return True

    def _island_suggestion(self):
        from cfd_studio.core.cht_workflow import island_mesh_suggestion, mesh_info

        if self.project is None or self.geo is None:
            return None
        info = mesh_info(self.project.mesh_dir()) or {}
        tip = island_mesh_suggestion(info.get("islands") or [], self.geo, self.current_setup())
        if tip is None or any(set(tip.bodies) <= set(m.bodies) and m.solid_level >= tip.solid_level
                              for m in self.local_meshes if m.enabled):
            return None                     # schon übernommen
        return tip

    def apply_island_suggestion(self) -> bool:
        """Lokales Netz gegen Festkörper-Inseln anlegen (Vorschlag aus der letzten Vernetzung)."""
        tip = self._island_suggestion()
        if tip is None:
            return False
        self.add_local_mesh(mesh=tip)
        self.island_btn.setVisible(False)
        self.log.appendPlainText(f"Lokales Netz „{tip.name}“ angelegt – jetzt neu vernetzen.")
        return True

    def edit_local_mesh(self) -> bool:
        return local_mesh_page.edit(self, self.local_list.currentRow())

    def remove_local_mesh(self) -> None:
        row = self.local_list.currentRow()
        if 0 <= row < len(self.local_meshes):
            del self.local_meshes[row]
            self._local_changed(min(row, len(self.local_meshes) - 1))

    def _on_local_row(self, row: int) -> None:
        """Lokales Netz gewählt: seine Bauteile in der Grafik markieren."""
        if 0 <= row < len(self.local_meshes) and self.local_meshes[row].bodies and self.view3d.mode == "geometry":
            self._mark_selection(("bodies", tuple(self.local_meshes[row].bodies)))

    def _on_solid_row(self, row: int, *_args) -> None:
        """Zeile der Festkörper-Tabelle gewählt: Bauteil in der Grafik markieren."""
        item = self.solid_table.item(row, 0) if row >= 0 else None
        if item is not None and self.geo is not None and self.view3d.mode == "geometry":
            self._mark_selection(("body", item.data(Qt.UserRole)))

    def _on_contact_row(self, row: int, *_args) -> None:
        """Zeile der Kontakttabelle gewählt: Berührfläche in der Grafik zeigen."""
        item = self.contact_table.item(row, 0) if row >= 0 else None
        if item is not None and self.geo is not None and self.view3d.mode == "geometry":
            self._mark_selection(("contact", tuple(sorted(item.data(Qt.UserRole)))))

    def _mark_wall(self, index: int) -> None:
        from cfd_studio.postprocessing.assembly_view import wall_target_patches

        if self.geo is not None and 0 <= index < len(self.walls) and self.walls[index].targets:
            patches = wall_target_patches(self.walls[index].targets, self.current_setup())
            self._mark_selection(("patches", tuple(sorted(patches))))

    def _mark_selection(self, sel) -> None:
        if getattr(self, "_selection", None) == sel and self.view3d.surface is getattr(self, "_asm_cache", (0, 0))[1]:
            return
        self._selection = sel
        self._show_geometry(keep=True)

    def _select_tree_for(self, info: dict) -> None:
        """Passenden Eintrag im Analysebaum wählen (ohne die Grafik neu zu zeichnen)."""
        setup = self.current_setup()
        want = None
        if info["kind"] == "opening":
            f = next((x for x in setup.fluids if x.name == info["fluid"]), None)
            if f is not None:
                if self._select_condition(f.key, info["opening"]):
                    return
                want = ("fluids", "regions", setup.fluids.index(f))
        elif info["body"]:
            want = ("body", info["body"])
        elif info["fluid"]:
            f = next((x for x in setup.fluids if x.name == info["fluid"]), None)
            if f is not None:
                want = ("fluids", "regions", setup.fluids.index(f))
        if want is None:
            return
        it = QTreeWidgetItemIterator(self.tree)
        while it.value():
            item = it.value()
            page, data = item.data(0, self.ROLE) or (None, None)
            hit = (want[0] == "body" and data == want) or (
                want[0] == "fluids" and page == "fluids" and data == want[2]
                and item.data(0, self.ROLE + 1) == want[1])
            if hit:
                self.tree.setCurrentItem(item)
                self.tree.scrollToItem(item)
                return
            it += 1

    def patch_actions(self, name: str) -> list[tuple[str, object]]:
        """[(Beschreibung, None), (Befehl, Funktion) …] für eine gewählte Fläche."""
        from cfd_studio.postprocessing.assembly_view import patch_info

        setup = self.current_setup()
        info = patch_info(name, self.geo, setup)
        out: list[tuple[str, object]] = [(info["label"], None)]
        fluid = next((f for f in setup.fluids if f.name == info["fluid"]), None)
        if info["kind"] == "opening" and fluid is not None:
            col = setup.fluids.index(fluid)
            if fluid.openings is None:                       # klassisches Paar: direkt umschalten
                out += [(f"Als Einlass von „{fluid.name}“ setzen",
                         lambda: self._set_opening(col, 2, info["opening"])),
                        (f"Als Auslass von „{fluid.name}“ setzen",
                         lambda: self._set_opening(col, 3, info["opening"]))]
            out.append(("Randbedingung an dieser Öffnung …",
                        lambda: self.edit_boundary(fluid.key, info["opening"])))
        target = info["target"]
        if target:
            walls = [(i, w) for i, w in enumerate(self.walls)]
            out.append(("Neue Wandbedingung auf dieser Fläche …", lambda: self._new_wall_on(target)))
            for i, w in walls:
                if target in w.targets:
                    out.append((f"Wandbedingung „{w.name}“ bearbeiten", lambda i=i: self._edit_wall(i)))
                    out.append((f"Aus Wandbedingung „{w.name}“ entfernen",
                                lambda i=i: self._wall_target(i, target, False)))
                else:
                    out.append((f"Zu Wandbedingung „{w.name}“ hinzufügen",
                                lambda i=i: self._wall_target(i, target, True)))
        if info["kind"] == "contact" and len(info["bodies"]) == 2:
            out.append(("Kontaktwiderstand dieser Berührfläche …", lambda: self._select_contact(info["bodies"])))
        body = info["body"]
        if body:
            bname = self.geo.body(body).name
            out += [("", None),
                    (f"Werkstoff von „{bname}“ …", lambda: self._select_body(body, 2)),
                    (f"Wärmequelle in „{bname}“ …", lambda: self._select_body(body, 3)),
                    (f"Belag (Verschmutzung) auf „{bname}“ …", lambda: self._select_body(body, 4))]
        if fluid is not None:
            out += [("", None), (f"Fluid „{fluid.name}“ bearbeiten …",
                                 lambda: self._select_fluid(setup.fluids.index(fluid)))]
        while out and out[-1][1] is None and len(out) > 1:
            out.pop()
        return out

    def _set_opening(self, col: int, row: int, opening: str) -> None:
        w = self.fluid_table.cellWidget(row, col)
        other = self.fluid_table.cellWidget(5 - row, col)          # Einlass (2) ↔ Auslass (3)
        if w is not None and w.findData(opening) >= 0:
            old = w.currentData()
            w.setCurrentIndex(w.findData(opening))
            if other is not None and other.currentData() == opening and old != opening:
                other.setCurrentIndex(max(0, other.findData(old)))     # tauschen statt doppelt belegen
        self._select_fluid(col)
        self._tree_timer.start()
        self._show_geometry(keep=True)

    def _select_fluid(self, col: int) -> None:
        self.select_page("fluids")
        self.fluid_table.setCurrentCell(0, col)

    def _select_body(self, body: str, col: int) -> None:
        self.select_page("solids")
        for r in range(self.solid_table.rowCount()):
            if self.solid_table.item(r, 0).data(Qt.UserRole) == body:
                self.solid_table.setCurrentCell(r, col)
                w = self.solid_table.cellWidget(r, col)
                if w is not None:
                    w.setFocus()
                break

    def _select_contact(self, bodies: list[str]) -> None:
        self.select_page("solids")
        want = tuple(sorted(bodies))
        for r in range(self.contact_table.rowCount()):
            if tuple(sorted(self.contact_table.item(r, 0).data(Qt.UserRole))) == want:
                self.contact_table.setCurrentCell(r, 2)
                break

    def _new_wall_on(self, target: str) -> None:
        self.add_wall(ChtWallCondition(f"Wand {len(self.walls) + 1}", [target], "convection", natural=True,
                                       emissivity=0.9))

    def _edit_wall(self, index: int) -> None:
        self.select_page("walls")
        self.wall_list.setCurrentRow(index)

    def _wall_target(self, index: int, target: str, on: bool) -> None:
        w = self.walls[index]
        if on and target not in w.targets:
            w.targets.append(target)
        elif not on and target in w.targets:
            w.targets.remove(target)
        self._refresh_wall_list(index)
        self.select_page("walls")
        self._tree_timer.start()

    def _face_triangles(self) -> dict:
        """Dreiecke je CAD-Fläche der aktuellen Zerlegung (zwischengespeichert)."""
        from cfd_studio.geometry import cht_geometry

        load = getattr(cht_geometry, "load_face_triangles", None)
        if load is None or self.project is None:
            return {}
        path = self.project.geometry_dir() / "cad_faces.npz"
        key = (str(path), path.stat().st_mtime_ns) if path.exists() else None
        cached = getattr(self, "_face_cache", None)
        if cached is None or cached[0] != key:
            self._face_cache = cached = (key, load(path.parent) if key else {})
        return cached[1]

    def _pick_wall_face(self) -> bool:
        """Angeklickte CAD-Fläche in die gewählte Wandbedingung aufnehmen oder wieder herausnehmen."""
        row = self.wall_list.currentRow()
        point = getattr(self.view3d, "last_pick", None)
        if not 0 <= row < len(self.walls) or point is None:
            return False
        face = nearest_face(self._face_triangles(), point)
        if face is None:
            self.log.appendPlainText("Diese Zerlegung kennt keine einzelnen Flächen – Geometrie neu prüfen.")
            return True
        w, target = self.walls[row], f"face:{face}"
        if self._wall_auto == (row, w.targets):  # neue Bedingung: nur die angeklickte statt aller Außenflächen
            w.targets = []
            self.log.appendPlainText("Neue Wandbedingung: nur die angeklickte Fläche statt aller Außenflächen.")
        self._wall_auto = None
        if target in w.targets:
            w.targets.remove(target)
        else:
            w.targets.append(target)
        self._refresh_wall_list(row)
        self._tree_timer.start()
        self._show_geometry(keep=True)
        return True

    def _wall_face_overlays(self) -> list[dict]:
        row = self.wall_list.currentRow()
        if (self.pages.currentIndex() != self.page_index["walls"] or not 0 <= row < len(self.walls)
                or not any(t.startswith("face:") for t in self.walls[row].targets)):
            return []
        return face_overlays(self._face_triangles(), self.walls[row].targets)

    def _fill_cad_colors(self) -> None:
        """Ältere Zerlegungen ohne CAD-Farben: einmalig aus der STEP-Datei nachlesen und speichern."""
        if self.geo is None or any(getattr(b, "color", None) for b in self.geo.bodies) \
                or getattr(self.geo, "_colors_tried", False):
            return
        self.geo._colors_tried = True
        step = self.project.step_path() if self.project is not None else None
        if not step or not Path(step).exists():
            return
        try:
            from cfd_studio.geometry.cht_geometry import read_cad_colors

            colors = read_cad_colors(Path(step))
        except Exception:  # noqa: BLE001 – Farbe ist Zusatz
            return
        changed = False
        for b in self.geo.bodies:
            if b.name in colors:
                b.color = tuple(colors[b.name])
                changed = True
        if changed:
            try:
                self.geo.save(self.project.geometry_dir())
            except OSError:
                pass

    def _assembly_surface(self):
        """Alle Flächen der Zerlegung als eine Oberfläche (zwischengespeichert je Geometriedatei)."""
        from cfd_studio.geometry.cht_geometry import read_surface
        from cfd_studio.postprocessing.assembly_view import assembly_surface

        path = self.project.geometry_dir() / self.geo.surface
        if not path.exists():
            return None, []
        key = (str(path), path.stat().st_mtime_ns)
        cached = getattr(self, "_asm_cache", None)
        if cached is None or cached[0] != key:
            self._fill_cad_colors()
            surf, names = assembly_surface(read_surface(path))
            self._asm_cache = (key, surf, names)
        return self._asm_cache[1], self._asm_cache[2]

    def _show_geometry(self, highlight: list[str] | None = None, keep: bool = False) -> None:
        """Baugruppe in der Geometrieansicht – wie beim Einzelfluid: Wände grau, Einlässe blau,
        Auslässe rot, gewählte Fläche gelb, Schnitt und Doppelklick-Auswahl. ``highlight``:
        Wandbedingungs-Ziele, die markiert werden."""
        if self.geo is None or self.project is None:
            return
        from cfd_studio.postprocessing.assembly_view import (
            FLUID_RGB, fluid_faces, patch_colors, patch_roles, transparent_faces, wall_target_patches)

        surf, names = self._assembly_surface()
        if surf is None or not names:
            return
        try:
            setup = self.current_setup()
        except Exception:  # noqa: BLE001 – Tabelle noch leer
            setup = None
        if not keep:
            self._marked = list(highlight) if highlight is not None else None
        marked = wall_target_patches(getattr(self, "_marked", None), setup) if setup is not None else set()
        roles = patch_roles(names, self.geo, setup, marked) if setup is not None else np.zeros(len(names), int)
        if setup is not None:
            self._boundary_roles(names, setup, roles)
        faces = np.asarray(surf.cell_data["face"])
        surf.cell_data["role"] = roles[faces]
        rgb = patch_colors(names, self.geo, roles)
        sel = getattr(self, "_selection", None)
        if sel is not None:
            for i, n in enumerate(names):
                parts = n.split("__")
                if sel[0] == "contact":
                    if tuple(sorted(parts)) == sel[1]:
                        rgb[i] = (255, 212, 0)
                    continue
                if (sel[0] == "patches" and n in sel[1]) or (sel[0] == "body" and sel[1] in parts) or (sel[0] == "patch" and n == sel[1]) or (
                        sel[0] == "bodies" and any(p in sel[1] for p in parts)):
                    rgb[i] = (255, 212, 0)                     # gelb wie die Auswahl beim Einzelfluid
        transp = transparent_faces(names, self.geo, self.transparent_bodies)
        if self.fluid_volume.isChecked():              # „Fluidvolumen anzeigen“: nur Strömungsräume deckend
            fluid = fluid_faces(names)
            wall = (fluid >= 0) & (roles == 0)
            rgb[wall] = np.array(FLUID_RGB, dtype=np.uint8)[fluid[wall] % len(FLUID_RGB)]
            transp = fluid < 0
        surf.cell_data["rgb"] = rgb[faces]
        surf.cell_data["transp"] = transp[faces]
        # Kontaktflächen liegen innen: Modell durchsichtig, Kontaktfläche kräftig darüber
        xray = sel is not None and sel[0] == "contact"
        surf.cell_data["sel"] = (np.array([tuple(sorted(n.split("__"))) == sel[1] for n in names])[faces]
                                 if xray else np.zeros(len(faces), dtype=bool))
        openings = {o.patch: o.name for f in self.geo.fluids for o in f.openings}
        labels = {i: openings[n] for i, n in enumerate(names) if n in openings}
        self.update_domain()
        self.view3d.show_geometry(surf, highlight=None, labels=labels, callouts=self._callouts_of(names, setup),
                                  overlays=[*(self._boundary_overlays(surf, names, setup) if setup is not None else ()),
                                            *self._wall_face_overlays(), *local_mesh_page.overlays(self)])
        self.center.setCurrentWidget(self.view3d)

    def _opening_patch(self, fluid_key: str, opening: str) -> str | None:
        fluid = next((f for f in self.geo.fluids if f.key == fluid_key), None)
        return next((o.patch for o in (fluid.openings if fluid else []) if o.name == opening), None)

    def _callouts_of(self, names: list[str], setup) -> dict:
        """Fahnen am Modell: Werte von Ein- und Auslässen und Wandbedingungen, die gewählte hervorgehoben."""
        from cfd_studio.postprocessing.assembly_view import wall_target_patches

        if setup is None:
            return {}
        sel = getattr(self, "_selection", None) or ("", "")
        number = {n: i for i, n in enumerate(names)}
        out = {}
        titles = condition_titles(setup.fluids)
        for f in setup.fluids:
            if f.openings is not None:
                self._boundary_callouts(f, titles, number, sel, out)
                continue
            _lab, unit, fac = flow_unit(f.flow_kind)
            for opening, kind, text in (
                    (f.inlet, "inlet", f"Einlass {f.name}\n{f.flow_value * fac:.4g} {unit}, {f.t_inlet:g} °C"),
                    (f.outlet, "outlet", f"Auslass {f.name}\n{f.p_outlet / 1e5:.4g} bar")):
                patch = self._opening_patch(f.key, opening) if opening else None
                if patch in number:
                    out[number[patch]] = (text, kind, sel == ("patch", patch))
        for w in self.walls:
            patches = sorted(p for p in wall_target_patches(w.targets, setup) if p in number)
            if patches:                                    # eine Fahne je Bedingung, auch bei mehreren Flächen
                out.setdefault(number[patches[0]], (f"{w.name}\n{w.describe().replace('ε =', 'Emissionsgrad')}", "wall",
                                                    sel == ("patches", tuple(patches))))
        return out

    def _update_callouts(self) -> None:
        """Eingaben geändert: Fahnen in der Geometrieansicht nachziehen."""
        if self.geo is None or self.view3d.mode != "geometry" or not self.view3d.callouts_btn.isChecked():
            return
        cached = getattr(self, "_asm_cache", None)
        if cached is None or self.view3d.surface is not cached[1]:
            return
        try:
            now = self._callouts_of(cached[2], self.current_setup())
        except Exception:  # noqa: BLE001 – Tabelle gerade im Umbau
            return
        if now != self.view3d.callouts:
            self._show_geometry(keep=True)

    # ------------------------------------------------------------- Aufgaben
    def _busy(self) -> bool:
        """Eigene Rechnung läuft – oder etwas anderes (z. B. der KI-Assistent), siehe ``external_busy``."""
        return self.thread is not None or bool(self.external_busy())

    def busy(self) -> bool:
        """Läuft eine Rechnung dieses Fensters?"""
        return self.thread is not None

    def can_mesh(self) -> bool:
        return not self._busy() and self.geo is not None

    def can_run(self) -> bool:
        return self.can_mesh()

    def _update_actions(self) -> None:
        busy = self._busy()
        self.analyze_btn.setEnabled(not busy and self.project is not None and bool(self.project.step_file))
        for w in (self.symmetry, self.ignore, self.fluid_table, self.solid_table, self.contact_table, self.cell,
                  self.level,
                  self.stretch, self.processes, self.solver, self.iterations, self.layers, self.layer_expansion,
                  self.layer_final, self.options_btn):
            w.setEnabled(not busy)
        if not busy:
            self.iterations.setEnabled(self.solver.currentData() == "openfoam")
        self.mesh_view_btn.setEnabled(not busy and self._mesh_ready())
        self.state_changed.emit()

    def _runner(self):
        from cfd_studio.solver.openfoam_manager import CaseRunner, openfoam_path_problem

        problem = openfoam_path_problem(self.project.directory) if self.project else None
        if problem:
            QMessageBox.critical(self, "CFD Studio", problem + "\n\nBitte das Projekt in einem Ordner ohne "
                                 "Leerzeichen neu anlegen (z. B. C:\\Users\\<Name>\\CFD_Studio_Projekte).")
            return None

        try:
            backend = self.backend_factory(self.settings)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "CFD Studio", f"Kein Berechnungssystem (OpenFOAM):\n{exc}")
            return None
        if backend is None:
            QMessageBox.critical(self, "CFD Studio", "Kein Berechnungssystem (OpenFOAM) gefunden.")
            return None
        return CaseRunner(backend)

    def _start(self, kind: str, job, runner) -> None:
        self.job_kind = kind
        self.thread = QThread(self)
        self.worker = JobWorker(job, runner)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.log_lines.connect(self._on_log)
        self.worker.stage.connect(self._set_stage)
        self.worker.finished.connect(self._on_finished)
        self.worker.failed.connect(self._on_failed)
        self.worker.cancelled.connect(self._on_cancelled)      # Methode → läuft im GUI-Thread
        self._progress = StageProgress()
        self.progress_changed.emit(-1.0, "")          # unbestimmt, bis die erste Stufe gemeldet wird
        self._progress_timer.start()          # Balken und Restzeit laufen zwischen den Stufenmeldungen weiter
        self.thread.start()
        if kind == "run" and self._live is not None:
            cells = self._mesh_info_cells()
            self.run_started.emit({
                "run": self._run_name, "cells": sum(cells.values()) if isinstance(cells, dict) else cells,
                "solver": "OpenFOAM chtMultiRegionSimpleFoam" if self._live["openfoam"] else "CFD Studio",
                "cores": self.processes.value()})
            self._monitor_timer.start()
        if kind == "run" and self._live is not None and self.live_check.isChecked():
            self._live_sig, self._live_cam, self._live_last_it = None, False, None
            self._live_data = None
            if self._is_external_setup():               # bei Umströmung sagt die Temperatur nichts aus
                self._default_to_velocity()
            self._live_axis = None
            self._live_t0 = time.monotonic()
            self.live_monitor.setText("Rechnung gestartet – erster Zwischenstand folgt …")
            self.live_monitor.setVisible(True)
            self._live_timer.start()
            self.run_label.setText(f"<b>{self._run_name}</b> – Rechnung läuft. Die Grafik zeigt alle "
                                   f"{LIVE_INTERVAL_MS // 1000} s den neuesten Zwischenstand, der Reiter "
                                   "„Zielgrößen“ die Verläufe bis jetzt.")
        self._update_actions()

    def _set_stage(self, text: str) -> None:
        self.stage_changed.emit(text)

    def _on_log(self, text: str) -> None:
        """Protokollzeilen; Stufenmeldungen (@@…) steuern den Fortschrittsbalken."""
        keep = []
        for line in text.splitlines():
            st = parse_stage(line.split("CFD Studio: ", 1)[-1])
            if st is not None:
                self._progress.start_stage(st)
                self._tick_progress()
            else:
                keep.append(line)
        if keep:
            self.log.appendPlainText("\n".join(keep))

    def _on_stage_line(self, line: str) -> None:
        st = parse_stage(line)
        if st is not None:
            self._progress.start_stage(st)
            self._tick_progress()

    def _tick_progress(self) -> None:
        frac, remaining, text = self._progress.state()
        if not text:
            return
        eta = format_remaining(remaining) if remaining is not None else ""
        self.progress_changed.emit(frac, f"{text} – {eta}")
        self.stage_changed.emit(f"{text} … {eta}")

    def _end(self, text: str) -> None:
        kind = getattr(self, "job_kind", "")
        ok = text not in ("Abgebrochen", "Fehlgeschlagen")
        if not ok:
            self._after_run = None
        message = text if ok else (self._fail_text if text == "Fehlgeschlagen" and self._fail_text else text)
        self._fail_text = ""
        self.view3d.ensure_mouse()                 # Maussteuerung nach der Rechnung sicherstellen
        if self.thread is not None:
            self.thread.quit()
            self.thread.wait()
        self.thread = self.worker = None
        self._progress_timer.stop()
        if self._live_timer.isActive() and not ok:
            self.run_label.setText(f"<b>{getattr(self, '_run_name', '')}</b> – {text}. Kein Endergebnis; "
                                   "unter „Läufe“ einen fertigen Lauf wählen.")
        if self._monitor_timer.isActive():
            self._monitor_timer.stop()
            if self._live is not None:
                self._read_monitor(self._live, final=True)     # Endwerte bleiben im Rechenmonitor stehen
            self.run_ended.emit(text)
        self._live_timer.stop()
        self._live = self._live_goals = None       # ab jetzt gilt das gespeicherte Endergebnis
        self.live_monitor.setVisible(False)
        self.progress_changed.emit(-2.0, "")
        self.stage_changed.emit(text)
        self._update_actions()
        if self.job_listener is not None:
            self.job_listener(kind, ok, message)

    def cancel(self) -> None:
        if self.worker is not None:
            self.worker.cancel()

    def exclude_from_simulation(self, names: list[str] | None = None, reanalyze: bool | None = None) -> bool:
        """Bauteile (nach Namen) von der Simulation ausschließen oder (nur im Fenster) zurückholen: Ausgeschlossene kommen in „Teile weglassen“ und fehlen nach
        dem nächsten Zerlegen im Modell. Ohne ``names`` öffnet sich das Auswahlfenster (mit Vorschlag für
        Schrauben und Kleinteile; in der Grafik markierte Teile sind vorgewählt). ``reanalyze``: sofort neu
        zerlegen (None = nachfragen)."""
        if self.project is None or not self._part_names() or self._busy():
            return False
        current = [w.strip() for w in self.ignore.text().split(";") if w.strip()]
        if names is None:
            from types import SimpleNamespace

            from cfd_studio.ui.exclude_dialog import ExcludePartsDialog
            from cfd_studio.ui.geometry_tools import ignore_words

            every = self._part_names()
            model = self.geo or SimpleNamespace(bodies=[SimpleNamespace(key=f"teil{i}", name=p["name"], volume=p["volume"])
                                                        for i, p in enumerate(self.preview.parts)])
            sel = [b.name for b in self.geo.bodies if b.key in self._selected_bodies()] if self.geo is not None else []
            dlg = ExcludePartsDialog(model, sel, self, excluded=[n for n in every if name_matches(n, current)])
            if not dlg.exec():
                return False
            words = ignore_words(dlg.names(), every, current)
        else:
            names = [n.replace(";", " ").strip() for n in names if n and n.strip()]
            words = current + [n for n in dict.fromkeys(names) if n not in current]
        if words == current:
            return False
        parts = list(dict.fromkeys(self._part_names()))
        before = [n for n in parts if name_matches(n, current)]
        after = [n for n in parts if name_matches(n, words)]
        back = [n for n in before if n not in after]
        out = [n for n in after if n not in before] or ([] if back else [w for w in words if w not in current])
        self.ignore.setText("; ".join(words))
        self.project.ignore = words
        self.project.save()
        changes = ([f"Von der Simulation ausgeschlossen: {', '.join(out)}"] if out else []) + (
            [f"In die Simulation zurückgeholt: {', '.join(back)}"] if back else [])
        for line in changes:
            self.log.appendPlainText(line)
        self._fill_part_tree()
        self._describe_geometry()
        if reanalyze is None:
            answer = QMessageBox.question(
                self, "CFD Studio", "\n".join(changes) + "\n\nDie Baugruppe muss neu zerlegt werden, damit das gilt. "
                "Fluide, Werkstoffe und Randbedingungen bleiben erhalten; zurückgeholte Teile bekommen den "
                "vorgeschlagenen Werkstoff.\n\nJetzt neu zerlegen?", QMessageBox.Yes | QMessageBox.No)
            reanalyze = answer == QMessageBox.Yes
        if reanalyze:
            self.start_analysis()
        return True

    def start_analysis(self) -> None:
        if self.project is None or not self.project.step_file or self._busy():
            return
        from cfd_studio.geometry.cht_geometry import analyze_assembly_process
        from cfd_studio.solver.openfoam_manager import Cancelled
        from cfd_studio.solver.openfoam_manager import CaseRunner, LocalBackend

        p = self.project
        p.symmetry = self.symmetry.currentData()
        p.ignore = [w.strip() for w in self.ignore.text().split(";") if w.strip()]
        p.porous = [w.strip() for w in self.porous_edit.text().split(";") if w.strip()]
        self._carry = None
        if self.geo is not None and self.fluid_table.columnCount():      # Einstellungen gehen mit (setup_carry)
            try:
                p.setup = self.current_setup().to_dict()
                self._carry = self.geo
            except Exception:  # noqa: BLE001 – Tabellen unvollständig: Vorschlag des Programms
                self._carry = None
        elif getattr(self, "_previous_model", None):        # neues Modell eingelesen: Eingaben übertragen
            previous = self._previous_model
            self._carry = previous["geo"]
            p.setup, p.simulations = previous["setup"], copy.deepcopy(previous["simulations"])
        if self._carry is None:
            p.setup = None
        p.save()
        self._check_error = ""
        self._analyzed_inputs = self._geometry_inputs()
        sym = cp.SYMMETRY_CHOICES[p.symmetry][1]
        step, out, ignore, porous = p.step_path(), p.geometry_dir(), tuple(p.ignore), tuple(p.porous)
        lids, discs = tuple(p.lids), tuple(p.discs)

        def job(runner, on_line):
            try:
                return analyze_assembly_process(step, out, ignore=ignore, symmetry=sym, porous=porous, lids=lids,
                                                discs=discs,
                                                progress=lambda s: self._stage_line.emit(s)
                                                if s.startswith("@@") else on_line(f"CFD Studio: {s}\n"),
                                                cancelled=runner._cancelled.is_set)
            except InterruptedError as exc:
                raise Cancelled(str(exc)) from None

        self.log.appendPlainText(f"Baugruppe {step.name} wird zerlegt …")
        if self.geo is None and self.preview is None:
            self.view3d.clear("Modell wird geladen …")
            self.start_preview()
        elif self.geo is None:
            self.show_preview()
        self._describe_geometry()
        self._refresh_tree()
        self.stage_changed.emit("Baugruppe wird zerlegt …")
        self._start("analyze", job, CaseRunner(LocalBackend()))

    def _hardware(self):
        """Hardware des Rechensystems (bei WSL2: Grenzen der VM) oder None."""
        from cfd_studio.core import resource_manager as rm

        try:
            backend = self.backend_factory(self.settings) if self.backend_factory else None
            dist = getattr(backend, "distribution", None)
            return rm.detect_wsl_hardware(dist) if dist else rm.detect_local_hardware()
        except Exception:  # noqa: BLE001 – Prüfung ist Zusatz
            return None

    def memory_ok(self, cells: int | None, what: str = "Das neue Netz") -> bool:
        """Vor dem Vernetzen: reicht der Arbeitsspeicher? Bei knappem Speicher nachfragen."""
        from cfd_studio.core import resource_manager as rm

        if not cells:
            return True
        hw = self._hardware()
        if hw is None or not hw.memory_total_gb:
            return True
        need = rm.estimate_memory_gb(cells, self.processes.value())
        if need <= 0.8 * hw.memory_total_gb:
            return True
        answer = QMessageBox.question(
            self, "CFD Studio",
            f"{what} hat geschätzt {cells / 1e6:.1f} Mio. Zellen und braucht beim Vernetzen etwa {need:.0f} GB "
            f"Arbeitsspeicher – verfügbar sind {hw.memory_total_gb:.0f} GB"
            + (" (WSL2)" if getattr(self.backend_factory(self.settings), "distribution", None) else "") + ".\n\n"
            "Reicht der Speicher nicht, bricht snappyHexMesh nach langer Zeit ab. Abhilfe: Grundzelle größer, "
            "Halbmodell, oder bei WSL2 die WSL-Speichergrenze in %UserProfile%\\.wslconfig anheben "
            "(memory=…).\n\nTrotzdem vernetzen?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return answer == QMessageBox.Yes

    def boundary_problems(self, setup: ChtSetup | None = None) -> list[str]:
        """Fehlende Randbedingungen (Einlass/Auslass je Fluid) – ohne sie lässt sich nicht rechnen."""
        from cfd_studio.solver.cht_case import setup_problems, wall_face_problems

        setup = setup or self.current_setup()
        walls = wall_face_problems(self.geo, setup) if self.geo is not None else []
        return setup_problems(setup) + [text for _wall, text, fatal in walls if fatal]

    def _boundaries_ok(self, setup: ChtSetup | None = None) -> bool:
        """Vor dem Rechnen prüfen; sonst Meldung und Seite „Fluide“ öffnen."""
        problems = self.boundary_problems(setup)
        if not problems:
            return True
        QMessageBox.warning(self, "CFD Studio", "Randbedingungen fehlen oder passen nicht:\n\n• "
                            + "\n• ".join(problems)
                            + "\n\nBitte unter „Randbedingungen“ wählen.")
        self.select_page("fluids")
        return False

    def start_mesh(self, then_run: bool = False) -> None:
        if self.geo is None or self._busy():
            return
        from cfd_studio.core.cht_workflow import estimate_cells, run_mesh

        setup = self.current_setup()
        if not self.memory_ok(estimate_cells(self.project.mesh_dir(), setup) or self.estimated_cells()):
            return
        runner = self._runner()
        if runner is None:
            return
        self.project.setup = setup.to_dict()
        self.project.mesh_signature = ""      # das alte Netz wird gleich ersetzt, auch wenn abgebrochen wird
        self.project.save()
        geo, gdir, mdir = self.geo, self.project.geometry_dir(), self.project.mesh_dir()

        def job(r, on_line):
            cells = run_mesh(geo, gdir, setup, mdir, r, on_line)
            return {"cells": cells, "signature": self._mesh_signature(setup), "then_run": then_run}

        self.stage_changed.emit("Netz wird erzeugt …")
        self._start("mesh", job, runner)

    def _meshed(self, region: str) -> bool:
        """Gibt es im Netz des Projekts diesen Bereich?"""
        return self.project.path is not None and (self.project.mesh_dir() / "constant" / region).is_dir()

    @staticmethod
    def _mesh_signature(setup: ChtSetup) -> str:
        d = {"cell": setup.cell_size, "level": setup.surface_level, "stretch": setup.axial_stretch,
             **({"layers": [setup.layers, setup.layer_expansion, setup.layer_final]} if setup.layers else {}),
             **({"local": [asdict(m) for m in setup.local_meshes]} if setup.local_meshes else {}),
             "zones": sorted((s.name, tuple(s.bodies)) for s in setup.solids) + sorted((f.name, f.key) for f in setup.fluids)}
        return json.dumps(d, sort_keys=True)

    def start_run(self, remesh: bool = False) -> None:
        """Rechnung ohne Rückfrage starten; ein fehlendes oder veraltetes Netz entsteht vorher (``remesh``: immer)."""
        if self.geo is None or self._busy():
            return
        setup = self.current_setup()
        if not self._boundaries_ok(setup):
            return
        if (remesh or self.project.mesh_signature != self._mesh_signature(setup)
                or not self.project.mesh_dir().exists()):
            self.start_mesh(then_run=True)
            return
        runner = self._runner()
        if runner is None:
            return
        from cfd_studio.core.cht_workflow import openfoam_start_values, run_cht, run_cht_openfoam

        self.project.setup = setup.to_dict()
        # Strömung des letzten Laufs wiederverwenden, wenn sich nur Wärmeübertragung/Werkstoffe ändern
        from cfd_studio.core.cht_workflow import reuse_candidate

        reuse = reuse_candidate(self.project.runs_dir(), self.project.runs, setup)
        run_dir = self.project.new_run_dir()
        self.project.save()
        geo, gdir, mdir = self.geo, self.project.geometry_dir(), self.project.mesh_dir()
        n = self.processes.value()

        use_of = self.solver.currentData() == "openfoam"

        init = None
        if setup.map_previous:                  # Startwerte aus dem letzten Lauf (auch vom vorherigen Netz)
            from cfd_studio.core.cht_workflow import mapping_source

            init = mapping_source(self.project.runs_dir(), self.project.runs, setup, exclude=run_dir)

        def job(r, on_line):
            if setup.map_previous and init is None and on_line:
                on_line("CFD Studio: kein passender früherer Lauf (andere Bereiche oder noch keiner) – "
                        "Rechnung startet mit normalen Startwerten.\n")
            if use_of:
                start = openfoam_start_values(geo, gdir, setup, mdir, run_dir, r, on_line, n, init)
                return run_cht_openfoam(geo, setup, mdir, run_dir, r, on_line, n_processes=n, init_from=start)
            return run_cht(geo, gdir, setup, mdir, run_dir, r, on_line, n_processes=n, reuse_dir=reuse,
                           map_from=init)

        self._run_name = run_dir.name
        self._live = {"run_dir": run_dir, "setup": setup, "openfoam": use_of}
        self.stage_changed.emit("Berechnung läuft …")
        self._start("run", job, runner)

    def _on_finished(self, result) -> None:
        kind = self.job_kind
        self.last_result = result
        if kind == "analyze":
            self.geo = result
            self._end("Baugruppe zerlegt – Fluide und Werkstoffe prüfen")
            self.log.appendPlainText("Tipp: Rechtsklick auf „Geometrie“ oder „Fluid-Teilgebiete“ → „Vorlage anwenden …“ "
                                     "übernimmt Fluide, Werkstoffe und Einstellungen z. B. aus der Vorlage "
                                     "„Abgas-Wärmetauscher“.")
            pending = getattr(self, "_pending_setup", None)
            self._pending_setup = None
            old_geo, self._carry = getattr(self, "_carry", None), None
            self._previous_model = None
            try:
                if callable(pending):                    # externe Strömung: Vorgaben aus der Zerlegung
                    pending = pending(self.geo)
                if not pending and old_geo is not None and self.project.setup:
                    self._fill_tables(self._carried(ChtSetup.from_dict(self.project.setup), old_geo))
                else:
                    self._whole_again = False
                    self._fill_tables(ChtSetup.from_dict(pending) if pending else self._initial_setup())
            except Exception as exc:  # noqa: BLE001 – Vorgaben passen nicht zur Zerlegung: Vorschlag verwenden
                self.log.appendPlainText(f"Einstellungen passen nicht zur Baugruppe ({exc}) – Vorschlag des Programms "
                                         "übernommen, bitte Fluide und Werkstoffe prüfen.")
                self._fill_tables(default_setup(self.geo, with_boundaries=False))
            self.project.setup = self.current_setup().to_dict()
            self.project.save()
            self._save_geometry_inputs(self._analyzed_inputs)
            self._fill_part_tree()
            self._describe_geometry()
            self._show_geometry()
            self._refresh_tree()
            self.select_page("fluids")
            self.step_done.emit("input")
            self.project_changed.emit()
        elif kind == "mesh":
            self.project.mesh_signature = result["signature"]
            self.project.save()
            cells = result["cells"]
            self.log.appendPlainText("Netz: " + ", ".join(f"{k} {v:,}".replace(",", ".") for k, v in cells.items()))
            self._end(f"Netz erzeugt: {sum(cells.values()):,} Zellen".replace(",", "."))
            self._fill_mesh_table()
            self._refresh_tree()
            self.step_done.emit("run")
            if result.get("then_run"):
                self.start_run()
                if self.thread is None:            # nicht gestartet (Meldung kam schon)
                    self._after_run = None
        elif kind == "run":
            self._end("Berechnung fertig")
            self._refresh_tree()
            self._run_finished()
        elif kind == "selftest":
            from cfd_studio.core.selftest import report_text

            self._end("Selbsttest fertig")
            text = report_text(result)
            self.log.appendPlainText(text)
            (QMessageBox.information if "Alles OK" in text else QMessageBox.warning)(
                self, "CFD Studio – Selbsttest", text)
        elif kind == "check":
            self._end("Netzqualität geprüft")
            self._fill_mesh_table()
            self.select_page("mesh")
        elif kind == "meshstudy":
            self._end("Netzstudie fertig")
            self.project.save()
            self._refresh_tree()
            self.show_mesh_study(self._mesh_study_name)
        elif kind == "fem":
            self._fem_finished(result)
        elif kind == "casestudy":
            self._end("Fallstudie fertig")
            self.project.save()
            self._refresh_tree()
            self.show_case_study(self._case_study_name)
        elif kind == "study":
            self._end("Parameterstudie fertig")
            self.project.save()
            self._refresh_tree()
            self.show_study(self._study_name)

    def _restore_previous_model(self) -> None:
        """Das neu eingelesene Modell ließ sich nicht zerlegen: mit dem bisherigen weiterarbeiten."""
        previous, self._previous_model, self._carry = getattr(self, "_previous_model", None), None, None
        self._whole_again = False
        if not previous or self.project is None:
            return
        for key in ("step_file", "setup", "simulations", "mesh_signature", "discs", "symmetry"):
            setattr(self.project, key, previous[key])
        backup = Path(previous["files"].name)
        try:
            if (backup / "modell.step").is_file():
                shutil.copy2(backup / "modell.step", self.project.step_path())
            if (backup / "geometrie").is_dir():
                shutil.copytree(backup / "geometrie", self.project.geometry_dir(), dirs_exist_ok=True)
        except OSError as exc:
            self.log.appendPlainText(f"Das bisherige Modell ließ sich nicht vollständig zurückholen: {exc}")
        self.project.save()
        self.geo = previous["geo"]
        self._load_into_ui()
        self._show_geometry()
        self.log.appendPlainText("Das bisherige Modell und seine Einstellungen gelten weiter.")

    def _on_cancelled(self) -> None:
        self._end("Abgebrochen")
        if self.job_kind == "analyze":
            self._restore_previous_model()
            self._describe_geometry()
            if self.geo is None and self.preview is None and not self._preview_running:
                self.view3d.clear("Prüfung abgebrochen. „Geometrie prüfen“ startet sie neu.")

    def _on_failed(self, message: str) -> None:
        from cfd_studio.core.cht_workflow import of_resume_state

        kind = self.job_kind
        self._fail_text = message
        self._end("Fehlgeschlagen")
        if kind == "analyze":                          # Klartext auf der Seite, das Modell bleibt sichtbar
            self._restore_previous_model()
            message = re.sub(r"^(?:\w*(?:Error|Exception): )+", "", message.strip())
            self._check_error = message
            self.log.appendPlainText(f"Geometrie prüfen: {message}")
            if self.preview is not None:
                self.show_preview()
            self.select_page("geometry")
            self.open_page("Geometrie prüfen", self._icon("geometry"))
            self._describe_geometry()
            return
        if kind == "run" and getattr(self, "_run_name", None) and self.project is not None and of_resume_state(
                self.project.runs_dir() / self._run_name):
            message += ("\n\nDer Zwischenstand ist gespeichert: Rechtsklick auf „Rechensteuerung“ → "
                        "„Abgebrochene OpenFOAM-Rechnung fortsetzen …“ rechnet ab dort weiter.")
        QMessageBox.critical(self, "CFD Studio", message)

    # ------------------------------------------------------------- Ergebnisse
    def _run_data(self, name: str) -> tuple[dict, dict] | None:
        """(Zusammenfassung, abgeleitete Kennwerte) eines Laufs; Kennwerte werden zwischengespeichert."""
        from cfd_studio.core.cht_workflow import RESULT_FILE, read_cht
        from cfd_studio.postprocessing import cht_results

        run_dir = self.project.runs_dir() / name
        s = read_cht(run_dir)
        if s is None:
            return None
        f = run_dir / RESULT_FILE
        key = (str(run_dir), f.stat().st_mtime if f.exists() else 0.0)
        if key not in self._derived_cache:
            sym = self.geo is not None and bool(self.geo.symmetry)
            self._derived_cache[key] = cht_results.evaluate(run_dir, s, symmetry=sym)
        d = self._derived_cache[key]
        s["goals"] = eg.with_equations(s.get("goals"), self.equations)       # Formeln von jetzt, auch für alte Läufe
        d["reference"] = dict(getattr(self.project, "references", None) or {})     # aktuell, nicht zwischengespeichert
        return s, d

    def show_mesh_preview(self) -> None:
        """Grundnetz und Verfeinerung an den Flächen in einem Schnitt, ohne zu vernetzen."""
        from cfd_studio.ui.mesh_preview_dialog import MeshPreviewDialog

        if self.geo is None:
            QMessageBox.information(self, "CFD Studio", "Zuerst eine Geometrie importieren.")
            return
        try:
            setup = self.current_setup()
        except Exception as exc:  # noqa: BLE001 – Eingaben unvollständig
            QMessageBox.information(self, "CFD Studio", f"Die Einstellungen sind noch unvollständig: {exc}")
            return
        self.mesh_preview_window = MeshPreviewDialog(self.geo, setup, self.project.geometry_dir() / self.geo.surface,
                                                     self)
        self.mesh_preview_window.show()

    def show_heat_flow_diagram(self) -> None:
        """Wärmeflussdiagramm des angezeigten Laufs."""
        from cfd_studio.core.cht_workflow import read_cht
        from cfd_studio.ui.heat_flow_dialog import HeatFlowDialog

        s = None if self.project is None or not self.current_run else read_cht(self.project.runs_dir() / self.current_run)
        if s is None:
            QMessageBox.information(self, "CFD Studio", "Zuerst ein Ergebnis öffnen.")
            return
        self.heat_flow_window = HeatFlowDialog(s, self.current_run, bool(self.geo and self.geo.symmetry), self)
        self.heat_flow_window.show()

    def _is_external_setup(self) -> bool:
        fluids = (self.project.setup or {}).get("fluids", []) if self.project is not None else []
        return any(f.get("inlet") == "Anstroemung" for f in fluids)

    def _default_to_velocity(self) -> None:
        """Externe Strömung: beim ersten Ansehen die Geschwindigkeit statt der Temperatur zeigen."""
        if getattr(self, "_velocity_chosen_for", None) == self.project.path:
            return
        self._velocity_chosen_for = self.project.path
        self.field_combo.blockSignals(True)
        self.field_combo.setCurrentIndex(self.field_combo.findData("U_mag"))
        self.field_combo.blockSignals(False)

    def show_run(self, name: str) -> None:
        from cfd_studio.postprocessing import cht_results

        data = self._run_data(name)
        if data is None:
            return
        s, d = data
        if any(f.get("inlet") == "Anstroemung" for f in (s.get("setup") or {}).get("fluids", [])):
            self._default_to_velocity()
        self.current_run = name
        self.result_rows = cht_results.result_rows(s, d)
        self._fill_result_table(self.result_rows)
        self._show_run_view()
        x = d.get("exchanger") or {}
        half = self.geo is not None and bool(self.geo.symmetry)
        parts = [f"<b>{name}</b>"]
        if x:
            parts.append(f"Übertragener Wärmestrom {x['heat_flow']:.1f} W"
                         + (f" (Halbmodell; ganzes Bauteil {x['heat_flow_full']:.0f} W)" if half else ""))
            if x.get("kA"):
                parts.append(f"kA = {x['kA']:.2f} W/K, ε = {x.get('effectiveness') or 0:.3f}")
        if d.get("solids"):
            hot = max(d["solids"].items(), key=lambda kv: kv[1]["temperature_max"])
            parts.append(f"Heißester Festkörper: {hot[0]} bis {hot[1]['temperature_max']:.0f} °C")
        parts.append(f"Rechenzeit {s.get('wall_time_s', 0):.0f} s")
        if d.get("notes"):
            parts.append(f"<span style='color:#b3261e'>{len(d['notes'])} Hinweis(e) – siehe Tabelle</span>")
        from cfd_studio.core.units import convert_text

        self.run_label.setText(convert_text("<br>".join(parts)))
        from cfd_studio.postprocessing.report_images import list_images

        n_img = len(list_images(self.project.runs_dir() / name))
        self.images_btn.setText(f"Bilder für den Bericht ({n_img}) …" if n_img else "Bilder für den Bericht …")
        self.select_page("results")
        if s.get("transient"):                 # Störfall: gleich den Zeitverlauf zeigen
            self._select_center_tab("Zeitverlauf")
            self.show_transient()
        else:
            self.center.setCurrentWidget(self.results)
        self.stage_changed.emit(f"Ergebnis {name}")
        self.step_done.emit("results")
        self.state_changed.emit()

    def _fill_result_table(self, rows) -> None:
        from PySide6.QtGui import QBrush, QColor, QFont

        from cfd_studio.core.units import convert_rows

        rows = convert_rows(rows)
        out, last = [], None
        for sec, label, value, note in rows:
            if sec != last:
                out.append((sec, None, None))
                last = sec
            out.append((label, value, note))
        t = self.results
        t.clearSpans()
        t.setRowCount(len(out))
        bold = QFont()
        bold.setBold(True)
        for i, (a, b, c) in enumerate(out):
            if b is None:                     # Abschnittsüberschrift
                item = QTableWidgetItem(a)
                item.setFont(bold)
                item.setBackground(QBrush(QColor("#e8edf2")))
                t.setItem(i, 0, item)
                for j in (1, 2):
                    t.setItem(i, j, QTableWidgetItem(""))
                t.setSpan(i, 0, 1, 3)
                continue
            if a == "⚠":                     # Hinweis über Wert und Bemerkung (Marke „⚠“ nur in den Daten)
                for j, v in enumerate(("Hinweis", _decimal_comma(b), "")):
                    item = QTableWidgetItem(v)
                    if j == 0:
                        item.setIcon(status_icon(None))
                    item.setForeground(QBrush(QColor("#b3261e")))
                    item.setToolTip(b)
                    t.setItem(i, j, item)
                t.setSpan(i, 1, 1, 2)
                continue
            colour = {"in Ordnung": "#2e7d32", "prüfen": "#e65100", "nicht belastbar": "#b3261e"}.get(b)
            b, c = _decimal_comma(b), _decimal_comma(c)          # Anzeige mit Dezimalkomma
            if colour is not None:            # Ergebnisqualität farbig
                for j, v in enumerate((a, b, c)):
                    item = QTableWidgetItem(v)
                    if j == 1:
                        item.setForeground(QBrush(QColor(colour)))
                        item.setFont(bold)
                    item.setToolTip(c)
                    t.setItem(i, j, item)
                continue
            for j, v in enumerate((a, b, c)):
                t.setItem(i, j, QTableWidgetItem(v))

    def _show_run_view(self) -> None:
        """3D-Darstellung des aktuellen Laufs nach Auswahl auf der Ergebnisseite."""
        from cfd_studio.postprocessing.features import ResultFeature

        self._loaded_run = self._loaded_names = None  # Schnellansicht lädt eigene Bereiche
        name = self.current_run
        data = self._run_data(name) if name else None
        if data is None:
            return
        s, d = data
        run_dir = self.project.runs_dir() / name
        fluid_dirs = [run_dir / n for n in s["fluids"]]
        dens = [f["density"] for f in s["fluids"].values()]
        solid_dirs = [run_dir / n for n in d.get("solids", {}) if (run_dir / n / "0" / "T").exists()]
        view = self.view_combo.currentData()
        if view == "dew":
            self._show_dew_view(run_dir, s, d)
            return
        if view == "yplus":
            self._show_yplus_view(run_dir, s)
            return
        if view == "solid_surface" and solid_dirs:
            dirs, rhos = solid_dirs, [None] * len(solid_dirs)
            feats = [ResultFeature("surface", "Festkörper Temperatur", params={"field": "T", "opacity": 1.0})]
            caption = "Festkörperoberflächen – Temperatur"
        elif view == "streamlines":
            dirs, rhos = fluid_dirs, dens
            feats = [ResultFeature("trajectories", "Stromlinien",
                                   params={"field": self.field_combo.currentData() or "T", "count": 80,
                                           "own_scales": self.own_scales.isChecked()})]
            caption = f"Stromlinien, gefärbt nach {self.field_combo.currentText()}"
        elif view == "wall_flux":
            dirs, rhos = fluid_dirs, dens
            feats = [ResultFeature("surface", "Wandwärmestromdichte",
                                   params={"field": "wallHeatFlux", "opacity": 1.0})]
            caption = "Wandwärmestromdichte (+ = ins Fluid)"
        else:
            dirs, rhos = fluid_dirs + solid_dirs, dens + [None] * len(solid_dirs)
            params = {"field": self.field_combo.currentData() or "T", "own_scales": self.own_scales.isChecked()}
            if self.geo is not None and self.geo.symmetry:     # Halbmodell: Schnitt an der Symmetrieebene
                axis, side = self.geo.symmetry
                pos = self.cut_pos.value() / 100.0
                params.update(orientation=axis, position=(0.998 if side < 0 else 0.002) if pos == 0.5 else pos)
            else:
                params.update(position=self.cut_pos.value() / 100.0)
            feats = [ResultFeature("cut", f"{self.field_combo.currentText()} Längsschnitt", params=params)]
            caption = f"{self.field_combo.currentText()} im Längsschnitt"
        self.view3d.features = feats
        if self.view3d.load_many(dirs, rhos):
            x = d.get("exchanger") or {}
            self.view3d.set_caption(f"{self.run_title(name, s)} · {caption}"
                                    + (f" · {x['heat_flow']:.0f} W" if x and not s.get("diverged") else ""))
            if view == "cut":   # senkrecht auf den Längsschnitt schauen (Schnittebene ⟂ kleinste Ausdehnung)
                # Ebene und Kamera aus denselben Maßen (alle Bereiche): sonst kann die Kamera bei fast gleich
                # breiten Richtungen (Rohr) genau auf die Kante der Ebene schauen und der Schnitt bleibt unsichtbar
                datas = [self.view3d.data] + list(self.view3d.extra_data or [])
                allb = np.array([dd.internal.bounds for dd in datas]).reshape(len(datas), 3, 2)
                ext = allb[:, :, 1].max(axis=0) - allb[:, :, 0].min(axis=0)
                normal_axis = ("xyz".index(self.geo.symmetry[0]) if self.geo is not None and self.geo.symmetry
                               else int(np.argmin(ext)))
                if feats[0].params.get("orientation") in (None, "long"):
                    feats[0].params["orientation"] = "xyz"[normal_axis]
                    self.view3d.set_features(feats)
                self.view3d.view_along(normal_axis)
            else:
                self.view3d.set_camera("iso")

    def _show_yplus_view(self, run_dir: Path, s: dict) -> None:
        """Fluidwände nach y⁺ gefärbt (logarithmisch); Übergangsbereich 5 … 30 gut erkennbar."""
        from scipy.spatial import cKDTree

        from cfd_studio.postprocessing import cht_results
        from cfd_studio.postprocessing import visualization as vis

        walls = []
        for name, f in s.get("fluids", {}).items():
            yp = cht_results.wall_yplus(run_dir, name)
            if yp is None:
                continue
            try:
                data = vis.load_case_result(run_dir / name, f["density"])
            except Exception:  # noqa: BLE001
                continue
            if data.wall is None or data.wall.n_cells == 0:
                continue
            w = data.wall.copy()
            _d, idx = cKDTree(yp[2]).query(np.asarray(w.cell_centers().points))
            w.cell_data["y+"] = np.maximum(yp[1][idx], 1e-3)
            walls.append(w)
        if not walls:
            self.view3d.clear("y⁺ nicht verfügbar (nur mit dem CFD-Studio-Löser).")
            return

        def scene(p):
            p.clear()
            p.set_background("white")
            for i, w in enumerate(walls):
                p.add_mesh(w, scalars="y+", preference="cell", cmap="solidworks", log_scale=True, clim=(0.5, 300.0),
                           show_scalar_bar=i == 0,
                           scalar_bar_args={"title": "y+ [-]", "color": "black", "vertical": True,
                                            "position_x": 0.88, "position_y": 0.15, "height": 0.7})
            p.view_isometric()
            p.reset_camera()

        stats = cht_results.yplus_statistics(run_dir, s)
        info = ", ".join(f"{x['fluid']}: Mittel {x['mean']:.3g}" for x in stats)
        title = f"Wand y⁺ ({info})"
        self.view3d.show_scene(scene, title)
        self.view3d.set_caption(title)

    def _show_dew_view(self, run_dir: Path, s: dict, d: dict) -> None:
        """Gasseitige Wände: Temperatur, Flächen unter dem Taupunkt blau."""
        from cfd_studio.postprocessing import visualization as vis

        dew = d.get("dew") or {}
        if not dew:
            self.view3d.clear("Kein Taupunkt: beim Gas unter „Fluide“ einen Brennstoff wählen.")
            return
        walls = []
        for name, dd in dew.items():
            try:
                data = vis.load_case_result(run_dir / name, s["fluids"][name]["density"])
            except Exception:  # noqa: BLE001
                continue
            if data.wall is not None and "T" in data.wall.cell_data:
                walls.append((name, data.wall, dd["dew_point"]))
        if not walls:
            self.view3d.clear("Wandtemperaturen des Gases nicht verfügbar.")
            return
        t_lo = min(float(np.min(w.cell_data["T"])) for _, w, _ in walls)
        t_hi = max(float(np.max(w.cell_data["T"])) for _, w, _ in walls)

        def scene(p):
            p.clear()
            p.set_background("white")
            first = True
            from cfd_studio.postprocessing.features import _conv, display_conversion

            cv = display_conversion("T") or (1.0, 0.0, "°C")
            for _name, w, t_dew in walls:
                p.add_mesh(_conv(w, "T"), scalars="T", preference="cell", cmap="inferno",
                           clim=(t_lo + cv[1], max(t_hi, t_lo + 1e-6) + cv[1]),
                           opacity=0.85, show_scalar_bar=first,
                           scalar_bar_args={"title": f"Wandtemperatur [{cv[2]}]", "color": "black", "vertical": True,
                                            "position_x": 0.88, "position_y": 0.15, "height": 0.7})
                first = False
                cold = w.extract_cells(np.nonzero(np.asarray(w.cell_data["T"]) < t_dew)[0])
                if cold.n_cells:
                    p.add_mesh(cold, color="#1f77ff", opacity=1.0, show_scalar_bar=False)
            p.view_isometric()
            p.reset_camera()

        info = ", ".join(f"{n}: Taupunkt {dd['dew_point']:.0f} °C, {dd.get('fraction_below', 0) * 100:.0f} % der Wand "
                         f"darunter" for n, dd in dew.items())
        from cfd_studio.core.units import convert_text

        title = convert_text(f"Taupunkt – blau: Kondensat ({info})")
        self.view3d.show_scene(scene, title)
        self.view3d.set_caption(title)

    def export_paraview(self, open_folder: bool = True) -> Path | None:
        """Angezeigten Lauf für ParaView speichern (``<Lauf>/paraview/<Lauf>.vtm``) und den Ordner öffnen."""
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices, QGuiApplication

        from cfd_studio.postprocessing.paraview_export import export_run

        name = self.current_run or (self.project.runs_of()[-1] if self.project and self.project.runs_of() else None)
        if name is None:
            QMessageBox.information(self, "CFD Studio", "Es gibt noch keinen gerechneten Lauf.")
            return None
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            vtm = export_run(self.project.runs_dir() / name,
                             self.geo.symmetry if self.geo is not None and self.geo.symmetry else None)
        except Exception as exc:  # noqa: BLE001
            QGuiApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "CFD Studio", f"Export für ParaView nicht möglich:\n{exc}")
            return None
        QGuiApplication.restoreOverrideCursor()
        self.log.appendPlainText(f"Für ParaView gespeichert: {vtm} – in ParaView mit „File > Open“ öffnen "
                                 "(Hinweise in LIESMICH.txt daneben)")
        if open_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(vtm.parent)))
        return vtm

    def export_excel(self, path: Path | None = None) -> Path | None:
        """Ergebnisse, Ergebnisparameter und Zielgrößen des angezeigten Laufs als Excel-Datei."""
        from cfd_studio.core.units import convert_rows
        from cfd_studio.ui import result_export

        sheets = []
        if self.result_rows and self.current_run:
            sheets = [("Ergebnisse", ["Abschnitt", "Größe", "Wert", "Bemerkung"], convert_rows(self.result_rows)),
                      *result_export.parameter_sheet(self.features(), self.view3d.parameter_context()),
                      *result_export.goal_sheet(self._run_goals())]
        default = self.project.runs_dir() / (self.current_run or "") / "ergebnisse.xlsx" if self.project else ""
        out = result_export.save_excel(self, sheets, default, path)
        if out:
            self.stage_changed.emit(f"Exportiert: {out.name}")
        return out

    def particle_study_dialog(self):
        """Partikelstudie zum gezeigten Lauf (``None``: kein Strömungsergebnis geladen)."""
        from cfd_studio.ui.particle_study_dialog import ParticleStudyDialog

        if self.view3d.data is None:
            return None
        data = self._run_data(self.current_run) if self.current_run else None
        solver = [(name, f["particles"]) for name, f in ((data[0].get("fluids") or {}) if data else {}).items()
                  if f.get("particles")]
        return ParticleStudyDialog([self.view3d.data] + list(self.view3d.extra_data), self.view3d.parameter_context(),
                                   self.features(), solver, self)

    def open_particle_study(self) -> None:
        dlg = self.particle_study_dialog()
        if dlg is None:
            QMessageBox.information(self, "Partikelstudie", "Zuerst einen Lauf unter „Ergebnisse“ anzeigen.")
        else:
            dlg.exec()

    def export_results(self, path: Path | None = None) -> Path | None:
        """Ergebnistabelle des angezeigten Laufs als CSV (öffnet in Excel)."""
        from cfd_studio.postprocessing import cht_results

        if not self.result_rows:
            QMessageBox.information(self, "CFD Studio", "Zuerst einen Lauf unter „Ergebnisse“ anzeigen.")
            return None
        if path is None:
            default = self.project.runs_dir() / self.current_run / "ergebnisse.csv"
            name, _ = QFileDialog.getSaveFileName(self, "Ergebnisse exportieren", str(default), "CSV (*.csv)")
            if not name:
                return None
            path = Path(name)
        from cfd_studio.core.units import convert_rows

        out = cht_results.export_csv(path, convert_rows(self.result_rows))
        self.stage_changed.emit(f"Exportiert: {out.name}")
        return out

    def _build_profile_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.profile_figure = None
        self.profile_canvas = None
        try:
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            from matplotlib.figure import Figure

            self.profile_figure = Figure(figsize=(8, 4.5), dpi=100)
            self.profile_canvas = FigureCanvasQTAgg(self.profile_figure)
            lay.addWidget(self.profile_canvas, 1)
        except ImportError:
            lay.addWidget(QLabel("Diagramme benötigen matplotlib."))
        row = QHBoxLayout()
        self.profile_note = info_label("Mischtemperatur der Fluide (gewichtet mit der Strömung durch die Scheibe) "
                                       "und Temperatur der Festkörper in Scheiben entlang der längsten Achse.")
        row.addWidget(self.profile_note, 1)
        b = QPushButton("Verlauf exportieren (CSV) …")
        b.clicked.connect(lambda: self.export_profile())
        row.addWidget(b)
        bl = QPushButton("Eigene Linie …")
        bl.setToolTip("Werte entlang einer frei gewählten Strecke durch Fluide und Festkörper (XY-Diagramm)")
        bl.clicked.connect(lambda: self.line_plot())
        row.addWidget(bl)
        lay.addLayout(row)
        self._profiles: dict = {}
        return w

    def _on_center_tab(self, index: int) -> None:
        if self.center.tabText(index) == "Temperaturverlauf":
            self.show_profile()
        elif self.center.tabText(index) == "Maximaltemperaturen":
            self.show_max_temperatures()
        elif self.center.tabText(index) == "Flächen":
            self.show_surfaces()
        elif self.center.tabText(index) == "Konvergenz":
            self.show_convergence()
        elif self.center.tabText(index) == "Zielgrößen":
            self.show_goals()
        elif self.center.tabText(index) == "Wand y⁺":
            self.show_yplus()
        elif self.center.tabText(index) == "Zeitverlauf":
            self.show_transient()

    def _select_center_tab(self, text: str) -> None:
        for i in range(self.center.count()):
            if self.center.tabText(i) == text:
                self.center.setCurrentIndex(i)
                return

    def _build_yplus_tab(self) -> QWidget:
        from cfd_studio.postprocessing.cht_results import YPLUS_HEADER

        w = QWidget()
        lay = QVBoxLayout(w)
        self.yplus_table = QTableWidget(0, len(YPLUS_HEADER))
        self.yplus_table.setHorizontalHeaderLabels(list(YPLUS_HEADER))
        self.yplus_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.yplus_table.horizontalHeader().setStretchLastSection(True)
        self.yplus_table.verticalHeader().hide()
        lay.addWidget(self.yplus_table, 1)
        row = QHBoxLayout()
        b = QPushButton("y⁺ in 3D zeigen")
        b.clicked.connect(lambda: (self.view_combo.setCurrentIndex(self.view_combo.findData("yplus")),
                                   self.center.setCurrentWidget(self.view3d)))
        row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        lay.addWidget(info_label(
            "y⁺ = dimensionsloser Abstand der ersten Zelle von der Wand. y⁺ ≲ 5: Grenzschicht aufgelöst – der "
            "Wärmeübergang wird direkt berechnet (am genauesten). y⁺ 30 … 300: Wandfunktion, für erzwungene "
            "Konvektion gut geeignet. 5 … 30: Übergangsbereich – zulässig (Spalding-Wandgesetz), aber am "
            "ungenauesten. Abhilfe: unter „Netz“ Grenzschichtzellen (z. B. 3 … 5) einschalten oder die "
            "Verfeinerung an den Flächen erhöhen."))
        return w

    def show_yplus(self) -> None:
        from cfd_studio.postprocessing import cht_results

        self.yplus_table.setRowCount(0)
        data = self._run_data(self.current_run) if self.current_run else None
        if data is None:
            return
        s, _d = data
        rows = cht_results.yplus_rows(cht_results.yplus_statistics(self.project.runs_dir() / self.current_run, s))
        self.yplus_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for j, v in enumerate(r):
                item = QTableWidgetItem(v)
                item.setToolTip(v)
                self.yplus_table.setItem(i, j, item)

    def _build_goal_tab(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        left = QVBoxLayout()
        left.addWidget(QLabel("Anzeigen:"))
        self.goal_list = QListWidget()
        self.goal_list.setMaximumWidth(260)
        self.goal_list.itemChanged.connect(lambda _i: self._plot_goals())
        left.addWidget(self.goal_list, 1)
        bx = QPushButton("Zielgrößen exportieren (CSV) …")
        bx.clicked.connect(lambda: self.export_goals())
        left.addWidget(bx)
        lay.addLayout(left)
        self.goal_figure = None
        try:
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            from matplotlib.figure import Figure

            self.goal_figure = Figure(figsize=(8, 5), dpi=100)
            self.goal_canvas = FigureCanvasQTAgg(self.goal_figure)
            lay.addWidget(self.goal_canvas, 1)
        except ImportError:
            lay.addWidget(QLabel("Diagramme benötigen matplotlib."))
        return w

    def _run_goals(self) -> list[dict]:
        if self._live_goals is not None:           # laufende Rechnung: Verläufe bis jetzt
            return self._live_goals
        if not self.current_run:
            return []
        data = self._run_data(self.current_run)
        return eg.with_equations(data[0].get("goals"), self.equations) if data else []

    def show_goals(self) -> None:
        goals = self._run_goals()
        keep = {self.goal_list.item(i).text(): self.goal_list.item(i).checkState()
                for i in range(self.goal_list.count())}
        self.goal_list.blockSignals(True)
        self.goal_list.clear()
        for g in goals:
            it = QListWidgetItem(g["name"])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            default = Qt.Checked if g.get("history") else Qt.Unchecked
            it.setCheckState(keep.get(g["name"], default))
            if not g.get("history"):
                it.setToolTip("Endwert ohne Verlauf (Energierechnung)")
            self.goal_list.addItem(it)
        self.goal_list.blockSignals(False)
        self._plot_goals()

    def _plot_goals(self) -> None:
        from cfd_studio.postprocessing import cht_results

        if self.goal_figure is None:
            return
        sel = [self.goal_list.item(i).text() for i in range(self.goal_list.count())
               if self.goal_list.item(i).checkState() == Qt.Checked]
        cht_results.plot_goals(self._run_goals(), self.goal_figure, sel)
        self.goal_canvas.draw_idle()

    def export_goals(self, path: Path | None = None) -> Path | None:
        """Verläufe aller Zielgrößen als CSV (Iteration; Werte je Zielgröße)."""
        from cfd_studio.postprocessing import cht_results

        goals = [g for g in self._run_goals() if g.get("history")]
        if not goals:
            return None
        if path is None:
            default = self.project.runs_dir() / self.current_run / "zielgroessen.csv"
            name, _ = QFileDialog.getSaveFileName(self, "Zielgrößen exportieren", str(default), "CSV (*.csv)")
            if not name:
                return None
            path = Path(name)
        its = sorted({x for g in goals for x in g["history"][0]})
        cols = [dict(zip(*g["history"])) for g in goals]
        rows = [(f"{i:g}",) + tuple("" if i not in c else f"{c[i]:.6g}" for c in cols) for i in its]
        header = ("Iteration",) + tuple(f"{g['name']} [{g['unit']}]" for g in goals)
        return cht_results.export_csv(path, rows, header)

    def _build_conv_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.conv_figure = None
        try:
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            from matplotlib.figure import Figure

            self.conv_figure = Figure(figsize=(8, 5), dpi=100)
            self.conv_canvas = FigureCanvasQTAgg(self.conv_figure)
            lay.addWidget(self.conv_canvas, 1)
        except ImportError:
            lay.addWidget(QLabel("Diagramme benötigen matplotlib."))
        row = QHBoxLayout()
        row.addWidget(info_label("Residuen der Strömung je Fluid und Totaldruckverlust (Zielgröße) an den "
                                 "Zwischenständen. Konvergiert, wenn die Residuen klein sind oder Δp sich kaum "
                                 "noch ändert (< 1 %)."), 1)
        b = QPushButton("Berechnung fortsetzen …")
        b.clicked.connect(lambda: self.continue_run())
        row.addWidget(b)
        lay.addLayout(row)
        return w

    # ------------------------------------------------------- Parameterstudie
    def _build_study_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.study_label = QLabel("Noch keine Parameterstudie. Rechtsklick auf „Ergebnisse“ → "
                                  "„Parameterstudie …“.")
        self.study_label.setWordWrap(True)
        lay.addWidget(self.study_label)
        self.study_figure = None
        try:
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            from matplotlib.figure import Figure

            self.study_figure = Figure(figsize=(9, 3.6), dpi=100)
            self.study_canvas = FigureCanvasQTAgg(self.study_figure)
            lay.addWidget(self.study_canvas, 3)
        except ImportError:
            pass
        self.study_table = QTableWidget(0, 0)
        self.study_table.verticalHeader().hide()
        self.study_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        lay.addWidget(self.study_table, 2)
        row = QHBoxLayout()
        b = QPushButton("Neue Parameterstudie …")
        b.clicked.connect(lambda: self.start_study())
        row.addWidget(b)
        bx = QPushButton("Exportieren (CSV) …")
        bx.clicked.connect(lambda: self.export_study())
        row.addWidget(bx)
        self.pump_btn = QPushButton("Pumpen-/Gebläsekennlinie …")
        self.pump_btn.setToolTip("Bei einer Studie über den Massen-/Volumenstrom: Kennlinie aus dem Datenblatt "
                                 "eingeben → Betriebspunkt mit Wärmestrom und Austrittstemperaturen")
        self.pump_btn.clicked.connect(lambda: self.edit_pump())
        row.addWidget(self.pump_btn)
        row.addStretch()
        lay.addLayout(row)
        self._study_name = None
        return w

    # ---- Fallstudie: mehrere Parameter je Simulation, Kreuzprodukt/Liste/Optimierung -----------------------------
    def _build_case_tab(self) -> QWidget:
        w = QWidget()
        outer = QHBoxLayout(w)
        outer.setContentsMargins(4, 4, 4, 4)
        # links: gespeicherte Fallstudien (einzeln ansehen oder mehrere vergleichen)
        left = QVBoxLayout()
        left.addWidget(QLabel("<b>Gespeicherte Fallstudien</b>"))
        self.case_list = QListWidget()
        self.case_list.setSelectionMode(QListWidget.ExtendedSelection)
        self.case_list.setToolTip("Mehrere markieren (Strg/Umschalt) und „Markierte vergleichen“ drücken. "
                                  "Doppelklick zeigt eine Studie.")
        self.case_list.itemDoubleClicked.connect(lambda it: self.show_case_study(it.data(Qt.UserRole)))
        left.addWidget(self.case_list, 1)
        bs = QPushButton("Markierte anzeigen")
        bs.clicked.connect(lambda: self.show_case_study((self._selected_case_names() or [None])[0]))
        bc = QPushButton("Markierte vergleichen")
        bc.clicked.connect(lambda: self.compare_case_studies())
        b = QPushButton("Neue Fallstudie …")
        b.clicked.connect(lambda: self.start_case_study())
        bx = QPushButton("Exportieren (CSV) …")
        bx.clicked.connect(lambda: self.export_case_study())
        for btn in (bs, bc, b, bx):
            left.addWidget(btn)
        side = QWidget()
        side.setLayout(left)
        side.setFixedWidth(300)
        outer.addWidget(side)
        # rechts: Beschriftung, Diagramm, Tabelle
        right = QVBoxLayout()
        self.case_label = QLabel("Noch keine Fallstudie. Rechtsklick auf „Ergebnisse“ → „Fallstudie …“.")
        self.case_label.setWordWrap(True)
        right.addWidget(self.case_label)
        self.case_figure = None
        try:
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            from matplotlib.figure import Figure

            self.case_figure = Figure(figsize=(9, 3.0), dpi=100)
            self.case_canvas = FigureCanvasQTAgg(self.case_figure)
            self.case_canvas.setMinimumHeight(170)
            right.addWidget(self.case_canvas, 3)
        except ImportError:
            pass
        self.case_table_w = QTableWidget(0, 0)
        self.case_table_w.verticalHeader().hide()
        self.case_table_w.verticalHeader().setDefaultSectionSize(22)
        self.case_table_w.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        right.addWidget(self.case_table_w, 2)
        outer.addLayout(right, 1)
        self._case_study_name = None
        return w

    def refresh_case_list(self) -> None:
        """Liste der gespeicherten Fallstudien neu füllen (Name, Fälle, Ziel)."""
        from cfd_studio.core.cht_cases import CASES_FILE, CaseStudy

        keep = set(self._selected_case_names())
        self.case_list.clear()
        for name in self.case_studies():
            try:
                st = CaseStudy.load(self.project.runs_dir() / name / CASES_FILE)
                info = f"{len(st.cases)} Fälle"
                if st.objective:
                    info += f", Ziel: {st.objective.get('sense', '')} {st.objective.get('kpi', '')}"
            except Exception:  # noqa: BLE001 – beschädigte Datei: trotzdem listen
                info = "nicht lesbar"
            it = QListWidgetItem(f"{name} – {info}")
            it.setData(Qt.UserRole, name)
            self.case_list.addItem(it)
            it.setSelected(name in keep)

    def _selected_case_names(self) -> list[str]:
        return [it.data(Qt.UserRole) for it in self.case_list.selectedItems()]

    def compare_case_studies(self, names: list[str] | None = None) -> None:
        """Mehrere Fallstudien in einer Tabelle und einem Diagramm gegenüberstellen."""
        from cfd_studio.core import cht_cases as cc

        names = names if names is not None else self._selected_case_names()
        if len(names) < 2:
            QMessageBox.information(self, "CFD Studio", "Mindestens zwei Fallstudien in der Liste markieren.")
            return
        entries = []
        for n in names:
            study, sums = self._case_data(n)
            if sums:
                entries.append((n.replace("fall-", ""), study, sums))
        if len(entries) < 2:
            QMessageBox.information(self, "CFD Studio", "Die markierten Studien haben nicht genug Ergebnisse.")
            return
        self._case_study_name = None
        self._case_compare = entries
        self.case_label.setText("<b>Vergleich:</b> " + " · ".join(e[0] for e in entries))
        if self.case_figure is not None:
            cc.plot_compare(entries, self.case_figure)
            self.case_canvas.draw_idle()
        header, rows = cc.compare_table(entries)
        self._fill_case_table(header, rows)

    def _fill_case_table(self, header, rows) -> None:
        t = self.case_table_w
        t.setColumnCount(len(header))
        t.setHorizontalHeaderLabels(header)
        t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for j, v in enumerate(r):
                t.setItem(i, j, QTableWidgetItem("–" if v is None else (f"{v:.4g}" if isinstance(v, float) else str(v))))

    def case_studies(self) -> list[str]:
        from cfd_studio.core.cht_cases import CASES_FILE

        if self.project is None or not self.project.runs_dir().exists():
            return []
        return sorted(p.name for p in self.project.runs_dir().iterdir() if (p / CASES_FILE).exists())

    def start_case_study(self, spec: dict | None = None) -> bool:
        """Fallstudie starten. ``spec`` wie ``CaseStudyDialog.result_spec()`` (ohne Dialog, z. B. für Tests)."""
        if self.geo is None or self._busy():
            return False
        setup = self.current_setup()
        if not self._boundaries_ok(setup):
            return False
        if self.project.mesh_signature != self._mesh_signature(setup) or not self.project.mesh_dir().exists():
            QMessageBox.information(self, "CFD Studio", "Bitte zuerst das Netz erzeugen (oder einmal rechnen).")
            return False
        from cfd_studio.core import cht_cases as cc

        if spec is None:
            from cfd_studio.ui.case_study_dialog import CaseStudyDialog

            kpis = ["Wärmestrom [W]"] + [f"{f.name}: Δp [Pa]" for f in setup.fluids] \
                + [f"{f.name}: T aus [°C]" for f in setup.fluids] + ["Festkörper T max [°C]"]
            dlg = CaseStudyDialog(setup, kpis, self)
            if not dlg.exec():
                return False
            spec = dlg.result_spec()
        try:
            if spec["mode"] != "opt":
                cc.validate_cases(setup, spec["cases"])
            else:
                cc.apply_overrides(setup, {**(spec.get("fixed") or {}), spec["key"]: spec["lo"]})
        except ValueError as exc:                            # CaseError oder Durchfluss aus Drücken
            QMessageBox.warning(self, "CFD Studio", str(exc))
            return False
        runner = self._runner()
        if runner is None:
            return False
        import time as _t

        name = _t.strftime(cc.RUN_PREFIX + "%Y%m%d-%H%M%S")
        self._case_study_name = name
        self.project.setup = setup.to_dict()
        self.project.save()
        geo, gdir, mdir, proj = self.geo, self.project.geometry_dir(), self.project.mesh_dir(), self.project
        n = self.processes.value()
        obj = spec["objective"]

        def job(r, on_line):
            if spec["mode"] == "opt":
                study, sums, best = cc.run_optimization(spec["key"], spec["lo"], spec["hi"], obj, setup, geo, gdir,
                                                        mdir, proj, r, on_line, n, spec["n_eval"], spec.get("fixed"))
                return study
            study = cc.CaseStudy(spec["cases"], name=name, objective=obj.__dict__)
            cc.run_cases(study, setup, geo, gdir, mdir, proj, r, on_line, n_processes=n)
            return study

        count = spec["n_eval"] if spec["mode"] == "opt" else len(spec["cases"])
        self.stage_changed.emit(f"Fallstudie ({count} Rechnungen) läuft …")
        self._start("casestudy", job, runner)
        return True

    def _case_data(self, name: str):
        from cfd_studio.core.cht_cases import CASES_FILE, CaseStudy
        from cfd_studio.core.cht_workflow import read_cht

        study = CaseStudy.load(self.project.runs_dir() / name / CASES_FILE)
        sums = [read_cht(self.project.runs_dir() / r) or {} for r in study.runs]
        n = min(len(sums), len(study.cases))
        study.cases = study.cases[:n]
        return study, sums[:n]

    def show_case_study(self, name: str | None) -> None:
        from cfd_studio.core import cht_cases as cc

        if not name or self.project is None:
            return
        self._case_study_name = name
        study, sums = self._case_data(name)
        if not sums:
            self.case_label.setText(f"{name}: noch keine Ergebnisse.")
            return
        obj = cc.Objective(**study.objective) if study.objective else None
        text = f"<b>{name}</b> – {len(sums)} Fälle ({study.note or 'Kreuzprodukt/Liste'})"
        if obj is not None:
            order = cc.rank(study, sums, obj)
            i, v, viol = order[0]
            text += (f"<br><b>Bester Fall: {i}</b> ({cc.case_label(study.cases[i - 1])}) – {obj.kpi} = {v:.5g}"
                     + (" – <font color='#b3261e'>verletzt eine Grenze (kein Fall erfüllt alle)</font>" if viol
                        else ""))
        self.case_label.setText(text)
        if self.case_figure is not None:
            cc.plot_cases(study, sums, self.case_figure, obj)
            self.case_canvas.draw_idle()
        header, rows = cc.case_table(study, sums)
        self._fill_case_table(header, rows)
        self.refresh_case_list()
        self.select_page("results")
        self.center.setCurrentWidget(self.case_table_w.parentWidget())

    def export_case_study(self, path: Path | None = None) -> Path | None:
        from cfd_studio.core import cht_cases as cc
        from cfd_studio.postprocessing import cht_results

        compare = getattr(self, "_case_compare", None) if not self._case_study_name else None
        if not self._case_study_name and not compare:
            QMessageBox.information(self, "CFD Studio", "Zuerst eine Fallstudie anzeigen.")
            return None
        if path is None:
            base = (self.project.runs_dir() / self._case_study_name if self._case_study_name
                    else self.project.runs_dir())
            name, _ = QFileDialog.getSaveFileName(
                self, "Fallstudie exportieren",
                str(base / ("fallstudie.csv" if self._case_study_name else "fallstudien_vergleich.csv")), "CSV (*.csv)")
            if not name:
                return None
            path = Path(name)
        if self._case_study_name:
            study, sums = self._case_data(self._case_study_name)
            header, rows = cc.case_table(study, sums)
        else:
            header, rows = cc.compare_table(compare)
        return cht_results.export_csv(path, rows, header)

    def studies(self) -> list[str]:
        from cfd_studio.core.cht_study import STUDY_FILE

        if self.project is None or not self.project.runs_dir().exists():
            return []
        return sorted(p.name for p in self.project.runs_dir().iterdir() if (p / STUDY_FILE).exists())

    def study_dialog(self):
        """Dialog: Fluid, Parameter, Werte. Liefert ChtStudy oder None."""
        from PySide6.QtWidgets import QDialog, QDialogButtonBox

        from cfd_studio.core.cht_study import PARAMETERS, ChtStudy

        setup = self.current_setup()
        dlg = QDialog(self)
        dlg.setWindowTitle("Parameterstudie")
        form = QFormLayout(dlg)
        fluid = QComboBox()
        for f in setup.fluids:
            fluid.addItem(f.name, f.name)
        param = QComboBox()
        for key, (label, unit, _) in PARAMETERS.items():
            param.addItem(label + (f" [{unit}]" if unit else ""), key)
        values = QLineEdit()
        hint = QLabel()
        hint.setWordWrap(True)

        def suggest():
            f = next(x for x in setup.fluids if x.name == fluid.currentData())
            key = param.currentData()
            if key == "flow_value" and not f.has_flow_opening():
                values.setText("")
                hint.setText(f"Der Durchfluss von „{f.name}“ ergibt sich aus den Drücken und lässt sich nicht "
                             "vorgeben. Bitte einen anderen Parameter wählen.")
                return
            if key == "flow_value":
                v = f.flow_value * 3600
                vals = [v * k for k in (0.5, 0.75, 1.0, 1.25, 1.5)]
                unit = "kg/h" if f.flow_kind == "mass_flow" else "m³/h"
            elif key == "t_inlet":
                vals = [f.t_inlet + d for d in (-20, -10, 0, 10, 20)]
                unit = "°C"
            elif key == "fouling":
                vals = [0.0, 5e-4, 1e-3, 2.5e-3, 5e-3]
                unit = "m²·K/W"
            else:
                vals = [1.1, 1.3, 1.5, 2.0]
                unit = ""
            values.setText("; ".join(f"{v:.4g}" for v in vals))
            hint.setText(f"Werte in {unit or '–'}, durch Semikolon getrennt. Jeder Wert ist eine eigene Rechnung; "
                         "ändert sich nur die Wärmeübertragung (Verschmutzung, λ), wird die Strömung übernommen.")

        fluid.currentIndexChanged.connect(suggest)
        param.currentIndexChanged.connect(suggest)
        suggest()
        form.addRow("Fluid", fluid)
        form.addRow("Parameter", param)
        form.addRow("Werte", values)
        form.addRow(hint)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if not dlg.exec():
            return None
        try:
            vals = [float(x.strip().replace(",", ".")) for x in values.text().replace("\n", ";").split(";")
                    if x.strip()]
        except ValueError:
            QMessageBox.warning(self, "CFD Studio", "Werte bitte als Zahlen mit Semikolon trennen.")
            return None
        if len(vals) < 2:
            QMessageBox.warning(self, "CFD Studio", "Mindestens zwei Werte angeben.")
            return None
        return ChtStudy(fluid.currentData(), param.currentData(), vals)

    def start_study(self, study=None) -> bool:
        if self.geo is None or self._busy():
            return False
        setup = self.current_setup()
        if not self._boundaries_ok(setup):
            return False
        if self.project.mesh_signature != self._mesh_signature(setup) or not self.project.mesh_dir().exists():
            QMessageBox.information(self, "CFD Studio", "Bitte zuerst das Netz erzeugen (oder einmal rechnen).")
            return False
        study = study or self.study_dialog()
        if study is None:
            return False
        problem = self._study_problem(setup, study)
        if problem:
            QMessageBox.warning(self, "CFD Studio", problem)
            return False
        runner = self._runner()
        if runner is None:
            return False
        import time as _t

        from cfd_studio.core.cht_study import run_study

        study.name = _t.strftime("studie-%Y%m%d-%H%M%S")
        self._study_name = study.name
        self.project.setup = setup.to_dict()
        self.project.save()
        geo, gdir, mdir, proj = self.geo, self.project.geometry_dir(), self.project.mesh_dir(), self.project
        n = self.processes.value()

        from cfd_studio.core.cht_workflow import reuse_candidate

        reuse = reuse_candidate(self.project.runs_dir(), self.project.runs, setup)

        def job(r, on_line):
            return run_study(study, setup, geo, gdir, mdir, proj, r, on_line, n_processes=n, reuse_dir=reuse)

        self.stage_changed.emit(f"Parameterstudie ({len(study.values)} Rechnungen) läuft …")
        self._start("study", job, runner)
        return True

    def _study_data(self, name: str):
        from cfd_studio.core.cht_study import STUDY_FILE, ChtStudy
        from cfd_studio.core.cht_workflow import read_cht

        study = ChtStudy.load(self.project.runs_dir() / name / STUDY_FILE)
        sums = [read_cht(self.project.runs_dir() / r) or {} for r in study.runs]
        n = min(len(sums), len(study.values))
        study.values, sums = study.values[:n], sums[:n]
        base = None
        if sums and sums[0].get("setup"):
            base = ChtSetup.from_dict(sums[0]["setup"])
        return study, sums, base

    def show_study(self, name: str | None) -> None:
        from cfd_studio.core.cht_study import plot_study, study_table

        if not name:
            return
        self._study_name = name
        study, sums, base = self._study_data(name)
        if not sums:
            self.study_label.setText(f"{name}: noch keine Ergebnisse.")
            return
        from cfd_studio.core.cht_study import operating_point

        text = f"<b>{name}</b> – {study.label(base)}: {len(sums)} Rechnungen ({', '.join(study.runs)})"
        op = operating_point(study, sums, base)
        if op is not None:
            text += (f"<br><b>Betriebspunkt:</b> {op['flow']:.4g} bei Δp {op['pressure_drop']:.4g} Pa"
                     + (f", Wärmestrom {op['heat_flow']:.4g} W" if op["heat_flow"] is not None else "")
                     + "".join(f", {n} aus {v:.1f} °C" for n, v in op["outlet"].items() if v is not None)
                     + (" – <font color='#b3261e'>außerhalb der Studie extrapoliert</font>" if op["extrapolated"]
                        else ""))
        elif study.pump:
            text += "<br><font color='#b3261e'>Kein Schnittpunkt von Pumpen- und Anlagenkennlinie.</font>"
        self.study_label.setText(text)
        if self.study_figure is not None:
            plot_study(study, sums, self.study_figure, base)
            self.study_canvas.draw_idle()
        header, rows = study_table(study, sums, base)
        t = self.study_table
        t.setColumnCount(len(header))
        t.setHorizontalHeaderLabels(header)
        t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for j, v in enumerate(r):
                t.setItem(i, j, QTableWidgetItem("–" if v is None else f"{v:.4g}"))
        self.select_page("results")
        self.center.setCurrentWidget(self.study_table.parentWidget())

    def edit_pump(self, text: str | None = None) -> bool:
        """Pumpen-/Gebläsekennlinie zur angezeigten Parameterstudie (Strom in Studieneinheit;
        Flüssigkeit: Förderhöhe in m, Gas: Druckerhöhung in Pa)."""
        from PySide6.QtWidgets import QInputDialog

        from cfd_studio.core.cht_study import STUDY_FILE, parse_pump_text

        if not self._study_name:
            QMessageBox.information(self, "CFD Studio", "Zuerst eine Parameterstudie anzeigen.")
            return False
        study, sums, base = self._study_data(self._study_name)
        if study.parameter != "flow_value":
            QMessageBox.information(self, "CFD Studio", "Der Betriebspunkt braucht eine Parameterstudie über den "
                                                        "Massen- oder Volumenstrom.")
            return False
        f = next((x for x in base.fluids if x.name == study.fluid), None) if base else None
        liquid = f is not None and f.kind == "liquid"
        unit = "kg/h" if f is not None and f.flow_kind == "mass_flow" else "m³/h"
        if text is None:
            rho = f.density if liquid else 1.0
            current = "\n".join(f"{q:g} {dp / (rho * 9.81) if liquid else dp:g}" for q, dp in study.pump)
            text, ok = QInputDialog.getMultiLineText(
                self, "Pumpen-/Gebläsekennlinie",
                f"{study.fluid}: je Zeile Strom in {unit} und "
                + ("Förderhöhe in m (Pumpe)" if liquid else "Druckerhöhung in Pa (Gebläse)")
                + ".\nLeer lassen, um die Kennlinie zu entfernen:", current)
            if not ok:
                return False
        try:
            study.pump = parse_pump_text(text, liquid, f.density if f is not None else 1000.0) if text.strip() else []
        except ValueError as exc:
            QMessageBox.warning(self, "CFD Studio", str(exc))
            return False
        study.save(self.project.runs_dir() / self._study_name / STUDY_FILE)
        self.show_study(self._study_name)
        return True

    def export_study(self, path: Path | None = None) -> Path | None:
        from cfd_studio.core.cht_study import study_table
        from cfd_studio.postprocessing import cht_results

        if not self._study_name:
            return None
        study, sums, base = self._study_data(self._study_name)
        header, rows = study_table(study, sums, base)
        if path is None:
            default = self.project.runs_dir() / self._study_name / "parameterstudie.csv"
            name, _ = QFileDialog.getSaveFileName(self, "Parameterstudie exportieren", str(default), "CSV (*.csv)")
            if not name:
                return None
            path = Path(name)
        return cht_results.export_csv(path, [tuple("" if v is None else f"{v:.6g}" for v in r) for r in rows],
                                      tuple(header))

    def show_convergence(self) -> None:
        from cfd_studio.postprocessing import cht_results

        if self.conv_figure is None or not self.current_run:
            return
        data = self._run_data(self.current_run)
        if data is None:
            return
        hist = cht_results.convergence_history(self.project.runs_dir() / self.current_run, data[0])
        cht_results.plot_convergence(hist, self.conv_figure)
        self.conv_canvas.draw_idle()

    def continue_run(self, extra: int | None = None, name: str | None = None) -> bool:
        """Strömungen eines Laufs weiterrechnen (neuer Lauf, Ausgangslauf bleibt erhalten)."""
        name = name or self.current_run
        if not name or self._busy():
            return False
        src = self.project.runs_dir() / name
        data = self._run_data(name)
        if data is None or data[0].get("solver"):          # OpenFOAM-Lauf (auch abgebrochen): im selben Ordner weiter
            return self.resume_openfoam(name=name, extra=extra)
        if extra is None:
            from PySide6.QtWidgets import QInputDialog

            extra, ok = QInputDialog.getInt(self, "Berechnung fortsetzen",
                                            f"Weitere Iterationen für {name}:", 1000, 50, 100000, 250)
            if not ok:
                return False
        runner = self._runner()
        if runner is None:
            return False
        from cfd_studio.core.cht_workflow import run_cht
        from cfd_studio.solver.cht_case import ChtSetup

        setup = ChtSetup.from_dict(data[0]["setup"])
        if self.geo is not None:                    # Abbruchkriterien von jetzt, nicht die des alten Laufs
            now = self.current_setup()
            setup.goals, setup.stop_on_goals = now.goals, now.stop_on_goals
            setup.analysis_window = now.analysis_window
        run_dir = self.project.new_run_dir()
        self.project.save()
        geo, gdir, mdir = self.geo, self.project.geometry_dir(), self.project.mesh_dir()
        n = self.processes.value()

        def job(r, on_line):
            return run_cht(geo, gdir, setup, mdir, run_dir, r, on_line, n_processes=n, continue_from=src,
                           extra_iterations=int(extra))

        self._run_name = run_dir.name
        self._live = {"run_dir": run_dir, "setup": setup, "openfoam": False}
        self.stage_changed.emit(f"{name} wird fortgesetzt …")
        self._start("run", job, runner)
        return True

    def open_calculation_options(self) -> bool:
        from cfd_studio.ui.calculation_options_dialog import open_for

        return open_for(self)

    def start_selftest(self) -> bool:
        """Selbsttest: das Beispiel-Wärmetauscher klein durchrechnen (Zerlegung, Netz, beide Löser)."""
        if self._busy():
            return False
        runner = self._runner()
        if runner is None:
            return False
        from cfd_studio.core.selftest import run_selftest, selftest_work_dir
        from cfd_studio.core.resource_manager import process_limits

        work = selftest_work_dir()
        n = min(process_limits()[1], 4)

        def job(r, on_line):
            return run_selftest(r, work, n_processes=n, on_line=on_line)

        self.log.appendPlainText(f"Selbsttest im Ordner {work} mit {n} Prozessen …")
        self.stage_changed.emit("Selbsttest läuft …")
        self._start("selftest", job, runner)
        return True

    def resumable_openfoam_runs(self, limit: int | None = None) -> list[tuple[str, int, float]]:
        """(Laufname, Prozesse, letzte Iteration) der OpenFOAM-Läufe mit gespeichertem Zwischenstand,
        neueste zuerst; ``limit``: nach so vielen Treffern aufhören (z. B. 1 für „gibt es einen?“)."""
        from cfd_studio.core.cht_workflow import of_resume_state

        if self.project is None or not self.project.runs_dir().exists():
            return []
        out = []
        for d in sorted(self.project.runs_dir().iterdir(), key=lambda x: x.name, reverse=True):
            st = of_resume_state(d) if d.is_dir() else None
            if st:
                out.append((d.name, *st))
                if limit is not None and len(out) >= limit:
                    break
        return out

    def resume_openfoam(self, name: str | None = None, extra: int | None = None) -> bool:
        """Abgebrochene (oder fertige) OpenFOAM-Rechnung ab dem letzten gespeicherten Zeitschritt
        weiterrechnen – z. B. nach „wsl --shutdown“, Absturz oder Abbruch. Gleicher Laufordner, gleiche
        Prozesszahl wie beim Start."""
        if self.geo is None or self._busy():
            return False
        runs = self.resumable_openfoam_runs()
        if name is not None:
            runs = [r for r in runs if r[0] == name]
        if not runs:
            QMessageBox.information(self, "CFD Studio", "Kein OpenFOAM-Lauf mit gespeichertem Zwischenstand gefunden. "
                                    "OpenFOAM speichert in festen Abständen (Berechnungsoptionen, Reiter "
                                    "Speichern) – vorher abgebrochene Rechnungen müssen neu gestartet werden.")
            return False
        from PySide6.QtWidgets import QInputDialog

        if name is None and len(runs) > 1:
            labels = [f"{n} – Iteration {t:g}, {p} Prozess{'e' if p > 1 else ''}" for n, p, t in runs]
            label, ok = QInputDialog.getItem(self, "OpenFOAM-Rechnung fortsetzen", "Lauf:", labels, 0, False)
            if not ok:
                return False
            runs = [runs[labels.index(label)]]
        run, n_proc, last = runs[0]
        if extra is None:
            extra, ok = QInputDialog.getInt(self, "OpenFOAM-Rechnung fortsetzen",
                                            f"{run}: gespeichert bis Iteration {last:g}.\nWeitere Iterationen:",
                                            1000, 50, 100000, 250)
            if not ok:
                return False
        runner = self._runner()
        if runner is None:
            return False
        from cfd_studio.core.cht_workflow import run_cht_openfoam

        setup = self.current_setup()
        setup.solver = "openfoam"
        setup.iterations = int(last + int(extra))
        geo, mdir = self.geo, self.project.mesh_dir()
        run_dir = self.project.runs_dir() / run
        if run not in self.project.runs:
            self.project.runs.append(run)
            self.project.run_sims.setdefault(run, self.project.active_sim)
            self.project.save()

        def job(r, on_line):
            return run_cht_openfoam(geo, setup, mdir, run_dir, r, on_line, n_processes=n_proc, resume=True)

        self._run_name = run
        self._live = {"run_dir": run_dir, "setup": setup, "openfoam": True}
        self.stage_changed.emit(f"{run} wird ab Iteration {last:g} fortgesetzt …")
        self._start("run", job, runner)
        return True

    def apply_template(self, name: str | None = None) -> bool:
        """Projektvorlage auf die zerlegte Baugruppe anwenden (Fluide, Werkstoffe, Einstellungen,
        Zielgrößen, Referenzwerte). Durchsätze stehen in der Vorlage für das ganze Bauteil."""
        from cfd_studio.core.cht_templates import apply_template, list_templates

        if self.geo is None or self.project is None or self._busy():
            QMessageBox.information(self, "CFD Studio", "Zuerst die Baugruppe importieren und zerlegen.")
            return False
        templates = list_templates()
        if name is None:
            from PySide6.QtWidgets import QInputDialog

            labels = [t["name"] + ("" if t.get("builtin") else " (eigene)") for t in templates]
            choice, ok = QInputDialog.getItem(self, "Vorlage anwenden", "Vorlage:", labels, 0, False)
            if not ok:
                return False
            tpl = templates[labels.index(choice)]
            text = (tpl.get("description") or "") + "\n\nFluide, Werkstoffe, Außenwand und Einstellungen werden " \
                "überschrieben, Ein- und Auslässe bleiben." if "general" in tpl else (tpl.get("description") or "") + (
                ("" if tpl.get("per_model") else
                 "\n\nDurchsätze gelten für das ganze Bauteil und werden beim Halbmodell halbiert.")
                + "\nFluide, Werkstoffe, Einstellungen und Zielgrößen werden überschrieben.")
            if QMessageBox.question(self, "Vorlage anwenden", text.strip()) != QMessageBox.Yes:
                return False
        else:
            tpl = next((t for t in templates if t["name"] == name), None)
            if tpl is None:
                return False
        half = bool(self.geo.symmetry)
        setup = apply_template(tpl, self.geo, half, base=self.current_setup())
        self._fill_tables(setup)
        self.project.setup = self.current_setup().to_dict()
        refs = tpl.get("references") or {}
        if refs.get("values") and not (getattr(self.project, "references", None) or {}).get("values"):
            self.project.references = dict(refs)
        self.project.save()
        self.log.appendPlainText(f"Vorlage „{tpl['name']}“ angewendet"
                                 + (" (Halbmodell: Durchsätze halbiert)" if half and not tpl.get("per_model") else "")
                                 + ".")
        self._refresh_tree()
        self.project_changed.emit()
        return True

    def save_as_template(self, name: str | None = None) -> bool:
        """Einstellungen dieses Projekts als eigene Vorlage speichern."""
        from cfd_studio.core.cht_templates import save_template, template_from_setup

        if self.geo is None or self.project is None:
            return False
        if name is None:
            from PySide6.QtWidgets import QInputDialog

            name, ok = QInputDialog.getText(self, "Als Vorlage speichern", "Name der Vorlage:",
                                            text=self.project.name if hasattr(self.project, "name") else "")
            if not ok or not name.strip():
                return False
        tpl = template_from_setup(name.strip(), self.current_setup(), self.geo, bool(self.geo.symmetry),
                                  getattr(self.project, "references", None) or {},
                                  description=f"aus Projekt {getattr(self.project, 'name', '')}".strip())
        path = save_template(tpl)
        self.log.appendPlainText(f"Vorlage „{tpl['name']}“ gespeichert: {path}")
        return True

    def import_measurements(self, path: Path | None = None, label: str | None = None) -> bool:
        """Messwerte aus einer CSV-Datei als Referenz übernehmen (Größe;Wert[;Unsicherheit])."""
        from cfd_studio.postprocessing.cht_results import key_quantities, parse_measurements

        if self.project is None:
            return False
        data = self._run_data(self.current_run) if self.current_run else None
        if not data:
            QMessageBox.information(self, "CFD Studio", "Zuerst einen Lauf anzeigen – seine Größen dienen zur "
                                                        "Zuordnung der Messwerte.")
            return False
        if path is None:
            name, _ = QFileDialog.getOpenFileName(self, "Messwerte (CSV)", "", "CSV/Text (*.csv *.txt)")
            if not name:
                return False
            path = Path(name)
        names = list(key_quantities(data[0]))
        values, tol, unknown = parse_measurements(Path(path).read_text(encoding="utf-8-sig", errors="replace"), names)
        if not values:
            QMessageBox.warning(self, "CFD Studio", "Keine Messwerte zugeordnet. Zeilen: „Größe;Wert[;Unsicherheit]“, "
                                                    "Größen z. B. „Wärmestrom“, „dp abgas“, „T aus wasser“.\n"
                                                    "Nicht erkannt: " + ", ".join(unknown[:8]))
            return False
        self.project.references = {"label": label or Path(path).stem, "whole": False, "values": values,
                                   **({"tolerances": tol} if tol else {})}
        self.project.save()
        if unknown:
            self.log.appendPlainText("Messwerte: nicht zugeordnet – " + ", ".join(unknown))
        self.log.appendPlainText(f"Messwerte „{Path(path).name}“ übernommen: {len(values)} Größen.")
        if self.current_run:
            self.show_run(self.current_run)
        return True

    def edit_references(self, values: dict | None = None, label: str | None = None,
                        whole: bool | None = None) -> bool:
        """Referenzwerte des Projekts (z. B. SolidWorks oder Messung) eingeben; leer = keine."""
        from cfd_studio.postprocessing.cht_results import key_quantities

        if self.project is None:
            return False
        ref = dict(getattr(self.project, "references", None) or {})
        if values is None:
            data = self._run_data(self.current_run) if self.current_run else None
            names = list(key_quantities(data[0]).keys()) if data else []
            names += [n for n in (ref.get("values") or {}) if n not in names]
            if not names:
                QMessageBox.information(self, "CFD Studio", "Zuerst einen Lauf anzeigen – seine Größen werden "
                                                            "als Vorlage verwendet.")
                return False
            from PySide6.QtWidgets import QDialog, QDialogButtonBox

            dlg = QDialog(self)
            dlg.setWindowTitle("Referenzwerte")
            lay = QVBoxLayout(dlg)
            form = QFormLayout()
            lab = QLineEdit(ref.get("label") or "SolidWorks")
            form.addRow("Quelle", lab)
            wh = QCheckBox("Wärmestrom gilt für das ganze Bauteil (Rechnung als Halbmodell)")
            wh.setChecked(bool(ref.get("whole")))
            wh.setVisible(self.geo is not None and bool(self.geo.symmetry))
            form.addRow("", wh)
            lay.addLayout(form)
            table = QTableWidget(len(names), 2)
            table.setHorizontalHeaderLabels(["Größe", "Referenzwert (leer = keiner)"])
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
            table.horizontalHeader().setStretchLastSection(True)
            table.verticalHeader().hide()
            for i, n in enumerate(names):
                item = QTableWidgetItem(n)
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                table.setItem(i, 0, item)
                v = (ref.get("values") or {}).get(n)
                table.setItem(i, 1, QTableWidgetItem("" if v is None else f"{v:g}"))
            lay.addWidget(table)
            bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            bb.accepted.connect(dlg.accept)
            bb.rejected.connect(dlg.reject)
            lay.addWidget(bb)
            dlg.resize(560, 420)
            if not dlg.exec():
                return False
            values = {}
            for i, n in enumerate(names):
                text = (table.item(i, 1).text() if table.item(i, 1) else "").strip().replace(",", ".")
                if text:
                    try:
                        values[n] = float(text)
                    except ValueError:
                        QMessageBox.warning(self, "CFD Studio", f"„{text}“ ist keine Zahl ({n}).")
                        return False
            label, whole = lab.text().strip(), wh.isChecked()
        self.project.references = ({"label": label or "Referenz", "whole": bool(whole), "values": values,
                                    **({"tolerances": ref["tolerances"]} if ref.get("tolerances") else {})}
                                   if values else {})
        self.project.save()
        if self.current_run:
            self.show_run(self.current_run)
        return True

    def start_transient(self, name: str | None = None, stopped: str | None = None, duration: float | None = None,
                        steps: int | None = None) -> bool:
        """Störfall ab einem stationären Lauf: ein Fluid steht (Pumpe/Gebläse aus), Temperaturen über der Zeit."""
        name = name or self.current_run
        if not name or self._busy():
            return False
        data = self._run_data(name)
        if data is None or data[0].get("solver") or data[0].get("transient"):
            QMessageBox.information(self, "CFD Studio", "Der Störfall startet von einem stationären Lauf des "
                                                        "CFD-Studio-Lösers.")
            return False
        from cfd_studio.solver.cht_case import ChtSetup

        setup = ChtSetup.from_dict(data[0]["setup"])
        if stopped is None:
            from PySide6.QtWidgets import QDialog, QDialogButtonBox

            dlg = QDialog(self)
            dlg.setWindowTitle("Störfall: Pumpe/Gebläse aus")
            form = QFormLayout(dlg)
            combo = QComboBox()
            for f in setup.fluids:
                combo.addItem(f"{f.name} ({'Pumpe' if f.kind == 'liquid' else 'Gebläse'} aus)", f.name)
            liquid = next((i for i, f in enumerate(setup.fluids) if f.kind == "liquid"), 0)
            combo.setCurrentIndex(liquid)
            dur = QSpinBox()
            dur.setRange(10, 86400)
            dur.setValue(600)
            dur.setSuffix(" s")
            nst = QSpinBox()
            nst.setRange(5, 200)
            nst.setValue(30)
            form.addRow("Stehendes Fluid", combo)
            form.addRow("Dauer", dur)
            form.addRow("Zeitschritte", nst)
            form.addRow(info_label("Ab dem Ergebnis von " + name + " steht das gewählte Fluid (nur Wärmeleitung, ohne "
                                   "Auftrieb – eher ungünstig), die anderen strömen weiter. Ergebnis: Temperaturen über "
                                   "der Zeit und der Zeitpunkt, ab dem eine Flüssigkeit siedet."))
            bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            bb.accepted.connect(dlg.accept)
            bb.rejected.connect(dlg.reject)
            form.addRow(bb)
            if not dlg.exec():
                return False
            stopped, duration, steps = combo.currentData(), float(dur.value()), int(nst.value())
        runner = self._runner()
        if runner is None:
            return False
        from cfd_studio.core.cht_workflow import run_transient

        src = self.project.runs_dir() / name
        run_dir = self.project.new_run_dir()
        self.project.save()

        def job(r, on_line):
            return run_transient(src, run_dir, setup, [stopped], float(duration or 600.0), int(steps or 30), on_line,
                                 cancelled=r._cancelled.is_set)

        self._run_name = run_dir.name
        self.stage_changed.emit(f"Störfall ({stopped} steht) wird gerechnet …")
        self._start("run", job, runner)
        return True

    def start_load_profile(self, name: str | None = None, profile: dict | None = None, steps: int = 40) -> bool:
        """Lastprofil ab einem stationären Lauf: Strömungsfaktor und Eintrittstemperatur je Fluid über der Zeit
        (z. B. Anfahren, Last, Abfahren); danach steht der Zustand mit der größten Temperaturspreizung für die
        Festigkeit (Wärmespannungen) im Lauf."""
        import json as _json

        from PySide6.QtWidgets import QInputDialog

        name = name or self.current_run
        if not name or self._busy():
            return False
        data = self._run_data(name)
        if data is None or data[0].get("solver") or data[0].get("transient"):
            QMessageBox.information(self, "CFD Studio", "Das Lastprofil startet von einem stationären Lauf des "
                                                        "CFD-Studio-Lösers.")
            return False
        from cfd_studio.core.cht_workflow import load_profile_function, run_transient
        from cfd_studio.solver.cht_case import ChtSetup

        setup = ChtSetup.from_dict(data[0]["setup"])
        if profile is None:
            example = {f.name: [[0, 0.2, round(f.t_inlet * 0.3, 1)], [120, 1.0, f.t_inlet],
                                [600, 1.0, f.t_inlet], [720, 0.2, round(f.t_inlet * 0.3, 1)]]
                       for f in setup.fluids if f.kind == "gas"} or \
                {setup.fluids[0].name: [[0, 1.0, setup.fluids[0].t_inlet], [600, 1.0, setup.fluids[0].t_inlet]]}
            text, ok = QInputDialog.getMultiLineText(
                self, "Lastprofil",
                "Je Fluid Zeilen [Zeit s, Strömungsfaktor (1 = Nennwert), Eintrittstemperatur °C] – stückweise "
                "linear. Fluide ohne Eintrag bleiben unverändert.", _json.dumps(example, indent=1))
            if not ok:
                return False
            try:
                profile = _json.loads(text)
            except ValueError:
                QMessageBox.warning(self, "CFD Studio", "Das Profil ist kein gültiges JSON.")
                return False
        try:
            load_profile_function(profile, setup)
        except ValueError as exc:
            QMessageBox.warning(self, "CFD Studio", str(exc))
            return False
        runner = self._runner()
        if runner is None:
            return False
        src = self.project.runs_dir() / name
        run_dir = self.project.new_run_dir()
        self.project.save()

        def job(r, on_line):
            return run_transient(src, run_dir, setup, [], 0.0, int(steps), on_line, cancelled=r._cancelled.is_set,
                                 profile=profile)

        self._run_name = run_dir.name
        self.stage_changed.emit("Lastprofil wird gerechnet …")
        self._start("run", job, runner)
        return True

    # ------------------------------------------------------------- Netzstudie
    def mesh_studies(self) -> list[str]:
        from cfd_studio.core.cht_mesh_study import STUDY_FILE

        if self.project is None or not self.project.runs_dir().exists():
            return []
        return sorted(p.name for p in self.project.runs_dir().iterdir() if (p / STUDY_FILE).exists())

    def start_mesh_study(self, cell_sizes: list[float] | None = None) -> bool:
        """Netzstudie: drei Grundzellen (aktuelle, ÷1,3, ÷1,69), jedes Netz rechnen, GCI auswerten."""
        from cfd_studio.core.cht_mesh_study import ChtMeshStudy, default_cell_sizes, run_mesh_study

        if self.geo is None or self._busy():
            return False
        setup = self.current_setup()
        sizes = cell_sizes or default_cell_sizes(setup.cell_size)
        if not self._boundaries_ok(setup):
            return False
        if cell_sizes is None:
            n0 = sum((self._mesh_info_cells() or {}).values())
            est = [n0 * (sizes[0] / c) ** 3 for c in sizes] if n0 else []
            answer = QMessageBox.question(
                self, "CFD Studio",
                "Netzstudie mit drei Netzen (je Richtung 1,3-fach feiner):\n"
                + "\n".join(f"  Netz {i + 1}: Grundzelle {c * 1000:.3g} mm"
                            + (f", ≈ {est[i] / 1e6:.2f} Mio. Zellen" if est else "") for i, c in enumerate(sizes))
                + "\n\nJedes Netz wird erzeugt und vollständig gerechnet; ab dem zweiten starten die Strömungen "
                  "aus dem vorigen Netz. Das dauert ein Vielfaches einer Einzelrechnung. Starten?",
                QMessageBox.Yes | QMessageBox.No)
            if answer != QMessageBox.Yes:
                return False
            if est and not self.memory_ok(int(est[-1]), "Das feinste Netz der Studie"):
                return False
        runner = self._runner()
        if runner is None:
            return False
        study = ChtMeshStudy([float(c) for c in sizes], map_previous=setup.map_previous)
        geo, gdir, project = self.geo, self.project.geometry_dir(), self.project
        n = self.processes.value()
        self.project.save()

        def job(r, on_line):
            return run_mesh_study(study, setup, geo, gdir, project, r, on_line, n_processes=n)

        self._mesh_study_name = study.name = time.strftime("netzstudie-%Y%m%d-%H%M%S")
        self.stage_changed.emit("Netzstudie läuft …")
        self._start("meshstudy", job, runner)
        return True

    def _mesh_info_cells(self) -> dict | None:
        from cfd_studio.core.cht_workflow import mesh_info

        info = mesh_info(self.project.mesh_dir()) if self.project is not None else None
        return (info or {}).get("cells")

    def _build_mesh_study_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.mesh_study_label = QLabel("Noch keine Netzstudie. Rechtsklick auf „Netz“ → „Netzstudie (3 Netze) …“.")
        self.mesh_study_label.setWordWrap(True)
        lay.addWidget(self.mesh_study_label)
        self.mesh_study_figure = None
        try:
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            from matplotlib.figure import Figure

            self.mesh_study_figure = Figure(figsize=(9, 4.0), dpi=100)
            self.mesh_study_canvas = FigureCanvasQTAgg(self.mesh_study_figure)
            lay.addWidget(self.mesh_study_canvas, 3)
        except ImportError:
            pass
        self.mesh_study_table = QTableWidget(0, 0)
        self.mesh_study_table.verticalHeader().hide()
        self.mesh_study_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.mesh_study_table.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(self.mesh_study_table, 2)
        lay.addWidget(info_label(
            "Unsicherheit: GCI des feinsten Netzes nach Celik et al. (2008) bei monotoner Konvergenz (Grenze 5 %), "
            "sonst halbe Spannweite der drei Netze (Grenze 2,5 %). Temperaturen werden als Erwärmung bzw. Abkühlung "
            "gegenüber dem Eintritt bewertet. Extrapoliert = Richardson-Schätzung für ein unendlich feines Netz."))
        return w

    def mesh_study_data(self, name: str):
        from cfd_studio.core.cht_mesh_study import STUDY_FILE, ChtMeshStudy
        from cfd_studio.core.cht_workflow import read_cht

        study = ChtMeshStudy.load(self.project.runs_dir() / name / STUDY_FILE)
        sums = [s for s in (read_cht(self.project.runs_dir() / r) for r in study.runs) if s is not None]
        return study, sums

    def show_mesh_study(self, name: str | None) -> None:
        from cfd_studio.core import cht_mesh_study as ms

        if not name:
            return
        study, sums = self.mesh_study_data(name)
        rows = ms.evaluate(study, sums)
        text = (f"<b>{name}</b>: Grundzellen " + " / ".join(f"{c * 1000:.3g}" for c in study.cell_sizes) + " mm, "
                + " / ".join(f"{n / 1e6:.2f}" for n in study.cells) + " Mio. Zellen")
        if len(sums) < 3:
            text += f" – erst {len(sums)} von 3 Netzen gerechnet."
        elif rows:
            bad = [r["name"] for r in rows if r["ok"] is False]
            text += ("<br><b>Alle Größen netzunabhängig.</b>" if not bad else
                     "<br><font color='#b3261e'>Netzabhängig: " + ", ".join(bad) + " – feiner vernetzen.</font>")
        self.mesh_study_label.setText(text)
        header, table = ms.table_rows(rows)
        t = self.mesh_study_table
        t.setColumnCount(len(header))
        t.setHorizontalHeaderLabels(header)
        t.setRowCount(len(table))
        for i, r in enumerate(table):
            for j, v in enumerate(r):
                t.setItem(i, j, QTableWidgetItem(v))
        if self.mesh_study_figure is not None:
            ms.plot(study, rows, self.mesh_study_figure)
            self.mesh_study_canvas.draw_idle()
        self._mesh_study_name = name
        self._select_center_tab("Netzstudie")

    def _build_transient_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.transient_label = QLabel("Kein Störfall angezeigt. Rechtsklick auf einen Lauf → „Störfall: Pumpe/Gebläse "
                                      "aus …“.")
        self.transient_label.setWordWrap(True)
        lay.addWidget(self.transient_label)
        self.transient_figure = None
        try:
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            from matplotlib.figure import Figure

            self.transient_figure = Figure(figsize=(9, 4.2), dpi=100)
            self.transient_canvas = FigureCanvasQTAgg(self.transient_figure)
            lay.addWidget(self.transient_canvas, 1)
        except ImportError:
            pass
        return w

    def show_transient(self) -> None:
        from cfd_studio.postprocessing import cht_results

        data = self._run_data(self.current_run) if self.current_run else None
        tr = (data[0].get("transient") if data else None) or None
        if tr is None:
            self.transient_label.setText("Der angezeigte Lauf ist stationär. Störfall: Rechtsklick auf einen Lauf → "
                                         "„Störfall: Pumpe/Gebläse aus …“.")
            if self.transient_figure is not None:
                self.transient_figure.clear()
                self.transient_canvas.draw_idle()
            return
        self.transient_label.setText(cht_results.transient_text(tr))
        if self.transient_figure is not None:
            cht_results.plot_transient(tr, self.transient_figure)
            self.transient_canvas.draw_idle()

    # ------------------------------------------------------- Maximaltemperaturen
    def _build_max_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.max_table = QTableWidget(0, 7)
        self.max_table.setHorizontalHeaderLabels(["Bauteil / Fluid", "Werkstoff", "T max", "T mittel",
                                                  "Richtwert", "Bewertung", "Ort des Maximums (x/y/z mm)"])
        self.max_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.max_table.horizontalHeader().setStretchLastSection(True)
        self.max_table.verticalHeader().hide()
        self.max_table.verticalHeader().setDefaultSectionSize(22)
        self.max_table.setSortingEnabled(False)
        lay.addWidget(self.max_table, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("In 3D hervorheben ab"))
        self.max_threshold = _spin(-100.0, 2000.0, 150.0, 0, "°C")
        self.max_threshold.editingFinished.connect(lambda: setattr(self, "_threshold_set", True))
        row.addWidget(self.max_threshold)
        self.max_count = QSpinBox()
        self.max_count.setRange(1, 50)
        self.max_count.setValue(5)
        self.max_count.setPrefix("Hotspots beschriften: ")
        row.addWidget(self.max_count)
        b3d = QPushButton("Hotspots in 3D zeigen")
        b3d.clicked.connect(self.show_hotspots)
        row.addWidget(b3d)
        bx = QPushButton("Exportieren (CSV) …")
        bx.clicked.connect(lambda: self.export_max_temperatures())
        row.addWidget(bx)
        bf = QPushButton("Übergabe für FEM …")
        bf.setToolTip("Festkörpertemperaturen als Punktwolke (CSV, VTU) mit uebergabe.json (Bauteile, Werkstoffe, "
                      "Einheiten, Qualität der Rechnung) für das FEM-Programm")
        bf.clicked.connect(lambda: self.export_temperature_field())
        row.addWidget(bf)
        row.addStretch()
        lay.addLayout(row)
        lay.addWidget(info_label(
            "Höchste Temperatur je einzelnem Bauteil (aus der Zellmitte) mit Ort. Der Richtwert ist eine übliche "
            "obere Dauertemperatur des Werkstoffs (Festigkeit, Zunder, Alterung) – nur zur Orientierung, "
            "maßgeblich sind die Herstellerangaben. Bewertung: ab 90 % des Richtwerts „knapp“, darüber „zu heiß“."))
        self._parts_cache: dict = {}
        return w

    def _build_surface_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.surface_table = QTableWidget(0, 7)
        self.surface_table.setHorizontalHeaderLabels(["Bauteil", "Nachbar", "Fläche", "T mittel", "T max",
                                                      "Wärmestrom", "Wärmestromdichte"])
        self.surface_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.surface_table.horizontalHeader().setStretchLastSection(True)
        self.surface_table.verticalHeader().hide()
        self.surface_table.verticalHeader().setDefaultSectionSize(22)
        self.surface_table.setSortingEnabled(True)
        lay.addWidget(self.surface_table, 1)
        row = QHBoxLayout()
        row.addWidget(info_label("Oberflächenparameter je Bauteil und Nachbar: Wandtemperatur (an Fluiden die "
                                 "fluidseitige Wandoberfläche) und Wärmestrom (+ = ins Fluid). Spaltenkopf klicken "
                                 "zum Sortieren."), 1)
        b = QPushButton("Exportieren (CSV) …")
        b.clicked.connect(lambda: self.export_surfaces())
        row.addWidget(b)
        lay.addLayout(row)
        self._surf_cache: dict = {}
        return w

    def surface_rows(self) -> list[tuple[str, ...]]:
        from cfd_studio.core.units import convert_rows
        from cfd_studio.postprocessing import cht_results

        name = self.current_run
        data = self._run_data(name) if name else None
        if data is None:
            return []
        if name not in self._surf_cache:
            run_dir, gdir = self.project.runs_dir() / name, self.project.geometry_dir()
            self._surf_cache[name] = self._run_in_background(
                "Oberflächenparameter werden ermittelt …", cht_results.surface_parameters, run_dir, data[0], gdir, self.geo)
            self.stage_changed.emit(f"Ergebnis {name}")
        rows = []
        for r in self._surf_cache[name]:
            rows.append((r["part"], r["partner"], f"{r['area'] * 1e4:.1f} cm²", f"{r['t_mean']:.1f} °C",
                         f"{r['t_max']:.1f} °C",
                         "" if r["heat_flow"] is None else f"{r['heat_flow']:+.1f} W",
                         "" if r["heat_flux"] is None else f"{r['heat_flux'] / 1000:+.2f} kW/m²"))
        return convert_rows(rows)

    def show_surfaces(self) -> None:
        try:
            rows = self.surface_rows()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "CFD Studio", f"Oberflächenparameter nicht auswertbar:\n{exc}")
            return
        t = self.surface_table
        t.setSortingEnabled(False)
        t.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                t.setItem(i, j, QTableWidgetItem(v))
        t.setSortingEnabled(True)

    def export_surfaces(self, path: Path | None = None) -> Path | None:
        from cfd_studio.postprocessing import cht_results

        rows = self.surface_rows()
        if not rows:
            return None
        if path is None:
            default = self.project.runs_dir() / self.current_run / "flaechenparameter.csv"
            name, _ = QFileDialog.getSaveFileName(self, "Oberflächenparameter exportieren", str(default), "CSV (*.csv)")
            if not name:
                return None
            path = Path(name)
        header = tuple(self.surface_table.horizontalHeaderItem(j).text() for j in range(7))
        return cht_results.export_csv(path, rows, header)

    def _run_in_background(self, text: str, fn, *args):
        """Längere Auswertung im Hintergrund, Oberfläche bleibt bedienbar."""
        import threading

        from PySide6.QtCore import QEventLoop
        from PySide6.QtWidgets import QApplication

        box: dict = {}

        def run():
            try:
                box["v"] = fn(*args)
            except Exception as exc:  # noqa: BLE001
                box["e"] = exc

        th = threading.Thread(target=run, daemon=True)
        th.start()
        self.stage_changed.emit(text)
        QApplication.setOverrideCursor(Qt.BusyCursor)
        try:
            while th.is_alive():
                QApplication.processEvents(QEventLoop.AllEvents, 50)
                th.join(0.05)
        finally:
            QApplication.restoreOverrideCursor()
        if "e" in box:
            raise box["e"]
        return box.get("v")

    def max_temperatures(self) -> tuple[list[dict], list[dict]] | None:
        """(Bauteile, Fluide) des angezeigten Laufs, zwischengespeichert."""
        from cfd_studio.postprocessing import cht_results

        name = self.current_run
        data = self._run_data(name) if name else None
        if data is None:
            return None
        if name not in self._parts_cache:
            run_dir = self.project.runs_dir() / name
            gdir = self.project.geometry_dir()

            def work():
                return (cht_results.part_temperatures(run_dir, data[0], gdir, self.geo),
                        cht_results.fluid_extremes(run_dir, data[0]))

            self._parts_cache[name] = self._run_in_background("Maximaltemperaturen je Bauteil werden ermittelt …",
                                                              work)
            self.stage_changed.emit(f"Ergebnis {name}")
        return self._parts_cache[name]

    @staticmethod
    def _rating(t: float, limit: float | None) -> tuple[str, str]:
        if limit is None:
            return "–", "#000000"
        if t > limit:
            return f"zu heiß (+{t - limit:.0f} K)", "#b3261e"
        if t > 0.9 * limit:
            return "knapp", "#b26a00"
        return "in Ordnung", "#2e7d32"

    def max_rows(self) -> list[tuple[str, ...]]:
        from cfd_studio.core.units import convert_rows

        return convert_rows(self._max_rows_raw())

    def _max_rows_raw(self) -> list[tuple[str, ...]]:
        res = self.max_temperatures()
        if res is None:
            return []
        parts, fluids = res
        rows = []
        for p in parts:
            rating, _ = self._rating(p["t_max"], p["limit"])
            rows.append((p["part"], p["material"], f"{p['t_max']:.1f} °C", f"{p['t_mean']:.1f} °C",
                         "" if p["limit"] is None else f"{p['limit']:.0f} °C", rating,
                         " / ".join(f"{v * 1000:.0f}" for v in p["location"])))
        for f in fluids:
            wall = f.get("wall_max")
            note = f"Wand max {wall:.1f} °C" if isinstance(wall, (int, float)) and np.isfinite(wall) else ""
            rows.append((f"Fluid {f['fluid']}", "Gas" if f["kind"] == "gas" else "Flüssigkeit", f"{f['t_max']:.1f} °C",
                         "", "", note, " / ".join(f"{v * 1000:.0f}" for v in f["location"])))
        return rows

    def _threshold_from_limits(self, parts: list[dict]) -> None:
        """Hotspot-Schwelle = niedrigster Richtwert der Werkstoffe, solange keine eigene eingetragen ist."""
        limits = [p["limit"] for p in parts if p["limit"] is not None]
        if limits and not getattr(self, "_threshold_set", False):
            self.max_threshold.setValue(min(limits))

    def show_max_temperatures(self) -> None:
        from PySide6.QtGui import QBrush, QColor

        try:
            res = self.max_temperatures()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "CFD Studio", f"Maximaltemperaturen nicht auswertbar:\n{exc}")
            return
        t = self.max_table
        t.setRowCount(0)
        if res is None:
            return
        parts, _ = res
        self._threshold_from_limits(parts)
        for i, row in enumerate(self.max_rows()):
            t.insertRow(i)
            color = "#000000"
            if i < len(parts):
                _, color = self._rating(parts[i]["t_max"], parts[i]["limit"])
            for j, v in enumerate(row):
                item = QTableWidgetItem(v)
                if j == 5:
                    item.setForeground(QBrush(QColor(color)))
                if i < len(parts) and j == 5 and parts[i]["limit_note"]:
                    item.setToolTip(parts[i]["limit_note"])
                t.setItem(i, j, item)

    def export_max_temperatures(self, path: Path | None = None) -> Path | None:
        from cfd_studio.postprocessing import cht_results

        rows = self.max_rows()
        if not rows:
            return None
        if path is None:
            default = self.project.runs_dir() / self.current_run / "maximaltemperaturen.csv"
            name, _ = QFileDialog.getSaveFileName(self, "Maximaltemperaturen exportieren", str(default),
                                                  "CSV (*.csv)")
            if not name:
                return None
            path = Path(name)
        header = tuple(self.max_table.horizontalHeaderItem(j).text() for j in range(self.max_table.columnCount()))
        return cht_results.export_csv(path, rows, header)

    def export_temperature_field(self, out_dir: Path | None = None) -> list[Path]:
        from cfd_studio.postprocessing import cht_results

        if not self.current_run:
            return []
        data = self._run_data(self.current_run)
        if data is None:
            return []
        if out_dir is None:
            d = QFileDialog.getExistingDirectory(self, "Ordner für das Temperaturfeld",
                                                 str(self.project.runs_dir() / self.current_run))
            if not d:
                return []
            out_dir = Path(d)
        run_dir = self.project.runs_dir() / self.current_run
        from cfd_studio.postprocessing import fem_handover

        try:
            manifest = self._run_in_background("Übergabe für FEM wird geschrieben …", fem_handover.export_handover,
                                               run_dir, data[0], out_dir, self.project.geometry_dir(), self.geo,
                                               self.project.step_path())
        except fem_handover.HandoverError as exc:
            QMessageBox.warning(self, "Übergabe für FEM", str(exc))
            return []
        files = [out_dir / n for n in manifest["dateien"]] + [out_dir / fem_handover.MANIFEST]
        msg = f"Übergabe für FEM: {len(files)} Dateien in {out_dir}"
        if manifest["warnungen"]:
            msg += f" – {len(manifest['warnungen'])} Hinweis(e): " + " | ".join(manifest["warnungen"][:3])
        self.stage_changed.emit(msg)
        return files

    def show_hotspots(self, quiet: bool = False) -> bool:
        """Festkörper in 3D: Bereiche über der Grenze farbig, übrige grau, Hotspots beschriftet.
        ``quiet``: ohne Meldungsfenster (Bericht); liefert False, wenn nichts darzustellen ist."""
        res = self.max_temperatures()
        if res is None:
            return False
        parts, _ = res
        from cfd_studio.postprocessing import visualization as vis

        run_dir = self.project.runs_dir() / self.current_run
        s, d = self._run_data(self.current_run)
        solids = []
        for name in d.get("solids", {}):
            if (run_dir / name / "0" / "T").exists():
                try:
                    solids.append(vis.load_solid_result(run_dir / name))
                except Exception:  # noqa: BLE001
                    pass
        fluids = []
        for name, f in s["fluids"].items():
            try:
                fluids.append(vis.load_case_result(run_dir / name, f["density"]))
            except Exception:  # noqa: BLE001
                pass
        if not solids:
            if not quiet:
                QMessageBox.information(self, "CFD Studio", "Für diesen Lauf liegen keine Festkörpertemperaturen vor.")
            return False
        self._threshold_from_limits(parts)              # auch ohne den Reiter geöffnet zu haben (Bericht)
        thr = self.max_threshold.value()
        t_hi = max(float(np.max(x.internal.cell_data["T"])) for x in solids if "T" in x.internal.cell_data)
        top = parts[: self.max_count.value()]

        def scene(p):
            p.clear()
            p.set_background("white")
            for x in fluids:
                if x.wall is not None:
                    p.add_mesh(x.wall, color="#9ecae1", opacity=0.08, show_scalar_bar=False)
            shown = False
            for x in solids:
                p.add_mesh(x.wall, color="#b9bec4", opacity=0.18, show_scalar_bar=False)
                hot = x.internal.threshold(thr, scalars="T", preference="cell") if t_hi > thr else None
                if hot is not None and hot.n_cells:
                    from cfd_studio.postprocessing.features import _conv, display_conversion

                    cv = display_conversion("T") or (1.0, 0.0, "°C")
                    p.add_mesh(_conv(hot.extract_surface(algorithm="dataset_surface"), "T"), scalars="T",
                               cmap="solidworks", clim=(thr + cv[1], max(t_hi, thr + 1e-6) + cv[1]),
                               show_scalar_bar=not shown,
                               scalar_bar_args={"title": f"Temperatur [{cv[2]}]", "color": "black", "vertical": True,
                                                "position_x": 0.88, "position_y": 0.15, "height": 0.7})
                    shown = True
            if top:
                pts = np.array([q["location"] for q in top])
                from cfd_studio.core.units import convert_text

                labels = [convert_text(f"{q['part'][:28]}: {q['t_max']:.0f} °C") for q in top]
                p.add_point_labels(pts, labels, point_size=12, point_color="#d62728", font_size=11,
                                   text_color="black", shape_color="#ffffff", shape_opacity=0.8,
                                   always_visible=True)
            p.view_isometric()
            p.reset_camera()

        n_hot = sum(1 for q in parts if q["t_max"] > thr)
        title = f"Hotspots – farbig: über {thr:.0f} °C ({n_hot} Bauteile), Punkte: höchste Temperatur je Bauteil"
        self.view3d.show_scene(scene, title)
        self.view3d.set_caption(title)
        self.center.setCurrentWidget(self.view3d)
        return True

    def _profile(self) -> dict | None:
        from cfd_studio.postprocessing import cht_results

        name = self.current_run
        data = self._run_data(name) if name else None
        if data is None:
            return None
        if name not in self._profiles:
            from PySide6.QtWidgets import QApplication

            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                self._profiles[name] = cht_results.temperature_profile(self.project.runs_dir() / name, data[0])
            finally:
                QApplication.restoreOverrideCursor()
        return self._profiles[name]

    def show_profile(self) -> None:
        from cfd_studio.postprocessing import cht_results

        if self.profile_figure is None:
            return
        prof = self._profile()
        if prof is None:
            self.profile_figure.clear()
            self.profile_canvas.draw_idle()
            self.profile_note.setText("Kein Verlauf: zuerst einen Lauf unter „Ergebnisse“ anzeigen.")
            return
        cht_results.plot_profile(prof, self.profile_figure)
        self.profile_canvas.draw_idle()

    def line_plot(self, p0=None, p1=None) -> dict | None:
        """Temperatur/Geschwindigkeit entlang einer Strecke (Endpunkte in mm, Dialog ohne Vorgabe)."""
        from cfd_studio.postprocessing import cht_results
        from cfd_studio.postprocessing import visualization as vis

        if not self.current_run or self.profile_figure is None:
            return None
        s, d = self._run_data(self.current_run)
        run_dir = self.project.runs_dir() / self.current_run
        if p0 is None or p1 is None:
            from PySide6.QtWidgets import QDialog, QDialogButtonBox

            lo = np.array(self.geo.bounds[:3]) * 1000
            hi = np.array(self.geo.bounds[3:]) * 1000
            mid = 0.5 * (lo + hi)
            ax = int(np.argmin(hi - lo))
            a, b = mid.copy(), mid.copy()
            a[ax], b[ax] = lo[ax], hi[ax]
            dlg = QDialog(self)
            dlg.setWindowTitle("Linienauswertung")
            form = QFormLayout(dlg)
            edits = []
            for label, v in (("Startpunkt x / y / z [mm]", a), ("Endpunkt x / y / z [mm]", b)):
                e = QLineEdit(" / ".join(f"{x:.1f}" for x in v))
                form.addRow(label, e)
                edits.append(e)
            form.addRow(info_label("Vorschlag: quer durch die Mitte der Baugruppe (kleinste Ausdehnung). "
                                   "Koordinaten wie in der STEP-Datei; Doppelklick in 3D zeigt Koordinaten."))
            bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            bb.accepted.connect(dlg.accept)
            bb.rejected.connect(dlg.reject)
            form.addRow(bb)
            if not dlg.exec():
                return None
            try:
                p0, p1 = ([float(x.replace(",", ".")) for x in e.text().split("/")] for e in edits)
            except ValueError:
                QMessageBox.warning(self, "CFD Studio", "Koordinaten als „x / y / z“ eingeben.")
                return None
        datasets, names = [], []
        for name, f in s["fluids"].items():
            try:
                datasets.append(vis.load_case_result(run_dir / name, f["density"]))
                names.append(name)
            except Exception:  # noqa: BLE001
                pass
        for name in d.get("solids", {}):
            if (run_dir / name / "0" / "T").exists():
                try:
                    datasets.append(vis.load_solid_result(run_dir / name))
                    names.append(name)
                except Exception:  # noqa: BLE001
                    pass
        sample = cht_results.sample_line(datasets, np.asarray(p0) / 1000, np.asarray(p1) / 1000)
        self.center.setCurrentWidget(self.profile_canvas.parentWidget())   # zuerst: Reiter zeichnet sonst neu
        cht_results.plot_line(sample, names, self.profile_figure)
        self.profile_canvas.draw_idle()
        self._line_sample = (sample, names)
        return sample

    def export_profile(self, path: Path | None = None) -> Path | None:
        from cfd_studio.postprocessing import cht_results

        prof = self._profile()
        if prof is None:
            return None
        if path is None:
            default = self.project.runs_dir() / self.current_run / "temperaturverlauf.csv"
            name, _ = QFileDialog.getSaveFileName(self, "Temperaturverlauf exportieren", str(default), "CSV (*.csv)")
            if not name:
                return None
            path = Path(name)
        header, rows = cht_results.profile_rows(prof)
        return cht_results.export_csv(path, rows, header)

    def snapshot(self, caption: str | None = None) -> Path | None:
        """Aktuelle 3D-Darstellung für den Bericht des angezeigten Laufs festhalten."""
        from cfd_studio.ui.report_snapshot import take_snapshot

        run_dir = self.project.runs_dir() / self.current_run if self.project and self.current_run else None
        out = take_snapshot(self, self.view3d, run_dir, self.current_run or "", caption)
        if out is not None:
            from cfd_studio.postprocessing.report_images import list_images

            n = len(list_images(run_dir))
            self.stage_changed.emit(f"Bild für den Bericht festgehalten ({n} Bilder bei {self.current_run})")
            self.images_btn.setText(f"Bilder für den Bericht ({n}) …")
        return out

    def animate_cut(self, path: Path | None = None, frames: int = 30) -> Path | None:
        """Querschnitt wandert entlang der längsten Achse; Einzelbilder werden zu einem GIF zusammengesetzt."""
        import tempfile

        from PIL import Image

        from cfd_studio.postprocessing.features import ResultFeature

        if not self.current_run:
            QMessageBox.information(self, "CFD Studio", "Zuerst einen Lauf unter „Ergebnisse“ anzeigen.")
            return None
        auto = False
        if path is None:
            path = outputs.auto_path(outputs.ANIMATIONS, "Querschnitt", ".gif")
            auto = path is not None
        if path is None:
            default = self.project.runs_dir() / self.current_run / "querschnitt.gif"
            name, _ = QFileDialog.getSaveFileName(self, "Animation speichern", str(default),
                                                  "GIF (*.gif);;Video MP4 (*.mp4)")
            if not name:
                return None
            path = Path(name)
        self.view_combo.setCurrentIndex(0)             # Schnittansicht mit allen Bereichen laden
        self._show_run_view()
        datasets = [self.view3d.data] + list(self.view3d.extra_data)
        if not datasets or datasets[0] is None:
            return None
        b = np.array([d.internal.bounds for d in datasets]).reshape(len(datasets), 3, 2)
        ext = b[:, :, 1].max(axis=0) - b[:, :, 0].min(axis=0)
        axis = "xyz"[int(np.argmax(ext))]
        field = self.field_combo.currentData() or "T"
        feat = ResultFeature("cut", f"{self.field_combo.currentText()} Querschnitt",
                             params={"field": field, "orientation": axis, "position": 0.02})
        ax_i = "xyz".index(axis)
        self.view3d.loose_fit = True
        self.view3d.view_along(ax_i)   # Blick entlang der Achse: Schnitt füllt das Bild
        lo_ax, hi_ax = float(b[:, ax_i, 0].min()), float(b[:, ax_i, 1].max())
        cross = max(float(ext[k]) for k in range(3) if k != ax_i)
        self.view3d.camera_zoom = max(1.0, 0.8 * float(ext[ax_i]) / max(cross, 1e-9))   # Querschnitt groß
        tmp = Path(tempfile.mkdtemp(prefix="cfdstudio_anim_"))
        images = []
        from PySide6.QtWidgets import QApplication

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for i, pos in enumerate(np.linspace(0.02, 0.98, frames)):
                feat.params["position"] = float(pos)
                self.view3d.set_features([feat])
                out = self.view3d.save_image(tmp / f"bild_{i:03d}.png", min_width=0)      # Film: Bildschirmgröße
                if out is not None and Path(out).exists():
                    images.append((Image.open(out).convert("RGB"), float(pos)))
                self.stage_changed.emit(f"Animation: Bild {i + 1}/{frames}")
                QApplication.processEvents()
        finally:
            QApplication.restoreOverrideCursor()
            self.view3d.camera_zoom, self.view3d.loose_fit = 1.0, False
        if not images:
            return None
        images = self._frame_animation(images, axis, lo_ax, hi_ax)
        path = self._save_animation(images + images[-2:0:-1], Path(path), fps=8)
        if auto:
            outputs.open_file(Path(path))
        return Path(path)

    def _save_animation(self, images: list, path: Path, fps: int) -> Path:
        written = save_animation(images, path, fps)
        note = "" if written == path else " (als GIF, weil der Video-Baustein imageio-ffmpeg fehlt)"
        self.stage_changed.emit(f"Animation gespeichert: {written}{note}")
        return written

    def animate_orbit(self, path: Path | None = None, frames: int = 36) -> Path | None:
        """Aktuelle Darstellung einmal um das Modell drehen (GIF oder MP4)."""
        import tempfile

        from PIL import Image

        if not self.current_run:
            QMessageBox.information(self, "CFD Studio", "Zuerst einen Lauf unter „Ergebnisse“ anzeigen.")
            return None
        auto = False
        if path is None:
            path = outputs.auto_path(outputs.ANIMATIONS, "Rundumsicht", ".mp4")
            auto = path is not None
        if path is None:
            default = self.project.runs_dir() / self.current_run / "rundumsicht.mp4"
            name, _ = QFileDialog.getSaveFileName(self, "Animation speichern", str(default),
                                                  "Video MP4 (*.mp4);;GIF (*.gif)")
            if not name:
                return None
            path = Path(name)
        tmp = Path(tempfile.mkdtemp(prefix="cfdstudio_orbit_"))
        self.view3d.loose_fit = True
        self.view3d.set_camera("iso")
        images = []
        from PySide6.QtWidgets import QApplication

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for i in range(frames):
                self.view3d.camera_azimuth = 360.0 * i / frames
                out = self.view3d.save_image(tmp / f"bild_{i:03d}.png", min_width=0)      # Film: Bildschirmgröße
                if out is not None and Path(out).exists():
                    im = Image.open(out).convert("RGB")
                    images.append(im.resize((960, int(im.height * 960 / im.width))))
                self.stage_changed.emit(f"Animation: Bild {i + 1}/{frames}")
                QApplication.processEvents()
        finally:
            QApplication.restoreOverrideCursor()
            self.view3d.camera_azimuth, self.view3d.loose_fit = 0.0, False
        if not images:
            return None
        path = self._save_animation(images, Path(path), fps=12)
        if auto:
            outputs.open_file(Path(path))
        return Path(path)

    def _frame_animation(self, frames, axis: str, lo_ax: float, hi_ax: float) -> list:
        """Einzelbilder auf die Schnittfläche zuschneiden (gemeinsamer Ausschnitt), Farbskala daneben, Lage oben."""
        from PIL import Image, ImageDraw

        w0, h0 = frames[0][0].size
        split = int(w0 * 0.84)                          # rechts: Farbskala
        box = None
        for im, _p in frames:
            a = np.asarray(im)[:, :split].astype(int)
            mask = (np.abs(a - 255).sum(axis=2) > 30)
            ys, xs = np.nonzero(mask)
            if len(xs):
                b = (xs.min(), ys.min(), xs.max(), ys.max())
                box = b if box is None else (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
        if box is None:
            box = (0, 0, split, h0)
        pad = int(0.06 * max(box[2] - box[0], box[3] - box[1])) + 4
        box = (max(box[0] - pad, 0), max(box[1] - pad, 0), min(box[2] + pad, split), min(box[3] + pad, h0))
        out = []
        H = 560
        for im, pos in frames:
            sec = im.crop(box)
            scale = H / sec.height
            sec = sec.resize((max(1, int(sec.width * scale)), H))
            bar = im.crop((split, int(h0 * 0.08), w0, int(h0 * 0.92)))
            bar = bar.resize((max(1, int(bar.width * H / bar.height)), H))
            frame = Image.new("RGB", (sec.width + bar.width + 20, H + 50), "white")
            frame.paste(sec, (0, 50))
            frame.paste(bar, (sec.width + 20, 50))
            pos_mm = (lo_ax + pos * (hi_ax - lo_ax)) * 1000
            ImageDraw.Draw(frame).text((12, 16), f"{self.field_combo.currentText()} im Querschnitt   "
                                                 f"{axis} = {pos_mm:.0f} mm  ({pos * 100:.0f} %)", fill=(0, 0, 0))
            out.append(frame)
        return out

    def manage_images(self) -> None:
        from cfd_studio.ui.report_snapshot import ReportImagesDialog

        if not self.current_run:
            QMessageBox.information(self, "CFD Studio", "Zuerst einen Lauf unter „Ergebnisse“ anzeigen.")
            return
        ReportImagesDialog(self.project.runs_dir() / self.current_run, self).exec()
        from cfd_studio.postprocessing.report_images import list_images

        self.images_btn.setText(f"Bilder für den Bericht ({len(list_images(self.project.runs_dir() / self.current_run))}) …")

    def create_report(self, path: Path, commentary: str | None = None) -> Path:
        """PDF-Bericht des angezeigten Laufs mit Tabelle und Darstellungen (Schnitt, Festkörper).
        Meldungen einzelner Auswertungen gehen dabei ins Protokoll statt in Fenster (Stapelbetrieb)."""
        orig = QMessageBox.information, QMessageBox.warning

        def to_log(*args, **_kw):
            if self.log is not None:
                self.log.appendPlainText("Bericht: " + str(args[2] if len(args) > 2 else args).replace("\n", " "))
            return QMessageBox.Ok
        QMessageBox.information = QMessageBox.warning = staticmethod(to_log)
        try:
            return self._create_report(path, commentary)
        finally:
            QMessageBox.information, QMessageBox.warning = orig

    def _create_report(self, path: Path, commentary: str | None = None) -> Path:
        import tempfile

        from cfd_studio.postprocessing.report import build_cht_report

        if not self.current_run:
            raise ValueError("Zuerst einen Lauf unter „Ergebnisse“ anzeigen.")
        tmp = Path(tempfile.mkdtemp(prefix="cfdstudio_cht_"))
        images = []
        try:
            parameters = self.parameter_rows()
        except Exception:  # noqa: BLE001 – Bericht ohne Ergebnisparameter
            parameters = []
        view, field = self.view_combo.currentIndex(), self.field_combo.currentIndex()
        for v_idx, f_idx, name, caption in ((0, 0, "schnitt_T.png", "Temperatur im Längsschnitt (Fluide und Festkörper)"),
                                            (0, 1, "schnitt_U.png", "Geschwindigkeit im Längsschnitt"),
                                            (1, 0, "festkoerper.png", "Temperatur an den Festkörperoberflächen"),
                                            (2, 0, "wandwaerme.png", "Wandwärmestromdichte an den Fluidwänden"),
                                            (3, 0, "taupunkt.png", "Gasseitige Wandtemperatur, Flächen unter dem "
                                                                   "Taupunkt blau"),
                                            (4, 0, "yplus.png", "Wand y⁺ der Fluide (Auflösung der Grenzschicht)")):
            if v_idx == 3 and not (self._run_data(self.current_run)[1].get("dew")):
                continue
            if v_idx in (2, 4) and self._run_data(self.current_run)[0].get("solver") == "chtMultiRegionSimpleFoam":
                continue          # Wandwärmestrom und y⁺ nur beim CFD-Studio-Löser
            self.view_combo.blockSignals(True)
            self.field_combo.blockSignals(True)
            self.view_combo.setCurrentIndex(v_idx)
            self.field_combo.setCurrentIndex(f_idx)
            self.view_combo.blockSignals(False)
            self.field_combo.blockSignals(False)
            try:
                self._show_run_view()
                out = self.view3d.save_image(tmp / name)
            except Exception:  # noqa: BLE001 – Bild fehlt dann im Bericht
                out = None
            if out is not None and Path(out).exists():
                images.append((Path(out), caption))
        try:
            max_rows = self.max_rows()
        except Exception:  # noqa: BLE001
            max_rows = []
        try:
            surf_rows = self.surface_rows()
        except Exception:  # noqa: BLE001
            surf_rows = []
        if max_rows:          # Hotspot-Bild
            try:
                if not self.show_hotspots(quiet=True):
                    raise ValueError("keine Festkörpertemperaturen")
                out = self.view3d.save_image(tmp / "hotspots.png")
                if out is not None and Path(out).exists():
                    images.insert(0, (Path(out), "Hotspots: Bereiche über dem Richtwert farbig, höchste Temperatur "
                                                 "je Bauteil beschriftet"))
            except Exception:  # noqa: BLE001
                pass
        if self._mesh_ready():                  # Netzbild (Querschnitt in der Mitte)
            try:
                if self.show_mesh("cross", 50.0):
                    out = self.view3d.save_image(tmp / "netz.png")
                    if out is not None and Path(out).exists():
                        images.append((Path(out), "Netz: Querschnitt in der Mitte, Bereiche farbig"))
            except Exception:  # noqa: BLE001
                pass
        prof = self._profile()
        if prof is not None:
            from matplotlib.figure import Figure

            from cfd_studio.postprocessing import cht_results

            fig = Figure(figsize=(9, 4.8))
            cht_results.plot_profile(prof, fig)
            fig.savefig(tmp / "verlauf.png", dpi=150)
            images.insert(0, (tmp / "verlauf.png", "Temperaturverlauf entlang des Wärmetauschers"))
        try:                                   # Zielgrößen-Verläufe
            from matplotlib.figure import Figure

            from cfd_studio.postprocessing import cht_results

            goals = [g for g in (self._run_data(self.current_run)[0].get("goals") or []) if g.get("history")]
            if goals:
                fig = Figure(figsize=(9, 2.4 * ((len(goals) + 1) // 2)))
                cht_results.plot_goals(goals, fig)
                fig.savefig(tmp / "zielgroessen.png", dpi=130)
                images.append((tmp / "zielgroessen.png", "Zielgrößen über den Iterationen (Band: Toleranz um den "
                                                         "Endwert; grün = konvergiert)"))
        except Exception:  # noqa: BLE001
            pass
        try:                                   # Konvergenz der Strömungen
            from matplotlib.figure import Figure

            from cfd_studio.postprocessing import cht_results

            hist = cht_results.convergence_history(self.project.runs_dir() / self.current_run,
                                                   self._run_data(self.current_run)[0])
            if hist:
                fig = Figure(figsize=(9, 2.6 * len(hist)))
                cht_results.plot_convergence(hist, fig)
                fig.savefig(tmp / "konvergenz.png", dpi=130)
                images.append((tmp / "konvergenz.png", "Konvergenz: Residuen und Totaldruckverlust (Zielgröße) "
                                                       "je Fluid"))
        except Exception:  # noqa: BLE001 – Bild fehlt dann im Bericht
            pass
        self.view_combo.setCurrentIndex(view)
        self.field_combo.setCurrentIndex(field)
        self._on_result_view()
        mesh_study = None
        for name in self.mesh_studies():               # gehört der Lauf zu einer Netzstudie? → GCI-Tabelle
            try:
                from cfd_studio.core import cht_mesh_study as ms

                study, sums = self.mesh_study_data(name)
                if self.current_run in study.runs:
                    header, mrows = ms.table_rows(ms.evaluate(study, sums))
                    text = ("Grundzellen " + " / ".join(f"{c * 1000:.3g}" for c in study.cell_sizes) + " mm, "
                            + " / ".join(f"{n / 1e6:.2f}" for n in study.cells) + " Mio. Zellen.")
                    mesh_study = (name, header, mrows, text) if mrows else None
                    break
            except Exception:  # noqa: BLE001 – Bericht ohne Netzstudie
                continue
        from cfd_studio.postprocessing.report_template import load_template

        template = load_template()
        symmetry = self.geo is not None and bool(self.geo.symmetry)
        reference = dict(getattr(self.project, "references", None) or {})
        if Path(path).suffix.lower() == ".docx":
            from cfd_studio.postprocessing.report import build_cht_report_docx

            return build_cht_report_docx(self.project.runs_dir() / self.current_run, Path(path), self.project.name,
                                         symmetry=symmetry, reference=reference, images=images,
                                         max_rows=max_rows, geometry=self.geo, commentary=commentary,
                                         template=template, parameters=parameters)
        return build_cht_report(self.project.runs_dir() / self.current_run, Path(path), self.project.name,
                                symmetry=symmetry, images=images,
                                max_rows=max_rows, surface_rows=surf_rows, mesh_study=mesh_study,
                                reference=reference, geometry=self.geo, commentary=commentary,
                                template=template, parameters=parameters)

    def _add_page(self, page: QWidget) -> None:
        """Seite in den Eigenschaftenbereich (mit Bildlaufleiste, wenn sie nicht hineinpasst)."""
        from PySide6.QtWidgets import QFrame, QScrollArea

        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setWidget(page)
        from cfd_studio.ui.widgets import fit_combos

        fit_combos(page)
        self.pages.addWidget(area)

    def _build_variant_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.variant_label = QLabel("Varianten (z. B. zwei Geometrien) vergleichen: Rechtsklick auf einen Lauf → "
                                    "„Varianten vergleichen (andere Projekte) …“. Basis ist der angezeigte Lauf.")
        self.variant_label.setWordWrap(True)
        lay.addWidget(self.variant_label)
        self.variant_figure = None
        try:
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            from matplotlib.figure import Figure

            self.variant_figure = Figure(figsize=(9, 3.6), dpi=100)
            self.variant_canvas = FigureCanvasQTAgg(self.variant_figure)
            lay.addWidget(self.variant_canvas, 3)
        except ImportError:
            pass
        self.variant_table = QTableWidget(0, 0)
        self.variant_table.verticalHeader().hide()
        self.variant_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        lay.addWidget(self.variant_table, 2)
        lay.addWidget(info_label("Abweichungen gegenüber der Basis: Temperaturen in K, sonst in %. Grün = besser "
                                 "(mehr Wärmestrom, weniger Druckverlust, kältere Bauteile), rot = schlechter. "
                                 "Werden Halb- und Vollmodelle gemischt, gelten Wärmestrom und Zellzahl für das "
                                 "ganze Bauteil."))
        self.variant_tab = w
        self.variants = []
        return w

    def compare_variants(self, files: list | None = None, runs: list | None = None) -> bool:
        """Den angezeigten Lauf (Basis) mit Läufen anderer Projekte vergleichen. ``files``: Projektdateien,
        ``runs``: Lauf je Datei (None = letzter abgeschlossener)."""
        from cfd_studio.core import variants as va

        if self.project is None or not self.project.runs_of():
            return False
        if files is None:
            from PySide6.QtWidgets import QFileDialog, QInputDialog

            names, _ = QFileDialog.getOpenFileNames(self, "Varianten (Projekte) wählen",
                                                    str(self.project.directory.parent),
                                                    f"Baugruppen-Projekt (*{cp.SUFFIX})")
            if not names:
                return False
            files, runs = [], []
            for n in names:
                done = va.completed_runs(Path(n))
                if not done:
                    QMessageBox.warning(self, "CFD Studio", f"{Path(n).name}: noch kein abgeschlossener Lauf.")
                    continue
                pick = done[0]
                if len(done) > 1:
                    pick, ok = QInputDialog.getItem(self, "Lauf wählen", f"Lauf aus {Path(n).stem}:", done, 0, False)
                    if not ok:
                        continue
                files.append(Path(n))
                runs.append(pick)
            if not files:
                return False
        runs = list(runs) if runs else [None] * len(files)
        try:
            base_run = self.current_run or va.completed_runs(self.project.path)[0]
            items = [va.load_variant(self.project.path, base_run)]
            items += [va.load_variant(Path(f), r) for f, r in zip(files, runs)]
        except (OSError, ValueError, KeyError, IndexError) as exc:
            QMessageBox.warning(self, "CFD Studio", f"Variante konnte nicht geladen werden: {exc}")
            return False
        rows = va.compare(items)
        header, table = va.table(items, rows)
        t = self.variant_table
        t.clear()
        t.setColumnCount(len(header))
        t.setHorizontalHeaderLabels(header)
        t.setRowCount(len(table))
        from PySide6.QtGui import QColor

        for i, (row, r) in enumerate(zip(table, rows)):
            for j, v in enumerate(row):
                item = QTableWidgetItem(v)
                if j >= 2 and r["verdicts"][j - 2]:
                    item.setForeground(QColor("#2e7d32" if r["verdicts"][j - 2] == "besser" else "#c62828"))
                t.setItem(i, j, item)
        if self.variant_figure is not None:
            va.plot(items, rows, self.variant_figure)
            self.variant_canvas.draw_idle()
        self.variants = items
        self.variant_label.setText(f"<b>Basis:</b> {items[0].label} – verglichen mit "
                                   + ", ".join(v.label for v in items[1:]))
        self.center.setCurrentWidget(self.variant_tab)
        return True

    # ------------------------------------------------------------- Simulationen (wie „Projekte“ in Flow)
    def switch_simulation(self, name: str) -> bool:
        """Andere Simulation des Projekts aktivieren: Randbedingungen, Werkstoffe, Einstellungen und Läufe
        wechseln; Geometrie und Netz bleiben gemeinsam."""
        if self.project is None or self._busy() or name == self.project.active_sim:
            return False
        self.save()
        self.project.switch_sim(name)
        self.project.save()
        self.current_run = None
        self._features = None
        self._load_into_ui()
        runs = self.project.runs_of()
        if runs:
            self.show_run(runs[-1])
        elif self.geo is not None:
            self._show_geometry()
        self.refresh_case_list()
        self.stage_changed.emit(f"Simulation „{name}“ aktiv")
        self.state_changed.emit()
        return True

    def add_simulation(self, copy_active: bool = True, name: str | None = None) -> str | None:
        """Neue Simulation anlegen und aktivieren (Kopie der aktiven oder leer, d. h. ohne Randbedingungen)."""
        from PySide6.QtWidgets import QInputDialog

        if self.project is None or self._busy():
            return None
        if name is None:
            base = "Kopie von " + self.project.active_sim if copy_active else f"Simulation {len(self.project.sim_names()) + 1}"
            name, ok = QInputDialog.getText(self, "Neue Simulation", "Name:", text=self.project.unique_sim_name(base))
            if not ok or not name.strip():
                return None
        self.save()
        new = self.project.add_sim(name, copy_active)
        self.project.save()
        self.switch_simulation(new)
        return new

    def clone_simulation(self, name: str, with_results: bool = False, copy=None) -> str | None:
        """Aktive Simulation klonen und aktivieren, auf Wunsch mit ihren Läufen."""
        if self.project is None or self._busy():
            return None
        self.save()
        new = self.project.clone_sim(name, with_results, copy)
        self.project.save()
        self.switch_simulation(new)
        return new

    def rename_simulation(self, name: str, new: str | None = None) -> str | None:
        from PySide6.QtWidgets import QInputDialog

        if self.project is None or self._busy():
            return None
        if new is None:
            new, ok = QInputDialog.getText(self, "Simulation umbenennen", "Neuer Name:", text=name)
            if not ok:
                return None
        try:
            out = self.project.rename_sim(name, new)
        except ValueError as exc:
            QMessageBox.warning(self, "CFD Studio", str(exc))
            return None
        self.project.save()
        self._refresh_tree_keep()
        return out

    def delete_simulation(self, name: str, confirm: bool = True) -> bool:
        if self.project is None or self._busy() or len(self.project.sim_names()) < 2:
            return False
        n = len(self.project.runs_of(name))
        if confirm and QMessageBox.question(
                self, "Simulation löschen",
                f"Simulation „{name}“ mit {n} Läufen aus dem Projekt entfernen?\n"
                "Die Rechenordner bleiben auf der Festplatte, erscheinen aber nicht mehr in der Liste.",
        ) != QMessageBox.Yes:
            return False
        was_active = name == self.project.active_sim
        if was_active:
            self.save()
        self.project.delete_sim(name)
        self.project.save()
        if was_active:
            self.current_run = None
            self._features = None
            self._load_into_ui()
            runs = self.project.runs_of()
            if runs:
                self.show_run(runs[-1])
        else:
            self._refresh_tree_keep()
        return True

    def compare_simulations(self, names: list[str] | None = None) -> None:
        """Den jeweils letzten Lauf mehrerer Simulationen nebeneinander stellen (Vorgaben, Kennwerte, Prüfungen)."""
        if self.project is None:
            return
        parts = None
        if names is None:
            from cfd_studio.ui.compare_dialog import CompareDialog

            have = [n for n in self.project.sim_names() if self.project.runs_of(n)]
            if len(have) < 2:
                QMessageBox.information(self, "CFD Studio", "Zum Vergleich werden mindestens zwei Simulationen "
                                                            "mit je einem Lauf gebraucht.")
                return
            dlg = CompareDialog([(n, self.project.runs_of(n)[-1] if n in have else None,
                                  n == self.project.active_sim) for n in self.project.sim_names()], self)
            if not dlg.exec():
                return
            names, parts = dlg.names(), dlg.parts()
        pairs = [(n, self.project.runs_of(n)[-1]) for n in names if self.project.runs_of(n)]
        if len(pairs) < 2:
            QMessageBox.information(self, "CFD Studio", "Bitte mindestens zwei Simulationen mit Läufen markieren.")
            return
        self.compare_runs(pairs, parts)

    def compare_runs(self, pairs: list[tuple[str, str]] | None = None, parts: set[str] | None = None) -> None:
        """Läufe nebeneinander: ohne Angabe alle Läufe der aktiven Simulation, sonst ``[(Spaltenname, Lauf)]``."""
        from cfd_studio.postprocessing import cht_results

        runs = []
        for label, name in (pairs if pairs else [(r, r) for r in self.project.runs_of()]):
            data = self._run_data(name)
            if data is not None:
                runs.append((label, *data))
        if not runs:
            QMessageBox.information(self, "CFD Studio", "Noch keine abgeschlossene Berechnung.")
            return
        from cfd_studio.core.units import convert_rows

        header, rows = cht_results.compare_rows(runs, parts if isinstance(parts, set) else None)
        rows = [list(r) for r in convert_rows(rows)]
        t = self.compare
        t.setColumnCount(len(header))
        t.setHorizontalHeaderLabels(header)
        t.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                t.setItem(i, j, QTableWidgetItem(v))
        self.center.setCurrentWidget(t)

    def shutdown(self) -> None:
        """Laufende Aufgabe abbrechen (Hauptfenster wird geschlossen)."""
        self.stop_preview()
        if self._leak_stop is not None:
            self._leak_stop.set()
        if self._busy():
            self.cancel()
            if self.thread is not None:
                self.thread.quit()
                self.thread.wait(30_000)
        self.view3d.close()


__all__ = ["ChtPanel", "StageProgress", "format_remaining"]
