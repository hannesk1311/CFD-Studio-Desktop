"""Auswertung von OpenFOAM-Solverprotokollen (zeilenweise, auch live).

Erkennt Residuen, Kontinuitätsfehler, Konvergenz und Abbrüche. Das Format
ist bei ESI- und Foundation-Linie für diese Zeilen identisch.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

_TIME_RE = re.compile(r"^Time = ([-+\deE.]+)\s*$")
_RES_RE = re.compile(
    r"Solving for (\w+), Initial residual = ([-+\deE.]+), "
    r"Final residual = ([-+\deE.]+), No Iterations (\d+)"
)
_CONT_RE = re.compile(
    r"time step continuity errors : sum local = ([-+\deE.]+), "
    r"global = ([-+\deE.]+), cumulative = ([-+\deE.]+)"
)
_CONVERGED_RE = re.compile(r"(SIMPLE|PIMPLE)? ?solution converged in (\d+) iterations", re.I)
# "Floating point exception trapping enabled" steht in jedem Kopf – nur echte
# Abbrüche erkennen (Stacktrace bzw. Signalmeldung).
_FATAL_RE = re.compile(
    r"FOAM FATAL (IO )?ERROR|^\s*#0\s+Foam::(error|sigFpe|sigSegv)|"
    r"Floating point exception \(core dumped\)|Segmentation fault"
)
_BOUNDING_RE = re.compile(r"^bounding (\w+),")
DIVERGENCE_CONTINUITY = 1.0     # dauerhaft darüber (nach der Anlaufphase): divergiert
DIVERGENCE_HARD = 1e3           # sofort: Lösung läuft offensichtlich davon
DIVERGENCE_STARTUP = 50         # Anlaufphase: große Fehler aus dem Anfangsfeld sind normal
DIVERGENCE_WINDOW = 20


@dataclass
class SolverLog:
    """Zustand eines Solverlaufs. Mit :meth:`feed` live befüllbar."""

    times: list[float] = field(default_factory=list)
    residuals: dict[str, list[float]] = field(default_factory=dict)
    goals_converged: bool = False      # Rechnung über konvergierte Zielgrößen beendet
    user_stopped: bool = False         # vom Anwender beendet („Ergebnis speichern“)
    continuity_local: list[float] = field(default_factory=list)
    converged: bool = False
    converged_iteration: int | None = None
    ended: bool = False
    fatal_error: str | None = None
    bounding_events: dict[str, int] = field(default_factory=dict)
    _seen_this_step: set[str] = field(default_factory=set, repr=False)
    _error_lines: list[str] = field(default_factory=list, repr=False)

    def feed(self, line: str) -> None:
        line = line.rstrip("\n")
        stripped = line.strip()
        if self._error_lines and len(self._error_lines) < 12:
            if stripped:
                self._error_lines.append(stripped)
                self.fatal_error = "\n".join(self._error_lines)
            return
        m = _TIME_RE.match(stripped)
        if m:
            self.times.append(float(m.group(1)))
            self._seen_this_step.clear()
            return
        m = _RES_RE.search(line)
        if m:
            name = m.group(1)
            # Erste Lösung je Feld und Iteration = Anfangsresiduum der Iteration
            if name not in self._seen_this_step:
                self._seen_this_step.add(name)
                self.residuals.setdefault(name, []).append(float(m.group(2)))
            return
        m = _CONT_RE.search(line)
        if m:
            self.continuity_local.append(float(m.group(1)))
            return
        m = _CONVERGED_RE.search(line)
        if m:
            self.converged = True
            self.converged_iteration = int(m.group(2))
            return
        m = _BOUNDING_RE.match(stripped)
        if m:
            self.bounding_events[m.group(1)] = self.bounding_events.get(m.group(1), 0) + 1
            return
        if _FATAL_RE.search(line):
            self._error_lines = [stripped]
            self.fatal_error = stripped
            return
        if stripped == "End":
            self.ended = True

    @property
    def diverged(self) -> bool:
        """Die Lösung läuft davon, auch wenn die normierten Residuen unauffällig wirken.

        * sofort bei Kontinuitätsfehler (Summe lokal) > 1000 oder NaN;
        * nach der Anlaufphase (50 Iterationen), wenn der Fehler 20 Iterationen lang
          über 1 liegt und mindestens 10-mal so groß ist wie der bisher kleinste.
          In den ersten Iterationen sind Werte über 1 normal (Anfangsfeld, feine
          Netze, hohe Geschwindigkeiten)."""
        c = self.continuity_local
        if any(not math.isfinite(x) or x > DIVERGENCE_HARD for x in c[-5:]):
            return True
        if len(c) < DIVERGENCE_STARTUP:
            return False
        window = c[-DIVERGENCE_WINDOW:]
        best = min(c[:-DIVERGENCE_WINDOW] or [math.inf])
        return min(window) > max(DIVERGENCE_CONTINUITY, 10 * best)

    def stagnated(self, window: int = 300, improvement: float = 0.2) -> bool:
        """Keine Residuenkurve hat sich über ``window`` Iterationen um mehr als
        ``improvement`` (relativ) verbessert."""
        if not self.residuals or self.converged:
            return False
        for values in self.residuals.values():
            if len(values) < 2 * window:
                return False
            recent = min(values[-window:])
            before = min(values[-2 * window:-window])
            if recent < (1.0 - improvement) * before:
                return False
        return True

    @property
    def iterations(self) -> int:
        return len(self.times)

    def final_residuals(self) -> dict[str, float]:
        return {k: v[-1] for k, v in self.residuals.items() if v}

    @property
    def status(self) -> str:
        if self.fatal_error:
            return "failed"
        if self.diverged:
            return "diverged"
        if self.converged:
            return "converged"
        if self.ended:
            return "max_iterations"
        return "running"


def parse_log(path: Path) -> SolverLog:
    log = SolverLog()
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            log.feed(line)
    return log
