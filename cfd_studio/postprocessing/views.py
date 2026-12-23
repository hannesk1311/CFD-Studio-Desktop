"""Standardansichten wie in SolidWorks: eine Tabelle für Oberfläche, Schnitte, Netz und Bilder (ohne Qt).

Y ist oben (wie in SolidWorks); wahlweise Z, dann ist „Vorne“ der Blick aus −y.
"""

from __future__ import annotations

# je Ansicht: Blick aus dieser Richtung, Richtung nach oben im Bild (Y-Achse oben)
VIEWS = {
    "front": ((0, 0, 1), (0, 1, 0)), "back": ((0, 0, -1), (0, 1, 0)),
    "left": ((-1, 0, 0), (0, 1, 0)), "right": ((1, 0, 0), (0, 1, 0)),
    "top": ((0, 1, 0), (0, 0, -1)), "bottom": ((0, -1, 0), (0, 0, 1)),
    "iso": ((1, 1, 1), (0, 1, 0)),
}
VIEW_LABELS = {"front": "Vorne", "back": "Hinten", "left": "Links", "right": "Rechts", "top": "Oben",
               "bottom": "Unten", "iso": "Isometrisch"}         # Reihenfolge = Strg+1 bis Strg+7


def view_vectors(key: str, up_axis: str = "y") -> tuple[tuple, tuple]:
    """(Blick aus Richtung, oben im Bild) einer Standardansicht."""
    vec, up = VIEWS[key]
    if up_axis == "z":
        vec, up = ((x, -z, y) for x, y, z in (vec, up))
    return tuple(vec), tuple(up)


def view_along(axis: int, up_axis: str = "y") -> str:
    """Standardansicht, die entlang der Koordinatenachse 0, 1 oder 2 blickt."""
    return ("right", "front", "top")[axis] if up_axis == "z" else ("right", "top", "front")[axis]


def look_along(plotter, axis: int) -> None:
    """Blick entlang einer Koordinatenachse, Hochachse wie in der Oberfläche eingestellt."""
    import pyvista as pv

    up_axis = "z" if pv.global_theme.camera.viewup[2] else "y"
    plotter.view_vector(*view_vectors(view_along(axis, up_axis), up_axis))
