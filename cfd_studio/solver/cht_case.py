"""Fallaufbau für die gekoppelte Wärmeübertragung (chtMultiRegionSimpleFoam).

Ablauf (wie im OpenFOAM-Tutorial ``snappyMultiRegionHeater``):

1. ``blockMesh`` Hintergrundnetz, ``snappyHexMesh`` mit ``locationsInMesh``:
   ein gemeinsames Netz, jede Zelle gehört zu genau einem Bereich (cellZone).
   Grenzflächen zwischen Bereichen sind konform.
2. ``splitMeshRegions -cellZones`` teilt das Netz in Bereiche; zwischen zwei
   Bereichen entstehen gekoppelte Patches ``<a>_to_<b>``.
3. Für jeden Bereich werden Stoffwerte, Randbedingungen und Löser-Einstellungen
   geschrieben (Fluid: heRhoThermo, k-ω-SST mit Wandfunktionen; Festkörper:
   heSolidThermo). An Grenzflächen gilt
   ``compressible::turbulentTemperatureCoupledBaffleMixed`` (gleiche Temperatur,
   gleicher Wärmestrom).

Stoffwerte:

* Gas (Abgas, Luft): ideales Gas (Dichte aus Druck und Temperatur),
  Viskosität nach Sutherland, cp konstant bei mittlerer Temperatur.
* Flüssigkeit (Wasser): konstante Stoffwerte bei mittlerer Temperatur.
* Festkörper: konstante Wärmeleitfähigkeit, Dichte, Wärmekapazität.
"""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np

from cfd_studio.geometry.cht_geometry import SURFACE_FILE, SYMMETRY_PATCH, ChtGeometry, safe_name
from cfd_studio.core.fan_curves import curve_problem, perforated_curve
from cfd_studio.solver import condensation, foam_io, inlet_profile
from cfd_studio.solver.case_generator import _fmt, _header
from cfd_studio.solver.zones import fit_darcy_forchheimer, porous_coefficients


def _default_processes() -> int:
    from cfd_studio.core.resource_manager import default_processes

    return default_processes()

APPLICATION = "chtMultiRegionSimpleFoam"
P_ATM = 101325.0

# Festkörper: Wärmeleitfähigkeit W/(m·K), Dichte kg/m³, cp J/(kg·K)
SOLID_MATERIALS: dict[str, tuple[str, float, float, float]] = {
    "steel": ("Stahl (unlegiert)", 51.9, 7870.0, 472.0),
    "stainless": ("Edelstahl 1.4301", 15.0, 7900.0, 500.0),
    "aluminium": ("Aluminium 6063", 209.0, 2700.0, 900.0),
    "aluminium_cast": ("Aluminiumguss", 150.0, 2700.0, 900.0),
    "copper": ("Kupfer", 390.0, 8930.0, 385.0),
    "brass": ("Messing", 110.0, 8500.0, 380.0),
    "plastic": ("Kunststoff (PA)", 0.25, 1140.0, 1700.0),
    "cast_iron": ("Grauguss", 50.0, 7200.0, 500.0),
    "stainless_4404": ("Edelstahl 1.4404", 14.85, 8000.0, 456.0),
    "stainless_4571": ("Edelstahl 1.4571", 14.85, 8000.0, 456.0),
    "heat_4828": ("Hitzebeständiger Stahl 1.4828", 15.0, 7900.0, 500.0),
    "heat_4841": ("Hitzebeständiger Stahl 1.4841", 15.0, 7900.0, 500.0),
    "steel_16mo3": ("Kesselstahl 16Mo3", 52.1, 7850.0, 461.0),
    "titanium": ("Titan Grade 2", 21.9, 4500.0, 522.0),
    "alloy625": ("Nickellegierung Alloy 625 (2.4856)", 9.8, 8440.0, 410.0),
    "gasket_mineral_wool": ("Mineralwolle (Drahtnetzmatte)", 0.036, 80.0, 840.0),
    # Dichtungen: Wärmeleitfähigkeit quer zur Dichtfläche (Richtwerte)
    "gasket_graphite": ("Dichtung Graphit", 5.0, 1100.0, 710.0),
    "gasket_fiber": ("Dichtung Faserstoff (z. B. Klingersil)", 0.42, 1600.0, 1000.0),
    "gasket_mica": ("Dichtung Glimmer/Vermiculit", 0.5, 1500.0, 880.0),
    "ceramic_fiber": ("Keramikfaser (Dämmmatte)", 0.08, 128.0, 1050.0),
}

# Temperaturtabellen der Festkörper: Schlüssel → Zeilen [T °C, λ, c_p]. Eingebaute stehen in solid_tables.json
# (Quellen im Feld source; tools/gen_solid_tables.py), eigene kommen aus der Datenbank (Schlüssel user:…).
SOLID_TABLES: dict[str, list[list[float]]] = {}
SOLID_TABLE_SOURCES: dict[str, str] = {}


