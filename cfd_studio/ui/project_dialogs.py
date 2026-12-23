"""Fenster rund ums Projekt wie in SolidWorks Flow: Allgemeine Einstellungen, Neu aus Vorlage,
Vorlage erstellen, Projekt klonen."""

from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPlainTextEdit, QProgressDialog, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from cfd_studio.core.project_manager import safe_name
from cfd_studio.core.project_setup import ProjectSetup, inspect_model
from cfd_studio.core.step_file import DIALOG_FILTER as STEP_FILTER, is_step_file, step_stem
from cfd_studio.solver.openfoam_manager import openfoam_path_problem
from cfd_studio.ui import icons, theme
from cfd_studio.ui.setup_pages import AnalysisPage, FluidsPage, InitialPage, SetupDialog, SolidPage, WallPage
from cfd_studio.ui.widgets import info_label


# -------------------------------------------------------- Allgemeine Einstellungen
class GeneralSettings(SetupDialog):
    """Dieselben Seiten wie im Assistenten für ein vorhandenes Projekt. ``applied`` meldet den Datensatz und
    die Namen der geänderten Angaben; nur diese werden geschrieben."""

    applied = Signal(object, object)

    def __init__(self, setup: ProjectSetup, name: str = "", parent=None):
        self.analysis = AnalysisPage(lock_kind=True)
        self.fluids, self.solid, self.wall, self.initial = FluidsPage(), SolidPage(), WallPage(), InitialPage()
        super().__init__([self.analysis, self.fluids, self.solid, self.wall, self.initial],
                         ProjectSetup.from_dict(setup.to_dict()), parent)
        self.before = ProjectSetup.from_dict(setup.to_dict())
        self.base_title = "Allgemeine Einstellungen" + (f" – {name}" if name else "")
        self.analysis.lock_reason = (
            "Betriebsart des Projekts, beim Anlegen festgelegt. Für die andere Betriebsart ein neues Projekt anlegen.")
        self.setWindowModality(Qt.WindowModal)
        self.buttons.addStretch(1)
        self.ok_button = QPushButton("OK")
        self.apply_button = QPushButton("Übernehmen")
        cancel, help_ = QPushButton("Abbrechen"), QPushButton("Hilfe")
        for b, slot in ((self.ok_button, self._ok), (self.apply_button, self.apply), (cancel, self.reject),
                        (help_, self.help)):
            b.clicked.connect(slot)
            b.setAutoDefault(False)
            b.setMinimumWidth(96)
            self.buttons.addWidget(b)
        self.ok_button.setDefault(True)
        self.go("analysis")

    def refresh(self) -> None:
        super().refresh()
        if hasattr(self, "ok_button"):
            bad = bool(self.problems())
            self.ok_button.setEnabled(not bad)
            self.apply_button.setEnabled(not bad and bool(self.setup.changed(self.before)))

    def apply(self) -> bool:
        setup = self.collect()
        if self.problems():
            return False
        keys = setup.changed(self.before)
        if keys:
            self.applied.emit(ProjectSetup.from_dict(setup.to_dict()), keys)
            self.before = ProjectSetup.from_dict(setup.to_dict())
            self.refresh()
        return True

    def _ok(self) -> None:
        if self.apply():
            self.accept()


