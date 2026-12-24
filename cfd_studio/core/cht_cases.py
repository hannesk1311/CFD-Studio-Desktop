"""Fallstudie: verschiedene Randbedingungen und Parameter für mehrere Simulationen.

Anders als die einfache Parameterstudie (eine Größe eines Fluids) darf hier jeder Fall mehrere
Größen gleichzeitig ändern – Durchsatz, Eintrittstemperatur, Austrittsdruck, Verschmutzung, Werkstoffe,
Kontaktwiderstände, Turbulenz-/Strahlungsmodell. Die Fälle entstehen

* als **Kreuzprodukt** (jede Kombination der Werte, z. B. 3 Massenströme × 2 Temperaturen = 6 Fälle),
* als **Liste** (Wertetabelle: Fall 1 = Werte der ersten Zeile …) oder
* durch einen **Optimierer** (:func:`optimize`), der eine Größe sucht, die ein Ziel (z. B. maximaler
  Wärmestrom) unter Nebenbedingungen (z. B. Δp ≤ Grenze) am besten erfüllt.

Ein Parameter ist ein Schlüssel der Form

* ``fluid:<Name>:<Feld>`` – Feld: ``flow_value`` (kg/s bzw. m³/s), ``t_inlet`` (°C), ``p_outlet`` (Pa),
  ``fouling`` (m²·K/W), ``air_ratio`` (λ)
* ``solid:<Name>:material`` – Werkstoffschlüssel (Text)
* ``contact:<Körper A>|<Körper B>:resistance`` – Kontaktwiderstand (m²·K/W)
* ``global:<Feld>`` – ``turbulence_model``, ``radiation``, ``wall_emissivity``, ``gas_absorption``, ``solver``

Werte stehen in den Einheiten des Setups (SI, Temperatur °C); die Oberfläche rechnet bei Bedarf um.
Nur Größen, die das Netz nicht ändern, sind erlaubt: jeder Fall rechnet auf demselben Netz.
"""

from __future__ import annotations

import itertools
import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from cfd_studio.solver.cht_case import (RADIATION_MODELS, SOLID_MATERIALS, TURBULENCE_MODELS, ChtContact,
                                        ChtSetup)

CASES_FILE = "fallstudie.json"
RUN_PREFIX = "fall-"

FLUID_FIELDS = {
    "flow_value": "Massen-/Volumenstrom",
    "t_inlet": "Eintrittstemperatur [°C]",
    "p_outlet": "Austrittsdruck [Pa]",
    "fouling": "Verschmutzungswiderstand [m²·K/W]",
    "air_ratio": "Luftzahl λ",
}
GLOBAL_CHOICES = {
    "turbulence_model": list(TURBULENCE_MODELS),
    "radiation": list(RADIATION_MODELS),
    "solver": ["openfoam"],                     # der eigene Löser ist derzeit nicht wählbar
}
GLOBAL_NUMBERS = {"wall_emissivity": (0.0, 1.0), "gas_absorption": (0.0, 100.0)}
TEXT_KEYS = {"material"} | set(GLOBAL_CHOICES)


class CaseError(ValueError):
    """Ungültiger Parameter oder Wert (Text ist für den Nutzer gedacht)."""


def parameter_catalog(setup: ChtSetup) -> list[dict]:
    """Alle wählbaren Parameter des Setups: [{key, label, kind ('zahl'|'wahl'), choices, current}]."""
    out = []
    for f in setup.fluids:
        for fld, label in FLUID_FIELDS.items():
            if fld == "air_ratio" and not getattr(f, "fuel", None):
                continue
            cur = getattr(f, fld, None)
            if fld == "flow_value":
                label = f"Massenstrom [kg/s]" if f.flow_kind == "mass_flow" else "Volumenstrom [m³/s]"
            out.append({"key": f"fluid:{f.name}:{fld}", "label": f"{f.name}: {label}", "kind": "zahl",
                        "current": cur})
    mats = sorted(SOLID_MATERIALS)
    for s in setup.solids:
        out.append({"key": f"solid:{s.name}:material", "label": f"{s.name}: Werkstoff", "kind": "wahl",
                    "choices": mats, "current": s.material})
    for c in setup.contacts:
        out.append({"key": f"contact:{c.body_a}|{c.body_b}:resistance",
                    "label": f"Kontakt {c.body_a}/{c.body_b}: Widerstand [m²·K/W]", "kind": "zahl",
                    "current": c.resistance})
    for k, ch in GLOBAL_CHOICES.items():
        out.append({"key": f"global:{k}", "label": {"turbulence_model": "Turbulenzmodell", "radiation": "Strahlung",
                                                    "solver": "Löser"}[k], "kind": "wahl", "choices": ch,
                    "current": getattr(setup, k)})
    for k in GLOBAL_NUMBERS:
        out.append({"key": f"global:{k}", "label": {"wall_emissivity": "Emissionsgrad Wand",
                                                    "gas_absorption": "Absorption Gas [1/m]"}[k],
                    "kind": "zahl", "current": getattr(setup, k)})
    return out


