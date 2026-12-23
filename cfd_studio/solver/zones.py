"""Zellzonen in einem Fluidbereich: poröse Medien (Darcy-Forchheimer) und Innenlüfter."""

from __future__ import annotations

import numpy as np

from cfd_studio.solver.case_generator import _fmt

AXES = "xyz"


def fit_darcy_forchheimer(curve, thickness: float, rho: float, mu: float) -> tuple[float, float]:
    """Beiwerte d [1/m²] und f [1/m] aus Messpunkten ``[[Anströmgeschwindigkeit m/s, Δp Pa], …]`` über die Dicke:
    Δp/t = μ·d·v + ½·ρ·f·v². Kleinste Quadrate, beide Beiwerte nicht negativ."""
    pts = np.array(curve, float)
    if pts.ndim != 2 or pts.shape[1] != 2 or not len(pts):
        raise ValueError("Poröses Medium: je Zeile Geschwindigkeit und Druckverlust eingeben")
    v, dp = pts[:, 0], pts[:, 1]
    if np.any(v <= 0) or np.any(dp <= 0) or not np.all(np.isfinite(pts)):
        raise ValueError("Poröses Medium: Geschwindigkeit und Druckverlust müssen größer als null sein")
    a = np.column_stack([mu * v, 0.5 * rho * v * v]) * thickness
    best = None
    # ein Punkt reicht nicht für beide Anteile: dann rein quadratisch. Sonst nicht negativ, notfalls ein Anteil
    for cols in (((1,),) if len(pts) == 1 else ((0, 1), (0,), (1,))):
        sol = np.zeros(2)
        sol[list(cols)] = np.linalg.lstsq(a[:, cols], dp, rcond=None)[0]
        if np.all(sol >= 0):
            err = float(np.sum((a @ sol - dp) ** 2))
            if best is None or err < best[0] * (1 - 1e-9):
                best = (err, sol)
    d, f = best[1]
    return float(d), float(f)


def porous_coefficients(zone: dict, rho: float, mu: float) -> tuple[tuple, tuple]:
    """(d, f) je Richtung. ``zone``: thickness und ``curve``, ``d``/``f`` oder ``zeta``; ``d``/``f`` gelten über
    die Dicke ``part_thickness`` des Bauteils und werden auf die (verbreiterte) Zone umgerechnet, der Druckverlust
    bleibt gleich. Mit ``direction`` (x|y|z)
    lässt das Medium die Strömung nur in dieser Richtung durch (quer dazu tausendfacher Widerstand)."""
    thickness = max(zone["thickness"], 1e-5)
    if zone.get("curve"):
        d, f = fit_darcy_forchheimer(zone["curve"], thickness, rho, mu)
    elif "d" in zone or "f" in zone:
        scale = zone.get("part_thickness", thickness) / thickness
        d, f = scale * zone.get("d", 0.0), scale * zone.get("f", 0.0)
    else:
        d, f = 0.0, zone["zeta"] / thickness
    axis = zone.get("direction") or ""
    if not axis:
        return (d, d, d), (f, f, f)
    factor = [1.0 if a == axis else 1000.0 for a in AXES]
    return tuple(d * k for k in factor), tuple(f * k for k in factor)


def fan_zone(fan: dict, cell: float) -> tuple[str, str]:
    """(topoSet-Aktionen, fvOptions-Block) eines Innenlüfters: eine Scheibe quer zur Achse bei ``position``, die
    Druckerhöhung aus der Kennlinie wirkt an ihrer stromauf liegenden Seite.

    ``fan``: name, axis (x|y|z), position (m), direction (+1|-1), curve [[Q m³/s, Δp Pa]], optional thickness (m)
    und bounds (x0, y0, z0, x1, y1, z1) des Querschnitts."""
    i = AXES.index(fan["axis"])
    sign = 1.0 if fan.get("direction", 1) >= 0 else -1.0
    t = max(float(fan.get("thickness") or 0.0), 1.5 * cell)
    pos = float(fan["position"])
    bounds = fan.get("bounds") or (-1e3, -1e3, -1e3, 1e3, 1e3, 1e3)

    def box(a: float, b: float) -> str:
        lo, hi = list(bounds[:3]), list(bounds[3:])
        lo[i], hi[i] = min(a, b), max(a, b)
        return "(" + " ".join(map(_fmt, lo)) + ") (" + " ".join(map(_fmt, hi)) + ")"

    disc, up = box(pos - t / 2, pos + t / 2), box(pos - sign * t / 2 - 1e3 * sign, pos - sign * t / 2)
    n = fan["name"]
    flow = [0.0, 0.0, 0.0]
    flow[i] = sign
    actions = (
        f"    {{ name {n}_disc; type cellSet; action new; source boxToCell; box {disc}; }}\n"
        f"    {{ name {n}_up; type cellSet; action new; source boxToCell; box {up}; }}\n"
        f"    {{ name {n}_faces; type faceSet; action new; source cellToFace; set {n}_disc; option all; }}\n"
        f"    {{ name {n}_faces; type faceSet; action subset; source cellToFace; set {n}_up; option all; }}\n"
        f"    {{ name {n}_fz; type faceZoneSet; action new; source setsToFaceZone; faceSet {n}_faces; "
        f"cellSet {n}_disc; flip false; }}\n"
        f"    {{ name {n}_cz; type cellZoneSet; action new; source setToCellZone; set {n}_disc; }}\n")
    table = " ".join(f"({_fmt(q)} {_fmt(dp)})" for q, dp in fan["curve"])
    option = (f"{n}\n{{\n    type            fanMomentumSource;\n    active          yes;\n"
              f"    selectionMode   cellZone;\n    cellZone        {n}_cz;\n    faceZone        {n}_fz;\n"
              f"    fields          (U);\n    flowDir         ({' '.join(map(_fmt, flow))});\n"
              f"    thickness       {_fmt(t)};\n    fanCurve        table ({table});\n}}\n\n")
    return actions, option
