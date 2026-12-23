"""Stoffdaten für Newtonsche Fluide.

Wasser und Luft werden aus Temperatur (und bei Luft Druck) berechnet:

* **Wasser** (0–100 °C, 1 bar): Dichte nach Kell (1975), Viskosität nach
  Vogel (A·10^(B/(T−C))). Abweichung zu IAPWS < 0,1 % bzw. < 2 %.
* **Luft** (−50–400 °C): ideales Gas ρ = p/(R·T) mit R = 287,05 J/(kg·K),
  Viskosität nach Sutherland, Schallgeschwindigkeit a = √(κ·R·T), κ = 1,4.

Die Rechnung selbst ist inkompressibel mit konstanten Stoffwerten. Für Gase
gilt das nur bei kleiner Machzahl (Ma < 0,3) und kleinem Druckverlust
gegenüber dem Absolutdruck; beides wird geprüft.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

R_AIR = 287.05          # J/(kg·K)
KAPPA_AIR = 1.4
P_ATM = 101_325.0       # Pa


@dataclass(frozen=True)
class Fluid:
    """Newtonsches Fluid mit konstanten Stoffwerten.

    Attribute:
        name: Anzeigename.
        density: Dichte ρ in kg/m³.
        dynamic_viscosity: Dynamische Viskosität μ in Pa·s.
        kind: ``liquid`` oder ``gas``.
        temperature: Temperatur in °C (nur informativ / zur Herkunft der Werte).
        pressure: Absolutdruck in Pa (bei Gasen maßgeblich für die Dichte).
        speed_of_sound: Schallgeschwindigkeit in m/s (für die Machzahl).
    """

    name: str
    density: float
    dynamic_viscosity: float
    kind: str = "liquid"
    temperature: float | None = None
    pressure: float | None = None
    speed_of_sound: float | None = None
    cp: float | None = None               # spezifische Wärmekapazität J/(kg·K)
    conductivity: float | None = None     # Wärmeleitfähigkeit W/(m·K)

    def __post_init__(self) -> None:
        if self.density <= 0:
            raise ValueError(f"Dichte muss positiv sein, erhalten: {self.density}")
        if self.dynamic_viscosity <= 0:
            raise ValueError(
                f"Dynamische Viskosität muss positiv sein, erhalten: {self.dynamic_viscosity}"
            )
        if self.kind not in ("liquid", "gas"):
            raise ValueError(f"Unbekannte Stoffart '{self.kind}'")

    @property
    def kinematic_viscosity(self) -> float:
        """Kinematische Viskosität ν = μ/ρ in m²/s."""
        return self.dynamic_viscosity / self.density

    @property
    def is_gas(self) -> bool:
        return self.kind == "gas"

    @property
    def has_thermal_data(self) -> bool:
        return self.cp is not None and self.conductivity is not None

    @property
    def prandtl(self) -> float:
        """Pr = μ·c_p/λ"""
        if not self.has_thermal_data:
            raise ValueError(f"{self.name}: keine Wärmestoffwerte (c_p, λ)")
        return self.dynamic_viscosity * self.cp / self.conductivity

    def to_dict(self) -> dict:
        d = {"name": self.name, "density": self.density, "dynamic_viscosity": self.dynamic_viscosity,
             "kind": self.kind}
        for key in ("temperature", "pressure", "speed_of_sound", "cp", "conductivity"):
            value = getattr(self, key)
            if value is not None:
                d[key] = value
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "Fluid":
        opt = {k: float(data[k]) for k in ("temperature", "pressure", "speed_of_sound", "cp", "conductivity")
               if data.get(k) is not None}
        return cls(name=str(data["name"]), density=float(data["density"]),
                   dynamic_viscosity=float(data["dynamic_viscosity"]),
                   kind=str(data.get("kind", "liquid")), **opt)


# Tabellenwerte (VDI-Wärmeatlas, gerundet), Temperatur in °C
_WATER_CP = ((0, 4217), (20, 4182), (40, 4179), (60, 4185), (80, 4197), (100, 4216))
_WATER_K = ((0, 0.561), (20, 0.598), (40, 0.631), (60, 0.654), (80, 0.670), (100, 0.679))
_AIR_CP = ((-50, 1006), (0, 1006), (100, 1009), (200, 1026), (300, 1045), (400, 1069))
_AIR_K = ((-50, 0.0204), (0, 0.0243), (20, 0.0257), (100, 0.0314), (200, 0.0386), (300, 0.0454),
          (400, 0.0515))


def _interp(t: float, table) -> float:
    xs, ys = zip(*table)
    if t <= xs[0]:
        return float(ys[0])
    for (x0, y0), (x1, y1) in zip(table, table[1:]):
        if t <= x1:
            return float(y0 + (t - x0) / (x1 - x0) * (y1 - y0))
    return float(ys[-1])


def water(temperature_c: float = 20.0) -> Fluid:
    """Wasser bei 1 bar, 0–100 °C."""
    t = float(temperature_c)
    if not 0.0 <= t <= 100.0:
        raise ValueError("Wasser: Temperatur 0 … 100 °C")
    # Kell-Gleichung (vereinfachte Form nach Jones & Harris), kg/m³
    rho = 1000.0 * (1.0 - (t + 288.9414) / (508929.2 * (t + 68.12963)) * (t - 3.9863) ** 2)
    mu = 2.414e-5 * 10.0 ** (247.8 / (t + 273.15 - 140.0))
    return Fluid(f"Wasser ({t:g} °C)", rho, mu, "liquid", temperature=t, pressure=P_ATM,
                 speed_of_sound=1482.0, cp=_interp(t, _WATER_CP), conductivity=_interp(t, _WATER_K))


def air(temperature_c: float = 20.0, pressure_pa: float = P_ATM) -> Fluid:
    """Trockene Luft als ideales Gas."""
    t = float(temperature_c)
    if not -50.0 <= t <= 400.0:
        raise ValueError("Luft: Temperatur −50 … 400 °C")
    if pressure_pa <= 0:
        raise ValueError("Luft: Druck muss positiv sein")
    tk = t + 273.15
    rho = pressure_pa / (R_AIR * tk)
    mu = 1.716e-5 * (tk / 273.15) ** 1.5 * (273.15 + 110.4) / (tk + 110.4)
    a = math.sqrt(KAPPA_AIR * R_AIR * tk)
    return Fluid(f"Luft ({t:g} °C, {pressure_pa / 1e5:.4g} bar)", rho, mu, "gas",
                 temperature=t, pressure=float(pressure_pa), speed_of_sound=a,
                 cp=_interp(t, _AIR_CP), conductivity=_interp(t, _AIR_K))


WATER_20C = water(20.0)
AIR_20C = air(20.0)

LIBRARY: dict[str, Fluid] = {
    "water_20C": WATER_20C,
    "air_20C": AIR_20C,
}


def get_fluid(key: str) -> Fluid:
    """Fluid aus der Bibliothek holen; unbekannte Schlüssel lösen KeyError aus."""
    try:
        return LIBRARY[key]
    except KeyError:
        known = ", ".join(sorted(LIBRARY))
        raise KeyError(f"Unbekanntes Fluid '{key}'. Verfügbar: {known}") from None
