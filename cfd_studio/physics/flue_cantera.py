"""Stoffwerte von Abgas aus der Zusammensetzung mit Cantera (−50 … 1000 °C).

Cantera (BSD-Lizenz, cantera.org) rechnet mit der Gasmischung CO₂/H₂O/O₂/N₂ aus Brennstoff und Luftzahl
(:func:`cfd_studio.physics.combustion.flue_gas`): c_p aus den NASA-Polynomen, λ und μ mit der
Mischungsmittelung der kinetischen Gastheorie (Transportmodell „mixture-averaged“). Das ersetzt die
Näherung „Transportwerte wie Luft“ und die c_p-Tabelle, die bei 627 °C endet.

Cantera ist optional: ohne das Paket (:func:`available` = False) bleibt alles beim alten Verhalten
(Luft −50 … 400 °C, c_p aus der Tabelle). Schwefeldioxid (< 0,1 mol-%) kennt der Datensatz gri30 nicht und
bleibt unberücksichtigt; die übrigen Anteile werden neu normiert.
"""
from __future__ import annotations

import threading
from functools import lru_cache

import numpy as np

T_MIN, T_MAX = -50.0, 1000.0           # °C, Gültigkeitsbereich der Nutzung im Programm
_LOCK = threading.Lock()                # Cantera-Objekte sind nicht threadsicher
_SOLUTION = None
_FAILED = False


def _solution():
    global _SOLUTION, _FAILED
    if _SOLUTION is None and not _FAILED:
        try:
            import cantera as ct

            _SOLUTION = ct.Solution("gri30.yaml")
        except Exception:  # noqa: BLE001 – fehlendes Paket, fehlende Datendatei: Rückfall auf die Näherung
            _FAILED = True
    return _SOLUTION


def available() -> bool:
    """True, wenn Cantera installiert und der Datensatz ladbar ist."""
    return _solution() is not None


def mole_fractions(gas) -> dict[str, float]:
    """Stoffmengenanteile für Cantera aus einem :class:`FlueGas` (Rest = N₂, SO₂ weggelassen)."""
    x = {"H2O": max(gas.x_h2o, 0.0), "CO2": max(gas.x_co2, 0.0), "O2": max(gas.x_o2, 0.0)}
    x["N2"] = max(1.0 - sum(x.values()) - max(gas.x_so2, 0.0), 0.0)
    total = sum(x.values())
    return {k: v / total for k, v in x.items() if v > 0}


@lru_cache(maxsize=64)
def _composition_key(x_h2o: float, x_co2: float, x_o2: float, x_so2: float) -> str:
    class _G:                                           # kleine Hülle, damit die Zusammensetzung hashbar bleibt
        pass

    g = _G()
    g.x_h2o, g.x_co2, g.x_o2, g.x_so2 = x_h2o, x_co2, x_o2, x_so2
    return ",".join(f"{k}:{v:.8f}" for k, v in mole_fractions(g).items())


def properties(gas, t_celsius: float, p_abs: float = 101325.0) -> tuple[float, float, float, float]:
    """(c_p [J/(kg·K)], λ [W/(m·K)], μ [Pa·s], ρ [kg/m³]) des Abgases; außerhalb −50 … 1000 °C an der Grenze
    festgehalten. Wirft ``RuntimeError``, wenn Cantera fehlt."""
    sol = _solution()
    if sol is None:
        raise RuntimeError("Cantera ist nicht installiert (pip install cantera).")
    comp = _composition_key(round(gas.x_h2o, 10), round(gas.x_co2, 10), round(gas.x_o2, 10), round(gas.x_so2, 10))
    t = min(max(float(t_celsius), T_MIN), T_MAX) + 273.15
    with _LOCK:
        sol.TPX = t, float(p_abs), comp
        return sol.cp_mass, sol.thermal_conductivity, sol.viscosity, sol.density_mass


def cp(gas, t_celsius: float) -> float:
    """Nur c_p (J/(kg·K))."""
    return properties(gas, t_celsius)[0]