def _parse_key(key: str) -> tuple[str, str, str]:
    parts = key.split(":")
    if parts[0] == "global" and len(parts) == 2:
        return "global", "", parts[1]
    if parts[0] in ("fluid", "solid", "contact") and len(parts) == 3:
        return parts[0], parts[1], parts[2]
    raise CaseError(f"Parameter „{key}“ unbekannt – erwartet fluid:<Name>:<Feld>, solid:<Name>:material, "
                    "contact:<A>|<B>:resistance oder global:<Feld>")


def apply_overrides(base: ChtSetup, overrides: dict) -> ChtSetup:
    """Kopie des Setups mit den geänderten Werten (``{Schlüssel: Wert}``); prüft Namen und Werte."""
    s = ChtSetup.from_dict(base.to_dict())
    for key, value in overrides.items():
        kind, name, fld = _parse_key(key)
        if kind == "fluid":
            f = next((x for x in s.fluids if x.name == name), None)
            if f is None:
                raise CaseError(f"{key}: Fluid „{name}“ gibt es nicht (vorhanden: "
                                f"{', '.join(x.name for x in s.fluids)})")
            if fld not in FLUID_FIELDS:
                raise CaseError(f"{key}: Feld „{fld}“ nicht erlaubt (möglich: {', '.join(FLUID_FIELDS)})")
            number = _number(key, value)
            try:
                f.set_main(**{fld: number})
            except ValueError as exc:           # druckgetrieben: Durchfluss ist Ergebnis, keine Vorgabe
                raise CaseError(f"{key}: {exc}") from exc
        elif kind == "solid":
            so = next((x for x in s.solids if x.name == name), None)
            if so is None:
                raise CaseError(f"{key}: Festkörper „{name}“ gibt es nicht (vorhanden: "
                                f"{', '.join(x.name for x in s.solids)})")
            if fld != "material":
                raise CaseError(f"{key}: nur „material“ ist für Festkörper änderbar")
            if str(value) not in SOLID_MATERIALS:
                raise CaseError(f"{key}: Werkstoff „{value}“ unbekannt (möglich: {', '.join(sorted(SOLID_MATERIALS))})")
            so.material = str(value)
        elif kind == "contact":
            a, _, b = name.partition("|")
            if fld != "resistance" or not b:
                raise CaseError(f"{key}: erwartet contact:<A>|<B>:resistance")
            r = _number(key, value)
            if r < 0:
                raise CaseError(f"{key}: Widerstand darf nicht negativ sein")
            c = next((x for x in s.contacts if {x.body_a, x.body_b} == {a, b}), None)
            if c is None:
                s.contacts.append(ChtContact(a, b, r))
            else:
                c.layers, c.resistance = [], r
        else:
            if fld in GLOBAL_CHOICES:
                if value not in GLOBAL_CHOICES[fld]:
                    raise CaseError(f"{key}: „{value}“ unbekannt (möglich: {', '.join(GLOBAL_CHOICES[fld])})")
                setattr(s, fld, value)
            elif fld in GLOBAL_NUMBERS:
                lo, hi = GLOBAL_NUMBERS[fld]
                v = _number(key, value)
                if not lo <= v <= hi:
                    raise CaseError(f"{key}: muss zwischen {lo:g} und {hi:g} liegen")
                setattr(s, fld, v)
            else:
                raise CaseError(f"{key}: „{fld}“ nicht änderbar (möglich: "
                                f"{', '.join(list(GLOBAL_CHOICES) + list(GLOBAL_NUMBERS))})")
    return s


