"""Stapelverarbeitung: mehrere Projekte nacheinander rechnen (wie „Batch-Ausführung“ in SolidWorks Flow).

Die Projekte werden der Reihe nach geöffnet und mit ihren gespeicherten
Einstellungen gerechnet (Baugruppen inkl. Netz, falls nötig). Auf Wunsch wird
danach je Projekt ein PDF-Bericht in den Projektordner geschrieben. Das Protokoll
der Stapelverarbeitung steht in ``stapel_protokoll.txt`` neben dem ersten Projekt.
"""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QListWidget, QPushButton, QVBoxLayout,
)

from cfd_studio.core import cht_project as cp
from cfd_studio.ui import outputs


class BatchDialog(QDialog):
    """Projektliste zusammenstellen."""

    def __init__(self, parent=None, current: Path | None = None):
        super().__init__(parent)
        self.setWindowTitle("Stapelverarbeitung")
        self.resize(640, 380)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Diese Projekte werden nacheinander mit ihren gespeicherten Einstellungen gerechnet:"))
        self.list = QListWidget()
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        for text, fn in (("Projekte hinzufügen …", self.add), ("Entfernen", self.remove),
                         ("↑", lambda: self.move(-1)), ("↓", lambda: self.move(1))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        self.report = QCheckBox("Nach jeder Rechnung einen PDF-Bericht in den Projektordner schreiben")
        self.report.setChecked(True)
        lay.addWidget(self.report)
        bb = QDialogButtonBox()
        self.start_btn = bb.addButton("Starten", QDialogButtonBox.AcceptRole)
        bb.addButton(QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        if current is not None:
            self.list.addItem(str(current))

    def add(self) -> None:
        from cfd_studio.core import project_manager as pm

        files, _ = QFileDialog.getOpenFileNames(self, "Projekte für die Stapelverarbeitung", "",
                                                f"CFD-Studio-Projekt (*{pm.SUFFIX} *{cp.SUFFIX})")
        known = set(self.paths())
        for f in files:
            if f not in known:
                self.list.addItem(f)

    def remove(self) -> None:
        r = self.list.currentRow()
        if r >= 0:
            self.list.takeItem(r)

    def move(self, step: int) -> None:
        r = self.list.currentRow()
        j = r + step
        if 0 <= r < self.list.count() and 0 <= j < self.list.count():
            item = self.list.takeItem(r)
            self.list.insertItem(j, item)
            self.list.setCurrentRow(j)

    def paths(self) -> list[str]:
        return [self.list.item(i).text() for i in range(self.list.count())]


class BatchRunner(QObject):
    """Ablaufsteuerung im Hauptfenster: Projekt öffnen → rechnen → Bericht → nächstes Projekt."""

    progress = Signal(str)
    finished = Signal(list)          # [(Projekt, Ergebnis-Text)]

    def __init__(self, window, paths: list[Path], reports: bool = True):
        super().__init__(window)
        self.w = window
        self.paths = [Path(p) for p in paths]
        self.reports = reports
        self.index = -1
        self.results: list[tuple[str, str]] = []
        self._phase = "idle"
        self._idle_since = None
        self._t0 = 0.0
        self.log_path = self.paths[0].parent / "stapel_protokoll.txt" if self.paths else None
        self.timer = QTimer(self)
        self.timer.setInterval(1500)
        self.timer.timeout.connect(self._tick)

    def start(self) -> None:
        self._log(f"Stapelverarbeitung gestartet: {len(self.paths)} Projekte")
        self.timer.start()
        self._next()

    def cancel(self) -> None:
        self.timer.stop()
        self._log("Stapelverarbeitung abgebrochen")
        self.finished.emit(self.results)

    def _log(self, text: str) -> None:
        line = f"{time.strftime('%d.%m.%Y %H:%M:%S')}  {text}"
        self.progress.emit(text)
        if self.log_path is not None:
            try:
                with self.log_path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError:
                pass

    def _next(self) -> None:
        self.index += 1
        if self.index >= len(self.paths):
            self.timer.stop()
            self._log("Stapelverarbeitung fertig")
            self.finished.emit(self.results)
            return
        path = self.paths[self.index]
        label = f"{path.parent.name}/{path.name}"
        self._log(f"[{self.index + 1}/{len(self.paths)}] {label}: öffnen und rechnen")
        try:
            cht = getattr(self.w, "cht", None)
            if getattr(self.w, "modified", False) or (cht is not None and cht.unsaved()):
                self.w.save_project()
            self.w.modified = False
            if self.w.open_project(path, quiet=True) is False:      # sonst würde das vorige Projekt gerechnet
                raise RuntimeError("Projekt wurde nicht geöffnet")
            self._t0 = time.time()
            self.w.start_run()
        except Exception as exc:  # noqa: BLE001 – nächstes Projekt trotzdem rechnen
            self.results.append((label, f"Fehler beim Start: {exc}"))
            self._log(f"{label}: Fehler beim Start: {exc}")
            self._next()
            return
        self._phase = "running"
        self._idle_since = None

    def _tick(self) -> None:
        if self._phase != "running":
            return
        if self.w._busy():
            self._idle_since = None
            return
        now = time.time()
        if self._idle_since is None:               # zwischen Netz und Rechnung kurz frei: abwarten
            self._idle_since = now
            return
        if now - self._idle_since < 3.0:
            return
        self._phase = "done"
        path = self.paths[self.index]
        failed = path.name.endswith(cp.SUFFIX) and not _new_result(path, self._t0)
        text = f"fertig nach {(now - self._t0) / 60:.1f} min"
        if failed:           # Netz oder Rechnung abgebrochen: kein Bericht, sonst zeigte er den alten Lauf
            text = "nicht gerechnet – Netz oder Rechnung fehlgeschlagen (Protokoll im Projekt ansehen)"
        if self.reports and not failed:
            try:
                out = self.w.create_report(outputs.new_path(path.parent, outputs.REPORTS, f"Bericht_{path.stem}", ".pdf"),
                                           open_after=False)
                if out is not None:
                    text += f", Bericht {Path(out).name}"
            except Exception as exc:  # noqa: BLE001
                text += f", Bericht nicht erstellt ({exc})"
        label = f"{path.parent.name}/{path.name}"
        self.results.append((label, text))
        self._log(f"{label}: {text}")
        self._next()


def _new_result(path: Path, since: float) -> bool:
    """Hat das Baugruppen-Projekt seit ``since`` einen Lauf vollständig gerechnet?"""
    from cfd_studio.core.cht_workflow import RESULT_FILE

    try:
        project = cp.load(path)
    except (OSError, ValueError, KeyError):
        return False
    for run in project.runs:
        folder = project.runs_dir() / run
        result = folder / RESULT_FILE
        if result.exists() and result.stat().st_mtime >= since - 2.0 and not (folder / "stoerfall.txt").exists():
            return True
    return False


__all__ = ["BatchDialog", "BatchRunner"]
