"""Linien für „Basisnetz anzeigen“ aus dem Stand des Fensters (oder ``None`` ohne Geometrie)."""

from __future__ import annotations

from cfd_studio.meshing.base_grid import grid_lines, single_grid
from cfd_studio.solver.cht_case import background_grid


def single(window):
    if window.geometry is None or window._assembly_mode():
        return None
    return _cached(window, single_grid(window.geometry, window.mesh_panel.settings()))


def assembly(panel):
    if panel.geo is None:
        return None
    try:
        setup = panel.current_setup()
    except Exception:  # noqa: BLE001 – Tabellen noch leer
        return None
    return _cached(panel, background_grid(panel.geo, setup)[:3])


def _cached(owner, grid):
    """Dieselben Linien wiederverwenden, solange sich das Gitter nicht ändert (kein unnötiges Neuzeichnen)."""
    origin, sizes, count = grid
    key = (tuple(map(float, origin)), tuple(map(float, sizes)), tuple(count))
    old = getattr(owner, "_base_grid_cache", None)
    if old is None or old[0] != key:
        owner._base_grid_cache = old = (key, grid_lines(origin, sizes, count))
    return old[1]


__all__ = ["assembly", "single"]