def _number(key: str, value) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise CaseError(f"{key}: „{value}“ ist keine Zahl") from None
    if not math.isfinite(v):
        raise CaseError(f"{key}: Wert muss endlich sein")
    return v


def grid_cases(variables: dict[str, list]) -> list[dict]:
    """Kreuzprodukt: ``{Schlüssel: [Werte]}`` → Liste von Fällen ``{Schlüssel: Wert}``."""
    if not variables:
        raise CaseError("Mindestens einen Parameter mit Werten angeben")
    keys = list(variables)
    for k in keys:
        if not variables[k]:
            raise CaseError(f"{k}: keine Werte angegeben")
    return [dict(zip(keys, combo)) for combo in itertools.product(*(variables[k] for k in keys))]


def list_cases(table: dict[str, list]) -> list[dict]:
    """Wertetabelle: ``{Schlüssel: [Wert je Fall]}`` (alle Spalten gleich lang) → Fälle."""
    keys = list(table)
    if not keys:
        raise CaseError("Mindestens einen Parameter angeben")
    n = {len(v) for v in table.values()}
    if len(n) != 1 or 0 in n:
        raise CaseError("Alle Parameter brauchen gleich viele Werte (einen je Fall)")
    return [{k: table[k][i] for k in keys} for i in range(n.pop())]


@dataclass
class Objective:
    """Ziel und Nebenbedingungen für Rangfolge und Optimierer. Größen wie in ``key_quantities``
    (z. B. „Wärmestrom [W]“, „abgas: Δp [Pa]“, „Festkörper T max [°C]“)."""
    kpi: str = "Wärmestrom [W]"
    sense: str = "max"                       # "max" | "min"
    constraints: list = field(default_factory=list)      # [[Größe, "<=" | ">=", Grenze], …]

    def violation(self, q: dict) -> float:
        """Summe der relativen Verletzungen der Nebenbedingungen (0 = alle erfüllt)."""
        v = 0.0
        for name, op, limit in self.constraints:
            x = q.get(name)
            if x is None or not math.isfinite(x):
                v += 1.0
                continue
            scale = max(abs(limit), 1e-9)
            v += max(0.0, (x - limit) / scale if op == "<=" else (limit - x) / scale)
        return v

    def score(self, q: dict) -> float:
        """Kleiner = besser (für Minimierung); Verletzungen werden stark bestraft."""
        x = q.get(self.kpi)
        if x is None or not math.isfinite(x):
            return math.inf
        base = -x if self.sense == "max" else x
        return base + 1e6 * self.violation(q) * (abs(base) + 1.0)


@dataclass
class CaseStudy:
    cases: list[dict]                                   # [{Schlüssel: Wert}]
    runs: list[str] = field(default_factory=list)       # Laufnamen je Fall (gleiche Reihenfolge)
    name: str = ""
    objective: dict | None = None
    note: str = ""

    def save(self, path: Path) -> None:
        Path(path).write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False, default=str),
                              encoding="utf-8", newline="\n")

    @classmethod
    def load(cls, path: Path) -> "CaseStudy":
        return cls(**json.loads(Path(path).read_text(encoding="utf-8")))

    def keys(self) -> list[str]:
        out: list[str] = []
        for c in self.cases:
            out += [k for k in c if k not in out]
        return out


def validate_cases(base: ChtSetup, cases: list[dict]) -> None:
    """Alle Fälle vorab prüfen – ein Tippfehler soll nicht erst nach der dritten Rechnung auffallen."""
    if not cases:
        raise CaseError("Keine Fälle")
    for i, c in enumerate(cases, 1):
        try:
            apply_overrides(base, c)
        except CaseError as exc:
            raise CaseError(f"Fall {i}: {exc}") from None


def case_label(case: dict) -> str:
    def short(k):
        kind, name, fld = _parse_key(k)
        return f"{name}.{fld}" if name else fld
    return ", ".join(f"{short(k)}={v:g}" if isinstance(v, (int, float)) else f"{short(k)}={v}"
                     for k, v in case.items())


