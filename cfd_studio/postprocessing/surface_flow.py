"""Vektoren und Stromlinien auf Flächen (Oberflächendarstellung wie in Flow; ohne Qt).

Auf einer Wand steht das Fluid (Haftbedingung). Gezeigt wird deshalb die Strömung der Netzzellen direkt daneben,
auf Wänden ohne ihren Anteil senkrecht zur Fläche; an Ein- und Auslässen die volle Geschwindigkeit. Nur
Darstellung, gerechnet wird nichts Neues."""

from __future__ import annotations

import numpy as np
import pyvista as pv
from scipy.spatial import cKDTree

N_VECTORS = 900             # ungefähre Zahl der Pfeile auf den gezeigten Flächen eines Bereichs
MAX_VECTORS = 20000         # auch bei sehr kleinem Abstand
N_LINES = 60


def spread(points: np.ndarray, step: float) -> np.ndarray:
    """Nummern gleichmäßig verteilter Punkte: je Würfel der Kante ``step`` der Punkt nächst seiner Mitte."""
    cubes = np.floor(points / step).astype(np.int64)
    off = np.linalg.norm(points - (cubes + 0.5) * step, axis=1)
    order = np.argsort(off, kind="stable")
    _unique, first = np.unique(cubes[order], axis=0, return_index=True)
    return np.sort(order[first])


class _NearWall:
    """Geschwindigkeit neben jeder Randfläche eines Bereichs."""

    def __init__(self, data):
        from cfd_studio.postprocessing.parameters import _boundary

        faces = _boundary(data)
        if "U" not in faces["surface"].cell_data:
            raise RuntimeError("Kein Geschwindigkeitsfeld in diesem Ergebnis")
        self.u = np.asarray(faces["surface"].cell_data["U"], dtype=float)
        self.wall = faces["wall"] >= 0
        self.tree = cKDTree(faces["centres"])

    def at(self, mesh: pv.PolyData) -> np.ndarray:
        """Vektor je Zelle von ``mesh``; auf Wänden in der Fläche."""
        _dist, idx = self.tree.query(np.asarray(mesh.cell_centers().points, dtype=float))
        u = self.u[idx].copy()
        normals = np.asarray(mesh.compute_normals(cell_normals=True, point_normals=False, consistent_normals=False,
                                                  split_vertices=False).cell_data["Normals"], dtype=float)
        wall = self.wall[idx]
        u[wall] -= np.einsum("ij,ij->i", u[wall], normals[wall])[:, None] * normals[wall]
        return u


def _cell_values(mesh: pv.PolyData, key: str) -> np.ndarray | None:
    if key in mesh.cell_data:
        return np.asarray(mesh.cell_data[key])
    if key in mesh.point_data:
        return np.asarray(mesh.point_data_to_cell_data().cell_data[key])
    return None


def vectors(data, meshes: list[pv.PolyData], key: str, spacing: float | None = None, vmin: float | None = None,
            vmax: float | None = None) -> list[pv.PolyData]:
    """Pfeile auf den Flächen ``meshes`` eines Bereichs, ein Netz je Fläche (leere fehlen). Längster Pfeil ≈ 1,5
    Abstände; ``vmin``/``vmax`` begrenzen die Länge wie im Schnitt. Die Größe ``key`` geht für die Farbe mit."""
    near = _NearWall(data)
    area = sum(float(m.area) for m in meshes)
    if area <= 0:
        return []
    step = float(np.sqrt(area / N_VECTORS)) if not spacing else max(float(spacing),
                                                                    float(np.sqrt(area / MAX_VECTORS)))
    parts = []
    for mesh in meshes:
        centres = np.asarray(mesh.cell_centers().points, dtype=float)
        if not len(centres):
            continue
        ids = spread(centres, step)
        u = near.at(mesh)[ids]
        parts.append((centres[ids], u, mesh, ids))
    if not parts:
        return []
    speed_max = max(float(np.linalg.norm(u, axis=1).max()) for _c, u, _m, _i in parts)
    umax = float(vmax) if vmax else speed_max or 1.0
    factor = 1.5 * step / umax
    out = []
    for centres, u, mesh, ids in parts:
        speed = np.linalg.norm(u, axis=1)
        length = np.where(speed > 1e-9 * umax, np.clip(speed, min(vmin or 0.0, umax), umax), 0.0)
        unit = u / np.where(speed > 0, speed, 1.0)[:, None]
        points = pv.PolyData(centres - 0.5 * factor * length[:, None] * unit)     # Pfeilmitte auf der Fläche
        values = _cell_values(mesh, key)
        if values is not None:
            points.point_data[key] = speed if key == "U_mag" else values[ids]
        points.point_data["U_wall"] = u
        points.point_data["laenge"] = length
        out.append(points.glyph(orient="U_wall", scale="laenge", factor=factor,
                                geom=pv.Arrow(tip_length=0.35, tip_radius=0.2, shaft_radius=0.07)))
    return out


def streamlines(data, meshes: list[pv.PolyData], key: str, n_seeds: int = N_LINES) -> list[pv.PolyData]:
    """Linien, die der Strömung neben den Flächen folgen (ein Netz je Fläche, leere fehlen)."""
    near = _NearWall(data)
    area = sum(float(m.area) for m in meshes)
    if area <= 0:
        return []
    step = float(np.sqrt(area / max(n_seeds, 1)))
    out = []
    for mesh in meshes:
        surf = mesh.triangulate()
        if not surf.n_cells:
            continue
        u = near.at(surf)
        values = _cell_values(surf, key)
        field = pv.PolyData(np.asarray(surf.points), surf.faces)
        field.cell_data["U_wall"] = u
        if values is not None:
            field.cell_data[key] = np.linalg.norm(u, axis=1) if key == "U_mag" else values
        field = field.cell_data_to_point_data()
        normals = np.asarray(field.compute_normals(cell_normals=False, point_normals=True, split_vertices=False,
                                                   consistent_normals=False).point_data["Normals"], dtype=float)
        at_points = np.asarray(field.point_data["U_wall"], dtype=float)
        field.point_data["U_wall"] = at_points - np.einsum("ij,ij->i", at_points, normals)[:, None] * normals
        centres = np.asarray(surf.cell_centers().points, dtype=float)
        lines = field.streamlines_from_source(
            pv.PolyData(centres[spread(centres, step)]), vectors="U_wall", surface_streamlines=True,
            integration_direction="both", max_length=0.4 * float(surf.length), initial_step_length=0.3,
            max_step_length=0.8)
        if lines.n_lines:
            out.append(lines)
    return out
