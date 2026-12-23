"""Diagramme für Kennlinie und Netzstudie (Oberfläche und PDF-Bericht)."""

from __future__ import annotations

import numpy as np


def plot_curve(curve, fig) -> None:
    """Anlagenkennlinie: CFD-Punkte und angepasstes Potenzgesetz."""
    fig.clear()
    ax = fig.add_subplot(1, 1, 1)
    ok = [p for p in curve.points if p.ok]
    bad = [p for p in curve.points if not p.ok and p.flow_rate and p.pressure_drop]
    ax.plot([p.flow_rate * 6e4 for p in ok], [p.pressure_drop for p in ok], "o", color="#1f5fa8", ms=8,
            label="CFD-Punkte")
    if bad:
        ax.plot([p.flow_rate * 6e4 for p in bad], [p.pressure_drop for p in bad], "x", color="#b3261e", ms=9,
                label="nicht konvergiert")
    if curve.exponent is not None and ok:
        q_hi = max(p.flow_rate for p in ok) * 1.2
        q = np.linspace(0.0, q_hi, 200)
        a_lmin = curve.coefficient * (1 / 6e4) ** curve.exponent
        ax.plot(q * 6e4, curve.coefficient * q ** curve.exponent, "-", color="#1f5fa8", lw=1.5,
                label=f"Δp = {a_lmin:.4g}·Q^{curve.exponent:.2f}  (Q in l/min, Δp in Pa)")
    pump = getattr(curve, "pump", None) or []
    if pump:
        pq = sorted(pump)
        ax.plot([q * 6e4 for q, _ in pq], [dp for _, dp in pq], "s-", color="#2e7d32", lw=1.5, ms=5,
                label="Pumpenkennlinie (Datenblatt)")
        op = curve.operating_point()
        if op is not None:
            ax.plot([op[0] * 6e4], [op[1]], "*", color="#e65100", ms=16, zorder=5,
                    label=f"Betriebspunkt {op[0] * 3600:.3g} m³/h, {op[1]:.4g} Pa")
    ax.set_xlabel("Volumenstrom [l/min]")
    ax.set_ylabel("Druckverlust (Totaldruck) [Pa]")
    ax.set_xlim(left=0)
    ax.set_ylim(bottom=0)
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8)
    ax.set_title("Anlagenkennlinie – Schnittpunkt mit der Pumpenkennlinie ergibt den Betriebspunkt", fontsize=9)
    fig.tight_layout()


def plot_study(study, fig) -> None:
    """Netzstudie: Zielgrößen über der Zellenzahl mit Unsicherheitsband."""
    fig.clear()
    levels = sorted(study.levels, key=lambda lv: lv.cells)
    heat = getattr(study, "heat", None)
    series = [("Δp Totaldruck [Pa]", [lv.pressure_drop for lv in levels], study.extrapolated,
               study.uncertainty, study.monotonic, "#1f5fa8")]
    if heat and all(getattr(lv, "heat_flow", None) is not None for lv in levels):
        series.append(("Wärmestrom [W]", [lv.heat_flow for lv in levels], heat.get("extrapolated"),
                       heat.get("uncertainty"), heat.get("monotonic"), "#c62828"))
    cells = [lv.cells for lv in levels]
    for k, (label, values, extra, unc, monotonic, color) in enumerate(series):
        ax = fig.add_subplot(len(series), 1, k + 1)
        ax.plot(cells, values, "o-", color=color, lw=2, ms=7)
        for c, v in zip(cells, values):
            ax.annotate(f"{v:.4g}", (c, v), textcoords="offset points", xytext=(0, 8), ha="center", fontsize=8)
        # Bezug: extrapolierter Wert; bei Oszillation der Mittelwert (halbe Spannweite)
        ref = extra if extra is not None else (sum(values) / len(values) if monotonic is False else values[-1])
        if unc is not None:
            # Oszillation: Band = Schwankungsbreite (halbe Spannweite um die Mitte); sonst ± GCI
            lo, hi = ((min(values), max(values)) if monotonic is False
                      else (ref - abs(ref) * unc, ref + abs(ref) * unc))
            ax.axhspan(lo, hi, color=color, alpha=0.12, label=f"Unsicherheit ±{unc:.1%}")
        if extra is not None:
            ax.axhline(extra, color=color, ls="--", lw=1, label=f"extrapoliert {extra:.4g}")
        elif monotonic is False:
            ax.axhline(ref, color=color, ls=":", lw=1, label=f"Mittelwert {ref:.4g}")
        ax.set_ylabel(label)
        ax.set_xscale("log")
        ax.grid(alpha=0.3, which="both")
        ax.legend(fontsize=8, loc="best")
        if k == len(series) - 1:
            ax.set_xlabel("Zellen")
    fig.suptitle("Netzstudie: Zielgrößen über der Netzfeinheit", fontsize=10)
    fig.tight_layout()
