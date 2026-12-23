"""Werte an einer Stelle und Extremwerte im geladenen Ergebnis (ohne Qt)."""

from __future__ import annotations

import numpy as np
import pyvista as pv

from cfd_studio.postprocessing.features import display_conversion
from cfd_studio.postprocessing.visualization import FIELDS

NEAR = 0.01          # so weit (Anteil der Modellgröße) darf eine angeklickte Stelle neben dem Netz liegen


def _tolerance(datasets: list) -> float:
    b = np.array([d.internal.bounds for d in datasets], dtype=float).reshape(-1, 3, 2)
    return NEAR * float(np.linalg.norm(b[:, :, 1].max(axis=0) - b[:, :, 0].min(axis=0)))


def _source(data, key: str):
    """Netz mit den Werten von ``key``: die Wand für reine Wandgrößen, sonst das Innere. ``None``: fehlt hier."""
    if FIELDS[key].wall_only:
        mesh = data.wall
        return mesh if mesh is not None and (key in mesh.cell_data or key in mesh.point_data) else None
    return data.internal if getattr(data, "ensure", lambda _k: key in data.internal.point_data)(key) else None


def value_at(datasets: list, point, key: str) -> float | None:
    """Wert der Größe ``key`` am Punkt; ``None`` außerhalb der gerechneten Bereiche."""
    pt = np.asarray(point, dtype=float)
    sources = [s for d in datasets if (s := _source(d, key)) is not None]
    if not sources:
        return None
    wall = FIELDS[key].wall_only
    if not wall:
        for mesh in sources:
            out = pv.PolyData(pt.reshape(1, 3)).sample(mesh)
            if bool(np.asarray(out["vtkValidPointMask"])[0]):
                return float(np.asarray(out[key])[0])
    best = None                                  # gerundete Klickstelle knapp neben dem Netz
    for mesh in sources:
        if wall:
            cell, at = mesh.find_closest_cell(pt, return_closest_point=True)
            values = mesh.cell_data[key] if key in mesh.cell_data else mesh.point_data_to_cell_data().cell_data[key]
            found = (float(np.linalg.norm(np.asarray(at) - pt)), float(values[int(cell)]))
        else:
            n = int(mesh.find_closest_point(pt))
            found = (float(np.linalg.norm(np.asarray(mesh.points[n]) - pt)), float(mesh.point_data[key][n]))
        if best is None or found[0] < best[0]:
            best = found
    return best[1] if best[0] <= _tolerance(datasets) else None


def extremes(datasets: list, key: str):
    """((Minimum, Ort), (Maximum, Ort)) über alle Bereiche, Zellwerte wie in der Farbskala; ``None``: fehlt."""
    lo = hi = None
    for data in datasets:
        mesh = _source(data, key)
        if mesh is None:
            continue
        cells = key in mesh.cell_data
        values = np.asarray(mesh.cell_data[key] if cells else mesh.point_data[key], dtype=float)
        ok = np.isfinite(values)
        if not ok.any():
            continue
        low = int(np.flatnonzero(ok)[np.argmin(values[ok])])
        high = int(np.flatnonzero(ok)[np.argmax(values[ok])])

        def place(i: int):
            if cells:
                return np.asarray(mesh.extract_cells([i]).center, dtype=float)
            return np.asarray(mesh.points[i], dtype=float)

        if lo is None or values[low] < lo[0]:
            lo = (float(values[low]), place(low))
        if hi is None or values[high] > hi[0]:
            hi = (float(values[high]), place(high))
    return None if lo is None else (lo, hi)


def value_text(key: str, value: float) -> str:
    """„Temperatur 45 °C“ in der eingestellten Einheit."""
    info, conv = FIELDS[key], display_conversion(key)
    unit = info.unit
    if conv is not None:
        value, unit = value * conv[0] + conv[1], conv[2]
    return f"{info.label.replace(' |U|', '')} {value:.4g} {unit}"
