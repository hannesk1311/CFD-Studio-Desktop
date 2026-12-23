"""Festigkeitsergebnis für ParaView speichern (VTK-MultiBlock ``.vtm`` mit einer ``.vtu`` je Bauteil).

Je Bauteil enthält die Datei die Knotenwerte Vergleichsspannung, Sicherheit gegen Fließen, Temperatur,
Verschiebungsbetrag und den Verschiebungsvektor (für den ParaView-Filter „Warp By Vector“). Ein Halbmodell
wird auf Wunsch an der Symmetrieebene gespiegelt, damit ParaView das ganze Bauteil zeigt."""

from __future__ import annotations

from pathlib import Path

import numpy as np

EXPORT_DIR = "paraview"
VTM_FILE = "festigkeit.vtm"
VECTOR = "Verschiebungsvektor [mm]"
BODY_ID = "Bauteil-Nr"

# Knotenreihenfolge des gespiegelten quadratischen Tetraeders (C3D10/VTK): zwei Ecken und die
# zugehörigen Kantenmitten tauschen, sonst hätte das gespiegelte Element ein negatives Volumen.
_MIRROR_ORDER = (0, 2, 1, 3, 6, 5, 4, 7, 9, 8)

_README = """Festigkeitsergebnis für ParaView
================================

Öffnen: In ParaView „File > Open“ und die Datei {vtm} wählen, dann „Apply“.
Jedes Bauteil ist ein eigener Block (Pipeline-Browser, Bauteilname).

Felder (Knotenwerte, Längen in mm):
- Vergleichsspannung [MPa]          von Mises
- Sicherheit gegen Fließen [-]      Dehngrenze bei der Temperatur dort / Spannung (oben auf {smax:g} begrenzt)
- Temperatur [°C]                   aus der CFD-Rechnung
- Verschiebung [mm]                 Betrag
- Verschiebungsvektor [mm]          für „Filters > Warp By Vector“ (Verformung überhöht darstellen)
- Bauteil-Nr                        Zellwert, 1 … {n}

Bauteile:
{bodies}
{mirror}"""


def _mirrored(grid, axis: int):
    """Gitter und Spiegelbild an der Ebene ``axis = 0`` als ein Gitter (Werte an der Ebene doppelt)."""
    import pyvista as pv

    conn = grid.cells.reshape(-1, 11)[:, 1:]
    pts = grid.points.copy()
    m = np.ones(3)
    m[axis] = -1.0
    n = len(pts)
    cells = np.vstack([conn, conn[:, _MIRROR_ORDER] + n])
    out = pv.UnstructuredGrid(np.hstack([np.full((len(cells), 1), 10), cells]).ravel(),
                              np.full(len(cells), pv.CellType.QUADRATIC_TETRA), np.vstack([pts, pts * m]))
    for key in grid.point_data.keys():
        a = np.asarray(grid.point_data[key])
        out.point_data[key] = np.concatenate([a, a * m if a.ndim == 2 and a.shape[1] == 3 else a])
    return out


def export_paraview(work: Path, mirror: bool = True) -> Path:
    """Ergebnis aus dem Arbeitsordner ``work`` nach ``<work>/paraview/festigkeit.vtm`` schreiben."""
    import pyvista as pv

    from cfd_studio.fem.images import SAFETY_MAX, FemView

    work = Path(work)
    view = FemView(work)
    out = work / EXPORT_DIR
    out.mkdir(exist_ok=True)
    blocks = pv.MultiBlock()
    lines, used = [], set()
    axis = "xyz".index(view.symmetry[0]) if (mirror and view.symmetry) else None
    for i, (body, grid) in enumerate(view.grids.items(), start=1):
        g = pv.UnstructuredGrid(grid.cells, grid.celltypes, grid.points)
        for key in grid.point_data.keys():
            if key not in ("vtkOriginalPointIds",):
                g.point_data[VECTOR if key == "U" else key] = np.asarray(grid.point_data[key])
        if axis is not None:
            g = _mirrored(g, axis)
        g.cell_data[BODY_ID] = np.full(g.n_cells, i, dtype=np.int32)
        name = view.name(body)
        label = name if name not in used else f"{name} ({body})"
        used.add(label)
        blocks.append(g, label)
        lines.append(f"{i:>3}  {label}")
    vtm = out / VTM_FILE
    blocks.save(str(vtm))
    note = (f"\nDas Halbmodell ist an der Ebene {view.symmetry[0]} = 0 gespiegelt; gezeigt wird das ganze Bauteil.\n"
            if axis is not None else "")
    (out / "LIESMICH.txt").write_text(_README.format(vtm=VTM_FILE, smax=SAFETY_MAX, n=len(lines),
                                                     bodies="\n".join(lines), mirror=note), encoding="utf-8", newline="\n")
    return vtm
