"""Parameterstudie für Baugruppen (wie „Parameterstudie“ in SolidWorks Flow).

Eine Größe eines Fluids wird über mehrere Werte variiert; jeder Wert ist ein
eigener Lauf. Strömungen werden wiederverwendet, wo sich nur Wärmeübertragung
ändert (z. B. Verschmutzung). Ergebnis: Kennlinien von Wärmestrom,
Austrittstemperaturen und Druckverlusten über dem Parameter.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from cfd_studio.solver.cht_case import ChtSetup

STUDY_FILE = "parameterstudie.json"

# Parameter: Schlüssel → (Bezeichnung, Einheit der Eingabe, Faktor Eingabe → Setup)
PARAMETERS = {
    "flow_value": ("Massen-/Volumenstrom", None, 1 / 3600.0),      # kg/h bzw. m³/h → kg/s bzw. m³/s
    "t_inlet": ("Eintrittstemperatur", "°C", 1.0),
    "fouling": ("Verschmutzungswiderstand", "m²·K/W", 1.0),
    "air_ratio": ("Luftzahl λ", "", 1.0),
}


@dataclass
class ChtStudy:
    fluid: str                         # Fluidname
    parameter: str                     # Schlüssel in PARAMETERS
    values: list[float]                # in Eingabeeinheiten
    runs: list[str] = field(default_factory=list)
    name: str = ""
    # Pumpen-/Gebläsekennlinie des variierten Fluids: [(Strom in Studieneinheit, Δp in Pa)]
    pump: list = field(default_factory=list)

    def label(self, setup: ChtSetup | None = None) -> str:
        text, unit, _ = PARAMETERS[self.parameter]
        if self.parameter == "flow_value" and setup is not None:
            f = next((x for x in setup.fluids if x.name == self.fluid), None)
            if f is not None:
                text, unit = ("Massenstrom", "kg/h") if f.flow_kind == "mass_flow" else ("Volumenstrom", "m³/h")
        return f"{text} {self.fluid}" + (f" [{unit}]" if unit else "")

    def setup_for(self, base: ChtSetup, value: float) -> ChtSetup:
        s = ChtSetup.from_dict(base.to_dict())
        f = next(x for x in s.fluids if x.name == self.fluid)
        f.set_main(**{self.parameter: value * PARAMETERS[self.parameter][2]})
        return s

    def save(self, path: Path) -> None:
        Path(path).write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8",
                              newline="\n")

    @classmethod
    def load(cls, path: Path) -> "ChtStudy":
        return cls(**json.loads(Path(path).read_text(encoding="utf-8")))


def run_study(study: ChtStudy, base: ChtSetup, geo, geo_dir: Path, mesh_dir: Path, project, runner,
              on_line=None, n_processes: int = 1, reuse_dir: Path | None = None) -> dict:
    """Alle Werte nacheinander rechnen; liefert {Wert: Zusammenfassung}. Jeder Wert ist ein
    normaler Lauf des Projekts; die Studie selbst steht im Ordner ``laeufe/studie-…``."""
    from cfd_studio.core.cht_workflow import openfoam_start_values, run_cht, run_cht_openfoam

    say = on_line or (lambda s: None)
    study.name = study.name or time.strftime("studie-%Y%m%d-%H%M%S")
    folder = project.runs_dir() / study.name
    folder.mkdir(parents=True, exist_ok=True)
    out, reuse = {}, reuse_dir
    for i, v in enumerate(study.values, 1):
        say(f"CFD Studio: Parameterstudie {i}/{len(study.values)} – {study.label(base)} = {v:g}\n")
        run_dir = project.new_run_dir()
        time.sleep(1.05)                       # eindeutige Laufnamen (Sekundenstempel)
        # Startwerte: vorheriger Studienpunkt (bzw. der übergebene Lauf), wenn eingeschaltet
        setup = study.setup_for(base, v)
        init = reuse if getattr(base, "map_previous", False) and reuse is not None else None
        if setup.solver == "openfoam":
            start = openfoam_start_values(geo, geo_dir, setup, mesh_dir, run_dir, runner, on_line, n_processes, init)
            s = run_cht_openfoam(geo, setup, mesh_dir, run_dir, runner, on_line, n_processes=n_processes,
                                 init_from=start)
        else:
            s = run_cht(geo, geo_dir, setup, mesh_dir, run_dir, runner, on_line, n_processes=n_processes,
                        reuse_dir=reuse, map_from=init)
        reuse = run_dir
        study.runs.append(run_dir.name)
        study.save(folder / STUDY_FILE)
        out[v] = s
    return out


def study_table(study: ChtStudy, summaries: list[dict], base: ChtSetup | None = None) -> tuple[list[str], list[list]]:
    """Kopf und Zeilen (Zahlen) für Tabelle und CSV: Parameter, Q, T_aus und Δp je Fluid."""
    names = sorted({n for s in summaries for n in s.get("fluids", {})})
    header = [study.label(base), "Wärmestrom [W]"]
    for n in names:
        header += [f"{n}: T aus [°C]", f"{n}: Δp [Pa]"]
    rows = []
    for v, s in zip(study.values, summaries):
        row = [v, s.get("heat_flow")]
        for n in names:
            f = s.get("fluids", {}).get(n, {})
            row += [f.get("outlet_temperature"), f.get("pressure_drop_total")]
        rows.append(row)
    return header, rows


def parse_pump_text(text: str, head_m: bool, density: float) -> list[tuple[float, float]]:
    """Datenblatt-Zeilen „Strom Förderhöhe“ (Förderhöhe in m, ``head_m``) bzw. „Strom Δp“ (Pa) →
    [(Strom, Δp Pa)]; Dezimalkomma erlaubt, # leitet Kommentare ein."""
    import re

    out = []
    for line in text.splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        parts = [x for x in re.split(r"[\s;]+", line) if x]
        if len(parts) != 2:
            raise ValueError(f"Zeile „{line}“: zwei Zahlen erwartet (Strom und Förderhöhe bzw. Druck)")
        q, h = (float(x.replace(",", ".")) for x in parts)
        out.append((q, h * density * 9.81 if head_m else h))
    if len(out) < 2:
        raise ValueError("Mindestens zwei Punkte der Kennlinie angeben")
    return sorted(out)


