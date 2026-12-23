"""Projekteinstellungen: ein Datensatz für Assistent, „Allgemeine Einstellungen“ und Vorlagen.

SolidWorks Flow Simulation fragt im Assistenten und unter „General Settings“ dieselben Angaben ab:
Analysetyp, Fluide, Standard-Werkstoff, Wandbedingung, Anfangsbedingungen und Auflösung. Hier stehen sie
in :class:`ProjectSetup`, ohne Qt. Reine Funktionen übertragen den Satz auf die beiden Betriebsarten:

* ein Fluid ohne Festkörper: :func:`to_flow` und :func:`to_mesh`
* Baugruppe mit Wärmeleitung in Festkörpern: :func:`to_cht`

:func:`from_flow` und :func:`from_cht` lesen den Satz aus einem vorhandenen Projekt zurück. Mit ``keys``
werden nur die genannten Angaben geschrieben; im Baum einzeln gesetzte Werte bleiben so erhalten.

Ein- und Auslässe gehören nicht dazu: Randbedingungen legt man wie in Flow danach im Analysebaum fest.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

import numpy as np

from cfd_studio.meshing.mesh_settings import GLOBAL_LEVELS, SnappySettings
from cfd_studio.physics.combustion import FUELS
from cfd_studio.physics.materials import Fluid, air, water
from cfd_studio.physics.models import FlowSettings, TurbulenceModel
from cfd_studio.physics.thermal import ThermalSettings
from cfd_studio.solver.cht_case import (
    P_ATM, ChtFluidSetup, ChtSetup, ChtWallCondition, default_setup, solid_groups, wall_targets,
)

WATER, AIR, OWN = "water", "air", "own"      # own: benutzerdefinierter Stoff aus dem Projekt
DB, FUEL = "db:", "fuel:"
DEFAULT_WALL = "Standard-Außenwand"          # Name der Wandbedingung aus den Projekteinstellungen
FLUE_GAS_T = 300.0                           # °C, Vorbelegung für Verbrennungsabgas

FLOW_TYPES = {"auto": "Laminar und turbulent", "laminar": "Nur laminar", "turbulent": "Nur turbulent"}
WALL_TYPES = {"adiabatic": "Adiabate Wand", "convection": "Wärmeübergangskoeffizient",
              "heat_flux": "Wärmestromdichte", "temperature": "Wandtemperatur"}
# Grundzellen über die mittlere Modellabmessung je Auflösungsstufe (3 = bisheriger Vorschlag)
CELLS_ACROSS = {1: 20, 2: 28, 3: 40, 4: 50, 5: 64, 6: 80, 7: 100}
GAP_CELLS = 3                                # Zellen über die kleinste Spaltweite
MAX_SURFACE_LEVEL = 4


@dataclass
class ProjectSetup:
    # Analysetyp
    external: bool = False                   # externe Strömung: Luft um die Bauteile, ohne Wärmeleitung
    flow_direction: str = "x+"               # Anströmrichtung
    flow_velocity: float = 10.0              # m/s
    heat_conduction: bool = False            # Wärmeleitung in Festkörpern (Baugruppe)
    radiation: str = "off"
    gravity: str = ""                        # "" aus, sonst z. B. "-z"
    # Fluide
    fluids: list[str] = field(default_factory=lambda: [WATER])
    default_fluid: str = WATER
    flow_type: str = "auto"
    condensation: bool = False
    air_ratio: float = 1.2                   # Luftzahl des Abgases
    # Festkörper
    solid: str = "steel"
    aluminium_by_name: bool = True           # Teile mit „alu“ oder „profil“ im Namen: Aluminium
    # Wand
    wall_kind: str = "adiabatic"
    wall_htc: float = 10.0                   # W/(m²·K)
    wall_ambient: float = 20.0               # °C
    wall_heat_flux: float = 1000.0           # W/m², positiv = Heizen
    wall_temperature: float = 60.0           # °C
    roughness_mm: float = 0.0                # k_s in mm
    # Anfangs- und Umgebungsbedingungen: Vorbelegung für Ein- und Auslässe, Stoffwerte
    pressure_gas: float = P_ATM / 1e5        # bar absolut
    pressure_liquid: float = 3.0
    t_gas: float = 20.0                      # °C
    t_liquid: float = 20.0
    own_start: bool = False                  # eigene Starttemperaturen statt automatischer Startwerte
    t_start_fluid: float = 20.0
    t_start_solid: float = 20.0
    # Ergebnis- und Geometrieauflösung
    level: int = 3
    min_gap_mm: float = 0.0                  # kleinste Spaltweite, 0 = nicht vorgegeben

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "ProjectSetup":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (d or {}).items() if k in known})

    def changed(self, other: "ProjectSetup") -> set[str]:
        """Angaben, die sich gegenüber ``other`` unterscheiden."""
        a, b = asdict(self), asdict(other)
        return {k for k in a if a[k] != b[k]}


# ------------------------------------------------------------------ Stoffe
def is_gas(key: str) -> bool:
    if key == AIR or key.startswith(FUEL):
        return True
    if key.startswith(DB):
        from cfd_studio.core.material_db import all_fluids

        m = all_fluids().get(key[len(DB):])
        return m is not None and m.kind == "gas"
    return False


def fluid_name(key: str) -> str:
    if key == WATER:
        return "Wasser"
    if key == AIR:
        return "Luft"
    if key == OWN:
        return "Benutzerdefiniert (im Projekt)"
    if key.startswith(FUEL):
        return f"Abgas {FUELS[key[len(FUEL):]][0]}"
    from cfd_studio.core.material_db import all_fluids

    m = all_fluids().get(key[len(DB):])
    return m.name if m is not None else key[len(DB):]


def fluid_tree(heat_conduction: bool = True) -> list[tuple[str, list[tuple[str, str]]]]:
    """Auswahl wie in Flow: (Gruppe, [(Schlüssel, Name)]). Verbrennungsabgas nur mit Wärmeleitung in
    Festkörpern – die Einzelfluid-Berechnung rechnet mit festen Stoffwerten."""
    from cfd_studio.core.material_db import all_fluids

    gases = [(AIR, "Luft")] + [(DB + k, m.name) for k, m in all_fluids(kind="gas").items()]
    liquids = [(WATER, "Wasser")] + [(DB + k, m.name) for k, m in all_fluids(kind="liquid").items()]
    out = [("Gase", gases), ("Flüssigkeiten", liquids)]
    if heat_conduction:
        out.insert(1, ("Abgas (Verbrennung)", [(FUEL + k, f"Abgas {v[0]}") for k, v in FUELS.items()]))
    return out


def default_temperature(key: str) -> float:
    """Vorbelegung der Temperatur zum Stoff (°C)."""
    if key.startswith(FUEL):
        return FLUE_GAS_T
    if key.startswith(DB):
        from cfd_studio.core.material_db import all_fluids

        m = all_fluids().get(key[len(DB):])
        return float(m.ref_t) if m is not None else 20.0
    return 20.0


def make_fluid(key: str, t: float, p_bar: float = P_ATM / 1e5) -> Fluid:
    """Stoffwerte für die Einzelfluid-Berechnung. Datenbankstoffe mit ihren festen Werten, Gase über das
    ideale Gasgesetz bei Temperatur und Druck."""
    if key == WATER:
        return water(t)
    if key == AIR:
        return air(t, p_bar * 1e5)
    if not key.startswith(DB):
        raise ValueError(f"{fluid_name(key)}: nur mit Wärmeleitung in Festkörpern berechenbar")
    from cfd_studio.core.material_db import all_fluids

    m = all_fluids().get(key[len(DB):])
    if m is None:
        raise ValueError(f"Stoff „{key[len(DB):]}“ steht nicht mehr in der Datenbank")
    if m.kind != "gas":
        return Fluid(m.name, m.density, m.viscosity, "liquid", temperature=t, speed_of_sound=1400.0, cp=m.cp,
                     conductivity=m.conductivity)
    p, r, tk = p_bar * 1e5, 8314.46 / m.molar_mass, t + 273.15
    kappa = m.cp / max(m.cp - r, 1.0)
    return Fluid(m.name, p / (r * tk), m.viscosity, "gas", temperature=t, pressure=p,
                 speed_of_sound=(kappa * r * tk) ** 0.5, cp=m.cp, conductivity=m.conductivity)


def set_medium(f: ChtFluidSetup, key: str, air_ratio: float = 1.2) -> None:
    """Stoff in ein Fluid der Baugruppe eintragen (Art, Datenbankwerte, Brennstoff)."""
    from cfd_studio.core.material_db import all_fluids

    if key == OWN:
        return
    f.kind = "gas" if is_gas(key) else "liquid"
    f.medium, f.medium_name, f.table, f.fuel = "", "", None, ""
    f.molar_mass = 28.96
    if key.startswith(FUEL):
        f.fuel, f.air_ratio = key[len(FUEL):], air_ratio
    elif key.startswith(DB):
        k = key[len(DB):]
        m = all_fluids().get(k)
        if m is None:
            raise ValueError(f"Stoff „{k}“ steht nicht mehr in der Datenbank")
        f.medium, f.medium_name = k, m.name
        f.density, f.viscosity, f.cp, f.conductivity = m.density, m.viscosity, m.cp, m.conductivity
        f.molar_mass = m.molar_mass
        f.table = [list(r) for r in m.table] if m.table else None
    elif key == WATER:
        w = water(min(max(f.t_inlet, 0.0), 100.0))
        f.density, f.viscosity, f.cp, f.conductivity = w.density, w.dynamic_viscosity, w.cp, w.conductivity


def region_name(key: str) -> str:
    """Bereichsname für OpenFOAM: klein, ohne Umlaute und Sonderzeichen."""
    if key.startswith(FUEL):
        return "abgas"
    text = fluid_name(key).lower().split(",")[0]
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(a, b)
    word = re.sub(r"[^a-z0-9]", "", re.split(r"[\s(]", text)[0])
    return word or "fluid"


# ------------------------------------------------------------------ Einzelfluid
def _start(ps: ProjectSetup) -> tuple[float, float]:
    return (ps.t_gas, ps.pressure_gas) if is_gas(ps.default_fluid) else (ps.t_liquid, ps.pressure_liquid)


def to_flow(ps: ProjectSetup, base: FlowSettings | None = None, keys: set[str] | None = None) -> FlowSettings:
    base = base or FlowSettings()

    def on(*names: str) -> bool:
        return keys is None or bool(keys & set(names))
    kw = {}
    t, p = _start(ps)
    if ps.default_fluid != OWN and on("default_fluid", "t_gas", "t_liquid", "pressure_gas"):
        kw["fluid"] = make_fluid(ps.default_fluid, t, p)
    if on("flow_type"):
        kw["turbulence"] = {"laminar": TurbulenceModel.LAMINAR, "turbulent": TurbulenceModel.K_OMEGA_SST}.get(
            ps.flow_type, TurbulenceModel.AUTO)
    if on("roughness_mm"):
        kw["wall_roughness"] = ps.roughness_mm / 1000.0
    if on("wall_kind", "wall_htc", "wall_ambient", "wall_heat_flux", "wall_temperature"):
        if ps.wall_kind == "adiabatic":
            kw["thermal"] = None
        else:
            kw["thermal"] = replace(base.thermal or ThermalSettings(inlet_temperature=t), wall_mode=ps.wall_kind,
                                    wall_temperature=ps.wall_temperature, wall_heat_flux=ps.wall_heat_flux,
                                    ambient_temperature=ps.wall_ambient, external_htc=ps.wall_htc)
    return replace(base, **kw)


def to_mesh(ps: ProjectSetup, base: SnappySettings | None = None, diameter: float = 0.0) -> SnappySettings:
    """Netzstufe und Engstellen; die Stufe an Engstellen folgt aus dem Durchmesser, sobald er bekannt ist."""
    s = (base or SnappySettings()).with_level(ps.level)
    if ps.min_gap_mm <= 0:
        return replace(s, gap_cells=0)
    level = s.gap_max_level
    if diameter > 0:
        need = ps.min_gap_mm / 1000.0 / GAP_CELLS
        level = next((k for k in range(1, 6) if s.cell_size_at(diameter, k) <= need), 5)
    return replace(s, gap_cells=GAP_CELLS, gap_max_level=level)


def from_flow(flow: FlowSettings, mesh: SnappySettings | None = None) -> ProjectSetup:
    from cfd_studio.core.material_db import all_fluids

    fl = flow.fluid
    if fl.name.startswith("Wasser (") and not fl.is_gas:
        key = WATER
    elif fl.name.startswith("Luft (") and fl.is_gas:
        key = AIR
    else:
        key = next((DB + k for k, m in all_fluids().items() if m.name == fl.name and (m.kind == "gas") == fl.is_gas),
                   OWN)
    ps = ProjectSetup(fluids=[key], default_fluid=key, roughness_mm=round(flow.wall_roughness * 1000.0, 9))
    t = fl.temperature if fl.temperature is not None else 20.0
    if fl.is_gas:
        ps.t_gas = t
        if fl.pressure is not None:
            ps.pressure_gas = fl.pressure / 1e5
    else:
        ps.t_liquid = t
    ps.flow_type = {TurbulenceModel.AUTO: "auto", TurbulenceModel.LAMINAR: "laminar"}.get(flow.turbulence, "turbulent")
    th = flow.thermal
    if th is not None:
        ps.wall_kind, ps.wall_temperature, ps.wall_heat_flux = th.wall_mode, th.wall_temperature, th.wall_heat_flux
        ps.wall_ambient, ps.wall_htc = th.ambient_temperature, th.external_htc
    if mesh is not None and mesh.global_level is not None:
        ps.level = mesh.global_level
    return ps


# ------------------------------------------------------------------ Baugruppe
def _alu(name: str) -> bool:
    return bool(re.search(r"alu|profil", name, re.I))


def _fluid_for(kind: str, ps: ProjectSetup) -> str:
    """Projektfluid für einen Strömungsraum, der nach Deckelnamen Gas oder Flüssigkeit ist: Standardfluid,
    sonst das erste Projektfluid gleicher Art, sonst das Standardfluid."""
    want = kind == "gas"
    if is_gas(ps.default_fluid) == want:
        return ps.default_fluid
    return next((k for k in ps.fluids if is_gas(k) == want), ps.default_fluid)


def cell_sizes(ps: ProjectSetup, geo) -> tuple[float, int]:
    """Grundzelle (m) und Netzstufe an den Flächen aus Auflösung und kleinster Spaltweite."""
    lo, hi = np.array(geo.bounds[:3]), np.array(geo.bounds[3:])
    size = float(np.sort(hi - lo)[1])
    cell, level = size / CELLS_ACROSS[ps.level], 2
    if ps.min_gap_mm > 0:
        need = ps.min_gap_mm / 1000.0 / GAP_CELLS
        while cell / 2 ** level > need * 1.0001 and level < MAX_SURFACE_LEVEL:
            level += 1
        cell = max(min(cell, need * 2 ** level), size / (2 * CELLS_ACROSS[7]))
    return cell, level


def to_cht(ps: ProjectSetup, geo, base: ChtSetup | None = None, keys: set[str] | None = None) -> ChtSetup:
    """Einstellungen auf eine zerlegte Baugruppe übertragen. ``keys=None``: neues Projekt, alle Angaben;
    Ein- und Auslässe bleiben leer. Mit ``keys`` nur die genannten: Druck und Temperatur dann nur bei
    Fluiden, deren Ein- bzw. Auslass noch fehlt, der Werkstoff nur bei Teilen mit dem bisherigen Standard."""
    s = ChtSetup.from_dict((base or default_setup(geo, with_boundaries=False)).to_dict())
    new = keys is None

    def on(*names: str) -> bool:
        return new or bool(keys & set(names))
    if on("radiation"):
        s.radiation = ps.radiation
    if on("gravity"):
        s.gravity = ps.gravity
    if on("condensation"):
        s.condensation = ps.condensation
    if on("flow_type"):
        s.turbulence_model = "laminar" if ps.flow_type == "laminar" else \
            s.turbulence_model if s.turbulence_model != "laminar" else "kOmegaSST"
    renamed = {}
    if on("fluids", "default_fluid"):
        used: set[str] = set()
        for f in s.fluids:
            key = _fluid_for(f.kind, ps)
            if not new and key == _fluid_key(f):          # Stoff unverändert: Name und Werte lassen
                used.add(f.name)
                continue
            old_kind = f.kind
            f.set_main(t_inlet=ps.t_gas if is_gas(key) else ps.t_liquid,
                       p_outlet=(ps.pressure_gas if is_gas(key) else ps.pressure_liquid) * 1e5)
            set_medium(f, key, ps.air_ratio)
            name, i = region_name(key), 2
            while name in used:
                name, i = f"{region_name(key)}{i}", i + 1
            used.add(name)
            renamed[f.name] = name
            f.name = name
            if f.kind != old_kind and f.has_flow_opening():      # Vorgabe passend zur Art
                kind, value = ("mass_flow", 0.02) if f.kind == "gas" else ("volume_flow", 1.0 / 3600)
                f.set_main(flow_kind=kind, flow_value=value)
    if on("t_gas", "t_liquid", "pressure_gas", "pressure_liquid", "air_ratio"):
        for f in s.fluids:
            gas = f.kind == "gas"
            if on("t_gas" if gas else "t_liquid") and not f.inlet:
                f.t_inlet = ps.t_gas if gas else ps.t_liquid
                if _fluid_key(f) == WATER:
                    set_medium(f, WATER)
            if on("pressure_gas" if gas else "pressure_liquid") and not f.outlet:
                f.p_outlet = (ps.pressure_gas if gas else ps.pressure_liquid) * 1e5
            if on("air_ratio") and f.fuel in FUELS:
                f.air_ratio = ps.air_ratio
    if on("solid", "aluminium_by_name"):
        _set_solids(s, ps, geo, new)
    if on("wall_kind", "wall_htc", "wall_ambient", "wall_heat_flux", "wall_temperature"):
        s.walls = [w for w in s.walls if w.name != DEFAULT_WALL]
        if ps.wall_kind != "adiabatic":                   # vorn: später gesetzte Bedingungen haben Vorrang
            s.walls.insert(0, ChtWallCondition(DEFAULT_WALL, [t[0] for t in wall_targets(geo, s)], ps.wall_kind,
                                               temperature=ps.wall_temperature, heat_flux=ps.wall_heat_flux,
                                               htc=ps.wall_htc, ambient=ps.wall_ambient))
    for w in s.walls:
        w.targets = [f"fluid:{renamed.get(t[6:], t[6:])}" if t.startswith("fluid:") else t for t in w.targets]
    for g in s.goals:
        g.fluid = renamed.get(g.fluid, g.fluid)
    if on("own_start", "t_start_fluid", "t_start_solid"):
        s.t_start_fluid = ps.t_start_fluid if ps.own_start else None
        s.t_start_solid = ps.t_start_solid if ps.own_start else None
    if on("level", "min_gap_mm"):
        s.cell_size, s.surface_level = cell_sizes(ps, geo)
    return s


def _set_solids(s: ChtSetup, ps: ProjectSetup, geo, new: bool) -> None:
    now = {b: g.material for g in s.solids for b in g.bodies}
    old = _main_solid(s)
    materials = {}
    for b in geo.bodies:
        if b.point is None or (not new and b.key not in now):
            continue                                      # nicht gerechnete Teile bleiben draußen
        if ps.aluminium_by_name and _alu(b.name):
            materials[b.key] = "aluminium" if new or now[b.key] in (old, "aluminium") else now[b.key]
        elif new or now[b.key] == old:
            materials[b.key] = ps.solid
        else:
            materials[b.key] = now[b.key]
    props = {g.material: g.props() for g in s.solids}
    tables = {g.material: g.table for g in s.solids if g.table}
    s.solids = solid_groups(geo, materials, s.contacts, props, s.heat_sources, s.part_fouling, tables,
                            s.fixed_temperatures)


def _main_solid(s: ChtSetup) -> str:
    count: dict[str, int] = {}
    for g in s.solids:
        count[g.material] = count.get(g.material, 0) + len(g.bodies)
    rest = {k: n for k, n in count.items() if k != "aluminium"} or count
    return max(rest, key=rest.get) if rest else "steel"


def _fluid_key(f: ChtFluidSetup) -> str:
    if f.medium:
        return DB + f.medium
    if f.kind != "gas":
        return WATER
    return FUEL + f.fuel if f.fuel in FUELS else AIR


def from_cht(s: ChtSetup, geo=None) -> ProjectSetup:
    ps = ProjectSetup(heat_conduction=True, radiation=s.radiation, gravity=s.gravity or "",
                      condensation=bool(s.condensation))
    ps.fluids = list(dict.fromkeys(_fluid_key(f) for f in s.fluids)) or [WATER]
    ps.default_fluid = ps.fluids[0]
    ps.flow_type = "laminar" if s.turbulence_model == "laminar" else "auto"
    for f in s.fluids:
        if f.kind == "gas":
            ps.t_gas, ps.pressure_gas, ps.air_ratio = f.t_inlet, f.p_outlet / 1e5, f.air_ratio
        else:
            ps.t_liquid, ps.pressure_liquid = f.t_inlet, f.p_outlet / 1e5
    ps.solid = _main_solid(s)
    if geo is not None:
        mats = {b: g.material for g in s.solids for b in g.bodies}
        ps.aluminium_by_name = all(mats.get(b.key, "aluminium") == "aluminium" for b in geo.bodies if _alu(b.name))
    w = next((w for w in s.walls if w.name == DEFAULT_WALL), None)
    if w is not None and w.kind in WALL_TYPES:
        ps.wall_kind, ps.wall_temperature, ps.wall_heat_flux = w.kind, w.temperature, w.heat_flux
        ps.wall_htc, ps.wall_ambient = w.htc, w.ambient
    ps.own_start = s.t_start_fluid is not None or s.t_start_solid is not None
    if s.t_start_fluid is not None:
        ps.t_start_fluid = s.t_start_fluid
    if s.t_start_solid is not None:
        ps.t_start_solid = s.t_start_solid
    return ps


# ------------------------------------------------------------------ Prüfung und Modell
def problems(ps: ProjectSetup) -> dict[str, list[str]]:
    """Fehlende oder unzulässige Angaben je Seite (Schlüssel wie im Navigator)."""
    out: dict[str, list[str]] = {}

    def add(page: str, text: str) -> None:
        out.setdefault(page, []).append(text)
    if not ps.fluids:
        add("fluids", "Kein Projektfluid gewählt.")
    elif ps.default_fluid not in ps.fluids:
        add("fluids", "Standardfluid festlegen.")
    gases = [k for k in ps.fluids if is_gas(k)]
    fuels = [k for k in ps.fluids if k.startswith(FUEL)]
    if fuels and not ps.heat_conduction:
        add("fluids", "Verbrennungsabgas braucht „Wärmeleitung in Festkörpern“ (Seite Analysetyp).")
    if ps.condensation and not fuels:
        add("fluids", "Kondensation braucht ein Verbrennungsabgas als Projektfluid.")
    if ps.radiation != "off" and not gases:
        add("analysis", "Strahlung wird im Gas gerechnet: Bitte ein Gas als Projektfluid wählen.")
    if ps.heat_conduction and not ps.solid:
        add("solid", "Standard-Werkstoff wählen.")
    if WATER in ps.fluids and not 0.0 <= ps.t_liquid <= 100.0:
        add("initial", "Wasser: Temperatur 0 … 100 °C.")
    if not ps.heat_conduction and ps.default_fluid == AIR and not -50.0 <= ps.t_gas <= 400.0:
        add("initial", "Luft: Temperatur −50 … 400 °C.")
    if ps.level not in GLOBAL_LEVELS:
        add("resolution", "Auflösung 1 … 7 wählen.")
    return out


def inspect_model(step: Path) -> dict:
    """Schnelle Einordnung einer STEP-Datei ohne CAD-Kern: ``kind`` = ``assembly`` (Deckel oder benannte
    Öffnungen), ``parts`` (mehrere Bauteile) oder ``single``."""
    from cfd_studio.geometry.cht_geometry import assembly_ports, step_parts, step_text

    ports = [step_text(n) for n in assembly_ports(Path(step))]
    parts = step_parts(Path(step))
    return {"kind": "assembly" if ports else "parts" if len(parts) > 1 else "single", "ports": ports, "parts": parts}


__all__ = ["ProjectSetup", "WATER", "AIR", "OWN", "DB", "FUEL", "DEFAULT_WALL", "FLOW_TYPES", "WALL_TYPES", "is_gas",
           "fluid_name", "fluid_tree", "default_temperature", "make_fluid", "set_medium", "to_flow", "to_mesh",
           "from_flow", "to_cht", "from_cht", "cell_sizes", "problems", "inspect_model"]