def run_case(base: ChtSetup, case: dict, geo, geo_dir: Path, mesh_dir: Path, project, runner, on_line=None,
             n_processes: int = 1, reuse_dir: Path | None = None) -> tuple[Path, dict]:
    """Einen Fall als normalen Lauf des Projekts rechnen. Liefert (Laufordner, Zusammenfassung)."""
    from cfd_studio.core.cht_workflow import openfoam_start_values, run_cht, run_cht_openfoam

    setup = apply_overrides(base, case)
    run_dir = project.new_run_dir()
    time.sleep(1.05)                                # eindeutige Laufnamen (Sekundenstempel)
    if setup.solver == "openfoam":
        start = openfoam_start_values(geo, geo_dir, setup, mesh_dir, run_dir, runner, on_line, n_processes, None)
        summary = run_cht_openfoam(geo, setup, mesh_dir, run_dir, runner, on_line, n_processes=n_processes,
                                   init_from=start)
    else:
        summary = run_cht(geo, geo_dir, setup, mesh_dir, run_dir, runner, on_line, n_processes=n_processes,
                          reuse_dir=reuse_dir)
    return run_dir, summary


def run_cases(study: CaseStudy, base: ChtSetup, geo, geo_dir: Path, mesh_dir: Path, project, runner,
              on_line=None, n_processes: int = 1, reuse_dir: Path | None = None) -> dict[int, dict]:
    """Alle Fälle nacheinander rechnen; ``{Index: Zusammenfassung}``. Fortschritt steht nach jedem Fall in
    der Studiendatei (Abbruch verliert nichts)."""
    say = on_line or (lambda s: None)
    validate_cases(base, study.cases)
    study.name = study.name or time.strftime(RUN_PREFIX + "%Y%m%d-%H%M%S")
    folder = project.runs_dir() / study.name
    folder.mkdir(parents=True, exist_ok=True)
    study.runs = []
    out, reuse = {}, reuse_dir
    for i, case in enumerate(study.cases):
        say(f"CFD Studio: Fallstudie {i + 1}/{len(study.cases)} – {case_label(case)}\n")
        run_dir, summary = run_case(base, case, geo, geo_dir, mesh_dir, project, runner, on_line, n_processes,
                                    reuse)
        reuse = run_dir
        study.runs.append(run_dir.name)
        study.save(folder / CASES_FILE)
        out[i] = summary
    return out


def case_table(study: CaseStudy, summaries: list[dict]) -> tuple[list[str], list[list]]:
    """Kopf und Zeilen: Fall, die geänderten Parameter, dann alle Kenngrößen (``key_quantities``)."""
    from cfd_studio.postprocessing.cht_results import key_quantities

    keys = study.keys()
    quants = [key_quantities(s) for s in summaries]
    names: list[str] = []
    for q in quants:
        names += [n for n in q if n not in names]
    header = ["Fall"] + [_short(k) for k in keys] + names
    rows = []
    for i, (case, q) in enumerate(zip(study.cases, quants), 1):
        rows.append([i] + [case.get(k) for k in keys] + [q.get(n) for n in names])
    return header, rows


def _short(key: str) -> str:
    kind, name, fld = _parse_key(key)
    return f"{name}: {fld}" if name else fld


def rank(study: CaseStudy, summaries: list[dict], objective: Objective) -> list[tuple[int, float, float]]:
    """Rangfolge der Fälle: ``[(Fallnummer ab 1, Zielwert, Verletzung)]``, beste zuerst. Fälle, die eine
    Nebenbedingung verletzen, stehen hinter allen zulässigen."""
    from cfd_studio.postprocessing.cht_results import key_quantities

    rows = []
    for i, s in enumerate(summaries, 1):
        q = key_quantities(s)
        rows.append((i, q.get(objective.kpi, math.nan), objective.violation(q), objective.score(q)))
    rows.sort(key=lambda r: r[3])
    return [(i, v, viol) for i, v, viol, _ in rows]


_PHI = (math.sqrt(5) - 1) / 2


