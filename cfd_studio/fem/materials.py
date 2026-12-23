"""Mechanische Werkstoffwerte (Richtwerte) für die Festigkeitsrechnung.

Schlüssel wie in ``cht_case.SOLID_MATERIALS``. Werte: E-Modul [MPa], Querkontraktion [-],
Wärmeausdehnung [1/K], Dehngrenze Rp0,2 bei 20 °C [MPa]. Für höhere Temperaturen fällt die
Dehngrenze – ``yield_at`` liefert eine grobe Abminderung (nur zur Einordnung, kein Nachweis).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MechMaterial:
    name: str
    youngs: float           # MPa
    poisson: float
    expansion: float        # 1/K
    yield_20: float         # MPa, Rp0,2 bei 20 °C
    # (Temperatur °C, Faktor auf Rp0,2) – linear interpoliert
    yield_factors: tuple[tuple[float, float], ...] = ((20.0, 1.0),)


MECH_MATERIALS: dict[str, MechMaterial] = {
    "steel": MechMaterial("Stahl (unlegiert, S235)", 210000.0, 0.30, 12.0e-6, 235.0,
                          ((20, 1.0), (200, 0.80), (300, 0.70), (400, 0.60), (500, 0.45))),
    "stainless": MechMaterial("Edelstahl 1.4301", 200000.0, 0.30, 16.5e-6, 210.0,
                              ((20, 1.0), (200, 0.65), (300, 0.57), (400, 0.52), (500, 0.48))),
    "aluminium": MechMaterial("Aluminium 6063 T6", 69000.0, 0.33, 23.4e-6, 170.0,
                              ((20, 1.0), (100, 0.95), (150, 0.80), (200, 0.55), (250, 0.30), (300, 0.15))),
    "aluminium_cast": MechMaterial("Aluminiumguss", 70000.0, 0.33, 21.0e-6, 140.0,
                                   ((20, 1.0), (150, 0.85), (200, 0.65), (250, 0.45), (300, 0.30))),
    "copper": MechMaterial("Kupfer", 117000.0, 0.34, 16.8e-6, 70.0, ((20, 1.0), (200, 0.85), (300, 0.75))),
    "brass": MechMaterial("Messing", 100000.0, 0.34, 19.0e-6, 200.0, ((20, 1.0), (200, 0.85), (300, 0.70))),
    "cast_iron": MechMaterial("Grauguss", 110000.0, 0.26, 10.5e-6, 150.0, ((20, 1.0), (300, 0.85), (400, 0.75))),
    "plastic": MechMaterial("Kunststoff (PA)", 3000.0, 0.39, 80.0e-6, 60.0, ((20, 1.0), (80, 0.5), (120, 0.25))),
    "gasket": MechMaterial("Dichtung / Dämmstoff (weich)", 500.0, 0.30, 10.0e-6, 20.0, ((20, 1.0),)),
    # Wärmeeinflusszone (WEZ) neben einer Schweißnaht: die Aushärtung von 6063 T6 geht verloren,
    # Rp0,2 ≈ 65 MPa (DIN 4113-2 / EN 1999-1-1, t ≤ 25 mm). Die Abminderung mit der Temperatur
    # ist schwächer als bei T6 (die Ausscheidungen fehlen dort schon) – grober Richtwert.
    "aluminium_haz": MechMaterial("Aluminium 6063 – Wärmeeinflusszone der Schweißnaht", 69000.0, 0.33, 23.4e-6,
                                  65.0, ((20, 1.0), (100, 1.0), (150, 0.90), (200, 0.75), (250, 0.55),
                                         (300, 0.40))),
}

DEFAULT_KEY = "steel"

# Werkstoff → Werkstoff der Wärmeeinflusszone an einer Schweißnaht (nur aushärtbares Aluminium
# verliert dort deutlich Festigkeit; Stahl und Edelstahl hier ohne Abminderung)
HAZ_OF = {"aluminium": "aluminium_haz"}
# Breite der Wärmeeinflusszone je Seite der Naht (EN 1999-1-1, 6.1.6.3: MIG-Schweißen, Wand ≤ 6 mm:
# 20 mm; dickere Wände bzw. WIG bis 30–40 mm)
HAZ_WIDTH_MM = 20.0


def key_of(m: MechMaterial) -> str | None:
    return next((k for k, v in MECH_MATERIALS.items() if v == m), None)


def haz_material(m: MechMaterial) -> MechMaterial | None:
    """Werkstoff der Wärmeeinflusszone, wenn ``m`` dort Festigkeit verliert, sonst None."""
    k = HAZ_OF.get(key_of(m) or "")
    return MECH_MATERIALS[k] if k else None


def mech(key: str) -> MechMaterial:
    """Werkstoff zu einem Schlüssel; unbekannte (Dichtungen, eigene) → Stahl als Platzhalter."""
    return MECH_MATERIALS.get(key, MECH_MATERIALS[DEFAULT_KEY])


def yield_at(m: MechMaterial, t: float) -> float:
    """Dehngrenze bei Temperatur ``t`` (°C), linear zwischen den Stützstellen."""
    pts = sorted(m.yield_factors)
    if t <= pts[0][0]:
        return m.yield_20 * pts[0][1]
    for (t0, f0), (t1, f1) in zip(pts, pts[1:]):
        if t <= t1:
            return m.yield_20 * (f0 + (f1 - f0) * (t - t0) / (t1 - t0))
    return m.yield_20 * pts[-1][1]
