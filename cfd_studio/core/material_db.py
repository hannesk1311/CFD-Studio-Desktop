"""Werkstoff- und Fluiddatenbank (wie die Engineering-Datenbank in SolidWorks Flow).

Eingebaute Stoffe stehen im Programm; eigene Stoffe speichert der Anwender in
``werkstoffe.json`` neben den Einstellungen (Benutzerprofil). Eigene Festkörper
werden beim Laden in ``SOLID_MATERIALS`` und ``MAX_SERVICE_TEMPERATURE``
eingetragen (Schlüssel ``user:<name>``), damit alle Auswahllisten sie zeigen.
In Projekten werden die Stoffwerte zusätzlich gespeichert, so bleibt eine
Rechnung reproduzierbar, auch wenn der Stoff später geändert oder gelöscht wird.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

DB_FILE = "werkstoffe.json"
USER_PREFIX = "user:"


@dataclass
class SolidMaterial:
    name: str
    conductivity: float                # W/(m·K)
    density: float                     # kg/m³
    cp: float                          # J/(kg·K)
    t_max: float | None = None         # °C, Richtwert der Dauertemperatur
    note: str = ""
    # Temperaturabhängigkeit: Zeilen [T °C, λ, c_p]; ohne Tabelle gelten die konstanten Werte oben
    table: list | None = None
    source: str = ""


@dataclass
class FluidMaterial:
    """Fluid mit konstanten Stoffwerten. Gase: Dichte aus idealem Gas mit ``molar_mass``."""
    name: str
    kind: str = "liquid"               # liquid | gas
    density: float = 1000.0            # kg/m³ (Flüssigkeit)
    viscosity: float = 1e-3            # Pa·s
    cp: float = 4180.0                 # J/(kg·K)
    conductivity: float = 0.6          # W/(m·K)
    molar_mass: float = 28.96          # g/mol (Gas)
    note: str = ""
    # Temperaturabhängigkeit: Zeilen [T °C, ρ, c_p, λ, μ]; ohne Tabelle gelten die konstanten Werte oben
    table: list | None = None
    ref_t: float = 20.0                # Temperatur der konstanten Werte oben (°C)
    source: str = ""


# Eingebaute Fluide: alle temperaturabhängig, Tabellen in fluid_tables.json
# (CoolProp; Abgase und Mineralöle: tools/gen_extra_tables.py).
BUILTIN_FLUIDS: dict[str, FluidMaterial] = {}


def _load_tables() -> None:
    """Fluide mit Temperaturtabelle (CoolProp) aus fluid_tables.json zu den eingebauten hinzufügen."""
    from cfd_studio.physics import fluid_table as ft

    try:
        data = json.loads((Path(__file__).with_name("fluid_tables.json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    src = data.get("_quelle", "")
    for key, e in (data.get("fluids") or {}).items():
        tab = e["table"]
        rho, cp, k, mu = ft.properties(tab, e.get("ref_t", 20.0))
        lo, hi = ft.t_range(tab)
        source = e.get("source", src)
        note = f"{e.get('note', '')}; Tabelle {lo:.0f} … {hi:.0f} °C, {source}".strip("; ")
        BUILTIN_FLUIDS[key] = FluidMaterial(e["name"], e["kind"], rho, mu, cp, k, e.get("molar_mass", 28.96), note,
                                            table=tab, ref_t=e.get("ref_t", 20.0), source=source)


_load_tables()


@dataclass
class MaterialDatabase:
    solids: dict[str, SolidMaterial] = field(default_factory=dict)     # Schlüssel user:<name>
    fluids: dict[str, FluidMaterial] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"solids": {k: asdict(v) for k, v in self.solids.items()},
                "fluids": {k: asdict(v) for k, v in self.fluids.items()}}

    @classmethod
    def from_dict(cls, d: dict) -> "MaterialDatabase":
        db = cls()
        for k, v in (d.get("solids") or {}).items():
            try:
                db.solids[k] = SolidMaterial(**v)
            except TypeError:
                continue
        for k, v in (d.get("fluids") or {}).items():
            try:
                db.fluids[k] = FluidMaterial(**v)
            except TypeError:
                continue
        return db


def user_key(name: str, existing) -> str:
    base = USER_PREFIX + (re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "stoff")
    key, i = base, 2
    while key in existing:
        key, i = f"{base}_{i}", i + 1
    return key


def new_key(name: str, existing) -> str:
    """Schlüssel für einen neu angelegten Stoff. Mit Zufallsteil, damit ein Projekt nach Löschen und Neuanlegen
    (oder auf einem anderen Rechner) nie die Werte eines fremden Stoffs übernimmt."""
    return user_key(f"{name} {uuid.uuid4().hex[:6]}", existing)


def db_path() -> Path:
    from cfd_studio.app.config import settings_path

    return settings_path().parent / DB_FILE


def load_db(path: Path | None = None) -> MaterialDatabase:
    path = Path(path) if path else db_path()
    try:
        return MaterialDatabase.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return MaterialDatabase()


def save_db(db: MaterialDatabase, path: Path | None = None) -> Path:
    path = Path(path) if path else db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(db.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    return path


_BUILTIN_SOLID_KEYS: set[str] | None = None


def apply(db: MaterialDatabase) -> None:
    """Eigene Festkörper in die Auswahllisten übernehmen (vorherige eigene ersetzen)."""
    global _BUILTIN_SOLID_KEYS
    from cfd_studio.solver.cht_case import MAX_SERVICE_TEMPERATURE, SOLID_MATERIALS, SOLID_TABLES

    if _BUILTIN_SOLID_KEYS is None:
        _BUILTIN_SOLID_KEYS = {k for k in SOLID_MATERIALS if not k.startswith(USER_PREFIX)}
    for k in [k for k in SOLID_MATERIALS if k.startswith(USER_PREFIX)]:
        del SOLID_MATERIALS[k]
        MAX_SERVICE_TEMPERATURE.pop(k, None)
    for k in [k for k in SOLID_TABLES if k.startswith(USER_PREFIX)]:
        del SOLID_TABLES[k]
    for k, m in db.solids.items():
        SOLID_MATERIALS[k] = (m.name, m.conductivity, m.density, m.cp)
        if m.table:
            SOLID_TABLES[k] = m.table
        if m.t_max:
            MAX_SERVICE_TEMPERATURE[k] = (m.t_max, m.note or "eigener Richtwert")


def load_and_apply(path: Path | None = None) -> MaterialDatabase:
    db = load_db(path)
    apply(db)
    return db


def all_fluids(db: MaterialDatabase | None = None, kind: str | None = None) -> dict[str, FluidMaterial]:
    """Eingebaute und eigene Fluide mit konstanten Stoffwerten (optional nur eine Art)."""
    db = db if db is not None else load_db()
    out = {**BUILTIN_FLUIDS, **db.fluids}
    return {k: v for k, v in out.items() if kind is None or v.kind == kind}


def solid_rows():
    """Eingebaute Festkörper für die Anzeige: (Schlüssel, SolidMaterial) – mit Tabelle, falls vorhanden."""
    from cfd_studio.solver.cht_case import MAX_SERVICE_TEMPERATURE, SOLID_MATERIALS, SOLID_TABLE_SOURCES, SOLID_TABLES

    from cfd_studio.physics import solid_table as st

    for key, (name, k, rho, cp) in SOLID_MATERIALS.items():
        if not key.startswith(USER_PREFIX):
            if key in SOLID_TABLES:                      # Anzeige wie in der Kurve: Werte bei 20 °C
                k, cp = st.properties(SOLID_TABLES[key], 20.0)
            lim = MAX_SERVICE_TEMPERATURE.get(key, (None, ""))
            yield key, SolidMaterial(name, k, rho, cp, lim[0], lim[1], SOLID_TABLES.get(key),
                                     SOLID_TABLE_SOURCES.get(key, ""))


__all__ = ["SolidMaterial", "FluidMaterial", "MaterialDatabase", "BUILTIN_FLUIDS", "load_db", "save_db",
           "load_and_apply", "apply", "all_fluids", "user_key", "db_path", "USER_PREFIX"]
