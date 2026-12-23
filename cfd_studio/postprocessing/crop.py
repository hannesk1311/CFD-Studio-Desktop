"""Bereichsausschnitt wie in SolidWorks Flow: Eine Darstellung zeigt nur, was in einem Quader liegt (ohne Qt).

``crop`` = [xmin, xmax, ymin, ymax, zmin, zmax] in m, wie die ``bounds`` eines Netzes. ``None`` an einer Stelle:
diese Seite ist nicht beschnitten. ``crop`` = None: nichts beschnitten."""

from __future__ import annotations

import numpy as np


def _sides(crop):
    """(Achse, +1 für die obere Grenze bzw. −1 für die untere, Wert) der gesetzten Seiten."""
    for i, value in enumerate(crop or ()):
        if value is not None:
            yield i // 2, 1.0 if i % 2 else -1.0, float(value)


def active(crop) -> bool:
    return any(True for _ in _sides(crop))


def clip(mesh, crop):
    """Netz an jeder gesetzten Seite abschneiden. Ebene für Ebene, weil ``clip_box`` alle Zellen in Dreiecke
    zerlegt und damit die Darstellung der Vernetzung verfälschen würde."""
    for axis, sign, value in _sides(crop):
        if not mesh.n_points:
            break
        origin, normal = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
        origin[axis], normal[axis] = value, sign
        mesh = mesh.clip(normal=normal, origin=origin, invert=True)        # behält die Seite gegen die Normale
    return mesh


def inside(points, crop) -> np.ndarray:
    """Welche Punkte im Ausschnitt liegen."""
    pts = np.asarray(points, dtype=float).reshape(-1, 3)
    keep = np.ones(len(pts), dtype=bool)
    for axis, sign, value in _sides(crop):
        keep &= sign * pts[:, axis] <= sign * value + 1e-9
    return keep
