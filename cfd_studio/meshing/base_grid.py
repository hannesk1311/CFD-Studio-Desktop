"""Basisnetz (blockMesh-Hintergrundgitter) für die Anzeige „Basisnetz anzeigen“."""

from __future__ import annotations

import math

import numpy as np

MAX_LINES = 120          # je Richtung höchstens so viele Linien, sonst wird jede n-te gezeichnet


def single_grid(geometry, settings) -> tuple[np.ndarray, np.ndarray, tuple]:
    """Basisnetz eines Fluids: Ursprung, Zellgröße je Richtung, Zellenzahl – wie ``write_mesh_files``."""
    cell = settings.base_cell_size(geometry.diameter)
    lo, hi = geometry.bounds(margin=1.5 * cell)
    count = tuple(max(1, math.ceil((hi[i] - lo[i]) / cell)) for i in range(3))
    return np.asarray(lo, float), np.full(3, cell), count


def grid_lines(origin, sizes, count):
    """Gitterlinien auf den drei mittleren Gitterebenen und die Kanten des Rechengebiets."""
    import pyvista as pv

    axes = []                                             # je Richtung: gezeichnete Koordinaten, Ende dabei
    for a in range(3):
        step = max(1, math.ceil(count[a] / MAX_LINES))
        index = sorted(set(range(0, count[a] + 1, step)) | {count[a]})
        axes.append(origin[a] + np.asarray(index) * sizes[a])
    ends = [(x[0], x[-1]) for x in axes]
    middle = [origin[a] + (count[a] // 2) * sizes[a] for a in range(3)]
    segments = []

    def add(axis: int, at: dict) -> None:
        for value in ends[axis]:
            point = [at.get(k, 0.0) for k in range(3)]
            point[axis] = value
            segments.append(point)

    for normal in range(3):
        u, v = [a for a in range(3) if a != normal]
        for along, other in ((u, v), (v, u)):
            for position in axes[other]:
                add(along, {normal: middle[normal], other: position})
    for axis in range(3):                                 # zwölf Kanten
        u, v = [a for a in range(3) if a != axis]
        for pu in ends[u]:
            for pv_ in ends[v]:
                add(axis, {u: pu, v: pv_})
    points = np.asarray(segments, float)
    lines = np.column_stack([np.full(len(points) // 2, 2), np.arange(len(points)).reshape(-1, 2)]).ravel()
    return pv.PolyData(points, lines=lines)


__all__ = ["MAX_LINES", "grid_lines", "single_grid"]