def operating_point(study: ChtStudy, summaries: list[dict], base: ChtSetup | None = None) -> dict | None:
    """Betriebspunkt: Schnitt der Pumpen-/Gebläsekennlinie mit der Anlagenkennlinie Δp = a·x^b
    (Ausgleich durch die Studienpunkte, x = Strom in Studieneinheit). Wärmestrom und
    Austrittstemperaturen werden zwischen den Studienpunkten linear interpoliert.
    None ohne Kennlinie, bei anderem Parameter oder ohne Schnittpunkt im Bereich der Kennlinie."""
    import math

    import numpy as np

    if study.parameter != "flow_value" or len(study.pump) < 2:
        return None
    header, rows = study_table(study, summaries, base)
    try:
        j = header.index(f"{study.fluid}: Δp [Pa]")
    except ValueError:
        return None
    pts = [(r[0], r[j]) for r in rows if isinstance(r[j], (int, float)) and math.isfinite(r[j]) and r[j] > 0 and r[0] > 0]
    if len(pts) < 2:
        return None
    x, dp = np.log([p[0] for p in pts]), np.log([p[1] for p in pts])
    b, ln_a = np.polyfit(x, dp, 1)
    a = math.exp(ln_a)
    pq = np.array(sorted(study.pump), dtype=float)
    q = np.linspace(pq[0, 0], pq[-1, 0], 4001)
    diff = np.interp(q, pq[:, 0], pq[:, 1]) - a * np.maximum(q, 1e-12) ** b
    idx = np.nonzero(np.diff(np.sign(diff)))[0]
    if not len(idx):
        return None
    i = idx[0]
    xo = float(q[i] - diff[i] * (q[i + 1] - q[i]) / (diff[i + 1] - diff[i]))
    xs = [r[0] for r in rows]
    order = np.argsort(xs)

    def at(col):
        ys = [rows[k][col] for k in order]
        ok = [(xs[k], y) for k, y in zip(order, ys) if isinstance(y, (int, float)) and math.isfinite(y)]
        if len(ok) < 2:
            return None
        return float(np.interp(xo, [o[0] for o in ok], [o[1] for o in ok]))
    out = {"flow": xo, "pressure_drop": a * xo ** b, "coefficient": a, "exponent": float(b),
           "heat_flow": at(1), "extrapolated": not (min(xs) <= xo <= max(xs)), "outlet": {}}
    for k in range(2, len(header), 2):
        out["outlet"][header[k].split(":")[0]] = at(k)
    return out


def plot_study(study: ChtStudy, summaries: list[dict], fig, base: ChtSetup | None = None) -> None:
    """Kennlinien: Wärmestrom, Austrittstemperaturen, Druckverluste über dem Parameter."""
    import math

    header, rows = study_table(study, summaries, base)
    fig.clear()
    x = [r[0] for r in rows]
    ax1 = fig.add_subplot(1, 3, 1)
    ax1.plot(x, [r[1] for r in rows], "o-", color="#d84315")
    ax1.set_title("Wärmestrom [W]", fontsize=9)
    ax2 = fig.add_subplot(1, 3, 2)
    ax3 = fig.add_subplot(1, 3, 3)
    for j in range(2, len(header), 2):
        name = header[j].split(":")[0]
        ax2.plot(x, [r[j] for r in rows], "o-", label=name)
        dps = [r[j + 1] for r in rows]
        if any(isinstance(d, (int, float)) and math.isfinite(d) for d in dps):
            ax3.plot(x, dps, "o-", label=name)
    op = operating_point(study, summaries, base)
    if study.pump and study.parameter == "flow_value":
        import numpy as np

        pq = np.array(sorted(study.pump), dtype=float)
        ax3.plot(pq[:, 0], pq[:, 1], "s--", color="#555555", label="Pumpe/Gebläse")
        if op is not None:
            xs = np.linspace(min(min(x), pq[0, 0]), max(max(x), pq[-1, 0]), 100)
            ax3.plot(xs, op["coefficient"] * np.maximum(xs, 1e-12) ** op["exponent"], ":", color="#888888",
                     label="Anlage (Ausgleich)")
            ax3.plot([op["flow"]], [op["pressure_drop"]], "*", color="#d81b60", markersize=14, label="Betriebspunkt")
            if op["heat_flow"] is not None:
                ax1.axvline(op["flow"], color="#d81b60", ls=":")
                ax1.plot([op["flow"]], [op["heat_flow"]], "*", color="#d81b60", markersize=12)
    ax2.set_title("Austrittstemperatur [°C]", fontsize=9)
    ax3.set_title("Druckverlust [Pa]", fontsize=9)
    for ax in (ax1, ax2, ax3):
        ax.set_xlabel(header[0], fontsize=8)
        ax.grid(True, alpha=0.3)
        ax.tick_params(labelsize=8)
    ax2.legend(fontsize=7)
    ax3.legend(fontsize=7)
    fig.tight_layout()


__all__ = ["ChtStudy", "PARAMETERS", "STUDY_FILE", "operating_point", "parse_pump_text", "run_study", "study_table",
           "plot_study"]
