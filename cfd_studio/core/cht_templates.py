"""Projektvorlagen für Baugruppen-Wärmetauscher.

Eine Vorlage hält fest, was bei jedem neuen Projekt gleicher Bauart wieder eingegeben werden
müsste: Gas und Flüssigkeit (Stoff, Brennstoff, Luftzahl, Durchsatz, Temperaturen, Druck,
Belag), Werkstoffe der Bauteile (nach Namensmuster), Netz- und Löser-Einstellungen,
Zielgrößen und Referenzwerte.

Durchsätze stehen in gespeicherten Vorlagen für das **ganze Bauteil**. Beim Anwenden auf ein
Halbmodell werden sie halbiert – das ist eine häufige Fehlerquelle beim Eingeben von Hand.
Ausnahme: Vorlagen mit ``per_model`` (die eingebaute Vorlage) übernehmen die Werte unverändert
für das Rechenmodell.

Vorlagen liegen als JSON-Dateien im Benutzerprofil (``…/CFD Studio/vorlagen``). Eine
Vorlage „Abgas-Wärmetauscher“ ist eingebaut.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import asdict
from pathlib import Path

from cfd_studio.solver.cht_case import ChtFluidSetup, ChtSetup, ChtSolidSetup, default_setup

FLUID_KEYS = ("name", "flow_kind", "flow_value", "t_inlet", "p_outlet", "t_mean", "density", "viscosity", "cp",
              "conductivity", "molar_mass", "medium", "medium_name", "fouling", "fuel", "air_ratio",
              "water_fraction", "periodic_pair", "periodic_kind", "periodic_axis", "particles")
SETTING_KEYS = ("surface_level", "fluid_level", "iterations", "axial_stretch", "layers", "layer_expansion",
                "layer_final", "solver", "temperature_dependent", "solid_temperature_dependent", "condensation",
                "condensation_start", "condensation_ramp",
                "gravity", "map_previous", "energy_second_order", "bridge_islands", "radiation", "wall_emissivity",
                "gas_absorption", "turbulence_model", "t_start_fluid", "t_start_solid")
# „Berechnungsoptionen“: nur in der Vorlage, wenn vom Standard abweichend
OPTIONAL_SETTING_KEYS = ("stop_on_goals", "analysis_window", "save_interval")
EXTENSIVE_FLUID = ("flow_value",)          # beim Halbmodell halbieren

BUILTIN: list[dict] = [{
    "name": "Abgas-Wärmetauscher (Erdgas, Wasser)",
    "builtin": True,
    "description": "Beispielwerte für einen Abgaswärmetauscher: Erdgas-Abgas λ = 1,0 mit 100 kg/h bei 300 °C, "
                   "Heizungswasser 1,2 m³/h bei 60 °C und 3 bar – Durchsätze gelten für das gerechnete Modell (auch "
                   "beim Halbmodell nicht halbiert). Abgaseintritt/Stahlteile Stahl, sonst Aluminium. "
                   "Temperaturabhängige Stoffwerte, Energie 2. Ordnung, Kondensation aus.",
    "gas": {"name": "abgas", "flow_kind": "mass_flow", "flow_value": 100.0 / 3600, "t_inlet": 300.0,
            "p_outlet": 101325.0, "fuel": "natural_gas", "air_ratio": 1.0, "fouling": 0.0},
    "liquid": {"name": "wasser", "flow_kind": "volume_flow", "flow_value": 1.2 / 3600, "t_inlet": 60.0,
               "p_outlet": 3e5, "density": 983.0, "viscosity": 4.7e-4, "cp": 4185.0, "conductivity": 0.65,
               "fouling": 0.0},
    "per_model": True,              # Durchsätze gelten für das Rechenmodell (nicht halbieren)
    "solids": [{"name": "fest_steel", "material": "steel", "pattern": r"abgaseintritt|edelstahl|stahl|steel|inox"},
               {"name": "fest_aluminium", "material": "aluminium", "pattern": ""}],
    "settings": {"temperature_dependent": True, "energy_second_order": True, "condensation": False,
                 "bridge_islands": True, "map_previous": True, "solver": "openfoam", "iterations": 2000},
    "goals": [],
    "references": {},
}]


STANDARD = {"name": "Standard", "builtin": True, "general": {},
            "description": "Wasser bei 20 °C, adiabate Wände, Netzstufe 3. Ein Körper: nur Strömung; Baugruppe: mit "
                           "Wärmeleitung in den Bauteilen."}


def project_templates(directory: Path | None = None) -> list[dict]:
    """Vorlagen für ein neues Projekt: „Standard“, eingebaute und eigene."""
    return [STANDARD] + list_templates(directory)


def general_template(name: str, setup, description: str = "") -> dict:
    """Vorlage wie in SolidWorks Flow: nur Projekteinstellungen (``ProjectSetup``), keine Randbedingungen,
    Ziele oder Läufe."""
    return {"name": name, "description": description, "general": setup.to_dict()}


def template_setup(template: dict, assembly: bool):
    """Projekteinstellungen, mit denen ein neues Projekt aus der Vorlage startet. ``assembly``: das Modell
    enthält Deckel oder mehrere Teile und wird mit Wärmeleitung in den Bauteilen gerechnet."""
    from cfd_studio.core.project_setup import ProjectSetup

    if "general" in template:
        setup = ProjectSetup.from_dict(template["general"])
        setup.heat_conduction = setup.heat_conduction or assembly
        return setup
    return ProjectSetup(heat_conduction=True)        # Wärmetauscher-Vorlage: Werte kommen nach dem Zerlegen dazu


def templates_dir() -> Path:
    from cfd_studio.app.config import settings_path

    return settings_path().parent / "vorlagen"


def _safe(name: str) -> str:
    return re.sub(r"[^\w\-. ]+", "_", name).strip() or "vorlage"


def list_templates(directory: Path | None = None) -> list[dict]:
    """Eingebaute und gespeicherte Vorlagen (gespeicherte mit gleichem Namen ersetzen eingebaute)."""
    d = Path(directory) if directory is not None else templates_dir()
    own = []
    if d.is_dir():
        for p in sorted(d.glob("*.json")):
            try:
                t = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(t, dict) and t.get("name"):
                t["path"] = str(p)
                own.append(t)
    names = {t["name"] for t in own}
    return [t for t in BUILTIN if t["name"] not in names] + own


def save_template(template: dict, directory: Path | None = None) -> Path:
    d = Path(directory) if directory is not None else templates_dir()
    d.mkdir(parents=True, exist_ok=True)
    data = {k: v for k, v in template.items() if k not in ("path", "builtin")}
    path = d / f"{_safe(template['name'])}.json"
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    return path


def delete_template(template: dict) -> bool:
    p = template.get("path")
    if not p:
        return False
    try:
        Path(p).unlink()
        return True
    except OSError:
        return False


def template_from_setup(name: str, setup: ChtSetup, geo, symmetry: bool, references: dict | None = None,
                        description: str = "") -> dict:
    """Vorlage aus einem Projekt: Durchsätze auf das ganze Bauteil hochgerechnet, Werkstoffe als
    Muster aus den Bauteilnamen."""
    factor = 2.0 if symmetry else 1.0
    out = {"name": name, "description": description, "solids": [], "goals": [], "references": references or {}}
    for kind in ("gas", "liquid"):
        f = next((x for x in setup.fluids if x.kind == kind), None)
        if f is None:
            continue
        d = {k: getattr(f, k) for k in FLUID_KEYS}
        for k in EXTENSIVE_FLUID:
            d[k] = float(d[k]) * factor
        out[kind] = d
    for s in setup.solids:
        names = [geo.body(b).name for b in s.bodies if geo is not None and _has_body(geo, b)]
        pattern = "|".join(re.escape(n) for n in sorted(set(names)))
        out["solids"].append({"name": s.name, "material": s.material, "pattern": pattern,
                              "conductivity": s.conductivity, "density": s.density, "cp": s.cp})
    if out["solids"]:                    # letzter Bereich nimmt alle übrigen (auch neue) Bauteile
        out["solids"][-1]["pattern"] = ""
    out["settings"] = setting_values(setup)
    out["cell_size"] = setup.cell_size
    out["goals"] = [asdict(g) for g in setup.goals]
    if setup.equation_goals:
        out["equation_goals"] = [asdict(e) for e in setup.equation_goals]
    return out


def setting_values(setup) -> dict:
    """Einstellungen, die eine Vorlage mitnimmt."""
    out = {k: getattr(setup, k) for k in SETTING_KEYS}
    changed = [k for k in OPTIONAL_SETTING_KEYS if getattr(setup, k) != getattr(ChtSetup, k)]
    out.update({k: getattr(setup, k) for k in changed})
    return out


def _has_body(geo, key: str) -> bool:
    try:
        geo.body(key)
        return True
    except (KeyError, StopIteration, ValueError):
        return False


def apply_template(template: dict, geo, symmetry: bool, base: ChtSetup | None = None,
                   use_cell_size: bool = False) -> ChtSetup:
    """Vorlage auf eine zerlegte Baugruppe anwenden. Öffnungen (Ein-/Austritt) und die Zuordnung
    Gas/Flüssigkeit zu den Strömungsräumen kommen aus ``base`` (Standard: :func:`default_setup`),
    alles andere aus der Vorlage. Durchsätze beim Halbmodell halbiert."""
    from cfd_studio.solver.cht_case import _goal

    base = base or default_setup(geo)
    if "general" in template:                  # Projektvorlage: Ein-/Auslässe und Ziele bleiben
        from dataclasses import fields

        from cfd_studio.core.project_setup import ProjectSetup, to_cht

        general = ProjectSetup.from_dict(template["general"])
        return to_cht(general, geo, base, {f.name for f in fields(general)})
    factor = 0.5 if symmetry and not template.get("per_model") else 1.0
    fluids = []
    for f in base.fluids:
        t = template.get(f.kind)
        if not t:
            fluids.append(f)
            continue
        changes = {k: v for k, v in t.items() if k in FLUID_KEYS}
        for k in EXTENSIVE_FLUID:
            if k in t:
                changes[k] = float(t[k]) * factor
        new = copy.deepcopy(f)
        if not new.has_flow_opening():          # druckgetrieben: die Vorlage kann keinen Durchfluss vorgeben
            changes = {k: v for k, v in changes.items() if k not in ("flow_kind", "flow_value")}
        new.set_main(**changes)
        fluids.append(new)
    solids = _assign_solids(template.get("solids") or [], geo, base)
    d = base.to_dict()
    d.update({"fluids": [asdict(f) for f in fluids], "solids": [asdict(s) for s in solids]})
    d.update({k: v for k, v in (template.get("settings") or {}).items()
              if k in SETTING_KEYS or k in OPTIONAL_SETTING_KEYS})
    if use_cell_size and template.get("cell_size"):
        d["cell_size"] = float(template["cell_size"])
    names = {f.name for f in fluids}
    d["goals"] = [g for g in (template.get("goals") or []) if g.get("fluid") in names]
    d["equation_goals"] = template.get("equation_goals") or []      # ⚠ im Baum, wenn ein Ziel der Formel fehlt
    setup = ChtSetup.from_dict(d)
    setup.goals = [_goal(g) if isinstance(g, dict) else g for g in d["goals"]]
    return setup


def _assign_solids(rules: list[dict], geo, base: ChtSetup) -> list[ChtSolidSetup]:
    """Bauteile nach Namensmuster den Festkörperbereichen der Vorlage zuordnen; ein Bereich ohne
    Muster nimmt alle übrigen. Bereiche ohne Bauteile entfallen."""
    if not rules:
        return base.solids
    bodies = [b for b in geo.bodies if b.point]
    taken, out = set(), []
    for r in rules:
        pat = r.get("pattern") or ""
        if not pat:
            continue
        keys = [b.key for b in bodies if b.key not in taken and re.search(pat, b.name, re.I)]
        taken.update(keys)
        out.append((r, keys))
    rest = next((r for r in rules if not r.get("pattern")), None)
    if rest is not None:
        out.append((rest, [b.key for b in bodies if b.key not in taken]))
    elif any(b.key not in taken for b in bodies):           # nicht erfasste Teile: wie bisher vorgeschlagen
        left = {b.key for b in bodies if b.key not in taken}
        for s in base.solids:
            keys = [k for k in s.bodies if k in left]
            if keys:
                out.append(({"name": s.name, "material": s.material}, keys))
    solids, used = [], set()
    for r, keys in out:
        if not keys:
            continue
        name = r["name"]
        while name in used:
            name += "_2"
        used.add(name)
        solids.append(ChtSolidSetup(name, r["material"], keys, r.get("conductivity"), r.get("density"), r.get("cp")))
    return solids


__all__ = ["BUILTIN", "STANDARD", "project_templates", "general_template", "template_setup", "templates_dir", "list_templates", "save_template", "delete_template",
           "template_from_setup", "apply_template"]
