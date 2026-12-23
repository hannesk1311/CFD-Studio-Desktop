"""Fenster „Ausführen“ wie in SolidWorks Flow: was gerechnet wird, womit, und was danach passiert.

Das Fenster startet nichts selbst. Es bekommt einen :class:`RunState` (was gerade möglich ist) und liefert
:class:`RunOptions` (was gewählt wurde). ``start_mesh``, ``start_run`` und die anderen Startfunktionen bleiben ohne
Fenster, damit KI-Assistent, Stapelrechnung und Tests sie weiter direkt aufrufen können."""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton,
    QRadioButton, QSpinBox, QVBoxLayout, QWidget,
)

from cfd_studio.core.resource_manager import estimate_memory_gb
from cfd_studio.ui import icons, theme
from cfd_studio.ui.widgets import info_label


@dataclass
class RunState:
    """Was der Dialog anbieten kann."""

    mesh_ok: bool = False                       # Netz vorhanden und passend zu den Einstellungen
    cells: int | None = None                    # Zellen des Netzes, sonst geschätzt
    problems: list[str] = field(default_factory=list)       # verhindern das Rechnen (nicht das Vernetzen)
    runs: list[tuple[str, str]] = field(default_factory=list)   # fortsetzbare Läufe: (Name, Beschriftung)
    resume_hint: str = ""                       # warum Fortsetzen nicht geht
    map_previous: bool | None = None            # Startwerte vom letzten Lauf; None: kennt diese Betriebsart nicht
    has_runs: bool = True                       # gibt es einen früheren Lauf für die Startwerte?
    cores: int | None = None                    # feste Kernzahl …
    max_cores: int = 1
    profiles: list[tuple[str, str]] = field(default_factory=list)   # … oder Leistungsprofile (Schlüssel, Text)
    profile: str = ""
    profile_cores: dict[str, int] = field(default_factory=dict)     # Profil → Prozesse bei diesem Netz
    run_cores: dict[str, int] = field(default_factory=dict)         # Lauf → feste Prozesszahl (zerlegter Fall)
    computer: str = ""
    memory_gb: float = 0.0                      # Arbeitsspeicher des Rechensystems, 0 = unbekannt


@dataclass
class RunOptions:
    mesh: bool = False
    solve: bool = True
    resume: str | None = None                   # Name des Laufs, der weiterrechnet
    extra_iterations: int = 1000
    map_previous: bool | None = None
    cores: int | None = None
    profile: str = ""
    load_results: bool = True
    close_monitor: bool = False
    report: bool = False

    def after(self) -> dict:
        """Was nach der Rechnung passieren soll."""
        return {"load": self.load_results or self.report, "close_monitor": self.close_monitor, "report": self.report}


