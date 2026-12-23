"""Abgaszusammensetzung und Wasserdampf-Taupunkt aus Brennstoff und Luftzahl λ.

Vollständige Verbrennung von CₓHᵧOᵤSᵥ (Massenanteile c, h, o, s) mit Feuchte w:
O₂-Bedarf (mol/kg) = c/12,011 + h/4,032 + s/32,06 − o/32,00;
Verbrennungsluft = λ·O₂-Bedarf/0,2095, darin 1,2 mol-% Wasserdampf (≈ 20 °C, 50 % r. F.).
Abgas: CO₂, H₂O (aus H, Brennstofffeuchte, Luftfeuchte), SO₂, N₂, Rest-O₂.

Taupunkt = Siedetemperatur bei Wasserdampf-Partialdruck x_H₂O·p. Bei schwefelhaltigen
Brennstoffen liegt der Säuretaupunkt (H₂SO₄) deutlich höher (etwa 110–150 °C); er wird
hier nur als Hinweis genannt.
"""

from __future__ import annotations

from dataclasses import dataclass

# Schlüssel → (Bezeichnung, c, h, o, s, Feuchte w) als Massenanteile (Richtwerte)
FUELS: dict[str, tuple[str, float, float, float, float, float]] = {
    "natural_gas": ("Erdgas H", 0.735, 0.240, 0.0, 0.0, 0.0),
    "propane": ("Flüssiggas (Propan)", 0.818, 0.182, 0.0, 0.0, 0.0),
    "heating_oil": ("Heizöl EL", 0.860, 0.135, 0.0, 0.001, 0.0),
    "diesel": ("Diesel", 0.862, 0.136, 0.0, 0.00001, 0.0),
    "petrol": ("Benzin", 0.855, 0.145, 0.0, 0.00001, 0.0),
    "wood": ("Holz (15 % Feuchte)", 0.425, 0.051, 0.366, 0.0, 0.15),
    "pellets": ("Holzpellets (8 % Feuchte)", 0.460, 0.055, 0.395, 0.0002, 0.08),
}
CUSTOM = "custom"                 # Wasserdampfanteil direkt vorgegeben
# Abgase der Werkstoffdatenbank: Schlüssel → (Brennstoff, Luftzahl). Gerechnet wird mit der Zusammensetzung.
EXHAUST_MEDIA: dict[str, tuple[str, float]] = {
    "abgas_erdgas_100": ("natural_gas", 1.0),
    "abgas_erdgas_120": ("natural_gas", 1.2),
    "abgas_erdgas_150": ("natural_gas", 1.5),
}
AIR_H2O = 0.012                   # Stoffmengenanteil Wasserdampf in der Verbrennungsluft


@dataclass(frozen=True)
class FlueGas:
    x_h2o: float                  # Stoffmengenanteile
    x_co2: float
    x_o2: float
    x_so2: float
    molar_mass: float             # g/mol
    dew_point: float              # °C (Wasserdampf)
    acid_dew_point_note: str = ""


def flue_gas(fuel: str, air_ratio: float = 1.2, p_abs: float = 101325.0, water_fraction: float = 0.0) -> FlueGas:
    """Abgaszusammensetzung und Taupunkt; ``fuel = "custom"``: nur ``water_fraction`` (0…1)."""
    from cfd_studio.postprocessing.cht_results import saturation_temperature

    if fuel == CUSTOM:
        x = min(max(water_fraction, 0.0), 0.99)
        return FlueGas(x, 0.0, 0.0, 0.0, 28.96 * (1 - x) + 18.015 * x,
                       saturation_temperature(x * p_abs) if x > 0 else float("-inf"))
    _, c, h, o, s, w = FUELS[fuel]
    lam = max(air_ratio, 1.0)
    o2_need = c / 12.011 + h / 4.032 + s / 32.06 - o / 32.00          # mol/kg Brennstoff
    dry_air = lam * o2_need / 0.2095
    air_total = dry_air / (1.0 - AIR_H2O)
    n = {"CO2": c / 12.011, "H2O": h / 2.016 + w / 18.015 + air_total * AIR_H2O, "SO2": s / 32.06,
         "N2": 0.7905 * dry_air, "O2": (lam - 1.0) * o2_need}
    total = sum(n.values())
    mm = {"CO2": 44.01, "H2O": 18.015, "SO2": 64.07, "N2": 28.01, "O2": 32.00}
    x = {k: v / total for k, v in n.items()}
    note = ""
    if s > 1e-4:
        note = ("Schwefelhaltiger Brennstoff: Säuretaupunkt (H₂SO₄) etwa 110–150 °C – "
                "Wände darunter korrodieren auch ohne sichtbares Kondensat.")
    return FlueGas(x["H2O"], x["CO2"], x["O2"], x["SO2"], sum(x[k] * mm[k] for k in x),
                   saturation_temperature(x["H2O"] * p_abs), note)


# Molare Wärmekapazität c_p in J/(mol·K) bei 300 … 900 K (NIST-JANAF, gerundet)
_T_TAB = (300.0, 400.0, 500.0, 600.0, 700.0, 800.0, 900.0)
_CP_MOL = {
    "N2": (29.12, 29.25, 29.58, 30.11, 30.75, 31.43, 32.09),
    "O2": (29.39, 30.11, 31.09, 32.09, 32.98, 33.74, 34.36),
    "CO2": (37.22, 41.33, 44.63, 47.32, 49.56, 51.43, 53.00),
    "H2O": (33.60, 34.26, 35.22, 36.32, 37.50, 38.70, 39.92),
}
_MOLAR = {"N2": 28.013, "O2": 31.999, "CO2": 44.010, "H2O": 18.015}


def flue_cp(t_celsius: float, gas: FlueGas) -> float:
    """Spezifische Wärmekapazität des Abgases in J/(kg·K) bei ``t_celsius``: mit Cantera (−50 … 1000 °C), sonst
    aus der Tabelle (Mischung idealer Gase, 27 … 627 °C, darüber festgehalten)."""
    from cfd_studio.physics import flue_cantera

    if flue_cantera.available():
        return flue_cantera.cp(gas, t_celsius)
    return flue_cp_table(t_celsius, gas)


def flue_cp_table(t_celsius: float, gas: FlueGas) -> float:
    """c_p aus der JANAF-Tabelle (Rückfall ohne Cantera)."""
    import numpy as np

    tk = min(max(t_celsius + 273.15, _T_TAB[0]), _T_TAB[-1])
    x = {"CO2": gas.x_co2, "H2O": gas.x_h2o, "O2": gas.x_o2}
    x["N2"] = max(1.0 - sum(x.values()) - gas.x_so2, 0.0)
    cp_mol = sum(x[k] * float(np.interp(tk, _T_TAB, _CP_MOL[k])) for k in x)
    m = sum(x[k] * _MOLAR[k] for k in x)
    return cp_mol / m * 1000.0


__all__ = ["FUELS", "CUSTOM", "FlueGas", "flue_gas", "flue_cp", "flue_cp_table"]
