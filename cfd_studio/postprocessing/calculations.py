"""Analytische und empirische Referenzwerte für Rohrströmungen.

Alle Funktionen arbeiten in SI-Einheiten. Sie dienen sowohl der
Plausibilitätsprüfung vor einer Rechnung als auch der Validierung danach.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

LAMINAR_LIMIT = 2300.0
TURBULENT_LIMIT = 4000.0


def reynolds_number(velocity: float, diameter: float, kinematic_viscosity: float) -> float:
    """Re = U·D/ν."""
    return velocity * diameter / kinematic_viscosity


def pipe_area(diameter: float) -> float:
    return math.pi * diameter**2 / 4.0


def mean_velocity_from_flow_rate(volumetric_flow_rate: float, diameter: float) -> float:
    return volumetric_flow_rate / pipe_area(diameter)


def friction_factor_laminar(re: float) -> float:
    """Darcy-Reibungsbeiwert für ausgebildete laminare Strömung: f = 64/Re."""
    return 64.0 / re


def friction_factor_colebrook(re: float, relative_roughness: float = 0.0) -> float:
    """Darcy-Reibungsbeiwert nach Colebrook-White (iterativ gelöst).

    Gültig für turbulente Strömung (Re > ~4000). Startwert nach Haaland.
    """
    if re <= 0:
        raise ValueError("Reynolds-Zahl muss positiv sein")
    f = friction_factor_haaland(re, relative_roughness)
    for _ in range(50):
        rhs = -2.0 * math.log10(relative_roughness / 3.7 + 2.51 / (re * math.sqrt(f)))
        f_new = 1.0 / rhs**2
        if abs(f_new - f) < 1e-12:
            return f_new
        f = f_new
    return f


def friction_factor_haaland(re: float, relative_roughness: float = 0.0) -> float:
    """Explizite Näherung nach Haaland (±2 % gegenüber Colebrook)."""
    term = (relative_roughness / 3.7) ** 1.11 + 6.9 / re
    return (-1.8 * math.log10(term)) ** -2


def friction_factor(re: float, relative_roughness: float = 0.0) -> float:
    """Reibungsbeiwert passend zum Strömungsbereich.

    Im Übergangsbereich (2300 < Re < 4000) gibt es keine verlässliche
    Korrelation; die Funktion liefert dort den turbulenten Wert, der Aufrufer
    muss den Bereich selbst über :func:`flow_regime` prüfen.
    """
    if re < LAMINAR_LIMIT:
        return friction_factor_laminar(re)
    return friction_factor_colebrook(re, relative_roughness)


def pressure_drop_darcy(
    friction: float, length: float, diameter: float, density: float, velocity: float
) -> float:
    """Δp = f·(L/D)·ρ·U²/2 in Pa."""
    return friction * (length / diameter) * density * velocity**2 / 2.0


def pressure_drop_hagen_poiseuille(
    dynamic_viscosity: float, length: float, volumetric_flow_rate: float, diameter: float
) -> float:
    """Δp = 128·μ·L·Q/(π·D⁴) in Pa (ausgebildete laminare Strömung)."""
    return 128.0 * dynamic_viscosity * length * volumetric_flow_rate / (math.pi * diameter**4)


def flow_regime(re: float) -> str:
    """'laminar', 'transitional' oder 'turbulent'."""
    if re < LAMINAR_LIMIT:
        return "laminar"
    if re < TURBULENT_LIMIT:
        return "transitional"
    return "turbulent"


def entrance_length(re: float, diameter: float) -> float:
    """Hydrodynamische Einlauflänge.

    Laminar: L ≈ 0,05·Re·D. Turbulent: L ≈ 4,4·Re^(1/6)·D.
    """
    if re < LAMINAR_LIMIT:
        return 0.05 * re * diameter
    return 4.4 * re ** (1.0 / 6.0) * diameter


def friction_velocity(velocity: float, friction: float) -> float:
    """u_τ = U·sqrt(f/8)."""
    return velocity * math.sqrt(friction / 8.0)


def first_cell_height_for_yplus(
    target_yplus: float, velocity: float, friction: float, kinematic_viscosity: float
) -> float:
    """Wandabstand der ersten Zellmitte für ein gewünschtes y+.

    Liefert die Höhe der gesamten ersten Zelle (2× Abstand der Zellmitte).
    """
    u_tau = friction_velocity(velocity, friction)
    return 2.0 * target_yplus * kinematic_viscosity / u_tau


def yplus_of_first_cell(
    cell_height: float, velocity: float, friction: float, kinematic_viscosity: float
) -> float:
    """y+ der ersten Zellmitte bei gegebener Zellhöhe."""
    u_tau = friction_velocity(velocity, friction)
    return 0.5 * cell_height * u_tau / kinematic_viscosity


@dataclass(frozen=True)
class GCIResult:
    """Ergebnis einer Netzkonvergenzstudie nach Roache/Celik (2008).

    Attribute:
        observed_order: Beobachtete Konvergenzordnung p.
        extrapolated: Richardson-extrapolierter Wert.
        gci_fine: GCI des feinsten Netzes (relativ, z. B. 0,02 = 2 %).
        gci_medium: GCI des mittleren Netzes.
        asymptotic_ratio: ≈ 1 bedeutet asymptotischen Bereich.
        monotonic: False bei oszillierender Konvergenz (GCI dann unsicher).
        divergent: True, wenn sich die Lösung bei Verfeinerung monoton *stärker*
            ändert (|ε21| ≥ |ε32| bei gleichem Vorzeichen). Die Formel nach Celik
            verwendet Beträge und würde dann eine scheinbar hohe Ordnung und
            einen winzigen GCI liefern – das Ergebnis ist in diesem Fall
            netzabhängig, nicht konvergiert.
    """

    observed_order: float
    extrapolated: float
    gci_fine: float
    gci_medium: float
    asymptotic_ratio: float
    monotonic: bool
    divergent: bool = False


def grid_convergence_index(
    phi_fine: float,
    phi_medium: float,
    phi_coarse: float,
    ratio_fine_medium: float,
    ratio_medium_coarse: float,
    safety_factor: float = 1.25,
) -> GCIResult:
    """GCI-Methode für drei systematisch verfeinerte Netze.

    Die Verfeinerungsfaktoren r = h_grob/h_fein sollten ≥ 1,3 sein.
    Implementiert nach Celik et al., J. Fluids Eng. 130 (2008) 078001.
    """
    r21, r32 = ratio_fine_medium, ratio_medium_coarse
    if r21 <= 1.0 or r32 <= 1.0:
        raise ValueError("Verfeinerungsfaktoren müssen > 1 sein")
    e21 = phi_medium - phi_fine
    e32 = phi_coarse - phi_medium
    if e21 == 0 or e32 == 0:
        raise ValueError("Identische Lösungen – GCI nicht bestimmbar")
    monotonic = (e32 / e21) > 0
    s = math.copysign(1.0, e32 / e21)

    # Fixpunktiteration für p (bei r21 == r32 sofort exakt).
    p = abs(math.log(abs(e32 / e21))) / math.log(r21)
    for _ in range(100):
        q = math.log((r21**p - s) / (r32**p - s))
        p_new = abs(math.log(abs(e32 / e21)) + q) / math.log(r21)
        if abs(p_new - p) < 1e-10:
            p = p_new
            break
        p = p_new

    extrapolated = (r21**p * phi_fine - phi_medium) / (r21**p - 1.0)
    ea21 = abs((phi_fine - phi_medium) / phi_fine)
    ea32 = abs((phi_medium - phi_coarse) / phi_medium)
    gci_fine = safety_factor * ea21 / (r21**p - 1.0)
    gci_medium = safety_factor * ea32 / (r32**p - 1.0)
    asymptotic = gci_medium / (r21**p * gci_fine) if gci_fine > 0 else float("nan")
    # Vorzeichenbehaftete Startschätzung: ≤ 0 heißt, die Änderung wächst bei Verfeinerung
    divergent = monotonic and math.log(abs(e32 / e21)) / math.log(r21) <= 0.0
    return GCIResult(p, extrapolated, gci_fine, gci_medium, asymptotic, monotonic, divergent)


# --------------------------------------------------------------------------
# Rohrbögen
# --------------------------------------------------------------------------

def bend_loss_rennels_hudson(re: float, bend_ratio: float, angle_deg: float = 90.0,
                             relative_roughness: float = 0.0) -> float:
    """Verlustbeiwert eines glatten Rohrbogens nach Rennels & Hudson
    (Pipe Flow, Wiley 2012), bezogen auf ½ρŪ².

    Enthält die Reibung entlang der Bogenlänge und die Zusatzverluste durch
    Sekundärströmung im Nachlauf. ``bend_ratio`` = R_c/D.
    """
    f = friction_factor(re, relative_roughness)
    a = math.radians(angle_deg)
    s = math.sin(a / 2.0)
    return (
        f * a * bend_ratio
        + (0.10 + 2.4 * f) * s
        + 6.6 * f * (math.sqrt(s) + s) / bend_ratio ** (4.0 * a / math.pi)
    )


def bend_loss_idelchik(re: float, bend_ratio: float, angle_deg: float = 90.0) -> float:
    """Verlustbeiwert nach Idelchik (Handbook of Hydraulic Resistance, Diagramm
    6-1) für Re > 2·10⁵ und R_c/D ≥ 1: ζ = A₁·B₁ + Reibung im Bogen.

    Unterhalb Re = 2·10⁵ sieht Idelchik einen Zuschlag vor; der Wert hier ist
    dann eine Untergrenze.
    """
    d = angle_deg
    if d <= 70:
        a1 = 0.9 * math.sin(math.radians(d))
    elif d >= 100:
        a1 = 0.7 + 0.35 * d / 90.0
    else:  # zwischen den Tabellenbereichen linear über den Stützwert 1,0 bei 90°
        lo, hi = (70.0, 0.9 * math.sin(math.radians(70))), (90.0, 1.0)
        if d > 90:
            lo, hi = (90.0, 1.0), (100.0, 0.7 + 0.35 * 100 / 90)
        a1 = lo[1] + (d - lo[0]) / (hi[0] - lo[0]) * (hi[1] - lo[1])
    b1 = 0.21 / math.sqrt(bend_ratio) if bend_ratio >= 1.0 else 0.21 / bend_ratio**2.5
    friction = 0.0175 * friction_factor(re) * d * bend_ratio
    return a1 * b1 + friction


# --------------------------------------------------------------------------
# Wärmeübergang im Rohr
# --------------------------------------------------------------------------

NUSSELT_LAMINAR_WALL_TEMPERATURE = 3.657   # ausgebildet, konstante Wandtemperatur (Graetz)
NUSSELT_LAMINAR_HEAT_FLUX = 4.364          # ausgebildet, konstante Wärmestromdichte


def nusselt_gnielinski(re: float, pr: float, d_over_l: float = 0.0) -> float:
    """Mittlere Nusselt-Zahl turbulent durchströmter glatter Rohre nach
    Gnielinski (VDI-Wärmeatlas, 2300 < Re < 10⁶, 0,1 < Pr < 1000).

    ``d_over_l`` > 0 berücksichtigt den hydrodynamischen und thermischen
    Einlauf mit dem Faktor 1 + (d/L)^(2/3).
    """
    if re <= LAMINAR_LIMIT:
        raise ValueError("Gnielinski gilt nur für turbulente Strömung (Re > 2300)")
    f = (1.8 * math.log10(re) - 1.5) ** -2
    nu = (f / 8) * re * pr / (1 + 12.7 * math.sqrt(f / 8) * (pr ** (2 / 3) - 1))
    return nu * (1 + d_over_l ** (2 / 3))