def optimize(key: str, lo: float, hi: float, objective: Objective, evaluate, n_eval: int = 8,
             integer: bool = False) -> list[tuple[float, dict]]:
    """Goldener Schnitt über eine Größe (``key`` nur zur Beschriftung): sucht im Bereich [lo, hi] den Wert mit
    dem besten Ziel (:meth:`Objective.score`). ``evaluate(x)`` liefert die Kenngrößen eines Falls
    (``key_quantities``). Annahme: das Ziel hat im Bereich ein Optimum (unimodal) – bei mehreren Optima findet
    das Verfahren eines davon. Liefert alle ausgewerteten Punkte ``[(x, Kenngrößen)]`` in Rechenreihenfolge."""
    if not lo < hi:
        raise CaseError("Untere Grenze muss kleiner als die obere sein")
    n_eval = max(3, int(n_eval))
    pts: list[tuple[float, dict]] = []

    def f(x):
        x = round(x) if integer else x
        pts.append((x, evaluate(x)))
        return objective.score(pts[-1][1])

    a, b = lo, hi
    c, d = b - _PHI * (b - a), a + _PHI * (b - a)
    fc, fd = f(c), f(d)
    while len(pts) < n_eval:
        if fc <= fd:
            b, d, fd = d, c, fc
            c = b - _PHI * (b - a)
            fc = f(c)
        else:
            a, c, fc = c, d, fd
            d = a + _PHI * (b - a)
            fd = f(d)
    return pts


def run_optimization(key: str, lo: float, hi: float, objective: Objective, base: ChtSetup, geo, geo_dir: Path,
                     mesh_dir: Path, project, runner, on_line=None, n_processes: int = 1, n_eval: int = 8,
                     fixed: dict | None = None, reuse_dir: Path | None = None) -> tuple[CaseStudy, list[dict], dict]:
    """Optimierung einer Größe; jeder Auswertepunkt ist ein Lauf. ``fixed``: weitere feste Änderungen für alle
    Punkte. Liefert (Studie mit allen Fällen, Zusammenfassungen, bester Fall ``{Schlüssel: Wert}``)."""
    from cfd_studio.postprocessing.cht_results import key_quantities

    say = on_line or (lambda s: None)
    fixed = dict(fixed or {})
    validate_cases(base, [{**fixed, key: lo}, {**fixed, key: hi}])
    study = CaseStudy([], name=time.strftime(RUN_PREFIX + "%Y%m%d-%H%M%S"),
                      objective=asdict(objective), note=f"Optimierung von {key} in [{lo:g}, {hi:g}]")
    folder = project.runs_dir() / study.name
    folder.mkdir(parents=True, exist_ok=True)
    sums: list[dict] = []
    state = {"reuse": reuse_dir}

    def evaluate(x):
        case = {**fixed, key: x}
        say(f"CFD Studio: Optimierung {len(sums) + 1}/{n_eval} – {case_label(case)}\n")
        run_dir, summary = run_case(base, case, geo, geo_dir, mesh_dir, project, runner, on_line, n_processes,
                                    state["reuse"])
        state["reuse"] = run_dir
        study.cases.append(case)
        study.runs.append(run_dir.name)
        sums.append(summary)
        study.save(folder / CASES_FILE)
        return key_quantities(summary)

    optimize(key, lo, hi, objective, evaluate, n_eval)
    best = min(range(len(sums)), key=lambda i: objective.score(key_quantities(sums[i])))
    return study, sums, study.cases[best]


