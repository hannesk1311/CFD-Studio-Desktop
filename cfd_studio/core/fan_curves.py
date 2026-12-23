"""Lüfter- und Pumpenkennlinien sowie der Widerstand einer Lochplatte als Kennlinie.

Eine Kennlinie ist eine Liste ``[[Volumenstrom m³/s, Δp Pa], …]``. Die Beispiele sind typische Verläufe zum
Ausprobieren, keine Herstellerdaten."""

from __future__ import annotations

import math


def _curve(q_max_m3h: float, dp_max: float, shape: float = 2.0, points: int = 6) -> list[list[float]]:
    q_max = q_max_m3h / 3600.0
    return [[round(q_max * i / (points - 1), 8), round(dp_max * (1.0 - (i / (points - 1)) ** shape), 3)]
            for i in range(points)]


FAN_PRESETS: dict[str, list[list[float]]] = {
    "Beispiel: Axiallüfter 80 mm (50 m³/h, 30 Pa)": _curve(50, 30, 1.6),
    "Beispiel: Axiallüfter 120 mm (170 m³/h, 60 Pa)": _curve(170, 60, 1.6),
    "Beispiel: Radialgebläse klein (120 m³/h, 500 Pa)": _curve(120, 500),
    "Beispiel: Radialgebläse groß (800 m³/h, 1500 Pa)": _curve(800, 1500),
    "Beispiel: Umwälzpumpe Wasser (3 m³/h, 40 kPa)": _curve(3, 40000),
}


def curve_problem(curve) -> str:
    """Leer, wenn die Kennlinie brauchbar ist, sonst der Grund."""
    try:
        pts = [(float(q), float(dp)) for q, dp in curve or []]
    except (TypeError, ValueError):
        return "Kennlinie: je Zeile Volumenstrom und Druckerhöhung eingeben"
    if len(pts) < 2:
        return "Kennlinie: mindestens zwei Punkte"
    if not all(math.isfinite(v) for p in pts for v in p) or pts[0][0] < 0:
        return "Kennlinie: nur endliche Werte, Volumenstrom ab null"
    if any(b[0] <= a[0] for a, b in zip(pts, pts[1:])):
        return "Kennlinie: der Volumenstrom muss von Zeile zu Zeile steigen"
    if max(dp for _, dp in pts) <= 0:
        return "Kennlinie: irgendwo muss die Druckerhöhung größer als null sein"
    return ""


def perforated_curve(zeta: float, rho: float, area: float, q_max: float, points: int = 40) -> list[list[float]]:
    """Lochplatte oder Gitter mit Widerstandsbeiwert ζ (bezogen auf die Öffnungsfläche) als negative Kennlinie
    Δp = −ζ·ρ/2·(Q/A)². Die Punkte liegen am Anfang dichter; dazwischen wird linear interpoliert."""
    out = []
    for i in range(points):
        q = q_max * (i / (points - 1)) ** 2
        out.append([q, -zeta * 0.5 * rho * (q / area) ** 2])
    return out