def _load_solid_tables() -> None:
    import json as _json

    try:
        data = _json.loads((Path(__file__).resolve().parent.parent / "core" / "solid_tables.json")
                           .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for key, e in data.items():
        SOLID_TABLES[key] = e["table"]
        SOLID_TABLE_SOURCES[key] = e.get("source", "")


_load_solid_tables()


def _load_gaskets() -> None:
    """Dichtungswerkstoffe von Frenzelit (novaDISC) aus gasket_tables.json; λ quer zur Dichtfläche."""
    import json as _json

    try:
        data = _json.loads((Path(__file__).resolve().parent.parent / "core" / "gasket_tables.json")
                           .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for key, e in data.items():
        SOLID_MATERIALS[key] = (e["name"], e["table"][0][1], e["density"], e["table"][0][2])
        SOLID_TABLES[key] = e["table"]
        SOLID_TABLE_SOURCES[key] = e["source"]
        MAX_SERVICE_TEMPERATURE[key] = (float(e["t_max"]), e["t_note"])


def material_label(key: str) -> str:
    """Anzeigename eines Werkstoffs (auch für nicht mehr vorhandene eigene Stoffe)."""
    if key in SOLID_MATERIALS:
        return SOLID_MATERIALS[key][0]
    return key.split(":", 1)[-1] if key else "–"


# Richtwerte der höchsten Dauertemperatur in °C (Festigkeit, Zunder, Alterung); nur zur Orientierung
MAX_SERVICE_TEMPERATURE: dict[str, tuple[float, str]] = {
    "steel": (450.0, "Festigkeitsabfall, Verzunderung"),
    "stainless": (800.0, "Verzunderung (1.4301)"),
    "aluminium": (150.0, "Festigkeitsverlust (Auslagerungszustand geht verloren)"),
    "aluminium_cast": (200.0, "Festigkeitsverlust"),
    "copper": (250.0, "Erweichung, Oxidation"),
    "brass": (250.0, "Erweichung, Spannungsrisse"),
    "plastic": (120.0, "Erweichung (PA)"),
    "cast_iron": (400.0, "Festigkeitsabfall, Wachstum"),
    "gasket_graphite": (450.0, "Oxidation an Luft"),
    "gasket_fiber": (250.0, "Faserstoffdichtung, je nach Typ bis ca. 400 °C"),
    "gasket_mica": (800.0, "Glimmer/Vermiculit"),
    "ceramic_fiber": (1000.0, "Keramikfaser"),
    "stainless_4404": (800.0, "Verzunderung (Richtwert)"),
    "stainless_4571": (800.0, "Verzunderung (Richtwert)"),
    "heat_4828": (1000.0, "zunderbeständig an Luft bis ca. 1000 °C"),
    "heat_4841": (1150.0, "zunderbeständig an Luft bis ca. 1150 °C"),
    "steel_16mo3": (530.0, "warmfester Stahl (Richtwert)"),
    "titanium": (425.0, "Oxidation, Versprödung (Richtwert)"),
    "alloy625": (980.0, "Oxidation (Richtwert)"),
    "gasket_mineral_wool": (640.0, "Anwendungsgrenze laut Datenblatt (ProRox WM 951)"),
}
_load_gaskets()                 # ergänzt Werkstoffe, Tabellen und Einsatzgrenzen

# Kontaktwiderstände je Fläche R in m²·K/W (Richtwerte; h_Kontakt = 1/R)
CONTACT_PRESETS: tuple[tuple[str, float], ...] = (
    ("fest verbunden (geschweißt, gelötet, einteilig)", 0.0),
    ("Metall/Metall mit Wärmeleitpaste", 5e-5),
    ("Metall/Metall verschraubt, trocken", 5e-4),
    ("Metall/Dichtung, verpresst", 1e-3),
    ("loser Kontakt, Luftspalt ca. 0,1 mm", 3e-3),
    ("thermisch getrennt (keine Wärmeleitung)", 1e3),
)


# Patchtypen ohne eigene Randwerte (Typ des Patches = Typ der Randbedingung)
CONSTRAINT_PATCH_TYPES = ("symmetry", "symmetryPlane", "cyclic", "cyclicAMI")


# Arten einer Öffnungsbedingung, wie „Flow openings“ und „Pressure openings“ in SolidWorks Flow
FLOW_KINDS = {"mass_flow": "Massenstrom", "volume_flow": "Volumenstrom", "velocity": "Geschwindigkeit",
              "mach": "Machzahl"}
PRESSURE_KINDS = {"pressure": "Statischer Druck", "total_pressure": "Totaldruck",
                  "environment": "Umgebungsdruck", "fan": "Lüfter"}      # Lüfter: Druck jenseits des Lüfters
OPENING_KINDS = {**FLOW_KINDS, **PRESSURE_KINDS}
TURBULENCE_INTENSITY = 0.05          # Vorgabe an Öffnungen; Mischungsweg ohne Angabe 0,07·D


@dataclass
class ChtOpening:
    """Randbedingung an einer Öffnung (Deckel)."""

    name: str                          # Öffnungsname
    kind: str = "pressure"             # siehe OPENING_KINDS
    value: float = P_ATM               # kg/s, m³/s, m/s, Ma oder Pa (absolut)
    direction: str = "in"              # nur Strömungsöffnungen: "in" (Einlass) | "out" (Auslass)
    temperature: float = 20.0          # °C dessen, was hier einströmt
    intensity: float = TURBULENCE_INTENSITY
    length: float | None = None        # m, Mischungsweg; None = 0,07·D
    area: float = 0.0                  # m², aus der Geometrie
    # nur Strömungseinlass: Verteilung über die Fläche ("" = gleichmäßig; Formel in x, y, z, r, R oder
    # Tabelle "r/R:Faktor; …") und Drall (rad/s um die Einströmrichtung durch die Öffnungsmitte)
    profile: str = ""
    swirl: float = 0.0
    curve: list | None = None          # Lüfter: [[Q m³/s, Δp Pa], …]; direction = Förderrichtung
    zeta: float = 0.0                  # Lochplatte an einem statischen Druck: Widerstandsbeiwert

    @property
    def is_flow(self) -> bool:
        return self.kind in FLOW_KINDS


def speed_of_sound(molar_mass: float, cp: float, t_celsius: float) -> float:
    """Schallgeschwindigkeit eines idealen Gases (m/s); ``molar_mass`` in g/mol, ``cp`` in J/(kg·K)."""
    r = 8314.46 / molar_mass
    kappa = cp / (cp - r) if cp > 1.05 * r else 1.4
    return math.sqrt(kappa * r * (t_celsius + 273.15))


@dataclass
class ChtFluidSetup:
    key: str                           # fluid<n> aus der Geometrie
    name: str                          # Bereichsname in OpenFOAM, z. B. „abgas“
    kind: str                          # gas | liquid
    inlet: str                         # Öffnungsname (Deckel)
    outlet: str
    flow_kind: str = "mass_flow"       # mass_flow [kg/s] | volume_flow [m³/s]
    flow_value: float = 0.01
    t_inlet: float = 20.0              # °C
    p_outlet: float = P_ATM            # Pa (absolut)
    t_mean: float | None = None        # °C, für die Stoffwerte; ohne Angabe Einlasstemperatur
    # Flüssigkeit (bei t_mean); für Gase werden Werte aus der Luft-Tabelle genommen
    density: float = 998.0
    viscosity: float = 1.0e-3
    cp: float = 4180.0
    conductivity: float = 0.6
    molar_mass: float = 28.96          # g/mol (Gas)
    inlet_area: float = 1e-3           # m², aus der Geometrie (für Turbulenz-Randwerte)
    medium: str = ""                   # "" = Wasser bzw. Luft/Abgas (temperaturabhängig), sonst Datenbankschlüssel
    medium_name: str = ""              # Anzeigename des Stoffs
    fouling: float = 0.0               # m²·K/W, Verschmutzungswiderstand auf allen Wänden dieses Fluids
    fuel: str = ""                     # Brennstoff für den Taupunkt (Gas): "" = keiner, siehe FUELS
    air_ratio: float = 1.2             # Luftzahl λ der Verbrennung
    water_fraction: float = 0.0        # Wasserdampf-Stoffmengenanteil (Brennstoff „eigener Wert“)
    periodic_pair: tuple[str, str] | None = None   # zwei Öffnungsnamen, die als periodisches Interface gekoppelt werden
    periodic_kind: str = "cyclic"      # cyclic (deckungsgleiche Netze) | cyclicAMI (nicht passende Netze)
    periodic_axis: str = "z"           # Strömungsrichtung des periodischen Gebiets (x | y | z)
    table: list | None = None          # Temperaturtabelle des Mediums: Zeilen [T °C, ρ, c_p, λ, μ] (sonst konstante Werte)
    particles: dict | None = None      # Lagrange-Partikel (Ruß/Staub), Einstellungen siehe solver/particles.py DEFAULTS
    # Bedingungen aller Öffnungen (ChtOpening); None = klassisches Paar aus inlet, outlet, flow_* und p_outlet
    openings: list | None = None
    # Anfangswerte dieses Fluidteilraums; None = aus Vorlauf, letztem Lauf bzw. Vorgabe. Die Temperatur nutzt nur
    # OpenFOAM (die Energierechnung des CFD-Studio-Lösers ist stationär und braucht keinen Anfangswert)
    t_start: float | None = None       # °C, ersetzt für dieses Fluid ``ChtSetup.t_start_fluid``
    u_start: list | None = None        # [Vx, Vy, Vz] in m/s

    def conditions(self) -> list:
        """Alle Öffnungsbedingungen; ohne eigene Liste das klassische Paar Einlass/Auslass."""
        if self.openings is not None:
            return list(self.openings)
        out = []
        if self.inlet:
            out.append(ChtOpening(self.inlet, self.flow_kind, self.flow_value, "in", self.t_inlet,
                                  area=self.inlet_area))
        if self.outlet:
            out.append(ChtOpening(self.outlet, "pressure", self.p_outlet, temperature=self.t_inlet))
        return out

    def is_classic_pair(self) -> bool:
        """Genau ein Massen- oder Volumenstrom-Einlass und ein statischer Druck mit den Vorgabewerten der
        Turbulenz. Mehr kann der CFD-Studio-Löser nicht."""
        if self.openings is None:
            return True
        ops = sorted(self.openings, key=lambda o: o.kind in PRESSURE_KINDS)
        return (len(ops) == 2 and ops[0].kind in ("mass_flow", "volume_flow") and ops[0].direction == "in"
                and ops[1].kind == "pressure"
                and all(o.intensity == TURBULENCE_INTENSITY and o.length is None and not o.profile and not o.swirl and not o.zeta
                        for o in ops))

    def opening_side(self, c) -> str:
        """„inlet“ oder „outlet“ einer Bedingung: Farbe, Symbol und Pfeilrichtung in der Oberfläche."""
        if c.is_flow or c.kind == "fan":
            return "inlet" if c.direction == "in" else "outlet"
        first, second = self.main_pair()
        drives = first is not None and second is not None and not first.is_flow and first.name == c.name
        return "inlet" if drives else "outlet"

    def main_pair(self) -> tuple:
        """Haupt-Zulauf und -Ablauf der Liste: Strömungs-Einlass bzw. höchster Druck, niedrigster Druck."""
        ops = self.conditions()
        flow_in = sorted((o for o in ops if o.direction == "in" and (o.is_flow or o.kind == "fan")),
                         key=lambda o: not o.is_flow)
        # bei gleichem Wert gilt Total-/Umgebungsdruck als Zulauf, der statische Druck als Ablauf
        press = sorted((o for o in ops if o.kind in PRESSURE_KINDS), key=lambda o: (o.value, o.kind != "pressure"))
        first = flow_in[0] if flow_in else (press[-1] if press else None)
        rest = [o for o in press if o is not first]
        static = [o for o in rest if o.kind == "pressure"]
        second = (static or rest or [o for o in ops if o.is_flow and o.direction == "out"] or [None])[0]
        return first, second

    def _flow_source(self) -> ChtOpening | None:
        """Öffnung, die den Durchfluss vorgibt: ein Strömungseinlass, sonst ein Strömungsauslass."""
        flows = [o for o in self.openings or [] if o.is_flow]
        return next((o for o in flows if o.direction == "in"), flows[0] if flows else None)

    def has_flow_opening(self) -> bool:
        return self.openings is None or self._flow_source() is not None

    def set_main(self, **values) -> None:
        """Werte wie ``flow_value``, ``t_inlet`` oder ``p_outlet`` ändern. Bei einer Öffnungsliste gehen sie an
        die zugehörige Öffnung, sonst würde :meth:`sync_main` sie wieder überschreiben. ``p_outlet`` verschiebt
        alle Drücke gemeinsam, die treibenden Druckdifferenzen bleiben."""
        if self.openings is None:
            for key, value in values.items():
                setattr(self, key, value)
            return
        self.sync_main()
        source = self._flow_source()
        if ("flow_value" in values or "flow_kind" in values) and source is None:
            raise ValueError(f"Fluid „{self.name}“: der Durchfluss ergibt sich aus den Drücken und lässt sich "
                             "nicht vorgeben")
        shift = values["p_outlet"] - self.p_outlet if "p_outlet" in values else 0.0
        kind = values.get("flow_kind", self.flow_kind)
        value = values.get("flow_value", self.flow_value)
        first, _second = self.main_pair()
        for key, v in values.items():
            setattr(self, key, v)
        if "flow_value" in values or "flow_kind" in values:
            source.kind, source.value = kind, value
        if "t_inlet" in values and first is not None:
            first.temperature = values["t_inlet"]
        if shift:
            for o in self.openings:
                if o.kind in PRESSURE_KINDS:
                    o.value += shift
        self.sync_main()

    def sync_main(self) -> None:
        """inlet, outlet, flow_* und p_outlet aus der Öffnungsliste ableiten: Ziele, Auswertung und
        Berichte lesen diese Felder."""
        if self.openings is None:
            return
        first, second = self.main_pair()
        self.inlet = first.name if first else ""
        self.outlet = second.name if second else ""
        press = [o for o in self.openings if o.kind in PRESSURE_KINDS]
        ref = sorted(press, key=lambda o: (o.kind != "pressure", o.value))
        if ref:
            self.p_outlet = ref[0].value
        if first is None:
            return
        self.t_inlet = first.temperature
        self.inlet_area = first.area or self.inlet_area
        source = self._flow_source()
        if source is not None and source.kind in ("mass_flow", "volume_flow"):
            self.flow_kind, self.flow_value = source.kind, source.value
            return
        self.flow_kind = "volume_flow"              # Schätzwert für Netzgröße, Reynoldszahl, Startwerte
        if source is not None and source.kind == "velocity":
            self.flow_value = source.value * (source.area or self.inlet_area)
        elif source is not None:                    # Machzahl
            self.flow_value = (source.value * speed_of_sound(self.molar_mass, self.cp, source.temperature)
                               * (source.area or self.inlet_area))
        elif fans := [o for o in self.openings if o.kind == "fan" and o.curve]:
            self.flow_value = 0.5 * max(float(q) for q, _dp in fans[0].curve)
        else:
            rho = self.density if self.kind != "gas" else self.p_outlet / (8314.46 / self.molar_mass
                                                                           * (first.temperature + 273.15))
            dp = max(first.value - self.p_outlet, 1.0)
            self.flow_value = 0.5 * math.sqrt(2.0 * dp / rho) * self.inlet_area


# Verschmutzungswiderstände R_f in m²·K/W (Richtwerte nach VDI-Wärmeatlas/TEMA bzw. Literatur zu AGR-Kühlern)
FOULING_PRESETS: tuple[tuple[str, float], ...] = (
    ("sauber (neu)", 0.0),
    ("Kühlwasser aufbereitet / Heizungswasser", 1e-4),
    ("Stadt-/Brunnenwasser (Kalk)", 3.5e-4),
    ("Wasser-Glykol", 2e-4),
    ("Thermalöl", 2e-4),
    ("Abgas Erdgas/Flüssiggas", 2e-4),
    ("Abgas Heizöl / Diesel, leichter Belag", 1e-3),
    ("Dieselabgas, Rußbelag ca. 0,1 mm", 2.5e-3),
    ("Holz-/Kohleabgas, starker Belag", 5e-3),
)


@dataclass
class ChtSolidSetup:
    name: str                          # Bereichsname, z. B. „alu“
    material: str                      # Schlüssel in SOLID_MATERIALS
    bodies: list[str] = field(default_factory=list)   # body<n>
    conductivity: float | None = None  # überschreibt den Materialwert
    density: float | None = None
    cp: float | None = None
    table: list | None = None          # eigene Temperaturtabelle [T °C, λ, c_p] (sonst die der Datenbank, falls vorhanden)

    def thermal_table(self) -> list | None:
        """Temperaturtabelle des Werkstoffs: die im Projekt gespeicherte, sonst die eingebaute – aber nur, wenn
        kein fester λ-Wert von Hand überschrieben wurde. None = konstante Werte."""
        if self.table:
            return self.table
        if self.conductivity is None:
            return SOLID_TABLES.get(self.material)
        return None

    def conductivity_at(self, t_celsius: float, use_table: bool = True) -> float:
        """λ bei der Temperatur (Tabelle, sonst fester Wert)."""
        tab = self.thermal_table() if use_table else None
        if tab:
            from cfd_studio.physics import solid_table as st

            return float(st.conductivity(tab, t_celsius))
        return self.props()[0]

    def props(self) -> tuple[float, float, float]:
        """λ, ρ, c_p – gespeicherte Werte vor Datenbankwerten (eigene Stoffe bleiben reproduzierbar)."""
        _, k, rho, cp = SOLID_MATERIALS.get(self.material, (self.material, 50.0, 7800.0, 500.0))
        return (self.conductivity or k, self.density or rho, self.cp or cp)


WALL_KINDS = {
    "adiabatic": "Adiabat (wärmedicht)",
    "temperature": "Feste Temperatur",
    "heat_flux": "Wärmestromdichte",
    "heat_flow": "Wärmestrom (gesamt)",
    "convection": "Wärmeübergang an Umgebung",
}
SIGMA = 5.670374419e-8          # Stefan-Boltzmann W/(m²·K⁴)



SAVE_EVERY = 50      # Speicherabstand ohne Vorgabe: so oft erneuert sich die Anzeige während der Rechnung


def write_interval(iterations: int, every: int = 200) -> int:
    """Schreibabstand (Iterationen) für OpenFOAM, der möglichst die letzte Iteration trifft: bei
    höchstens ``every`` Iterationen genau am Ende, sonst der größte Teiler bis ``every``. Mit festen
    200 schrieb OpenFOAM bei z. B. 60 Iterationen nichts, und reconstructPar brach ab. Bei „krummen“
    Zahlen ohne brauchbaren Teiler bleibt es bei ``every`` (die letzten Iterationen fehlen dann)."""
    n = max(int(iterations), 1)
    if n <= every:
        return n
    best = max(d for d in range(1, every + 1) if n % d == 0)
    return best if best >= every // 4 else every

@dataclass
class ChtWallCondition:
    """Randbedingung an Außenflächen (wie „Wandbedingung“ in SolidWorks Flow).

    ``targets``: Patchnamen der Außenflächen von Festkörpern (``body3__aussen``) oder
    ``fluid:<Name>`` für Fluidwände ohne Festkörper dahinter. Wärmeströme positiv = in das Modell.
    Bei „Wärmeübergang an Umgebung“ ist der äußere Wärmeübergang
    h_außen = h (fest) bzw. h_frei (natürliche Konvektion in Luft) + h_Strahlung,
    eine Dämmschicht liegt in Reihe davor. Mit ``ins_diameter`` > 0 ist es eine Rohrdämmung (Zylinderschale),
    Widerstände dann je m² Rohroberfläche.
    """

    name: str
    targets: list[str] = field(default_factory=list)
    kind: str = "convection"
    temperature: float = 20.0          # °C (feste Temperatur)
    heat_flux: float = 0.0             # W/m²
    heat_flow: float = 0.0             # W, gleichmäßig auf die Flächen verteilt
    htc: float = 10.0                  # W/(m²·K), erzwungene/feste Konvektion
    natural: bool = False              # h aus natürlicher Konvektion (Luft) statt fest
    length: float = 0.1                # m, charakteristische Länge (Höhe bzw. Durchmesser)
    ambient: float = 20.0              # °C Umgebung (Luft und Strahlungsumgebung)
    emissivity: float = 0.0            # 0 = ohne Strahlung
    ins_thickness: float = 0.0         # m Dämmung (0 = keine)
    ins_conductivity: float = 0.04     # W/(m·K)
    contact_resistance: float = 0.0    # m²·K/W zusätzlicher Übergangswiderstand (z. B. Spalt, Belag)
    ins_diameter: float = 0.0          # m Außendurchmesser des gedämmten Rohrs (0 = ebene Wand)
    # Strömung an benetzten Wänden (nur OpenFOAM)
    slip: bool = False                 # ideale Wand: reibungsfrei
    roughness: float = 0.0             # µm, Rz; als Sandrauheit k_s = Rz angesetzt (Näherung)
    velocity: list | None = None       # m/s, bewegte Wand [x, y, z]

    def changes_flow(self) -> bool:
        return self.slip or self.roughness > 0 or bool(self.velocity and any(self.velocity))

    def outer_htc(self, t_surface: float | np.ndarray) -> np.ndarray:
        """Äußerer Wärmeübergangskoeffizient (Konvektion + Strahlung) bei Oberflächentemperatur."""
        ts = np.asarray(t_surface, dtype=float)
        dt = np.abs(ts - self.ambient)
        if self.natural:
            # Luft, vereinfachte Korrelationen (laminar / turbulent, VDI-Wärmeatlas-Näherung)
            h = np.maximum(1.42 * (np.maximum(dt, 0.1) / max(self.length, 1e-3)) ** 0.25,
                           1.31 * np.maximum(dt, 0.1) ** (1.0 / 3.0))
        else:
            h = np.full(ts.shape, max(self.htc, 0.0))
        if self.emissivity > 0:
            a, b = ts + 273.15, self.ambient + 273.15
            h = h + self.emissivity * SIGMA * (a * a + b * b) * (a + b)
        return np.maximum(h, 1e-6)

    def area_ratio(self) -> float:
        """Außenfläche der Dämmung je Fläche darunter: 1 (ebene Wand) bzw. (D + 2 s)/D beim Rohr."""
        if self.kind != "convection" or self.ins_diameter <= 0 or self.ins_thickness <= 0:
            return 1.0
        return 1.0 + 2.0 * self.ins_thickness / self.ins_diameter

    def outer_surface_temperature(self, t_inner: float) -> float:
        """Außentemperatur der Dämmung (°C) bei gegebener Temperatur darunter (Schätzwert für h)."""
        ratio, r = self.area_ratio(), self.series_resistance()
        t = float(t_inner)
        for _ in range(60):
            h = float(self.outer_htc(t)) * ratio
            new = self.ambient + (t_inner - self.ambient) / (1.0 + r * h)
            t, done = 0.5 * (t + new), abs(new - t) < 0.01
            if done:
                break
        return t

    def series_resistance(self) -> float:
        """Flächenbezogener Widerstand zwischen Körperoberfläche und Außenseite der Dämmung."""
        r = max(self.contact_resistance, 0.0)
        if self.ins_thickness > 0:
            thickness, ratio = self.ins_thickness, self.area_ratio()
            if ratio > 1.0:            # Zylinderschale: R = D/2 · ln(D_außen/D) / λ
                thickness = 0.5 * self.ins_diameter * math.log(ratio)
            r += thickness / max(self.ins_conductivity, 1e-6)
        return r

    @property
    def iterative(self) -> bool:
        return self.kind == "convection" and (self.natural or self.emissivity > 0)

    def describe(self) -> str:
        heat = self._describe_heat()
        flow = ["ideale Wand"] if self.slip else []
        if self.roughness > 0:
            flow.append(f"Rz {self.roughness:g} µm")
        if self.velocity is not None and any(self.velocity):
            flow.append("bewegt")
        return ", ".join(flow if flow and self.kind == "adiabatic" else [heat, *flow])

    def _describe_heat(self) -> str:
        k = self.kind
        if k == "adiabatic":
            return "adiabat"
        if k == "temperature":
            return f"{self.temperature:g} °C"
        if k == "heat_flux":
            return f"{self.heat_flux:g} W/m²"
        if k == "heat_flow":
            return f"{self.heat_flow:g} W"
        parts = ["frei" if self.natural else f"h = {self.htc:g} W/(m²·K)", f"{self.ambient:g} °C"]
        if self.emissivity > 0:
            parts.append(f"ε = {self.emissivity:g}")
        if self.ins_thickness > 0:
            pipe = f" (Rohr Ø {self.ins_diameter * 1000:g} mm)" if self.ins_diameter > 0 else ""
            parts.append(f"Dämmung {self.ins_thickness * 1000:g} mm{pipe}")
        return ", ".join(parts)


def normalize_layer(raw: dict) -> dict:
    """Eine dünne Schicht prüfen: ``{"material", "thickness_mm", "conductivity"}``. Die Wärmeleitfähigkeit kommt
    aus dem Werkstoff (``SOLID_MATERIALS``), wenn sie fehlt. Deutsche Namen (dicke_mm, lambda) werden übernommen."""
    if not isinstance(raw, dict):
        raise ValueError("Eine Schicht muss ein Objekt sein: {\"material\": …, \"thickness_mm\": …}")
    d = {str(k).strip().lower(): v for k, v in raw.items()}
    mat = str(d.get("material") or d.get("werkstoff") or "")
    if mat and mat not in SOLID_MATERIALS:
        raise ValueError(f"Unbekannter Werkstoff „{mat}“ der Schicht. Möglich: {', '.join(SOLID_MATERIALS)}")
    try:
        t = float(d.get("thickness_mm", d.get("dicke_mm", d.get("thickness"))))
        k = d.get("conductivity", d.get("lambda", d.get("waermeleitfaehigkeit")))
        k = float(k) if k not in (None, "") else (SOLID_MATERIALS[mat][1] if mat else None)
    except (TypeError, ValueError):
        raise ValueError("Schicht: thickness_mm (Dicke in mm) und Werkstoff oder conductivity (λ in W/(m·K)) "
                         "als Zahlen angeben") from None
    if not 0.001 <= t <= 100.0:
        raise ValueError("Schichtdicke zwischen 0,001 und 100 mm")
    if k is None or not 0.01 <= k <= 500.0:
        raise ValueError("Schicht: Werkstoff oder λ zwischen 0,01 und 500 W/(m·K) angeben")
    return {"material": mat, "thickness_mm": t, "conductivity": k}


def layers_resistance(layers: list[dict]) -> float:
    """Reihenschaltung dünner Schichten: R = Σ d/λ in m²·K/W."""
    return sum(x["thickness_mm"] / 1000.0 / x["conductivity"] for x in layers)


@dataclass
class ChtContact:
    """Kontaktwiderstand zwischen zwei berührenden Bauteilen (body<n>). Entweder direkt als ``resistance`` oder
    aus dünnen Schichten (Dichtung, Lack, Klebstoff, Spalt): dann gilt R = Σ Dicke/λ."""

    body_a: str
    body_b: str
    resistance: float = 5e-4           # m²·K/W
    layers: list = field(default_factory=list)    # [{"material", "thickness_mm", "conductivity"}]

    def __post_init__(self):
        self.layers = [normalize_layer(x) for x in (self.layers or [])]
        if self.layers:
            self.resistance = layers_resistance(self.layers)

    def label(self) -> str:
        if self.layers:
            return " + ".join(f"{x['thickness_mm']:g} mm " + (material_label(x["material"]) if x["material"]
                                                             else f"λ {x['conductivity']:g}") for x in self.layers)
        for name, r in CONTACT_PRESETS:
            if abs(r - self.resistance) <= 1e-12 * max(r, 1.0):
                return name
        return f"R = {self.resistance:.3g} m²·K/W"


@dataclass
class ChtLocalMesh:
    """Lokales Netz wie in SolidWorks Flow Simulation: für Bauteile (oder einen Quader) getrennt
    einstellbare Verfeinerung der Fluidzellen, der Festkörperzellen und der Fluid-Festkörper-Grenze,
    dazu „Enge Kanäle“ (Mindestzahl Zellen über Spalten). Stufe 0 = keine zusätzliche Verfeinerung."""

    name: str = "Lokales Netz"
    bodies: list[str] = field(default_factory=list)     # body<n>
    box: list | None = None                             # (x0, y0, z0, x1, y1, z1) m – Quader statt Bauteile
    fluid_level: int = 0                                # Fluidzellen um die Bauteile bzw. im Quader
    fluid_distance: float = 0.0                         # m, Abstand um die Bauteile (0 = 1 Grundzelle)
    solid_level: int = 0                                # Festkörperzellen (innen)
    surface_level: int = 0                              # Fluid-Festkörper-Grenze / Flächen der Bauteile
    gap_cells: int = 0                                  # Enge Kanäle: Zellen über die Spaltweite (0 = aus)
    gap_max_level: int = 4                              # Enge Kanäle: höchste Stufe
    enabled: bool = True

    def describe(self, names: dict[str, str] | None = None) -> str:
        names = names or {}
        what = (", ".join(names.get(b, b) for b in self.bodies[:3]) + (" …" if len(self.bodies) > 3 else "")
                if self.bodies else "Quader" if self.box else "–")
        parts = []
        if self.surface_level:
            parts.append(f"Grenze {self.surface_level}")
        if self.solid_level:
            parts.append(f"Festkörper {self.solid_level}")
        if self.fluid_level:
            parts.append(f"Fluid {self.fluid_level}")
        if self.gap_cells:
            parts.append(f"Kanäle {self.gap_cells} Zellen")
        return f"{self.name}: {what} – " + (", ".join(parts) or "keine Verfeinerung")


@dataclass
class ChtSetup:
    fluids: list[ChtFluidSetup]
    solids: list[ChtSolidSetup]
    cell_size: float                   # m, Hintergrundnetz
    surface_level: int = 2             # Verfeinerung an allen Flächen
    fluid_level: int | None = None     # optional: Fluid-Festkörper-Grenzen feiner
    iterations: int = 1500
    n_processes: int = field(default_factory=lambda: _default_processes())   # Standard 5 Kerne
    axial_stretch: float = 1.0         # Zellen entlang der längsten Achse so viel länger (gerade Kanäle)
    walls: list[ChtWallCondition] = field(default_factory=list)   # Außenflächen; sonst adiabat
    contacts: list[ChtContact] = field(default_factory=list)      # Kontaktwiderstände; sonst ideal verbunden
    heat_sources: dict[str, float] = field(default_factory=dict)  # body<n> → Wärmeleistung W (Halbmodell: Hälfte)
    excluded_bodies: list[str] = field(default_factory=list)    # body<n> mit „nicht rechnen“
    fixed_temperatures: dict[str, float] = field(default_factory=dict)  # body<n> → feste Temperatur °C (OpenFOAM)
    # poröses Teil → {"curve": [[v m/s, Δp Pa], …], "direction": "x"|"y"|"z"}; ohne Eintrag gilt ``porous``
    porous_media: dict[str, dict] = field(default_factory=dict)
    # Innenlüfter (OpenFOAM): siehe solver/zones.fan_zone, dazu "fluid": Bereichsname
    internal_fans: list = field(default_factory=list)
    goals: list = field(default_factory=list)                     # Zielgrößen (solver.goals.ChtGoal); leer = Standard
    equation_goals: list = field(default_factory=list)            # Formeln aus Zielen (equation_goals.EquationGoal)
    porous: dict[str, float] = field(default_factory=dict)        # poröses Teil → Öffnungsverhältnis (0…1)
    part_fouling: dict[str, float] = field(default_factory=dict)  # body<n> → Belag R_f (ersetzt den Fluidwert)
    body_levels: dict[str, int] = field(default_factory=dict)     # body<n> → Netzstufe an seinen Flächen (lokal)
    local_meshes: list = field(default_factory=list)              # ChtLocalMesh (wie SolidWorks „Lokales Netz“)
    # Grenzschichtzellen an den Fluidwänden (snappyHexMesh addLayers je Fluid-Teilnetz); 0 = aus
    layers: int = 0
    layer_expansion: float = 1.2                # Wachstumsrate von Schicht zu Schicht
    layer_final: float = 0.4                    # Dicke der äußersten Schicht relativ zur Wandzelle
    solver: str = "openfoam"                    # "openfoam" (chtMultiRegionSimpleFoam, Standard) oder "own" (CFD Studio)
    temperature_dependent: bool = True          # c_p, λ, μ je Zelle aus der Temperatur (eigener Löser)
    condensation: bool = False                  # Kondensation des Wasserdampfs im Abgas an kalten Wänden
    condensation_start: int = 500               # OpenFOAM: bis hierher trocken einschwingen (Iterationen) …
    condensation_ramp: int = 200                # … dann die Kondensation über so viele Iterationen einschalten
    heat_flow_tol: float = 0.005                # OpenFOAM: Rechnung endet, wenn der Wärmestrom sich im Analysefenster
    #                                              um weniger als diesen Anteil ändert (0 = nur Druck/Geschwindigkeit)
    radiation: str = "off"                      # Strahlung im Gas (nur OpenFOAM): off | P1 | fvDOM
    wall_emissivity: float = 0.8                # Emissionsgrad der Wände (Stahl oxidiert 0,7–0,9, Alu blank 0,05–0,1)
    gas_absorption: float = 0.5                 # 1/m, Absorptionskoeffizient des Gases (Richtwert Abgas: 0,3–1)
    turbulence_model: str = "kOmegaSST"         # Turbulenzmodell (nur OpenFOAM), siehe TURBULENCE_MODELS
    gravity: str = ""                           # Schwerkraft (Auftrieb, nur OpenFOAM): "" aus, "-z", "+y", …
    map_previous: bool = True                   # Startwerte aus dem letzten Lauf (auch anderes Netz, mapFields)
    energy_second_order: bool = True            # Konvektion der Energie 2. Ordnung (CFD-Studio-Löser)
    bridge_islands: bool = True                 # Festkörper-Inseln über die CAD-Kontaktfläche ankoppeln
    solid_temperature_dependent: bool = True    # λ der Festkörper aus der Temperaturtabelle (wenn der Werkstoff eine hat)
    # Eigene Starttemperaturen (°C) der Fluide und Festkörper, nur OpenFOAM; None = aus Vorlauf bzw. letztem Lauf
    t_start_fluid: float | None = None
    t_start_solid: float | None = None
    # „Berechnungsoptionen“ (stehen nur in der Datei, wenn sie vom Standard abweichen)
    stop_on_goals: bool = True                  # Rechnung endet, sobald die Konvergenzziele erfüllt sind
    analysis_window: int = 0                    # Iterationen, in denen ein Ziel stabil sein muss; 0 = automatisch
    save_interval: int = 0                      # OpenFOAM: höchstens alle N Iterationen speichern; 0 = SAVE_EVERY

    def fouling_between(self, fluid: str, region: str) -> float:
        """Belagwiderstand zwischen Fluid und Festkörperbereich: Bauteilwert vor Fluidwert."""
        s = next((x for x in self.solids if x.name == region), None)
        if s is not None and s.bodies and all(b in self.part_fouling for b in s.bodies):
            return max(self.part_fouling[s.bodies[0]], 0.0)
        f = next((x for x in self.fluids if x.name == fluid), None)
        return max(f.fouling, 0.0) if f is not None else 0.0

    def active_goals(self) -> list:
        """Zielgrößen; ohne eigene Angabe Totaldruckverlust und mittlere Geschwindigkeit je Fluid."""
        from cfd_studio.solver.goals import default_goals

        names = {f.name for f in self.fluids}
        own = [g for g in self.goals if g.fluid in names]
        if own:
            return own
        goals = default_goals([f.name for f in self.fluids])
        if self.solver == "openfoam" and self.pressure_driven():
            from cfd_studio.solver.goals import ChtGoal

            goals += [ChtGoal(f"Volumenstrom {n}", n, "flow_out", True, 0.003) for n in self.pressure_driven()]
        if self.solver == "openfoam" and self.heat_flow_tol > 0:      # Wärmestrom darf sich nicht mehr ändern
            from cfd_studio.solver.goals import ChtGoal

            goals += [ChtGoal(f"Wärmestrom {f.name}", f.name, "heat_flow", True, self.heat_flow_tol)
                      for f in self.fluids]
        return goals

    def isothermal(self) -> bool:
        """Reine Strömung: ohne Festkörper, Wandbedingung und Strahlung nimmt kein Fluid Wärme auf."""
        return (not self.solids and self.radiation == "off" and not any(w.targets for w in self.walls)
                and all(f.is_classic_pair() for f in self.fluids))

    def pressure_driven(self) -> list[str]:
        """Fluide, deren Durchfluss oder dessen Aufteilung sich erst aus den Drücken ergibt (keine
        Strömungsöffnung oder mehrere Drucköffnungen). Sie brauchen mehr Iterationen."""
        return [f.name for f in self.fluids if f.openings is not None
                and (not any(o.is_flow for o in f.openings)
                     or sum(o.kind in PRESSURE_KINDS for o in f.openings) > 1)]

    def region_heat(self, region: str) -> float:
        """Wärmeleistung eines Festkörperbereichs (W)."""
        s = next((x for x in self.solids if x.name == region), None)
        return float(sum(self.heat_sources.get(b, 0.0) for b in s.bodies)) if s else 0.0

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("t_start_fluid", "t_start_solid"):      # nur wenn gesetzt: ältere Programmstände lesen die Datei
            if d[k] is None:
                del d[k]
        for w in d["walls"]:
            if not w["ins_diameter"]:
                del w["ins_diameter"]
        for k, default in (("stop_on_goals", True), ("analysis_window", 0), ("save_interval", 0),
                           ("condensation_start", 500), ("condensation_ramp", 200)):
            if d[k] == default:
                del d[k]
        if not d["equation_goals"]:
            del d["equation_goals"]
        for k in ("fixed_temperatures", "porous_media", "internal_fans", "excluded_bodies"):
            if not d[k]:
                del d[k]
        for f in d["fluids"]:
            for k in ("openings", "t_start", "u_start"):
                if f[k] is None:
                    del f[k]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "ChtSetup":
        """Unbekannte Schlüssel (aus neueren Programmständen) werden übergangen."""
        return cls([_fluid(f) for f in d["fluids"]], [_known(ChtSolidSetup, s) for s in d["solids"]],
                   walls=[_known(ChtWallCondition, w) for w in d.get("walls", [])],
                   contacts=[_known(ChtContact, c) for c in d.get("contacts", [])],
                   goals=[_goal(g) for g in d.get("goals", [])],
                   equation_goals=[_equation(g) for g in d.get("equation_goals", [])],
                   local_meshes=[m if isinstance(m, ChtLocalMesh) else _known(ChtLocalMesh, m)
                                 for m in d.get("local_meshes", [])],
                   **{k: v for k, v in d.items() if k in cls.__dataclass_fields__
                      and k not in ("fluids", "solids", "walls", "contacts", "goals", "equation_goals",
                                    "local_meshes")})

    def contact_resistance(self, region_a: str, region_b: str) -> float:
        """Kontaktwiderstand zwischen zwei Festkörperbereichen (0 = ideal verbunden)."""
        bodies = {s.name: set(s.bodies) for s in self.solids}
        a, b = bodies.get(region_a, set()), bodies.get(region_b, set())
        for c in self.contacts:
            if (c.body_a in a and c.body_b in b) or (c.body_a in b and c.body_b in a):
                return max(c.resistance, 0.0)
        return 0.0

    def flow_wall(self, fluid: str, patch: str) -> "ChtWallCondition | None":
        """Strömungseigenschaften einer benetzten Wand: die Bedingung der Fläche, sonst die des Fluids."""
        w = self.wall_for(patch) or self.wall_for(f"fluid:{fluid}")
        return w if w is not None and w.changes_flow() else None

    def fixed_temperature(self, region: str) -> float | None:
        """Feste Temperatur (°C) eines Festkörperbereichs."""
        s = next((x for x in self.solids if x.name == region), None)
        values = [self.fixed_temperatures[b] for b in s.bodies if b in self.fixed_temperatures] if s else []
        return float(values[0]) if values else None

    def wall_for(self, target: str) -> "ChtWallCondition | None":
        """Bedingung einer Außenfläche (letzte Zuweisung gilt)."""
        found = None
        for w in self.walls:
            if target in w.targets:
                found = w
        return found

    def zone_of(self, key: str) -> str | None:
        """Bereichsname zu fluid<n>/body<n>; None, wenn der Körper nicht gerechnet wird."""
        for f in self.fluids:
            if f.key == key:
                return f.name
        for s in self.solids:
            if key in s.bodies:
                return s.name
        return None

    @property
    def region_names(self) -> list[str]:
        return [f.name for f in self.fluids] + [s.name for s in self.solids]


def perforated_plate_zeta(open_ratio: float) -> float:
    """Widerstandsbeiwert einer dünnen, scharfkantigen Lochplatte nach Idelchik (bezogen auf die
    Anströmgeschwindigkeit): ζ = (1 + 0,707·√(1 − φ) − φ)² / φ²."""
    phi = min(max(open_ratio, 0.01), 0.99)
    return (1.0 + 0.707 * math.sqrt(1.0 - phi) - phi) ** 2 / phi ** 2


def porosity_files(zones: list[dict], rho: float = 1.0, mu: float = 1e-5) -> tuple[str, str]:
    """topoSetDict (Zellzonen aus den Hüllquadern) und fvOptions (Darcy-Forchheimer) für poröse Teile.

    ``zones``: [{"zone", "bounds" (m), "zeta", "thickness" (m)}]. Druckverlust über die Dicke t:
    Δp/ρ = ½·f·|U|²·t = ζ·½·U²  →  f = ζ / t (isotrop, kinematisch). Mit ``curve`` werden d und f aus den
    Messpunkten mit ``rho``/``mu`` bestimmt, ``direction`` macht das Medium richtungsabhängig."""
    actions, opts = "", ""
    for z in zones:
        x0, y0, z0, x1, y1, z1 = z["bounds"]
        e = 1e-6
        actions += ("    {\n"
                    f"        name    {z['zone']};\n        type    cellZoneSet;\n        action  new;\n"
                    f"        source  boxToCell;\n        box     ({_fmt(x0 - e)} {_fmt(y0 - e)} {_fmt(z0 - e)}) "
                    f"({_fmt(x1 + e)} {_fmt(y1 + e)} {_fmt(z1 + e)});\n"
                    "    }\n")
        d, f = porous_coefficients(z, rho, mu)
        opts += (f"{z['zone']}\n" "{\n    type            explicitPorositySource;\n"
                 "    explicitPorositySourceCoeffs\n    {\n        selectionMode   cellZone;\n"
                 f"        cellZone        {z['zone']};\n        type            DarcyForchheimer;\n"
                 f"        d   ({' '.join(map(_fmt, d))});\n        f   ({' '.join(map(_fmt, f))});\n"
                 "        coordinateSystem\n        {\n            origin  (0 0 0);\n"
                 "            e1      (1 0 0);\n            e2      (0 1 0);\n        }\n    }\n}\n\n")
    topo = _header("dictionary", "topoSetDict", "system") + f"actions\n(\n{actions});\n"
    fvo = _header("dictionary", "fvOptions", "constant") + opts
    return topo, fvo


def _known(cls, d: dict):
    """Datensatz aus einem Wörterbuch; Schlüssel, die dieser Programmstand nicht kennt, entfallen."""
    return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


def _fluid(d: dict) -> ChtFluidSetup:
    f = _known(ChtFluidSetup, d)
    if f.openings is not None:
        f.openings = [o if isinstance(o, ChtOpening) else _known(ChtOpening, o) for o in f.openings]
        f.sync_main()
    return f


def _equation(d):
    from cfd_studio.solver.equation_goals import EquationGoal

    return d if isinstance(d, EquationGoal) else _known(EquationGoal, d)


def _goal(d: dict):
    from cfd_studio.solver.goals import ChtGoal

    return _known(ChtGoal, d)


def contact_pairs(geo: ChtGeometry) -> list[tuple[str, str, float]]:
    """Berührende Bauteilpaare (body_a, body_b, Berührfläche m²) aus der Zerlegung."""
    out = []
    for name, area in geo.patches.items():
        parts = name.split("__")
        if len(parts) == 2 and all(p.startswith("body") for p in parts):
            a, b = sorted(parts, key=lambda k: int(re.sub(r"\D", "", k) or 0))
            out.append((a, b, float(area)))
    return sorted(out, key=lambda t: -t[2])


def solid_groups(geo: ChtGeometry, materials: dict[str, str],
                 contacts: list[ChtContact], known_props: dict | None = None,
                 heat_sources: dict[str, float] | None = None,
                 part_fouling: dict[str, float] | None = None,
                 known_tables: dict | None = None,
                 fixed_temperatures: dict[str, float] | None = None) -> list[ChtSolidSetup]:
    """Festkörperbereiche: Bauteile gleichen Werkstoffs zusammen (ideal leitend verbunden);
    Bauteile mit Kontaktwiderstand > 0 bilden einen eigenen Bereich, damit die Kontaktfläche
    eine Grenzfläche im Netz wird."""
    own = {k for c in contacts if c.resistance > 0 for k in (c.body_a, c.body_b)}
    own |= {k for k, q in (heat_sources or {}).items() if q}       # Wärmequelle: eigener Bereich
    own |= set(fixed_temperatures or {})                            # feste Temperatur: eigener Bereich
    own |= set(part_fouling or {})                                  # Belag je Bauteil: eigener Bereich
    groups: dict[str, list[str]] = {}
    singles: list[tuple[str, str]] = []
    for key, mat in materials.items():
        if not mat:
            continue
        if key in own:
            singles.append((key, mat))
        else:
            groups.setdefault(mat, []).append(key)
    solids = [ChtSolidSetup(f"fest_{m}", m, keys) for m, keys in groups.items()]
    used = {s.name for s in solids}
    names = {b.key: b.name for b in geo.bodies}
    for key, mat in singles:
        base = "fest_" + safe_name(names.get(key, key)).lower()[:24]
        name, i = base, 2
        while name in used:
            name, i = f"{base}_{i}", i + 1
        used.add(name)
        solids.append(ChtSolidSetup(name, mat, [key]))
    # eigene bzw. nicht mehr vorhandene Stoffe: Werte im Projekt festhalten
    for s in solids:
        if s.material.startswith("user:") or s.material not in SOLID_MATERIALS:
            vals = SOLID_MATERIALS.get(s.material)
            k, rho, cp = (vals[1:] if vals else (known_props or {}).get(s.material, (None, None, None)))
            s.conductivity, s.density, s.cp = k, rho, cp
            tab = SOLID_TABLES.get(s.material) or (known_tables or {}).get(s.material)
            s.table = [list(r) for r in tab] if tab else None
    return solids


def spare_openings(geo: ChtGeometry, f: ChtFluidSetup) -> list[str]:
    """Öffnungsflächen eines Strömungsraums ohne Randbedingung: Sie werden als Wand gerechnet."""
    names = f.periodic_pair or [o.name for o in f.conditions() if o.name]
    used = {_opening_patch(f, n) for n in names}
    return list(dict.fromkeys(o.patch for s in geo.fluids if s.key == f.key for o in s.openings
                              if o.patch not in used))


def wall_targets(geo: ChtGeometry, setup: ChtSetup) -> list[tuple[str, str, float]]:
    """Außenflächen, denen eine Wandbedingung zugewiesen werden kann: (Ziel, Beschriftung, Fläche m²).

    Festkörper: je Bauteil die Fläche zur Umgebung (``body<n>__aussen``). Fluide: Wände ohne
    Festkörper dahinter (``fluid:<Name>``)."""
    out = []
    for b in geo.bodies:
        zone = setup.zone_of(b.key)
        patch = f"{b.key}__aussen"
        if zone is None or patch not in geo.patches:
            continue
        out.append((patch, f"{b.name} ({zone}) – Außenfläche", float(geo.patches[patch])))
    for f in setup.fluids:
        patches = [f"{f.key}__aussen"]
        if getattr(geo, "flow_volume", False):      # ebene Flächen ohne Bedingung sind hier gewöhnliche Wände
            patches += spare_openings(geo, f)
        present = [p for p in patches if p in geo.patches]
        if present:
            out.append((f"fluid:{f.name}", f"{f.name}: Fluidwand ohne Festkörper",
                        float(sum(geo.patches[p] for p in present))))
    return out


def patch_place(geo: ChtGeometry, fluids: dict[str, str], patch: str) -> str:
    """Wo ein Patch der Zerlegung liegt, z. B. „Rohr, benetzt von wasser“. ``fluids``: Schlüssel → Name."""
    names = {**{b.key: b.name for b in geo.bodies}, **fluids}
    parts = patch.split("__")
    if len(parts) != 2:
        return patch
    opening = next((o.name for f in getattr(geo, "fluids", []) for o in f.openings if o.patch == patch), None)
    if opening is not None:
        return f"{names.get(parts[0], parts[0])}, Öffnung {opening}"
    if parts[1] == "aussen":
        return f"{names.get(parts[0], parts[0])}, Außenfläche"
    if parts[1] == SYMMETRY_PATCH:
        return f"{names.get(parts[0], parts[0])}, Symmetrieebene"
    a, b = sorted(parts, key=lambda p: p.startswith("fluid"))              # Bauteil vorn
    return f"{names.get(a, a)}, {'benetzt von' if b.startswith('fluid') else 'Kontakt mit'} {names.get(b, b)}"


def _patch_state(geo: ChtGeometry, setup: ChtSetup, patch: str) -> str:
    """Was ein Patch im Netz wird: „fluid“ (Fluidwand außen: Wärme und Strömung), „solid“ (Außenfläche eines
    Festkörpers: nur Wärme), „wetted“/„contact“ (zwischen zwei Bereichen), „opening“, „symmetry“, „inside“
    (innerhalb eines Bereichs: keine Netzflächen) oder „unused“ (wird nicht gerechnet)."""
    if any(o.patch == patch for f in geo.fluids for o in f.openings):
        if getattr(geo, "flow_volume", False) and any(patch in spare_openings(geo, f) for f in setup.fluids):
            return "fluid"
        return "opening"
    parts = patch.split("__")
    if parts[1:] == [SYMMETRY_PATCH]:
        return "symmetry"
    sides = [p for p in parts if p != "aussen"]
    zones = [setup.zone_of(p) for p in sides]
    if len(sides) == 2 and all(zones):
        if zones[0] == zones[1]:
            return "inside"
        return "wetted" if any(p.startswith("fluid") for p in sides) else "contact"
    computed = [p for p, z in zip(sides, zones) if z]
    if not computed:
        return "unused"
    return "fluid" if computed[0].startswith("fluid") else "solid"


_NO_FACES = {"opening": "eine Öffnung trägt keine Wandbedingung", "symmetry": "auf der Symmetrieebene gibt es keine "
             "Wandbedingung", "inside": "liegt zwischen Bauteilen gleichen Werkstoffs, dort ist keine Wand",
             "unused": "das Bauteil wird nicht gerechnet"}


def wall_face_problems(geo: ChtGeometry, setup: ChtSetup, walls: list | None = None) -> list[tuple]:
    """Wandbedingungen, die an ihren Flächen nicht (ganz) wirken – schon ohne Netz erkennbar.

    Liefert (Bedingung, Meldung, verhindert die Rechnung). ``True`` heißt: Die Rechnung würde beim Teilen der
    Ränder abgelehnt (Wärme zwischen zwei Bereichen, unbekannte Fläche, Einzelflächen ohne jede Netzfläche)."""
    faces = {x["id"]: x for x in getattr(geo, "cad_faces", None) or []}
    fluids = {f.name: f.key for f in setup.fluids}
    keys = {f.key: f.name for f in setup.fluids}
    out = []
    for w in setup.walls if walls is None else walls:
        thermal, flow = w.kind != "adiabatic", w.changes_flow()
        single, meshed = [], False
        for target in w.targets:
            if target.startswith("fluid:"):
                key = fluids.get(target[6:])
                if key is None:
                    out.append((w, f"Wand „{w.name}“: das Fluid „{target[6:]}“ gibt es nicht", False))
                elif thermal and f"{key}__aussen" not in geo.patches:
                    out.append((w, f"Wand „{w.name}“, {target[6:]}: Temperatur und Wärme wirken nicht – alle Wände "
                                   "des Fluids grenzen an Bauteile", False))
                continue
            if target.startswith("face:"):
                info = faces.get(target[5:])
                if info is None:
                    out.append((w, f"Wand „{w.name}“: Fläche {target[5:]} ist der Zerlegung nicht bekannt – "
                                   "Geometrie neu prüfen", True))
                    continue
                patch = info["patch"]
                where = f"Wand „{w.name}“, Fläche {target[5:]} ({patch_place(geo, keys, patch)})"
                single.append(target)
            else:
                patch, where = target, f"Wand „{w.name}“, {patch_place(geo, keys, target)}"
            state = _patch_state(geo, setup, patch)
            if state in _NO_FACES:
                out.append((w, f"{where}: {_NO_FACES[state]}", False))
                continue
            meshed = meshed or target.startswith("face:")
            if state in ("wetted", "contact") and thermal:
                hint = (" Hier ist nur die Strömung einstellbar: „Reale Wand“ ohne Tw und α oder „Ideale Wand“."
                        if state == "wetted" else "")
                out.append((w, f"{where}: Temperatur und Wärme gelten nur auf Außenflächen, diese Fläche liegt "
                               f"zwischen zwei Bereichen.{hint}", True))
            elif state == "contact":
                out.append((w, f"{where}: auf einer Kontaktfläche hat eine Wandbedingung keine Wirkung", False))
            elif state == "solid" and flow:
                out.append((w, f"{where}: an dieser Fläche strömt nichts – reibungsfrei, Rauheit und Bewegung "
                               "wirken nicht", False))
        if single and not meshed:                    # keine der Einzelflächen liefert Netzflächen
            out = [(x, text, fatal or x is w) for x, text, fatal in out]
    return out


def wall_messages(geo: ChtGeometry, setup: ChtSetup, wall: "ChtWallCondition") -> list[str]:
    """Alles, was an einer Wandbedingung nicht geht: Flächen ohne Wirkung und Grenzen von Löser und Modell."""
    return ([text for _w, text, _fatal in wall_face_problems(geo, setup, [wall])]
            + _wall_problems(replace(setup, walls=[wall], fixed_temperatures={})))


def _opening_problems(f: ChtFluidSetup, setup: ChtSetup) -> list[str]:
    """Prüfung einer Öffnungsliste (wie SolidWorks: mindestens eine Druckbedingung und ein Antrieb)."""
    ops = f.openings
    out = []
    if len({o.name for o in ops}) != len(ops):
        out.append(f"{f.name}: eine Öffnung hat zwei Bedingungen")
    pressures = [o for o in ops if o.kind in PRESSURE_KINDS]
    if not pressures:
        out.append(f"{f.name}: keine Druckbedingung – mindestens eine Öffnung braucht einen Druck")
    if (not any(o.is_flow or o.kind == "fan" for o in ops) and len({o.value for o in pressures}) < 2
            and not setup.gravity and not any(x.get("fluid") == f.name for x in setup.internal_fans)):
        out.append(f"{f.name}: nichts treibt die Strömung – Durchfluss vorgeben oder zwei verschiedene Drücke")
    for o in ops:
        if o.kind not in OPENING_KINDS:
            out.append(f"{f.name}, {o.name}: unbekannte Art „{o.kind}“")
        elif not o.value > 0:
            out.append(f"{f.name}, {o.name}: {OPENING_KINDS[o.kind]} muss größer als null sein")
        if o.kind == "mach" and f.kind != "gas":
            out.append(f"{f.name}, {o.name}: eine Machzahl lässt sich nur bei Gasen vorgeben")
        if o.kind == "fan" and curve_problem(o.curve):
            out.append(f"{f.name}, {o.name}: {curve_problem(o.curve)}")
        if o.zeta and (o.kind != "pressure" or o.zeta < 0):
            out.append(f"{f.name}, {o.name}: ein Widerstand ζ gehört an eine Öffnung mit statischem Druck")
        if o.direction not in ("in", "out"):
            out.append(f"{f.name}, {o.name}: Richtung ist weder Einlass noch Auslass")
        if (o.profile or o.swirl) and not (o.is_flow and o.direction == "in"):
            out.append(f"{f.name}, {o.name}: Profil und Drall gibt es nur an einem Strömungseinlass")
        elif o.profile:
            try:
                inlet_profile.check(o.profile)
            except ValueError as exc:
                out.append(f"{f.name}, {o.name}: {exc}")
    if not f.is_classic_pair():
        if setup.solver == "own":
            out.append(f"{f.name}: der eigene Löser kann nur einen Durchfluss-Einlass und einen statischen Druck "
                       "am Auslass. Löser „OpenFOAM“ wählen")
        if setup.condensation and f.kind == "gas":
            out.append(f"{f.name}: Kondensation braucht einen Durchfluss-Einlass und einen Druck-Auslass")
        if f.particles:
            out.append(f"{f.name}: Partikel brauchen einen Durchfluss-Einlass und einen Druck-Auslass")
    return out


def _zone_problems(setup: ChtSetup) -> list[str]:
    out = []
    names = {f.name for f in setup.fluids}
    for fan in setup.internal_fans:
        label = f"Innenlüfter „{fan.get('name', '?')}“"
        if fan.get("fluid") not in names:
            out.append(f"{label}: Fluid nicht gewählt")
        if fan.get("axis") not in ("x", "y", "z"):
            out.append(f"{label}: Achse x, y oder z wählen")
        if curve_problem(fan.get("curve")):
            out.append(f"{label}: {curve_problem(fan.get('curve'))}")
        b = fan.get("bounds")
        if b and any(b[k] >= b[k + 3] for k in range(3)):
            out.append(f"{label}: Querschnitt „von“ muss kleiner als „bis“ sein")
    if setup.internal_fans and setup.solver == "own":
        out.append("Der eigene Löser kennt keine Innenlüfter. Löser „OpenFOAM“ wählen")
    for name, spec in setup.porous_media.items():
        if not spec.get("curve") and ("d" in spec or "f" in spec):
            d, f = spec.get("d", 0.0), spec.get("f", 0.0)
            if not (d >= 0 and f >= 0 and d + f > 0):
                out.append(f"{name}: Beiwerte d und f dürfen nicht negativ und nicht beide null sein")
        if "curve" in spec and not spec["curve"]:
            out.append(f"{name}: je Zeile Geschwindigkeit und Druckverlust eingeben")
        if spec.get("curve"):
            try:
                fit_darcy_forchheimer(spec["curve"], 1e-3, 1.0, 1e-5)
            except ValueError as exc:
                out.append(f"{name}: {exc}")
    return out


def _wall_problems(setup: ChtSetup) -> list[str]:
    out = []
    special = [w for w in setup.walls if w.targets and w.changes_flow()]
    for w in special:
        if w.roughness < 0:
            out.append(f"Wand „{w.name}“: die Rauheit darf nicht negativ sein")
        if w.roughness > 0 and setup.turbulence_model in LOW_RE_MODELS | {"SpalartAllmaras", "laminar"}:
            out.append(f"Wand „{w.name}“: Rauheit braucht ein Turbulenzmodell mit Wandfunktion und k "
                       "(k-ω SST oder k-ε)")
    if any(t.startswith("face:") for w in setup.walls for t in w.targets) and setup.solver == "own":
        out.append("Bedingungen je Fläche rechnet nur der Löser „OpenFOAM“")
    if setup.fixed_temperatures and setup.solver == "own":
        out.append("Feste Temperaturen von Bauteilen rechnet nur der Löser „OpenFOAM“")
    if special and setup.solver == "own":
        out.append("Der eigene Löser kennt keine reibungsfreien, rauen oder bewegten Wände. Löser „OpenFOAM“ wählen")
    return out


def setup_problems(setup: ChtSetup) -> list[str]:
    """Fehlende Randbedingungen: je Fluid müssen Einlass und Auslass gewählt sein bzw. die Bedingungen
    der Öffnungsliste zusammenpassen."""
    out = []
    for f in setup.fluids:
        if f.openings is not None:
            out += _opening_problems(f, setup)
            continue
        if not f.inlet:
            out.append(f"{f.name}: Einlass nicht gewählt")
        if not f.outlet:
            out.append(f"{f.name}: Auslass nicht gewählt")
        if f.inlet and f.inlet == f.outlet:
            out.append(f"{f.name}: Einlass und Auslass sind dieselbe Öffnung")
    if setup.condensation and setup.solver == "openfoam":
        out += condensation.problems(setup)
    return out + _wall_problems(setup) + _zone_problems(setup)


def default_setup(geo: ChtGeometry, cells_across: int = 40, with_boundaries: bool = True) -> ChtSetup:
    """Vorschlag: größter Strömungsraum Gas, zweiter Flüssigkeit; alle Körper Stahl,
    Körper mit „alu“ oder „profil“ im Namen Aluminium. Mit ``with_boundaries=False`` bleiben Einlass und
    Auslass leer (neues Projekt: Randbedingungen bewusst wählen)."""
    fluids = []

    def is_liquid(fs) -> bool:
        return any(re.search(r"wasser|water|kuehl|kühl|fluessig|flüssig", o.name, re.I) for o in fs.openings)

    spaces = sorted(geo.fluids[:2], key=is_liquid)          # Gas zuerst (nach Deckelnamen), sonst nach Größe
    for i, fs in enumerate(spaces):
        ops = sorted(fs.openings, key=lambda o: o.name)
        inlet = next((o.name for o in ops if re.search(r"ein|in\b|inlet", o.name, re.I)), ops[0].name)
        outlet = next((o.name for o in ops if o.name != inlet and re.search(r"aus|out", o.name, re.I)),
                      next(o.name for o in ops if o.name != inlet))
        area = next(o.area for o in fs.openings if o.name == inlet)
        if not with_boundaries:
            inlet = outlet = ""
            area = 0.0
        if i == 0:
            fluids.append(ChtFluidSetup(fs.key, "abgas", "gas", inlet, outlet, "mass_flow", 0.02, 300.0,
                                        inlet_area=area))
        else:
            fluids.append(ChtFluidSetup(fs.key, "wasser", "liquid", inlet, outlet, "volume_flow", 1.0 / 3600, 60.0,
                                        p_outlet=3e5, density=983.0, viscosity=4.7e-4, cp=4185.0,
                                        conductivity=0.65, inlet_area=area))
    alu = [b.key for b in geo.bodies if re.search(r"alu|profil", b.name, re.I) and b.point]
    steel = [b.key for b in geo.bodies if b.key not in alu and b.point]
    solids = [s for s in (ChtSolidSetup("alu", "aluminium", alu), ChtSolidSetup("stahl", "steel", steel)) if s.bodies]
    lo, hi = np.array(geo.bounds[:3]), np.array(geo.bounds[3:])
    cell = float(np.sort(hi - lo)[1]) / cells_across
    return ChtSetup(fluids, solids, cell)


def gas_properties(t_mean: float) -> tuple[float, float]:
    """cp und Prandtl-Zahl von Luft/Abgas bei der mittleren Temperatur."""
    from cfd_studio.physics.materials import air

    a = air(min(max(t_mean, -50.0), 400.0))
    return float(a.cp), float(a.cp * a.dynamic_viscosity / a.conductivity)


# ----------------------------------------------------------------- Vernetzung


SYM_GRID_FRAC = 0.5          # Lage der Symmetrieebene im Hintergrundnetz (Bruchteil einer Zelle)


def _block_mesh_aniso(lo: np.ndarray, hi: np.ndarray, sizes: np.ndarray) -> str:
    """Hintergrundnetz mit unterschiedlicher Zellgröße je Richtung (lange gerade Kanäle)."""
    from cfd_studio.meshing.snappy import background_block_mesh_dict

    text = background_block_mesh_dict(lo, hi, float(sizes.min()))
    n = [max(1, math.ceil((hi[i] - lo[i]) / sizes[i])) for i in range(3)]
    hi2 = lo + np.array(n) * sizes
    text = re.sub(r"hex \(0 1 2 3 4 5 6 7\) \(\d+ \d+ \d+\)", f"hex (0 1 2 3 4 5 6 7) ({n[0]} {n[1]} {n[2]})", text)
    x0, y0, z0 = lo
    x1, y1, z1 = hi2
    verts = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
             (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    vtxt = "\n".join(f"    ({_fmt(x)} {_fmt(y)} {_fmt(z)})" for x, y, z in verts)
    return re.sub(r"vertices\n\(\n.*?\n\);", f"vertices\n(\n{vtxt}\n);", text, flags=re.S)


class _CellCentreFinder:
    """Zellmitte (Raster ``origin`` + (i + ½)·``sizes``) suchen, deren Zelle samt Ecken ganz im
    Bereich liegt (geschlossene Oberfläche aus regions.stl), möglichst nah am Startpunkt."""

    def __init__(self, stl: Path, origin: np.ndarray, sizes: np.ndarray):
        from cfd_studio.geometry.cht_geometry import read_surface

        self.patches = read_surface(stl) if Path(stl).exists() else {}
        self.origin, self.sizes = np.asarray(origin, float), np.asarray(sizes, float)

    def find(self, key: str, start, n: int = 8000, seed: int = 3) -> tuple | None:
        import pyvista as pv

        parts = [t for name, t in self.patches.items() if key in name.split("__")]
        if not parts:
            return None
        tri = np.concatenate(parts)
        pts = tri.reshape(-1, 3)
        cells = np.hstack([np.full((len(tri), 1), 3), np.arange(len(pts)).reshape(-1, 3)])
        scale = float((pts.max(axis=0) - pts.min(axis=0)).max())
        surf = pv.PolyData(pts, cells).clean(tolerance=1e-9 * scale)
        lo, hi = pts.min(axis=0), pts.max(axis=0)
        # zuerst die Zellen um den bekannten Innenpunkt (schnell), sonst Zufallssuche im Bereich
        if start is not None:
            base = np.floor((np.asarray(start[:3], dtype=float) - self.origin) / self.sizes)
            r = np.arange(-3, 4)
            offs = np.array(np.meshgrid(r, r, r, indexing="ij")).reshape(3, -1).T
            found = self._fully_inside(surf, self.origin + (base + offs + 0.5) * self.sizes)
            if found is not None:
                return found
        rng = np.random.default_rng(seed)
        cand = lo + rng.random((n, 3)) * (hi - lo)
        idx = np.floor((cand - self.origin) / self.sizes)
        centres = np.unique(np.round(self.origin + (idx + 0.5) * self.sizes, 12), axis=0)
        return self._fully_inside(surf, centres)

    def _fully_inside(self, surf, centres: np.ndarray) -> tuple | None:
        import warnings

        import pyvista as pv

        corners = np.array([[i, j, k] for i in (-0.5, 0.5) for j in (-0.5, 0.5) for k in (-0.5, 0.5)])
        test = (centres[:, None, :] + corners[None, :, :] * self.sizes).reshape(-1, 3)
        allp = np.vstack([centres, test])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            sel = pv.PolyData(allp).select_enclosed_points(surf, tolerance=1e-9, check_surface=False)
        inside = np.asarray(sel.point_data["SelectedPoints"], dtype=bool)
        ok = inside[:len(centres)] & inside[len(centres):].reshape(len(centres), 8).all(axis=1)
        good = centres[ok]
        if not len(good):
            return None
        # bevorzugt tief im Bereich (Abstand zur Oberfläche)
        _, closest = surf.find_closest_cell(good[:4000], return_closest_point=True)
        depth = np.linalg.norm(good[:4000] - closest, axis=1)
        k = int(np.argmax(depth))
        return tuple(float(x) for x in good[k])


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _filtered_surface(src: Path, dst: Path, setup: ChtSetup) -> list[str]:
    """STL ohne Flächen zwischen zwei Körpern desselben Bereichs (sonst entstünden
    dort Trennwände); Flächen zu nicht gerechneten Körpern werden Außenwände.
    Liefert die verbleibenden Patchnamen."""
    names, out, keep, current = [], [], True, None
    for line in src.read_text(encoding="ascii").splitlines():
        if line.startswith("solid "):
            current = line[6:].strip()
            parts = current.split("__")
            zones = [setup.zone_of(p) if (p.startswith("fluid") or p.startswith("body")) else p for p in parts]
            keep = not (len(zones) == 2 and zones[0] == zones[1] and zones[0] is not None)
            if keep:
                names.append(current)
                out.append(line)
            continue
        if keep:
            out.append(line)
    dst.write_text("\n".join(out) + "\n", encoding="ascii", newline="\n")
    return names


def active_local_meshes(setup) -> list:
    return [m for m in getattr(setup, "local_meshes", []) or [] if getattr(m, "enabled", True)]


def local_mesh_entries(setup, geo_dir: Path, geo, tri_dir: Path, cell: float) -> tuple[str, str]:
    """Geometrie- und refinementRegions-Einträge der lokalen Netze. Bauteile: eigene STL aus allen
    Flächen des Bauteils (geschlossen) – „inside“ für Festkörperzellen, „distance“ für Fluidzellen;
    Quader: searchableBox."""
    from cfd_studio.geometry.cht_geometry import read_surface

    geom, regs = [], []
    patches = None
    for i, m in enumerate(active_local_meshes(setup)):
        if m.box and len(m.box) == 6 and (m.fluid_level or m.solid_level or m.surface_level):
            lv = max(int(m.fluid_level), int(m.solid_level), int(m.surface_level))
            lo = " ".join(_fmt(v) for v in m.box[:3])
            hi = " ".join(_fmt(v) for v in m.box[3:])
            geom.append(f"    local{i}_box\n    {{\n        type searchableBox;\n        min ({lo});\n        max ({hi});\n    }}\n")
            regs.append(f"        local{i}_box\n        {{\n            mode inside;\n            levels ((1e15 {lv}));\n        }}\n")
            continue
        if not m.bodies or not (m.fluid_level or m.solid_level):
            continue
        if patches is None:
            patches = read_surface(Path(geo_dir) / geo.surface)
        tris = [t for n, t in patches.items() if any(p in m.bodies for p in n.split("__")) and len(t)]
        if not tris:
            continue
        stl = tri_dir / f"local{i}.stl"
        with open(stl, "w", encoding="ascii", newline="\n") as fh:
            fh.write(f"solid local{i}\n")
            for t in np.concatenate(tris):
                fh.write(" facet normal 0 0 0\n  outer loop\n" + "".join(
                    f"   vertex {a:.9g} {b:.9g} {c:.9g}\n" for a, b, c in t) + "  endloop\n endfacet\n")
            fh.write(f"endsolid local{i}\n")
        if m.solid_level:
            # „inside“ bräuchte eine geschlossene Hülle – die zusammengesetzten Bauteilflächen sind das an
            # Symmetrieebene und Kontakten nicht. Daher Abstand zur Bauteiloberfläche: alle Zellen bis eine
            # Grundzelle von der Fläche (dünne Teile vollständig, dicke bis in diese Tiefe)
            geom.append(f"    local{i}_in\n    {{\n        type triSurfaceMesh;\n        file \"local{i}.stl\";\n    }}\n")
            regs.append(f"        local{i}_in\n        {{\n            mode distance;\n"
                        f"            levels (({_fmt(float(cell))} {int(m.solid_level)}));\n        }}\n")
        if m.fluid_level:
            d = float(m.fluid_distance) if m.fluid_distance > 0 else float(cell)
            geom.append(f"    local{i}_out\n    {{\n        type triSurfaceMesh;\n        file \"local{i}.stl\";\n    }}\n")
            regs.append(f"        local{i}_out\n        {{\n            mode distance;\n"
                        f"            levels (({_fmt(d)} {int(m.fluid_level)}));\n        }}\n")
    return "".join(geom), "".join(regs)


def background_grid(geo, setup: ChtSetup) -> tuple[np.ndarray, np.ndarray, tuple, np.ndarray]:
    """Basisnetz (blockMesh) um die Baugruppe: Ursprung, Zellgröße je Richtung, Zellenzahl und obere Grenze
    der Geometrie samt Rand. Dient dem Vernetzen und „Basisnetz anzeigen“."""
    lo, hi = np.array(geo.bounds[:3], dtype=float), np.array(geo.bounds[3:], dtype=float)
    cell = setup.cell_size
    lo, hi = lo - 1.5 * cell, hi + 1.5 * cell
    sizes = np.full(3, float(cell))
    if setup.axial_stretch > 1.0:
        sizes[int(np.argmax(hi - lo))] *= setup.axial_stretch
    if geo.symmetry:
        # Symmetrieebene auf eine Gitterlinie des Hintergrundnetzes legen: lag sie z. B. bei 0,74 einer
        # Zelle, entstanden beim Anschmiegen hauchdünne, verdrehte Zellen entlang der ganzen Ebene (
        # Geschwindigkeiten > 1000 m/s, Absturz von OpenFOAM bei großem Gasdurchsatz)
        ax = "xyz".index(geo.symmetry[0])
        plane = 0.0
        k = math.ceil((plane - lo[ax]) / sizes[ax] - SYM_GRID_FRAC)
        lo[ax] = plane - (k + SYM_GRID_FRAC) * sizes[ax]
    count = tuple(max(1, math.ceil((hi[i] - lo[i]) / sizes[i])) for i in range(3))
    return lo, sizes, count, hi


def write_mesh_case(case_dir: Path, geo: ChtGeometry, geo_dir: Path, setup: ChtSetup) -> list[list[str]]:
    """Netzwörterbücher schreiben; liefert die Schritte bis einschließlich splitMeshRegions."""
    from cfd_studio.meshing.snappy import background_block_mesh_dict, surface_feature_extract_dict

    case_dir = Path(case_dir)
    tri = case_dir / "constant" / "triSurface"
    tri.mkdir(parents=True, exist_ok=True)
    patches = _filtered_surface(Path(geo_dir) / geo.surface, tri / SURFACE_FILE, setup)
    cell = setup.cell_size
    lo, sizes, _count, hi = background_grid(geo, setup)
    if setup.axial_stretch > 1.0:
        _write(case_dir / "system" / "blockMeshDict", _block_mesh_aniso(lo, hi, sizes))
    else:
        _write(case_dir / "system" / "blockMeshDict", background_block_mesh_dict(lo, hi, cell))
    _write(case_dir / "system" / "surfaceFeatureExtractDict", surface_feature_extract_dict(SURFACE_FILE))

    surf_cell = cell / 2 ** setup.surface_level
    # Punkte für locationsInMesh: Mitte einer Netzzelle (Raster des Hintergrundnetzes, verfeinert),
    # die ganz im Bereich liegt – sonst kann der Punkt in dünnen Wänden in einer Zelle des
    # Nachbarbereichs landen
    sizes = np.full(3, surf_cell)
    if setup.axial_stretch > 1.0:
        sizes[int(np.argmax(hi - lo))] *= setup.axial_stretch
    finder = _CellCentreFinder(Path(geo_dir) / geo.surface, lo, sizes)
    locations = []
    for f in setup.fluids:
        fs = next(x for x in geo.fluids if x.key == f.key)
        locations.append((finder.find(f.key, fs.point) or fs.point, f.name))
    skipped = []
    for s in setup.solids:
        for key in s.bodies:
            b = geo.body(key)
            pt = finder.find(key, b.point) if b.point else None
            if pt is None and b.point:      # dünnes Bauteil: im Raster seines lokalen Netzes suchen
                local = [int(setup.body_levels.get(key, 0))]
                local += [max(int(m.surface_level), int(m.solid_level))
                          for m in active_local_meshes(setup) if key in m.bodies]
                if max(local) > setup.surface_level:
                    fine = _CellCentreFinder(Path(geo_dir) / geo.surface, lo,
                                             sizes / 2 ** (max(local) - setup.surface_level))
                    pt = fine.find(key, b.point)
            if pt is not None:
                locations.append((pt, s.name))
            else:
                skipped.append(b.name)
    lvl = setup.surface_level
    fl = setup.fluid_level or lvl
    regions = []
    for n in patches:
        is_opening = n.startswith("fluid") and "__" in n and not n.split("__")[1].startswith(("body", "fluid", "aussen"))
        is_sym = n.endswith("__" + SYMMETRY_PATCH)
        is_opening = is_opening and not is_sym
        is_fluid_wall = "fluid" in n
        level = fl if is_fluid_wall else lvl
        # lokales Netz: Flächen eines Bauteils feiner (z. B. dünne Kappe, Rippen)
        parts = n.split("__")
        local = [int(setup.body_levels[p]) for p in parts if p in setup.body_levels]
        lms = [m for m in active_local_meshes(setup) if any(p in m.bodies for p in parts)]
        local += [int(m.surface_level) for m in lms if m.surface_level]
        if local:
            level = max([level] + local)
        gap = max((m for m in lms if m.gap_cells), key=lambda m: m.gap_cells, default=None)
        gap_txt = (f"                    gapLevel ({int(gap.gap_cells)} 0 {max(int(gap.gap_max_level), level)});\n"
                   "                    gapMode mixed;\n" if gap is not None and not is_sym and not is_opening else "")
        ptype = "symmetry" if is_sym else "patch" if is_opening else "wall"
        regions.append(f"                {n}\n                {{\n                    level ({level} {level});\n"
                       + gap_txt + f"                    patchInfo {{ type {ptype}; }}\n"
                       "                }\n")
    local_geom, local_regions = local_mesh_entries(setup, geo_dir, geo, tri, cell)
    geom_regions = "".join(f"            {n} {{ name {n}; }}\n" for n in patches)
    loc = "".join(f"        (({_fmt(p[0])} {_fmt(p[1])} {_fmt(p[2])}) {z})\n" for p, z in locations)
    snappy = (
        _header("dictionary", "snappyHexMeshDict", "system")
        + "castellatedMesh true;\nsnap            true;\naddLayers       false;\n\n"
        + "geometry\n{\n"
        + f"    {SURFACE_FILE}\n    {{\n        type triSurfaceMesh;\n        name geom;\n"
        + f"        regions\n        {{\n{geom_regions}        }}\n    }}\n" + local_geom + "}\n\n"
        + "castellatedMeshControls\n{\n"
        + "    maxLocalCells       5000000;\n    maxGlobalCells      40000000;\n"
        + "    minRefinementCells  0;\n    maxLoadUnbalance    0.10;\n    nCellsBetweenLevels 3;\n\n"
        + f"    features\n    (\n        {{ file \"regions.eMesh\"; level {lvl}; }}\n    );\n\n"
        + "    refinementSurfaces\n    {\n        geom\n        {\n"
        + f"            level ({lvl} {lvl});\n            regions\n            {{\n" + "".join(regions)
        + "            }\n        }\n    }\n\n"
        + "    resolveFeatureAngle 30;\n    refinementRegions\n    {\n" + local_regions + "    }\n\n"
        + f"    locationsInMesh\n    (\n{loc}    );\n"
        + "    allowFreeStandingZoneFaces false;\n}\n\n"
        + "snapControls\n{\n    nSmoothPatch 3;\n    tolerance 2.0;\n    nSolveIter 100;\n    nRelaxIter 5;\n"
        + "    nFeatureSnapIter 10;\n    implicitFeatureSnap false;\n    explicitFeatureSnap true;\n"
        + "    multiRegionFeatureSnap true;\n}\n\n"
        + "addLayersControls\n{\n    relativeSizes true;\n    layers\n    {\n    }\n    expansionRatio 1.2;\n"
        + "    finalLayerThickness 0.5;\n    minThickness 0.1;\n    nGrow 0;\n    featureAngle 60;\n"
        + "    nRelaxIter 3;\n    nSmoothSurfaceNormals 1;\n    nSmoothNormals 3;\n    nSmoothThickness 10;\n"
        + "    maxFaceThicknessRatio 0.5;\n    maxThicknessToMedialRatio 0.3;\n    minMedialAxisAngle 90;\n"
        + "    nBufferCellsNoExtrude 0;\n    nLayerIter 50;\n}\n\n"
        + "meshQualityControls\n{\n    maxNonOrtho 65;\n    maxBoundarySkewness 20;\n    maxInternalSkewness 4;\n"
        + "    maxConcave 80;\n    minVol 1e-15;\n    minTetQuality 1e-15;\n    minArea -1;\n    minTwist 0.02;\n"
        + "    minDeterminant 0.001;\n    minFaceWeight 0.05;\n    minVolRatio 0.01;\n    minTriangleTwist -1;\n"
        + "    nSmoothScale 4;\n    errorReduction 0.75;\n    relaxed\n    {\n        maxNonOrtho 75;\n    }\n}\n\n"
        + "mergeTolerance 1e-6;\n"
    )
    _write(case_dir / "system" / "snappyHexMeshDict", snappy)
    _write(case_dir / "system" / "controlDict", _control_dict(setup))
    _write(case_dir / "system" / "fvSchemes", _header("dictionary", "fvSchemes", "system")
           + "ddtSchemes { default steadyState; }\ngradSchemes { default Gauss linear; }\n"
           + "divSchemes { default none; }\nlaplacianSchemes { default Gauss linear corrected; }\n"
           + "interpolationSchemes { default linear; }\nsnGradSchemes { default corrected; }\n")
    _write(case_dir / "system" / "fvSolution", _header("dictionary", "fvSolution", "system") + "\n")
    (case_dir / "cht_skipped_bodies.txt").write_text("\n".join(skipped) + "\n", encoding="utf-8", newline="\n")
    return [["surfaceFeatureExtract"], ["blockMesh"], ["snappyHexMesh", "-overwrite"],
            ["splitMeshRegions", "-cellZonesOnly", "-overwrite"]]


# Turbulenzmodelle für OpenFOAM (Schlüssel = RASModel in OpenFOAM, "laminar" = keine Turbulenz)
TURBULENCE_MODELS = {
    "kOmegaSST": "k-ω SST (Standard, gut bei Wandströmung und Ablösung)",
    "kEpsilon": "k-ε (Standard, robust bei voll turbulenter Strömung)",
    "realizableKE": "Realizable k-ε (bessere Strahlen, Ablösung als k-ε)",
    "RNGkEpsilon": "RNG k-ε (Drall und gekrümmte Strömung)",
    "kOmega": "k-ω (Wilcox, einfach, empfindlich gegen Einlasswerte)",
    "SpalartAllmaras": "Spalart-Allmaras (1 Gleichung, schnell, Außenumströmung und Ablösung gering)",
    "LaunderSharmaKE": "Launder-Sharma k-ε (Low-Re, braucht y⁺ ≈ 1 an der Wand)",
    "v2f": "v²-f (Wandnähe ohne Dämpfungsfunktionen, braucht feines Wandnetz)",
    "kOmegaSSTLM": "k-ω SST γ-Reθ (Übergang laminar → turbulent, y⁺ ≈ 1)",
    "laminar": "laminar (keine Turbulenz, kleine Reynoldszahlen)",
}
EPSILON_MODELS = {"kEpsilon", "realizableKE", "RNGkEpsilon", "LaunderSharmaKE", "v2f"}
# Transportfelder je Modell (ohne nut, alphat); alle übrigen werden nicht geschrieben
MODEL_FIELDS = {
    "kOmegaSST": ("k", "omega"), "kOmega": ("k", "omega"), "kEpsilon": ("k", "epsilon"),
    "realizableKE": ("k", "epsilon"), "RNGkEpsilon": ("k", "epsilon"), "LaunderSharmaKE": ("k", "epsilon"),
    "SpalartAllmaras": ("nuTilda",), "v2f": ("k", "epsilon", "v2", "f"),
    "kOmegaSSTLM": ("k", "omega", "ReThetat", "gammaInt"), "laminar": (),
}
TURBULENCE_FIELDS = {"k", "omega", "epsilon", "nuTilda", "v2", "f", "ReThetat", "gammaInt"}
# Modelle, die die Wand auflösen (y⁺ ≈ 1) statt Wandfunktionen zu nutzen
LOW_RE_MODELS = {"LaunderSharmaKE", "kOmegaSSTLM"}


def turbulence_properties(model: str) -> str:
    """Inhalt von ``constant/<Bereich>/turbulenceProperties`` für das gewählte Modell."""
    if model not in TURBULENCE_MODELS:
        raise ValueError(f"Unbekanntes Turbulenzmodell „{model}“. Möglich: {', '.join(TURBULENCE_MODELS)}")
    if model == "laminar":
        return "simulationType laminar;\n"
    return f"simulationType RAS;\n\nRAS\n{{\n    model {model};\n    turbulence on;\n    printCoeffs off;\n}}\n"


# Strahlung (nur OpenFOAM): Gas als grau absorbierendes Medium, Festkörper undurchsichtig
RADIATION_MODELS = {
    "off": "aus",
    "P1": "P1 (schnell, für dickes Gas; Näherung)",
    "fvDOM": "fvDOM (genauer, deutlich langsamer)",
}


def radiating_regions(setup: "ChtSetup") -> set[str]:
    """Fluidbereiche mit Strahlung: nur Gase (Flüssigkeiten gelten als undurchsichtig)."""
    if setup.radiation == "off":
        return set()
    return {f.name for f in setup.fluids if f.kind == "gas"}


def radiation_properties(setup: "ChtSetup", region: str, gas: bool) -> str:
    """Inhalt von ``constant/<Bereich>/radiationProperties``. ``gas``: Gas mit P1/fvDOM, sonst undurchsichtiger
    Festkörper (Randfläche strahlt/absorbiert mit ``wall_emissivity``). Bereiche ohne Strahlung: ``radiation off``."""
    if setup.radiation not in RADIATION_MODELS:
        raise ValueError(f"Unbekanntes Strahlungsmodell „{setup.radiation}“. Möglich: {', '.join(RADIATION_MODELS)}")
    if gas:
        a = _fmt(setup.gas_absorption)
        model = ("radiationModel  P1;\n\nsolverFreq 5;\n" if setup.radiation == "P1" else
                 "radiationModel  fvDOM;\n\nfvDOMCoeffs\n{\n    nPhi        3;\n    nTheta      5;\n"
                 "    tolerance   1e-3;\n    maxIter     10;\n}\n\nsolverFreq 20;\n")
        return ("radiation       on;\n\n" + model
                + "\nabsorptionEmissionModel constantAbsorptionEmission;\n\nconstantAbsorptionEmissionCoeffs\n{\n"
                f"    absorptivity    absorptivity [0 -1 0 0 0 0 0] {a};\n"
                f"    emissivity      emissivity   [0 -1 0 0 0 0 0] {a};\n"
                "    E               E            [1 -1 -3 0 0 0 0] 0;\n}\n\nscatterModel    none;\n\nsootModel       none;\n")
    return ("radiation       on;\n\nradiationModel  opaqueSolid;\n\nabsorptionEmissionModel constantAbsorptionEmission;\n\n"
            "constantAbsorptionEmissionCoeffs\n{\n    absorptivity    absorptivity [0 -1 0 0 0 0 0] 0.0;\n"
            f"    emissivity      emissivity   [0 -1 0 0 0 0 0] {_fmt(setup.wall_emissivity)};\n"
            "    E               E            [1 -1 -3 0 0 0 0] 0;\n}\n\nscatterModel    none;\n\nsootModel       none;\n")


GRAVITY_CHOICES = {"": "aus (erzwungene Konvektion)", "-z": "in −z (z nach oben)", "-y": "in −y (y nach oben)",
                   "-x": "in −x (x nach oben)", "+z": "in +z", "+y": "in +y", "+x": "in +x"}


def gravity_vector(direction: str) -> str:
    """OpenFOAM-Vektor der Erdbeschleunigung für ``direction`` ("" = keine)."""
    v = [0.0, 0.0, 0.0]
    if direction:
        v["xyz".index(direction[1])] = -9.81 if direction[0] == "-" else 9.81
    return "(" + " ".join(_fmt(x) for x in v) + ")"


def water_expansion(t_celsius: float) -> float:
    """Volumenausdehnungskoeffizient von Wasser β = −(1/ρ)·dρ/dT in 1/K (0,5 … 99,5 °C)."""
    from cfd_studio.physics.materials import water

    t = min(max(t_celsius, 1.0), 98.5)
    r0, r1 = water(t - 1.0).density, water(t + 1.0).density
    return -(r1 - r0) / 2.0 / water(t).density


def layer_mesh_dict(patches: list[str], n_layers: int, expansion: float = 1.2, final: float = 0.4) -> str:
    """snappyHexMeshDict nur für Grenzschichtzellen auf einem vorhandenen Netz (kein Zerlegen/Anpassen).

    ``patches``: Wandpatches, auf denen Schichten wachsen (Öffnungen und Symmetrie nicht)."""
    layers = "".join(f"        \"{p}\" {{ nSurfaceLayers {int(n_layers)}; }}\n" for p in patches)
    return (
        _header("dictionary", "snappyHexMeshDict", "system")
        + "castellatedMesh false;\nsnap            false;\naddLayers       true;\n"
        # Wandflächen nicht zusammenfassen: sie müssen zu den Flächen der Festkörper passen
        + "mergePatchFaces false;\n\n"
        + "geometry\n{\n}\n\n"
        + "castellatedMeshControls\n{\n    maxLocalCells 1000000;\n    maxGlobalCells 2000000;\n"
        + "    minRefinementCells 0;\n    nCellsBetweenLevels 1;\n    features ();\n"
        + "    refinementSurfaces {}\n    refinementRegions {}\n    resolveFeatureAngle 30;\n"
        + "    locationInMesh (0 0 0);\n    allowFreeStandingZoneFaces true;\n}\n\n"
        + "snapControls\n{\n    nSmoothPatch 3;\n    tolerance 2.0;\n    nSolveIter 30;\n    nRelaxIter 5;\n}\n\n"
        + "addLayersControls\n{\n    relativeSizes true;\n    layers\n    {\n" + layers + "    }\n"
        + f"    expansionRatio {_fmt(expansion)};\n    finalLayerThickness {_fmt(final)};\n"
        + "    minThickness 0.05;\n    nGrow 0;\n    featureAngle 130;\n    slipFeatureAngle 30;\n"
        + "    nRelaxIter 5;\n    nSmoothSurfaceNormals 1;\n    nSmoothNormals 3;\n    nSmoothThickness 10;\n"
        + "    maxFaceThicknessRatio 0.5;\n    maxThicknessToMedialRatio 0.3;\n    minMedialAxisAngle 90;\n"
        + "    nBufferCellsNoExtrude 0;\n    nLayerIter 50;\n    nRelaxedIter 20;\n}\n\n"
        + "meshQualityControls\n{\n    maxNonOrtho 65;\n    maxBoundarySkewness 20;\n    maxInternalSkewness 4;\n"
        + "    maxConcave 80;\n    minVol 1e-15;\n    minTetQuality 1e-15;\n    minArea -1;\n    minTwist 0.02;\n"
        + "    minDeterminant 0.001;\n    minFaceWeight 0.05;\n    minVolRatio 0.01;\n    minTriangleTwist -1;\n"
        + "    nSmoothScale 4;\n    errorReduction 0.75;\n    relaxed\n    {\n        maxNonOrtho 75;\n    }\n}\n\n"
        + "mergeTolerance 1e-6;\n"
    )


# ---------------------------------------------------------------- Fallaufbau

def extra_openings(f: ChtFluidSetup) -> dict[str, str]:
    """Öffnungen neben Haupt-Zulauf und -Ablauf: Kürzel für Function Objects → Öffnungsname."""
    if f.openings is None or f.periodic_pair:
        return {}
    main = {f.inlet, f.outlet}
    return {f"op{i}": o.name for i, o in enumerate(o for o in f.openings if o.name not in main)}


def _opening_function_objects(f: ChtFluidSetup, role: str, patch: str) -> str:
    """Massenstromgewichtete Temperaturen und Drücke, Massenstrom und Flächenmittel einer Öffnung."""
    return (
        f"    {f.name}_{role}\n    {{\n        type surfaceFieldValue;\n        libs (fieldFunctionObjects);\n"
        f"        region {f.name};\n        writeControl timeStep;\n        writeInterval 10;\n"
        f"        log false;\n        writeFields false;\n        regionType patch;\n        name {patch};\n"
        "        operation weightedAverage;\n        weightField phi;\n        fields (T p total(p));\n    }\n"
        f"    {f.name}_{role}_flow\n    {{\n        type surfaceFieldValue;\n        libs (fieldFunctionObjects);\n"
        f"        region {f.name};\n        writeControl timeStep;\n        writeInterval 10;\n"
        f"        log false;\n        writeFields false;\n        regionType patch;\n        name {patch};\n"
        "        operation sum;\n        fields (phi);\n    }\n"
        f"    {f.name}_{role}_area\n    {{\n        type surfaceFieldValue;\n        libs (fieldFunctionObjects);\n"
        f"        region {f.name};\n        writeControl timeStep;\n        writeInterval 10;\n"
        f"        log false;\n        writeFields false;\n        regionType patch;\n        name {patch};\n"
        "        operation areaAverage;\n        fields (p);\n    }\n")


def is_external(f: ChtFluidSetup) -> bool:
    """Berechnungsraum einer externen Strömung: an seinen festen Öffnungsnamen erkennbar."""
    from cfd_studio.geometry.external import INLET, OUTLET

    return f.inlet == INLET and f.outlet == OUTLET


def _force_function_object(f: ChtFluidSetup) -> str:
    """Kraft auf die umströmten Bauteile (Wände des Berechnungsraums ohne die vier Seiten)."""
    return (
        f"    {f.name}_forces\n    {{\n        type forces;\n        libs (forces);\n"
        f"        region {f.name};\n        writeControl timeStep;\n        writeInterval 10;\n"
        f"        log false;\n        patches ({f.key}__aussen);\n        rho rho;\n        p p;\n        U U;\n"
        f"        pRef {f.p_outlet:.9g};\n        CofR (0 0 0);\n    }}\n")


def _control_dict(setup: ChtSetup, cond: dict | None = None) -> str:
    """``cond``: Angaben aus :func:`condensation.case_info`; dann mit eigener Bibliothek und ihren
    Function Objects."""
    every = write_interval(setup.iterations, setup.save_interval or SAVE_EVERY)
    funcs = []
    k_field = " k" if setup.turbulence_model != "laminar" else ""
    for f in setup.fluids:
        funcs.append(
            f"    {f.name}_ptot\n    {{\n        type pressure;\n        libs (fieldFunctionObjects);\n"
            f"        region {f.name};\n        mode total;\n        rho rho;\n        p p;\n        U U;\n"
            "        result total(p);\n        executeControl timeStep;\n        executeInterval 10;\n"
            "        writeControl none;\n        log false;\n    }\n"
            f"    {f.name}_minmax\n    {{\n        type fieldMinMax;\n        libs (fieldFunctionObjects);\n"
            f"        region {f.name};\n        writeControl timeStep;\n        writeInterval 10;\n"
            "        log false;\n        location false;\n        mode magnitude;\n        fields (U);\n    }\n"
            f"    {f.name}_magU\n    {{\n        type mag;\n        libs (fieldFunctionObjects);\n"
            f"        region {f.name};\n        field U;\n        executeControl timeStep;\n        executeInterval 10;\n"
            "        writeControl none;\n        log false;\n    }\n"
            f"    {f.name}_mean\n    {{\n        type volFieldValue;\n        libs (fieldFunctionObjects);\n"
            f"        region {f.name};\n        writeControl timeStep;\n        writeInterval 10;\n"
            "        log false;\n        writeFields false;\n        regionType all;\n        operation volAverage;\n"
            f"        fields (mag(U){k_field});\n    }}\n"
            f"    {f.name}_tminmax\n    {{\n        type fieldMinMax;\n        libs (fieldFunctionObjects);\n"
            f"        region {f.name};\n        writeControl timeStep;\n        writeInterval 10;\n"
            "        log false;\n        location false;\n        mode magnitude;\n        fields (T);\n    }\n")
        funcs.append(
            f"    {f.name}_whf\n    {{\n        type wallHeatFlux;\n        libs (fieldFunctionObjects);\n"
            f"        region {f.name};\n        patches (\".*\");\n        writeControl writeTime;\n    }}\n")
        if setup.turbulence_model != "laminar":
            funcs.append(
                f"    {f.name}_yplus\n    {{\n        type yPlus;\n        libs (fieldFunctionObjects);\n"
                f"        region {f.name};\n        writeControl writeTime;\n    }}\n")
        roles = [(role, getattr(f, role)) for role in ("inlet", "outlet")]
        for role, opening in roles + list(extra_openings(f).items()):
            funcs.append(_opening_function_objects(f, role, _opening_patch(f, opening)))
        if is_external(f):
            funcs.append(_force_function_object(f))
    for so in setup.solids:
        funcs.append(
            f"    {so.name}_whf\n    {{\n        type wallHeatFlux;\n        libs (fieldFunctionObjects);\n"
            f"        region {so.name};\n        patches (\".*\");\n        writeControl writeTime;\n    }}\n")
    if cond:
        funcs.append(condensation.function_objects(setup, cond))
    return (
        _header("dictionary", "controlDict", "system")
        + (f'libs            ("{cond["lib"]}");\n' if cond else "")
        + f"application     {APPLICATION};\nstartFrom       latestTime;\nstartTime       0;\n"
        + f"stopAt          endTime;\nendTime         {setup.iterations};\ndeltaT          1;\n"
        + f"writeControl    timeStep;\nwriteInterval   {every};\npurgeWrite      2;\n"
        + "writeFormat     ascii;\n"
        + "writePrecision  8;\nwriteCompression off;\ntimeFormat      general;\ntimePrecision   8;\n"
        + "runTimeModifiable true;\n\nfunctions\n{\n" + "".join(funcs) + "}\n"
    )


def _ordered_conditions(f: ChtFluidSetup) -> list[ChtOpening]:
    """Haupt-Zulauf und -Ablauf zuerst, dann die übrigen Öffnungen."""
    first, second = f.main_pair()
    main = [o for o in (first, second) if o is not None]
    return main + [o for o in f.conditions() if all(o is not m and o.name != m.name for m in main)]


def _make_walls(case_dir: Path, region: str, names: list[str]) -> None:
    """Patch-Typ „patch“ → „wall“ in der Netzkopie des Falls."""
    path = Path(case_dir) / "constant" / region / "polyMesh" / "boundary"
    text = path.read_text(encoding="utf-8", errors="replace")
    for n in names:
        text = re.sub(rf"(\n\s*{re.escape(n)}\s*\n\s*\{{\s*\n\s*type\s+)patch;", r"\g<1>wall;", text)
    path.write_text(text, encoding="utf-8", newline="\n")


def _opening_patch(f: ChtFluidSetup, opening: str) -> str:
    from cfd_studio.geometry.cht_geometry import safe_name

    return f"{f.key}__{safe_name(opening)}"


def read_boundary(case_dir: Path, region: str) -> dict[str, str]:
    """Patches eines Bereichs nach splitMeshRegions: Name → Typ."""
    text = (Path(case_dir) / "constant" / region / "polyMesh" / "boundary").read_text(encoding="utf-8",
                                                                                       errors="replace")
    body = text[text.index("(", text.index("FoamFile") + 10 if "FoamFile" in text else 0):]
    return {m.group(1): m.group(2) for m in re.finditer(r"\n\s*([\w.:-]+)\s*\n\s*\{\s*\n\s*type\s+(\w+);", body)}


def _field(name: str, cls: str, region: str, dims: str, internal: str, patches: dict[str, str]) -> str:
    return (_header(cls, name, f"0/{region}")
            + f"dimensions      {dims};\n\ninternalField   {internal};\n\nboundaryField\n{{\n"
            + "".join(f"    {p}\n    {{\n{body}    }}\n" for p, body in patches.items())
            + "}\n")


def _bc(**kw) -> str:
    return "".join(f"        {k} {v};\n" for k, v in kw.items())


def external_wall_bc(w: "ChtWallCondition", t_value: float, kappa: str, t_estimate: float) -> str:
    """OpenFOAM-Randbedingung für eine Wandbedingung (Temperaturen in K).

    Natürliche Konvektion gibt es in OpenFOAM nicht als Randbedingung: h wird mit einer
    geschätzten Oberflächentemperatur ``t_estimate`` (°C) fest vorgegeben."""
    if w.kind == "adiabatic":
        return _bc(type="zeroGradient")
    if w.kind == "temperature":
        if w.contact_resistance <= 0:
            return _bc(type="fixedValue", value=f"uniform {_fmt(w.temperature + 273.15)}")
        # Temperatur hinter dem Widerstand: sehr großes h, der Widerstand als Schicht mit κ = 1
        return _bc(type="externalWallHeatFluxTemperature", mode="coefficient",
                   Ta=f"constant {_fmt(w.temperature + 273.15)}", h="constant 1e+10", kappaMethod=kappa,
                   thicknessLayers=f"({_fmt(w.contact_resistance)})", kappaLayers="(1)",
                   value=f"uniform {_fmt(t_value)}")
    common = {"kappaMethod": kappa}
    layers_d, layers_k = [], []
    if w.contact_resistance > 0:
        layers_d.append(w.contact_resistance)
        layers_k.append(1.0)
    if w.kind == "convection" and w.ins_thickness > 0:
        # als ebene Schicht mit gleichem Widerstand (beim Rohr dünner als die echte Dämmung)
        layers_d.append((w.series_resistance() - max(w.contact_resistance, 0.0)) * w.ins_conductivity
                        if w.area_ratio() > 1.0 else w.ins_thickness)
        layers_k.append(w.ins_conductivity)
    if layers_d:
        common["thicknessLayers"] = "(" + " ".join(_fmt(x) for x in layers_d) + ")"
        common["kappaLayers"] = "(" + " ".join(_fmt(x) for x in layers_k) + ")"
    if w.kind == "heat_flux":
        mode = {"mode": "flux", "q": f"constant {_fmt(w.heat_flux)}"}
    elif w.kind == "heat_flow":
        mode = {"mode": "power", "Q": f"constant {_fmt(w.heat_flow)}"}
    elif w.area_ratio() > 1.0:
        # Rohrdämmung: h auf die Rohroberfläche umgerechnet, Strahlung darin enthalten (OpenFOAM kennt nur
        # ebene Schichten und würde die Strahlung auf die kleinere Fläche rechnen)
        h = float(w.outer_htc(w.outer_surface_temperature(t_estimate))) * w.area_ratio()
        mode = {"mode": "coefficient", "Ta": f"constant {_fmt(w.ambient + 273.15)}", "h": f"constant {_fmt(h)}"}
    else:
        if w.series_resistance() > 0.05:   # gedämmt: Außenseite liegt nahe der Umgebung
            t_estimate = w.ambient + 0.2 * (t_estimate - w.ambient)
        h = float(w.outer_htc(t_estimate)) if w.natural else max(w.htc, 1e-6)
        if w.emissivity > 0 and not w.natural:
            h = max(w.htc, 1e-6)          # Strahlung rechnet OpenFOAM selbst (emissivity)
        elif w.emissivity > 0:            # natürliche Konvektion: Strahlungsanteil abziehen, OpenFOAM addiert ihn
            a, b = t_estimate + 273.15, w.ambient + 273.15
            h = max(h - w.emissivity * SIGMA * (a * a + b * b) * (a + b), 1e-6)
        mode = {"mode": "coefficient", "Ta": f"constant {_fmt(w.ambient + 273.15)}", "h": f"constant {_fmt(h)}"}
        if w.emissivity > 0:
            mode["emissivity"] = _fmt(w.emissivity)
    return _bc(type="externalWallHeatFluxTemperature", **mode, **common, value=f"uniform {_fmt(t_value)}")


def _append_periodic_force(case_dir: Path, f: ChtFluidSetup, region: str, rho: float) -> None:
    """Treibende Kraft für das periodische Gebiet: ``meanVelocityForce`` hält die mittlere Geschwindigkeit
    (aus Durchsatz und Eintrittsfläche) konstant; ohne Ein-/Auslass gibt es sonst keinen Antrieb."""
    ubar = (f.flow_value / max(rho, 1e-9) if f.flow_kind == "mass_flow" else f.flow_value) / max(f.inlet_area, 1e-12)
    vec = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}[f.periodic_axis]
    Ub = " ".join(_fmt(ubar * c) for c in vec)
    path = Path(case_dir) / "constant" / region / "fvOptions"
    head = path.read_text(encoding="utf-8") if path.exists() else _header("dictionary", "fvOptions",
                                                                         f"constant/{region}")
    _write(path, head.rstrip("\n") + "\n\nperiodicDrive\n{\n    type            meanVelocityForce;\n"
           "    selectionMode   all;\n    fields          (U);\n"
           f"    Ubar            ({Ub});\n    relaxation      1.0;\n}}\n")


def opening_role(o: ChtOpening, conditions: list) -> str:
    """Rolle einer Öffnung: „in“ (Durchfluss hinein), „out“ (Durchfluss hinaus), „outlet“ (reiner
    Druckauslass hinter festem Zulauf, ohne Rückströmgeschwindigkeit) oder „open“ (Druck, Ein- oder
    Ausströmen)."""
    if o.is_flow:
        return o.direction
    pressures = [x for x in conditions if x.kind in PRESSURE_KINDS]
    fixed_inflow = any(x.is_flow and x.direction == "in" for x in conditions)
    return "outlet" if o.kind == "pressure" and len(pressures) == 1 and fixed_inflow and not o.zeta else "open"


def outflow_patches(f: ChtFluidSetup) -> list[str]:
    """Patches der reinen Austritte (dort setzt die Kondensationsrechnung den Rückströmwert)."""
    if f.periodic_pair:
        return []
    conds = _ordered_conditions(f)
    return [_opening_patch(f, o.name) for o in conds if opening_role(o, conds) in ("outlet", "out")]


def fluid_files(case_dir: Path, f: ChtFluidSetup, setup: ChtSetup, gentle: bool = False) -> None:
    case_dir = Path(case_dir)
    region = f.name
    patches = read_boundary(case_dir, region)
    f.sync_main()
    periodic = [_opening_patch(f, n) for n in f.periodic_pair] if f.periodic_pair else []
    if periodic:                       # Interface statt Ein-/Auslass: beide Seiten sind das periodische Paar
        opening_patches = periodic
    else:
        opening_patches = [_opening_patch(f, o.name) for o in _ordered_conditions(f)]
    if len(opening_patches) < 2 or any(p not in patches for p in opening_patches):
        raise ValueError(f"Bereich {region}: Ein-/Auslass {'/'.join(opening_patches)} nicht im Netz gefunden "
                         f"(vorhanden: {', '.join(patches)})")
    t_mean = f.t_mean if f.t_mean is not None else f.t_inlet
    T_in = f.t_inlet + 273.15
    beta_table = None
    if f.table:                             # Medium mit Temperaturtabelle: Werte bei der mittleren Temperatur
        from dataclasses import replace as _replace

        from cfd_studio.physics import fluid_table as ft

        rho_t, cp_t, k_t, mu_t = ft.properties(f.table, t_mean)
        beta_table = ft.expansion(f.table, t_mean)
        f = _replace(f, density=rho_t, cp=cp_t, conductivity=k_t, viscosity=mu_t)
    cp, molar = f.cp, f.molar_mass
    from cfd_studio.physics.combustion import EXHAUST_MEDIA

    if f.kind == "gas" and f.medium and f.medium not in EXHAUST_MEDIA:   # Datenbank-Gas: konstante Transportwerte
        rho_in = f.p_outlet / (8314.46 / f.molar_mass * T_in)
        thermo = (
            "thermoType\n{\n    type heRhoThermo;\n    mixture pureMixture;\n    transport const;\n"
            "    thermo hConst;\n    equationOfState perfectGas;\n    specie specie;\n    energy sensibleEnthalpy;\n}\n\n"
            f"mixture\n{{\n    specie {{ molWeight {_fmt(f.molar_mass)}; }}\n"
            f"    thermodynamics {{ Cp {_fmt(f.cp)}; Hf 0; }}\n"
            f"    transport {{ mu {_fmt(f.viscosity)}; Pr {_fmt(f.cp * f.viscosity / f.conductivity)}; }}\n}}\n")
        rho_lim = f"    rhoMin {_fmt(0.2 * rho_in)};\n    rhoMax {_fmt(5 * rho_in)};\n"
        nu = f.viscosity / rho_in
    elif f.kind == "gas":
        cp, pr = gas_properties(t_mean)
        molar = f.molar_mass
        poly = None
        if f.fuel and f.fuel != "custom":          # Abgaszusammensetzung aus Brennstoff und λ
            from cfd_studio.physics import flue_cantera
            from cfd_studio.physics.combustion import flue_cp, flue_gas

            g = flue_gas(f.fuel, f.air_ratio, f.p_outlet)
            cp, molar = flue_cp(t_mean, g), g.molar_mass
            poly = flue_cantera.polynomials(g, f.p_outlet)      # None ohne Cantera: konstantes c_p, Sutherland
        rho_in = f.p_outlet / (8314.46 / molar * T_in)
        if poly:                                   # c_p, μ, λ als Polynome in T [K]: a0 zuerst
            def coeffs(c):
                return " ".join(f"{x:.15g}" for x in c)

            thermo = (
                f"// Abgas-Stoffwerte: Cantera (gri30), Polynome {flue_cantera.FIT_T_LO_K:.0f}-{flue_cantera.FIT_T_HI_K:.0f} K, max. Abweichung {poly['max_error'] * 100:.2f} %\n"
                "thermoType\n{\n    type heRhoThermo;\n    mixture pureMixture;\n    transport polynomial;\n"
                "    thermo hPolynomial;\n    equationOfState perfectGas;\n    specie specie;\n    energy sensibleEnthalpy;\n}\n\n"
                f"mixture\n{{\n    specie {{ molWeight {_fmt(molar)}; }}\n"
                f"    thermodynamics\n    {{\n        Hf 0;\n        Sf 0;\n        CpCoeffs<8> ( {coeffs(poly['cp'])} );\n    }}\n"
                f"    transport\n    {{\n        muCoeffs<8> ( {coeffs(poly['mu'])} );\n"
                f"        kappaCoeffs<8> ( {coeffs(poly['kappa'])} );\n    }}\n}}\n")
        else:
            thermo = (
                "thermoType\n{\n    type heRhoThermo;\n    mixture pureMixture;\n    transport sutherland;\n"
                "    thermo hConst;\n    equationOfState perfectGas;\n    specie specie;\n    energy sensibleEnthalpy;\n}\n\n"
                f"mixture\n{{\n    specie {{ molWeight {_fmt(molar)}; }}\n"
                f"    thermodynamics {{ Cp {_fmt(cp)}; Hf 0; }}\n"
                "    transport { As 1.458e-06; Ts 110.4; }\n}\n")
        rho_lim = f"    rhoMin {_fmt(0.2 * rho_in)};\n    rhoMax {_fmt(5 * rho_in)};\n"
        nu = (f.viscosity if f.medium else 2e-5) / rho_in
    else:
        rho_in = f.density
        # mit Schwerkraft: Boussinesq (Dichte linear in T → Auftrieb); sonst konstante Dichte
        if setup.gravity:
            beta = (beta_table if beta_table is not None else
                    water_expansion(t_mean) if (not f.medium and f.density > 900) else 5e-4)
            eos = "Boussinesq"
            eos_dict = f"    equationOfState {{ rho0 {_fmt(f.density)}; T0 {_fmt(t_mean + 273.15)}; beta {_fmt(beta)}; }}\n"
        else:
            eos, eos_dict = "rhoConst", f"    equationOfState {{ rho {_fmt(f.density)}; }}\n"
        thermo = (
            "thermoType\n{\n    type heRhoThermo;\n    mixture pureMixture;\n    transport const;\n"
            f"    thermo hConst;\n    equationOfState {eos};\n    specie specie;\n    energy sensibleEnthalpy;\n}}\n\n"
            "mixture\n{\n    specie { molWeight 18.0; }\n"
            + eos_dict +
            f"    thermodynamics {{ Cp {_fmt(f.cp)}; Hf 0; }}\n"
            f"    transport {{ mu {_fmt(f.viscosity)}; Pr {_fmt(f.cp * f.viscosity / f.conductivity)}; }}\n}}\n")
        rho_lim = f"    rhoMin {_fmt(0.5 * f.density)};\n    rhoMax {_fmt(2 * f.density)};\n"
        nu = f.viscosity / f.density
    const = case_dir / "constant" / region
    _write(const / "thermophysicalProperties", _header("dictionary", "thermophysicalProperties", f"constant/{region}") + thermo)
    _write(const / "turbulenceProperties", _header("dictionary", "turbulenceProperties", f"constant/{region}")
           + turbulence_properties(setup.turbulence_model))
    rad = region in radiating_regions(setup)
    _write(const / "radiationProperties", _header("dictionary", "radiationProperties", f"constant/{region}")
           + (radiation_properties(setup, region, gas=True) if rad else "radiation off;\nradiationModel none;\n"))
    _write(const / "g", _header("uniformDimensionedVectorField", "g", f"constant/{region}")
           + f"dimensions [0 1 -2 0 0 0 0];\nvalue {gravity_vector(setup.gravity)};\n")

    conds = [] if periodic else list(zip(opening_patches, _ordered_conditions(f)))
    def speed(o: ChtOpening) -> float:
        """Geschwindigkeit an einer Strömungsöffnung; an Drucköffnungen der Schätzwert des Haupt-Zulaufs."""
        area = o.area or f.inlet_area
        if o.kind == "mass_flow":
            return o.value / rho_in / area
        if o.kind == "volume_flow":
            return o.value / area
        if o.kind == "velocity":
            return o.value
        if o.kind == "mach":
            return o.value * speed_of_sound(molar, cp, o.temperature)
        q = f.flow_value / rho_in if f.flow_kind == "mass_flow" else f.flow_value
        return q / f.inlet_area

    def turbulence(o: ChtOpening | None) -> tuple[float, float, float, float]:
        """k, ω, ε und Mischungsweg; ohne Öffnung (periodisch) aus den Angaben des Fluids."""
        area = (o.area if o is not None else 0.0) or f.inlet_area
        if o is None:
            q = f.flow_value / rho_in if f.flow_kind == "mass_flow" else f.flow_value
            u, intensity, length = q / area, TURBULENCE_INTENSITY, None
        else:
            u, intensity, length = speed(o), o.intensity, o.length
        d = math.sqrt(4 * area / math.pi)
        k = 1.5 * (intensity * u) ** 2
        if length is None:
            return (k, math.sqrt(k) / (0.09 ** 0.25 * 0.07 * d), 0.09 ** 0.75 * k ** 1.5 / (0.07 * d), 0.07 * d)
        return k, math.sqrt(k) / (0.09 ** 0.25 * length), 0.09 ** 0.75 * k ** 1.5 / length, length

    k_in, omega_in, eps_in, _length = turbulence(conds[0][1] if conds else None)
    nut_in = 3 * f.viscosity / rho_in                   # Spalart-Allmaras: ν̃ ≈ 3·ν am Einlass
    re_theta_in = 803.73 * (100 * 0.05 + 0.6067) ** -1.027      # γ-Reθ: Reθt aus Turbulenzgrad 5 %

    def role(o: ChtOpening) -> str:
        return opening_role(o, [x for _p, x in conds])

    model = setup.turbulence_model
    if model == "LaunderSharmaKE":       # Low-Re: Wandwerte fest, keine Wandfunktionen
        k_wall = {"type": "fixedValue", "value": "uniform 1e-10"}
        eps_wall = {"type": "fixedValue", "value": "uniform 1e-10"}
    elif model == "kOmegaSSTLM":
        k_wall = {"type": "kLowReWallFunction", "value": f"uniform {_fmt(k_in)}"}
        eps_wall = {"type": "epsilonWallFunction", "value": f"uniform {_fmt(eps_in)}"}
    else:
        k_wall = {"type": "kqRWallFunction", "value": f"uniform {_fmt(k_in)}"}
        eps_wall = {"type": "epsilonWallFunction", "value": f"uniform {_fmt(eps_in)}"}

    sym = [p for p, t in patches.items() if t in CONSTRAINT_PATCH_TYPES]
    walls = [p for p in patches if p not in opening_patches and p not in sym]
    unused = [p for p in walls if patches[p] == "patch"]
    if unused:                       # Öffnung ohne Bedingung: geschlossene Wand (Wandfunktionen brauchen „wall“)
        _make_walls(case_dir, region, unused)
    coupled = [p for p in walls if "_to_" in p]
    plain = [p for p in walls if p not in coupled]

    vapour = condensation.condensing_fluids(setup).get(region)        # None: ohne Kondensation
    wet = condensation.wall_patches(patches, setup, region) if vapour else []
    for p in wet:
        w = setup.flow_wall(region, p)
        if w is not None and (w.slip or (w.velocity and any(w.velocity))):
            raise ValueError(f"Wand „{w.name}“: mit Kondensation keine reibungsfreie oder bewegte Gaswand")

    outer = setup.wall_for(f"fluid:{region}")
    outer_parts = {p: w for p in plain if (w := setup.wall_for(p)) is not None}     # Teilflächen (face:…)

    u_main = (f.flow_value / rho_in if f.flow_kind == "mass_flow" else f.flow_value) / f.inlet_area
    d_main = math.sqrt(4 * f.inlet_area / math.pi)

    def rough_height(w: ChtWallCondition) -> float:
        """Sandrauheit (m), wenn sie über die viskose Unterschicht hinausragt (k_s⁺ > 5), sonst 0: die raue
        Wandfunktion läge bei glatten Wänden etwa 10 % daneben."""
        ks = w.roughness * 1e-6
        re = max(u_main * d_main / nu, 1.0)
        friction = 0.316 * re ** -0.25 if re > 2300 else 64.0 / re
        return ks if ks * u_main * math.sqrt(friction / 8) / nu > 5.0 else 0.0

    special = {p: w for p in plain + coupled if (w := setup.flow_wall(region, p)) is not None}

    def wall_u(w: ChtWallCondition) -> str | None:
        if w.slip:
            return _bc(type="slip")
        if w.velocity and any(w.velocity):
            return _bc(type="fixedValue", value="uniform (" + " ".join(_fmt(v) for v in w.velocity) + ")")
        return None

    def slip_only(text: str):
        return lambda w: text if w.slip else None

    def wall_nut(w: ChtWallCondition) -> str | None:
        if w.slip:
            return _bc(type="calculated", value="uniform 0")
        ks = rough_height(w) if w.roughness > 0 else 0.0
        if ks:
            return _bc(type="nutURoughWallFunction", roughnessHeight=_fmt(ks), roughnessConstant="0.5",
                       roughnessFactor="1", value="uniform 0")
        return None

    def bcs(opening_bc, wall_bc, coupled_bc=None, outer_bc=None, per_wall=None, part_bc=None):
        if periodic:
            d = {p: _bc(type=patches[p]) for p in periodic}
        else:
            d = {p: opening_bc(o) for p, o in conds}
        for p in plain:
            # ohne Festkörper (Körper = Strömungsvolumen) gehören auch unbelegte Öffnungsflächen zur Außenwand
            outer_face = p.endswith("__aussen") or (not setup.solids and p in unused)
            d[p] = outer_bc if (outer_bc is not None and outer_face) else wall_bc
            if part_bc is not None and p in outer_parts:
                d[p] = part_bc(outer_parts[p])
        for p in coupled:
            d[p] = (coupled_bc(p) if callable(coupled_bc) else coupled_bc) or wall_bc
        if per_wall is not None:           # reibungsfreie, raue oder bewegte Wand
            for p, w in special.items():
                d[p] = per_wall(w) or d[p]
        for p in sym:                      # Symmetrieebene des Halbmodells
            d[p] = _bc(type=patches[p])
        return d

    p_ref = f"uniform {_fmt(f.p_outlet)}"
    zero = _bc(type="zeroGradient")
    calculated = _bc(type="calculated", value="uniform 0")

    def temperature(o: ChtOpening) -> str:
        return f"uniform {_fmt(o.temperature + 273.15)}"

    patch_of = {o.name: p for p, o in conds}
    mesh = []                                          # Netz nur lesen, wenn ein Profil es braucht

    def profile_bc(o: ChtOpening) -> str:
        if not mesh:
            mesh.append(foam_io._read_polymesh(case_dir / "constant" / region / "polyMesh"))
        centres, areas = foam_io.face_geometry(mesh[0])
        start, n = mesh[0].patches[patch_of[o.name]]
        flow = (o.value / rho_in if o.kind == "mass_flow" else o.value if o.kind == "volume_flow"
                else speed(o) * float(np.linalg.norm(areas[start:start + n], axis=1).sum()))
        u = inlet_profile.velocities(centres[start:start + n], areas[start:start + n], flow, o.profile, o.swirl)
        rows = "\n".join(f"({_fmt(a)} {_fmt(b)} {_fmt(c)})" for a, b, c in u)
        return _bc(type="fixedValue", value=f"nonuniform List<vector> {n}\n(\n{rows}\n)")

    def u_bc(o: ChtOpening) -> str:
        r = role(o)
        if r == "outlet":
            return _bc(type="inletOutlet", inletValue="uniform (0 0 0)", value="uniform (0 0 0)")
        if r == "open":
            return _bc(type="pressureInletOutletVelocity", value="uniform (0 0 0)")
        if r == "in" and (o.profile or o.swirl):
            return profile_bc(o)
        if o.kind in ("velocity", "mach"):
            return _bc(type="surfaceNormalFixedValue",      # Normale zeigt aus dem Gebiet
                       refValue=f"uniform {_fmt(-speed(o) if r == 'in' else speed(o))}", value="uniform (0 0 0)")
        if r == "out":
            key = "massFlowRate" if o.kind == "mass_flow" else "volumetricFlowRate"
            extra = {"rhoOutlet": _fmt(rho_in)} if o.kind == "mass_flow" else {}
            return _bc(type="flowRateOutletVelocity", **{key: f"constant {_fmt(o.value)}"}, **extra,
                       value="uniform (0 0 0)")
        if o.kind == "mass_flow":
            return _bc(type="flowRateInletVelocity", massFlowRate=_fmt(o.value), rhoInlet=_fmt(rho_in),
                       value="uniform (0 0 0)")
        return _bc(type="flowRateInletVelocity", volumetricFlowRate=_fmt(o.value), value="uniform (0 0 0)")

    def t_bc(o: ChtOpening) -> str:
        if role(o) == "in":
            return _bc(type="fixedValue", value=temperature(o))
        return _bc(type="inletOutlet", inletValue=temperature(o), value=temperature(o))

    rho_ref = rho_in if f.kind == "gas" else f.density

    def fan_bc(o: ChtOpening, curve: list) -> str:
        table = " ".join(f"({_fmt(q)} {_fmt(dp)})" for q, dp in curve)
        return _bc(type="fanPressure", direction=o.direction, p0=f"uniform {_fmt(o.value)}",
                   fanCurve=f"table ({table})", value=f"uniform {_fmt(o.value)}")

    def p_rgh_bc(o: ChtOpening) -> str:
        if o.is_flow:
            return _bc(type="fixedFluxPressure", value=p_ref)
        if o.kind == "fan":
            return fan_bc(o, o.curve)
        if o.zeta:
            area = o.area or f.inlet_area
            return fan_bc(o, perforated_curve(o.zeta, rho_ref, area, area * max(50.0, 20 * speed(o))))
        if o.kind == "pressure":
            return _bc(type="fixedValue", value=f"uniform {_fmt(o.value)}")
        # Total- bzw. Umgebungsdruck: einströmend total, ausströmend statisch (auf p_rgh, damit der
        # hydrostatische Anteil wie am statischen Auslass mitgerechnet wird)
        return _bc(type="totalPressure", p0=f"uniform {_fmt(o.value)}", rho="rho", psi="none", gamma="1",
                   value=f"uniform {_fmt(o.value)}")

    def transported(pick, main: float, open_type: str | None = None, **open_extra):
        """Turbulenzgröße: am Einlass fest, an reinen Auslässen Rückströmwert des Haupt-Zulaufs, an offenen
        Drucköffnungen aus Turbulenzgrad bzw. Mischungsweg und örtlicher Geschwindigkeit."""
        def make(o: ChtOpening) -> str:
            r = role(o)
            if r == "in":
                return _bc(type="fixedValue", value=f"uniform {_fmt(pick(o))}")
            if r == "open" and open_type:
                extra = {k: _fmt(v(o)) for k, v in open_extra.items()}
                return _bc(type=open_type, **extra, value=f"uniform {_fmt(main)}")
            return _bc(type="inletOutlet", inletValue=f"uniform {_fmt(main)}", value=f"uniform {_fmt(main)}")
        return make

    def fixed_or_zero(value: float):
        return lambda o: _bc(type="fixedValue", value=f"uniform {_fmt(value)}") if role(o) == "in" else zero

    length_of = lambda o: turbulence(o)[3]      # noqa: E731
    def coupled_t(patch: str) -> str:
        if patch in wet:            # Verdampfungswärme und Saugterm (samt Strahlung) stehen in cfdsQ
            kind, extra = "compressible::turbulentTemperatureRadCoupledMixed", {"qrNbr": "none", "qr": "cfdsQ"}
        elif rad:
            kind, extra = "compressible::turbulentTemperatureRadCoupledMixed", {"qrNbr": "none", "qr": "qr"}
        else:
            kind, extra = "compressible::turbulentTemperatureCoupledBaffleMixed", {}
        if (rf := setup.fouling_between(region, patch.split("_to_", 1)[-1])) > 0:
            extra |= {"thicknessLayers": f"({_fmt(rf)})", "kappaLayers": "(1)"}
        return _bc(type=kind, Tnbr="T", kappaMethod="fluidThermo", **extra, value=f"uniform {_fmt(T_in)}")

    def coupled_u(patch: str):
        # fixedValue statt noSlip: die Absaugung der Kondensation steht im Randwert und bleibt erhalten
        return _bc(type="fixedValue", value="uniform (0 0 0)") if patch in wet else None

    z = "0/" + region
    files = {
        "U": _field("U", "volVectorField", region, "[0 1 -1 0 0 0 0]", "uniform (0 0 0)",
                    bcs(u_bc, _bc(type="noSlip"), coupled_u, per_wall=wall_u)),
        "T": _field("T", "volScalarField", region, "[0 0 0 1 0 0 0]", f"uniform {_fmt(T_in)}",
                    bcs(t_bc, zero,
                        coupled_t,
                        None if outer is None else external_wall_bc(outer, T_in, "fluidThermo", f.t_inlet),
                        part_bc=lambda w: external_wall_bc(w, T_in, "fluidThermo", f.t_inlet))),
        "p": _field("p", "volScalarField", region, "[1 -1 -2 0 0 0 0]", p_ref,
                    bcs(lambda o: _bc(type="calculated", value=p_ref), _bc(type="calculated", value=p_ref))),
        "p_rgh": _field("p_rgh", "volScalarField", region, "[1 -1 -2 0 0 0 0]", p_ref,
                        bcs(p_rgh_bc, _bc(type="fixedFluxPressure", value=p_ref))),
        "k": _field("k", "volScalarField", region, "[0 2 -2 0 0 0 0]", f"uniform {_fmt(k_in)}",
                    bcs(transported(lambda o: turbulence(o)[0], k_in, "turbulentIntensityKineticEnergyInlet",
                                    intensity=lambda o: o.intensity), _bc(**k_wall), per_wall=slip_only(zero))),
        "omega": _field("omega", "volScalarField", region, "[0 0 -1 0 0 0 0]", f"uniform {_fmt(omega_in)}",
                        bcs(transported(lambda o: turbulence(o)[1], omega_in,
                                        "turbulentMixingLengthFrequencyInlet", mixingLength=length_of),
                            _bc(type="omegaWallFunction", value=f"uniform {_fmt(omega_in)}"), per_wall=slip_only(zero))),
        "epsilon": _field("epsilon", "volScalarField", region, "[0 2 -3 0 0 0 0]", f"uniform {_fmt(eps_in)}",
                          bcs(transported(lambda o: turbulence(o)[2], eps_in,
                                          "turbulentMixingLengthDissipationRateInlet", mixingLength=length_of),
                              _bc(**eps_wall), per_wall=slip_only(zero))),
        "nuTilda": _field("nuTilda", "volScalarField", region, "[0 2 -1 0 0 0 0]", f"uniform {_fmt(nut_in)}",
                          bcs(transported(lambda o: nut_in, nut_in), _bc(type="fixedValue", value="uniform 0"),
                              per_wall=slip_only(zero))),
        "v2": _field("v2", "volScalarField", region, "[0 2 -2 0 0 0 0]", f"uniform {_fmt(2 / 3 * k_in)}",
                     bcs(transported(lambda o: 2 / 3 * turbulence(o)[0], 2 / 3 * k_in),
                         _bc(type="v2WallFunction", value=f"uniform {_fmt(2 / 3 * k_in)}"), per_wall=slip_only(zero))),
        "f": _field("f", "volScalarField", region, "[0 0 -1 0 0 0 0]", "uniform 0",
                    bcs(lambda o: zero, _bc(type="fWallFunction", value="uniform 0"), per_wall=slip_only(zero))),
        "ReThetat": _field("ReThetat", "volScalarField", region, "[0 0 0 0 0 0 0]", f"uniform {_fmt(re_theta_in)}",
                           bcs(fixed_or_zero(re_theta_in), _bc(type="zeroGradient"))),
        "gammaInt": _field("gammaInt", "volScalarField", region, "[0 0 0 0 0 0 0]", "uniform 1",
                           bcs(fixed_or_zero(1), _bc(type="zeroGradient"))),
        "nut": _field("nut", "volScalarField", region, "[0 2 -1 0 0 0 0]", "uniform 0",
                      bcs(lambda o: calculated,
                          _bc(type="nutLowReWallFunction" if setup.turbulence_model in LOW_RE_MODELS
                              else "nutUSpaldingWallFunction", value="uniform 0"), per_wall=wall_nut)),
        "alphat": _field("alphat", "volScalarField", region, "[1 -1 -1 0 0 0 0]", "uniform 0",
                         bcs(lambda o: calculated,
                             _bc(type="compressible::alphatJayatillekeWallFunction", Prt="0.85", value="uniform 0"),
                             per_wall=slip_only(calculated))),
    }
    if rad:
        files["qr"] = _field("qr", "volScalarField", region, "[1 0 -3 0 0 0 0]", "uniform 0",
                             {p: (_bc(type=t) if t in CONSTRAINT_PATCH_TYPES else
                                  _bc(type="calculated", value="uniform 0")) for p, t in patches.items()})
        rad_bc = "MarshakRadiation" if setup.radiation == "P1" else "greyDiffusiveRadiation"
        name = "G" if setup.radiation == "P1" else "IDefault"
        files[name] = _field(name, "volScalarField", region, "[1 0 -3 0 0 0 0]", "uniform 0",
                             {p: (_bc(type=t) if t in CONSTRAINT_PATCH_TYPES else
                                  _bc(type=rad_bc, value="uniform 0")) for p, t in patches.items()})
        eps = _fmt(setup.wall_emissivity)
        _write(const / "boundaryRadiationProperties",
               _header("dictionary", "boundaryRadiationProperties", f"constant/{region}")
               + f'".*"\n{{\n    type            lookup;\n    emissivity      {eps};\n    absorptivity    {eps};\n}}\n\n'
               + f'"{region}_to_.*"\n{{\n    type            opaqueDiffusive;\n    wallAbsorptionEmissionModel\n'
               + "    {\n        type    solidAbsorption;\n    }\n}\n\n"
               + "".join(f"{p}\n{{\n    type            lookup;\n    emissivity      1;\n    absorptivity    1;\n}}\n\n"
                         for p in opening_patches))
    if vapour:                      # Wasserdampf-Massenanteil; Wände zeroGradient (Senke in der Wandzelle)
        y_in = f"uniform {_fmt(vapour['y_in'])}"
        files["H2O"] = _field("H2O", "volScalarField", region, "[0 0 0 0 0 0 0]", y_in, bcs(
            lambda o: _bc(type="fixedValue", value=y_in) if role(o) == "in"
            else _bc(type="inletOutlet", inletValue=y_in, value=y_in), zero))
    if periodic:
        _append_periodic_force(case_dir, f, region, rho_in)
    keep = MODEL_FIELDS.get(setup.turbulence_model, ("k", "epsilon"))
    for name, text in files.items():
        if name in TURBULENCE_FIELDS | {"nut", "alphat"} and (
                setup.turbulence_model == "laminar" or (name in TURBULENCE_FIELDS and name not in keep)):
            continue                                   # nur die Felder des gewählten Modells schreiben
        _write(case_dir / z / name, text)
    del nu
    sysd = case_dir / "system" / region
    gas = f.kind == "gas"
    normal = fluid_numerics(region, rho_lim, vapour=bool(vapour), gas=gas)
    for name in ("fvSchemes", "fvSolution"):
        _write(sysd / name, normal[name])
    if gentle:                      # vorsichtiger Anlauf; die normalen Dateien liegen als *.normal bereit
        for name, text in fluid_numerics(region, rho_lim, gentle=True, vapour=bool(vapour),
                                         gas=gas).items():
            _write(sysd / name, text)
            _write(sysd / f"{name}.normal", normal[name])


STARTUP_ITERATIONS = 150     # vorsichtiger Anlauf ohne Startwerte, danach normale Einstellungen


# Gasdichte je Iteration nur zu diesem Anteil nachführen. Mit 1 schaukelten sich Druck und Dichte (ideales Gas) auf:
# Im Rohrbündel sprang die Dichte zwischen 0,3 und 1,5 kg/m³, nach 80 bis 300 Iterationen stürzte die Rechnung ab.
# Auf die fertige Lösung hat der Wert keinen Einfluss.
GAS_DENSITY_RELAXATION = 0.05


def fluid_numerics(region: str, rho_lim: str, gentle: bool = False, vapour: bool = False,
                   gas: bool = False) -> dict[str, str]:
    """fvSchemes/fvSolution eines Fluids. ``gentle``: Anlauf ohne Startwerte – Impuls 1. Ordnung,
    stärkere Unterrelaxation, zwei Nicht-Orthogonal-Korrekturen. Auf groben, schiefen Netzen schaukelte
    sich sonst bei großem Gasdurchsatz die Druckkopplung auf (Absturz
    nach etwa 100 Iterationen). Nach :data:`STARTUP_ITERATIONS` wird auf die normalen Einstellungen
    umgeschaltet (OpenFOAM liest die Dateien während der Rechnung neu ein)."""
    div_u = "bounded Gauss upwind" if gentle else "bounded Gauss linearUpwind grad(U)"
    rp, ru = ("0.2", "0.2") if gentle else ("0.5", "0.3")
    n_corr = 2 if gentle else 1
    schemes = (_header("dictionary", "fvSchemes", f"system/{region}")
               + "ddtSchemes { default steadyState; }\n\ngradSchemes\n{\n    default Gauss linear;\n"
               + "    grad(U) cellLimited Gauss linear 1;\n}\n\ndivSchemes\n{\n    default none;\n"
               + f"    div(phi,U) {div_u};\n    div(phi,h) bounded Gauss upwind;\n"
               + "    div(phi,e) bounded Gauss upwind;\n    div(phi,K) bounded Gauss upwind;\n"
               + "    div(phi,k) bounded Gauss upwind;\n    div(phi,omega) bounded Gauss upwind;\n"
               + "    div(phi,epsilon) bounded Gauss upwind;\n    div(phi,nuTilda) bounded Gauss upwind;\n"
               + "    div(phi,v2) bounded Gauss upwind;\n    div(phi,f) bounded Gauss upwind;\n"
               + "    div(phi,ReThetat) bounded Gauss upwind;\n    div(phi,gammaInt) bounded Gauss upwind;\n"
               + "    div(Ji,Ii_h) bounded Gauss upwind;\n"
               + ("    div(phi,H2O) bounded Gauss upwind;\n" if vapour else "")
               + "    div(phi,Ekp) bounded Gauss upwind;\n    div(((rho*nuEff)*dev2(T(grad(U))))) Gauss linear;\n}\n\n"
               + "laplacianSchemes { default Gauss linear limited corrected 0.5; }\n"
               + "interpolationSchemes { default linear; }\nsnGradSchemes { default limited corrected 0.5; }\n"
               + "wallDist { method meshWave; }\n")
    solution = (_header("dictionary", "fvSolution", f"system/{region}")
                + "solvers\n{\n    \"(rho|rhoFinal)\" { solver PCG; preconditioner DIC; tolerance 0; relTol 0; }\n"
                + "    p_rgh { solver GAMG; smoother GaussSeidel; tolerance 1e-8; relTol 0.01; maxIter 50; }\n"
                + ("    H2O { solver PBiCGStab; preconditioner DILU; tolerance 1e-10; relTol 0.01; maxIter 100; }\n"
                   if vapour else "")
                + "    \"(U|h|e|k|omega|epsilon|nuTilda|v2|f|ReThetat|gammaInt|G|Ii.*)\" { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-8; relTol 0.1; }\n}\n\n"
                + f"SIMPLE\n{{\n    momentumPredictor yes;\n    nNonOrthogonalCorrectors {n_corr};\n" + rho_lim
                + "    residualControl\n    {\n        p_rgh 1e-4;\n        U 1e-5;\n        h 1e-6;\n"
                + "        \"(k|omega|epsilon|nuTilda|v2|f|ReThetat|gammaInt)\" 1e-5;\n    }\n}\n\n"
                + f"relaxationFactors\n{{\n    fields\n    {{\n        rho {GAS_DENSITY_RELAXATION if gas else 1};\n        p_rgh {rp};\n    }}\n"
                + f"    equations\n    {{\n        U {ru};\n        h {ru};\n        e {ru};\n        \"(k|omega|epsilon|nuTilda|v2|f|ReThetat|gammaInt)\" {ru};\n"
                + ("        H2O 0.7;\n" if vapour else "") + "    }\n}\n")
    return {"fvSchemes": schemes, "fvSolution": solution}


def damp_gas_density(case_dir: Path, setup: ChtSetup) -> list[str]:
    """Vor dem Fortsetzen: Läufe aus älteren Versionen führen die Gasdichte ungebremst nach und können abstürzen."""
    done = []
    for f in setup.fluids:
        if f.kind != "gas":
            continue
        for path in Path(case_dir, "system", f.name).glob("fvSolution*"):
            head, sep, tail = path.read_text(encoding="utf-8").partition("relaxationFactors")
            tail, n = re.subn(r"(\n\s+rho) 1;", rf"\1 {GAS_DENSITY_RELAXATION};", tail)
            if sep and n:
                path.write_text(head + sep + tail, encoding="utf-8", newline="\n")
                done.append(f.name)
    return sorted(set(done))


def switch_to_normal_numerics(case_dir: Path) -> list[str]:
    """Nach dem Anlauf: ``*.normal`` über die aktiven Dateien kopieren (alle Fluide)."""
    done = []
    for f in Path(case_dir, "system").glob("*/*.normal"):
        target = f.with_suffix("")
        f.replace(target)
        target.touch()      # sonst behält die Datei die alte Zeit und OpenFOAM liest sie nicht neu
        done.append(f.parent.name)
    return sorted(set(done))


def speed_up_energy(case_dir: Path, setup: ChtSetup) -> list[str]:
    """Energiegleichung der Fluide und Festkörper weniger dämpfen, sobald die Strömung steht. Mit dem Faktor 0,3 der Strömung wanderten
    die Temperaturen auf feinen Netzen über tausende Iterationen weiter. Mit Schwerkraft treibt die Temperatur die
    Strömung an: dort vorsichtiger."""
    value = "0.7" if setup.gravity else "0.95"
    done = []
    for f in [*setup.fluids, *setup.solids]:
        path = Path(case_dir) / "system" / f.name / "fvSolution"
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        head, sep, tail = text.partition("relaxationFactors")
        tail, n = re.subn(r"(\n\s+[he]) [\d.]+;", rf"\1 {value};", tail)
        if sep and n:
            path.write_text(head + sep + tail, encoding="utf-8", newline="\n")
            done.append(f.name)
    return done


def solid_files(case_dir: Path, s: ChtSolidSetup, t_init: float, setup: ChtSetup | None = None) -> None:
    case_dir = Path(case_dir)
    region = s.name
    patches = read_boundary(case_dir, region)
    k, rho, cp = s.props()
    if setup is None or setup.solid_temperature_dependent:     # OpenFOAM: konstantes λ bei der mittleren Temperatur
        k = s.conductivity_at(t_init)
    const = case_dir / "constant" / region
    _write(const / "thermophysicalProperties", _header("dictionary", "thermophysicalProperties", f"constant/{region}")
           + "thermoType\n{\n    type heSolidThermo;\n    mixture pureMixture;\n    transport constIso;\n"
           + "    thermo hConst;\n    equationOfState rhoConst;\n    specie specie;\n    energy sensibleEnthalpy;\n}\n\n"
           + f"mixture\n{{\n    specie {{ molWeight 50; }}\n    transport {{ kappa {_fmt(k)}; }}\n"
           + f"    thermodynamics {{ Hf 0; Cp {_fmt(cp)}; }}\n    equationOfState {{ rho {_fmt(rho)}; }}\n}}\n")
    rad_gas = (radiating_regions(setup) if setup is not None else set())
    wet_gas = set(condensation.condensing_fluids(setup)) if setup is not None else set()
    rad_nbrs = {p.split("_to_", 1)[1] for p in patches if "_to_" in p} & rad_gas      # strahlendes Gas angrenzend
    _write(const / "radiationProperties", _header("dictionary", "radiationProperties", f"constant/{region}")
           + (radiation_properties(setup, region, gas=False) if rad_nbrs else "radiation off;\nradiationModel none;\n"))
    T0 = t_init + 273.15
    def solid_bc(p, t):
        if t in CONSTRAINT_PATCH_TYPES:
            return _bc(type=t)
        if "_to_" in p:
            extra = {}
            nbr = p.split("_to_", 1)[1]
            r_c = setup.contact_resistance(region, nbr) if setup is not None else 0.0
            if setup is not None and any(x.name == nbr for x in setup.fluids):   # Belag (beide Seiten gleich)
                r_c += setup.fouling_between(nbr, region)
            if r_c > 0:     # Kontaktwiderstand als Schicht (auf beiden Seiten gleich angegeben)
                extra = {"thicknessLayers": f"({_fmt(r_c)})", "kappaLayers": "(1)"}
            if nbr in wet_gas:      # Wandquelle der Kondensation (samt Strahlung), auf diese Seite umgerechnet
                return _bc(type="compressible::turbulentTemperatureRadCoupledMixed", Tnbr="T",
                           kappaMethod="solidThermo", qrNbr="cfdsQNbr", qr="none", **extra,
                           value=f"uniform {_fmt(T0)}")
            if nbr in rad_gas:                       # Strahlung auf beiden Seiten der Kopplung
                return _bc(type="compressible::turbulentTemperatureRadCoupledMixed", Tnbr="T",
                           kappaMethod="solidThermo", qrNbr="qr", qr="none", **extra, value=f"uniform {_fmt(T0)}")
            return _bc(type="compressible::turbulentTemperatureCoupledBaffleMixed", Tnbr="T",
                       kappaMethod="solidThermo", **extra, value=f"uniform {_fmt(T0)}")
        w = setup.wall_for(p) if setup is not None else None
        if w is not None:
            return external_wall_bc(w, T0, "solidThermo", t_init)
        return _bc(type="zeroGradient")

    tbc = {p: solid_bc(p, t) for p, t in patches.items()}
    _write(case_dir / "0" / region / "T", _field("T", "volScalarField", region, "[0 0 0 1 0 0 0]",
                                                 f"uniform {_fmt(T0)}", tbc))
    _write(case_dir / "0" / region / "p", _field("p", "volScalarField", region, "[1 -1 -2 0 0 0 0]",
                                                 f"uniform {_fmt(P_ATM)}",
                                                 {p: (_bc(type=t) if t in CONSTRAINT_PATCH_TYPES else
                                                      _bc(type="calculated", value=f"uniform {_fmt(P_ATM)}"))
                                                  for p, t in patches.items()}))
    sysd = case_dir / "system" / region
    q = setup.region_heat(region) if setup is not None else 0.0
    t_fix = setup.fixed_temperature(region) if setup is not None else None
    if t_fix is not None:                  # feste Temperatur im ganzen Bauteil (Volumenquelle wie in Flow)
        _write(case_dir / "constant" / region / "fvOptions",
               _header("dictionary", "fvOptions", f"constant/{region}")
               + "fixedT\n{\n    type            fixedTemperatureConstraint;\n    active          yes;\n"
               + "    selectionMode   all;\n    mode            uniform;\n"
               + f"    temperature     constant {_fmt(t_fix + 273.15)};\n}}\n")
    elif q:                                # Wärmequelle im Festkörper (Leistung absolut)
        _write(case_dir / "constant" / region / "fvOptions",
               _header("dictionary", "fvOptions", f"constant/{region}")
               + "heatSource\n{\n    type            scalarSemiImplicitSource;\n    selectionMode   all;\n"
               + "    volumeMode      absolute;\n    injectionRateSuSp\n    {\n"
               + f"        h           ({_fmt(q)} 0);\n    }}\n}}\n")
    _write(sysd / "fvSchemes", _header("dictionary", "fvSchemes", f"system/{region}")
           + "ddtSchemes { default steadyState; }\ngradSchemes { default Gauss linear; }\ndivSchemes { default none; }\n"
           + "laplacianSchemes { default Gauss linear limited corrected 0.5; }\n"
           + "interpolationSchemes { default linear; }\nsnGradSchemes { default limited corrected 0.5; }\n")
    _write(sysd / "fvSolution", _header("dictionary", "fvSolution", f"system/{region}")
           + "solvers\n{\n    \"(h|hFinal)\" { solver PCG; preconditioner DIC; tolerance 1e-8; relTol 0.1; }\n}\n\n"
           + "SIMPLE\n{\n    nNonOrthogonalCorrectors 1;\n}\n\n"
           + "relaxationFactors\n{\n    equations\n    {\n        h 0.7;\n    }\n}\n")


def temperature_limits(setup: ChtSetup) -> tuple[float, float]:
    """Grenzen (K) für ``limitTemperature`` in den Fluiden: fangen den Anlauf ab (große Geschwindigkeiten in
    den ersten Iterationen), dürfen aber keine erreichbare Temperatur abschneiden. Ohne Wärmequellen liegt
    jede Temperatur zwischen Eintritts-, Wand-, Umgebungs- und Starttemperaturen; bei Heizung oder Kühlung mit
    vorgegebenem Wärmestrom ist die Grenze auf der betroffenen Seite weit offen."""
    walls = [w for w in setup.walls if w.targets]
    temps = [f.t_inlet for f in setup.fluids]
    temps += [o.temperature for f in setup.fluids for o in f.openings or []]     # jede Zuströmung zählt
    temps += [w.temperature for w in walls if w.kind == "temperature"]
    temps += [w.ambient for w in walls if w.kind == "convection"]
    temps += [t for t in (setup.t_start_fluid, setup.t_start_solid) if t is not None]
    temps += [f.t_start for f in setup.fluids if f.t_start is not None]
    temps += list(setup.fixed_temperatures.values())
    lo, hi = min(temps) + 273.15 - 5.0, max(temps) + 273.15 + 5.0
    powers = [w.heat_flux for w in walls if w.kind == "heat_flux"]
    powers += [w.heat_flow for w in walls if w.kind == "heat_flow"] + list(setup.heat_sources.values())
    if any(q > 0 for q in powers):
        hi += 1500.0
    if any(q < 0 for q in powers):
        lo = max(lo - 200.0, 150.0)
    return lo, hi


def write_region_cases(case_dir: Path, setup: ChtSetup, gentle: bool = False) -> None:
    """Nach splitMeshRegions: Stoffwerte, Randbedingungen, Löser je Bereich."""
    case_dir = Path(case_dir)
    present = {p.name for p in (case_dir / "constant").iterdir() if (p / "polyMesh").exists()}
    missing = [r for r in setup.region_names if r not in present]
    if missing:
        raise ValueError("Bereiche nicht vernetzt: " + ", ".join(missing)
                         + ". Netz feiner wählen oder Körper prüfen.")
    t_init = float(np.mean([f.t_inlet for f in setup.fluids]))
    t_lo, t_hi = temperature_limits(setup)
    wet = condensation.condensing_fluids(setup)
    for f in setup.fluids:
        # mit Kondensation je Region benannt: der automatische Abbruch liest die Protokollzeilen mit
        limit_name = f"limitT_{f.name}" if setup.condensation else "limitT"
        _write(case_dir / "constant" / f.name / "fvOptions",
               _header("dictionary", "fvOptions", f"constant/{f.name}")
               + f"{limit_name}\n{{\n    type limitTemperature;\n    active yes;\n    selectionMode all;\n"
               + f"    min {_fmt(t_lo)};\n    max {_fmt(t_hi)};\n}}\n"
               + ("\ncondHeat\n{\n    type            cfdsCondensationHeat;\n    fields          (h);\n}\n"
                  if f.name in wet else ""))
        fluid_files(case_dir, f, setup, gentle)      # danach: hängt bei periodischen Fluiden den Antrieb an fvOptions an
    for s in setup.solids:
        solid_files(case_dir, s, t_init, setup)
    fl = " ".join(f.name for f in setup.fluids)
    so = " ".join(s.name for s in setup.solids)
    _write(case_dir / "constant" / "regionProperties", _header("dictionary", "regionProperties", "constant")
           + f"regions\n(\n    fluid ({fl})\n    solid ({so})\n);\n")
    _write(case_dir / "constant" / "g", _header("uniformDimensionedVectorField", "g", "constant")
           + f"dimensions [0 1 -2 0 0 0 0];\nvalue {gravity_vector(setup.gravity)};\n")
    if setup.n_processes > 1:
        dec = (_header("dictionary", "decomposeParDict", "system")
               + f"numberOfSubdomains {setup.n_processes};\nmethod scotch;\n")
        _write(case_dir / "system" / "decomposeParDict", dec)
        for r in setup.region_names:
            _write(case_dir / "system" / r / "decomposeParDict", dec)