def plot_cases(study: CaseStudy, summaries: list[dict], fig, objective: Objective | None = None) -> None:
    """Wärmestrom und Druckverluste je Fall (bei einem Parameter über dessen Wert, sonst je Fallnummer);
    der beste Fall nach ``objective`` ist markiert."""
    header, rows = case_table(study, summaries)
    fig.clear()
    keys = study.keys()
    one = len(keys) == 1 and all(isinstance(r[1], (int, float)) for r in rows)
    x = [r[1] for r in rows] if one else [r[0] for r in rows]
    xlabel = header[1] if one else "Fall"
    cols = [("Wärmestrom [W]", "#d84315")] + [(h, None) for h in header[1 + len(keys):] if "Δp" in h]
    cols += [(h, None) for h in header[1 + len(keys):] if "T max" in h]
    best = None
    if objective is not None:
        order = rank(study, summaries, objective)
        best = order[0][0] if order else None
    for j, (name, color) in enumerate(cols, 1):
        if name not in header:
            continue
        ax = fig.add_subplot(1, max(len(cols), 1), j)
        y = [r[header.index(name)] for r in rows]
        if one:
            order = sorted(range(len(x)), key=lambda k: x[k])          # Optimierung: Reihenfolge der Rechnung ≠ x
            ax.plot([x[k] for k in order], [y[k] for k in order], "o-", color=color, markersize=4, linewidth=1.2)
        else:
            ax.bar(x, [v if isinstance(v, (int, float)) else 0 for v in y], color=color or "#1565c0")
        if best is not None and isinstance(y[best - 1], (int, float)):
            ax.plot([x[best - 1]], [y[best - 1]], "*", color="#d81b60", markersize=10, label="bester Fall")
            ax.legend(fontsize=7)
        ax.set_title(name, fontsize=9)
        ax.set_xlabel(xlabel, fontsize=8)
        ax.grid(True, alpha=0.3)
        ax.tick_params(labelsize=8)
    fig.tight_layout()


# ------------------------------------------------------------------ Studien untereinander vergleichen

def compare_table(entries: list[tuple[str, CaseStudy, list[dict]]]) -> tuple[list[str], list[list]]:
    """Alle Fälle mehrerer Studien in einer Tabelle: Studie, Fall, geänderte Parameter (Text), dann die
    Kenngrößen (Vereinigung aller Studien; fehlende Werte bleiben leer)."""
    from cfd_studio.postprocessing.cht_results import key_quantities

    names: list[str] = []
    prepared = []
    for label, study, sums in entries:
        quants = [key_quantities(s) for s in sums]
        for q in quants:
            names += [n for n in q if n not in names]
        prepared.append((label, study, quants))
    header = ["Studie", "Fall", "Parameter"] + names
    rows = []
    for label, study, quants in prepared:
        for i, (case, q) in enumerate(zip(study.cases, quants), 1):
            rows.append([label, i, case_label(case)] + [q.get(n) for n in names])
    return header, rows


def plot_compare(entries: list[tuple[str, CaseStudy, list[dict]]], fig) -> None:
    """Je Studie eine Linie: Wärmestrom und Druckverluste über dem Parameter (haben alle Studien denselben
    einzigen Parameter), sonst über der Fallnummer."""
    header, rows = compare_table(entries)
    fig.clear()
    keysets = {tuple(study.keys()) for _, study, _ in entries}
    shared = len(keysets) == 1 and len(next(iter(keysets))) == 1
    key = next(iter(keysets))[0] if shared else None
    cols = [h for h in header[3:] if h.startswith("Wärmestrom") or "Δp" in h]
    for j, name in enumerate(cols, 1):
        ax = fig.add_subplot(1, max(len(cols), 1), j)
        for label, study, sums in entries:
            _h, r = case_table(study, sums)
            if name not in _h:
                continue
            y = [row[_h.index(name)] for row in r]
            x = [c.get(key) for c in study.cases] if shared else [row[0] for row in r]
            pts = sorted((a, b) for a, b in zip(x, y) if isinstance(a, (int, float)) and isinstance(b, (int, float)))
            if pts:
                ax.plot([a for a, _ in pts], [b for _, b in pts], "o-" if shared else "o", markersize=4, linewidth=1.2,
                        label=label)
        ax.set_title(name, fontsize=9)
        ax.set_xlabel(_short(key) if shared else "Fall", fontsize=8)
        ax.grid(True, alpha=0.3)
        ax.tick_params(labelsize=8)
        if not shared:
            from matplotlib.ticker import MaxNLocator

            ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    handles, labels = (fig.axes[0].get_legend_handles_labels() if fig.axes else ([], []))
    if handles:
        fig.legend(handles, labels, loc="lower center", ncol=min(len(labels), 4), fontsize=7, frameon=False)
    fig.tight_layout(rect=(0, 0.1 if handles else 0, 1, 1))
