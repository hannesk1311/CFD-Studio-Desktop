"""Lang laufende Aufgaben (Vernetzung, Rechnung) im Hintergrundthread.

Kommunikation mit der Oberfläche ausschließlich über Qt-Signale.
"""

from __future__ import annotations

import time
import traceback
from typing import Callable

from PySide6.QtCore import QObject, Signal, Slot

from cfd_studio.solver.log_parser import SolverLog
from cfd_studio.solver.openfoam_manager import Cancelled, CaseRunner

BATCH_INTERVAL_S = 0.25  # Protokollzeilen gebündelt an die Oberfläche geben

# job(runner, on_line) -> Ergebnisobjekt
Job = Callable[[CaseRunner, Callable[[str], None]], object]


class JobWorker(QObject):
    """Führt ``job`` aus. Wird per ``moveToThread`` in einen QThread verlegt."""

    log_lines = Signal(str)
    residuals = Signal(dict)            # Feld -> Liste der Anfangsresiduen
    stage = Signal(str)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    STAGES = {
        "surfaceFeatureExtract": "Kanten der Geometrie werden erkannt",
        "blockMesh": "Hintergrundnetz wird erzeugt",
        "snappyHexMesh": "Netz wird an die Geometrie angepasst",
        "checkMesh": "Netzqualität wird geprüft",
        "decomposePar": "Netz wird für die Parallelrechnung aufgeteilt",
        "reconstructPar": "Ergebnisse werden zusammengeführt",
    }

    def __init__(self, job: Job, runner: CaseRunner):
        super().__init__()
        self.job = job
        self.runner = runner
        self._buffer: list[str] = []
        self._last_emit = 0.0
        self._log = SolverLog()
        self._in_solver = False

    def cancel(self) -> None:
        """Aus dem GUI-Thread aufrufbar (CaseRunner.cancel ist thread-sicher)."""
        self.runner.cancel()

    def _on_line(self, line: str) -> None:
        self._buffer.append(line.rstrip("\n"))
        stripped = line.strip()
        if stripped.startswith("Exec   :"):
            app = stripped.split(":", 1)[1].split()[0].rsplit("/", 1)[-1]
            if app in self.STAGES:
                self.stage.emit(self.STAGES[app])
        # Hilfsprogramme geben ebenfalls "Time = 0" aus; Residuen erst ab Solverstart.
        if "Starting time loop" in line:
            self._in_solver = True
            self._log = SolverLog()
            self.stage.emit("Solver läuft")
        elif self._in_solver:
            self._log.feed(line)
        if time.monotonic() - self._last_emit >= BATCH_INTERVAL_S:
            self._flush()

    def _flush(self) -> None:
        if self._buffer:
            self.log_lines.emit("\n".join(self._buffer))
            self._buffer = []
        if self._in_solver and self._log.residuals:
            self.residuals.emit({k: list(v) for k, v in self._log.residuals.items()})
        self._last_emit = time.monotonic()

    @Slot()
    def run(self) -> None:
        try:
            result = self.job(self.runner, self._on_line)
            self._flush()
            self.finished.emit(result)
        except Cancelled:
            self._flush()
            self.cancelled.emit()
        except Exception as exc:  # noqa: BLE001 – jeder Fehler muss in die Oberfläche
            self._flush()
            detail = "".join(traceback.format_exception_only(type(exc), exc)).strip()
            self.failed.emit(detail)
