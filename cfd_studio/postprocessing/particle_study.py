"""Partikelstudie mit masselosen Teilchen entlang der Stromlinien: Weglänge, Verweilzeit und Verbleib (wie die
Partikelstudie in SolidWorks Flow Simulation ohne Partikelträgheit). Ohne Qt."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

import numpy as np
from scipy.spatial import cKDTree

from cfd_studio.postprocessing.features import trajectory_lines
from cfd_studio.postprocessing.paths import _along, _lines

OUTLET, WALL, INLET, SIDE = "Auslass", "Wand", "Einlass", "Symmetrie / Öffnung"
UNDER_WAY, STUCK, LOST = "noch unterwegs", "steht (Totzone)", "im Gebiet"
# Abbruchgründe der Bahnberechnung (vtkStreamTracer::ReasonForTermination)
OUT_OF_DOMAIN, OUT_OF_LENGTH, OUT_OF_STEPS, STAGNATION = 1, 4, 5, 6


def _fates(data, lines) -> list[str]:
    """Verbleib je Bahn: warum sie endet und, beim Verlassen des Netzes, durch welche Art von Rand."""
    from cfd_studio.postprocessing.parameters import _boundary

    reasons = np.asarray(lines.cell_data["ReasonForTermination"]) if "ReasonForTermination" in lines.cell_data \
        else None
    faces, tree = None, None
    pts = np.asarray(lines.points, dtype=float)
    u = np.asarray(lines.point_data["U"], dtype=float)
    out = []
    for n, ids in enumerate(_lines(lines)):
        reason = None if reasons is None else int(reasons[n])
        if reason in (OUT_OF_LENGTH, OUT_OF_STEPS):
            out.append(UNDER_WAY)
            continue
        if reason == STAGNATION:
            out.append(STUCK)
            continue
        if faces is None:
            faces = _boundary(data)
            tree = cKDTree(faces["centres"])
        exit_at = _exit(data, pts[ids[-1]], u[ids[-1]], 0.25 * float(np.sqrt(np.median(faces["area"]))))
        dist, i = tree.query(exit_at)
        if dist > 2.5 * np.sqrt(faces["area"][i]):
            out.append(LOST)
        elif faces["wall"][i] >= 0:
            out.append(WALL)
        else:
            flux = 0.0 if faces["flux"] is None else float(faces["flux"][i])
            # An der Symmetrieebene läuft die Strömung entlang der Fläche; nur quer hindurch ist eine Öffnung
            limit = 1e-12 if faces["through"] is None else max(0.3 * float(faces["through"][i]), 1e-12)
            out.append(OUTLET if flux > limit else INLET if flux < -limit else SIDE)
    return out


def _exit(data, end: np.ndarray, velocity: np.ndarray, step: float) -> np.ndarray:
    """Stelle, an der die Bahn das Netz verlässt: Die Berechnung endet bis zu einer Zelle davor, deshalb in
    Strömungsrichtung weitergehen (sonst gewinnt am Auslassrand die Wand daneben)."""
    speed = np.linalg.norm(velocity)
    if speed == 0:
        return end
    ahead = end + np.arange(1, 21)[:, None] * step * velocity / speed
    outside = np.flatnonzero(np.atleast_1d(data.internal.find_containing_cell(ahead)) < 0)
    if not len(outside):
        return ahead[-1]
    first = int(outside[0])
    return 0.5 * (ahead[first] + (ahead[first - 1] if first else end))


def study(datasets: list, feature, context=None) -> tuple[list[dict], dict]:
    """Teilchen an den Startflächen des Bahnen-Objekts, stromabwärts verfolgt. Liefert je Teilchen Fluid, Weglänge
    (m), Verweilzeit (s) und Verbleib sowie die Zusammenfassung, gesamt und je Fluid."""
    # Teilchenzahl wie im Dialog gewählt: Punktabstand und „netzbasiert“ der Darstellung gelten hier nicht
    probe = replace(feature, params=dict(feature.params, direction="forward", spacing=None, mesh_based=False))
    rows = []
    for number, data in enumerate(datasets):
        name = next((r.name for r in context.regions if r.data is data), "") if context is not None else ""
        name = name or (f"Bereich {number + 1}" if len(datasets) > 1 else "")
        lines = trajectory_lines(data, probe, context)
        if lines is None or not lines.n_lines:
            continue
        pts = np.asarray(lines.points, dtype=float)
        time = np.asarray(lines.point_data["IntegrationTime"], dtype=float)
        for ids, fate in zip(_lines(lines), _fates(data, lines)):
            rows.append({"fluid": name, "length": float(_along(pts[ids])[-1]),
                         "time": float(abs(time[ids[-1]] - time[ids[0]])), "fate": fate})
    summary = _summary(rows)
    summary["fluids"] = [{"fluid": name, **_summary([r for r in rows if r["fluid"] == name])}
                         for name in dict.fromkeys(r["fluid"] for r in rows)]
    return rows, summary


def _summary(rows: list[dict]) -> dict:
    """Anzahl und Verbleib aller Teilchen; Verweilzeit und Weglänge nur von denen, die den Auslass erreichen (eine
    vorher abgebrochene Bahn sagt nichts über die Verweilzeit)."""
    left = [r for r in rows if r["fate"] == OUTLET]
    out = {"particles": len(rows), "fates": dict(Counter(r["fate"] for r in rows)), "left": len(left)}
    for key in ("time", "length"):
        values = [r[key] for r in left]
        out[key] = {"min": min(values), "mean": float(np.mean(values)), "max": max(values)} if values else None
    return out


def table(rows: list[dict]) -> tuple[list[str], list[list]]:
    return (["Teilchen", "Fluid", "Weglänge [mm]", "Verweilzeit [s]", "Verbleib"],
            [[i + 1, r["fluid"], 1000 * r["length"], r["time"], r["fate"]] for i, r in enumerate(rows)])
