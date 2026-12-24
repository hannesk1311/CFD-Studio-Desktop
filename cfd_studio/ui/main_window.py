"""Hauptfenster von CFD Studio.

Arbeitsablauf: STEP-Fluidvolumen importieren → Flächen als Einlass, Auslass
oder Wand zuordnen → Netz erzeugen (snappyHexMesh) → rechnen → auswerten.

Aufbau nach Projektplan Phase 1: links Projektbaum, Mitte 3D-Ansicht,
Residuen und Ergebnisse, rechts Eigenschaften, unten Meldungen und Protokoll.
Die Oberfläche erzeugt keine OpenFOAM-Dateien selbst; sie ruft den
Arbeitsablauf in :mod:`cfd_studio.core.step_workflow` auf.
"""

from __future__ import annotations

import json
import shutil
import threading
import time
from pathlib import Path

from cfd_studio.core.step_file import DIALOG_FILTER as STEP_FILTER
from typing import Callable

import numpy as np
from PySide6.QtCore import QEventLoop, QSize, Qt, QThread, QUrl, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QDockWidget, QFileDialog, QMenu, QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem,
    QMainWindow, QPushButton, QToolButton, QVBoxLayout, QWidget,
    QProgressBar,
    QMessageBox, QPlainTextEdit, QScrollArea, QSplitter, QStackedWidget, QStyle, QTabWidget,
)

from cfd_studio.app.config import (
    APP_NAME, APP_VERSION, AppSettings, BackendUnavailable, create_backend, save_settings,
)
from cfd_studio.core import cht_project as cp
from cfd_studio.core import project_manager as pm
from cfd_studio.core import step_workflow as wf
from cfd_studio.core.resource_manager import (
    Hardware, detect_local_hardware, detect_wsl_hardware, estimate_memory_gb, memory_warning,
    suggest_processes,
)
from cfd_studio.core.validation_manager import ValidationReport, load_report
from cfd_studio.geometry.cad_import import (
    ROLES, StepGeometry, StepImportError, StepModel, check_roles, count_open_ends,
    extract_fluid_volume, inspect_step, merge_bodies, preview_mesh, suggest_roles,
)
from cfd_studio.physics.models import FlowSettings, Issue, Severity, TurbulenceModel, has_errors
from cfd_studio.postprocessing import calculations as calc
from cfd_studio.solver.openfoam_manager import (
    Backend, CaseRunner, WindowsBackend, WslBackend, is_slow_wsl_path, openfoam_path_problem,
)
from cfd_studio.ui import outputs
from cfd_studio.ui.geometry_panel import GeometryPanel
from cfd_studio.ui.mesh_panel import MeshPanel
from cfd_studio.postprocessing.features import (
    KINDS, PARAMETER_KINDS, ResultFeature, change_shown_field, default_features, new_feature,
)
from cfd_studio.ui.domain_page import DomainPage
from cfd_studio.ui.feature_editor import FeatureEditor
from cfd_studio.ui.widgets import fit_combos
from cfd_studio.ui.command_manager import CommandManager
from cfd_studio.ui.flow_commands import FlowCommands
from cfd_studio.ui.icons import icon
from cfd_studio.ui.physics_panel import PhysicsPanel
from cfd_studio.ui.side_panels import GroupPanel, RegionsPanel, StartPage
from cfd_studio.ui.project_panel import FEATURE_ROLE, INPUT_ROLE, PAGE_ROLE, RUN_ROLE, ProjectPanel
from cfd_studio.ui.shrink import fit_pages
from cfd_studio.core import project_delete
from cfd_studio.ui import base_mesh_view, insert_menu, local_mesh_page
from cfd_studio.ui.overlays import OverlayHost, StageSwitcher
from cfd_studio.ui.property_manager import FlowSidebar, group_page
from cfd_studio.ui.solver_monitor import SolverMonitor
from cfd_studio.ui.results_panel import ResultsPanel
from cfd_studio.ui.run_worker import JobWorker
from cfd_studio.ui.settings_dialog import SettingsDialog
from cfd_studio.ui.solver_panel import SolverPanel
from cfd_studio.ui.tree_help import page_heading
from cfd_studio.ui.view3d_panel import View3DPanel

PAGE_INDEX = {"geometry": 0, "physics": 1, "mesh": 2, "solver": 3, "regions": 4, "feature": 5, "group": 6, "domain": 7, "local": 8}
SEVERITY_ICON = {
    Severity.INFO: QStyle.SP_MessageBoxInformation,
    Severity.WARNING: QStyle.SP_MessageBoxWarning,
    Severity.ERROR: QStyle.SP_MessageBoxCritical,
}
# Netzqualität sperrt den Start nicht: der Benutzer kann neu vernetzen oder bewusst rechnen.
NON_BLOCKING = ("mesh_failed", "non_ortho", "skewness")


def _de(n: float) -> str:
    return f"{n:,.0f}".replace(",", ".")


def example_parent_dir() -> Path | None:
    """Ordner für Beispielprojekte: im Benutzerordner, sonst (bei Leerzeichen im
    Benutzernamen) im Laufwerksstamm, z. B. C:\\CFD_Studio_Projekte."""
    for base in (Path.home(), Path(Path.home().anchor or "/")):
        cand = base / "CFD_Studio_Projekte"
        if openfoam_path_problem(cand) is None:
            return cand
    return None


def parse_factors(text: str) -> tuple[float, ...]:
    """„0,5  0,75 1;1,5“ → (0.5, 0.75, 1.0, 1.5); leer bei ungültiger Eingabe."""
    import re

    try:
        return tuple(sorted({float(x.replace(",", ".")) for x in re.split(r"[\s;]+", text.strip()) if x}))
    except ValueError:
        return ()


