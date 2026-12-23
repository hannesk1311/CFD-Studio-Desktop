"""CFD-Ergebnis eines Laufs für ParaView speichern (eine VTK-MultiBlock-Datei ``.vtm``).

Statt jede Region einzeln über ihre ``case.foam`` zu öffnen (Temperatur in Kelvin, Festkörper nur unter
Zeit 0, Druck kinematisch), enthält die Datei je Fluid und Festkörper einen Block mit Feldern in den
Einheiten von CFD Studio und je Fluid die Wände mit Wandwärmestromdichte."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

EXPORT_DIR = "paraview"

# Feld in CFD Studio → Name in ParaView (mit Einheit); nicht aufgeführte Felder entfallen
NAMES = {
    "T": "Temperatur [°C]",
    "U_mag": "Geschwindigkeit [m/s]",
    "U": "Geschwindigkeitsvektor [m/s]",
    "p_pa": "Druck statisch, relativ [Pa]",
    "wallHeatFlux": "Wandwärmestromdichte [W/m²]",
    "k": "Turbulente kinetische Energie k [m²/s²]",
    "nut": "Turbulente Viskosität nu_t [m²/s]",
}

_README = """CFD-Ergebnis für ParaView – Lauf {run}
{line}

Öffnen: In ParaView „File > Open“, die Datei {vtm} wählen, dann „Apply“.
Jede Region ist ein eigener Block (Pipeline-Browser). Einzelne Blöcke zeigen oder ausblenden:
Filter „Extract Block“ oder im Pipeline-Browser unter „Multiblock Inspector“.

Blöcke:
{blocks}

Felder (Zell- und Punktwerte, Längen in m):
{fields}

Nützliche Filter:
- Slice                Schnittebene
- Stream Tracer        Stromlinien (Vektor: Geschwindigkeitsvektor; Saat z. B. „Point Cloud“ am Einlass)
- Glyph                Geschwindigkeitspfeile
- Contour              Isoflächen, z. B. Temperatur
- Plot Over Line       Verlauf entlang einer Linie (z. B. Temperatur über die Länge)
{symmetry}
Der Lauf selbst (OpenFOAM-Fälle je Region) liegt im Ordner darüber; dort kann man jede Region auch
über ihre Datei case.foam öffnen (dann Temperatur in Kelvin, Druck p kinematisch in m²/s²).
"""


VOLUME = ("T", "U_mag", "U", "p_pa", "k", "nut")          # im Fluid/Festkörper
WALL = ("T", "wallHeatFlux", "p_pa")                       # auf den Wänden (Geschwindigkeit dort 0)


def _copy(grid, keys=VOLUME):
    """Gitter mit lesbaren Feldnamen (Einheiten wie in CFD Studio), nur die Felder ``keys``."""
    out = grid.copy(deep=True)
    out.clear_data()
    for src, dst in ((grid.cell_data, out.cell_data), (grid.point_data, out.point_data)):
        for key in list(src.keys()):
            name = NAMES.get(key)
            if name is None or key not in keys:
                continue
            dst[name] = np.asarray(src[key])
    return out


def export_run(run_dir: Path, symmetry: tuple[str, int] | None = None) -> Path:
    """Lauf ``run_dir`` nach ``<run_dir>/paraview/<Lauf>.vtm`` schreiben (mit LIESMICH.txt); Pfad der .vtm."""
    import pyvista as pv

    from cfd_studio.postprocessing import visualization as vis

    run_dir = Path(run_dir)
    s = json.loads((run_dir / "cht_ergebnis.json").read_text(encoding="utf-8"))
    out = run_dir / EXPORT_DIR
    out.mkdir(exist_ok=True)
    blocks = pv.MultiBlock()
    lines: list[str] = []
    present: set[str] = set()
    materials = s.get("materials") or {}
    for name, f in (s.get("fluids") or {}).items():
        d = vis.load_case_result(run_dir / name, f.get("density"))
        g = _copy(d.internal)
        blocks.append(g, name)
        lines.append(f"- {name:<24} Fluid, {g.n_cells} Zellen")
        present.update(g.cell_data.keys())
        if d.wall is not None and d.wall.n_cells:
            w = _copy(d.wall, WALL)
            blocks.append(w, f"{name} – Wände")
            lines.append(f"- {name + ' – Wände':<24} Wandflächen des Fluids (+ = Wärme ins Fluid)")
            present.update(w.cell_data.keys())
    for name in s.get("solids") or {}:
        if not (run_dir / name / "0" / "T").exists():       # Festkörper ohne Temperaturfeld (nicht gerechnet)
            continue
        d = vis.load_case_result(run_dir / name, None)
        g = _copy(d.internal)
        label = f"{name} ({materials[name]})" if materials.get(name) else name
        blocks.append(g, label)
        lines.append(f"- {label:<24} Festkörper, {g.n_cells} Zellen")
        present.update(g.cell_data.keys())
    if not len(blocks):
        raise RuntimeError("Der Lauf enthält keine Ergebnisse.")
    vtm = out / f"{run_dir.name}.vtm"
    blocks.save(str(vtm))
    sym = ""
    if symmetry:
        sym = (f"\nHalbmodell: Symmetrieebene {symmetry[0]} = 0. Das ganze Bauteil zeigt der Filter „Reflect“ "
               f"(Plane: {symmetry[0].upper()} Min bzw. X/Y/Z = 0).\n")
    fields = [n for n in NAMES.values() if n in present]
    (out / "LIESMICH.txt").write_text(
        _README.format(run=run_dir.name, line="=" * (34 + len(run_dir.name)), vtm=vtm.name,
                       blocks="\n".join(lines), fields="\n".join(f"- {n}" for n in fields), symmetry=sym),
        encoding="utf-8", newline="\n")
    return vtm
