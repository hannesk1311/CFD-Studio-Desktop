"""Netzstudie für Baugruppen (Fluide und Festkörper): drei systematisch verfeinerte Netze.

Wie die Netzstudie für ein einzelnes Fluid, aber für die gekoppelte Rechnung:

* drei Grundzellgrößen, je Richtung um r ≈ 1,3 feiner (Celik et al. 2008: r ≥ 1,3);
* jedes Netz wird vollständig erzeugt (eigener Netzordner in der Studie, das Projektnetz
  bleibt unverändert) und gerechnet; ab dem zweiten Netz starten die Strömungen aus dem
  Ergebnis des vorigen Netzes (``mapFields``) – das spart Iterationen;
* ausgewertet werden Wärmestrom, Austrittstemperaturen und Druckverluste je Fluid sowie die
  höchste Festkörpertemperatur: GCI des feinsten Netzes und Richardson-Extrapolation, bei
  oszillierender Konvergenz die halbe Spannweite als Unsicherheit.

Die repräsentative Zellgröße ist h = (V/N)^(1/3) mit der Zellzahl N aller Bereiche; der
Verfeinerungsfaktor r = h_grob/h_fein folgt aus den tatsächlichen Zellzahlen.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from cfd_studio.solver.cht_case import ChtSetup

STUDY_FILE = "netzstudie.json"
FACTORS = (1.0, 1.3, 1.69)          # Grundzelle / Faktor
TOL_GCI = 0.05                      # GCI < 5 %: netzunabhängig (wie Einzelfluid-Studie)
TOL_OSC = 0.025                     # oszillierend: halbe Spannweite < 2,5 %


@dataclass
class ChtMeshStudy:
    cell_sizes: list[float]                     # m, grob → fein
    runs: list[str] = field(default_factory=list)
    cells: list[int] = field(default_factory=list)      # Zellen aller Bereiche je Netz
    name: str = ""
    map_previous: bool = True

    def save(self, path: Path) -> None:
        Path(path).write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8",
                              newline="\n")

    @classmethod
    def load(cls, path: Path) -> "ChtMeshStudy":
        return cls(**json.loads(Path(path).read_text(encoding="utf-8")))


def default_cell_sizes(cell: float) -> list[float]:
    """Grundzellen grob → fein ausgehend von der aktuellen (grobstes Netz = aktuelles Netz)."""
    return [cell / f for f in FACTORS]


def run_mesh_study(study: ChtMeshStudy, base: ChtSetup, geo, geo_dir: Path, project, runner,
                   on_line=None, n_processes: int = 1) -> list[dict]:
    """Alle Netze nacheinander vernetzen und rechnen. Jeder Lauf ist ein normaler Lauf des
    Projekts; Netze und Studie liegen in ``laeufe/netzstudie-…``."""
    from cfd_studio.core.cht_workflow import openfoam_start_values, run_cht, run_cht_openfoam, run_mesh

    say = on_line or (lambda s: None)
    study.name = study.name or time.strftime("netzstudie-%Y%m%d-%H%M%S")
    folder = project.runs_dir() / study.name
    folder.mkdir(parents=True, exist_ok=True)
    out, prev = [], None
    for i, cell in enumerate(study.cell_sizes, 1):
        setup = ChtSetup.from_dict({**base.to_dict(), "cell_size": float(cell)})
        mdir = folder / f"netz{i}"
        say(f"CFD Studio: Netzstudie {i}/{len(study.cell_sizes)} – Grundzelle {cell * 1000:.3g} mm: Netz …\n")
        cells = run_mesh(geo, geo_dir, setup, mdir, runner, on_line)
        run_dir = project.new_run_dir()
        time.sleep(1.05)                       # eindeutige Laufnamen (Sekundenstempel)
        say(f"CFD Studio: Netzstudie {i}/{len(study.cell_sizes)} – {sum(cells.values()):,} Zellen: Rechnung …\n"
            .replace(",", "."))
        init = prev if study.map_previous else None
        if setup.solver == "openfoam":
            start = openfoam_start_values(geo, geo_dir, setup, mdir, run_dir, runner, on_line, n_processes, init)
            s = run_cht_openfoam(geo, setup, mdir, run_dir, runner, on_line, n_processes=n_processes, init_from=start)
        else:
            s = run_cht(geo, geo_dir, setup, mdir, run_dir, runner, on_line, n_processes=n_processes, map_from=init)
        prev = run_dir
        study.runs.append(run_dir.name)
        study.cells.append(int(sum(cells.values())))
        study.save(folder / STUDY_FILE)
        out.append(s)
    return out


def _quantities(summary: dict) -> dict[str, float]:
    """Ausgewertete Größen eines Laufs: Name → Wert (wie bei den Referenzwerten)."""
    from cfd_studio.postprocessing.cht_results import key_quantities

    return key_quantities(summary)


def evaluate(study: ChtMeshStudy, summaries: list[dict]) -> list[dict]:
    """Je Größe: Werte grob/mittel/fein, GCI fein, extrapolierter Wert, Unsicherheit, Bewertung.

    Temperaturen werden für den GCI als Differenz zur Eintrittstemperatur des Fluids bewertet
    (sonst wäre die relative Änderung durch das Temperaturniveau künstlich klein)."""
    from cfd_studio.postprocessing.calculations import grid_convergence_index

    if len(summaries) < 3 or len(study.cells) < 3:
        return []
    n1, n2, n3 = study.cells[-1], study.cells[-2], study.cells[-3]      # fein, mittel, grob
    r21, r32 = (n1 / n2) ** (1 / 3), (n2 / n3) ** (1 / 3)
    vals = [_quantities(s) for s in summaries[-3:]]                     # grob, mittel, fein
    rows = []
    for name in vals[-1]:
        if not all(name in v for v in vals):
            continue
        coarse, medium, fine = (v[name] for v in vals)
        offset = 0.0
        if "T aus" in name:
            fluid = name.split(":")[0]
            t_in = (summaries[-1].get("fluids", {}).get(fluid) or {}).get("inlet_temperature")
            offset = float(t_in) if isinstance(t_in, (int, float)) else 0.0
        row = {"name": name, "coarse": coarse, "medium": medium, "fine": fine, "gci": None,
               "extrapolated": None, "order": None, "monotonic": None, "uncertainty": None, "ok": None}
        a, b, c = fine - offset, medium - offset, coarse - offset
        try:
            g = grid_convergence_index(a, b, c, r21, r32)
            row.update(order=g.observed_order, monotonic=g.monotonic and not g.divergent)
            if row["monotonic"]:
                row.update(gci=g.gci_fine, extrapolated=g.extrapolated + offset, uncertainty=g.gci_fine)
            else:      # oszillierend oder divergent: halbe Spannweite bezogen auf das feine Netz
                span = 0.5 * (max(a, b, c) - min(a, b, c))
                row["uncertainty"] = span / abs(a) if a else None
        except ValueError:                                           # identische Werte: netzunabhängig
            row.update(uncertainty=0.0, monotonic=True, gci=0.0, extrapolated=fine)
        if row["uncertainty"] is not None:
            row["ok"] = row["uncertainty"] < (TOL_GCI if row["monotonic"] else TOL_OSC)
        rows.append(row)
    return rows


def table_rows(rows: list[dict]) -> tuple[list[str], list[list[str]]]:
    header = ["Größe", "grob", "mittel", "fein", "extrapoliert", "Unsicherheit", "Bewertung"]

    def f(v):
        return "–" if v is None else f"{v:.4g}"
    out = []
    for r in rows:
        unc = "–" if r["uncertainty"] is None else f"{r['uncertainty'] * 100:.2f} %"
        kind = "GCI" if r["monotonic"] else "Spannweite"
        verdict = ("–" if r["ok"] is None else
                   ("netzunabhängig" if r["ok"] else "netzabhängig – feiner vernetzen") + f" ({kind})")
        out.append([r["name"], f(r["coarse"]), f(r["medium"]), f(r["fine"]), f(r["extrapolated"]), unc, verdict])
    return header, out


def plot(study: ChtMeshStudy, rows: list[dict], fig) -> None:
    """Werte über der relativen Zellgröße h/h_fein (rechts grob), extrapolierter Wert bei h = 0."""
    fig.clear()
    if not rows or len(study.cells) < 3:
        return
    n = study.cells[-3:]
    h = [(n[-1] / x) ** (1 / 3) for x in n]                 # grob, mittel, fein → h/h_fein
    k = len(rows)
    cols = min(k, 3)
    lines = math.ceil(k / cols)
    for i, r in enumerate(rows):
        ax = fig.add_subplot(lines, cols, i + 1)
        ax.plot(h, [r["coarse"], r["medium"], r["fine"]], "o-", color="#1565c0")
        if r["extrapolated"] is not None:
            ax.plot([0.0], [r["extrapolated"]], "*", color="#d81b60", markersize=10)
            ax.plot([0.0, h[-1]], [r["extrapolated"], r["fine"]], ":", color="#d81b60")
        ax.set_title(r["name"], fontsize=8)
        ax.set_xlim(left=-0.05)
        ax.tick_params(labelsize=7)
        ax.grid(True, alpha=0.3)
        if i >= k - cols:
            ax.set_xlabel("h / h_fein", fontsize=7)
    fig.tight_layout()


__all__ = ["ChtMeshStudy", "STUDY_FILE", "default_cell_sizes", "run_mesh_study", "evaluate", "table_rows", "plot"]