class RunDialog(QDialog):
    def __init__(self, state: RunState, last: RunOptions | None = None, parent=None,
                 help_topic: str = "berechnung"):
        super().__init__(parent)
        self.state, self.help_topic = state, help_topic
        last = last or RunOptions()
        self.setWindowTitle("Ausführen")
        self.setWindowIcon(icons.icon("run"))
        self.setMinimumWidth(560)
        root = QHBoxLayout(self)
        left = QVBoxLayout()
        root.addLayout(left, 1)

        # ------------------------------------------------------------ Start
        box = QGroupBox("Start")
        lay = QVBoxLayout(box)
        self.mesh = QCheckBox("Vernetzung")
        self.mesh.setChecked(not state.mesh_ok)
        self.mesh.setEnabled(state.mesh_ok)
        cells = f"{state.cells:,} Zellen".replace(",", ".") if state.cells else ""
        lay.addWidget(self.mesh)
        self.mesh_note = info_label(
            f"Das Netz passt zu den Einstellungen{f' ({cells})' if cells else ''}. Ankreuzen erzeugt es neu."
            if state.mesh_ok else f"Es gibt noch kein passendes Netz{f' (geschätzt {cells})' if cells else ''}.")
        self.mesh_note.setContentsMargins(24, 0, 0, 0)
        lay.addWidget(self.mesh_note)
        self.solve = QCheckBox("Berechnung")
        self.solve.setChecked(not state.problems)
        self.solve.setEnabled(not state.problems)
        lay.addWidget(self.solve)
        self.solve_box = QWidget()
        sl = QVBoxLayout(self.solve_box)
        sl.setContentsMargins(24, 0, 0, 0)
        self.new = QRadioButton("Neue Berechnung")
        self.resume = QRadioButton("Berechnung fortsetzen")
        self.new.setChecked(True)
        group = QButtonGroup(self)
        group.addButton(self.new)
        group.addButton(self.resume)
        sl.addWidget(self.new)
        self.map_previous = QCheckBox("Vorherige Ergebnisse heranziehen")
        self.map_previous.setToolTip("Startwerte vom letzten Lauf: rechnet ab dem Strömungs- und Temperaturfeld des "
                                     "letzten passenden Laufs. Das spart Iterationen, auch nach einer Netzänderung.")
        if not state.has_runs:
            self.map_previous.setToolTip("Noch kein früherer Lauf. Die Wahl gilt ab der zweiten Rechnung.")
        self.map_previous.setChecked(bool(state.map_previous))
        self.map_previous.setVisible(state.map_previous is not None)
        row = QHBoxLayout()
        row.setContentsMargins(24, 0, 0, 0)
        row.addWidget(self.map_previous)
        sl.addLayout(row)
        sl.addWidget(self.resume)
        self.resume_box = QWidget()
        rf = QFormLayout(self.resume_box)
        rf.setContentsMargins(24, 0, 0, 0)
        self.run = QComboBox()
        for name, label in state.runs:
            self.run.addItem(label, name)
        self.extra = QSpinBox()
        self.extra.setRange(50, 100_000)
        self.extra.setSingleStep(250)
        self.extra.setValue(last.extra_iterations)
        self.run.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        rf.addRow("Lauf", self.run)
        rf.addRow("Weitere Iterationen", self.extra)
        sl.addWidget(self.resume_box)
        self.resume.setEnabled(bool(state.runs))
        self.resume_box.setVisible(bool(state.runs))
        if not state.runs:
            hint = state.resume_hint or "Noch kein Lauf, der sich fortsetzen lässt."
            self.resume.setToolTip(hint)
            self.resume_note = info_label(hint)
            self.resume_note.setContentsMargins(24, 0, 0, 0)
            sl.addWidget(self.resume_note)
        lay.addWidget(self.solve_box)
        self.problems = QLabel("Es fehlen Angaben für die Rechnung:\n" + "\n".join(f"• {p}" for p in state.problems))
        self.problems.setWordWrap(True)
        self.problems.setStyleSheet(f"color: {theme.ERROR};")
        self.problems.setVisible(bool(state.problems))
        lay.addWidget(self.problems)
        left.addWidget(box)

        # --------------------------------------------------------- Kern-Auslastung
        box = QGroupBox("Kern-Auslastung")
        form = QFormLayout(box)
        self.computer = QLabel(state.computer or "Dieser Computer")
        self.computer.setWordWrap(True)
        form.addRow("Ausführen auf:", self.computer)
        self.cores = self.profile = None
        if state.cores is not None:
            self.cores = QSpinBox()
            self.cores.setRange(1, max(1, state.max_cores))
            self.cores.setValue(state.cores)
            self.cores.valueChanged.connect(self._update)
            row = QHBoxLayout()
            row.addWidget(self.cores)
            row.addWidget(QLabel(f"Kern(e) von {state.max_cores}"))
            row.addStretch(1)
            form.addRow("Verwende:", row)
        elif state.profiles:
            self.profile = QComboBox()
            for key, text in state.profiles:
                self.profile.addItem(text, key)
            self.profile.setCurrentIndex(max(0, self.profile.findData(state.profile)))
            self.profile.currentIndexChanged.connect(self._update)
            form.addRow("Verwende:", self.profile)
        self.cores_note = info_label("")
        form.addRow("", self.cores_note)
        self.memory = QLabel()
        self.memory.setWordWrap(True)
        form.addRow("Arbeitsspeicher:", self.memory)
        left.addWidget(box)

        # ------------------------------------------------- Ergebnisverarbeitung
        box = QGroupBox("Ergebnisverarbeitung nach Abschluss der Berechnung")
        lay = QVBoxLayout(box)
        self.load = QCheckBox("Ergebnisse laden")
        self.close_monitor = QCheckBox("Rechenmonitor schließen")
        self.report = QCheckBox("Bericht erstellen (PDF im Projektordner)")
        for w, on in ((self.load, last.load_results), (self.close_monitor, last.close_monitor),
                      (self.report, last.report)):
            w.setChecked(on)
            lay.addWidget(w)
        self.after_box = box
        left.addWidget(box)
        left.addStretch(1)

        # ------------------------------------------------------- Knöpfe rechts, wie in Flow
        right = QVBoxLayout()
        root.addLayout(right)
        self.start_button = QPushButton("Ausführen")
        self.start_button.setDefault(True)
        cancel, help_ = QPushButton("Schließen"), QPushButton("Hilfe")
        for b, slot in ((self.start_button, self.accept), (cancel, self.reject), (help_, self.help)):
            b.clicked.connect(slot)
            b.setAutoDefault(False)
            b.setMinimumWidth(110)
            right.addWidget(b)
        right.addStretch(1)
        for w in (self.mesh, self.solve, self.new, self.resume, self.report):
            w.toggled.connect(self._update)
        self.run.currentIndexChanged.connect(self._update)
        self._update()

    def _update(self, *_a) -> None:
        solve = self.solve.isChecked()
        resume = solve and self.resume.isChecked()
        self.solve_box.setEnabled(solve)
        self.map_previous.setEnabled(solve and not resume and self.state.has_runs)
        self.resume_box.setEnabled(resume)
        if self.state.mesh_ok:                            # Fortsetzen geht nur auf dem vorhandenen Netz
            if resume:
                self.mesh.setChecked(False)
            self.mesh.setEnabled(not resume)
        else:
            self.mesh.setChecked(not resume)
        self.after_box.setEnabled(solve)
        if self.report.isChecked():
            self.load.setChecked(True)
        self.load.setEnabled(not self.report.isChecked())
        self.start_button.setEnabled(solve or self.mesh.isChecked())
        n = self._processes(solve, resume)
        need = estimate_memory_gb(self.state.cells, n) if self.state.cells else 0
        have = self.state.memory_gb

        def gb(x: float) -> str:
            return f"{x:.1f} GB".replace(".", ",") if x < 10 else f"{x:.0f} GB"

        text = f"etwa {gb(need)} nötig" + (f", {gb(have)} vorhanden" if have else "") if need else (
            f"{gb(have)} vorhanden" if have else "unbekannt")
        tight = bool(need and have and need > 0.8 * have)
        self.memory.setText(text + (". Das wird knapp: Netz gröber wählen oder Halbmodell rechnen." if tight else ""))
        self.memory.setStyleSheet(f"color: {theme.ERROR};" if tight else "")

    def _processes(self, solve: bool, resume: bool) -> int:
        """Prozesszahl der Rechnung; sperrt das Feld, wenn die Wahl nichts bewirken würde."""
        fixed = self.state.run_cores.get(self.run.currentData()) if resume else None
        note, n = "", 1
        if self.cores:                                  # Vernetzen allein läuft in einem Prozess
            self.cores.setEnabled(solve and fixed is None)
            n = self.cores.value()
        elif self.profile:
            self.profile.setEnabled(solve)
            n = self.state.profile_cores.get(self.profile.currentData(), 0)
            note = f"ergibt {n} Kern(e)" if n else ""
        if fixed is not None:
            n, note = fixed, f"Dieser Lauf wurde für {fixed} Kern(e) zerlegt und rechnet so weiter."
        self.cores_note.setText(note)
        self.cores_note.setVisible(bool(note))
        return max(n, 1)

    def options(self) -> RunOptions:
        solve = self.solve.isChecked()
        resume = self.run.currentData() if solve and self.resume.isChecked() else None
        return RunOptions(
            mesh=self.mesh.isChecked(), solve=solve, resume=resume, extra_iterations=self.extra.value(),
            map_previous=self.map_previous.isChecked() if self.state.map_previous is not None else None,
            cores=self.cores.value() if self.cores else None,
            profile=self.profile.currentData() if self.profile else "",
            load_results=self.load.isChecked(), close_monitor=self.close_monitor.isChecked(),
            report=self.report.isChecked())

    def help(self) -> None:
        from cfd_studio.ui.help_window import show_help

        show_help(self.help_topic, self)

    def keyPressEvent(self, event) -> None:  # noqa: N802 – Qt
        if event.key() == Qt.Key_F1:
            self.help()
            return
        super().keyPressEvent(event)


__all__ = ["RunDialog", "RunOptions", "RunState"]
