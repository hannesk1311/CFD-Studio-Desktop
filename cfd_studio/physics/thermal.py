"""Thermische Randbedingungen und Plausibilitätsprüfungen.

Die Wärmeübertragung wird nach der Strömung auf dem eingefrorenen
Geschwindigkeitsfeld berechnet (Einwegkopplung, siehe
:mod:`cfd_studio.solver.energy`). Das ist zulässig, solange

* die Stoffwerte sich über den Temperaturbereich wenig ändern und
* Auftrieb (Naturkonvektion) gegenüber der erzwungenen Strömung klein ist.

Beides wird hier abgeschätzt; das Programm verschweigt keine Grenze.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from cfd_studio.physics.materials import Fluid, _interp
from cfd_studio.physics.models import Issue, Severity

WALL_MODES = ("temperature", "heat_flux", "convection", "adiabatic")
FACE_MODES = ("temperature", "heat_flux", "adiabatic")      # je Wandfläche einstellbar
WALL_MODE_LABELS = {"temperature": "Wandtemperatur", "heat_flux": "Wärmestromdichte",
                    "convection": "Wärmeübergang an Umgebung", "adiabatic": "adiabat"}
G = 9.81
TOL_PROPERTY_DT = 30.0     # K: größere Differenz zur Stoffwert-Temperatur → Warnung
_WATER_BETA = ((0, -0.68e-4), (10, 0.88e-4), (20, 2.07e-4), (40, 3.85e-4), (60, 5.23e-4),
               (80, 6.43e-4), (100, 7.52e-4))
TOL_GAS_DENSITY = 0.10    # Gase: relative Dichteänderung durch Temperatur
TOL_RICHARDSON = 0.1       # Gr/Re² darüber: Auftrieb nicht mehr vernachlässigbar


@dataclass(frozen=True)
class ThermalSettings:
    """Thermische Randbedingungen.

    ``wall_heat_flux`` positiv = Wärme strömt von der Wand ins Fluid (Heizen),
    negativ = Kühlen.
    """

    inlet_temperature: float = 20.0      # °C
    wall_mode: str = "temperature"
    wall_temperature: float = 60.0       # °C
    wall_heat_flux: float = 10_000.0     # W/m²
    ambient_temperature: float = 20.0    # °C (Wärmeübergang an Umgebung)
    external_htc: float = 10.0           # W/(m²·K), äußerer Wärmedurchgang (Wand, Dämmung, Außenseite)
    prandtl_turbulent: float = 0.85
    # abweichende Temperatur je Einlassfläche (STEP-Flächennummer, °C), z. B. Mischen warm/kalt
    inlet_temperatures: tuple[tuple[int, float], ...] = ()
    # abweichende Bedingung je Wandfläche: (STEP-Fläche, temperature|heat_flux|adiabatic, Wert)
    wall_overrides: tuple[tuple[int, str, float], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "inlet_temperatures",
                           tuple(sorted((int(f), float(v)) for f, v in self.inlet_temperatures)))
        object.__setattr__(self, "wall_overrides",
                           tuple(sorted((int(f), str(m), float(v)) for f, m, v in self.wall_overrides)))
        for _, m, _v in self.wall_overrides:
            if m not in FACE_MODES:
                raise ValueError(f"Unbekannte Bedingung je Wandfläche '{m}'")
        if self.wall_mode not in WALL_MODES:
            raise ValueError(f"Unbekannte Wandbedingung '{self.wall_mode}'")
        if self.external_htc <= 0:
            raise ValueError("Äußerer Wärmedurchgangskoeffizient muss positiv sein")
        if not 0.3 <= self.prandtl_turbulent <= 1.5:
            raise ValueError("Turbulente Prandtl-Zahl 0,3 … 1,5")
        if self.inlet_temperature <= -273.15 or self.wall_temperature <= -273.15:
            raise ValueError("Temperatur unter dem absoluten Nullpunkt")

    def temperature_of(self, face: int) -> float:
        """Einlasstemperatur der STEP-Fläche ``face`` (sonst die allgemeine)."""
        return dict(self.inlet_temperatures).get(face, self.inlet_temperature)

    @property
    def transfers_heat(self) -> bool:
        """False nur, wenn alle Wandflächen adiabat sind (reine Mischung)."""
        return self.wall_mode != "adiabatic" or any(m != "adiabatic" for _, m, _v in self.wall_overrides)

    @property
    def boundary_temperatures(self) -> list[float]:
        temps = [self.inlet_temperature] + [v for _, v in self.inlet_temperatures]
        if self.wall_mode == "temperature":
            temps.append(self.wall_temperature)
        elif self.wall_mode == "convection":
            temps.append(self.ambient_temperature)
        temps += [v for _, m, v in self.wall_overrides if m == "temperature"]
        return temps

    def describe(self) -> str:
        if self.wall_mode == "temperature":
            wall = f"Wand {self.wall_temperature:g} °C"
        elif self.wall_mode == "heat_flux":
            wall = f"Wand {self.wall_heat_flux:g} W/m²"
        elif self.wall_mode == "convection":
            wall = f"Umgebung {self.ambient_temperature:g} °C, U = {self.external_htc:g} W/(m²·K)"
        else:
            wall = "Wand adiabat"
        if self.inlet_temperatures:
            inlet = "Einlässe " + ", ".join(f"F{f} {v:g} °C" for f, v in self.inlet_temperatures)
        else:
            inlet = f"Einlass {self.inlet_temperature:g} °C"
        if self.wall_overrides:
            unit = {"temperature": " °C", "heat_flux": " W/m²", "adiabatic": ""}
            wall += "; " + ", ".join(f"F{f} " + ("adiabat" if m == "adiabatic" else f"{v:g}{unit[m]}")
                                     for f, m, v in self.wall_overrides)
        return f"{inlet}, {wall}"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ThermalSettings":
        known = {k: data[k] for k in ("inlet_temperature", "wall_mode", "wall_temperature",
                                      "wall_heat_flux", "prandtl_turbulent", "inlet_temperatures",
                                      "ambient_temperature", "external_htc", "wall_overrides") if k in data}
        return cls(**known)


def expansion_coefficient(fluid: Fluid) -> float | None:
    """Volumenausdehnungskoeffizient β in 1/K (für die Auftriebsabschätzung).

    Gas: ideales Gas β = 1/T. Wasser: Tabellenwerte (VDI-Wärmeatlas) linear
    interpoliert. Sonstige Flüssigkeiten: unbekannt.
    """
    if fluid.is_gas and fluid.temperature is not None:
        return 1.0 / (fluid.temperature + 273.15)
    if fluid.name.startswith("Wasser") and fluid.temperature is not None:
        return max(abs(_interp(fluid.temperature, _WATER_BETA)), 1e-6)
    return None


def richardson(fluid: Fluid, delta_t: float, length: float, velocity: float) -> float | None:
    """Ri = Gr/Re² = g·β·ΔT·L/u² – Verhältnis Auftrieb zu Trägheit."""
    beta = expansion_coefficient(fluid)
    if beta is None or velocity <= 0:
        return None
    return G * beta * abs(delta_t) * length / velocity**2


def check_thermal(fluid: Fluid, thermal: ThermalSettings, length: float = 0.0,
                  velocity: float = 0.0, heat_flux_dt: float | None = None) -> list[Issue]:
    """Prüft, ob die Einwegkopplung mit konstanten Stoffwerten zulässig ist.

    ``heat_flux_dt``: abgeschätzte Temperaturdifferenz bei Wärmestromvorgabe
    (sonst wird die Differenz Wand–Einlass verwendet).
    """
    issues: list[Issue] = []
    if not fluid.has_thermal_data:
        issues.append(Issue(Severity.ERROR, "thermal_properties",
                            f"{fluid.name}: Wärmekapazität c_p und Wärmeleitfähigkeit λ fehlen – "
                            "Wärmeübertragung nicht berechenbar."))
        return issues
    temps = thermal.boundary_temperatures
    # Temperaturen, die das Fluid sicher berührt (die Umgebung liegt hinter dem Wärmedurchgang)
    contact = [thermal.inlet_temperature] + [v for _, v in thermal.inlet_temperatures]
    if thermal.wall_mode == "temperature":
        contact.append(thermal.wall_temperature)
    contact += [v for _, m, v in thermal.wall_overrides if m == "temperature"]
    if fluid.name.startswith("Wasser") and not fluid.is_gas:
        if max(contact) >= 100.0:
            issues.append(Issue(Severity.ERROR, "boiling",
                                "Wasser bei 1 bar siedet bei 100 °C. Sieden (Zweiphasenströmung) "
                                "kann nicht berechnet werden – Wandtemperatur unter 100 °C wählen."))
        if min(contact) <= 0.0:
            issues.append(Issue(Severity.ERROR, "freezing",
                                "Wasser gefriert bei 0 °C – Temperaturen über 0 °C wählen."))
        if thermal.wall_mode == "convection" and not 0.0 < thermal.ambient_temperature < 100.0:
            issues.append(Issue(Severity.WARNING, "phase_change_possible",
                                "Umgebungstemperatur außerhalb 0 … 100 °C: Die Innenwand kann Siede- oder "
                                "Gefriertemperatur erreichen – Wandtemperatur im Ergebnis prüfen "
                                "(Phasenwechsel wird nicht berechnet)."))
    if fluid.temperature is not None:
        far = max(abs(t - fluid.temperature) for t in temps)
        mid = 0.5 * (max(temps) + min(temps))
        if far > TOL_PROPERTY_DT and abs(mid - fluid.temperature) > 5.0:
            issues.append(Issue(Severity.WARNING, "property_temperature",
                                f"Stoffwerte gelten für {fluid.temperature:g} °C, die Randtemperaturen "
                                f"weichen bis {far:.0f} K ab. Tipp: Fluidtemperatur auf die Mitte "
                                f"({mid:.0f} °C) setzen (Doppelklick auf diese Meldung).",
                                suggestion=round(mid)))
        elif far > TOL_PROPERTY_DT:
            issues.append(Issue(Severity.INFO, "property_range",
                                f"Stoffwerte konstant bei {fluid.temperature:g} °C angenommen, die Temperaturen "
                                f"reichen ±{far:.0f} K weit – temperaturabhängige Stoffwerte werden nicht "
                                "berechnet (Näherung)."))
    if fluid.is_gas and fluid.temperature is not None:
        rel = max(abs(v - fluid.temperature) for v in temps) / (fluid.temperature + 273.15)
        if rel > TOL_GAS_DENSITY:
            issues.append(Issue(Severity.WARNING, "gas_density_temperature",
                                f"Gas: Die Randtemperaturen ändern die Dichte um bis zu {rel:.0%} (ideales Gas, "
                                f"ρ ∝ 1/T). Die Rechnung nimmt konstante Dichte an – Ergebnis nur als Näherung; "
                                f"bis ≈ {TOL_GAS_DENSITY:.0%} ist der Fehler gering."))
    if thermal.wall_mode == "adiabatic":
        mixing = len({round(v, 6) for v in temps}) > 1
        issues.append(Issue(Severity.INFO, "adiabatic",
                            "Adiabate Wand: reine Mischung der Einlassströme ohne Wärmeaustausch mit der Wand."
                            if mixing else
                            "Adiabate Wand: das Fluid behält die Einlasstemperatur (nur zur Kontrolle sinnvoll)."))
    dt = heat_flux_dt if heat_flux_dt is not None else (max(temps) - min(temps))
    ri = richardson(fluid, dt, length, velocity) if length > 0 and dt else None
    if ri is not None and ri > TOL_RICHARDSON:
        issues.append(Issue(Severity.WARNING, "buoyancy",
                            f"Richardson-Zahl Gr/Re² ≈ {ri:.2g} > {TOL_RICHARDSON:g}: Auftrieb "
                            "(Naturkonvektion) beeinflusst die Strömung, wird aber nicht berechnet. "
                            "Wärmeübergang nur als Näherung."))
    issues.append(Issue(Severity.INFO, "thermal_model",
                        "Wärmeübertragung: Energiegleichung auf dem Strömungsfeld (erzwungene Konvektion, "
                        "konstante Stoffwerte, ohne Auftrieb und Wärmeleitung in der Rohrwand)."))
    return issues