class MainWindow(QMainWindow):
    OUTPUT_COLLAPSED_H = 62      # Reiterleiste + eine Meldungszeile
    OUTPUT_OPEN_H = 170

    def __init__(
        self,
        settings: AppSettings,
        settings_file: Path | None = None,
        backend_factory: Callable[[AppSettings], Backend] = create_backend,
        hardware: Hardware | None = None,
    ):
        super().__init__()
        self.settings = settings
        self.settings_file = settings_file
        self.backend_factory = backend_factory
        from cfd_studio.core import material_db

        # eigene Werkstoffe/Fluide (neben der Einstellungsdatei, sonst im Benutzerprofil)
        self.material_db_file = (Path(settings_file).parent / material_db.DB_FILE if settings_file
                                 else material_db.db_path())
        material_db.load_and_apply(self.material_db_file)
        from cfd_studio.core import units

        units.set_current(units.UnitSystem.from_dict(settings.units))
        self._hardware = hardware
        self.project = pm.Project(name="Unbenannt")
        self.step_model: StepModel | None = None
        self.surface = None                      # Vorschau-Oberfläche (PyVista)
        self.geometry: StepGeometry | None = None
        self.flow: FlowSettings | None = None
        self.mesh_result: wf.MeshResult | None = None
        self.issues: list[Issue] = []
        self.modified = False
        self.thread: QThread | None = None
        self.worker: JobWorker | None = None
        self.job_kind: str | None = None         # "mesh" | "run"
        self._loaded_regions: list[str] = []     # Fluidbereiche des gezeigten Laufs (leer: ein Fluid)
        self._run_options = None                 # letzte Wahl im Startdialog (ui.run_dialog.RunOptions)
        self._after_run: dict | None = None      # was nach dem laufenden Lauf passieren soll
        self.current_run: str | None = None
        self.cht = None                          # ChtPanel: Baugruppe mit Fluiden und Festkörpern
        self.ai_panel = None                     # KI-Assistent (Seitenleiste), erst bei Bedarf angelegt
        self.ai_dock = None
        self._import_busy = False                # Importschritt läuft (Ladebalken)

        self.resize(1440, 880)
        self._build_ui()
        self._build_actions()
        self._load_project_into_ui(self.project)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        self.tree = ProjectPanel()
        self._callouts: dict = {}                  # Fahnen der Randbedingungen, siehe _refresh_input_tree
        self.tree.page_selected.connect(self._on_page)
        self.tree.run_selected.connect(self._on_run_selected)

        self.view3d = View3DPanel(static=self.settings.view3d == "static", mouse=self.settings.mouse,
                                  mouse_opts=self._mouse_options())
        self.monitor = SolverMonitor()             # Rechenmonitor (Dock rechts)
        self.residual_plot = self.monitor.residual_plot
        self.monitor.cancel_requested.connect(lambda: self.cancel_job())
        self.results = ResultsPanel()
        self.results.report_requested.connect(lambda: self.create_report())
        self.results.images_requested.connect(self.manage_report_images)
        self.view3d.enable_report_snapshots(True)
        self.view3d.snapshot_requested.connect(lambda: self.snapshot_for_report())
        self.results.pump_requested.connect(lambda: self.edit_pump_curve())
        self.tree.delete_requested.connect(lambda name: self.delete_run(name))
        self.tree.note_requested.connect(lambda name: self.edit_note(name))
        self.tree.folder_requested.connect(
            lambda name: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.project.runs_dir() / name))))
        self.shown_run: str | None = None
        self.start_page = StartPage()
        self.start_page.action_requested.connect(self._on_start_action)
        self.start_page.recent_requested.connect(lambda path: self.open_project(Path(path)))
        self.start_page.set_recent(list(getattr(self.settings, "recent_projects", [])))
        self.tree.feature_selected.connect(self._edit_feature)
        self.tree.feature_toggled.connect(self._toggle_feature)
        self.tree.feature_insert.connect(lambda kind: self.insert_feature(kind))
        self.tree.feature_delete.connect(lambda i: self.delete_feature(i))
        self.tree.feature_duplicate.connect(lambda i: self.duplicate_feature(i))
        self.tree.input_selected.connect(self._on_input_selected)
        self.tree.edit_requested.connect(self._open_item)
        self.tree.project_action.connect(self._on_project_action)
        self.tree.project_state = self.project_action_state
        self.tree.domain_box_changed.connect(self.set_domain_box)
        self.tree.report_requested.connect(self._report_from_tree)
        self.tree.action_requested.connect(self._on_tree_action)
        self.tree.rename_requested.connect(lambda: (self._open_item(self.tree.currentItem()),
                                                    self.feature_editor.name.setFocus(),
                                                    self.feature_editor.name.selectAll()))
        self.tree.input_insert.connect(self._on_input_insert)
        self.tree.input_edit.connect(lambda _p, i: self._edit_refinement(self.mesh_panel.refinements[i].kind, i))
        self.tree.input_delete.connect(lambda _p, i: self.mesh_panel.remove_refinement(i))

        self.geometry_panel = GeometryPanel()
        self.physics_panel = PhysicsPanel()
        self.mesh_panel = MeshPanel()
        self.solver_panel = SolverPanel()
        self.regions_panel = RegionsPanel()
        self.feature_editor = FeatureEditor()
        self.feature_editor.changed.connect(self._on_feature_changed)
        self.feature_editor.delete_requested.connect(
            lambda: self.delete_feature(self.project.result_features.index(self.feature_editor.feature))
            if self.feature_editor.feature in self.project.result_features else None)
        self.regions_panel.changed.connect(self._on_regions_changed)
        self.regions_panel.add_requested.connect(lambda: self.add_region())
        self.regions_panel.remove_requested.connect(lambda name: self.remove_region(name))
        self.group_panel = GroupPanel()
        self.group_panel.insert_requested.connect(lambda kind: self.insert_feature(kind))
        self.domain_page = DomainPage(page_heading("Berechnungsraum", "domain"), symmetry=False)
        group_page(self.domain_page)
        self.domain_page.box_toggled.connect(self.set_domain_box)
        self.local_page = local_mesh_page.RefinementPage(self)
        self.pages = QStackedWidget()
        for panel in (self.geometry_panel, self.physics_panel, self.mesh_panel, self.solver_panel,
                      self.regions_panel, self.feature_editor, self.group_panel, self.domain_page, self.local_page):
            # jede Seite mit eigenem Bildlauf: passt sich der Breite an; nur eine wirklich breitere Seite
            # (z. B. Netz) bekommt eine waagrechte Leiste – sonst würden alle Seiten so breit wie die
            # breiteste und links abgeschnitten (wie bei Baugruppen)
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QScrollArea.NoFrame)
            area.setWidget(panel)
            self.pages.addWidget(area)
        self.geometry_panel.import_requested.connect(self.import_model)
        self.geometry_panel.roles_changed.connect(self._on_roles_changed)
        self.geometry_panel.face_selected.connect(self.view3d.set_highlight)
        self.view3d.face_picked.connect(self._on_face_picked)
        self.view3d.field_chosen.connect(self._on_field_chosen)
        self.feature_editor.parameter.context = self.view3d.parameter_context = self.parameter_context
        self.view3d.point_picked.connect(self._take_point)
        self.view3d.wants_face = lambda: self._feature_open() and self.feature_editor.wants_face()
        self.view3d.point_probed.connect(lambda text: self.stage_label.setText(text))
        self._connect_cut_tools()
        self.physics_panel.face_selected.connect(self._show_face)
        self.physics_panel.changed.connect(self._on_changed)
        self.mesh_panel.changed.connect(self._on_changed)
        self.mesh_panel.generate_requested.connect(self.start_mesh)
        self.mesh_panel.edit_refinement_requested.connect(self._edit_refinement)
        self.mesh_panel.refinement_selected.connect(self._show_refinements)
        self.solver_panel.changed.connect(self._on_changed)
        fit_combos(self.pages)
        # Aufbau wie SolidWorks Flow Simulation: links feste Spalte (Icon-Leiste, Analysebaum, darunter die
        # Eigenschaften), rechts die Grafik. Keine Teiler zum Verschieben.
        self.graphics_host = OverlayHost()
        self.graphics_host.setMinimumHeight(340)      # die Grafik wird nie von Kennwerten verdrängt
        host_layout = QVBoxLayout(self.graphics_host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.addWidget(self.view3d)        # die Grafik ist immer sichtbar
        # Startseite als Overlay über der leeren Grafik
        self.start_page.setParent(self.graphics_host)
        self.start_page.setAutoFillBackground(True)
        self.graphics_host.start_page = self.start_page
        # Kennwerte und Diagramme als Streifen unter der Grafik statt als Reiter über ihr
        self.results_side = QWidget()
        side_layout = QVBoxLayout(self.results_side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(0)
        side_head = QHBoxLayout()
        side_head.setContentsMargins(8, 4, 4, 4)
        side_title = QLabel("Kennwerte und Diagramme")
        side_title.setStyleSheet("font-weight: 600;")
        side_close = QPushButton("Schließen")
        side_close.clicked.connect(lambda: self.center.setCurrentWidget(self.view3d))
        side_head.addWidget(side_title, 1)
        side_head.addWidget(side_close)
        side_layout.addLayout(side_head)
        side_layout.addWidget(self.results, 1)
        self.results_side.setFixedHeight(300)
        self.results_side.hide()
        self.center = StageSwitcher(self.graphics_host, self.start_page, self.results_side,
                                    self.view3d, self.results)
        self.center.setCurrentWidget(self.start_page)     # ohne Projekt: Startseite über der Grafik
        self.tree.setMinimumHeight(0)
        # Aufbau wie SolidWorks Flow: links Analysebaum oder Eigenschaften (✓ ✗), rechts die Ansicht
        for panel, first in ((self.geometry_panel, "STEP-Datei"), (self.physics_panel, "Fluid"),
                             (self.mesh_panel, ""), (self.solver_panel, "Abbruchkriterien"),
                             (self.regions_panel, "Fluid-Teilgebiete")):
            group_page(panel, first)
        fit_pages(self.pages)                     # große Schrift: nichts breiter als die Spalte
        self.sidebar = FlowSidebar(self.tree, self.pages, 380)
        self.sidebar.item_opened.connect(self._open_item)
        self.sidebar.page_opened.connect(lambda: self.open_page())
        self.center.on_change = lambda w: self._sync_view_actions()
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        stage_col = QWidget()                      # Grafik oben, Kennwerte als Streifen darunter
        stage_layout = QVBoxLayout(stage_col)
        stage_layout.setContentsMargins(0, 0, 0, 0)
        stage_layout.setSpacing(0)
        stage_layout.addWidget(self.graphics_host, 1)
        stage_layout.addWidget(self.results_side)
        splitter.addWidget(self.sidebar)
        splitter.addWidget(stage_col)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([380, 1200])
        # Einzelfluid-Analyse oder Baugruppe mit Fluiden und Festkörpern (ChtPanel) – gleiche
        # Werkzeugleiste, gleiches Protokoll; nur Analysebaum und Eigenschaften unterscheiden sich
        self.modes = QStackedWidget()
        self.modes.addWidget(splitter)
        # Rechenmonitor rechts neben der Grafik; er lässt sich abdocken und schließen
        self.monitor_dock = QDockWidget("Rechenmonitor", self)
        self.monitor_dock.setObjectName("monitorDock")
        self.monitor_dock.setWidget(self.monitor)
        self.monitor_dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable
                                      | QDockWidget.DockWidgetClosable)
        self.addDockWidget(Qt.RightDockWidgetArea, self.monitor_dock)
        self.monitor_dock.hide()
        self.monitor_dock.visibilityChanged.connect(lambda v: self._sync_view_actions())

        self.messages = QListWidget()
        self.messages.itemDoubleClicked.connect(self._apply_suggestion)
        self.messages.setWordWrap(True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.log.setStyleSheet("font-family: Consolas, 'DejaVu Sans Mono', monospace; font-size: 9pt;")
        self.bottom_tabs = QTabWidget()
        self.bottom_tabs.addTab(self.messages, "Meldungen")
        self.bottom_tabs.addTab(self.log, "Protokoll")
        # Meldungen und Protokoll fest unter der Arbeitsfläche: kein Dock zum Verschieben
        self.bottom_tabs.setMinimumHeight(60)
        self.bottom_tabs.setTabText(0, "Ausgabemeldungen")
        vsplit = QSplitter(Qt.Vertical)             # Ausgabefenster unten, in der Höhe verschiebbar
        vsplit.setChildrenCollapsible(True)
        vsplit.addWidget(self.modes)
        vsplit.addWidget(self.bottom_tabs)
        vsplit.setStretchFactor(0, 1)
        vsplit.setStretchFactor(1, 0)
        vsplit.setSizes([800, self.OUTPUT_COLLAPSED_H])
        self.output_split = vsplit
        self.setCentralWidget(vsplit)
        # Ausgabefeld: standardmäßig nur Reiterleiste plus eine Zeile, bei Warnung/Fehler klappt es auf
        self._output_open = False
        self.output_toggle = QToolButton()
        self.output_toggle.setAutoRaise(True)
        self.output_toggle.setArrowType(Qt.UpArrow)
        self.output_toggle.setToolTip("Ausgabemeldungen auf- oder zuklappen")
        self.output_toggle.clicked.connect(lambda: self.set_output_open(not self._output_open))
        self.bottom_tabs.setCornerWidget(self.output_toggle, Qt.TopRightCorner)
        self.bottom_tabs.tabBarClicked.connect(self._on_output_tab_clicked)
        self.bottom_tabs.setMinimumHeight(34)                # mindestens die Reiterleiste bleibt sichtbar

        self.stage_label = QLabel("Bereit")
        self.re_label = QLabel()
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(260)
        self.progress.setTextVisible(True)
        self.progress.hide()
        self.statusBar().addWidget(self.stage_label, 1)
        self.statusBar().addPermanentWidget(self.progress)
        self.statusBar().addPermanentWidget(self.re_label)

    def _toggle_sidebar(self, on: bool) -> None:
        self.sidebar.setVisible(on)
        if self.cht is not None:
            self.cht.sidebar.setVisible(on)

    def _sync_view_actions(self) -> None:
        """Haken im Menü Ansicht nachziehen, ohne die Schalter auszulösen."""
        for act, on in ((self.act_view_results, self.center.currentWidget() is self.results),
                        (self.act_view_monitor, self.monitor_dock.isVisible())):
            if act.isChecked() != on:
                act.blockSignals(True)
                act.setChecked(on)
                act.blockSignals(False)

    def _show_monitor(self) -> None:
        """Rechenmonitor rechts einblenden (ersetzt den früheren Reiter „Konvergenz“)."""
        self.monitor_dock.show()
        self.monitor_dock.raise_()

    def _build_actions(self) -> None:
        mk = self._action
        self.act_new = mk("&Neues Projekt …", QKeySequence.New, lambda: self.run_wizard(), QStyle.SP_FileIcon)
        self.act_new.setToolTip("Neues Projekt mit dem Assistenten anlegen")
        self.act_new_template = mk("Neu aus &Vorlage …", None, lambda: self.new_from_template())
        self.act_general = mk("&Allgemeine Einstellungen …", None, lambda: self.edit_general_settings())
        self.act_general.setToolTip("Analysetyp, Fluide, Werkstoff, Außenwand und Anfangsbedingungen des Projekts "
                                    "ändern; andere Eingaben bleiben")
        self.act_template = mk("Vorlage &erstellen …", None, lambda: self.create_template())
        self.act_clone = mk("Projekt &klonen …", None, lambda: self.clone_project())
        self.act_delete_project = mk("Projekt lö&schen …", None, lambda: self.delete_project())
        self.act_open_folder = mk("Projekt&verzeichnis öffnen", None, self.open_project_folder)
        self.act_geo_check = mk("&Geometrie prüfen …", None, lambda: self.cht.open_check())
        self.act_geo_check.setToolTip("Bauteile an- und abwählen, Dichtheit, Fluidvolumen und Öffnungen prüfen")
        self.act_lids = mk("&Deckel erstellen …", None, lambda: self.cht.open_lids())
        self.act_lids.setToolTip("Öffnungen des Modells mit Deckeln verschließen")
        self.act_leak = mk("&Leckage suchen …", None, lambda: self.cht.open_leak())
        self.act_leak.setToolTip("Den Weg zeigen, auf dem der Strömungsraum nach außen offen ist")
        self.act_open = mk("Projekt ö&ffnen …", QKeySequence.Open, self.open_project, QStyle.SP_DirOpenIcon)
        self.act_save = mk("&Speichern", QKeySequence.Save, self.save_project, QStyle.SP_DialogSaveButton)
        self.act_save_as = mk("Speichern &unter …", QKeySequence.SaveAs, self.save_project_as)
        self.act_import = mk("STEP &importieren …", QKeySequence("Ctrl+I"), lambda: self.import_model(),
                             QStyle.SP_FileDialogNewFolder)
        self.act_report = mk("&Bericht erstellen (PDF) …", QKeySequence("Ctrl+P"), lambda: self.create_report())
        self.act_report.setEnabled(False)
        outputs.set_target(self._output_target)
        self.act_report_as = mk("Bericht speichern &unter … (PDF/Word)", None, lambda: self.create_report(ask=True))
        self.act_report_as.setEnabled(False)
        self.act_report_template = mk("Berichts&vorlage (Logo, Kapitel) …", None, self.edit_report_template)
        self.act_quit = mk("&Beenden", QKeySequence.Quit, self.close)
        self.act_mesh = mk("&Netz erzeugen", QKeySequence("F6"), self.start_mesh,
                           QStyle.SP_FileDialogDetailedView)
        self.act_run = mk("Berechnung &starten …", QKeySequence("F5"), lambda: self.open_run_dialog(),
                          QStyle.SP_MediaPlay)
        self.act_calc_options = mk("Berechnungs&optionen …", None, lambda: self.open_calculation_options())
        self.act_cancel = mk("&Abbrechen", QKeySequence("Shift+F5"), self.cancel_job, QStyle.SP_MediaStop)
        self.act_study = mk("Netz&studie (3 Netze) …", QKeySequence("F7"), self.start_study)
        self.act_curve = mk("&Kennlinie (Druckverlust über Volumenstrom) …", QKeySequence("F8"),
                            lambda: self.start_curve())
        self.act_settings = mk("&Einstellungen …", None, self.edit_settings)
        self.act_base_mesh = mk("&Basisnetz anzeigen", None, lambda: None)
        self.act_base_mesh.setCheckable(True)
        self.act_base_mesh.setIcon(icon("mesh"))
        self.act_base_mesh.setToolTip("Das Hintergrundgitter (Grundzellen) um das Modell in der Grafik zeigen")
        self.act_base_mesh.toggled.connect(self.set_base_mesh)
        self.act_material_db = mk("&Werkstoff- und Fluiddatenbank …", None, self.edit_material_db)
        self.act_check = mk("&Systemprüfung …", None, self.system_check)
        self.act_selftest = mk("&Selbsttest (Beispiel rechnen) …", None, self.run_selftest)
        self.act_about = mk("Ü&ber CFD Studio", None, self.about)
        self.act_update = mk("Nach &Updates suchen …", None, lambda: self.check_updates())
        self.act_ai_help = mk("&KI-Hilfe: Frage vorbereiten …", None, lambda: self.ai_help())
        self.act_mouse = mk("&Maussteuerung ausprobieren …", None, lambda: self.show_mouse_dialog())
        self.act_assistant = mk("KI-&Assistent (Simulation im Chat) …", QKeySequence("Ctrl+Shift+A"),
                                lambda: self.show_assistant())
        self.act_chat_bridge = mk("&Chat-Brücke (Copilot ohne Dateizugriff) …", None, lambda: self.show_chat_bridge())
        self.act_example = mk("&Beispielprojekt öffnen (90°-Rohrbogen)", None, lambda: self.open_example())
        self.act_example_bundle = mk("Beispiel &Wärmetauscher öffnen (Rohrbündel, fertig gerechnet, Abgas/Wasser)", None,
                                     lambda: self.open_example_bundle())
        self.act_help = mk("CFD Studio &Hilfe", QKeySequence("F1"), lambda: self.show_help())
        self.act_help.setShortcutContext(Qt.ApplicationShortcut)
        self.act_guide_start = mk("&Erste Schritte", None, lambda: self._open_doc("erste_schritte.md"))
        self.act_guide_heat = mk("Anleitung &Wärmeübertragung", None,
                                 lambda: self._open_doc("anleitung_waermeuebertragung.md"))
        self.act_guide_quality = mk("Leitfaden &saubere CFD-Ergebnisse", None,
                                    lambda: self._open_doc("leitfaden_ergebnisqualitaet.md"))

        menu = self.menuBar()
        m_file = menu.addMenu("&Datei")
        for a in (self.act_new, self.act_new_template, self.act_open, self.act_save, self.act_save_as):
            m_file.addAction(a)
        m_file.addSeparator()
        m_file.addAction(self.act_import)
        m_file.addAction(self.act_report)
        m_file.addAction(self.act_report_as)
        m_file.addAction(self.act_report_template)
        self.recent_menu = m_file.addMenu("Zuletzt geöffnet")
        self._update_recent_menu()
        m_file.addSeparator()
        m_file.addAction(self.act_quit)
        m_project = self.m_project = menu.addMenu("&Projekt")
        for a in (self.act_general, None, self.act_geo_check, self.act_lids, self.act_leak, None, self.act_template,
                  self.act_clone, None, self.act_open_folder, self.act_delete_project):
            m_project.addSeparator() if a is None else m_project.addAction(a)
        m_view = menu.addMenu("&Ansicht")
        self.act_view_sidebar = m_view.addAction("Analysebaum und Eigenschaften")
        self.act_view_sidebar.setCheckable(True)
        self.act_view_sidebar.setChecked(True)
        self.act_view_sidebar.toggled.connect(self._toggle_sidebar)
        self.act_view_results = m_view.addAction("Kennwerte und Diagramme")
        self.act_view_results.setCheckable(True)
        self.act_view_results.toggled.connect(
            lambda on: self.center.setCurrentWidget(self.results if on else self.view3d))
        self.act_view_tabs = m_view.addAction("Ergebnisleiste (Reiter unter der Grafik)")
        self.act_view_tabs.setCheckable(True)
        self.act_view_tabs.setChecked(True)
        self.act_view_tabs.setShortcut(QKeySequence("Ctrl+Shift+E"))
        self.act_view_tabs.setToolTip("Reiter unter der Grafik ein- oder ausblenden (Baugruppen-Wärmetauscher)")
        self.act_view_tabs.setEnabled(False)
        self.act_view_tabs.toggled.connect(
            lambda on: self.cht.center.set_bar_visible(on) if self.cht is not None else None)
        self.act_view_monitor = m_view.addAction("Rechenmonitor")
        self.act_view_monitor.setCheckable(True)
        self.act_view_monitor.toggled.connect(lambda on: self.monitor_dock.setVisible(on))
        self.act_view_output = m_view.addAction("Ausgabemeldungen")
        self.act_view_output.setCheckable(True)
        self.act_view_output.setChecked(True)
        self.act_view_output.toggled.connect(self.bottom_tabs.setVisible)
        m_view.addAction(self.act_base_mesh)
        m_view.addAction("Netzvorschau im Schnitt …", lambda: self.cht.show_mesh_preview() if self.cht else None)
        m_view.addSeparator()
        m_view.addAction(self.act_assistant)
        m_run = self.m_run = menu.addMenu("&Berechnung")
        for a in (self.act_mesh, self.act_run, self.act_calc_options, self.act_study, self.act_curve,
                  self.act_cancel):
            m_run.addAction(a)
        m_run.addSeparator()
        self.act_fem = m_run.addAction("&Festigkeit rechnen (FEM, nach CFD) …")
        self.act_fem.setToolTip("Wärmespannungen mit CalculiX aus den Temperaturen des angezeigten Laufs "
                                "(nur Baugruppen-Wärmetauscher)")
        self.act_fem.triggered.connect(lambda: self.cht.start_fem() if self.cht is not None else None)
        self.act_fem.setEnabled(False)
        m_run.addSeparator()
        self.act_batch = m_run.addAction("&Stapelverarbeitung …")
        self.act_batch.triggered.connect(lambda: self.start_batch())
        m_tools = menu.addMenu("E&xtras")
        m_tools.addAction(self.act_settings)
        m_tools.addAction(self.act_mouse)
        m_tools.addAction(self.act_material_db)
        m_tools.addAction(self.act_check)
        m_tools.addAction(self.act_selftest)
        m_tools.addSeparator()
        m_tools.addAction(self.act_assistant)
        m_tools.addAction(self.act_chat_bridge)
        m_help = menu.addMenu("&Hilfe")
        m_help.addAction(self.act_help)
        m_help.addSeparator()
        m_help.addAction(self.act_guide_start)
        m_help.addAction(self.act_example)
        m_help.addAction(self.act_example_bundle)
        m_help.addAction(self.act_guide_heat)
        m_help.addAction(self.act_guide_quality)
        m_help.addSeparator()
        m_help.addAction(self.act_assistant)
        m_help.addAction(self.act_ai_help)
        m_help.addAction(self.act_update)
        m_help.addAction(self.act_about)

        # Menü „Einfügen“ wie in SolidWorks Flow: Eingaben und Darstellungen
        self.act_insert = {kind: mk(label, None, lambda _=False, k=kind: self.insert_feature(k))
                           for kind, label in KINDS.items()}
        for kind, a in self.act_insert.items():
            a.setIcon(icon(kind))
            a.setToolTip(f"{a.text()} einfügen. Der Eintrag steht im Analysebaum und gilt für jeden Lauf.")
        m_insert = QMenu("&Einfügen", self)
        for a in self.act_insert.values():
            m_insert.addAction(a)
        self.menuBar().insertMenu(self.m_run.menuAction(), m_insert)
        # Eingaben einfügen: in beiden Betriebsarten, je nach Modus an die passende Stelle weitergereicht
        self.act_input = {key: mk(label, None, slot) for key, label, slot in (
            ("region", "&Teilgebiet …", self._cmd_region), ("material", "&Material …", self._cmd_material),
            ("boundary", "&Randbedingung …", self._cmd_boundary), ("goal", "&Ziel …", self._cmd_goal),
            ("local_mesh", "&Lokales Netz …", self._cmd_local_mesh))}
        for key, sym, tip in (("region", "regions", "Fluid-Teilgebiete festlegen: Fluid, Zustand, Bereich"),
                              ("material", "material", "Stoffwerte der Fluide bzw. Werkstoffe der Bauteile"),
                              ("boundary", "inlet", "Einlass, Auslass oder Wandbedingung festlegen"),
                              ("goal", "goal", "Ziel einfügen: Größe, die während der Rechnung verfolgt wird"),
                              ("local_mesh", "refine", "Netz an einer Stelle feiner machen")):
            self.act_input[key].setIcon(icon(sym))
            self.act_input[key].setToolTip(tip)
        self.act_param = mk("&Parameterstudie …", None, lambda: self.cht.start_study() if self.cht is not None else None)
        self.act_param.setToolTip("Einen Eingabewert variieren und die Ergebnisse vergleichen")
        m_insert.insertActions(self.act_insert["cut"], list(self.act_input.values()))
        self.m_devices = QMenu("Bauteile und Me&dien", self)          # poröses Medium, Lüfter … (nur Baugruppe)
        self.m_devices.aboutToShow.connect(self._fill_devices_menu)
        m_insert.insertMenu(self.act_insert["cut"], self.m_devices)
        m_insert.insertSeparator(self.act_insert["cut"])
        self.insert_extras = insert_menu.InsertExtras(self, m_insert)
        self.m_run.insertAction(self.act_curve, self.act_param)
        for a, name in ((self.act_new, "wizard"), (self.act_new_template, "new_project"), (self.act_open, "open"),
                        (self.act_save, "save"), (self.act_import, "import"), (self.act_general, "options"),
                        (self.act_template, "report"), (self.act_clone, "clone"), (self.act_report, "report"),
                        (self.act_geo_check, "check_geometry"), (self.act_lids, "lid"), (self.act_leak, "leak"),
                        (self.act_mesh, "mesh"), (self.act_run, "run"), (self.act_cancel, "stop"),
                        (self.act_study, "study"), (self.act_curve, "values"), (self.act_param, "values"),
                        (self.act_fem, "fem"), (self.act_batch, "batch"), (self.act_view_monitor, "monitor"),
                        (self.act_material_db, "database"), (self.insert_extras.mesh, "mesh"),
                        (self.insert_extras.goals, "goal"), (self.insert_extras.animation.menuAction(), "animation"),
                        (self.insert_extras.export.menuAction(), "export")):
            a.setIcon(icon(name))

        # Befehlsleiste und „Extras ▸ Alle Befehle“
        self.flow_commands = FlowCommands(self)
        self.commands = CommandManager(self.flow_commands.ribbon_groups(), self)
        self.addToolBar(self.commands)
        m_tools.insertMenu(self.act_settings, self.flow_commands.flow_menu())
        m_tools.insertSeparator(self.act_settings)
        self._build_quick_access()

    def _build_quick_access(self) -> None:
        """Kleine Knöpfe rechts in der Menüleiste, wie die Symbolleiste oben in SolidWorks."""
        bar = QWidget(self.menuBar())           # mit Elternteil, sonst räumt PySide das Widget wieder ab
        bar.setObjectName("quickAccess")
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 6, 0)
        row.setSpacing(1)
        for a in (self.act_new, self.act_open, self.act_save, self.act_import, self.act_report):
            b = QToolButton()
            b.setDefaultAction(a)
            b.setToolButtonStyle(Qt.ToolButtonIconOnly)
            b.setIconSize(QSize(18, 18))
            b.setAutoRaise(True)
            b.setAccessibleName(a.text().replace("&", ""))
            row.addWidget(b)
        self.menuBar().setCornerWidget(bar, Qt.TopRightCorner)

    # ------------------------------------------------- Befehle „Eingabe“ für beide Betriebsarten
    def _cmd_open_page(self, page: str) -> None:
        self.tree.select_page(page)
        item = self.tree.currentItem()
        if item is not None:
            self._open_item(item)

    def _fill_devices_menu(self) -> None:
        self.m_devices.clear()
        for text, sym, slot in self.cht.device_choices()[1:] if self.cht is not None else []:   # ohne „Teilgebiet“
            self.m_devices.addAction(icon(sym), text, slot)

    def _cmd_region(self) -> None:
        self.cht.open_input("fluids", "regions") if self._assembly_mode() else self._cmd_open_page("regions")

    def _cmd_material(self) -> None:
        self.cht.open_input("solids", "material") if self._assembly_mode() else self._cmd_open_page("physics")

    def _cmd_boundary(self) -> None:
        if not self._assembly_mode():
            self._on_input_insert("physics", "boundary")
            return
        from PySide6.QtGui import QCursor

        menu = QMenu(self)
        for text, sym, slot in self.cht.boundary_choices():
            menu.addAction(icon(sym), text, slot)
        menu.exec(QCursor.pos())

    def _cmd_goal(self) -> None:
        if self._assembly_mode():
            self.cht.insert_goal()

    def _cmd_local_mesh(self) -> None:
        if self._assembly_mode():
            self.cht.add_local_mesh()
            return
        from PySide6.QtGui import QCursor

        from cfd_studio.meshing.mesh_settings import KIND_LABELS

        menu = QMenu(self)
        for kind, label in KIND_LABELS.items():
            menu.addAction(f"{label} …", lambda k=kind: self._on_input_insert("mesh", k))
        menu.exec(QCursor.pos())

    def _action(self, text, shortcut, slot, icon=None) -> QAction:
        a = QAction(text, self)
        if shortcut is not None:
            a.setShortcut(shortcut)
        if icon is not None:
            a.setIcon(self.style().standardIcon(icon))
        a.triggered.connect(slot)
        return a

    # ------------------------------------------------------------- Projekt
    def _load_project_into_ui(self, project: pm.Project) -> None:
        self.project = project
        self.step_model = self.surface = self.geometry = self.mesh_result = None
        self.sidebar.show_tree()                   # anderes Projekt: nichts mehr offen
        self.physics_panel.set_flow(project.flow)
        if not project.inlet_set:
            self.physics_panel.open_inlet()
        self.mesh_panel.set_settings(project.mesh_settings)
        self.solver_panel.set_values(project.flow.controls, project.profile)
        self._apply_tree_folders()
        self.tree.set_project(project)
        self.residual_plot.clear()
        self._set_shown_run(None)
        self.results.clear()
        self.results.summary.setText("Noch keine Ergebnisse.")
        self.results.set_case(None)
        self.geometry_panel.clear()
        self.view3d.clear()
        step = project.step_path() if project.path else None
        if step is not None and step.exists():
            try:
                self._set_step(step, project.face_roles or None)
            except StepImportError as exc:
                self.view3d.clear(f"STEP-Datei konnte nicht gelesen werden:\n{exc}")
        if project.path is not None:
            self.mesh_result = wf.read_mesh_result(project.mesh_dir())
        self._load_region_models()
        self._revalidate()
        self._set_modified(False)
        # ohne Geometrie die Startseite zeigen, sonst die Grafik
        self.center.setCurrentWidget(self.start_page if self.step_model is None else self.view3d)
        self._show_mode()
        self._update_base_mesh()

    # ------------------------------------------------- Baugruppe (Fluide + Festkörper)
    def _assembly_mode(self) -> bool:
        return self.project.analysis == "assembly" and self.project.path is not None

    def _cht_file(self, directory: Path | None = None) -> Path:
        d = directory or self.project.directory
        default = d / ("baugruppe" + cp.SUFFIX)
        if default.exists():
            return default
        return next(iter(sorted(d.glob("*" + cp.SUFFIX))), default)

    def _on_cht_run_started(self, info: dict) -> None:
        self.monitor.start(**info)
        self._show_monitor()

    def _on_cht_run_data(self, goals: list, history: dict) -> None:
        self.monitor.set_goals(goals)
        self.monitor.set_region_residuals(history)

    def _cht_panel(self):
        if self.cht is None:
            from cfd_studio.ui.cht_panel import ChtPanel

            self.cht = ChtPanel(self.settings, self.backend_factory, log=self.log)
            self.cht.external_busy = lambda: self.ai_panel is not None and self.ai_panel.heavy_running()
            self.cht.state_changed.connect(self._update_actions)
            self.cht.state_changed.connect(self._update_base_mesh)
            for field in (self.cht.cell, self.cht.stretch):
                field.valueChanged.connect(self._update_base_mesh)
            self.cht.run_started.connect(self._on_cht_run_started)
            self.cht.run_data.connect(self._on_cht_run_data)
            self.cht.run_ended.connect(self.monitor.finish)
            self.cht.stage_changed.connect(self.stage_label.setText)
            self.cht.progress_changed.connect(self._on_cht_progress)
            self.cht.project_action.connect(self._on_project_action)
            self.cht.project_state = self.project_action_state
            self.cht.import_handler = self.import_model       # Baum: gleicher Weg wie „STEP importieren“
            self.cht.run_requested.connect(lambda: self.open_run_dialog())
            self.cht.run_done.connect(self._on_run_done)
            self.cht.report_requested.connect(self._report_from_tree)
            self.cht.domain_box_changed.connect(self.set_domain_box)
            self.cht.goal_order_changed.connect(lambda *_: self._save_settings())
            self.cht.center.on_bar_toggled = self.act_view_tabs.setChecked   # Knopf/Griff ↔ Menüpunkt
            self.flow_commands.watch_view(self.cht.view3d)
            self.modes.addWidget(self.cht)
        return self.cht

    def _show_mode(self) -> None:
        self.act_view_tabs.setEnabled(self._assembly_mode())
        if self._assembly_mode():
            panel = self._cht_panel()
            panel.open_project(self._cht_file(), self.project.name)
            self.modes.setCurrentWidget(panel)
            self.messages.clear()
            self._update_output_alert()
        else:
            self.modes.setCurrentIndex(0)
        self._update_actions()

    def _on_cht_progress(self, frac: float, text: str) -> None:
        if frac <= -2:
            self.progress.hide()
            return
        self.progress.show()
        if frac < 0:
            self.progress.setRange(0, 0)          # unbestimmt (läuft)
            return
        self.progress.setMaximumWidth(340)
        self.progress.setMinimumWidth(300)
        self.progress.setRange(0, 1000)
        self.progress.setValue(int(frac * 1000))
        eta = text.rsplit(" – ", 1)[-1] if " – " in text else ""
        self.progress.setFormat("%p %" + (f" – {eta.replace('%', '%%')}" if eta else ""))

    def new_assembly_project(self, parent: Path | None = None, name: str | None = None,
                             step: Path | None = None) -> bool:
        """Neues Projekt für eine Baugruppe mit Deckeln (mehrere Fluide, Festkörper mit Werkstoffen)."""
        if self._busy() or not self._confirm_discard():
            return False
        if name is None:
            name, ok = QInputDialog.getText(self, "Neues Projekt – Baugruppe mit Fluiden und Festkörpern",
                                            "Projektname:", text="Waermetauscher")
            if not ok or not name.strip():
                return False
        if parent is None:
            start = example_parent_dir()
            d = QFileDialog.getExistingDirectory(self, "Übergeordneten Ordner wählen (ohne Leerzeichen im Pfad)",
                                                 str(start) if start else "")
            if not d:
                return False
            parent = Path(d)
        problem = openfoam_path_problem(Path(parent) / pm.safe_name(name.strip()))
        if problem:
            QMessageBox.critical(self, APP_NAME, problem + "\n\nBitte einen anderen Ordner wählen, z. B. "
                                 "C:\\Users\\<Name>\\CFD_Studio_Projekte.")
            return False
        previous = self.project
        try:
            project = pm.create_project(Path(parent), name.strip())
        except pm.ProjectError as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
            return False
        project.analysis = "assembly"
        pm.save_project(project)
        self._remember(project.path)
        self._load_project_into_ui(project)
        if self.import_model(step) is False:
            self._abandon_new_project(project, previous)
            return False
        return True

    def _abandon_new_project(self, project: pm.Project, previous: pm.Project) -> None:
        """Anlegen abgebrochen oder gescheitert: das halbe Projekt entfernen und wieder zeigen, was vorher offen
        war. Gelöscht wird nur der Ordner, den ``create_project`` gerade leer angelegt hat."""
        if self.cht is not None:
            self.cht.stop_preview()
            self.cht._pending_setup = None
        shutil.rmtree(project.directory, ignore_errors=True)
        self.settings.recent_projects = [r for r in self.settings.recent_projects if r != str(project.path)]
        self._save_settings()
        self._update_recent_menu()
        if previous.path is not None and previous.path.exists():
            previous = pm.load_project(previous.path)
        self._load_project_into_ui(previous)
        self.stage_label.setText("Kein Projekt angelegt.")

    def _open_legacy_cht(self, path: Path) -> pm.Project:
        """Altes Wärmetauscher-Projekt (nur .cfdcht) → Projektdatei daneben anlegen."""
        cht = cp.load(path)
        existing = sorted(path.parent.glob("*" + pm.SUFFIX))
        if existing:
            project = pm.load_project(existing[0])
        else:
            project = pm.Project(name=cht.name, path=path.parent / (pm.safe_name(cht.name) + pm.SUFFIX))
        project.analysis = "assembly"
        pm.save_project(project)
        return project

    def _set_modified(self, modified: bool) -> None:
        self.modified = modified
        where = f" – {self.project.path}" if self.project.path else ""
        self.setWindowTitle(f"{'*' if modified else ''}{self.project.name}{where} – {APP_NAME}")

    def _has_unsaved(self) -> bool:
        """Ungespeichertes im Projekt, auch Angaben, die erst in den Feldern der Baugruppe stehen."""
        return bool(self.modified or (self._assembly_mode() and self.cht is not None and self.cht.unsaved()))

    def _confirm_discard(self, fields: bool = True) -> bool:
        """``fields``: auch Angaben prüfen, die erst in den Feldern der Baugruppe stehen."""
        if not (self._has_unsaved() if fields else self.modified):
            return True
        answer = QMessageBox.question(
            self, APP_NAME, "Das Projekt wurde geändert. Änderungen speichern?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
        )
        if answer == QMessageBox.Save:
            return self.save_project()
        return answer == QMessageBox.Discard

    def run_wizard(self, values: dict | None = None) -> pm.Project | None:
        """Neues Projekt oder neue Simulation mit dem Assistenten (wie der Wizard in SolidWorks Flow).

        Alle Angaben kommen im Projekt an; Ein- und Auslässe legt man danach im Analysebaum fest."""
        from cfd_studio.core.project_setup import ProjectSetup

        if self._busy() or not self._confirm_discard():
            return None
        if values is None:
            from cfd_studio.ui.project_wizard import ProjectWizard

            wiz = ProjectWizard(example_parent_dir() or Path.home(), self, self.settings.units, self._open_model())
            if not wiz.exec():
                return None
            values = wiz.values()
        setup = ProjectSetup.from_dict(values["setup"])
        self._use_units(values.get("units"))
        if values.get("mode") == "simulation":
            if self.cht.add_simulation(copy_active=False, name=values["name"]) is None:
                return None
            self.cht.apply_project_setup(setup)
            self.stage_label.setText("Simulation angelegt – Ein- und Auslässe im Analysebaum festlegen.")
            return self.project
        previous = self.project
        try:
            Path(values["folder"]).mkdir(parents=True, exist_ok=True)
            project = pm.create_project(Path(values["folder"]), values["name"])
        except (pm.ProjectError, OSError) as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
            return None
        project.comment = values.get("comment", "")
        self._remember(project.path)
        if setup.external:
            made = self._create_external(project, Path(values["step"]), setup)
        else:
            made = self._create_from_setup(project, Path(values["step"]), setup, body=values.get("body", ""))
        if made is None:
            self._abandon_new_project(project, previous)
        return made

    def _on_project_action(self, key: str) -> None:
        {"general": self.edit_general_settings, "template": self.create_template, "clone": self.clone_project,
         "tree": self.customize_tree, "run": self.open_run_dialog, "delete": self.delete_project,
         "study": self.act_param.trigger,
         "folder": self.open_project_folder, "base_mesh": self.act_base_mesh.toggle}[key]()

    def project_action_state(self, key: str) -> tuple:
        """(bedienbar, angehakt) der Einträge im Kontextmenü des Projektnamens."""
        busy = self._busy()
        if key == "run":
            return self.act_run.isEnabled(), None
        if key == "study":                                # Parameterstudie gibt es für Baugruppen
            return self._assembly_mode() and self.cht is not None and self.cht.can_run(), None
        if key == "base_mesh":
            return self.project.path is not None, self.act_base_mesh.isChecked()
        if key in ("general", "template", "clone"):
            return not busy and self.project.path is not None, None
        if key == "folder":
            return self.project.path is not None, None
        if key == "delete":
            return not busy and self.project.path is not None, None
        return not busy, None

    def open_project_folder(self) -> None:
        if self.project.path is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.project.directory)))

    def delete_project(self) -> bool:
        """„Projekt löschen“: immer erst fragen (Vorgabe Nein), dann nur entfernen, was zum Projekt gehört."""
        path = self.project.path
        if path is None or self._busy():
            return False
        assembly = self._assembly_mode() and self.cht is not None and self.cht.project is not None
        plan = project_delete.plan_delete(path, assembly)
        note = ""
        if assembly:              # „Projekt klonen“ legt hier nur eine Simulation an: deutlich sagen, was weg ist
            sims, runs = len(self.cht.project.sim_names()), len(self.cht.project.runs)
            note = (f"Gelöscht wird das ganze Projekt mit allen {sims} Simulationen und {runs} "
                    f"{'Lauf' if runs == 1 else 'Läufen'}." if sims > 1 else
                    f"Gelöscht wird das ganze Projekt mit {runs} {'Lauf' if runs == 1 else 'Läufen'}.")
        answer = QMessageBox.question(self, APP_NAME, plan.question(self.project.name, note),
                                      QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return False
        if self.cht is not None:
            self.cht.stop_preview()
            self.cht._tree_timer.stop()
        errors = project_delete.delete(plan)
        if errors:
            QMessageBox.warning(self, APP_NAME, "Nicht alles ließ sich löschen (Datei noch geöffnet?):\n\n"
                                + "\n".join(errors))
            return False
        self.settings.recent_projects = [r for r in self.settings.recent_projects if Path(r) != path]
        self._save_settings()
        self._update_recent_menu()
        if self.cht is not None:                 # nichts darf die gelöschten Dateien neu schreiben
            self.cht.project = self.cht.geo = None
        self.modified = False
        self._load_project_into_ui(pm.Project(name="Unbenannt"))
        self.stage_label.setText("Projekt gelöscht.")
        return True

    # ---- Basisnetz
    def set_base_mesh(self, on: bool) -> None:
        """„Basisnetz anzeigen“ ein- oder ausschalten, in beiden Betriebsarten."""
        self._update_base_mesh()
        if on:
            panel = self.cht if self._assembly_mode() else self
            if panel.view3d.base_grid is None:
                self.stage_label.setText("Basisnetz: erst eine Geometrie importieren.")
            elif panel.view3d.mode != "geometry":
                panel._show_geometry()
                panel.center.setCurrentWidget(panel.view3d)

    def _update_base_mesh(self, *_args) -> None:
        """Linien neu rechnen (Grundzelle, Streckung oder Geometrie geändert)."""
        act = getattr(self, "act_base_mesh", None)
        if act is None:
            return
        on = act.isChecked()
        self.view3d.set_base_grid(base_mesh_view.single(self) if on else None)
        if self.cht is not None:
            self.cht.view3d.set_base_grid(base_mesh_view.assembly(self.cht) if on else None)

    # ---- Rechengebiet, Baumstruktur anpassen, Startdialog (wie in SolidWorks Flow)
    def set_domain_box(self, on: bool) -> None:
        """Quader des Rechengebiets ein- oder ausblenden, in beiden Betriebsarten."""
        self.settings.domain_box = self.tree.domain_box = bool(on)
        self._save_settings()
        self._update_domain()
        if self.cht is not None:
            self.cht.update_domain()

    def _update_domain(self) -> None:
        surf = self.surface
        bounds = tuple(float(x) for x in surf.bounds) if surf is not None else None
        on = bool(self.settings.domain_box)
        self.domain_page.set_domain(bounds, on)
        self.view3d.set_domain_box(bounds if on else None)

    def customize_tree(self, values: dict | None = None) -> bool:
        """Leere Ordner im Analysebaum ein- oder ausblenden."""
        from cfd_studio.ui.tree_folders import TreeFoldersDialog

        if values is None:
            dlg = TreeFoldersDialog(self.settings, self._assembly_mode(), self)
            if not dlg.exec():
                return False
            values = dlg.values()
        self.settings.tree_folders = {**self.settings.tree_folders, **values}
        self._save_settings()
        self._apply_tree_folders()
        return True

    def _apply_tree_folders(self) -> None:
        from cfd_studio.ui.tree_folders import FOLDERS, shown

        self.tree.hide_empty = {k for k, *_rest, modes in FOLDERS if "e" in modes and not shown(self.settings, k)}
        self.tree.domain_box = bool(self.settings.domain_box)
        self.tree.set_features(self.project.result_features)
        if self.cht is not None and self.cht.project is not None:
            self.cht._refresh_tree_keep()

    def run_state(self):
        """Was der Startdialog für die Einzelfluid-Rechnung anbietet."""
        from cfd_studio.ui.run_dialog import RunState
        from cfd_studio.ui.solver_panel import PROFILE_LABELS

        exchanger = bool(self.project.regions)
        mesh_ok = not exchanger and self.mesh_is_current()
        cells = self.mesh_result.quality.cells if mesh_ok else (
            None if self.geometry is None else wf.estimate_cells(self.geometry, self.mesh_panel.settings()))
        hw = self.hardware()
        return RunState(
            mesh_ok=mesh_ok, cells=cells,
            problems=[i.message for i in self.issues if i.severity is Severity.ERROR and i.code not in NON_BLOCKING],
            resume_hint="Fortsetzen gibt es für Baugruppen. Hier startet jede Rechnung neu.",
            profiles=[(p.value, text) for p, text in PROFILE_LABELS.items()],
            profile=self.solver_panel.selected_profile().value,
            profile_cores={p.value: suggest_processes(hw, p, cells or 0) for p in PROFILE_LABELS},
            computer=f"Dieser Computer ({hw.cpu_model}, {hw.physical_cores} Kerne)", memory_gb=float(hw.memory_total_gb))

    def open_run_dialog(self, options=None) -> bool:
        """„Berechnung starten“ (F5): Startdialog, danach vernetzen und rechnen. ``options``: ohne Fenster."""
        from cfd_studio.ui.run_dialog import RunDialog

        assembly = self._assembly_mode() and self.cht is not None
        if self._busy() or (assembly and not self.cht.can_run()) or (not assembly and self.geometry is None):
            return False
        if options is None:
            state = self.cht.run_state(self.hardware()) if assembly else self.run_state()
            dlg = RunDialog(state, self._run_options, self, "berechnung_baugruppe" if assembly else "berechnung")
            if not dlg.exec():
                return False
            options = dlg.options()
        self._run_options = options
        if assembly:
            return self.cht.run_with(options)
        if options.profile:
            combo = self.solver_panel.profile
            combo.setCurrentIndex(max(0, combo.findData(options.profile)))
        self._after_run = options.after() if options.solve else None
        self.start_run(remesh=options.mesh) if options.solve else self.start_mesh()
        if self.thread is None:                        # nicht gestartet (Meldung kam schon)
            self._after_run = None
        return self.thread is not None

    def open_calculation_options(self, values=None) -> bool:
        """„Berechnungsoptionen“ wie in SolidWorks Flow; ``values``: ohne Fenster übernehmen."""
        from cfd_studio.ui import calculation_options_dialog as co

        if self._busy():
            return False
        if self._assembly_mode() and self.cht is not None:
            return co.open_for(self.cht, values)
        return co.open_for_fluid(self, values)

    def _on_run_done(self, name: str, after: dict) -> None:
        """Rechnung fertig: Monitor schließen und Bericht erstellen, wenn im Startdialog gewählt."""
        problems = self.cht.run_problems(name) if self._assembly_mode() and self.cht is not None else []
        for text in problems:                          # sonst fällt eine divergierte Rechnung nicht auf
            text = f"{name}: {text}"
            if not self.messages.findItems(text, Qt.MatchExactly):
                item = QListWidgetItem(self.style().standardIcon(SEVERITY_ICON[Severity.ERROR]), text)
                item.setData(Qt.UserRole + 2, Severity.ERROR.value)
                self.messages.addItem(item)
        if problems:
            self._update_output_alert(auto_open=True)
        run = next((r for r in self.project.runs if r.name == name), None)
        failed = bool(problems) or (run is not None and run.status in ("diverged", "failed"))
        if after.get("close_monitor") and not failed:
            self.monitor_dock.hide()
        if after.get("report") and self.project.path is not None:
            path = outputs.new_path(self.project.directory, outputs.REPORTS,
                                    f"Bericht_{pm.safe_name(self.project.name)}_{name}", ".pdf")
            self.create_report(path)

    # ---- Vorlagen, Allgemeine Einstellungen, Klonen (wie in SolidWorks Flow)
    def new_from_template(self, values: dict | None = None) -> pm.Project | None:
        """Neues Projekt mit den Einstellungen einer Vorlage („Standard“, eingebaut oder eigene)."""
        from cfd_studio.core.cht_templates import template_setup

        if self._busy() or not self._confirm_discard():
            return None
        if values is None:
            from cfd_studio.ui.project_dialogs import NewFromTemplate

            dlg = NewFromTemplate(example_parent_dir() or Path.home(), self)
            if not dlg.exec():
                return None
            values = dlg.values()
        previous = self.project
        try:
            Path(values["folder"]).mkdir(parents=True, exist_ok=True)
            project = pm.create_project(Path(values["folder"]), values["name"])
        except (pm.ProjectError, OSError) as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
            return None
        self._remember(project.path)
        tpl = values["template"]
        made = self._create_from_setup(project, Path(values["step"]), template_setup(tpl, values["assembly"]),
                                       None if "general" in tpl else tpl)
        if made is None:
            self._abandon_new_project(project, previous)
        return made

    def general_setup(self):
        """Projekteinstellungen des offenen Projekts (für Allgemeine Einstellungen und Vorlagen)."""
        from cfd_studio.core.project_setup import ProjectSetup, from_cht, from_flow

        if self._assembly_mode():
            p = self.cht.project
            if self.cht.geo is not None:
                return from_cht(self.cht.current_setup(), self.cht.geo)
            setup = ProjectSetup.from_dict(p.general)
            setup.heat_conduction = True
            return setup
        return from_flow(self.flow or self.project.flow, self.mesh_panel.settings())

    def apply_general_setup(self, setup, keys: set[str]) -> None:
        """Nur die geänderten Angaben ``keys`` schreiben; später gesetzte Einzelwerte bleiben."""
        from cfd_studio.core.project_setup import to_flow

        if self._assembly_mode():
            self.cht.apply_project_setup(setup, keys)
        else:
            inlet_open = not self.physics_panel.inlet_set
            self.physics_panel.set_flow(to_flow(setup, self.flow or self.project.flow, keys))
            if inlet_open:
                self.physics_panel.open_inlet()
            self._on_changed()
        self.stage_label.setText("Allgemeine Einstellungen übernommen.")

    def edit_general_settings(self) -> None:
        if self._busy() or self.project.path is None:
            return
        from cfd_studio.ui.project_dialogs import GeneralSettings

        dlg = GeneralSettings(self.general_setup(), self.project.name, self)
        dlg.applied.connect(self.apply_general_setup)
        dlg.exec()
        dlg.deleteLater()

    def create_template(self, values: dict | None = None) -> Path | None:
        """Projekteinstellungen als Vorlage speichern (ohne Randbedingungen und Ziele)."""
        from cfd_studio.core.cht_templates import project_templates, save_template

        if self.project.path is None:
            return None
        if values is None:
            from cfd_studio.ui.project_dialogs import CreateTemplate

            dlg = CreateTemplate(self.project.name, self.general_setup(), self,
                                 {t["name"] for t in project_templates()})
            if not dlg.exec():
                return None
            values = dlg.template()
        try:
            path = save_template(values)
        except OSError as exc:
            QMessageBox.warning(self, APP_NAME, f"Vorlage konnte nicht gespeichert werden:\n{exc}")
            return None
        self.stage_label.setText(f"Vorlage „{values['name']}“ gespeichert – verfügbar unter „Neu aus Vorlage“.")
        return path

    def clone_project(self, values: dict | None = None):
        """Projekt klonen: Baugruppe → weitere Simulation im selben Projekt, Einzelfluid → eigener Ordner."""
        from cfd_studio.ui import project_dialogs as pd

        if self._busy() or self.project.path is None or not self.save_project():
            return None
        assembly = self._assembly_mode()
        p = self.cht.project if assembly else self.project
        runs = p.runs_of() if assembly else [r.name for r in p.runs]
        size = pd.folder_bytes([p.runs_dir() / r for r in runs])
        if values is None:
            if assembly:
                dlg = pd.CloneDialog(p.unique_sim_name("Kopie von " + p.active_sim), size, set(p.sim_names()),
                                     n_runs=len(runs), parent=self)
            else:
                parent = p.directory.parent
                name, k = f"{p.name}_Kopie", 2
                while (parent / pm.safe_name(name)).exists():
                    name, k = f"{p.name}_Kopie{k}", k + 1
                dlg = pd.CloneDialog(name, size, folder=parent, n_runs=len(runs), parent=self)
            if not dlg.exec():
                return None
            values = dlg.values()
        copy = pd.CopyProgress(size if assembly else size + pd.folder_bytes([p.mesh_dir()]), self)
        try:
            if assembly:
                name = self.cht.clone_simulation(values["name"], values["results"], copy)
                self.stage_label.setText(f"Simulation „{name}“ angelegt.")
                return name
            clone = pm.clone_project(p, Path(values["folder"]), values["name"], values["results"], copy)
        except pd.CopyCancelled:
            self.stage_label.setText("Klonen abgebrochen, nichts geändert.")
            return None
        except (pm.ProjectError, OSError) as exc:
            QMessageBox.warning(self, APP_NAME, f"Klonen fehlgeschlagen:\n{exc}")
            return None
        finally:
            copy.close()
        self._remember(clone.path)
        self._load_project_into_ui(clone)
        self.stage_label.setText(f"Klon angelegt: {clone.path.parent}")
        return clone

    def _create_from_setup(self, project: pm.Project, step: Path, setup, template: dict | None = None,
                           body: str = "") -> pm.Project | None:
        """Leeres Projekt mit Modell und Projekteinstellungen füllen (Assistent und Vorlagen)."""
        project.analysis = "assembly"
        pm.save_project(project)
        self._load_project_into_ui(project)
        # wird nach dem Zerlegen übernommen (ChtPanel._initial_setup)
        self.cht.project.general = {**setup.to_dict(), **({"template": template} if template else {})}
        # Wärmeleitung: Bauteile rechnen mit; sonst zählt nur der Innenraum (oder der Körper ist er selbst)
        kind = "conduction" if setup.heat_conduction else {"volume": "volume", "component": "flow"}.get(body)
        try:
            if not self._import_as_assembly(step, kind, merge=not setup.heat_conduction):
                return None
        except (pm.ProjectError, StepImportError, OSError) as exc:
            self.stage_label.setText("Import fehlgeschlagen")
            QMessageBox.critical(self, APP_NAME, f"Import fehlgeschlagen:\n{exc}")
            return None
        return self.project

    def _create_external(self, project: pm.Project, step: Path, setup) -> pm.Project | None:
        """Externe Strömung: Berechnungsraum um das Modell anlegen, als Strömungsvolumen zerlegen und die
        Anströmung vorbelegen."""
        from cfd_studio.core.external_flow import external_setup
        from cfd_studio.geometry.external import write_external_step

        project.analysis = "assembly"
        pm.save_project(project)
        self._load_project_into_ui(project)
        out = project.directory / "geometry" / (step.stem + "_aussen.step")
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._with_progress("external", "Berechnungsraum anlegen", step, write_external_step, step, out,
                                setup.flow_direction)
            from cfd_studio.core.cht_project import step_file_name
            from cfd_studio.geometry.cht_geometry import set_flow_volume

            set_flow_volume(self.cht.project.geometry_dir(), out, True, name=step_file_name(out),
                            external=setup.flow_direction)
            self.cht.pending_from_geometry(lambda geo: external_setup(geo, setup.flow_velocity))
            self.cht.import_assembly(out)
        except (pm.ProjectError, StepImportError, OSError, ValueError) as exc:
            self.stage_label.setText("Import fehlgeschlagen")
            QMessageBox.critical(self, APP_NAME, f"Import fehlgeschlagen:\n{exc}")
            return None
        return self.project

    def _open_model(self) -> dict | None:
        """Offenes Baugruppen-Projekt für „Modell des offenen Projekts verwenden“ im Assistenten."""
        if not self._assembly_mode() or self.cht is None or self.cht.project is None or not self.cht.project.step_file:
            return None
        return {"project": self.project.name, "model": Path(self.cht.project.step_file).name,
                "names": self.cht.project.sim_names()}

    def _use_units(self, units: dict | None) -> None:
        if units and units != self.settings.units:
            self.settings.units = dict(units)
            self._save_settings()
            self.apply_units()

    def open_example(self, parent: Path | None = None) -> pm.Project | None:
        """Beispielprojekt mit dem mitgelieferten 90°-Bogen DN50 anlegen und öffnen: Baugruppe, der Körper ist
        das Strömungsvolumen (Wasser 20 °C, 1 m/s). Ordner ``~/CFD_Studio_Projekte``, ohne Leerzeichen."""
        if self._busy():
            return None
        if parent is None:
            parent = example_parent_dir()
            if parent is None:   # Benutzerordner mit Leerzeichen und kein Ausweichort möglich
                chosen = QFileDialog.getExistingDirectory(
                    self, "Ordner für das Beispielprojekt wählen (ohne Leerzeichen im Pfad)")
                if not chosen:
                    return None
                parent = Path(chosen)
        parent = Path(parent)
        problem = openfoam_path_problem(parent)
        if problem:
            QMessageBox.warning(self, APP_NAME, problem)
            return None
        parent.mkdir(parents=True, exist_ok=True)
        project = self.open_example_exchanger(
            parent, stem="bogen_90grad_DN50", base="Beispiel_Rohrbogen", flow_volume=True,
            hint=f"Beispielprojekt angelegt in {parent} – nach dem Zerlegen „Netz erzeugen“, dann „Berechnung starten“.")
        return self.project if project is not None else None

    def open_example_bundle(self, parent: Path | None = None, source: Path | None = None) -> pm.Project | None:
        """Beispiel Rohrbündel-Wärmeübertrager mit fertigem Netz und Ergebnis: auspacken und anzeigen."""
        import lzma
        import zipfile
        from concurrent.futures import ThreadPoolExecutor

        from PySide6.QtWidgets import QProgressDialog

        from cfd_studio.core import example_bundle

        source = source or Path(__file__).resolve().parents[1] / "examples" / "rohrbuendel_fertig.cfdbeispiel"
        if not source.exists():                      # ohne Ergebnisdatei: Modell und Einstellungen, selbst rechnen
            return self.open_example_exchanger(parent, "rohrbuendel_waermetauscher", "Beispiel_Rohrbuendel",
                                               "Beispiel Rohrbündel wird zerlegt – danach „Netz erzeugen“ "
                                               "(ca. 1,4 Mio. Zellen) und „Berechnung starten“.")
        if self._busy() or not self._confirm_discard():
            return None
        parent = Path(parent) if parent else (example_parent_dir() or Path.home())
        parent.mkdir(parents=True, exist_ok=True)
        base = name = "Beispiel_Rohrbuendel"
        k = 1
        while (parent / name).exists():
            k += 1
            name = f"{base}_{k}"
        broken = (pm.ProjectError, OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile, lzma.LZMAError)
        try:
            need = example_bundle.size(source)
        except broken as exc:
            QMessageBox.critical(self, APP_NAME, f"Die Beispieldatei ist beschädigt:\n{exc}")
            return None
        if shutil.disk_usage(parent).free < 1.2 * need:
            QMessageBox.warning(self, APP_NAME, f"Für das Beispiel werden rund {need / 1e9:.1f} GB in {parent} "
                                                "gebraucht. So viel ist dort nicht frei.")
            return None
        folder = parent / name
        dlg = QProgressDialog("Beispiel mit Netz und Ergebnis wird ausgepackt …", None, 0, 1000, self)
        dlg.setWindowTitle("Beispiel Rohrbündel")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        done = [0.0]
        try:
            project = pm.create_project(parent, name)
            with ThreadPoolExecutor(1) as pool:
                job = pool.submit(example_bundle.unpack, source, folder, lambda x: done.__setitem__(0, x))
                while not job.done():
                    dlg.setValue(int(990 * done[0]))
                    QApplication.processEvents()
                    time.sleep(0.03)
                job.result()
            project.analysis = "assembly"
            pm.save_project(project)
        except broken as exc:
            if folder.is_dir():
                shutil.rmtree(folder, ignore_errors=True)       # eben erst angelegt, nur halb ausgepackt
            QMessageBox.critical(self, APP_NAME, f"Das Beispiel konnte nicht angelegt werden:\n{exc}")
            return None
        finally:
            dlg.close()
        self._remember(project.path)
        self._load_project_into_ui(project)
        self.stage_label.setText(f"Beispiel Rohrbündel mit fertigem Ergebnis angelegt in {folder}")
        return project

    def open_example_exchanger(self, parent: Path | None = None, stem: str = "doppelrohr_waermetauscher",
                               base: str = "Beispiel_Waermetauscher", hint: str | None = None,
                               flow_volume: bool = False) -> pm.Project | None:
        """Beispiel-Wärmetauscher als Baugruppe: Doppelrohr mit Stahlwand (Halbmodell), innen Abgas
        300 °C, außen Wasser 60 °C im Gegenstrom – Fluide, Festkörper und Wärmeleitung gekoppelt."""
        if self._busy() or not self._confirm_discard():
            return None
        ex = Path(__file__).resolve().parents[1] / "examples"
        step, cfg = ex / f"{stem}.step", ex / f"{stem}.json"
        parent = Path(parent) if parent else (example_parent_dir() or Path.home())
        name, k = base, 1
        while (parent / pm.safe_name(name)).exists():
            k += 1
            name = f"{base}_{k}"
        try:
            project = pm.create_project(parent, name)
        except pm.ProjectError as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
            return None
        project.analysis = "assembly"
        pm.save_project(project)
        self._remember(project.path)
        self._load_project_into_ui(project)
        data = json.loads(cfg.read_text(encoding="utf-8"))
        if self.cht is not None:
            self._set_body_mode(step, flow_volume)
            self.cht.open_example(step, data.get("setup"), data.get("symmetry", ""))
        self.stage_label.setText(hint or "Beispiel-Wärmetauscher (Doppelrohr, Baugruppe) wird zerlegt – danach "
                                 "„Netz erzeugen“ und „Berechnung starten“.")
        return project

    def help_context(self) -> str:
        """Hilfethema zur gerade gewählten Seite im Analysebaum (F1)."""
        from cfd_studio.ui.help_window import context_topic

        cht = self.cht is not None and self.modes.currentWidget() is self.cht
        page = None
        if cht:
            item = self.cht.tree.currentItem()
            data = item.data(0, self.cht.ROLE) if item is not None else None
            page = data[0] if isinstance(data, (list, tuple)) and data else None
        else:
            item = self.tree.currentItem()
            page = item.data(0, PAGE_ROLE) if item is not None else None
        return context_topic(page if isinstance(page, str) else None, cht)

    def show_help(self, topic: str | None = None):
        """Hilfefenster öffnen, ohne Angabe beim Thema der aktuellen Seite."""
        from cfd_studio.ui.help_window import show_help

        return show_help(topic or self.help_context(), self)

    def _open_doc(self, name: str) -> None:
        doc = Path(__file__).resolve().parents[1] / "docs" / name
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(doc))):
            QMessageBox.information(self, APP_NAME, f"Die Anleitung liegt hier:\n{doc}")

    def open_project(self, path: Path | None = None, quiet: bool = False) -> bool:
        """Liefert, ob geöffnet wurde. ``quiet`` (Stapelrechnung): Fehler auslösen statt ein Fenster zeigen."""
        if self._busy() or not self._confirm_discard():
            return False
        if not path:
            fname, _ = QFileDialog.getOpenFileName(
                self, "Projekt öffnen", "", f"CFD-Studio-Projekt (*{pm.SUFFIX} *{cp.SUFFIX})")
            if not fname:
                return False
            path = Path(fname)
        try:
            if Path(path).suffix == cp.SUFFIX:
                project = self._open_legacy_cht(Path(path))
            else:
                project = pm.load_project(Path(path))
            if project.analysis == "assembly":
                settings = self._cht_file(project.path.parent)
                if settings.exists():
                    cp.load(settings)          # beschädigt: melden, bevor die Oberfläche umschaltet
        except (pm.ProjectError, OSError, ValueError, KeyError, TypeError) as exc:
            if quiet:
                raise
            QMessageBox.critical(self, APP_NAME, f"Projekt konnte nicht geöffnet werden:\n{exc}")
            return False
        self._remember(project.path)
        self._load_project_into_ui(project)
        return True

    def _store_inputs(self) -> None:
        self.project.inlet_set = self.physics_panel.inlet_set
        if self.flow is not None:
            self.project.flow = self.flow
        self.project.mesh_settings = self.mesh_panel.settings()
        self.project.profile = self.solver_panel.selected_profile()
        if self.step_model is not None:
            self.project.face_roles = self.geometry_panel.roles()
        wall = self.regions_panel.wall()
        self.project.wall_material = wall["material"]
        self.project.wall_conductivity = wall["conductivity"]
        self.project.max_wall_gap = wall["max_gap"]

    def save_project(self) -> bool:
        if self.project.path is None:
            return self.save_project_as()
        box = QApplication.focusWidget()
        while box is not None and not isinstance(box, QAbstractSpinBox):
            box = box.parentWidget()
        if box is not None:
            box.interpretText()
        self._store_inputs()
        try:
            if self._assembly_mode() and self.cht is not None:
                self.cht.save()
            pm.save_project(self.project)
        except OSError as exc:
            QMessageBox.critical(self, APP_NAME, f"Speichern fehlgeschlagen:\n{exc}")
            return False
        self._set_modified(False)
        return True

    def save_project_as(self) -> bool:
        if self._busy() and self.project.path is not None:      # die Rechnung schreibt weiter in den alten Ordner
            QMessageBox.information(self, APP_NAME, "Während einer Rechnung lässt sich das Projekt nicht unter "
                                    "anderem Namen speichern. Bitte warten, bis sie fertig ist.")
            return False
        suggested = pm.safe_name(self.project.name) + pm.SUFFIX
        fname, _ = QFileDialog.getSaveFileName(
            self, "Projekt speichern", suggested, f"CFD-Studio-Projekt (*{pm.SUFFIX})")
        if not fname:
            return False
        path = Path(fname)
        if path.suffix != pm.SUFFIX:
            path = path.with_suffix(pm.SUFFIX)
        old = self.project.path
        if old is not None and old.exists():
            if path.resolve() == old.resolve():
                return self.save_project()
            return self._copy_project_to(path)
        self.project.path = path
        self.project.name = path.stem
        ok = self.save_project()
        if ok:
            self._remember(path)
            self.tree.set_project(self.project)
        return ok

    def _copy_project_to(self, path: Path) -> bool:
        """„Speichern unter“: der ganze Projektordner (Modell, Netz, Läufe) zieht in eine Kopie um. Die jetzigen
        Eingaben stehen danach in der Kopie, das Original bleibt so, wie es zuletzt gespeichert war."""
        from cfd_studio.ui import project_dialogs as pd

        old = self.project.path
        source = old.parent
        folder = path.parent
        # Liegt das Projekt in seinem eigenen Ordner, zieht alles mit; liegt es etwa direkt unter „Dokumente“,
        # nur das, was CFD Studio selbst angelegt hat – sonst würde der ganze Ordner kopiert
        own = source.name == pm.safe_name(old.stem) and len(list(source.glob("*" + pm.SUFFIX))) == 1
        keep = {"baugruppe", "geometrie", "netz", "laeufe", "geometry", "mesh", "mesh_regions", "runs",
                outputs.REPORTS, outputs.IMAGES, outputs.ANIMATIONS}
        inside = source.resolve() in folder.resolve().parents
        if not own and inside and folder.resolve().relative_to(source.resolve()).parts[0] not in keep:
            inside = False                                          # fremder Unterordner: wird nicht mitkopiert
        if folder.resolve() == source.resolve() or inside:
            folder = source.parent / pm.safe_name(path.stem)        # eine Kopie braucht einen eigenen Ordner
            if inside and QMessageBox.question(
                    self, APP_NAME, "Die Kopie kann nicht im Projektordner selbst liegen. Stattdessen hier "
                    f"speichern?\n{folder}", QMessageBox.Ok | QMessageBox.Cancel) != QMessageBox.Ok:
                return False
        elif folder.exists() and any(folder.iterdir()):
            folder = folder / pm.safe_name(path.stem)
        if folder.exists() and any(folder.iterdir()):
            QMessageBox.warning(self, APP_NAME, f"Den Ordner {folder} gibt es schon und er ist nicht leer.")
            return False
        problem = openfoam_path_problem(folder)
        if problem:
            QMessageBox.warning(self, APP_NAME, problem)
            return False
        skip = {old.name} | (set() if own else {f.name for f in source.iterdir()
                                                if f.name not in keep and f.suffix != cp.SUFFIX})
        parts = [f for f in source.iterdir() if f.name not in skip]
        copy = pd.CopyProgress(pd.folder_bytes([f for f in parts if f.is_dir()]), self)
        copy.dialog.setWindowTitle("Speichern unter")
        copy.dialog.setLabelText("Projekt wird kopiert …")
        created = False
        try:
            if folder.exists():
                folder.rmdir()                                      # leer; die Kopie legt ihn neu an
            created = True
            copy(source, folder, skip)
        except (pd.CopyCancelled, OSError) as exc:
            if created:
                shutil.rmtree(folder, ignore_errors=True)
            if not isinstance(exc, pd.CopyCancelled):
                QMessageBox.warning(self, APP_NAME, f"Kopieren fehlgeschlagen:\n{exc}")
            return False
        finally:
            copy.close()
        self.project.path = folder / (pm.safe_name(path.stem) + pm.SUFFIX)
        self.project.name = path.stem
        if self._assembly_mode() and self.cht is not None and self.cht.project is not None:
            self.cht.project.path = folder / self.cht.project.path.name
        if not self.save_project():
            return False
        self._remember(self.project.path)
        self._load_project_into_ui(self.project)
        self.stage_label.setText(f"Kopie angelegt: {folder}")
        return True

    def _remember(self, path: Path | None) -> None:
        if path is None:
            return
        self.settings.add_recent(path)
        self._save_settings()
        self._update_recent_menu()

    def _on_start_action(self, key: str) -> None:
        {"wizard": lambda: self.run_wizard(), "template": lambda: self.new_from_template(), "open": lambda: self.open_project(),
         "example": lambda: self.open_example(),
         "example_bundle": lambda: self.open_example_bundle(),
         "cht": lambda: self.new_assembly_project(), "guide": lambda: self._open_doc("erste_schritte.md")}[key]()

    def _update_recent_menu(self) -> None:
        if hasattr(self, "start_page"):
            self.start_page.set_recent(list(self.settings.recent_projects))
        self.recent_menu.clear()
        for p in self.settings.recent_projects:
            a = self.recent_menu.addAction(p)
            a.triggered.connect(lambda _=False, p=p: self.open_project(Path(p)))
        self.recent_menu.setEnabled(bool(self.settings.recent_projects))

    def _save_settings(self) -> None:
        try:
            save_settings(self.settings, self.settings_file)
        except OSError:
            pass  # Einstellungen sind nicht kritisch

    # ------------------------------------------------------------ Geometrie
    def import_step(self, path: Path | None = None) -> None:
        if self._busy():
            return
        if self.project.path is None:
            QMessageBox.information(
                self, APP_NAME, "Bitte zuerst ein Projekt anlegen oder speichern – die STEP-Datei "
                "wird in den Projektordner kopiert.")
            if not self.save_project_as():
                return
        if not path:
            fname, _ = QFileDialog.getOpenFileName(
                self, "STEP-Datei importieren", "", STEP_FILTER)
            if not fname:
                return
            path = Path(fname)
        if self._assembly_mode():
            self._cht_panel().import_assembly(Path(path))
            return
        if not self._offer_assembly(Path(path)):
            return
        if self._assembly_mode():
            return
        self.stage_label.setText("STEP-Datei wird gelesen …")
        try:
            target = self.project.import_step(Path(path))
            target = self._offer_fluid_extraction(target)
            if target is None:
                self.stage_label.setText("Import abgebrochen")
                return
            self._set_step(target, None)
        except (pm.ProjectError, StepImportError, OSError) as exc:
            self.stage_label.setText("Import fehlgeschlagen")
            QMessageBox.critical(self, APP_NAME, f"Import fehlgeschlagen:\n{exc}")
            return
        self.mesh_result = None
        self.save_project()
        self.tree.select_page("geometry")
        self.center.setCurrentWidget(self.view3d)
        self.stage_label.setText(f"{Path(path).name} importiert – Flächenzuordnung prüfen")
        self._revalidate()

    def import_model(self, path: Path | None = None) -> bool | None:
        """„STEP importieren“: neue Projekte werden immer Baugruppen. Ein vorhandenes Einzelfluid-Projekt
        behält seine Art."""
        if self._busy():
            return
        if not self._assembly_mode() and self.project.step_file:
            self.import_step(path)
            return
        if self.project.path is None:
            QMessageBox.information(self, APP_NAME, "Bitte zuerst ein Projekt anlegen oder speichern – die "
                                    "STEP-Datei wird in den Projektordner kopiert.")
            if not self.save_project_as():
                return
        if not path:
            fname, _ = QFileDialog.getOpenFileName(self, "STEP-Datei importieren", "", STEP_FILTER)
            if not fname:
                return
            path = Path(fname)
        try:
            return self._import_as_assembly(Path(path))
        except (pm.ProjectError, StepImportError, OSError) as exc:
            self.stage_label.setText("Import fehlgeschlagen")
            QMessageBox.critical(self, APP_NAME, f"Import fehlgeschlagen:\n{exc}")
            return False

    def _import_as_assembly(self, step: Path, body: str | None = None, merge: bool | None = None) -> bool:
        """STEP-Datei als Baugruppe importieren. ``body`` für einen einzelnen Körper: „volume“ (er ist das
        Strömungsvolumen), „flow“ (Bauteil, nur Strömung: Innenraum erzeugen) oder „conduction“ (Bauteil mit
        Wärmeleitung); ``None`` fragt. ``merge``: mehrere Teile ohne Deckel zu einem Körper vereinigen
        (``None`` fragt). False bei Abbruch."""
        from cfd_studio.geometry.cht_geometry import assembly_ports, step_parts, step_text

        ports = [step_text(n) for n in assembly_ports(step)]
        parts = step_parts(step)
        single = not ports and len(parts) < 2
        if ports:
            self.log.appendPlainText(
                f"Baugruppe mit {len(ports)} Deckeln/Öffnungen erkannt ({', '.join(sorted(ports, key=len)[:4])}"
                + (" …" if len(ports) > 4 else "") + ") → Analyse mit Fluiden und Festkörpern")
        elif not single:
            if merge is None and not self._assembly_mode():
                choice = self._ask_assembly_kind(parts)
                if choice is None:
                    return False
                merge = choice != "assembly"
            if merge:
                step, single = self._merged_body(step), True
        if not self._assembly_mode():
            self.project.analysis = "assembly"
            self.save_project()
            self._show_mode()
        panel = self._cht_panel()
        if single:
            if body is None:
                body = self._ask_body_kind(step)
                if body is None:
                    return False
            if body == "flow":
                out = self.project.directory / "geometry" / (step.stem + "_fluid.step")
                out.parent.mkdir(parents=True, exist_ok=True)
                result = self._with_progress("extract", "Fluidvolumen erzeugen", step, extract_fluid_volume, step, out)
                self.log.appendPlainText(f"Fluidvolumen aus {step.name} erzeugt: {result.volume * 1e6:.4g} cm³, "
                                         f"{result.n_openings} Öffnungen → {out.name}")
                step = out
        # erst nach der Sicherung des alten Modells festhalten, sonst ginge dessen Wahl verloren
        panel.import_assembly(step, before=lambda: self._set_body_mode(step, single and body in ("volume", "flow")))
        return True

    def _set_body_mode(self, step: Path, flow_volume: bool) -> None:
        """Wahl „Körper ist das Strömungsvolumen“ für die nächste (und jede weitere) Zerlegung festhalten."""
        from cfd_studio.core.cht_project import step_file_name
        from cfd_studio.geometry.cht_geometry import set_flow_volume

        set_flow_volume(self.cht.project.geometry_dir(), step, flow_volume, name=step_file_name(step))

    def _merged_body(self, step: Path) -> Path:
        out = self.project.directory / "geometry" / (step.stem + "_vereinigt.step")
        out.parent.mkdir(parents=True, exist_ok=True)
        n = self._with_progress("merge", "Körper vereinigen", step, merge_bodies, step, out)
        self.log.appendPlainText(f"Bauteile vereinigt → {n} Körper ({out.name})")
        if n > 1:
            raise StepImportError(f"Nach dem Vereinigen bleiben {n} getrennte Körper – sie berühren sich nicht. "
                                  "Bitte die Baugruppe im CAD-Programm prüfen.")
        return out

    def _ask_body_kind(self, step: Path) -> str | None:
        """Ein einzelner Körper: was ist er? „volume“, „flow“, „conduction“ oder None (Abbruch). Vorgeschlagen
        wird nach den offenen Rohrenden, gewählt wird immer ausdrücklich."""
        n_open = self._with_progress("open_ends", "Öffnungen suchen", step, count_open_ends, step)
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.Question)
        box.setText("Die Datei enthält einen Körper. Was ist er?")
        box.setInformativeText(
            (f"Er hat {n_open} offene Enden und ist vermutlich ein Bauteil (Rohrwand)." if n_open else
             "Er hat keine offenen Rohrenden und ist vermutlich selbst das Strömungsvolumen.")
            + "\n\n„Strömungsvolumen“: der Körper ist das Fluid, ebene Flächen sind die Öffnungen."
            "\n„Bauteil, nur Strömung“: der Innenraum wird erzeugt, die Wand wird nicht mitgerechnet."
            "\n„Bauteil mit Wärmeleitung“: die Wand wird als Festkörper mitgerechnet.")
        buttons = {"volume": box.addButton("Strömungsvolumen", QMessageBox.AcceptRole),
                   "flow": box.addButton("Bauteil, nur Strömung", QMessageBox.AcceptRole),
                   "conduction": box.addButton("Bauteil mit Wärmeleitung", QMessageBox.AcceptRole)}
        cancel = box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(buttons["flow" if n_open else "volume"])
        box.setEscapeButton(cancel)
        box.exec()
        return next((k for k, b in buttons.items() if box.clickedButton() is b), None)

    def _offer_assembly(self, step: Path) -> bool:
        """Baugruppe erkennen und – wie in SolidWorks Flow – direkt als Analyse mit Fluiden und
        Festkörpern importieren (keine eigene Funktion nötig).

        * Bauteile mit Deckeln/Öffnungsnamen → ohne Rückfrage als Baugruppe.
        * mehrere Bauteile ohne Deckel → Rückfrage: Baugruppe (empfohlen) oder zu einem Körper vereinigen.
        * ein Körper → normaler Import (Fluidvolumen oder Bauteil).

        Liefert False bei Abbruch. Bei Baugruppe wird das Projekt umgestellt und der Import gestartet."""
        from cfd_studio.geometry.cht_geometry import assembly_ports, step_parts, step_text

        ports = [step_text(n) for n in assembly_ports(step)]
        parts = step_parts(step)
        if not ports:
            if len(parts) < 2:
                return True
            choice = self._ask_assembly_kind(parts)
            if choice is None:
                return False
            if choice != "assembly":
                self._merge_decided = True          # nicht noch einmal nach dem Vereinigen fragen
                return True
        else:
            self.log.appendPlainText(
                f"Baugruppe mit {len(ports)} Deckeln/Öffnungen erkannt ({', '.join(sorted(ports, key=len)[:4])}"
                + (" …" if len(ports) > 4 else "") + ") → Analyse mit Fluiden und Festkörpern")
        self.project.analysis = "assembly"
        self.save_project()
        self._show_mode()
        self._cht_panel().import_assembly(step)
        return True

    def _ask_assembly_kind(self, parts: list[str]) -> str | None:
        """Mehrteilige Datei ohne Deckel: „assembly“ (Fluide + Festkörper), „merge“ (ein Körper) oder None."""
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.Question)
        shown = ", ".join(parts[:5]) + (" …" if len(parts) > 5 else "")
        box.setText(f"Die Datei ist eine Baugruppe aus {len(parts)} Bauteilen ({shown}).")
        box.setInformativeText(
            "„Baugruppe“ (empfohlen): die Hohlräume werden zu Fluidräumen, die Bauteile zu Festkörpern "
            "mit Werkstoff, offene Rohrenden zu Ein- und Auslässen.\n\n"
            "„Ein Körper“: alle Bauteile werden zu einem Körper vereinigt (nur Strömung, ohne Festkörper).")
        b_asm = box.addButton("Baugruppe", QMessageBox.AcceptRole)
        b_one = box.addButton("Ein Körper", QMessageBox.NoRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(b_asm)
        box.exec()
        return {b_asm: "assembly", b_one: "merge"}.get(box.clickedButton())

    def _offer_merge(self, step: Path) -> Path | None:
        """Mehrere Körper (Baugruppe) → zu einem Körper vereinigen lassen."""
        model = self._with_progress("read", "STEP-Datei lesen", step, inspect_step, step)
        if model.n_volumes <= 1:
            return step
        if getattr(self, "_merge_decided", False):
            self._merge_decided = False
            answer = QMessageBox.Yes
        else:
            answer = QMessageBox.question(
                self, APP_NAME,
                f"Die Datei enthält {model.n_volumes} Körper (z. B. Rohrsegmente und Flansche einer "
                "Baugruppe).\n\nSollen sie zu einem Körper vereinigt werden? Berührende Körper werden "
                "dabei verschmolzen.", QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
        if answer == QMessageBox.Cancel:
            return None
        if answer == QMessageBox.No:
            return step
        merged = step.with_name(step.stem + "_vereinigt.step")
        n = self._with_progress("merge", "Körper vereinigen", step, merge_bodies, step, merged)
        self.log.appendPlainText(f"{model.n_volumes} Körper vereinigt → {n} Körper ({merged.name})")
        if n > 1:
            QMessageBox.warning(self, APP_NAME, f"Nach dem Vereinigen bleiben {n} getrennte Körper – sie "
                                "berühren sich nicht. Bitte die Baugruppe im CAD-Programm prüfen.")
        self.project.step_file = merged.relative_to(self.project.directory).as_posix()
        return merged

    def _offer_fluid_extraction(self, step: Path) -> Path | None:
        """Bauteil statt Fluidvolumen erkannt → Fluidvolumen erzeugen lassen."""
        step = self._offer_merge(step)
        if step is None:
            return None
        n_open = self._with_progress("open_ends", "Öffnungen suchen", step, count_open_ends, step)
        if n_open == 0:
            return step
        answer = QMessageBox.question(
            self, APP_NAME,
            f"Die Datei enthält ein Bauteil (Rohrwand) mit {n_open} offenen Enden, nicht den "
            "Strömungsraum.\n\nSoll CFD Studio das Fluidvolumen automatisch erzeugen? Die "
            "Öffnungen werden dazu mit ebenen Deckeln verschlossen; diese werden zu Ein- und "
            "Auslässen.",
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
        )
        if answer == QMessageBox.Cancel:
            return None
        if answer == QMessageBox.No:
            return step
        self.stage_label.setText("Fluidvolumen wird erzeugt …")
        fluid = step.with_name(step.stem + "_fluid.step")
        result = self._with_progress("extract", "Fluidvolumen erzeugen", step, extract_fluid_volume, step, fluid)
        self.project.step_file = fluid.relative_to(self.project.directory).as_posix()
        self.log.appendPlainText(
            f"Fluidvolumen aus {step.name} erzeugt: {result.volume * 1e6:.4g} cm³, "
            f"{result.n_openings} Öffnungen (Ø " + ", ".join(f"{d * 1000:.4g}" for d in result.opening_diameters)
            + " mm) → " + fluid.name)
        return fluid

    def _set_step(self, step: Path, roles: dict[int, str] | None) -> None:
        model = self._with_progress("read", "STEP-Datei lesen", step, inspect_step, step)
        roles = roles or suggest_roles(model)
        roles = {f.tag: roles.get(f.tag, "wall") for f in model.faces}
        self.step_model = model
        self.sidebar.forget_changes()              # ✗ kann die frühere Zuordnung nicht mehr herstellen
        self.geometry_panel.set_model(model, roles, step.name)
        self.surface = self._with_progress("preview", "Vorschau erzeugen", step, preview_mesh, step, roles)
        self._show_geometry()
        self._update_geometry()

    def _update_geometry(self) -> None:
        """StepGeometry aus aktueller Zuordnung, ohne die Datei erneut zu lesen."""
        self.geometry = None
        if self.step_model is None:
            return
        roles = self.geometry_panel.roles()
        if check_roles(self.step_model, roles):
            return
        self.geometry = StepGeometry.from_model(self.step_model, roles)

    def _on_roles_changed(self) -> None:
        roles = self.geometry_panel.roles()
        if self.surface is not None:
            faces = np.asarray(self.surface.cell_data["face"])
            self.surface.cell_data["role"] = np.array([ROLES.index(roles.get(int(f), "wall")) for f in faces])
            self._show_geometry(self.view3d.highlight)
        self._update_geometry()
        self._on_changed()

    # ----------------------------------------- Eigenschaften öffnen, übernehmen, verwerfen
    def _open_item(self, item) -> None:
        """Mausklick im Analysebaum: Eigenschaften statt des Baums zeigen. Ordner und Läufe laden nur ihre
        Ansicht und lassen den Baum stehen."""
        index = item.data(0, FEATURE_ROLE)
        inp = item.data(0, INPUT_ROLE)
        page = "feature" if index is not None else inp[0] if inp is not None else item.data(0, PAGE_ROLE)
        if item.data(0, RUN_ROLE) or page not in PAGE_INDEX:
            return
        if inp is not None and page == "mesh" and isinstance(inp[1], int) and self.geometry is not None:
            self._edit_refinement(self.mesh_panel.refinements[inp[1]].kind, inp[1])
            return
        feats = self.project.result_features
        stale = index is not None and (index >= len(feats) or self.feature_editor.feature is not feats[index]
                                       or feats[index].kind in PARAMETER_KINDS)        # Werte des gezeigten Laufs
        if stale or self.pages.currentIndex() != PAGE_INDEX[page]:
            self.tree._on_selection()              # schon gewählter Eintrag, aber andere Seite offen
        self.open_page(item.text(0), item.icon(0))

    def open_page(self, title: str = "", symbol=None, restore=None) -> None:
        """Eigenschaften der gewählten Seite öffnen. ``restore``: was ✗ tun soll (sonst Stand von jetzt)."""
        key = next(k for k, i in PAGE_INDEX.items() if i == self.pages.currentIndex())
        self.sidebar.open_properties(title, symbol, restore or self._snapshot(key))

    def _snapshot(self, key: str):
        """Funktion, die den jetzigen Stand der Seite ``key`` wiederherstellt (für ✗)."""
        import copy

        modified = self.modified
        if key == "local":
            return local_mesh_page.snapshot_single(self)
        if key == "feature":
            feat = self.feature_editor.feature
            old = copy.deepcopy(feat.to_dict()) if feat is not None else None

            def undo_feature() -> None:
                if feat is None or feat not in self.project.result_features or feat.to_dict() == old:
                    return
                feat.name, feat.visible, feat.params = old["name"], old["visible"], copy.deepcopy(old["params"])
                self.feature_editor.set_feature(feat)
                self._on_feature_changed()
                self._set_modified(modified)

            return undo_feature
        if key == "geometry":
            roles = self.geometry_panel.roles()

            def undo_roles() -> None:
                if self.geometry_panel.roles() != roles:
                    self.geometry_panel.set_roles(roles)
                    self._set_modified(modified)

            return undo_roles
        if key == "regions":
            regions = {r.name: copy.deepcopy(vars(r)) for r in self.project.regions}
            wall = self.regions_panel.wall()

            def undo_regions() -> None:
                now = {r.name: vars(r) for r in self.project.regions}
                if self.regions_panel.wall() == wall and all(now[n] == v for n, v in regions.items() if n in now):
                    return
                for r in self.project.regions:           # hinzugefügte oder entfernte Bereiche bleiben, wie sie sind
                    if r.name in regions:
                        vars(r).update(copy.deepcopy(regions[r.name]))
                self.regions_panel.set_regions(self.project.regions, self.regions_panel.models, wall)
                self._on_regions_changed()
                self._set_modified(modified)

            return undo_regions
        panel = {"physics": self.physics_panel, "mesh": self.mesh_panel, "solver": self.solver_panel}.get(key)
        if panel is None:
            return lambda: None
        read = {"physics": self._physics_values, "mesh": self.mesh_panel.settings,
                "solver": lambda: (self.solver_panel.controls(), self.solver_panel.selected_profile())}[key]
        write = {"physics": self.physics_panel.set_flow, "mesh": self.mesh_panel.set_settings,
                 "solver": lambda v: self.solver_panel.set_values(*v)}[key]
        old_values = copy.deepcopy(read())

        def undo() -> None:
            if read() != old_values:
                write(old_values)
                self._on_changed()
                self._set_modified(modified)

        return undo

    def _physics_values(self) -> FlowSettings:
        """Eingaben der Seite „Randbedingungen“; bei ungültigen Werten der letzte gültige Stand."""
        try:
            return FlowSettings(**self.physics_panel.values(), controls=self.solver_panel.controls())
        except ValueError:
            return self.flow or self.project.flow

    # ------------------------------------------------------------- Eingaben
    def _on_page(self, key: str) -> None:
        if key.startswith("group:"):
            kind = key.split(":", 1)[1]
            self.group_panel.set_kind(kind)
            self.pages.setCurrentIndex(PAGE_INDEX["group"])
            self._show_results_view()
            return
        if key == "values":
            self.center.setCurrentWidget(self.results)
            return
        if key == "results":
            if self.project.path is not None and self.project.runs:
                runs = wf.summarize_runs(self.project.runs_dir(), [r.name for r in self.project.runs])
                notes = {r.name: r.note for r in self.project.runs}
                for s in runs:
                    s.note = notes.get(s.name, "")
                self.results.show_comparison(runs)
                self._set_shown_run(None)
            self.center.setCurrentWidget(self.results)
            return
        if key in PAGE_INDEX:
            self.pages.setCurrentIndex(PAGE_INDEX[key])
        if key in ("geometry", "domain") and self.surface is not None:
            self._show_geometry(self.view3d.highlight)
            self.center.setCurrentWidget(self.view3d)
        elif key == "mesh" and self.mesh_is_current() and self.project.path is not None:
            self.view3d.show_mesh(self.project.mesh_dir())
            self.center.setCurrentWidget(self.view3d)
        elif key == "mesh" and self.surface is not None:
            self._show_geometry()
            self.center.setCurrentWidget(self.view3d)

    def _show_geometry(self, highlight: int | None = None, selected: int | None = None) -> None:
        if self.surface is not None:
            self._update_domain()
            self.view3d.show_geometry(self.surface, highlight, self.mesh_panel.refinements, selected,
                                      self._region_surfaces(), callouts=self._callouts)

    def _region_surfaces(self) -> tuple:
        """Vorschau-Oberflächen der weiteren Fluidbereiche (zwischengespeichert)."""
        if not self.project.regions or self.project.path is None:
            return ()
        cache = getattr(self, "_region_surface_cache", {})
        out = []
        for reg in self.project.regions:
            key = (reg.name, reg.step_file, tuple(sorted(reg.face_roles.items())))
            if key not in cache:
                try:
                    cache[key] = preview_mesh(self.project.directory / reg.step_file, reg.face_roles)
                except Exception:  # noqa: BLE001 – Vorschau ist nicht entscheidend
                    continue
            out.append((reg.name, cache[key]))
        self._region_surface_cache = cache
        return tuple(out)

    def _on_face_picked(self, tag: int) -> None:
        """Fläche in der 3D-Ansicht doppelt angeklickt → auf der Geometrie-Seite auswählen."""
        if self.local_page.active():                  # Klick neben den Griff eines Quaders schließt die Seite nicht
            if self.local_page.kind() == "faces":
                self.local_page.toggle_face(tag)
            return
        self.tree.select_page("geometry")
        self.geometry_panel.select_face(tag)
        if not self.sidebar.is_open():
            self.open_page("Geometrie")
        self.stage_label.setText(f"Fläche F{tag} gewählt – links die Zuordnung (Wand/Einlass/Auslass) wählen.")

    def _show_face(self, tag: int | None) -> None:
        """Zeile in der Einlass- oder Wandtabelle gewählt → Fläche in der Geometrie zeigen."""
        if tag is None:
            return
        self._show_geometry(highlight=tag)
        self.center.setCurrentWidget(self.view3d)

    def _show_refinements(self, index: int | None) -> None:
        """Lokales Netz in der Tabelle gewählt → Geometrie mit Bereich zeigen."""
        if self.surface is None:
            return
        self._show_geometry(selected=index)
        self.center.setCurrentWidget(self.view3d)

    def _edit_refinement(self, kind: str, index: int | None) -> None:
        if self.step_model is None or self.geometry is None:
            QMessageBox.information(self, APP_NAME, "Bitte zuerst eine Geometrie importieren und "
                                    "Ein- und Auslass zuordnen.")
            return
        local_mesh_page.edit_single(self, kind, index, PAGE_INDEX["local"])

    def _on_changed(self) -> None:
        self._revalidate()
        self._set_modified(True)
        self._update_base_mesh()
        if self.view3d.mode == "geometry" and self.surface is not None:
            if (self.view3d.refinements != self.mesh_panel.refinements
                    or self.view3d.callouts != self._callouts):
                self._show_geometry(self.view3d.highlight, self.view3d.selected_refinement)

    def mesh_is_current(self) -> bool:
        if self.mesh_result is None or self.geometry is None:
            return False
        sig = wf.mesh_signature(self.geometry.path, self.geometry.roles, self.mesh_panel.settings())
        return sig == self.mesh_result.signature

    def hardware(self) -> Hardware:
        if self._hardware is None:
            try:
                backend = self.backend_factory(self.settings)
                if isinstance(backend, WslBackend):
                    self._hardware = detect_wsl_hardware(backend.distribution, backend.wsl_exe)
                else:
                    self._hardware = detect_local_hardware()
            except Exception:  # noqa: BLE001 – Anzeige darf nie am Hardwaretest scheitern
                self._hardware = detect_local_hardware()
        return self._hardware

    def _revalidate(self) -> None:
        issues: list[Issue] = []
        if self.step_model is not None:
            self.physics_panel.set_inlets([tag for tag, role in self.geometry_panel.roles().items()
                                           if role == "inlet"])
            self.physics_panel.set_walls([tag for tag, role in self.geometry_panel.roles().items()
                                          if role == "wall"])
        try:
            self.flow = FlowSettings(**self.physics_panel.values(), controls=self.solver_panel.controls())
        except ValueError as exc:
            self.flow = None
            issues.append(Issue(Severity.ERROR, "invalid_input", str(exc)))
        if self.step_model is None:
            issues.append(Issue(Severity.ERROR, "no_geometry",
                                "Noch keine Geometrie – bitte eine STEP-Datei mit dem Fluidvolumen "
                                "importieren (Datei → STEP importieren)."))
        else:
            for msg in check_roles(self.step_model, self.geometry_panel.roles()):
                issues.append(Issue(Severity.ERROR, "roles", msg))
            if not self.physics_panel.inlet_set and "inlet" in self.geometry_panel.roles().values():
                issues.append(Issue(Severity.ERROR, "inlet_missing",
                                    "Einlassvorgabe fehlt – unter „Randbedingungen“ Geschwindigkeit, Volumenstrom, "
                                    "Massenstrom oder Druck wählen."))
        settings = self.mesh_panel.settings()
        if self.geometry is not None and self.flow is not None and self.physics_panel.inlet_set:
            issues += wf.flow_issues(self.geometry, self.flow, settings)
        if self.step_model is not None:
            issues += wf.refinement_issues(self.step_model, settings)
        if self.mesh_result is not None:
            if self.mesh_is_current():
                issues += self.mesh_result.issues
            else:
                issues.append(Issue(Severity.WARNING, "mesh_outdated",
                                    "Das Netz passt nicht mehr zu Geometrie oder Netzeinstellungen und "
                                    "wird beim Start neu erzeugt."))
        if hasattr(self, "region_models") and self.project.regions:
            # beim Wärmetauscher überträgt die Trennwand – der Hinweis „Fluid behält die Einlasstemperatur“ träfe nicht zu
            issues = [i for i in issues if i.code != "adiabatic"] + self._region_issues()
        self.issues = issues
        self._show_issues()
        self._refresh_input_tree()
        self._update_derived()
        self._update_actions()

    def _refresh_input_tree(self) -> None:
        """Randbedingungen und Netze als Einträge im Analysebaum (wie in SolidWorks Flow)."""
        bcs = []
        if self.step_model is not None:
            flow = self.flow
            kind_txt = {"velocity": "Geschwindigkeit", "flow_rate": "Volumenstrom", "mass_flow": "Massenstrom",
                        "pressure": "Totaldruck"}
            value_txt = ""
            if flow is not None:
                v = flow.inlet_value
                value_txt = {"velocity": f"{v:.4g} m/s", "flow_rate": f"{v * 6e4:.4g} l/min",
                             "mass_flow": f"{v:.4g} kg/s", "pressure": f"{v:.4g} Pa"}.get(flow.inlet_kind, "")
            roles = self.geometry_panel.roles()
            for tag in sorted(roles):
                role = roles[tag]
                if role == "inlet" and not self.physics_panel.inlet_set:
                    bcs.append((f"Einlass F{tag}: nicht festgelegt", tag, "Vorgabe unter „Randbedingungen“ wählen",
                                "warn", "physics"))
                elif role == "inlet":
                    t_in = ""
                    if flow is not None and flow.thermal is not None:
                        t_in = f", {flow.thermal.temperature_of(tag):g} °C"
                    bcs.append((f"Einlass F{tag} – {kind_txt.get(flow.inlet_kind, '') if flow else ''} "
                                f"{value_txt}{t_in}", tag, "Einlass: Vorgabe gilt für alle Einlässe zusammen"))
                elif role == "outlet":
                    bcs.append((f"Auslass F{tag} – statischer Druck 0 Pa", tag, "Druckauslass"))
            for role, name in (("inlet", "Einlass"), ("outlet", "Auslass")):
                if role not in roles.values():
                    bcs.append((f"{name}: nicht gewählt", role, "In „Flächen zuordnen“ eine Fläche wählen",
                                "warn", "geometry"))
            if flow is not None and flow.thermal is not None:
                for f, m, val in flow.thermal.wall_overrides:
                    unit = {"temperature": f"{val:g} °C", "heat_flux": f"{val:g} W/m²", "adiabatic": "adiabat"}[m]
                    bcs.append((f"Wand F{f} – {unit}", f, "abweichende Wandbedingung"))
        self.tree.set_input_entries("physics", bcs)
        kinds = {"Einlass": "inlet", "Auslass": "outlet"}                  # dieselben Texte als Fahnen am Modell
        self._callouts = {tag: (text.replace(" – ", "\n", 1), kinds.get(text.split(" ")[0], "wall"), False)
                          for text, tag, *_ in bcs if isinstance(tag, int)}
        regions = []
        if self.flow is not None and not self.project.regions:
            regions.append((f"Fluid: {self.flow.fluid.name}", "fluid", "Stoffwerte auf der Seite „Randbedingungen“",
                            "regions", "physics"))
        if self.project.regions:
            regions.append((f"{pm.MAIN_REGION}", 0, "Geometrie und Fluid auf den eigenen Seiten"))
            for i, reg in enumerate(self.project.regions, 1):
                th = reg.flow.thermal
                regions.append((f"{reg.name} – {reg.flow.fluid.name}"
                                + (f", {th.inlet_temperature:g} °C" if th else ""), i, reg.step_file or ""))
        self.tree.set_input_entries("regions", regions)
        settings = self.mesh_panel.settings()
        level = f"Stufe {settings.global_level}" if settings.global_level else "benutzerdefiniert"
        meshes = [(f"Globales Netz – {level}", "global", "Grundnetz, Wandverfeinerung, Grenzschicht")]
        for i, r in enumerate(settings.refinements):
            meshes.append((f"{r.label} – Stufe {r.level}", i, r.describe()))
        self.tree.set_input_entries("mesh", meshes)
        if (self.view3d.mode == "geometry" and self.surface is not None and self.view3d.surface is self.surface
                and self.view3d.callouts != self._callouts):       # z. B. direkt nach dem Öffnen
            self._show_geometry(self.view3d.highlight, self.view3d.selected_refinement)

    def _on_input_selected(self, page: str, payload) -> None:
        if page in PAGE_INDEX:
            self.pages.setCurrentIndex(PAGE_INDEX[page])
        if page == "regions" and isinstance(payload, int):
            self.regions_panel.list.setCurrentRow(payload)
        elif page == "physics" and isinstance(payload, int):
            self._show_face(payload)
        elif page == "mesh" and isinstance(payload, int):
            self._show_refinements(payload)
        elif page == "mesh" and payload == "global":
            self._on_page("mesh")

    def _on_input_insert(self, page: str, kind: str) -> None:
        if page == "mesh":
            self._edit_refinement(kind, None)
        elif page == "physics":
            self.tree.select_page("geometry")
            self.open_page("Randbedingung einfügen")
            self.stage_label.setText("Randbedingungen: in „Flächen zuordnen“ einer Fläche Einlass oder "
                                     "Auslass zuweisen.")

    def set_output_open(self, open_: bool) -> None:
        """Ausgabefeld auf- oder zuklappen (Pfeil rechts oben im Feld oder Klick auf einen Reiter)."""
        self._output_open = bool(open_)
        self.output_toggle.setArrowType(Qt.DownArrow if open_ else Qt.UpArrow)
        total = max(self.output_split.height(), 400)
        height = self.OUTPUT_OPEN_H if open_ else self.OUTPUT_COLLAPSED_H
        self.output_split.setSizes([max(total - height, 100), height])

    def _on_output_tab_clicked(self, index: int) -> None:
        """Klick auf einen Reiter im zugeklappten Feld klappt es auf; im offenen Feld bleibt es offen."""
        if not self._output_open:
            self.set_output_open(True)

    def _update_output_alert(self, auto_open: bool = False) -> None:
        """Reitertext nennt Warnungen und Fehler. Von selbst aufklappen soll das Feld nur nach einer
        Aktion (Netz, Rechnung) mit neuer Warnung oder neuem Fehler, nicht bei fehlenden Eingaben."""
        errors = warns = 0
        for row in range(self.messages.count()):
            sev = self.messages.item(row).data(Qt.UserRole + 2)
            errors += sev == Severity.ERROR.value
            warns += sev == Severity.WARNING.value
        label = "Ausgabemeldungen"
        if errors or warns:
            parts = ([f"{errors} Fehler"] if errors else []) + (
                [f"{warns} Warnung" + ("en" if warns != 1 else "")] if warns else [])
            label += " (" + ", ".join(parts) + ")"
        self.bottom_tabs.setTabText(0, label)
        if auto_open and (errors or warns):
            self.bottom_tabs.setCurrentWidget(self.messages)
            self.set_output_open(True)

    def _show_issues(self) -> None:
        self.messages.clear()
        for issue in self.issues:
            item = QListWidgetItem(self.style().standardIcon(SEVERITY_ICON[issue.severity]), issue.message)
            item.setData(Qt.UserRole + 2, issue.severity.value)
            self._attach_suggestion(item, issue)
            self.messages.addItem(item)
        self._update_output_alert()

    SUGGESTION_CODES = {"property_temperature", "property_temperature_result"}

    def _attach_suggestion(self, item: QListWidgetItem, issue: Issue) -> None:
        item.setData(Qt.UserRole, issue.code)
        if issue.suggestion is not None and issue.code in self.SUGGESTION_CODES:
            item.setData(Qt.UserRole + 1, issue.suggestion)
            item.setToolTip(f"Doppelklick: Fluidtemperatur auf {issue.suggestion:g} °C setzen")

    def _apply_suggestion(self, item: QListWidgetItem) -> None:
        value = item.data(Qt.UserRole + 1)
        if value is None or item.data(Qt.UserRole) not in self.SUGGESTION_CODES:
            return
        pp = self.physics_panel
        if not pp.temperature.isVisibleTo(pp):
            QMessageBox.information(self, APP_NAME, "Bei benutzerdefinierten Fluiden die Stoffwerte bitte selbst "
                                    f"für etwa {value:g} °C eintragen.")
            return
        pp.temperature.setValue(float(value))
        self.tree.select_page("physics")
        self.stage_label.setText(f"Fluidtemperatur auf {value:g} °C gesetzt – Stoffwerte aktualisiert. "
                                 "Für die Ergebnisse neu rechnen.")

    def _show_run_issues(self, report: ValidationReport, run_name: str) -> None:
        """Warnungen aus der Rechnung (z. B. Nachprüfung mit Rechenergebnis) unter die Meldungen setzen."""
        known = {i.code for i in self.issues}
        added = False
        for issue in report.issues:
            if issue.severity is Severity.INFO or issue.code in known:
                continue
            item = QListWidgetItem(self.style().standardIcon(SEVERITY_ICON[issue.severity]),
                                   f"{run_name}: {issue.message}")
            item.setData(Qt.UserRole + 2, issue.severity.value)
            self._attach_suggestion(item, issue)
            self.messages.addItem(item)
            added = True
        self._update_output_alert(auto_open=added)

    def _update_derived(self) -> None:
        g, f = self.geometry, self.flow
        settings = self.mesh_panel.settings()
        if g is None or f is None:
            self.re_label.setText("")
            self.physics_panel.show_reynolds("Die Reynolds-Zahl erscheint nach dem STEP-Import und der "
                                             "Zuordnung von Ein- und Auslass.")
            self.mesh_panel.show_estimate("")
            self.mesh_panel.show_status("Kein Netz vorhanden.")
            self.solver_panel.show_hardware("")
            return
        setup = wf.flow_setup(g, f)
        regime = {"laminar": "laminar", "transitional": "Übergangsbereich", "turbulent": "turbulent"}[
            calc.flow_regime(setup.reynolds)]
        model = {TurbulenceModel.LAMINAR: "laminar", TurbulenceModel.K_EPSILON: "k-ε realizable"}.get(
            setup.resolved_turbulence, "k-ω SST")
        self.re_label.setText(f"Re = {_de(setup.reynolds)} ({regime}) · Modell: {model}"
                              if self.physics_panel.inlet_set else "")
        est = " (Schätzung aus Δp ≈ ρ·u², ergibt sich aus der Rechnung)" if f.pressure_driven else ""
        self.physics_panel.show_reynolds(
            f"Re = {_de(setup.reynolds)} – {regime} (bezogen auf Einlass, D = {g.diameter * 1000:.4g} mm). "
            f"Verwendetes Modell: {model}. Einlass: {setup.mean_velocity:.4g} m/s, "
            f"{setup.mean_velocity * g.inlet_area * 6e4:.4g} l/min{est}."
            if self.physics_panel.inlet_set else "Einlassvorgabe wählen, dann erscheint die Reynolds-Zahl.")
        cells = wf.estimate_cells(g, settings)
        d = g.diameter
        self.mesh_panel.show_estimate(
            f"Bezugsdurchmesser D = {d * 1000:.4g} mm (Einlass) · Grundzelle "
            f"{settings.base_cell_size(d) * 1000:.3g} mm · an der Wand {settings.wall_cell_size(d) * 1000:.3g} mm"
            f" · erste Prismenlage ≈ {settings.first_layer_thickness(d) * 1000:.3g} mm\n"
            f"Erwartete Zellzahl ≈ {_de(cells)} (Schätzung ±20 %)."
        )
        if self.mesh_result is None:
            self.mesh_panel.show_status("Kein Netz vorhanden.")
        else:
            q = self.mesh_result.quality
            state = "aktuell" if self.mesh_is_current() else "veraltet – wird neu erzeugt"
            self.mesh_panel.show_status(
                f"<b>Netz {state}:</b> {_de(q.cells)} Zellen (Hexaeder {_de(q.hexahedra)}, Prismen "
                f"{_de(q.prisms)}, Polyeder {_de(q.polyhedra)}) · Nichtorthogonalität max. "
                f"{q.max_non_ortho:.0f}° · Schiefe max. {q.max_skewness:.2f}"
                + (f" · Prismenabdeckung {q.layer_coverage:.0f} %" if q.layer_coverage is not None else "")
            )
        n_cells = self.mesh_result.quality.cells if self.mesh_is_current() else cells
        hw = self.hardware()
        n = suggest_processes(hw, self.solver_panel.selected_profile(), n_cells)
        text = (f"{hw.cpu_model}: {hw.physical_cores} physische Kerne, {hw.memory_available_gb:.0f} GB "
                f"verfügbar.\nVorschlag: {n} Prozess(e), geschätzter Speicherbedarf "
                f"{estimate_memory_gb(n_cells, n):.1f} GB.")
        warning = memory_warning(hw, n_cells, n)
        if warning:
            import html as _html

            from cfd_studio.ui import icons

            text = (_html.escape(text).replace("\n", "<br>") + "<br>" + icons.inline_html("warn")
                    + "&nbsp;" + _html.escape(warning))
        self.solver_panel.show_hardware(text)

    def _gui_busy(self) -> bool:
        return self.thread is not None or self._import_busy or (self.cht is not None and self.cht.busy())

    def _busy(self) -> bool:
        """Rechnet die Oberfläche oder der KI-Assistent? Dann nichts Zweites starten (Arbeitsspeicher)."""
        return self._gui_busy() or (self.ai_panel is not None and self.ai_panel.heavy_running())

    # Geschätzte Dauer der Importschritte: (Sekunden fest, je MB, je CAD-Fläche); grob kalibriert,
    # dauert ein Schritt länger, wird die Schätzung gestreckt
    IMPORT_COST = {"read": (1.0, 0.5, 0.002), "merge": (2.0, 0.5, 0.03), "open_ends": (1.0, 0.5, 0.003),
                   "extract": (3.0, 1.0, 0.05), "preview": (1.0, 0.3, 0.01),
                   "external": (2.0, 0.5, 0.01)}

    def _with_progress(self, kind: str, text: str, step: Path, fn, *args):
        """``fn(*args)`` im Hintergrund ausführen; Ladebalken mit Restzeit, Oberfläche bleibt bedienbar."""
        from cfd_studio.geometry.cht_geometry import step_counts
        from cfd_studio.ui.cht_panel import format_remaining

        faces, _, mb = step_counts(step)
        c0, c_mb, c_face = self.IMPORT_COST[kind]
        est = c0 + c_mb * mb + c_face * faces
        box: dict = {}

        def run():
            try:
                box["value"] = fn(*args)
            except BaseException as exc:  # noqa: BLE001 – im GUI-Thread weitergeben
                box["error"] = exc

        worker = threading.Thread(target=run, daemon=True)
        self._import_busy = True
        self._update_actions()
        worker.start()
        t0 = time.monotonic()
        self.progress.setRange(0, 1000)
        self.progress.setMinimumWidth(300)
        self.progress.setMaximumWidth(340)
        try:
            while worker.is_alive():
                elapsed = time.monotonic() - t0
                if elapsed > 0.4:          # kurze Schritte ohne Flackern
                    est_eff = max(est, elapsed * 1.05)
                    eta = format_remaining(est_eff - elapsed)
                    self.progress.show()
                    self.progress.setValue(int(1000 * elapsed / est_eff))
                    self.progress.setFormat(f"%p % – {eta}")
                    self.stage_label.setText(f"{text} … {eta}")
                QApplication.processEvents(QEventLoop.AllEvents, 50)
                worker.join(0.05)
        finally:
            self._import_busy = False
            self.progress.hide()
            self._update_actions()
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def _update_actions(self) -> None:
        self._update_mode_actions()
        self.flow_commands.update()

    def _update_mode_actions(self) -> None:
        if self.ai_panel is not None:          # Projekt/STEP gewechselt -> Assistent arbeitet mit der neuen
            self.ai_panel.sync_step()
        busy = self._busy()
        assembly = self._assembly_mode() and self.cht is not None
        self.act_delete_project.setEnabled(not busy and self.project.path is not None)
        self.act_open_folder.setEnabled(self.project.path is not None)
        self.act_base_mesh.setEnabled(self.project.path is not None)
        self.insert_extras.update()
        # Befehle, die es in der Betriebsart nicht gibt, stehen nicht grau herum, sondern fehlen
        self.act_curve.setVisible(not assembly)
        for a in (self.act_param, self.act_fem, self.act_input["goal"], self.act_geo_check, self.act_lids, self.act_leak):
            a.setVisible(assembly)
        has_input = self.cht.geo is not None if assembly else self.step_model is not None
        for a in self.act_input.values():
            a.setEnabled(not busy and has_input)
        self.m_devices.menuAction().setVisible(assembly)
        self.m_devices.setEnabled(not busy and has_input)
        if assembly:
            self.act_mesh.setEnabled(self.cht.can_mesh())
            self.act_run.setEnabled(self.cht.can_run())
            self.act_calc_options.setEnabled(self.cht.can_run())
            has_runs = self.cht.project is not None and bool(self.cht.project.runs_of())
            for a in self.act_insert.values():
                a.setEnabled(has_runs)
            self.act_param.setEnabled(self.cht.can_run())
            self.act_study.setEnabled(not busy and self.cht.can_mesh())     # Netzstudie der Baugruppe
            if hasattr(self, "act_fem"):
                self.act_fem.setEnabled(not busy and self.cht.geo is not None and bool(
                    self.cht.project is not None and self.cht.project.runs_of()))
            self.act_report.setEnabled(not busy and self.cht.current_run is not None)
            self.act_report_as.setEnabled(self.act_report.isEnabled())
            self.act_cancel.setEnabled(busy)
            for a in (self.act_new, self.act_new_template, self.act_open, self.act_import, self.act_general,
                      self.act_template, self.act_clone, self.act_save_as):
                a.setEnabled(not busy)
            has_step = self.cht.geo is not None or bool(self.cht.project is not None and self.cht.project.step_file)
            for a in (self.act_geo_check, self.act_lids, self.act_leak):
                a.setEnabled(has_step and not busy)
            return
        for a in self.act_insert.values() if hasattr(self, "act_insert") else ():
            a.setEnabled(True)
        if hasattr(self, "act_fem"):
            self.act_fem.setEnabled(False)
        geometry_ok = self.geometry is not None
        blocking = [i for i in self.issues if i.code not in NON_BLOCKING]
        self.act_mesh.setEnabled(not busy and geometry_ok)
        self.mesh_panel.generate_btn.setEnabled(not busy and geometry_ok)
        self.act_run.setEnabled(not busy and geometry_ok and not has_errors(blocking))
        self.act_study.setEnabled(self.act_run.isEnabled())
        self.act_curve.setEnabled(self.act_run.isEnabled())
        self.act_calc_options.setEnabled(not busy)
        self.act_cancel.setEnabled(busy)
        for w in (self.act_new, self.act_new_template, self.act_open, self.act_import, self.act_save_as,
                  self.physics_panel, self.mesh_panel, self.solver_panel):
            w.setEnabled(not busy)
        for a in (self.act_general, self.act_template, self.act_clone):
            a.setEnabled(not busy and self.project.path is not None)
        self.geometry_panel.set_editable(not busy)

    # ------------------------------------------------------ Hintergrundaufgaben
    def _prepare_job(self) -> CaseRunner | None:
        if self.project.path is None and not self.save_project_as():
            return None
        if not self.save_project():
            return None
        problem = openfoam_path_problem(self.project.directory)
        if problem:
            QMessageBox.critical(self, APP_NAME, problem)
            return None
        try:
            backend = self.backend_factory(self.settings)
        except BackendUnavailable as exc:
            backend, message = None, str(exc)
        else:
            message = "Kein Berechnungssystem (OpenFOAM) gefunden."
        if backend is None:
            answer = QMessageBox.question(
                self, APP_NAME, f"{message}\n\nSystemprüfung öffnen? Sie zeigt, was fehlt und wie es "
                "sich beheben lässt.", QMessageBox.Yes | QMessageBox.No)
            if answer == QMessageBox.Yes:
                self.system_check()
            return None
        if isinstance(backend, WslBackend) and is_slow_wsl_path(str(self.project.directory)):
            self.log.appendPlainText("Hinweis: Das Projekt liegt auf einem Windows-Laufwerk. WSL2 rechnet "
                                     "im Linux-Dateisystem deutlich schneller.\n")
        elif isinstance(backend, WindowsBackend) and str(self.project.directory).startswith(("\\\\", "//")):
            self.log.appendPlainText("Hinweis: Das Projekt liegt auf einem Netzlaufwerk oder in WSL. OpenFOAM "
                                     "direkt unter Windows rechnet auf einem Windows-Laufwerk schneller.\n")
        return CaseRunner(backend)

    def _start_job(self, kind: str, job, runner: CaseRunner, cores: int | None = None) -> None:
        self.job_kind = kind
        self.thread = QThread(self)
        self.worker = JobWorker(job, runner)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.log_lines.connect(self._on_job_log)
        self.worker.residuals.connect(self.monitor.set_residuals)
        self.worker.residuals.connect(self._on_progress)
        max_it = self.flow.controls.max_iterations if self.flow is not None else 2000
        from cfd_studio.ui.cht_panel import StageProgress

        self._stage_progress = StageProgress()
        if kind == "mesh":
            self.progress.setRange(0, 0)                   # bis zur ersten Stufenmeldung unbestimmt
            self.progress.setFormat("Vernetzung …")
            if not hasattr(self, "_stage_timer"):
                from PySide6.QtCore import QTimer

                self._stage_timer = QTimer(self)
                self._stage_timer.setInterval(1000)
                self._stage_timer.timeout.connect(self._tick_stage)
            self._stage_timer.start()
        else:
            self.progress.setRange(0, max_it)
            self.progress.setValue(0)
            self.progress.setFormat("Iteration %v von max. %m")
        self.progress.show()
        self.worker.stage.connect(self.stage_label.setText)
        self.worker.finished.connect(self._on_job_finished)
        self.worker.failed.connect(self._on_job_failed)
        self.worker.cancelled.connect(self._on_job_cancelled)
        if kind != "mesh":
            cells = self.mesh_result.quality.cells if self.mesh_result is not None and self.mesh_is_current() else None
            self.monitor.start(self.current_run or "", "OpenFOAM", cells, cores,
                               has_goals=False)
        self.bottom_tabs.setCurrentWidget(self.log)
        self.thread.start()
        self._update_actions()

    def _on_job_log(self, text: str) -> None:
        """Protokollzeilen; Stufenmeldungen (@@…) steuern Fortschrittsbalken und Restzeit."""
        from cfd_studio.geometry.cht_geometry import parse_stage

        keep = []
        for line in text.splitlines():
            st = parse_stage(line.split("CFD Studio: ", 1)[-1])
            if st is not None and getattr(self, "_stage_progress", None) is not None:
                self._stage_progress.start_stage(st)
                self._tick_stage()
            elif st is None:
                keep.append(line)
        if keep:
            self.log.appendPlainText("\n".join(keep))

    def _tick_stage(self) -> None:
        from cfd_studio.ui.cht_panel import format_remaining

        if not self._busy():
            if hasattr(self, "_stage_timer"):
                self._stage_timer.stop()
            return
        frac, remaining, text = self._stage_progress.state()
        if not text:
            return
        eta = format_remaining(remaining) if remaining is not None else ""
        self.progress.setRange(0, 1000)
        self.progress.setValue(int(frac * 1000))
        self.progress.setFormat("%p %" + (f" – {eta}" if eta else ""))
        self.stage_label.setText(f"{text} … {eta}")

    def _on_progress(self, residuals: dict) -> None:
        n = max((len(v) for v in residuals.values()), default=0)
        if self.progress.maximum() > 0:
            self.progress.setValue(min(n, self.progress.maximum()))

    def start_mesh(self) -> None:
        if self._assembly_mode() and self.cht is not None:
            self.cht.start_mesh()
            return
        if self._busy() or self.geometry is None:
            return
        runner = self._prepare_job()
        if runner is None:
            return
        geometry, settings, mesh_dir = self.geometry, self.mesh_panel.settings(), self.project.mesh_dir()
        self.log.clear()
        self.log.appendPlainText(
            f"Vernetzung: {geometry.path.name}, Grundzelle D/{settings.cells_per_diameter:g}\n")
        self.stage_label.setText("Vernetzung gestartet")
        self._start_job("mesh", lambda r, on_line: wf.generate_mesh(geometry, settings, mesh_dir, r, on_line),
                        runner)

    def start_run(self, remesh: bool = False) -> None:
        """Rechnung ohne Startdialog (KI-Assistent, Stapel). ``remesh``: auch ein passendes Netz neu erzeugen."""
        if self._assembly_mode() and self.cht is not None:
            self.cht.start_run(remesh)
            return
        if self._busy() or self.geometry is None or self.flow is None:
            return
        if self.project.regions:
            self.start_exchanger()
            return
        runner = self._prepare_job()
        if runner is None:
            return
        geometry, flow, settings = self.geometry, self.flow, self.mesh_panel.settings()
        mesh_dir = self.project.mesh_dir()
        need_mesh = remesh or not self.mesh_is_current()
        cells = wf.estimate_cells(geometry, settings) if need_mesh else self.mesh_result.quality.cells
        n = suggest_processes(self.hardware(), self.solver_panel.selected_profile(), cells)
        record, case_dir = self.project.new_run()
        record.status = "running"
        self.current_run = record.name
        pm.save_project(self.project)
        self.tree.update_run(record.name, "läuft")

        def job(r: CaseRunner, on_line):
            mesh = wf.generate_mesh(geometry, settings, mesh_dir, r, on_line) if need_mesh else None
            report = wf.run_simulation(geometry, flow, mesh_dir, case_dir, r, on_line, n_processes=n)
            return mesh, report

        self.log.clear()
        self.log.appendPlainText(f"Lauf {record.name}: {case_dir}\n{n} Prozess(e)"
                                 + (", Netz wird zuerst erzeugt" if need_mesh else "") + "\n")
        self.residual_plot.clear()
        self.results.clear()
        self._show_monitor()
        self.stage_label.setText("Berechnung gestartet")
        self._start_job("run", job, runner, n)

    def start_exchanger(self) -> None:
        """Wärmetauscher-Lauf: alle Fluidbereiche vernetzen/rechnen, Energie gekoppelt."""
        if any(i.severity is Severity.ERROR for i in self.issues):
            return
        runner = self._prepare_job()
        if runner is None:
            return
        self._store_inputs()
        cases = self._region_cases()
        settings = self.mesh_panel.settings()
        wall = self.regions_panel.wall()
        n = suggest_processes(self.hardware(), self.solver_panel.selected_profile(),
                              self.mesh_result.quality.cells if self.mesh_result else 50_000)
        record, case_dir = self.project.new_run()
        record.name = record.name.replace("run-", "wt-")
        case_dir = case_dir.with_name(record.name)
        record.status = "running"
        self.current_run = record.name
        pm.save_project(self.project)
        self.tree.update_run(record.name, "läuft")

        def job(r: CaseRunner, on_line):
            return wf.run_exchanger(cases, settings, case_dir, r, wall["conductivity"], wall["max_gap"], n, on_line)

        self.log.clear()
        self.log.appendPlainText(f"Wärmetauscher {record.name}: {len(cases)} Fluidbereiche, {n} Prozess(e)\n")
        self.residual_plot.clear()
        self.results.clear()
        self._show_monitor()
        self.stage_label.setText("Wärmetauscher-Rechnung gestartet")
        self._start_job("hx", job, runner, n)

    def _show_exchanger(self, name: str, summary: dict) -> None:
        """Wärmetauscher-Lauf anzeigen: Kennwerte und alle Bereiche gemeinsam in 3D."""
        case_dir = self.project.runs_dir() / name
        self.results.show_exchanger(summary, name)
        self._set_shown_run(None)
        dirs, dens = [], []
        for reg_name, info in summary.get("regions_flow", {}).items():
            sub = case_dir / info["dir"]
            try:
                meta = json.loads((sub / "cfdstudio_setup.json").read_text(encoding="utf-8"))
                dens.append(float(meta["setup"]["fluid"]["density"]))
            except (OSError, ValueError, KeyError):
                dens.append(1000.0)
            dirs.append(sub)
        self.view3d.features = self._ensure_features()
        self._loaded_regions = list(summary.get("regions_flow", {}))
        if dirs and self.view3d.load_many(dirs, dens):
            self._refresh_feature_fields()
            q = summary.get("heat_flow")
            self.view3d.set_caption(f"{name} · Wärmetauscher, {len(dirs)} Fluidbereiche"
                                    + (f" · Wärmestrom {q:.4g} W" if isinstance(q, (int, float)) else ""))

    def start_study(self, confirm: bool = True) -> None:
        """Netzstudie: drei systematisch verfeinerte Netze, GCI für den Druckverlust."""
        if self._assembly_mode() and self.cht is not None:
            self.cht.start_mesh_study()
            return
        if self._busy() or self.geometry is None or self.flow is None:
            return
        geometry, flow, settings = self.geometry, self.flow, self.mesh_panel.settings()
        estimates = [wf.estimate_cells(geometry, settings.refined(f) if f != 1 else settings)
                     for f in wf.STUDY_FACTORS]
        if confirm:
            answer = QMessageBox.question(
                self, APP_NAME,
                "Netzstudie mit drei Netzen (je Richtung 1,3-fach feiner):\n"
                + "\n".join(f"  Netz {i + 1}: ≈ {_de(n)} Zellen" for i, n in enumerate(estimates))
                + "\n\nJedes Netz wird vollständig gerechnet. Das kann deutlich länger dauern als "
                  "eine einzelne Rechnung. Starten?",
                QMessageBox.Yes | QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        runner = self._prepare_job()
        if runner is None:
            return
        record, study_dir = self.project.new_run()
        record.name = record.name.replace("run-", "studie-")
        study_dir = study_dir.with_name(record.name)
        record.status = "running"
        self.current_run = record.name
        pm.save_project(self.project)
        self.tree.update_run(record.name, "läuft")
        hw, profile = self.hardware(), self.solver_panel.selected_profile()

        def job(r: CaseRunner, on_line):
            return wf.run_mesh_study(geometry, flow, settings, study_dir, r,
                                     lambda cells: suggest_processes(hw, profile, cells), on_line)

        self.log.clear()
        self.log.appendPlainText(f"Netzstudie {record.name}: {study_dir}\n")
        self.residual_plot.clear()
        self.results.clear()
        self._show_monitor()
        self.stage_label.setText("Netzstudie gestartet")
        self._start_job("study", job, runner)

    def start_curve(self, factors: tuple[float, ...] | None = None) -> None:
        """Anlagenkennlinie: mehrere Rechnungen mit skalierter Einlassvorgabe auf demselben Netz."""
        if self._busy() or self.geometry is None or self.flow is None:
            return
        if factors is None:
            text, ok = QInputDialog.getText(
                self, "Kennlinie",
                "Faktoren auf die aktuelle Einlassvorgabe (durch Leerzeichen getrennt).\n"
                "Jeder Punkt ist eine vollständige Rechnung auf dem aktuellen Netz:",
                text="  ".join(f"{f:g}".replace(".", ",") for f in wf.CURVE_FACTORS))
            if not ok:
                return
            factors = parse_factors(text)
            if len(factors) < 3 or min(factors) <= 0:
                QMessageBox.warning(self, APP_NAME, "Bitte mindestens drei positive Faktoren angeben, "
                                    "z. B. 0,5 0,75 1 1,25 1,5")
                return
        runner = self._prepare_job()
        if runner is None:
            return
        geometry, flow, settings = self.geometry, self.flow, self.mesh_panel.settings()
        mesh_dir = self.project.mesh_dir()
        need_mesh = not self.mesh_is_current()
        cells = wf.estimate_cells(geometry, settings) if need_mesh else self.mesh_result.quality.cells
        n = suggest_processes(self.hardware(), self.solver_panel.selected_profile(), cells)
        record, curve_dir = self.project.new_run()
        record.name = record.name.replace("run-", "kennlinie-")
        curve_dir = curve_dir.with_name(record.name)
        record.status = "running"
        self.current_run = record.name
        pm.save_project(self.project)
        self.tree.update_run(record.name, "läuft")

        def job(r: CaseRunner, on_line):
            if need_mesh:
                wf.generate_mesh(geometry, settings, mesh_dir, r, on_line)
            return wf.run_characteristic(geometry, flow, mesh_dir, curve_dir, r, n, on_line, factors)

        self.log.clear()
        self.log.appendPlainText(f"Kennlinie {record.name}: {len(factors)} Punkte, Faktoren "
                                 + ", ".join(f"{f:g}" for f in factors) + "\n")
        self.residual_plot.clear()
        self.results.clear()
        self._show_monitor()
        self.stage_label.setText("Kennlinie gestartet")
        self._start_job("curve", job, runner, n)

    def edit_note(self, name: str, text: str | None = None) -> bool:
        rec = next((r for r in self.project.runs if r.name == name), None)
        if rec is None:
            return False
        if text is None:
            text, ok = QInputDialog.getText(self, "Notiz zum Lauf", f"Notiz zu {name}:", text=rec.note)
            if not ok:
                return False
        rec.note = text.strip()
        try:
            pm.save_project(self.project)
        except OSError:
            pass
        self.tree.set_note(name, rec.note)
        return True

    def delete_run(self, name: str, confirm: bool = True) -> bool:
        """Lauf samt Ergebnisordner löschen (nach Rückfrage)."""
        if self._busy() and name == self.current_run:
            QMessageBox.information(self, APP_NAME, "Der laufende Lauf kann nicht gelöscht werden.")
            return False
        if confirm:
            size = self.project.run_size(name) / 1e6
            answer = QMessageBox.question(
                self, APP_NAME, f"Lauf „{name}“ mit allen Ergebnissen löschen ({size:.0f} MB)?\n"
                "Das kann nicht rückgängig gemacht werden.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return False
        try:
            self.project.delete_run(name)
            pm.save_project(self.project)
        except (pm.ProjectError, OSError) as exc:
            QMessageBox.warning(self, APP_NAME, f"Lauf konnte nicht gelöscht werden:\n{exc}")
            return False
        self.tree.remove_run(name)
        if self.shown_run == name:
            self._set_shown_run(None)
            self.results.clear()
            self.results.summary.setText("Lauf gelöscht.")
            self.results.set_case(None)
        self.stage_label.setText(f"Lauf {name} gelöscht")
        return True

    def edit_pump_curve(self, text: str | None = None) -> bool:
        """Pumpenkennlinie (Datenblatt: Q in m³/h, H in m) zur angezeigten Kennlinie eingeben."""
        if not self.shown_run:
            return False
        curve_dir = self.project.runs_dir() / self.shown_run
        curve = wf.read_curve(curve_dir)
        if curve is None:
            return False
        meta_file = curve_dir / curve.points[0].run_dir / "cfdstudio_setup.json"
        try:
            density = float(json.loads(meta_file.read_text(encoding="utf-8"))["flow"]["fluid"]["density"])
        except (OSError, ValueError, KeyError):
            density = self.flow.fluid.density if self.flow else 998.2
        if text is None:
            current = "\n".join(f"{q * 3600:.4g} {dp / (density * 9.81):.4g}".replace(".", ",")
                                for q, dp in curve.pump) or "0 12\n5 11\n10 8\n15 3"
            text, ok = QInputDialog.getMultiLineText(
                self, "Pumpenkennlinie",
                "Je Zeile Volumenstrom in m³/h und Förderhöhe in m (Datenblatt), z. B. „10 8,5“.\n"
                "Leer lassen, um die Pumpe zu entfernen:", current)
            if not ok:
                return False
        try:
            curve.pump = wf.parse_pump_curve(text, density) if text.strip() else []
        except ValueError as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
            return False
        wf.save_curve(curve_dir, curve)
        self.results.show_curve(curve, self.shown_run)
        self._set_shown_run(self.shown_run)
        op = curve.operating_point()
        self.stage_label.setText(
            f"Betriebspunkt: {op[0] * 3600:.3g} m³/h bei {op[1]:.4g} Pa"
            + (" – außerhalb der gerechneten Punkte (extrapoliert), Kennlinie erweitern" if curve.extrapolated(op[0])
               else "") if op else
            ("Pumpe entfernt" if not curve.pump else
             "Kein Schnittpunkt im Bereich der Pumpenkennlinie – Pumpe zu stark oder zu schwach für dieses Bauteil"))
        return True

    def cancel_job(self, choice: str | None = None) -> None:
        """Roter Knopf: fragt, ob der aktuelle Stand als Ergebnis gespeichert oder verworfen wird."""
        from cfd_studio.ui.cancel_dialog import CONTINUE, SAVE, ask_cancel

        cht_busy = self.cht is not None and self.cht.busy()
        worker = self.cht.worker if cht_busy else self.worker
        runner = getattr(worker, "runner", None)
        if worker is None and not getattr(self, "batch", None):
            return
        solver = bool(runner is not None and runner.solver_running())
        choice = choice or ask_cancel(self, solver)
        if choice == CONTINUE:
            return
        if getattr(self, "batch", None) is not None:   # Abbrechen beendet auch die Stapelverarbeitung
            self.batch.cancel()
            self.batch = None
        if choice == SAVE and runner is not None and runner.stop_and_save():
            self.stage_label.setText("Rechnung wird beendet – der aktuelle Stand wird ausgewertet …")
            self.log.appendPlainText("CFD Studio: Abbruch mit Speichern – Löser endet bei der aktuellen Iteration.")
            return
        if cht_busy:
            self.stage_label.setText("Wird abgebrochen …")
            self.cht.cancel()
            return
        if self.worker:
            self.stage_label.setText("Wird abgebrochen …")
            self.worker.cancel()

    def _end_job(self, run_status: str | None = None) -> None:
        self.view3d.ensure_mouse()                 # Maussteuerung nach der Rechnung sicherstellen
        if self.job_kind in ("run", "study", "curve", "hx") and self.current_run:
            for rec in self.project.runs:
                if rec.name == self.current_run:
                    rec.status = run_status or "failed"
            labels = {"converged": "konvergiert", "goal_converged": "Zielgröße stabil",
                      "independent": "netzunabhängig", "dependent": "netzabhängig", "diverged": "divergiert",
                      "curve": "Kennlinie", "curve_incomplete": "Kennlinie unvollständig",
                      "hx": "Wärmetauscher",
                      "max_iterations": "Iterationsgrenze", "user_stopped": "vom Anwender beendet",
                      "failed": "Fehler", "cancelled": "abgebrochen", "blocked": "blockiert"}
            label = labels.get(run_status, run_status or "Fehler")
            self.tree.update_run(self.current_run, label)
            self.monitor.finish(f"Beendet: {label}")
            try:
                pm.save_project(self.project)
            except OSError:
                pass
        self.monitor.finish("Beendet")                # ohne Lauf-Eintrag; sonst steht das Ergebnis schon da
        self.progress.hide()
        if self.thread:
            self.thread.quit()
            self.thread.wait()
        self.thread = None
        self.worker = None
        self.job_kind = None
        self._revalidate()

    def _on_job_finished(self, result) -> None:
        if self.job_kind == "mesh":
            self.mesh_result = result
            self._end_job()
            self.stage_label.setText(
                f"Netz erzeugt: {_de(result.quality.cells)} Zellen in {result.wall_time_s:.0f} s"
                + ("" if result.ok else " – Qualitätsprobleme, siehe Meldungen"))
            self.tree.select_page("mesh")
            self.view3d.show_mesh(self.project.mesh_dir())
            self.center.setCurrentWidget(self.view3d)
            self.bottom_tabs.setCurrentWidget(self.messages)
            self._update_output_alert(auto_open=not result.ok)
            return
        if self.job_kind == "study":
            study = result
            name = self.current_run or ""
            self.results.show_study(study, name)
            self._set_shown_run(name)
            self._end_job("independent" if study.passed else "dependent")
            self.center.setCurrentWidget(self.results)
            self.stage_label.setText("Netzstudie fertig – " + study.message)
            return
        if self.job_kind == "hx":
            name = self.current_run or ""
            after = self._take_after_run()
            self._end_job("hx")
            if after["load"]:
                self._show_exchanger(name, result)
                self.center.setCurrentWidget(self.results)
            self._on_run_done(name, after)
            q = result.get("heat_flow")
            self.stage_label.setText("Wärmetauscher fertig" + (f" – übertragen {q:.4g} W" if q is not None else ""))
            return
        if self.job_kind == "curve":
            curve = result
            name = self.current_run or ""
            self.results.show_curve(curve, name)
            self._set_shown_run(name)
            self._end_job("curve" if all(p.ok for p in curve.points) else "curve_incomplete")
            self.mesh_result = wf.read_mesh_result(self.project.mesh_dir())
            self.center.setCurrentWidget(self.results)
            self.stage_label.setText("Kennlinie fertig – " + curve.message)
            return
        mesh, report = result
        if mesh is not None:
            self.mesh_result = mesh
        run, after = self.current_run or "", self._take_after_run()
        if not after["load"]:
            self._end_job(report.solver_status)
            self._show_run_issues(report, run)
            self.stage_label.setText(f"{run} ist fertig ({report.solver_status}). Das Ergebnis steht unter „Läufe“.")
            self._on_run_done(run, after)
            return
        if report.results is not None and run:
            try:
                self._show_3d(run)          # zuerst: Laufordner setzen (Zielgrößen, Profile)
            except Exception:  # noqa: BLE001
                pass
        self.results.show_report(report, run)
        self._set_shown_run(run if report.results is not None else None)
        self._end_job(report.solver_status)
        self._show_run_issues(report, run)
        self._show_3d(run)
        self._present_result(report, run)
        self.bottom_tabs.setCurrentWidget(self.messages)
        verdict = "alle Prüfungen bestanden" if report.passed else "Prüfungen nicht bestanden"
        self.stage_label.setText(f"Fertig ({report.solver_status}) – {verdict}")
        self._on_run_done(run, after)

    def _take_after_run(self) -> dict:
        from cfd_studio.ui.run_dialog import RunOptions

        after, self._after_run = self._after_run or RunOptions().after(), None
        return after

    def _on_job_failed(self, message: str) -> None:
        kind, self._after_run = self.job_kind, None
        self._end_job("failed")
        self.stage_label.setText("Vernetzung fehlgeschlagen" if kind == "mesh" else "Berechnung fehlgeschlagen")
        self.log.appendPlainText("\nFEHLER:\n" + message)
        self.bottom_tabs.setCurrentWidget(self.log)
        self.set_output_open(True)
        QMessageBox.critical(self, APP_NAME, f"{'Die Vernetzung' if kind == 'mesh' else 'Die Berechnung'} "
                             f"ist fehlgeschlagen:\n\n{message[-1500:]}")

    def _on_job_cancelled(self) -> None:
        self._after_run = None
        self._end_job("cancelled")
        self.stage_label.setText("Abgebrochen")

    # ------------------------------------------------------------ Fluidbereiche
    def _load_region_models(self) -> None:
        """STEP-Modelle der weiteren Fluidbereiche lesen und die Seite füllen."""
        self.region_models = {}
        if self.project.path is not None:
            for reg in self.project.regions:
                path = self.project.directory / reg.step_file if reg.step_file else None
                if path is not None and path.exists():
                    try:
                        self.region_models[reg.name] = inspect_step(path)
                    except StepImportError:
                        pass
        self.regions_panel.set_regions(self.project.regions, self.region_models, {
            "material": self.project.wall_material, "conductivity": self.project.wall_conductivity,
            "max_gap": self.project.max_wall_gap})

    def add_region(self, path: Path | None = None, name: str | None = None) -> pm.FluidRegion | None:
        """Weiteren Fluidbereich aus einer STEP-Datei anlegen (Rollen vorgeschlagen, Wasser 20 °C)."""
        if self.project.path is None:
            QMessageBox.information(self, APP_NAME, "Bitte zuerst das Projekt speichern.")
            if not self.save_project_as():
                return None
        if path is None:
            fname, _ = QFileDialog.getOpenFileName(self, "Fluidvolumen des Bereichs (STEP)", "",
                                                   STEP_FILTER)
            if not fname:
                return None
            path = Path(fname)
        if name is None:
            default = f"Bereich {len(self.project.regions) + 2}"
            name, ok = QInputDialog.getText(self, "Fluidbereich", "Name des Bereichs:", text=default)
            if not ok or not name.strip():
                return None
        try:
            model = inspect_step(Path(path))
            region = self.project.import_region_step(name.strip(), Path(path))
        except (StepImportError, pm.ProjectError) as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
            return None
        from dataclasses import replace

        from cfd_studio.physics.thermal import ThermalSettings

        region.face_roles = suggest_roles(model)
        region.flow = replace(FlowSettings(), inlet_value=0.5,
                              thermal=ThermalSettings(inlet_temperature=20.0, wall_mode="adiabatic"))
        if self.flow is not None and self.flow.thermal is None:   # Wärmetauscher braucht Temperaturen
            self.physics_panel.thermal_on.setChecked(True)
            self.physics_panel.wall_mode.setCurrentIndex(self.physics_panel.wall_mode.findData("adiabatic"))
        self._load_region_models()
        self.regions_panel.list.setCurrentRow(len(self.project.regions))
        self._set_modified(True)
        self._revalidate()
        return region

    def remove_region(self, name: str) -> None:
        self.project.regions = [r for r in self.project.regions if r.name != name]
        self.regions_panel.current = None
        self._load_region_models()
        self._set_modified(True)
        self._revalidate()

    def _on_regions_changed(self) -> None:
        self._set_modified(True)
        self._revalidate()
        if self.surface is not None:
            self._show_geometry(self.view3d.highlight)

    def _region_issues(self) -> list[Issue]:
        issues = []
        if not self.project.regions:
            return issues
        if self.flow is not None and self.flow.thermal is None:
            issues.append(Issue(Severity.ERROR, "regions_thermal",
                                "Mehrere Fluidbereiche (Wärmetauscher): bitte unter „Randbedingungen“ "
                                "die Wärmeübertragung einschalten und die Einlasstemperatur des Hauptbereichs setzen."))
        for reg in self.project.regions:
            model = self.region_models.get(reg.name)
            if model is None:
                issues.append(Issue(Severity.ERROR, "region_step", f"Fluidbereich „{reg.name}“: STEP-Datei fehlt."))
                continue
            for msg in check_roles(model, reg.face_roles):
                issues.append(Issue(Severity.ERROR, "region_roles", f"Fluidbereich „{reg.name}“: {msg}"))
        issues.append(Issue(Severity.INFO, "regions",
                            f"Wärmetauscher: {len(self.project.regions) + 1} Fluidbereiche, Trennwand "
                            f"{self.project.wall_material} (λ = {self.project.wall_conductivity:g} W/(m·K)). "
                            "Jeder Bereich wird getrennt vernetzt und gerechnet, die Energie gekoppelt."))
        return issues

    def _region_cases(self) -> list:
        """Hauptbereich und weitere Bereiche als RegionCase für den Wärmetauscher-Lauf."""
        cases = [wf.RegionCase(pm.MAIN_REGION, self.geometry, self.flow, self.project.mesh_dir())]
        for reg in self.project.regions:
            geom = StepGeometry.from_model(self.region_models[reg.name], reg.face_roles)
            cases.append(wf.RegionCase(reg.name, geom, reg.flow,
                                       self.project.directory / "mesh_regions" / wf.region_dir_name(reg.name)))
        return cases

    # ------------------------------------------------------- Ergebnis-Objekte
    def _ensure_features(self) -> list:
        if not self.project.result_features:
            self.project.result_features = default_features()
            self.tree.set_features(self.project.result_features)
        return self.project.result_features

    def _show_results_view(self) -> None:
        """Ergebnis-Objekte des angezeigten Laufs in der Grafik zeigen."""
        if self.view3d.data is not None:
            self.view3d._set_mode("result")
            self.view3d.set_features(self._ensure_features())
            self.center.setCurrentWidget(self.view3d)

    def _refresh_feature_fields(self) -> None:
        data = self.view3d.data
        if data is None:
            return
        from cfd_studio.postprocessing.features import common_bounds, field_ranges
        from cfd_studio.postprocessing.visualization import FIELDS

        shown = [data] + list(self.view3d.extra_data)      # wie in der Grafik: alle Bereiche zusammen
        keys = list(data.fields)
        if data.wall is not None and "wallHeatFlux" in data.wall.point_data and "wallHeatFlux" not in keys:
            keys.append("wallHeatFlux")
        fields = [(k, f"{FIELDS[k].label} [{FIELDS[k].unit}]") for k in keys if k in FIELDS]
        probe = [ResultFeature("cut", "_", params={"field": k}) for k in keys
                 if k != "vorticity" or k in data.internal.point_data]     # teuer: erst, wenn gezeigt
        self.feature_editor.set_fields(fields, field_ranges(shown, probe), common_bounds(shown))

    def parameter_context(self):
        """Bereiche des gezeigten Laufs und Modellflächen für Punkt-, Flächen- und Volumenparameter."""
        from cfd_studio.postprocessing.parameters import Area, Context, Region

        if self.view3d.data is None:
            return None
        names = self._loaded_regions or ["Fluid"]
        text = {"inlet": "Einlass", "outlet": "Auslass"}
        areas = [Area(f"F{tag}", f"F{tag} {text.get(role, 'Wand')}", 0, (tag,), opening=role in text)
                 for tag, role in sorted(self.geometry_panel.roles().items())]
        return Context([Region(n, d) for n, d in zip(names, [self.view3d.data] + list(self.view3d.extra_data))],
                       areas, self.surface)

    def _parameter_rows(self) -> list[list[str]]:
        """Ergebnisparameter des gezeigten Laufs für den Bericht."""
        from cfd_studio.postprocessing.parameters import report_rows

        return report_rows(self.project.result_features, self.parameter_context())

    def _take_point(self, point) -> None:
        """Doppelklick im Ergebnis: Stelle oder Fläche für das offene Objekt."""
        if self._feature_open():
            self.feature_editor.take_point(point)

    def _feature_open(self) -> bool:
        return self.sidebar.is_open() and self.pages.currentIndex() == PAGE_INDEX["feature"]

    def _report_from_tree(self) -> None:
        if self.act_report.isEnabled():
            self.create_report()
        else:
            self.stage_label.setText("Bericht: zuerst einen Lauf unter „Läufe“ anklicken.")

    def _edit_feature(self, index: int) -> None:
        features = self._ensure_features()
        if not 0 <= index < len(features):
            return
        self._refresh_feature_fields()
        self.feature_editor.set_feature(features[index])
        self.pages.setCurrentIndex(PAGE_INDEX["feature"])
        self._show_results_view()

    def _toggle_feature(self, index: int, visible: bool) -> None:
        features = self.project.result_features
        if 0 <= index < len(features):
            features[index].visible = visible
            if self.feature_editor.feature is features[index]:
                self.feature_editor.set_feature(features[index])
            self._set_modified(True)
            self._show_results_view()

    def _on_field_chosen(self, key: str, old: str = "") -> None:
        """Größe an der Farbskala gewählt: gilt für alle sichtbaren Darstellungen mit der bisherigen Größe."""
        change_shown_field(self.project.result_features, old or self.view3d.current_field(), key)
        if self.feature_editor.feature in self.project.result_features:
            self.feature_editor.set_feature(self.feature_editor.feature)
        self._set_modified(True)
        self._show_results_view()

    def _on_feature_changed(self) -> None:
        self.tree.set_features(self.project.result_features)
        f = self.feature_editor.feature
        if f in self.project.result_features:
            self.tree.blockSignals(True)
            self.tree.select_feature(self.project.result_features.index(f))
            self.tree.blockSignals(False)
        self._set_modified(True)
        self._show_results_view()
        if self.feature_editor.lacks_range():
            self._refresh_feature_fields()

    def _on_tree_action(self, name: str) -> None:
        """Ergebnisknoten Netz, Partikelstudie und Export (Einzelfluid)."""
        from cfd_studio.ui import result_export

        if self.project.path is None:
            self.stage_label.setText("Zuerst ein Projekt anlegen oder öffnen")
            return
        if name == "mesh":
            if not (self.project.mesh_dir().exists() and self.view3d.show_mesh(self.project.mesh_dir())):
                self.stage_label.setText("Noch kein Netz vorhanden – zuerst rechnen")
        elif name == "particles":
            if self.view3d.data is None:
                self.stage_label.setText("Zuerst einen Lauf unter „Ergebnisse“ anzeigen")
                return
            from cfd_studio.ui.particle_study_dialog import ParticleStudyDialog

            ParticleStudyDialog([self.view3d.data] + list(self.view3d.extra_data), self.parameter_context(),
                                self.project.result_features, [], self).exec()
        elif name == "excel":
            sheets = []
            if self.results.values.rowCount():
                sheets = [result_export.table_sheet("Kennwerte", self.results.values),
                          result_export.table_sheet("Prüfungen", self.results.checks),
                          *result_export.parameter_sheet(self.project.result_features, self.parameter_context())]
            result_export.save_excel(self, sheets, self.project.runs_dir() / "ergebnisse.xlsx")
        elif name == "image":
            self.view3d.save_image()

    def _connect_cut_tools(self) -> None:
        self.feature_editor.face_requested.connect(lambda: self.view3d.cuts.request_face(self.feature_editor.feature))
        self.view3d.cuts.moved.connect(self._on_cut_moved)
        self.feature_editor.export_requested.connect(lambda: self.view3d.export_paths(self.feature_editor.feature))
        self.feature_editor.play_requested.connect(
            lambda on: self.feature_editor.set_playing(self.view3d.play_flow(on)))
        self.feature_editor.animation_requested.connect(lambda: self.view3d.save_flow_animation())
        self.view3d.flow_stopped.connect(lambda: self.feature_editor.set_playing(False))
        self.feature_editor.face_cancelled.connect(self.view3d.cuts.cancel)

    def _on_cut_moved(self, feature) -> None:
        if feature in self.project.result_features:
            if self.feature_editor.feature is feature:
                self.feature_editor.set_feature(feature)
            self.tree.set_features(self.project.result_features)
            self._set_modified(True)

    def insert_feature(self, kind: str) -> ResultFeature:
        """Neues Ergebnis-Objekt einfügen (wie „Einfügen …“ in SolidWorks Flow)."""
        if self._assembly_mode() and self.cht is not None:
            return self.cht.insert_feature(kind)
        feat = new_feature(kind, self.project.result_features)
        self.project.result_features.append(feat)
        self.tree.set_features(self.project.result_features)
        index = len(self.project.result_features) - 1
        self.tree.select_feature(index)
        self._edit_feature(index)
        self.open_page(feat.name, icon(kind), lambda: self._remove_feature(feat))   # ✗: nicht einfügen
        self._set_modified(True)
        if self.view3d.data is None:
            self.stage_label.setText(f"{feat.name} eingefügt – wird angezeigt, sobald ein Lauf geladen ist "
                                     "(Ergebnisse → Läufe).")
        return feat

    def _remove_feature(self, feat: ResultFeature) -> None:
        if feat in self.project.result_features:
            self.delete_feature(self.project.result_features.index(feat))

    def duplicate_feature(self, index: int) -> None:
        import copy

        src = self.project.result_features[index]
        feat = copy.deepcopy(src)
        feat.name = new_feature(src.kind, self.project.result_features).name
        self.project.result_features.append(feat)
        self.tree.set_features(self.project.result_features)
        self._edit_feature(len(self.project.result_features) - 1)
        self.open_page(feat.name, icon(feat.kind), lambda: self._remove_feature(feat))
        self._set_modified(True)

    def delete_feature(self, index: int) -> None:
        features = self.project.result_features
        if not 0 <= index < len(features):
            return
        removed = features.pop(index)
        self.sidebar.show_tree()
        if self.feature_editor.feature is removed:
            self.feature_editor.feature = None
            self.pages.setCurrentIndex(PAGE_INDEX["group"])
            self.group_panel.set_kind(removed.kind)
        self.tree.set_features(features)
        self._set_modified(True)
        self._show_results_view()

    def _show_3d(self, run_name: str) -> None:
        case_dir = self.project.runs_dir() / run_name
        try:
            meta = json.loads((case_dir / "cfdstudio_setup.json").read_text(encoding="utf-8"))
            density = float(meta["setup"]["fluid"]["density"])
        except (OSError, ValueError, KeyError):
            density = self.flow.fluid.density if self.flow else 1000.0
        self.view3d.features = self._ensure_features()
        self._loaded_regions = []
        self.view3d.load(case_dir, density)
        self.results.set_case(case_dir, density)
        self._refresh_feature_fields()

    def _on_run_selected(self, name: str) -> None:
        if self._busy() and name == self.current_run:
            self._show_monitor()
            return
        hx = wf.read_exchanger(self.project.runs_dir() / name)
        if hx is not None:
            self._show_exchanger(name, hx)
            self.center.setCurrentWidget(self.results)
            return
        curve = wf.read_curve(self.project.runs_dir() / name)
        if curve is not None:
            self.results.show_curve(curve, name)
            self._set_shown_run(name)
            self.center.setCurrentWidget(self.results)
            return
        study = wf.read_study(self.project.runs_dir() / name)
        if study is not None:
            self.results.show_study(study, name)
            self._set_shown_run(name)
            self.center.setCurrentWidget(self.results)
            return
        try:
            report: ValidationReport = load_report(self.project.runs_dir() / name)
        except (OSError, ValueError, KeyError, TypeError):
            self.results.summary.setText(f"{name}: kein Ergebnisbericht vorhanden.")
            self.results.values.setRowCount(0)
            self.results.checks.setRowCount(0)
        else:
            self.results.show_report(report, name)
            self._set_shown_run(name if report.results is not None else None)
            self._show_3d(name)
            self._show_issues()
            self._show_run_issues(report, name)
            self._present_result(report, name)
            return
        self.center.setCurrentWidget(self.results)

    def _present_result(self, report: ValidationReport, name: str) -> None:
        """Wie SolidWorks Flow: Ergebnis in der Grafik, Kernwerte in der Titelzeile.
        Ohne darstellbares 3D-Ergebnis die Kennwerte-Seite."""
        if report.results is not None and self.view3d.data is not None:
            cards = ResultsPanel._cards(report)[:3]
            self.view3d.set_caption(" · ".join([name] + [f"{label} {value}" for label, value in cards]))
            self.center.setCurrentWidget(self.view3d)
        else:
            self.center.setCurrentWidget(self.results)

    def _set_shown_run(self, name: str | None) -> None:
        self.shown_run = name
        self.act_report.setEnabled(name is not None)
        self.act_report_as.setEnabled(name is not None)
        self.results.report_btn.setEnabled(name is not None)

    def _output_target(self) -> tuple | None:
        """(Projektordner, angezeigter Lauf) für die automatische Ablage von Berichten und Bildern."""
        cht = self.cht if self._assembly_mode() else None
        project = cht.project if cht is not None else self.project
        if project is None or project.path is None:
            return None
        return project.directory, (cht.current_run if cht is not None else self.shown_run) or ""

    def create_report(self, path: Path | None = None, open_after: bool = True, ask: bool = False) -> Path | None:
        """PDF-Bericht des angezeigten Laufs erstellen; ohne ``path`` im Projektordner „Berichte“,
        mit ``ask`` an einem selbst gewählten Ort."""
        if self._assembly_mode() and self.cht is not None:
            return self._create_cht_report(path, open_after, ask)
        if not self.shown_run or self.project.path is None:
            return None
        from cfd_studio.postprocessing.report import build_report, build_series_report

        case_dir = self.project.runs_dir() / self.shown_run
        series = (case_dir / wf.CURVE_FILE).exists() or (case_dir / wf.STUDY_FILE).exists()
        if path is None and not ask:
            path = outputs.auto_path(outputs.REPORTS, f"Bericht_{pm.safe_name(self.project.name)}", ".pdf")
        if path is None:
            default = self.project.directory / f"Bericht_{pm.safe_name(self.project.name)}_{self.shown_run}.pdf"
            fname, _ = QFileDialog.getSaveFileName(self, "Bericht speichern", str(default),
                                                   "PDF (*.pdf);;Word (*.docx)")
            if not fname:
                return None
            path = Path(fname)
            if path.suffix.lower() not in (".pdf", ".docx"):
                path = path.with_suffix(".pdf")
        self.stage_label.setText("Bericht wird erstellt …")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if series:
                out = build_series_report(case_dir, Path(path), self.project.name)
            else:
                out = build_report(case_dir, Path(path), self.project.name, parameters=self._parameter_rows())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, APP_NAME, f"Bericht konnte nicht erstellt werden:\n{exc}")
            return None
        finally:
            QApplication.restoreOverrideCursor()
        self.stage_label.setText(f"Bericht gespeichert: {out}")
        if open_after:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(out)))
        return out

    def start_batch(self, paths: list | None = None, reports: bool = True):
        """Mehrere Projekte nacheinander rechnen (Dialog ohne ``paths``)."""
        from cfd_studio.ui.batch_dialog import BatchDialog, BatchRunner

        if self._busy():
            QMessageBox.information(self, APP_NAME, "Es läuft bereits eine Berechnung.")
            return None
        if paths is None:
            dlg = BatchDialog(self, self.project.path)
            if not dlg.exec() or not dlg.paths():
                return None
            paths, reports = dlg.paths(), dlg.report.isChecked()
        runner = BatchRunner(self, [Path(p) for p in paths], reports)
        runner.progress.connect(lambda t: (self.stage_label.setText(f"Stapel: {t}"),
                                           self.log.appendPlainText(f"Stapelverarbeitung: {t}")))

        def done(results):
            self.batch = None
            text = "\n".join(f"• {n}: {r}" for n, r in results) or "keine Rechnungen"
            self.stage_label.setText("Stapelverarbeitung fertig")
            if not getattr(self, "_batch_quiet", False):
                QMessageBox.information(self, APP_NAME, f"Stapelverarbeitung fertig:\n\n{text}")

        runner.finished.connect(done)
        self.batch = runner
        runner.start()
        return runner

    def snapshot_for_report(self, caption: str | None = None) -> Path | None:
        """Aktuelle 3D-Darstellung für den Bericht des angezeigten Laufs festhalten."""
        from cfd_studio.ui.report_snapshot import take_snapshot

        if not self.shown_run or self.project.path is None:
            QMessageBox.information(self, APP_NAME, "Zuerst einen Lauf im Projektbaum anklicken – das Bild gehört "
                                                    "zum Bericht dieses Laufs.")
            return None
        out = take_snapshot(self, self.view3d, self.project.runs_dir() / self.shown_run, self.shown_run, caption)
        if out is not None:
            self.stage_label.setText(f"Bild für den Bericht festgehalten: {out.name} ({self.shown_run})")
        return out

    def manage_report_images(self) -> None:
        from cfd_studio.ui.report_snapshot import ReportImagesDialog

        if not self.shown_run or self.project.path is None:
            QMessageBox.information(self, APP_NAME, "Zuerst einen Lauf im Projektbaum anklicken.")
            return
        ReportImagesDialog(self.project.runs_dir() / self.shown_run, self).exec()

    def edit_report_template(self) -> None:
        from cfd_studio.ui.report_template_dialog import ReportTemplateDialog

        ReportTemplateDialog(self).exec()

    def _create_cht_report(self, path: Path | None, open_after: bool, ask: bool = False) -> Path | None:
        run = self.cht.current_run
        if not run:
            return None
        if path is None and not ask:
            path = outputs.auto_path(outputs.REPORTS, f"Bericht_{pm.safe_name(self.project.name)}", ".pdf")
        if path is None:
            default = self.project.directory / f"Bericht_{pm.safe_name(self.project.name)}_{run}.pdf"
            fname, _ = QFileDialog.getSaveFileName(self, "Bericht speichern", str(default),
                                                   "PDF (*.pdf);;Word (*.docx)")
            if not fname:
                return None
            path = Path(fname)
            if path.suffix.lower() not in (".pdf", ".docx"):
                path = path.with_suffix(".pdf")
        self.stage_label.setText("Bericht wird erstellt …")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            out = self.cht.create_report(Path(path))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, APP_NAME, f"Bericht konnte nicht erstellt werden:\n{exc}")
            return None
        finally:
            QApplication.restoreOverrideCursor()
        self.stage_label.setText(f"Bericht gespeichert: {out}")
        if open_after:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(out)))
        return out

    # ------------------------------------------------------------- Sonstiges
    def edit_material_db(self) -> bool:
        """Eigene Werkstoffe und Fluide bearbeiten; Auswahllisten danach aktualisieren."""
        from cfd_studio.ui.material_db_dialog import MaterialDbDialog

        dlg = MaterialDbDialog(self, path=self.material_db_file)
        if not dlg.exec():
            return False
        if self.cht is not None and self.cht.geo is not None:
            self.cht._fill_tables(self.cht.current_setup())
            self.cht._refresh_tree()
        if hasattr(self.physics_panel, "refresh_database"):
            self.physics_panel.refresh_database()
        self.stage_label.setText(f"Datenbank gespeichert: {self.material_db_file}")
        return True

    def apply_units(self) -> None:
        """Einheitensystem übernehmen und angezeigte Ergebnisse neu darstellen."""
        from cfd_studio.core import units

        cht_setup = None
        if self.cht is not None and self.cht.geo is not None and self.cht.fluid_table.columnCount():
            cht_setup = self.cht.current_setup()          # mit den alten Einheiten lesen
        units.set_current(units.UnitSystem.from_dict(self.settings.units))
        if cht_setup is not None:                         # Eingaben in den neuen Einheiten zeigen
            self.cht._fill_tables(cht_setup)
            self.cht._refresh_tree()
        if self.cht is not None and self.cht.current_run:
            self.cht._profiles.clear()
            self.cht.show_run(self.cht.current_run)
        elif getattr(self, "shown_run", None):
            try:
                self._on_run_selected(self.shown_run)
            except Exception:  # noqa: BLE001 – Anzeige wird beim nächsten Öffnen aktualisiert
                pass

    def edit_settings(self, units: bool = False) -> None:
        dlg = SettingsDialog(self.settings, self)
        if units:
            dlg.unit_preset.setFocus()
        if dlg.exec():
            old_view3d = self.settings.view3d
            dlg.apply_to(self.settings)
            self.apply_units()
            self.apply_mouse(self.settings.mouse, self._mouse_options())
            if self.settings.view3d != old_view3d:
                QMessageBox.information(self, APP_NAME, "Die geänderte 3D-Darstellung gilt nach einem Neustart.")
            self._save_settings()
            self._hardware = None
            self._revalidate()

    def run_selftest(self) -> None:
        """Extras → Selbsttest: Beispiel-Wärmetauscher klein durchrechnen."""
        if self._busy():
            return
        panel = self._cht_panel()
        self.modes.setCurrentWidget(panel)
        panel.start_selftest()

    def system_check(self) -> None:
        from cfd_studio.ui.system_check_dialog import SystemCheckDialog

        SystemCheckDialog(self.settings, self).exec()
        self._hardware = None

    def show_chat_bridge(self):
        """Beschreibung der Baugruppe für einen Chat ohne Dateizugriff und Antwort des Chats übernehmen."""
        cht = self.cht
        if not self._assembly_mode() or cht is None or cht.project is None or cht.geo is None:
            QMessageBox.information(self, APP_NAME, "Bitte zuerst eine Baugruppe importieren und zerlegen "
                                    "(Datei → STEP importieren). Die Brücke beschreibt die zerlegte Baugruppe.")
            return None
        from cfd_studio.core.copilot_bridge import apply_reply, describe
        from cfd_studio.ui.chat_bridge_dialog import ChatBridgeDialog

        cht.save()

        def apply(text: str) -> str:
            cht.save()
            apply_reply(cht.project, cht.geo, text)
            cht._load_into_ui()
            return "Übernommen – die Tabellen im Analysebaum zeigen jetzt das Setup aus der Antwort."

        dlg = ChatBridgeDialog(self, describe(cht.project, cht.geo), apply)
        dlg.exec()
        return dlg

    def show_assistant(self):
        """KI-Assistent als Seitenleiste rechts: Chat, der die Simulationsschritte selbst aufruft."""
        if self.ai_panel is None:
            from cfd_studio.ui.assistant_panel import AssistantPanel

            self.ai_panel = AssistantPanel(
                self.settings, save_settings=self._save_settings,
                busy_check=lambda: ("Die Oberfläche rechnet gerade – bitte warten, bis sie fertig ist."
                                    if self._gui_busy() else None),
                open_project=lambda path: self.open_project(Path(path)),
                current_step=self._current_step,
                show_project=self.show_assistant_project,
                gui_conflict=self._assistant_conflict,
                run_step=self.assistant_step, stop_step=self._stop_assistant_step,
                step_busy=lambda: self.cht is not None and self.cht.busy())
            self.ai_dock = QDockWidget("KI-Assistent", self)
            self.ai_dock.setObjectName("aiDock")
            self.ai_dock.setWidget(self.ai_panel)
            self.ai_dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable
                                     | QDockWidget.DockWidgetClosable)
            self.ai_panel.setMinimumWidth(380)
            self.addDockWidget(Qt.RightDockWidgetArea, self.ai_dock)
            self.ai_panel.progress.connect(self._on_assistant_progress)
            for sig in (self.ai_panel.state, self.ai_panel.failed):   # Knöpfe nach dem Schritt freigeben
                sig.connect(lambda *_: self._refresh_after_assistant())
        self.ai_panel.sync_step()
        self.ai_dock.show()
        self.ai_dock.raise_()
        self.ai_panel.input.setFocus()
        return self.ai_panel

    def _current_step(self) -> Path | None:
        """STEP-Datei des geladenen Projekts – bei Baugruppen die des Wärmetauscher-Projekts."""
        path = None
        if self.project is not None and self._assembly_mode():
            if self.cht is not None and self.cht.project is not None:
                path = self.cht.project.step_path()
        elif self.project is not None:
            path = self.project.step_path()
        return path if path is not None and path.is_file() else None

    def _shows_folder(self, folder: Path) -> bool:
        path = self.project.path if self.project is not None else None
        return path is not None and Path(path).parent.resolve() == Path(folder).resolve()

    def _assistant_conflict(self, folder: Path) -> str | None:
        """Assistent will in ``folder`` schreiben: nicht, solange die Oberfläche dort Ungespeichertes hat.
        Der Assistent fragt aus seinem eigenen Thread, die Felder darf aber nur die Oberfläche lesen."""
        unsaved = self._ask_gui(self._unsaved_before_assistant, self.modified)
        if unsaved and self._shows_folder(folder):
            return ("In der Oberfläche gibt es ungespeicherte Änderungen an diesem Projekt – bitte dort erst "
                    "speichern (Strg+S) oder verwerfen, sonst überschreiben sich beide.")
        return None

    def _ask_gui(self, func, default, timeout: float = 5.0):
        """``func()`` im Thread der Oberfläche ausführen; antwortet sie nicht rechtzeitig, gilt ``default``."""
        if threading.current_thread() is threading.main_thread():
            return func()
        result, ready = [], threading.Event()

        def run():
            try:
                result.append(func())
            finally:
                ready.set()
        QTimer.singleShot(0, self, run)
        ready.wait(timeout)
        return result[0] if result else default

    def _unsaved_before_assistant(self) -> bool:
        """Ungespeichertes vor einem Schritt des Assistenten; sonst den Stand der Felder merken. Er schreibt danach
        in die Projektdatei – dass die Felder dann von ihr abweichen, ist keine Eingabe des Nutzers."""
        unsaved = self._has_unsaved()
        fields = self._assembly_mode() and self.cht is not None and self.cht.geo is not None
        self._assistant_base = self.cht._input_state() if fields and not unsaved else None
        return unsaved

    def _edited_since_assistant(self) -> bool:
        base = getattr(self, "_assistant_base", None)
        if self.modified or not self._has_unsaved():
            return self.modified
        return base is None or self.cht._input_state() != base

    def show_assistant_project(self, path: Path, tool: str | None = None) -> str | None:
        """Projekt des KI-Assistenten nach seinem Schritt ohne Rückfrage (neu) laden.
        Rückgabe: None = geladen, sonst Hinweis, warum nicht."""
        if self._gui_busy():
            return ("Die Oberfläche rechnet gerade und wurde nicht neu geladen – danach über "
                    "„Projekt in Oberfläche öffnen“ anzeigen.")
        if self._edited_since_assistant():
            return ("Die Oberfläche hat ungespeicherte Änderungen und wurde deshalb nicht neu geladen – "
                    "speichern oder verwerfen, dann „Projekt in Oberfläche öffnen“.")
        try:
            project = self._open_legacy_cht(Path(path))
        except (pm.ProjectError, OSError, ValueError, KeyError) as exc:
            return f"Projekt konnte in der Oberfläche nicht geladen werden: {exc}"
        self._remember(project.path)
        self._load_project_into_ui(project)
        self._restore_mouse()
        if tool in ("rechnen", "ergebnis", "zusammenfassung") and self._assembly_mode() and self.cht is not None \
                and self.cht.project is not None and self.cht.project.runs_of():
            self.cht.show_run(self.cht.project.runs_of()[-1])     # Kennwerte und Zielgrößen wie nach dem Knopf
        return None

    def _mouse_options(self):
        from cfd_studio.ui.mouse_style import MouseOptions

        return MouseOptions.from_dict(getattr(self.settings, "mouse_opts", {}))

    def apply_mouse(self, style: str, options) -> None:
        """Maussteuerung in allen 3D-Ansichten setzen."""
        self.view3d.set_mouse(style, options)
        if self.cht is not None:
            self.cht.view3d.set_mouse(style, options)

    def show_mouse_dialog(self):
        """Fenster zum Ausprobieren der Maussteuerung (bleibt offen, Änderungen gelten sofort)."""
        from cfd_studio.ui.mouse_dialog import MouseDialog

        dlg = getattr(self, "_mouse_dlg", None)
        if dlg is None:
            dlg = self._mouse_dlg = MouseDialog(self.settings, self.apply_mouse, self._save_settings, self)
        dlg.show()
        dlg.raise_()
        return dlg

    def _stop_assistant_step(self) -> None:
        if self.cht is not None:
            self.cht.cancel()

    def assistant_step(self, tool: str, args: dict, folder, done) -> str | None:
        """Vom KI-Assistenten angefordert (GUI-Thread): Netz, Rechnung oder Festigkeit genau wie der Knopf starten
        (``start_mesh`` = F6, ``start_run`` = F5, Festigkeit) – mit Fortschrittsleiste, Protokoll und Ansicht.
        ``done(ok, text)`` wird am Ende aufgerufen. Rückgabe: Fehlertext, wenn der Start nicht möglich war."""
        raw_done = done
        done = lambda ok, text: QTimer.singleShot(0, lambda: raw_done(ok, text))  # noqa: E731 – erst nach der Anzeige
        files = sorted(Path(folder).glob("*.cfdcht"))
        if not files:
            return "Das Projekt des Assistenten wurde nicht gefunden."
        if not self._shows_folder(folder) or self.cht is None or self.cht.project is None:
            msg = self.show_assistant_project(files[0])
            if msg:
                return msg
        if self._gui_busy():
            return "Die Oberfläche rechnet gerade – bitte warten, bis sie fertig ist."
        cht = self._cht_panel()
        if cht.geo is None:
            return "Die Baugruppe ist in der Oberfläche nicht zerlegt – zuerst „neu“ (Baugruppe zerlegen)."
        if tool == "bericht":                      # PDF wie „Bericht erstellen“, Bilder aus der 3D-Ansicht
            runs = list(cht.project.runs_of())
            if not runs:
                return "Es gibt noch keinen Lauf – zuerst rechnen aufrufen."
            try:
                if cht.current_run != runs[-1]:
                    cht.show_run(runs[-1])
                pdf = outputs.new_path(Path(folder), outputs.REPORTS, f"Bericht_{runs[-1]}", ".pdf")
                cht.create_report(pdf, str(args.get("kommentar") or "") or None)
            except Exception as exc:  # noqa: BLE001 – dem Modell die Ursache nennen
                return f"Der Bericht konnte nicht erstellt werden: {exc}"
            raw_done(True, f"BERICHT: {pdf}")
            return None
        if tool == "darstellung":                  # sofort fertig (Sekunden), kein Rechenjob
            try:
                text = cht.assistant_view(args.get("ansicht"), args.get("groesse"), args.get("lage_prozent"),
                                          bool(args.get("bild")), args.get("lauf") or None)
            except ValueError as exc:
                return str(exc)
            raw_done(True, text)
            return None
        want = {"netz": "mesh", "rechnen": "run", "festigkeit": "fem"}[tool]

        def listener(kind: str, ok: bool, text: str) -> None:
            if ok and kind != want:             # z. B. Netz vor der Rechnung: weiter warten
                return
            cht.job_listener = None
            done(ok, text if not ok else {"mesh": "Netz erzeugt.", "run": "Berechnung fertig.",
                                          "fem": ""}[want])

        cht.job_listener = listener
        if tool == "netz":
            self.start_mesh()
        elif tool == "rechnen":
            if args.get("openfoam"):
                cht.solver.setCurrentIndex(max(0, cht.solver.findData("openfoam")))
            if args.get("iterationen"):
                cht.iterations.setValue(int(args["iterationen"]))
            cht.save()              # eigene Vorgaben des Assistenten sind nichts Ungespeichertes des Nutzers
            self.start_run()
        else:
            preset = {"element_mm": args.get("element_mm") or 6.0}
            if args.get("ausschnitt"):
                a = [str(x) for x in args["ausschnitt"]]
                preset["clip"] = ["xyz".index(a[0]), float(a[1]), float(a[2])]
            if not cht.start_fem(preset=preset):
                cht.job_listener = None
                return "Die Festigkeitsrechnung ließ sich nicht starten (Meldung im Programmfenster)."
            # Ende: Ergebnistabelle aus dem Ergebnis der Rechnung
            inner = cht.job_listener

            def fem_listener(kind, ok, text):
                if ok and kind == "fem":
                    cht.job_listener = None

                    def finish():                        # erst nach dem Speichern der Bilder und der Anzeige
                        from cfd_studio.core.sim_cli import fem_table

                        try:
                            raw_done(True, fem_table(cht.last_result or {}, getattr(cht, "_fem_work_pending", None)
                                                     or Path(".")))
                        except Exception as exc:  # noqa: BLE001 – Rechnung ist fertig, nur die Tabelle fehlt
                            raw_done(True, f"Festigkeitsrechnung fertig ({exc}).")
                    QTimer.singleShot(0, finish)
                else:
                    inner(kind, ok, text)

            cht.job_listener = fem_listener
        if not cht.busy():
            cht.job_listener = None
            return ("Der Schritt wurde in der Oberfläche nicht gestartet – wahrscheinlich war eine Nachfrage "
                    "(z. B. Arbeitsspeicher) abgelehnt oder eine Meldung ist aufgetaucht.")
        return None

    def _restore_mouse(self) -> None:
        """SolidWorks-Maussteuerung nach dem Neuladen wieder setzen (die Grafik wird dabei neu aufgebaut)."""
        for panel in (self.view3d, getattr(self.cht, "view3d", None) if self.cht is not None else None):
            if panel is not None:
                panel.ensure_mouse()
        QTimer.singleShot(0, lambda: [p.ensure_mouse() for p in (self.view3d,) + (
            (self.cht.view3d,) if self.cht is not None else ())])

    def _on_assistant_progress(self, frac: float, text: str) -> None:
        """Fortschrittsleiste unten: Stufe und Restzeit der Rechenschritte des Assistenten."""
        self._on_cht_progress(frac, text)
        if frac >= 0 and text:
            self.stage_label.setText(text.replace(" – ", " … ", 1))
        elif frac <= -2:
            self.stage_label.setText("Bereit")

    def _refresh_after_assistant(self):
        self._restore_mouse()
        if self.cht is not None:
            self.cht._update_actions()
        self._update_actions()

    def ai_help(self, show: bool = True):
        """Frage für eine KI (ChatGPT, Claude …) mit Systemdaten und Protokoll vorbereiten."""
        from cfd_studio.ui.ai_help_dialog import AiHelpDialog

        dlg = AiHelpDialog(self.settings, self.log.toPlainText(), self)
        if show:
            dlg.exec()
        return dlg

    def check_updates(self, ask: bool = True) -> str:
        """Neueste Version suchen und auf Wunsch übernehmen. Liefert die Art ("git", "setup", "error")."""
        from PySide6.QtGui import QGuiApplication

        from cfd_studio.core import updater

        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            info = updater.check()
        finally:
            QGuiApplication.restoreOverrideCursor()
        if not ask:
            return info.kind
        if info.kind == "setup":
            if QMessageBox.question(self, APP_NAME, f"Installiert: {info.current}\n\n{info.message}\n\n"
                                    "Seite mit der neuesten Setup.exe öffnen (GitHub, unter „Assets“)?") == QMessageBox.Yes:
                QDesktopServices.openUrl(QUrl(updater.SETUP_PAGE))
        elif info.kind == "error":
            QMessageBox.warning(self, APP_NAME, info.message)
        elif not info.available:
            QMessageBox.information(self, APP_NAME, f"{info.message}\nStand: {info.current}")
        else:
            text = "\n".join("• " + c for c in info.changes[:15]) + ("\n…" if len(info.changes) > 15 else "")
            if QMessageBox.question(self, APP_NAME, f"Installiert: {info.current}\n\nNeu:\n{text}\n\n"
                                    "Jetzt aktualisieren? Projekte bleiben erhalten; danach CFD Studio neu "
                                    "starten.") == QMessageBox.Yes:
                QGuiApplication.setOverrideCursor(Qt.WaitCursor)
                try:
                    stand = updater.apply()
                except (RuntimeError, OSError) as exc:
                    QGuiApplication.restoreOverrideCursor()
                    QMessageBox.warning(self, APP_NAME, f"Aktualisieren fehlgeschlagen: {exc}")
                    return info.kind
                QGuiApplication.restoreOverrideCursor()
                QMessageBox.information(self, APP_NAME, f"Aktualisiert auf: {stand}\n\n"
                                        "Bitte CFD Studio jetzt schließen und neu starten.")
        return info.kind

    def about(self) -> None:
        from cfd_studio.core.updater import installed_build

        build = installed_build().replace("\n", "<br>")
        QMessageBox.about(
            self, APP_NAME,
            f"<b>{APP_NAME} {APP_VERSION}</b>" + (f"<br><small>{build}</small>" if build else "")
            + "<br>Strömungssimulation mit OpenFOAM als "
            "Berechnungskern, Vernetzung mit snappyHexMesh, STEP-Import mit Gmsh/OpenCASCADE."
            "<br><br>OpenFOAM® ist eine Marke der OpenCFD Ltd. Diese Software wird nicht von "
            "OpenCFD Ltd. unterstützt oder vertrieben."
            "<br><br>Freie Software unter der GNU GPL, Version 3 oder später, ohne jede Gewährleistung.",
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.ai_panel is not None:
            from cfd_studio.ui.assistant_panel import ask_close

            if not ask_close(self.ai_panel, self):
                event.ignore()
                return
        if self._gui_busy():
            answer = QMessageBox.question(
                self, APP_NAME, "Eine Berechnung läuft. Abbrechen und beenden?",
                QMessageBox.Yes | QMessageBox.No)
            if answer != QMessageBox.Yes:
                event.ignore()
                return
            self.cancel_job("discard")
            if self.thread:
                self.thread.quit()
                self.thread.wait(30_000)
        # Ein nie gezeigtes oder schon geschlossenes Fenster hat niemand bedient: nichts nachzufragen
        if not self._confirm_discard(fields=self.isVisible()):
            event.ignore()
            return
        if self.cht is not None:
            self.cht.shutdown()
        event.accept()