# ------------------------------------------------------------- Bausteine der Dialoge
class _Form(QDialog):
    """Dialog mit Formular, Meldung zu fehlenden Angaben und OK/Abbrechen."""

    def __init__(self, title: str, ok_text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.lay = QVBoxLayout(self)
        self.form = QFormLayout()
        self.form.setVerticalSpacing(10)
        self.lay.addLayout(self.form)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setStyleSheet(f"color: {theme.ERROR};")
        self.box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok_button = self.box.button(QDialogButtonBox.Ok)
        self.ok_button.setText(ok_text)
        self.box.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        self.box.accepted.connect(self.accept)
        self.box.rejected.connect(self.reject)

    def _finish(self) -> None:
        self.lay.addWidget(self.message)
        self.lay.addWidget(self.box)
        self.check()

    def problem(self) -> str:
        return ""

    def check(self, *_a) -> None:
        text = self.problem()
        self.message.setText(text)
        self.message.setVisible(bool(text))
        self.ok_button.setEnabled(not text)

    def accept(self) -> None:
        if not self.problem():
            super().accept()

    @staticmethod
    def _browse_row(edit: QLineEdit, slot) -> QWidget:
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(edit, 1)
        b = QPushButton("Durchsuchen …")
        b.setAutoDefault(False)
        b.clicked.connect(slot)
        lay.addWidget(b)
        return row


def _folder_problem(parent: str, name: str) -> str:
    if not name.strip():
        return "Bitte einen Namen eingeben."
    if not parent.strip():
        return "Bitte einen Ordner wählen."
    target = Path(parent.strip()) / safe_name(name.strip())
    problem = openfoam_path_problem(target)
    if problem:
        return problem.split("\n")[0]
    if target.is_dir() and any(target.iterdir()):
        return f"Den Ordner „{target.name}“ gibt es schon. Bitte einen anderen Namen wählen."
    return ""


# ----------------------------------------------------------------- Neu aus Vorlage
class NewFromTemplate(_Form):
    """Neues Projekt mit den Einstellungen einer Vorlage: Name, Ordner, Modell und Vorlage."""

    def __init__(self, default_dir: Path, parent=None, templates: list[dict] | None = None):
        super().__init__("Neues Projekt aus Vorlage", "Anlegen", parent)
        from cfd_studio.core.cht_templates import project_templates

        self.resize(720, 460)
        self.name = QLineEdit("Projekt1")
        self.form.addRow("Projektname", self.name)
        self.folder = QLineEdit(str(default_dir))
        self.form.addRow("Ordner", self._browse_row(self.folder, self._browse_folder))
        self.step = QLineEdit()
        self.step.setPlaceholderText("STEP-Datei des Bauteils, der Baugruppe oder des Fluidvolumens")
        self.form.addRow("Modell (STEP)", self._browse_row(self.step, self._browse_step))
        split = QSplitter()
        self.list = QListWidget()
        self.templates = templates if templates is not None else project_templates()
        for t in self.templates:
            self.list.addItem(QListWidgetItem(icons.icon("report"), t["name"]))
        self.text = info_label("")
        self.text.setAlignment(Qt.AlignTop)
        self.text.setMargin(10)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.text, 1)
        self.delete_button = QPushButton("Vorlage löschen")
        self.delete_button.setAutoDefault(False)
        self.delete_button.clicked.connect(self._delete)
        rl.addWidget(self.delete_button, 0, Qt.AlignRight)
        split.addWidget(self.list)
        split.addWidget(right)
        split.setSizes([300, 400])
        self.lay.addWidget(split, 1)
        self._auto_name = self.name.text()
        self.list.currentRowChanged.connect(self._shown)
        self.list.setCurrentRow(0)
        self.step.textChanged.connect(self._step_changed)
        for e in (self.name, self.folder):
            e.textChanged.connect(self.check)
        self._finish()

    def template(self) -> dict:
        return self.templates[max(0, self.list.currentRow())]

    def select(self, name: str) -> None:
        self.list.setCurrentRow(next(i for i, t in enumerate(self.templates) if t["name"] == name))

    def _shown(self, _row: int) -> None:
        t = self.template()
        kind = ("Projekteinstellungen (Analysetyp, Fluide, Werkstoff, Wand, Anfangsbedingungen, Netzstufe)."
                if "general" in t else "Wärmetauscher-Vorlage mit Durchsätzen, Werkstoffen und Zielgrößen.")
        self.text.setText("\n\n".join(x for x in (t.get("description"), kind) if x))
        self.delete_button.setVisible(bool(t.get("path")))

    def _delete(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        from cfd_studio.core.cht_templates import delete_template

        t = self.template()
        if QMessageBox.question(self, "Vorlage löschen", f"Vorlage „{t['name']}“ löschen? Vorhandene Projekte bleiben "
                                "unverändert.") == QMessageBox.Yes and delete_template(t):
            row = self.list.currentRow()
            self.templates.pop(row)
            self.list.takeItem(row)

    def _browse_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Übergeordneten Ordner wählen", self.folder.text())
        if d:
            self.folder.setText(d)

    def _browse_step(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Modell wählen", "", STEP_FILTER)
        if f:
            self.step.setText(f)

    def step_path(self) -> Path | None:
        text = self.step.text().strip().strip('"')
        p = Path(text) if text else None
        return p if p is not None and is_step_file(p) else None

    def _step_changed(self, *_a) -> None:
        p = self.step_path()
        if p is not None and self.name.text() == self._auto_name:
            self._auto_name = safe_name(step_stem(p))
            self.name.setText(self._auto_name)
        self.check()

    def problem(self) -> str:
        return _folder_problem(self.folder.text(), self.name.text()) or (
            "" if self.step_path() is not None else "Bitte ein Modell wählen (STEP-Datei).")

    def values(self) -> dict:
        step = self.step_path()
        try:
            assembly = inspect_model(step)["kind"] != "single"
        except (OSError, ValueError):
            assembly = False
        return {"name": self.name.text().strip(), "folder": self.folder.text().strip(), "step": str(step),
                "template": self.template(), "assembly": assembly}


# ---------------------------------------------------------------- Vorlage erstellen
class CreateTemplate(_Form):
    """Name und Beschreibung einer neuen Vorlage; gespeichert werden nur Projekteinstellungen."""

    def __init__(self, name: str, setup: ProjectSetup, parent=None, existing: set[str] | None = None):
        super().__init__("Vorlage erstellen", "Speichern", parent)
        self.setup, self.existing = setup, existing or set()
        self.resize(520, 330)
        self.name = QLineEdit(name)
        self.form.addRow("Name", self.name)
        self.description = QPlainTextEdit()
        self.description.setMaximumHeight(90)
        self.form.addRow("Beschreibung", self.description)
        self.lay.addWidget(info_label(
            "Gespeichert werden die Projekteinstellungen: Analysetyp, Fluide, Standard-Werkstoff, Außenwand, "
            "Anfangsbedingungen und Netzstufe. Randbedingungen, Ziele und Ergebnisse gehören nicht zur Vorlage. "
            "Durchsätze mitspeichern: Rechtsklick auf „Geometrie“ → „Als Vorlage speichern …“."))
        self.lay.addStretch(1)
        self.name.textChanged.connect(self.check)
        self._finish()

    def problem(self) -> str:
        n = self.name.text().strip()
        if not n:
            return "Bitte einen Namen eingeben."
        return f"Eine Vorlage „{n}“ gibt es schon. Bitte einen anderen Namen wählen." if n in self.existing else ""

    def template(self) -> dict:
        from cfd_studio.core.cht_templates import general_template

        return general_template(self.name.text().strip(), self.setup, self.description.toPlainText().strip())


# ------------------------------------------------------------------ Projekt klonen
def size_text(n: float) -> str:
    return f"{n / 1e9:.1f} GB".replace(".", ",") if n >= 1e9 else f"{max(n / 1e6, 0.1):.0f} MB"


class CloneDialog(_Form):
    """Name des Klons und „Ergebnisse mitnehmen“. ``folder``: Zielordner (Einzelfluid) oder None (Baugruppe:
    neue Simulation im selben Projekt)."""

    def __init__(self, name: str, result_bytes: int, taken: set[str] | None = None, folder: Path | None = None,
                 n_runs: int = 0, parent=None):
        super().__init__("Projekt klonen", "Klonen", parent)
        self.resize(560, 250)
        self.taken = taken or set()
        self.name = QLineEdit(name)
        self.form.addRow("Name", self.name)
        self.folder = None
        if folder is not None:
            self.folder = QLineEdit(str(folder))
            self.form.addRow("Ordner", self._browse_row(self.folder, self._browse))
            self.folder.textChanged.connect(self.check)
        self.results = QCheckBox(f"Ergebnisse mitnehmen ({n_runs} {'Lauf' if n_runs == 1 else 'Läufe'}, "
                                 f"{size_text(result_bytes)} zusätzlich)" if n_runs else "Ergebnisse mitnehmen (keine)")
        self.results.setEnabled(n_runs > 0)
        self.form.addRow("", self.results)
        self.lay.addWidget(info_label(
            "Der Klon übernimmt alle Einstellungen und Randbedingungen. " + (
                "Er wird ein eigenes Projekt in einem neuen Ordner." if folder is not None else
                "Er wird eine weitere Simulation im selben Projekt; Geometrie und Netz sind gemeinsam.")))
        self.lay.addStretch(1)
        self.name.textChanged.connect(self.check)
        self._finish()

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Übergeordneten Ordner wählen", self.folder.text())
        if d:
            self.folder.setText(d)

    def problem(self) -> str:
        n = self.name.text().strip()
        if self.folder is not None:
            return _folder_problem(self.folder.text(), n)
        if not n:
            return "Bitte einen Namen eingeben."
        return f"Eine Simulation „{n}“ gibt es schon." if n in self.taken else ""

    def values(self) -> dict:
        return {"name": self.name.text().strip(), "results": self.results.isChecked(),
                "folder": self.folder.text().strip() if self.folder is not None else None}


class CopyCancelled(Exception):
    """Kopieren vom Anwender abgebrochen."""


class CopyProgress:
    """Ordner Datei für Datei kopieren, mit Fortschritt und „Abbrechen“; das Fenster bleibt bedienbar."""

    def __init__(self, total_bytes: int, parent=None):
        self.total, self.done = max(total_bytes, 1), 0
        self.dialog = QProgressDialog("Ergebnisse werden kopiert …", "Abbrechen", 0, 1000, parent)
        self.dialog.setWindowTitle("Projekt klonen")
        self.dialog.setWindowModality(Qt.WindowModal)
        self.dialog.setMinimumDuration(600)

    def __call__(self, src: Path, dst: Path, skip: set[str] | None = None) -> None:
        src, dst = Path(src), Path(dst)
        dst.mkdir(parents=True, exist_ok=False)
        for f in sorted(src.rglob("*")):
            rel = f.relative_to(src)
            if skip and rel.parts[0] in skip:
                continue
            if f.is_dir() and not f.is_symlink():
                (dst / rel).mkdir(parents=True, exist_ok=True)
                continue
            (dst / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst / rel, follow_symlinks=False)
            self.done += f.lstat().st_size
            self.dialog.setValue(min(999, int(1000 * self.done / self.total)))
            QApplication.processEvents()
            if self.dialog.wasCanceled():
                raise CopyCancelled

    def close(self) -> None:
        self.dialog.close()
        self.dialog.deleteLater()


def folder_bytes(folders: list[Path]) -> int:
    return sum(f.lstat().st_size for d in folders if d.is_dir() for f in d.rglob("*") if f.is_file())


__all__ = ["GeneralSettings", "NewFromTemplate", "CreateTemplate", "CloneDialog", "CopyProgress", "CopyCancelled",
           "folder_bytes", "size_text"]
