"""Farbskala wie in SolidWorks Flow Simulation: Blau (klein) – Cyan – Grün – Gelb – Rot (groß).

Wird als Matplotlib-Colormap ``solidworks`` angemeldet; PyVista und die Farbskala der Oberfläche finden sie
dann über den Namen."""

from __future__ import annotations

NAME = "solidworks"
# (Anteil, Farbe) – reine Regenbogenfarben ohne die dunklen Enden von „jet“
STOPS = ((0.0, "#0000ff"), (0.25, "#00ffff"), (0.5, "#00ff00"), (0.75, "#ffff00"), (1.0, "#ff0000"))


def register() -> str:
    """Colormap anmelden (mehrfaches Aufrufen schadet nicht); liefert den Namen."""
    import matplotlib
    from matplotlib.colors import LinearSegmentedColormap

    if NAME not in matplotlib.colormaps:
        matplotlib.colormaps.register(LinearSegmentedColormap.from_list(NAME, list(STOPS), N=256))
    return NAME


register()
