"""Stromlinien: Zeichen entlang der Bahnen, größte Laufzeit und Tabelle (ohne Qt)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pyvista as pv

from cfd_studio.postprocessing.features import display_conversion
from cfd_studio.postprocessing.visualization import FIELDS

VALUES = ("U_mag", "p_pa", "T", "k")           # Größen in der Tabelle, sofern die Bahnen sie tragen
PER_DIAGONAL = 8                               # so viele Pfeile auf die Diagonale des Modells
PER_DIAGONAL_MARKERS = 30                      # Kugeln und Pfeile ohne Linie stehen dichter
OUT_OF_TIME = 4                                # wie vtkStreamTracer OUT_OF_LENGTH: „noch unterwegs“


def _lines(mesh: pv.PolyData):
    """Punktnummern je Bahn."""
    flat, i = np.asarray(mesh.lines), 0
    while i < len(flat):
        n = int(flat[i])
        yield flat[i + 1:i + 1 + n]
        i += n + 1


def _along(points: np.ndarray) -> np.ndarray:
    """Wegstrecke an jedem Punkt."""
    return np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))])


def _seeds(lines: pv.PolyData, step: float, keep=None) -> pv.PolyData | None:
    """Stellen in gleichen Abständen auf den Bahnen mit Strömungsrichtung und den Werten dort. ``keep``: Filter
    für die Stellen (Bereichsausschnitt)."""
    pts = np.asarray(lines.points, dtype=float)
    picks = []
    for ids in _lines(lines):
        if len(ids) < 2:
            continue
        s = _along(pts[ids])
        at = np.arange(step / 2, s[-1], step) if s[-1] > step / 2 else np.array([s[-1] / 2])
        picks.extend(ids[np.clip(np.searchsorted(s, at), 0, len(ids) - 1)])
    picks = np.asarray(picks, dtype=int)
    if not len(picks) or "U" not in lines.point_data:
        return None
    u = np.asarray(lines.point_data["U"], dtype=float)[picks]
    speed = np.linalg.norm(u, axis=1)
    moving = speed > 0
    if keep is not None:
        moving &= keep(pts[picks])
    if not moving.any():
        return None
    picks, u, speed = picks[moving], u[moving], speed[moving]
    seeds = pv.PolyData(pts[picks])
    seeds.point_data["richtung"] = u / speed[:, None]
    for name in lines.point_data.keys():
        arr = np.asarray(lines.point_data[name])
        if arr.ndim == 1:
            seeds.point_data[name] = arr[picks]
    return seeds


def _glyphs(seeds: pv.PolyData, shape: pv.PolyData) -> pv.PolyData:
    out = seeds.glyph(orient="richtung", scale=False, geom=shape)
    out.point_data["richtung"] = np.repeat(seeds.point_data["richtung"], shape.n_points, axis=0)
    return out


def arrows(lines: pv.PolyData, size: float, width: float = 0.0, keep=None) -> pv.PolyData:
    """Pfeilspitzen in gleichen Abständen auf den Bahnen, in Richtung der Geschwindigkeit. ``size``: Diagonale
    des Modells (m), ``width``: Dicke der Bahnen (dicke Rohre bekommen größere Spitzen); ``point_data`` der
    Bahnen bleibt für die Färbung erhalten."""
    seeds = _seeds(lines, size / PER_DIAGONAL, keep)
    if seeds is None:
        return pv.PolyData()
    radius = max(0.0032 * size, 1.2 * width)
    return _glyphs(seeds, pv.Cone(center=(0, 0, 0), direction=(1, 0, 0), height=3.75 * radius, radius=radius,
                                  resolution=10))


def _flat_arrow(length: float, width: float) -> pv.PolyData:
    """Ebener Pfeil entlang x: Schaft als Viereck, Spitze als Dreieck."""
    x0, neck, tip = -length / 2, length / 2 - 0.45 * length, length / 2
    s, w = 0.18 * width, width / 2
    pts = [(x0, -s, 0), (neck, -s, 0), (neck, -w, 0), (tip, 0, 0), (neck, w, 0), (neck, s, 0), (x0, s, 0)]
    return pv.PolyData(np.array(pts, dtype=float), faces=[4, 0, 1, 5, 6, 3, 2, 3, 4])


def markers(lines: pv.PolyData, style: str, size: float, width: float = 0.0, keep=None) -> pv.PolyData:
    """Flows Darstellungen ohne Linie: „spheres“ (Kugeln), „arrows“ (Pfeile) oder „flat_arrows“ (flache Pfeile)
    in gleichen Abständen entlang der Bahnen. ``width``: Durchmesser bzw. Pfeilbreite in m, 0 = automatisch."""
    seeds = _seeds(lines, size / PER_DIAGONAL_MARKERS, keep)
    if seeds is None:
        return pv.PolyData()
    if style == "spheres":
        ball = pv.Sphere(radius=(width or 0.008 * size) / 2, theta_resolution=10, phi_resolution=10)
        return _glyphs(seeds, ball)
    wide = width or 0.008 * size
    long = 3.0 * wide
    if style == "flat_arrows":
        return _glyphs(seeds, _flat_arrow(long, wide))
    return _glyphs(seeds, pv.Arrow(start=(-long / 2, 0, 0), direction=(1, 0, 0), scale=long, tip_length=0.4,
                                   tip_radius=wide / 2 / long, shaft_radius=0.2 * wide / long))


FLOW_PER_LINE = 12                             # Teilchen auf einer Bahn mit typischer Laufzeit


def flow(lines: pv.PolyData, style: str, size: float, width: float = 0.0, keep=None, phase: float = 0.0,
         heads: bool = False) -> pv.PolyData:
    """Ein Bild der Animation (Flow: „Abspielen“): Teilchen, die mit der Strömung entlang der Bahnen wandern.
    Sie starten in gleichen Zeitabständen, sind also in schneller Strömung weiter auseinander und schneller.
    ``phase`` 0 … 1 verschiebt sie um genau einen Zeitabstand (dadurch läuft die Schleife ohne Sprung).
    ``heads``: Pfeilspitzen statt der Kugeln auf Linien, Rohren und Bändern."""
    if "IntegrationTime" not in lines.point_data or "U" not in lines.point_data or not lines.n_lines:
        return pv.PolyData()
    time = np.asarray(lines.point_data["IntegrationTime"], dtype=float)
    ordered = []
    for ids in _lines(lines):
        if len(ids) < 2:
            continue
        if time[ids[-1]] < time[ids[0]]:                       # rückwärts gerechnet: in Strömungsrichtung ordnen
            ids = ids[::-1]
        t = time[ids] - time[ids[0]]
        if t[-1] > 0:
            ordered.append((ids, t))
    if not ordered:
        return pv.PolyData()
    typical = float(np.median([t[-1] for _ids, t in ordered]))
    step = typical / FLOW_PER_LINE
    a, b, share = [], [], []
    for ids, t in ordered:                                     # Grenze: sonst füllen Totwasserbahnen das Bild
        at = np.arange((phase % 1.0) * step, min(t[-1], 4 * typical), step)
        if not len(at):
            continue
        j = np.clip(np.searchsorted(t, at, side="right"), 1, len(t) - 1)
        a.extend(ids[j - 1])
        b.extend(ids[j])
        share.extend((at - t[j - 1]) / np.maximum(t[j] - t[j - 1], 1e-30))
    if not a:
        return pv.PolyData()
    a, b, share = np.asarray(a), np.asarray(b), np.clip(share, 0.0, 1.0)

    def between(values: np.ndarray) -> np.ndarray:
        w = share.reshape((-1,) + (1,) * (values.ndim - 1))
        return (1 - w) * values[a] + w * values[b]

    points = between(np.asarray(lines.points, dtype=float))
    u = between(np.asarray(lines.point_data["U"], dtype=float))
    speed = np.linalg.norm(u, axis=1)
    moving = speed > 0
    if keep is not None:
        moving &= keep(points)
    if not moving.any():
        return pv.PolyData()
    seeds = pv.PolyData(points[moving])
    seeds.point_data["richtung"] = u[moving] / speed[moving][:, None]
    for name in lines.point_data.keys():
        arr = np.asarray(lines.point_data[name])
        if arr.ndim == 1 and np.issubdtype(arr.dtype, np.floating):
            seeds.point_data[name] = between(arr)[moving]
    if style == "flat_arrows":
        wide = width or 0.008 * size
        return _glyphs(seeds, _flat_arrow(3.0 * wide, wide))
    if style == "arrows":
        wide = width or 0.008 * size
        long = 3.0 * wide
        return _glyphs(seeds, pv.Arrow(start=(-long / 2, 0, 0), direction=(1, 0, 0), scale=long, tip_length=0.4,
                                       tip_radius=wide / 2 / long, shaft_radius=0.2 * wide / long))
    if heads and style != "spheres":
        radius = max(0.0032 * size, 1.2 * width)
        return _glyphs(seeds, pv.Cone(center=(0, 0, 0), direction=(1, 0, 0), height=3.75 * radius, radius=radius,
                                      resolution=10))
    diameter = width or 0.008 * size
    if style != "spheres":                                     # auf einer Bahn: dicker als die Bahn selbst
        diameter = max(0.008 * size, 3.0 * width)
    return _glyphs(seeds, pv.Sphere(radius=diameter / 2, theta_resolution=10, phi_resolution=10))


def trim_time(lines: pv.PolyData, seconds: float) -> pv.PolyData:
    """Jede Bahn nach ``seconds`` Laufzeit ab ihrem Start abschneiden (Flow: Zwangsbedingung „Zeit“). Der letzte
    Punkt liegt genau bei dieser Zeit."""
    if "IntegrationTime" not in lines.point_data or not lines.n_lines:
        return lines
    time = np.asarray(lines.point_data["IntegrationTime"], dtype=float)
    first, second, share, cells, trimmed = [], [], [], [], []
    for ids in _lines(lines):
        elapsed = np.abs(time[ids] - time[ids][0])
        over = np.flatnonzero(elapsed > seconds)
        n = int(over[0]) if len(over) else len(ids)
        start = len(first)
        first.extend(ids[:n])
        second.extend(ids[:n])
        share.extend([0.0] * n)
        if len(over):                                       # Zwischenpunkt genau an der Grenze
            first.append(ids[n - 1])
            second.append(ids[n])
            share.append((seconds - elapsed[n - 1]) / (elapsed[n] - elapsed[n - 1]))
        cells.extend([len(first) - start, *range(start, len(first))])
        trimmed.append(bool(len(over)))
    first, second, share = np.array(first), np.array(second), np.array(share)

    def between(values: np.ndarray) -> np.ndarray:
        values = np.asarray(values)
        if not np.issubdtype(values.dtype, np.floating):
            return values[first]
        w = share.reshape((-1,) + (1,) * (values.ndim - 1))
        return ((1 - w) * values[first] + w * values[second]).astype(values.dtype)

    out = pv.PolyData()
    out.points = between(lines.points)
    out.lines = np.array(cells)
    for name in lines.point_data.keys():
        out.point_data[name] = between(lines.point_data[name])
    for name in lines.cell_data.keys():
        values = np.array(lines.cell_data[name])
        if name == "ReasonForTermination":
            values[np.array(trimmed)] = OUT_OF_TIME
        out.cell_data[name] = values
    return out


def table(parts: list[pv.PolyData]) -> tuple[list[str], list[list]]:
    """Kopfzeile und Zeilen (Bahnnummer, Weg, Zeit, Ort, Werte in Anzeigeeinheiten) aller Bahnen."""
    keys = [k for k in VALUES if any(k in m.point_data for m in parts)]
    header = ["Bahn", "Länge [mm]", "Zeit [s]", "x [mm]", "y [mm]", "z [mm]"]
    for k in keys:
        conv = display_conversion(k)
        header.append(f"{FIELDS[k].label.replace(' |U|', '')} [{conv[2] if conv else FIELDS[k].unit}]")
    rows, number = [], 0
    for mesh in parts:
        pts = np.asarray(mesh.points, dtype=float)
        time = np.asarray(mesh.point_data["IntegrationTime"], dtype=float) if "IntegrationTime" in mesh.point_data \
            else None
        for ids in _lines(mesh):
            number += 1
            s = _along(pts[ids])
            t = None if time is None else np.abs(time[ids] - time[ids][0])
            values = []
            for k in keys:
                if k not in mesh.point_data:
                    values.append(None)
                    continue
                conv = display_conversion(k) or (1.0, 0.0, "")
                values.append(np.asarray(mesh.point_data[k], dtype=float)[ids] * conv[0] + conv[1])
            for n, i in enumerate(ids):
                rows.append([number, 1000 * float(s[n]), None if t is None else float(t[n]),
                             *(1000 * float(c) for c in pts[i]),
                             *(None if v is None else float(v[n]) for v in values)])
    return header, rows


def export(path: Path, header: list[str], rows: list[list]) -> Path:
    from cfd_studio.postprocessing.cht_results import export_csv

    def cell(x) -> str:
        if x is None:
            return ""
        return str(x) if isinstance(x, (int, str)) else f"{x:.6g}".replace(".", ",")

    return export_csv(path, [tuple(cell(x) for x in r) for r in rows], tuple(header))
