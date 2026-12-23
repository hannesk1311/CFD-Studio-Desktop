"""Übergabe CFD → FEM: Ordner mit Temperaturfeldern und ``uebergabe.json``.

Das FEM-Programm (Wärmespannungen) braucht mehr als nur Zahlen: welche Datei zu welchem Bauteil gehört,
in welcher Einheit die Koordinaten stehen, welcher Werkstoff gemeint ist und ob die CFD-Rechnung belastbar
war. Das steht im Manifest ``uebergabe.json`` (Format ``cfd-studio-uebergabe``, Version 1)::

    {"format": "cfd-studio-uebergabe", "version": 1, "erzeugt": "...",
     "einheiten": {"laenge": "mm", "temperatur": "C"},
     "geometrie": {"datei": "rr.step", "sha256": "...", "groesse_byte": 123},
     "lauf": {"name": "...", "solver": "...", "waermestrom_W": 377.0, "energiebilanz_prozent": 0.32,
              "fluide": {"abgas": {"status": "converged", ...}}, "hinweise": [...]},
     "bereiche": [{"name": "fest_innenrohr", "datei": "temperatur_fest_innenrohr.csv", "zellen": 6270,
                   "koerper": ["Innenrohr"], "t_min": ..., "t_max": ...}],
     "koerper": [{"name": "Innenrohr", "bereich": "fest_innenrohr", "datei": "...", "werkstoff": "aluminium",
                  "werkstoff_name": "Aluminium 6063", "zellen": 6270, "t_min": ..., "t_max": ...,
                  "bbox_mm": [x0, y0, z0, x1, y1, z1]}],
     "fluide": [{"name": "abgas", "t_ein_C": 300.0, "druck_aus_bar": 1.013, ...}],
     "warnungen": [...]}

Koordinaten sind Zellmittelpunkte im Koordinatensystem der STEP-Datei. Die ``bbox_mm`` je Körper erlaubt
dem Empfänger zu prüfen, ob Einheit und Lage zum eigenen Modell passen. Ungültige Temperaturwerte (NaN,
unendlich) brechen den Export ab; schwache Rechnungen (nicht konvergiert, Energiebilanz) stehen unter
``warnungen`` im Manifest.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

import numpy as np

FORMAT = "cfd-studio-uebergabe"
VERSION = 1
MANIFEST = "uebergabe.json"

BALANCE_LIMIT = 0.02          # Energiebilanz: Abweichung über 2 % gilt als schwach (wie in der Ergebnistabelle)
CONVERGED = ("converged", "goal_converged")
T_PLAUSIBLE = (-60.0, 2500.0)  # °C; außerhalb davon stimmt etwas mit der Rechnung nicht


class HandoverError(RuntimeError):
    """Export nicht möglich (keine Festkörperergebnisse, ungültige Werte)."""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _quality(summary: dict) -> tuple[dict, list[str], list[str]]:
    """Kennzahlen der Rechnung, Hinweise (prüfen) und Ausschlussgründe (nicht belastbar).

    Grundlage sind dieselben Prüfungen wie in der Ergebnistabelle („Ergebnisqualität“)."""
    from cfd_studio.postprocessing import cht_results

    notes, bad = [], []
    for name, level, text in cht_results.quality_checks(summary):
        if level == "warn":
            notes.append(f"{name}: {text}")
        elif level == "bad":
            bad.append(f"{name}: {text}")
    fluids = {}
    for name, f in (summary.get("fluids") or {}).items():
        flow = f.get("flow") or {}
        fluids[name] = {"status": flow.get("status") or f.get("status", ""),
                        "iterationen": flow.get("iterations") or f.get("iterations"),
                        "stabilisiert": bool(flow.get("stabilized")),
                        "t_ein_C": f.get("inlet_temperature"), "t_aus_C": f.get("outlet_temperature"),
                        "waermestrom_W": f.get("heat_flow")}
    balance = summary.get("balance_error")
    if balance is not None and abs(balance) > BALANCE_LIMIT:
        notes.append(f"Energiebilanz weicht um {abs(balance) * 100:.1f} % ab (Grenze {BALANCE_LIMIT * 100:.0f} %).")
    quality = {"waermestrom_W": summary.get("heat_flow"),
               "energiebilanz_prozent": None if balance is None else abs(balance) * 100.0,
               "fluide": fluids}
    return quality, notes, bad


def export_handover(run_dir: Path, summary: dict, out_dir: Path, geometry_dir: Path | None = None, geo=None,
                    step_file: Path | None = None, force: bool = False) -> dict:
    """Übergabeordner schreiben und das Manifest (dict) zurückgeben.

    Schreibt je Festkörperbereich ``temperatur_<Bereich>.csv`` (+ ``.vtu``) und ``uebergabe.json``.
    Eine als „nicht belastbar“ bewertete Rechnung (divergiert, Netzbereiche abgetrennt) wird nur mit
    ``force=True`` exportiert."""
    from cfd_studio.postprocessing import cht_results
    from cfd_studio.solver.cht_case import SOLID_MATERIALS, ChtSetup, material_label

    run_dir, out_dir = Path(run_dir), Path(out_dir)
    setup = ChtSetup.from_dict(summary["setup"])
    samples = cht_results.solid_temperature_samples(run_dir, summary, geometry_dir, geo)
    if not samples:
        raise HandoverError("Der Lauf hat keine Festkörpertemperaturen (Festkörper nicht vernetzt oder nicht "
                            "gerechnet). Erst Netz erzeugen und rechnen.")
    warnings: list[str] = []
    quality, notes, bad = _quality(summary)
    if bad and not force:
        raise HandoverError("Die CFD-Rechnung ist nicht belastbar, deshalb keine Übergabe an das FEM-Programm: "
                            + "; ".join(bad))
    for smp in samples:
        t = smp["t"]
        if not np.isfinite(t).all():
            raise HandoverError(f"Bereich „{smp['solid'].name}“ enthält ungültige Temperaturen (NaN oder unendlich); "
                                "die CFD-Rechnung ist wahrscheinlich divergiert. Nichts exportiert.")
        if t.min() < T_PLAUSIBLE[0] or t.max() > T_PLAUSIBLE[1]:
            warnings.append(f"Bereich „{smp['solid'].name}“: Temperaturen {t.min():.0f} bis {t.max():.0f} °C "
                            "sind unplausibel.")
    have = {smp["solid"].name for smp in samples}
    for s in setup.solids:
        if s.name not in have:
            warnings.append(f"Bereich „{s.name}“ hat keine Ergebnisse und fehlt im Export.")

    files = cht_results.export_temperature_field(run_dir, summary, out_dir, geometry_dir, geo, samples=samples)
    by_name = {p.name: p for p in files}

    areas, bodies = [], []
    for smp in samples:
        s = smp["solid"]
        csv_name = f"temperatur_{s.name}.csv"
        t, ids, pts = smp["t"], smp["ids"], smp["centres"] * 1000.0
        areas.append({"name": s.name, "datei": csv_name, "zellen": int(len(t)), "koerper": list(smp["bodies"]),
                      "t_min": float(t.min()), "t_max": float(t.max())})
        for k, name in enumerate(smp["bodies"]):
            m = ids == k
            if not m.any():
                warnings.append(f"Bauteil „{name}“ hat keine Zellen im Bereich „{s.name}“.")
                continue
            lo, hi = pts[m].min(axis=0), pts[m].max(axis=0)
            bodies.append({"name": name, "bereich": s.name, "datei": csv_name, "werkstoff": s.material,
                           "werkstoff_name": material_label(s.material),
                           "werkstoff_bekannt": s.material in SOLID_MATERIALS,
                           "zellen": int(m.sum()), "t_min": float(t[m].min()), "t_max": float(t[m].max()),
                           "t_mittel": float(t[m].mean()),
                           "bbox_mm": [round(float(x), 3) for x in (*lo, *hi)]})

    warnings = [f"NICHT BELASTBAR: {b}" for b in bad] + notes + warnings
    quality.update(name=run_dir.name, solver=summary.get("solver", "eigener Löser"), hinweise=list(notes))
    geometry = None
    if step_file is not None and Path(step_file).exists():
        geometry = {"datei": Path(step_file).name, "sha256": _sha256(Path(step_file)),
                    "groesse_byte": Path(step_file).stat().st_size}
    fluids = [{"name": f.name, "art": f.kind, "t_ein_C": f.t_inlet,
               "druck_aus_bar": None if f.p_outlet is None else f.p_outlet / 1e5,
               "einlass": f.inlet, "auslass": f.outlet} for f in setup.fluids]

    manifest = {"format": FORMAT, "version": VERSION, "erzeugt": datetime.now().isoformat(timespec="seconds"),
                "einheiten": {"laenge": "mm", "temperatur": "C"}, "geometrie": geometry, "lauf": quality,
                "bereiche": areas, "koerper": bodies, "fluide": fluids, "warnungen": warnings,
                "dateien": sorted(by_name)}
    (out_dir / MANIFEST).write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n")
    return manifest
