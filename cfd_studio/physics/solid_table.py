"""Temperaturabhängige Stoffwerte von Festkörpern aus einer Tabelle.

Zeilen ``[T °C, λ W/(m·K), c_p J/(kg·K)]``, aufsteigend nach T. Dazwischen linear interpoliert, außerhalb
am Rand festgehalten. Die Dichte bleibt konstant (Änderung über einige hundert K: unter 2 %).
Die stationäre Rechnung nutzt nur λ(T); c_p steht für instationäre Auswertungen und zur Dokumentation bereit.
"""

from __future__ import annotations

import numpy as np

COLUMNS = ("T [°C]", "λ [W/(m·K)]", "c_p [J/(kg·K)]")


def clean(table) -> list[list[float]]:
    """Tabelle prüfen, nach T sortieren. ValueError mit lesbarer Meldung bei Fehlern."""
    rows = []
    for r in table or []:
        try:
            row = [float(x) for x in r]
        except (TypeError, ValueError):
            raise ValueError("Tabelle enthält einen Wert, der keine Zahl ist") from None
        if len(row) != 3:
            raise ValueError("Jede Zeile braucht 3 Werte: T, λ, c_p")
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


def t_range(table) -> tuple[float, float]:
    a = np.asarray(table, dtype=float)
    return float(a[0, 0]), float(a[-1, 0])


def properties(table, t):
    """(λ, c_p) bei Temperatur ``t`` (°C, Zahl oder Feld); außerhalb am Rand festgehalten."""
    a = np.asarray(table, dtype=float)
    t = np.asarray(t, dtype=float)
    out = tuple(np.interp(t, a[:, 0], a[:, j]) for j in (1, 2))
    return tuple(float(v) if v.ndim == 0 else v for v in out)


def conductivity(table, t):
    return properties(table, t)[0]
