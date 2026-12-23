"""Varianten vergleichen: Läufe aus verschiedenen Projekten (z. B. zwei Geometrien) nebeneinander.

Je Variante werden die Kenngrößen eines Laufs gelesen (Wärmestrom, Austrittstemperaturen,
Druckverluste, höchste Festkörpertemperatur, Netzgröße, Rechenzeit). Die erste Variante ist die
Basis; für jede weitere stehen die Abweichungen da – Temperaturen in K, alles andere in %.
Ob eine Abweichung eine Verbesserung ist, hängt von der Größe ab (mehr Wärmestrom, weniger
Druckverlust, kältere Bauteile = besser).

Halbmodelle: Werden Halb- und Vollmodelle gemischt, gelten Wärmestrom und Zellzahl für das
ganze Bauteil (Halbmodell × 2), damit die Varianten vergleichbar sind.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

BETTER_HIGHER = ("Wärmestrom",)
BETTER_LOWER = ("Δp", "Festkörper T max", "Rechenzeit")
EXTENSIVE = ("Wärmestrom", "Zellen")


@dataclass
class Variant:
    label: str                     # Anzeigename (Projekt / Lauf)
    summary: dict
    half: bool = False             # Halbmodell
    project: str = ""
    run: str = ""
    extra: dict = field(default_factory=dict)


def _ok(v) -> bool:
    return isinstance(v, (int, float)) and math.isfinite(v)


def quantities(summary: dict) -> dict[str, float]:
    """Vergleichsgrößen eines Laufs (wie Referenzwerte, dazu Netz und Rechenzeit)."""
    from cfd_studio.postprocessing.cht_results import key_quantities

    q = dict(key_quantities(summary))
    cells = (summary.get("mesh") or {}).get("cells") if isinstance(summary.get("mesh"), dict) else None
    if isinstance(cells, dict) and cells:
        q["Zellen"] = float(sum(cells.values()))
    if _ok(summary.get("wall_time_s")):
        q["Rechenzeit [min]"] = float(summary["wall_time_s"]) / 60.0
    return q


def _is_temperature(name: str) -> bool:
    return "[°C]" in name


def verdict(name: str, delta: float) -> str:
    """„besser“/„schlechter“/"" für eine Abweichung gegenüber der Basis."""
    if not _ok(delta) or abs(delta) < 1e-12:
        return ""
    if name.startswith(BETTER_HIGHER):
        return "besser" if delta > 0 else "schlechter"
    if any(k in name for k in BETTER_LOWER):
        return "besser" if delta < 0 else "schlechter"
    return ""


def compare(variants: list[Variant]) -> list[dict]:
    """Je Größe: Werte aller Varianten, Abweichung zur ersten (abs. bzw. %), Bewertung."""
    if not variants:
        return []
    mixed = len({v.half for v in variants}) > 1
    vals = []
    for v in variants:
        q = quantities(v.summary)
        if mixed and v.half:
            q = {k: (x * 2.0 if k.startswith(EXTENSIVE) else x) for k, x in q.items()}
        vals.append(q)
    names = list(vals[0])
    for q in vals[1:]:
        names += [n for n in q if n not in names]
    rows = []
    for n in names:
        values = [q.get(n) for q in vals]
        base = values[0]
        deltas, kinds = [], []
        for x in values[1:]:
            if not (_ok(base) and _ok(x)):
                deltas.append(None)
                kinds.append("")
                continue
            if _is_temperature(n):
                d = x - base                                   # K
            else:
                d = (x - base) / abs(base) * 100.0 if base else None
            deltas.append(d)
            kinds.append(verdict(n, x - base))
        rows.append({"name": n, "values": values, "deltas": deltas, "verdicts": kinds,
                     "unit": "K" if _is_temperature(n) else "%"})
    return rows


def table(variants: list[Variant], rows: list[dict]) -> tuple[list[str], list[list[str]]]:
    header = ["Größe"] + [v.label for v in variants]

    def fmt(x):
        if not _ok(x):
            return "–"
        return f"{x:,.0f}".replace(",", ".") if abs(x) >= 10_000 else f"{x:.4g}"
    out = []
    for r in rows:
        cells = [r["name"], fmt(r["values"][0])]
        for x, d, k in zip(r["values"][1:], r["deltas"], r["verdicts"]):
            text = fmt(x)
            if _ok(d):
                text += f"  ({d:+.1f} {r['unit']}{', ' + k if k else ''})"
            cells.append(text)
        out.append(cells)
    return header, out


def plot(variants: list[Variant], rows: list[dict], fig) -> None:
    """Balken: Abweichung jeder Variante zur Basis je Größe (grün = besser, rot = schlechter)."""
    fig.clear()
    use = [r for r in rows if any(_ok(d) for d in r["deltas"]) and not r["name"].startswith(("Zellen", "Rechenzeit"))]
    if len(variants) < 2 or not use:
        return
    ax = fig.add_subplot(111)
    n_var = len(variants) - 1
    width = 0.8 / n_var
    colors = {"besser": "#2e7d32", "schlechter": "#c62828", "": "#607d8b"}
    for j in range(n_var):
        ys = [r["deltas"][j] if _ok(r["deltas"][j]) else 0.0 for r in use]
        cs = [colors[r["verdicts"][j]] for r in use]
        xs = [i + (j - (n_var - 1) / 2) * width for i in range(len(use))]
        ax.bar(xs, ys, width * 0.9, color=cs, edgecolor="black" if n_var > 1 else None,
               linewidth=0.3, label=variants[j + 1].label)
        for x, y, r in zip(xs, ys, use):
            ax.annotate(f"{y:+.1f} {r['unit']}", (x, y), ha="center", va="bottom" if y >= 0 else "top", fontsize=7)
    ax.axhline(0.0, color="black", linewidth=0.8)
    ax.set_xticks(range(len(use)))
    ax.set_xticklabels([r["name"].replace(" [", "\n[") for r in use], fontsize=7)
    ax.set_ylabel("Abweichung zur Basis (K bzw. %)", fontsize=8)
    ax.set_title(f"Basis: {variants[0].label}", fontsize=9)
    ax.grid(True, axis="y", alpha=0.3)
    if n_var > 1:
        ax.legend(fontsize=7)
    fig.tight_layout()


def load_variant(project_file: Path, run: str | None = None) -> Variant:
    """Lauf ``run`` (Standard: letzter abgeschlossener) eines Baugruppen-Projekts laden."""
    from cfd_studio.core import cht_project as cp
    from cfd_studio.core.cht_workflow import mesh_info, read_cht
    from cfd_studio.geometry.cht_geometry import ChtGeometry

    p = cp.load(Path(project_file))
    names = [run] if run else list(reversed(p.runs))
    for name in names:
        s = read_cht(p.runs_dir() / name)
        if s is None or (p.runs_dir() / name / "stoerfall.txt").exists():
            continue
        try:
            half = bool(ChtGeometry.load(p.geometry_dir()).symmetry)
        except (OSError, ValueError, KeyError, TypeError):
            half = False
        if "mesh" not in s:
            info = mesh_info(p.mesh_dir()) or {}
            s = {**s, "mesh": {"cells": info.get("cells") or {}}}
        return Variant(f"{p.name} / {name}", s, half, str(p.path), name)
    raise ValueError(f"{Path(project_file).name}: kein abgeschlossener Lauf")


def completed_runs(project_file: Path) -> list[str]:
    from cfd_studio.core import cht_project as cp
    from cfd_studio.core.cht_workflow import read_cht

    p = cp.load(Path(project_file))
    return [r for r in reversed(p.runs) if read_cht(p.runs_dir() / r) is not None
            and not (p.runs_dir() / r / "stoerfall.txt").exists()]


__all__ = ["Variant", "quantities", "compare", "table", "plot", "load_variant", "completed_runs", "verdict"]
