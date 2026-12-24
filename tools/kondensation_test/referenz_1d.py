"""Unabhängige 1D-Referenz für T1 (Colburn-Hougen, Marschrechnung). Benutzt bewusst keinen Code aus CFD Studio.

Halbkanal mit gekühlter Wand. Je Station: Wandtemperatur aus
    h (T - T_w) + m'' r = λ_Alu/t (T_w - T_außen),
    m'' = h/c_p · Le^(-2/3) · ln((1 - Y_w)/(1 - Y)),  nur >= 0,
Sättigung nach Buck, Verdampfungswärme r(t) = (2501 - 2,361 t) kJ/kg.
Ohne Ackermann-Korrektur und ohne Filmwiderstand (beides rechnet auch das Modell nicht).

h kommt entweder (a) aus dem trockenen OpenFOAM-Lauf (Wandwärmestrom und Wandtemperatur je Station) oder
(b) aus Gnielinski mit Einlaufkorrektur (VDI, örtlich).

Aufruf:  python referenz_1d.py <Fallordner nass> [<Fallordner trocken>]
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

R_UNI = 8314.46
M_H2O = 18.015
LE = 0.85


def p_sat(t: float) -> float:
    """Sättigungsdruck über Wasser nach Buck (1996), Pa; t in °C."""
    return 611.21 * math.exp((18.678 - t / 234.5) * (t / (257.14 + t)))


def y_sat(t: float, p: float, m_dry: float) -> float:
    x = min(p_sat(t) / p, 0.999)
    return x * M_H2O / (x * M_H2O + (1.0 - x) * m_dry)


def latent(t: float) -> float:
    return (2501.0 - 2.361 * t) * 1000.0


def transport(t: float, cp: float, molar: float) -> tuple[float, float]:
    """μ (Sutherland) und λ (Eucken-Form wie im Löser) eines Gases bei t °C."""
    k = t + 273.15
    mu = 1.458e-6 * k ** 1.5 / (k + 110.4)
    r = R_UNI / molar
    cv = cp - r
    return mu, mu * cv * (1.32 + 1.77 * r / cv)


def h_gnielinski(case: dict, m: float, t_bulk: float, x: float) -> float:
    d_h = 4.0 * case["h_gas"]                     # ganzer Kanal der Höhe 2H
    mu, lam = transport(t_bulk, case["cp"], case["molar"])
    re = m / (case["h_gas"] * case["width"]) * d_h / mu
    pr = case["cp"] * mu / lam
    f = (0.79 * math.log(re) - 1.64) ** -2
    nu = (f / 8) * (re - 1000) * pr / (1 + 12.7 * math.sqrt(f / 8) * (pr ** (2 / 3) - 1))
    return nu * (1 + (d_h / x) ** (2 / 3) / 3) * lam / d_h


def mass_flow(case: dict) -> float:
    rho = case["p"] / (R_UNI / case["molar"] * (case["t_gas"] + 273.15))
    return rho * case["u_gas"] * case["h_gas"] * case["width"]


def read_raw(path: Path) -> list[tuple[float, float]]:
    """(x, Wert) aus einer raw-Datei von ``surfaces`` (x y z Wert)."""
    out = []
    for line in path.read_text().splitlines():
        parts = line.split()
        if parts and not line.startswith("#"):
            out.append((float(parts[0]), float(parts[3])))
    return sorted(out)


def dry_wall(case_dir: Path) -> list[tuple[float, float, float]]:
    """(x, q'' aus dem Gas in W/m², T_w in °C) aus dem letzten Stand des trockenen Laufs."""
    root = Path(case_dir) / "postProcessing"
    times = sorted((p for p in root.rglob("*wallHeatFlux*.raw")), key=lambda p: float(p.parent.name))
    if not times:
        raise FileNotFoundError(f"Keine Wandwerte unter {root} – trockenen Fall zuerst rechnen.")
    last = times[-1].parent
    if float(last.name) <= 0:
        raise ValueError("Der trockene Fall ist noch nicht gerechnet.")
    q = read_raw(times[-1])
    t = read_raw(next(last.glob("T_*.raw")))
    return [(x, -value, tw - 273.15) for (x, value), (_x, tw) in zip(q, t)]


def march(case: dict, h_of=None, dry: list | None = None, n: int = 600) -> dict:
    """``dry``: Stationen aus dem trockenen Lauf (h daraus), sonst ``h_of(m, T, x)``."""
    cp, p, m_dry = case["cp"], case["p"], case["m_dry"]
    t_out_wall, u_wall = case["t_outer"], case["k_alu"] / case["t_alu"]
    m = mass_flow(case)
    y, t_b, t_dry = case["y_in"], case["t_gas"], case["t_gas"]
    m_in = m
    cond = q_latent = q_sens = 0.0
    if dry is not None:
        n = len(dry)
    dx = case["length"] / n
    d_a = dx * case["width"]
    for i in range(n):
        x = (i + 0.5) * dx
        if dry is not None:
            _x, q, tw_dry = dry[i]
            t_mid = t_dry - 0.5 * q * d_a / (m_in * cp)
            h = q / (t_mid - tw_dry)
            t_dry -= q * d_a / (m_in * cp)
        else:
            h = (h_of or (lambda a, b, c: h_gnielinski(case, a, b, c)))(m, t_b, x)

        def flux(tw: float) -> float:
            return h / cp * LE ** (-2 / 3) * max(0.0, math.log((1 - y_sat(tw, p, m_dry)) / (1 - y)))

        lo, hi = t_out_wall, t_b
        for _ in range(60):
            tw = 0.5 * (lo + hi)
            if h * (t_b - tw) + flux(tw) * latent(tw) - u_wall * (tw - t_out_wall) > 0:
                lo = tw
            else:
                hi = tw
        dm = flux(tw) * d_a
        cond += dm
        q_latent += dm * latent(tw)
        q_sens += h * (t_b - tw) * d_a
        t_b -= h * (t_b - tw) * d_a / (m * cp)
        y = (m * y - dm) / (m - dm)
        m -= dm
    return {"condensate_kg_s": cond, "share": cond / (m_in * case["y_in"]), "q_latent_w": q_latent,
            "q_sensible_w": q_sens, "t_out": t_b, "y_out": y}


def main() -> None:
    wet = Path(sys.argv[1])
    case = json.loads((wet / "fall.json").read_text(encoding="utf-8"))
    if len(sys.argv) > 2:
        print("(a) h aus dem trockenen Lauf:", march(case, dry=dry_wall(Path(sys.argv[2]))))
    print("(b) h nach Gnielinski:", march(case))


if __name__ == "__main__":
    main()
