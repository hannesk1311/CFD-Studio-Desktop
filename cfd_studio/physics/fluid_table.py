"""Temperaturabhängige Stoffwerte aus einer Tabelle (Medien der Datenbank, eigene Medien).

Eine Tabelle ist eine Liste von Zeilen ``[T °C, ρ kg/m³, c_p J/(kg·K), λ W/(m·K), μ Pa·s]``, aufsteigend nach T.
Zwischen den Stützstellen wird linear interpoliert; außerhalb des Bereichs bleibt der Randwert stehen
(:func:`in_range` meldet das). Gase: ρ dient nur der Anzeige – gerechnet wird mit dem idealen Gas beim
tatsächlichen Druck.
"""

from __future__ import annotations

import numpy as np

COLUMNS = ("T [°C]", "ρ [kg/m³]", "c_p [J/(kg·K)]", "λ [W/(m·K)]", "μ [Pa·s]")


def clean(table) -> list[list[float]]:
    """Tabelle prüfen, nach T sortieren. ValueError mit lesbarer Meldung bei Fehlern."""
    rows = []
    for r in table or []:
        try:
            row = [float(x) for x in r]
        except (TypeError, ValueError):
            raise ValueError("Tabelle enthält einen Wert, der keine Zahl ist") from None
        if len(row) != 5:
            raise ValueError("Jede Zeile braucht 5 Werte: T, ρ, c_p, λ, μ")
        if not all(np.isfinite(row)):
            raise ValueError("Tabelle enthält ungültige Werte (nan/inf)")
        if min(row[1:]) <= 0:
            raise ValueError(f"Bei {row[0]:g} °C ist ein Stoffwert nicht positiv")
        rows.append(row)
    rows.sort(key=lambda r: r[0])
    if len(rows) < 2:
        raise ValueError("Mindestens zwei Temperaturstützstellen nötig")
    if any(b[0] - a[0] <= 0 for a, b in zip(rows, rows[1:])):
        raise ValueError("Temperaturen müssen verschieden sein")
    return rows


def _arr(table) -> np.ndarray:
    return np.asarray(table, dtype=float)


def t_range(table) -> tuple[float, float]:
    a = _arr(table)
    return float(a[0, 0]), float(a[-1, 0])


def in_range(table, t: float) -> bool:
    lo, hi = t_range(table)
    return lo <= t <= hi


def properties(table, t):
    """(ρ, c_p, λ, μ) bei Temperatur ``t`` (°C, Zahl oder Feld); außerhalb am Rand festgehalten."""
    a = _arr(table)
    t = np.asarray(t, dtype=float)
    out = tuple(np.interp(t, a[:, 0], a[:, j]) for j in range(1, 5))
    return tuple(float(v) if v.ndim == 0 else v for v in out)


def expansion(table, t: float) -> float:
    """Volumenausdehnungskoeffizient β = −(1/ρ)·dρ/dT in 1/K (für den Auftrieb), zentrale Differenz."""
    a = _arr(table)
    lo, hi = float(a[0, 0]), float(a[-1, 0])
    h = max(0.02 * (hi - lo), 1e-3)
    t0, t1 = max(lo, t - h), min(hi, t + h)
    if t1 <= t0:
        return 5e-4
    r0, r1 = properties(table, t0)[0], properties(table, t1)[0]
    beta = -(r1 - r0) / ((t1 - t0) * max(0.5 * (r0 + r1), 1e-9))
    return float(beta) if beta > 0 else 5e-4
