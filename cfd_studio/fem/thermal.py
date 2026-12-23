"""Temperaturen der Festkörper aus einem CFD-Lauf auf die FEM-Knoten übertragen.

Zwei Ablagen werden erkannt:

* OpenFOAM (chtMultiRegionSimpleFoam): ``<lauf>/<zeit>/<bereich>/T`` in Kelvin, Netz unter
  ``<lauf>/constant/<bereich>/polyMesh``.
* eigener Löser: ``<lauf>/<bereich>/0/T`` in °C, Netz unter ``<lauf>/<bereich>/constant/polyMesh``.

Übertragung: inverse Abstandsgewichtung der nächsten Zellmittelpunkte (KD-Baum), getrennt je
Festkörperbereich, damit ein Knoten nie die Temperatur eines anderen Werkstoffs bekommt.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from cfd_studio.solver import foam_io


@dataclass
class SolidField:
    region: str
    centres: np.ndarray      # (n, 3) in mm
    temperature: np.ndarray  # (n,) in °C
    source: str              # "openfoam" | "eigener Löser"


def _latest_time(run: Path, region: str) -> Path | None:
    best = None
    for d in run.iterdir():
        try:
            t = float(d.name)
        except ValueError:
            continue
        if t > 0 and (d / region / "T").is_file() and (best is None or t > best[0]):
            best = (t, d / region / "T")
    return best[1] if best else None


def read_solid_field(run: Path, region: str) -> SolidField:
    run = Path(run)
    t_file = _latest_time(run, region)
    if t_file is not None and (run / "constant" / region / "polyMesh").is_dir():
        mesh = foam_io._read_polymesh(run / "constant" / region / "polyMesh")
        kelvin, source = True, "OpenFOAM"
    elif (run / region / "0" / "T").is_file() and (run / region / "constant" / "polyMesh").is_dir():
        t_file = run / region / "0" / "T"
        mesh = foam_io._read_polymesh(run / region / "constant" / "polyMesh")
        kelvin, source = False, "eigener Löser"
    else:
        raise FileNotFoundError(f"Keine Temperaturen für „{region}“ im Lauf {run.name} gefunden.")
    centres, _ = foam_io.cell_geometry(mesh)
    t = np.asarray(foam_io.read_field(t_file).internal, dtype=float)
    if np.ndim(t) == 0:
        t = np.full(len(centres), float(t))
    if kelvin:
        t = t - 273.15
    return SolidField(region, centres * 1000.0, t, source)


def solid_regions(run: Path) -> list[str]:
    """Festkörperbereiche eines Laufs (Ordner ``fest_*``)."""
    run = Path(run)
    names = {p.name for p in (run / "constant").glob("fest_*")} | {p.name for p in run.glob("fest_*") if p.is_dir()}
    return sorted(names)


def map_to_nodes(field: SolidField, points: np.ndarray, k: int = 4) -> tuple[np.ndarray, np.ndarray]:
    """Temperatur an ``points`` (mm). Rückgabe: Temperaturen und Abstand zum nächsten Zellmittelpunkt."""
    from scipy.spatial import cKDTree

    tree = cKDTree(field.centres)
    k = min(k, len(field.centres))
    dist, idx = tree.query(points, k=k)
    if k == 1:
        dist, idx = dist[:, None], idx[:, None]
    w = 1.0 / np.maximum(dist, 1e-6) ** 2
    t = (field.temperature[idx] * w).sum(axis=1) / w.sum(axis=1)
    return t, dist[:, 0]


def mirror_for_full_model(field: SolidField, symmetry: tuple[str, int]) -> SolidField:
    """CFD-Halbmodell → Temperaturen für ein ganzes FEM-Modell (Spiegelung an der Symmetrieebene)."""
    axis = "xyz".index(symmetry[0])
    mirrored = field.centres.copy()
    mirrored[:, axis] *= -1.0
    return SolidField(field.region, np.vstack([field.centres, mirrored]),
                      np.concatenate([field.temperature, field.temperature]), field.source)
