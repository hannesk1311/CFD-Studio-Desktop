"""Grobe Netzvorschau in einem Schnitt, bevor vernetzt wird: Grundzellen und ihre Verfeinerung an Flächen.

Nachgebildet wird nur, was die Zellgröße bestimmt: das Hintergrundgitter und das Vierteln jeder Zelle, die eine
Fläche schneidet (Stufe für Stufe). Anschmiegen, Grenzschichtzellen und lokale Netze fehlen."""

from __future__ import annotations

import numpy as np

MAX_CELLS = 120_000          # in der Schnittebene; mehr lässt sich nicht mehr erkennen


def cut_segments(surface_file, axis: int, value: float) -> np.ndarray:
    """Umrisse der Flächen im Schnitt ``x[axis] = value`` als Strecken (n, 2, 2) in den beiden anderen Achsen."""
    import pyvista as pv

    mesh = pv.read(str(surface_file))
    if isinstance(mesh, pv.MultiBlock):
        mesh = mesh.combine().extract_surface(algorithm="dataset_surface")
    normal, origin = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    normal[axis], origin[axis] = 1.0, value
    cut = mesh.triangulate().slice(normal=normal, origin=origin)
    if not cut.n_cells:
        return np.zeros((0, 2, 2))
    lines = cut.lines.reshape(-1, 3)[:, 1:]
    keep = [a for a in range(3) if a != axis]
    return np.asarray(cut.points, float)[lines][:, :, keep]


def _crossing(segments: np.ndarray, x0: float, y0: float, x1: float, y1: float) -> np.ndarray:
    """Maske der Strecken, die das Rechteck berühren (Hüllrechteck und Seite der Geraden)."""
    a, b = segments[:, 0], segments[:, 1]
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    box = (hi[:, 0] >= x0) & (lo[:, 0] <= x1) & (hi[:, 1] >= y0) & (lo[:, 1] <= y1)
    d = b - a
    side = np.stack([d[:, 0] * (y - a[:, 1]) - d[:, 1] * (x - a[:, 0]) for x in (x0, x1) for y in (y0, y1)])
    return box & (side.min(axis=0) <= 0) & (side.max(axis=0) >= 0)


def preview_cells(origin, sizes, count, segments: np.ndarray, level: int) -> np.ndarray:
    """Zellen der Schnittebene als (n, 4): x, y, Breite, Höhe. ``origin``/``sizes``/``count``: die beiden
    Achsen der Ebene; ``level``: wie oft an Flächen geviertelt wird."""
    nx, ny = int(count[0]), int(count[1])
    if nx * ny > MAX_CELLS:
        raise ValueError(f"Das Grundnetz hat in diesem Schnitt {nx * ny:,} Zellen – zu viele für die Vorschau. "
                         "Grundzelle vergrößern.".replace(",", "."))
    out: list[tuple[float, float, float, float]] = []

    def refine(x, y, w, h, segs, left):
        hit = segs[_crossing(segs, x, y, x + w, y + h)] if len(segs) else segs
        if not left or not len(hit):
            out.append((x, y, w, h))
            return
        if len(out) > MAX_CELLS:
            raise ValueError("Mit dieser Verfeinerung entstehen zu viele Zellen für die Vorschau.")
        for i in (0, 1):
            for j in (0, 1):
                refine(x + i * w / 2, y + j * h / 2, w / 2, h / 2, hit, left - 1)

    w, h = float(sizes[0]), float(sizes[1])
    for j in range(ny):
        y = float(origin[1]) + j * h
        row = segments
        if len(row):
            ys = row[:, :, 1]
            row = row[(ys.max(axis=1) >= y) & (ys.min(axis=1) <= y + h)]
        for i in range(nx):
            refine(float(origin[0]) + i * w, y, w, h, row, int(level))
    return np.array(out)
