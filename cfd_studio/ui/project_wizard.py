"""Projekt-Assistent im Aufbau des Wizards von SolidWorks Flow Simulation.

Seiten: Projektkonfiguration, Einheitensystem, Analysetyp, Fluide, Standard-Werkstoff (nur mit
Wärmeleitung in Festkörpern), Wandbedingungen, Anfangsbedingungen, Ergebnis- und Geometrieauflösung.
Der Navigator rechts springt zu jeder Seite; „Fertigstellen“ geht jederzeit, sobald die Pflichtangaben
da sind (Seiten mit ⚠ fehlen noch). Ein- und Auslässe legt man wie in Flow danach im Analysebaum fest.

``values()`` liefert ein einfaches Wörterbuch, das ``MainWindow.run_wizard`` in ein Projekt umsetzt.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QRadioButton, QWidget,
)

from cfd_studio.core import project_setup as ps, units as un
from cfd_studio.core.project_manager import safe_name
from cfd_studio.core.step_file import DIALOG_FILTER as STEP_FILTER, is_step_file, step_stem
from cfd_studio.geometry.cad_import import StepImportError, count_open_ends
from cfd_studio.solver.openfoam_manager import openfoam_path_problem
from cfd_studio.ui import icons
from cfd_studio.ui.setup_pages import (
    AnalysisPage, FluidsPage, InitialPage, ParameterTable, ResolutionPage, SetupDialog, SetupPage, SolidPage, WallPage,
    _combo,
)
from cfd_studio.ui.widgets import info_label

OWN_UNITS = "Eigene Einheiten"
UNIT_ROWS = (("pressure", "Druck", list(un.PRESSURE)), ("temperature", "Temperatur", list(un.TEMPERATURE)),
             ("mass_flow", "Massenstrom", list(un.MASS_FLOW)), ("volume_flow", "Volumenstrom", list(un.VOLUME_FLOW)),
             ("heat", "Wärmestrom", ["auto", *un.HEAT]))


class ConfigPage(SetupPage):
    """Projektkonfiguration: neues Projekt oder neue Simulation am Modell des offenen Projekts."""

    key, title, icon = "config", "Projektkonfiguration", "project"

    def __init__(self, default_dir: Path, current: dict | None = None, parent=None):
        super().__init__(parent)
        self.current = current                     # {"project", "model", "names"} des offenen Projekts oder None
        form = QFormLayout()
        form.setVerticalSpacing(10)
        self.new = QRadioButton("Neues Projekt anlegen")
        self.use = QRadioButton("Modell des offenen Projekts verwenden (neue Simulation)")
        self.new.setChecked(True)
        self.use.setEnabled(current is not None)
        self.use.setToolTip(f"Modell {current['model']} in „{current['project']}“" if current else
                            "Nur mit geöffnetem Baugruppen-Projekt")
        self.group = QButtonGroup(self)
        for b in (self.new, self.use):
            self.group.addButton(b)
        form.addRow("Konfiguration", self.new)
        form.addRow("", self.use)
        self.name = QLineEdit("Projekt1")
        form.addRow("Projektname", self.name)
        self.folder = QLineEdit(str(default_dir))
        self.folder_row = self._with_button(self.folder, self._browse_folder)
        form.addRow("Ordner", self.folder_row)
        self.step = QLineEdit()
        self.step.setPlaceholderText("STEP-Datei des Bauteils, der Baugruppe oder des Fluidvolumens")
        self.step_row = self._with_button(self.step, self._browse_step)
        form.addRow("Modell (STEP)", self.step_row)
        self.body = _combo([("", "bitte wählen …"), ("volume", "das Strömungsvolumen (Fluid)"),
                            ("component", "ein Bauteil – der Innenraum wird durchströmt")])
        self.body.setToolTip("Strömungsvolumen: Der Körper selbst ist das Fluid, ebene Flächen sind die Öffnungen.\n"
                             "Bauteil: Die Wand umschließt das Fluid; mit „Wärmeleitung in Festkörpern“ wird sie "
                             "mitgerechnet.")
        form.addRow("Der Körper ist", self.body)
        self.body_hint = ""
        self.comment = QLineEdit()
        self.comment.setPlaceholderText("optional, erscheint als Tooltip am Projekt")
        form.addRow("Kommentar", self.comment)
        self.lay.addLayout(form)
        self.model_text = info_label("")
        self.lay.addWidget(self.model_text)
        self.lay.addStretch(1)
        self.path_text = info_label("")
        self.lay.addWidget(self.path_text)
        self.form = form
        self.model: dict | None = None
        self._auto_name = self.name.text()
        self.group.buttonToggled.connect(self._mode)
        for e in (self.name, self.folder, self.comment):
            e.textChanged.connect(self._emit)
        self.step.textChanged.connect(self._step_changed)
        self.body.currentIndexChanged.connect(self._emit)
        self._mode()

    @staticmethod
    def _with_button(edit: QLineEdit, slot) -> QWidget:
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(edit, 1)
        b = QPushButton("Durchsuchen …")
        b.clicked.connect(slot)
        lay.addWidget(b)
        return row

    def _browse_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Übergeordneten Ordner wählen", self.folder.text())
        if d:
            self.folder.setText(d)

    def _browse_step(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Modell wählen", "", STEP_FILTER)
        if f:
            self.step.setText(f)

    @property
    def new_simulation(self) -> bool:
        return self.use.isChecked()

    def _mode(self, *_a) -> None:
        sim = self.new_simulation
        self.form.setRowVisible(self.folder_row, not sim)
        self.form.setRowVisible(self.step_row, not sim)
        self.form.setRowVisible(self.comment, not sim)
        self.form.labelForField(self.name).setText("Name der Simulation" if sim else "Projektname")
        if self.name.text() == self._auto_name:
            names = self.current["names"] if self.current else []
            k = 1
            while sim and f"Simulation {k}" in names:
                k += 1
            self._auto_name = f"Simulation {k}" if sim else self._from_model() or "Projekt1"
            self.name.setText(self._auto_name)
        self._describe()
        self._emit()

    def _from_model(self) -> str:
        p = self.step_path()
        return safe_name(step_stem(p)) if p is not None else ""

    def step_path(self) -> Path | None:
        text = self.step.text().strip().strip('"')
        p = Path(text) if text else None
        return p if p is not None and is_step_file(p) else None

    def _step_changed(self, *_a) -> None:
        p = self.step_path()
        self.model = None
        self.body.setCurrentIndex(0)           # neues Modell: Wahl ausdrücklich neu treffen
        if p is not None:
            try:
                self.model = ps.inspect_model(p)
            except (OSError, ValueError):
                self.model = {"kind": "single", "ports": [], "parts": []}
            self.body_hint = self._suggest_body(p) if self.model["kind"] == "single" else ""
            if self.name.text() == self._auto_name:
                self._auto_name = self._from_model()
                self.name.setText(self._auto_name)
        self._describe()
        self._emit()

    @staticmethod
    def _suggest_body(step: Path) -> str:
        """Nur ein Vorschlag als Text – gewählt wird immer von Hand."""
        try:
            n = count_open_ends(step)
        except (OSError, ValueError, StepImportError, RuntimeError):
            return ""
        return (f"Vorschlag: Bauteil ({n} offene Enden)." if n else
                "Vorschlag: Strömungsvolumen (keine offenen Rohrenden gefunden).")

    @property
    def body_kind(self) -> str:
        """„volume“ oder „component“ bei einem einzelnen Körper, sonst leer."""
        single = not self.new_simulation and (self.model or {}).get("kind") == "single"
        return self.body.currentData() if single else ""

    def _describe(self) -> None:
        self.form.setRowVisible(self.body, not self.new_simulation and (self.model or {}).get("kind") == "single")
        if self.new_simulation:
            self.model_text.setText(f"Geometrie und Netz von „{self.current['project']}“ bleiben gemeinsam. Die neue "
                                    "Simulation bekommt eigene Einstellungen, Randbedingungen und Läufe.")
            self.path_text.setText("")
            return
        m = self.model
        self.model_text.setText("" if m is None else {
            "assembly": f"Baugruppe mit {len(m['ports'])} Deckeln oder benannten Öffnungen "
                        f"({len(m['parts'])} Teile): Wärmeleitung in Festkörpern ist voreingestellt.",
            "parts": f"Baugruppe aus {len(m['parts'])} Teilen ohne Deckel. Mit Wärmeleitung in Festkörpern werden "
                     "offene Rohrenden zu Ein- und Auslässen; ohne wird alles zu einem Körper vereinigt.",
            "single": "Ein Körper: Bitte angeben, ob er selbst das Strömungsvolumen oder ein Bauteil ist. "
                      f"{self.body_hint}"}[m["kind"]])
        target = Path(self.folder.text().strip() or ".") / safe_name(self.name.text().strip() or "Projekt")
        self.path_text.setText(f"Projektordner: {target}. Der Pfad darf keine Leerzeichen enthalten (OpenFOAM).")

    def _emit(self, *_a) -> None:
        if not self._loading:
            self._describe()
        super()._emit()

    def problems(self) -> list[str]:
        name = self.name.text().strip()
        if not name:
            return ["Bitte einen Namen eingeben."]
        if self.new_simulation:
            return [f"Eine Simulation „{name}“ gibt es schon."] if name in self.current["names"] else []
        out = []
        parent = Path(self.folder.text().strip())
        problem = openfoam_path_problem(parent / safe_name(name))
        target = parent / safe_name(name)
        if not self.folder.text().strip():
            out.append("Bitte einen Ordner wählen.")
        elif problem:
            out.append(problem.split("\n")[0])
        elif target.is_dir() and any(target.iterdir()):
            out.append(f"Den Ordner „{target.name}“ gibt es schon. Bitte einen anderen Namen wählen.")
        if self.step_path() is None:
            out.append("Bitte ein Modell wählen (STEP-Datei)." if not self.step.text().strip() else
                       "Das ist keine STEP-Datei (*.step, *.stp oder *.txt mit STEP-Inhalt).")
        elif (self.model or {}).get("kind") == "single" and not self.body.currentData():
            out.append("Bitte angeben, ob der Körper das Strömungsvolumen oder ein Bauteil ist.")
        return out


class UnitsPage(SetupPage):
    key, title, icon = "units", "Einheitensystem", "values"

    def __init__(self, units: dict | None = None, parent=None):
        super().__init__(parent)
        u = un.UnitSystem.from_dict(units)
        self.systems = QListWidget()
        self.systems.setMaximumHeight(124)
        for name in [*un.PRESETS, OWN_UNITS]:
            it = QListWidgetItem(name)
            it.setData(Qt.UserRole, name)
            self.systems.addItem(it)
        self.lay.addWidget(self.systems)
        self.table = ParameterTable()
        self.table.setHeaderLabels(["Parameter", "Einheit"])
        self.combos: dict[str, QComboBox] = {}
        for key, label, options in UNIT_ROWS:
            c = _combo([(o, "W, ab 10 kW in kW" if o == "auto" else o) for o in options])
            c.setCurrentIndex(max(0, c.findData(getattr(u, key))))
            c.activated.connect(lambda _i: self._match())
            self.combos[key] = c
            self.table.row(label, c, key)
        self.lay.addWidget(self.table, 1)
        self.note("Gilt für die Anzeige der Ergebnisse (Tabellen, CSV, Bericht) in allen Projekten. Eingegeben und "
                  "gerechnet wird in den Einheiten neben den Feldern.")
        self.systems.currentItemChanged.connect(self._preset)
        self._match()

    def units(self) -> dict:
        return {k: c.currentData() for k, c in self.combos.items()}

    def _match(self) -> None:
        now = un.UnitSystem.from_dict(self.units())
        name = next((n for n, u in un.PRESETS.items() if u == now), OWN_UNITS)
        self.systems.blockSignals(True)
        for i in range(self.systems.count()):
            if self.systems.item(i).data(Qt.UserRole) == name:
                self.systems.setCurrentRow(i)
        self.systems.blockSignals(False)
        self._emit()

    def _preset(self, item, _old=None) -> None:
        u = un.PRESETS.get(item.data(Qt.UserRole)) if item is not None else None
        if u is not None:
            for k, c in self.combos.items():
                c.setCurrentIndex(max(0, c.findData(getattr(u, k))))
        self._emit()


class ProjectWizard(SetupDialog):
    """Assistent. ``current`` beschreibt das offene Baugruppen-Projekt (für „neue Simulation“)."""

    def __init__(self, default_dir: Path, parent=None, units: dict | None = None, current: dict | None = None,
                 setup: ps.ProjectSetup | None = None):
        self.config = ConfigPage(Path(default_dir), current)
        self.units_page = UnitsPage(units)
        self.analysis = AnalysisPage()
        self.fluids = FluidsPage()
        self.solid = SolidPage()
        self.wall = WallPage()
        self.initial = InitialPage()
        self.resolution = ResolutionPage()
        super().__init__([self.config, self.units_page, self.analysis, self.fluids, self.solid, self.wall, self.initial,
                          self.resolution], setup or ps.ProjectSetup(), parent)
        self.base_title = "Assistent"
        self._model_kind = (None, False)        # (Art des Modells, „Körper ist das Fluid“)
        self._fluids = list(self.setup.fluids)
        self.setWindowModality(Qt.WindowModal)        # Hilfefenster bleibt bedienbar
        self.buttons.addStretch(1)
        self.back_button = QPushButton("< Zurück")
        self.next_button = QPushButton("Weiter >")
        self.cancel_button = QPushButton("Abbrechen")
        self.help_button = QPushButton("Hilfe")
        for b, slot in ((self.back_button, self.back), (self.next_button, self.next), (self.cancel_button, self.reject),
                        (self.help_button, self.help)):
            b.clicked.connect(slot)
            b.setAutoDefault(False)
            b.setMinimumWidth(96)
            self.buttons.addWidget(b)
        self.next_button.setDefault(True)
        self.finish_button = QPushButton(icons.icon("ok"), "Fertigstellen")
        self.finish_button.setAutoDefault(False)
        self.finish_button.setToolTip("Projekt mit den bisherigen Angaben anlegen, die übrigen Seiten behalten ihren "
                                      "Vorschlag")
        self.finish_button.clicked.connect(self.finish)
        nl = self.navigator.layout()
        wrap = QWidget()
        wl = QHBoxLayout(wrap)
        wl.setContentsMargins(8, 8, 8, 8)
        wl.addWidget(self.finish_button)
        nl.addWidget(wrap)
        self.go("config")

    # ---- Ablauf
    def next(self) -> None:
        rows = self.visible_rows()
        i = rows.index(self._row)
        if i + 1 == len(rows):
            self.finish()
        elif not self._blocked():
            self._show_row(rows[i + 1])

    def back(self) -> None:
        rows = self.visible_rows()
        i = rows.index(self._row)
        if i > 0:
            self._show_row(rows[i - 1])

    def _blocked(self) -> bool:
        """Weiter nur, wenn die aktuelle Seite vollständig ist."""
        return bool(self.problems().get(self.pages[self._row].key))

    def finish(self) -> None:
        self.collect()
        bad = self.problems()
        for p in self.pages:
            if bad.get(p.key):
                self.go(p.key)
                return
        self.accept()

    def problems(self) -> dict[str, list[str]]:
        out = super().problems()
        mine = self.config.problems()
        if mine:
            out["config"] = mine
        return out

    def refresh(self) -> None:
        self._follow_model()
        self._suggest_temperatures()
        super().refresh()
        if not hasattr(self, "next_button"):
            return
        volume = self.config.body_kind == "volume"     # ohne Bauteile keine Wärmeleitung
        self.analysis.conduction.setEnabled(not volume and not self.analysis.forced)
        if self.analysis.external:                      # die Bauteile sind Hindernisse, kein Strömungsvolumen
            self.analysis.conduction.setEnabled(False)
        self.wall.table.show_row("rough", False)        # der Assistent legt nur Baugruppen an
        if not self.setup.heat_conduction:
            self.wall.hint.setText("Gilt für alle Wände, die das Fluid berührt. Eine Wandrauheit kennt die "
                                   "Baugruppen-Berechnung nicht.")
        if volume:
            self.analysis.hint.setText("Der Körper ist das Strömungsvolumen: Es gibt keine Bauteile, in denen "
                                       "Wärme geleitet wird.")
        rows = self.visible_rows()
        first, last = self._row == rows[0], self._row == rows[-1]
        self.back_button.setEnabled(not first)
        self.next_button.setText("Fertigstellen" if last else "Weiter >")
        self.next_button.setEnabled(not self._blocked())

    def _follow_model(self) -> None:
        """Modell gewählt: Baugruppen rechnen mit Wärmeleitung in Festkörpern (vorbelegt; mit Deckeln fest)."""
        sim = self.config.new_simulation
        kind = "sim" if sim else (self.config.model or {}).get("kind")
        volume = self.config.body_kind == "volume"
        if (kind, volume) == self._model_kind:
            return
        changed = self._model_kind is None or self._model_kind[0] != kind
        self._model_kind = (kind, volume)
        self.analysis.forced = (
            "Das Modell enthält Deckel oder benannte Öffnungen: Es wird als Baugruppe mit Wärmeleitung in den "
            "Bauteilen gerechnet." if kind == "assembly" else
            "Das offene Projekt ist eine Baugruppe: Wärmeleitung in den Bauteilen gehört dazu." if sim else "")
        if volume:
            self.setup.heat_conduction = False
        elif kind is not None and changed:
            self.setup.heat_conduction = kind != "single"
        if not self.setup.heat_conduction:
            self.setup.radiation, self.setup.gravity, self.setup.condensation = "off", "", False

    def _suggest_temperatures(self) -> None:
        """Projektfluide geändert: übliche Temperatur vorschlagen (Abgas 300 °C), außer von Hand gesetzt."""
        if self.setup.fluids == self._fluids:
            return
        self._fluids = list(self.setup.fluids)
        for gas, name in ((True, "t_gas"), (False, "t_liquid")):
            key = next((k for k in self._fluids if ps.is_gas(k) == gas), None)
            if key and name not in self.initial.touched:
                setattr(self.setup, name, ps.default_temperature(key))

    def values(self) -> dict:
        s = self.collect()
        c = self.config
        step = c.step_path()
        return {"mode": "simulation" if c.new_simulation else "new", "name": c.name.text().strip(),
                "folder": c.folder.text().strip(), "step": str(step) if step is not None else "",
                "comment": c.comment.text().strip(), "units": self.units_page.units(), "body": c.body_kind,
                "setup": s.to_dict()}


__all__ = ["ProjectWizard", "ConfigPage", "UnitsPage"]