def table(gas, p_abs: float, lo: float = T_MIN, hi: float = T_MAX, n: int = 90) -> tuple[np.ndarray, np.ndarray]:
    """Raster (°C) und Werte (n × 3: c_p, λ, μ) für die lineare Interpolation im Energielöser."""
    grid = np.linspace(lo, hi, n)
    vals = np.array([properties(gas, float(t), p_abs)[:3] for t in grid])
    return grid, vals


@lru_cache(maxsize=64)
def _polynomials(comp: str, p_abs: float, t_lo_k: float, t_hi_k: float, degree: int) -> dict:
    """Fit je Zusammensetzung (``_composition_key``) und Druck; die Werte kommen aus :func:`properties`."""
    parts = [kv.split(":") for kv in comp.split(",")]
    x = {k: float(v) for k, v in parts}

    class _G:                                           # Hülle mit den Anteilen, die ``properties`` erwartet
        x_h2o, x_co2, x_o2, x_so2 = x.get("H2O", 0.0), x.get("CO2", 0.0), x.get("O2", 0.0), 0.0

    def werte(t_kelvin: np.ndarray) -> np.ndarray:
        return np.array([properties(_G, float(t) - 273.15, p_abs)[:3] for t in t_kelvin])    # n × 3: c_p, λ, μ

    t_fit = np.linspace(t_lo_k, t_hi_k, 80)
    y_fit = werte(t_fit)
    t_pruef = np.linspace(273.15, 1273.15, 101)
    y_pruef = werte(t_pruef)
    ergebnis = None
    for grad in range(degree, 8):
        roh = []
        for i in range(3):
            # in skalierter Variablen fitten (stabil), danach in rohe Potenzen von T umrechnen
            poly = np.polynomial.Polynomial.fit(t_fit, y_fit[:, i], grad, domain=[t_lo_k, t_hi_k]).convert()
            roh.append(np.concatenate([poly.coef, np.zeros(8 - len(poly.coef))])[:8])
        fehler = max(float(np.max(np.abs(np.polynomial.polynomial.polyval(t_pruef, c) / y_pruef[:, i] - 1.0)))
                     for i, c in enumerate(roh))
        ergebnis = {"cp": [float(v) for v in roh[0]], "kappa": [float(v) for v in roh[1]],
                    "mu": [float(v) for v in roh[2]], "max_error": fehler, "degree": grad}
        if fehler < 0.01:
            break
    return ergebnis


# Cantera-Werte oberhalb 1000 °C (1273,15 K) sind festgehalten (properties() klemmt); ein höheres Fit-Ende
# ergäbe ein Plateau und das Polynom bräche darüber nach unten weg.
FIT_T_LO_K = 250.0
FIT_T_HI_K = 1273.15


def polynomials(gas, p_abs: float = 101325.0, t_lo_k: float = FIT_T_LO_K, t_hi_k: float = FIT_T_HI_K,
                degree: int = 4) -> dict | None:
    """Temperaturpolynome (T in K, 8 Koeffizienten, a0 zuerst) für OpenFOAM hPolynomial/polynomial.

    Rückgabe {"cp": [...8], "mu": [...8], "kappa": [...8], "max_error": float, "degree": int} oder None ohne
    Cantera; ``degree`` ist der Grad des gewählten Fits. Ein Startgrad über 7 wird auf 7 begrenzt.
    Der Grad steigt von ``degree`` bis höchstens 7, bis die größte relative Abweichung auf 273,15 … 1273,15 K
    unter 1 % liegt; ``max_error`` ist diese Abweichung, mit den rohen Koeffizienten ausgewertet."""
    if not available():
        return None
    comp = _composition_key(round(gas.x_h2o, 10), round(gas.x_co2, 10), round(gas.x_o2, 10), round(gas.x_so2, 10))
    erg = _polynomials(comp, float(p_abs), float(t_lo_k), float(t_hi_k), min(max(int(degree), 1), 7))
    return {k: list(v) if isinstance(v, list) else v for k, v in erg.items()}      # Kopien: der Cache bleibt unverändert
