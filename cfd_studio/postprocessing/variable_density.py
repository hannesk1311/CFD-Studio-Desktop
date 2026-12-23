"""Druckverlust eines Gases mit temperaturabhängiger Dichte (CFD-Studio-Löser).

Der CFD-Studio-Löser rechnet die Strömung inkompressibel mit der Dichte ρ₀ bei der mittleren
Temperatur. Kühlt ein Gas stark ab (z. B. 320 → 90 °C, Dichte ×1,6), ändern sich Geschwindigkeit
und Reibung entlang des Wegs. Statt die Strömung mit ρ(T) neu zu rechnen, wird der Druckverlust
aus der vorhandenen Lösung und dem Temperaturfeld der Energierechnung korrigiert:

**Reibung.** Bei gleichem Massenstrom ist die Geschwindigkeit u = u₀·ρ₀/ρ. Die Verlustleistung je
Volumen ρ·ε wächst mit ρ·u³ ∝ (ρ₀/ρ)², der Volumenstrom mit ρ₀/ρ. Der Beitrag einer Zelle zum
Totaldruckverlust ist daher ihr Anteil an der Dissipation der inkompressiblen Lösung mal ρ₀/ρ,
dazu die Reynoldszahl-Abhängigkeit der Reibung (turbulent λ ∝ Re^-0,25 ∝ μ^0,25 bei festem
Massenstrom, laminar ∝ μ):

    Δp_t = Δp_t,0 · Σ wᵢ · (ρ₀/ρᵢ) · (μᵢ/μ₀)^n,     wᵢ = εᵢ·Vᵢ / Σ ε·V

mit der Dissipation ε = β*·k·ω des k-ω-Modells (laminar: gleiche Gewichte je Volumen).

**Beschleunigung.** Ein Gas, das sich abkühlt, wird langsamer – der statische Druck steigt dadurch
(Impulssatz, eindimensional mit dem Massenstrom ṁ und den Öffnungsflächen A). Korrigiert wird nur
der Unterschied zur inkompressiblen Lösung, deren Geschwindigkeitsprofile an den Öffnungen bleiben:

    Δp_stat = Δp_stat,0 + (Δp_t − Δp_t,0) + ṁ²·[1/(ρ_aus·A_aus²) − 1/(ρ_ein·A_ein²)]
                                          − ṁ²/ρ₀·(1/A_aus² − 1/A_ein²)

Bei konstanter Dichte verschwindet die Korrektur, bei konstantem Querschnitt ist der Zusatz der
Impulssatz ṁ²/A²·(1/ρ_aus − 1/ρ_ein).

Grenzen: Die Strömungsform (Ablösungen, Wirbel) bleibt die der inkompressiblen Lösung. Das ist bei
Machzahlen weit unter 0,3 eine gute Näherung; maßgeblich bleibt bei großen Dichteänderungen der
OpenFOAM-Löser.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

BETA_STAR = 0.09
EXP_TURBULENT = 0.25
EXP_LAMINAR = 1.0


def correction(t_cells: np.ndarray, volumes: np.ndarray, t_ref: float, density, viscosity,
               k: np.ndarray | None = None, omega: np.ndarray | None = None, turbulent: bool = True) -> dict:
    """Faktor für den Reibungsdruckverlust. ``density(T)``, ``viscosity(T)`` (dynamisch) mit T in °C."""
    t = np.asarray(t_cells, dtype=float)
    vol = np.asarray(volumes, dtype=float)
    if k is not None and omega is not None and len(k) == len(t) and len(omega) == len(t):
        w = BETA_STAR * np.clip(np.asarray(k, float), 0.0, None) * np.clip(np.asarray(omega, float), 0.0, None) * vol
    else:
        w = vol.copy()
    if not np.isfinite(w).all() or w.sum() <= 0:
        w = vol.copy()
    w = w / w.sum()
    rho0, mu0 = float(density(t_ref)), float(viscosity(t_ref))
    rho = np.asarray(density(t), dtype=float)
    mu = np.asarray(viscosity(t), dtype=float)
    n = EXP_TURBULENT if turbulent else EXP_LAMINAR
    dens = float(np.sum(w * rho0 / rho))
    visc = float(np.sum(w * rho0 / rho * (mu / mu0) ** n)) / dens
    return {"factor": dens * visc, "density_factor": dens, "viscosity_factor": visc}


def momentum_term(m_dot: float, a_in: float, a_out: float, rho_in: float, rho_out: float, rho0: float) -> float:
    """Zusätzlicher statischer Druckunterschied durch die Dichteänderung (Impulssatz) gegenüber der
    inkompressiblen Lösung mit ρ₀, Pa (negativ = Druckrückgewinn beim Abkühlen)."""
    m2 = m_dot * m_dot
    return (m2 * (1.0 / (rho_out * a_out ** 2) - 1.0 / (rho_in * a_in ** 2))
            - m2 / rho0 * (1.0 / a_out ** 2 - 1.0 / a_in ** 2))


def corrected_pressure_drop(dp_total0: float, dp_static0: float, m_dot: float, a_in: float, a_out: float,
                            t_in: float, t_out: float, t_ref: float, density, corr: dict) -> dict:
    """Δp gesamt/statisch mit ρ(T) aus der inkompressiblen Lösung (Pa)."""
    rho0, rho_in, rho_out = float(density(t_ref)), float(density(t_in)), float(density(t_out))
    dp_t = dp_total0 * corr["factor"]
    acc = momentum_term(m_dot, a_in, a_out, rho_in, rho_out, rho0)
    dp_s = dp_static0 + (dp_t - dp_total0) + acc
    return {"pressure_drop_total": dp_t, "pressure_drop_static": dp_s, "momentum": acc, **corr,
            "rho_in": rho_in, "rho_out": rho_out, "rho_ref": rho0}


def evaluate_case(case_dir: Path, t_ref: float, density, viscosity, dp_total0: float, dp_static0: float, m_dot: float,
                  a_in: float, a_out: float, t_in: float, t_out: float, turbulent: bool = True) -> dict | None:
    """Korrektur aus einem Fluidfall (Netz, k, ω des letzten Zeitordners, T der Energierechnung)."""
    from cfd_studio.solver import foam_io

    case_dir = Path(case_dir)
    if not (math.isfinite(dp_total0) and math.isfinite(dp_static0) and m_dot > 0 and a_in > 0 and a_out > 0):
        return None
    tdir = foam_io.latest_time_dir(case_dir)
    if tdir is None or not (tdir / "T").exists():
        return None
    mesh = foam_io.read_polymesh(case_dir)
    _c, vol = foam_io.cell_geometry(mesh)

    def field(name):
        p = tdir / name
        if not p.exists():
            return None
        v = np.asarray(foam_io.read_field(p).internal, dtype=float)
        return np.full(len(vol), float(v)) if v.ndim == 0 else v
    t = field("T")
    if t is None or len(t) != len(vol):
        return None
    if float(np.nanmean(t)) > 200.0 + max(t_in, t_out):      # Kelvin geschrieben
        t = t - 273.15
    corr = correction(t, vol, t_ref, density, viscosity, field("k"), field("omega"), turbulent)
    return corrected_pressure_drop(dp_total0, dp_static0, m_dot, a_in, a_out, t_in, t_out, t_ref, density, corr)


__all__ = ["correction", "momentum_term", "corrected_pressure_drop", "evaluate_case"]
