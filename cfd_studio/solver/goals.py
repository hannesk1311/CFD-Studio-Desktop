"""Zielgrößen („Goals“ wie in SolidWorks Flow) für die Strömungsrechnung eines Fluids.

OpenFOAM schreibt über Function Objects jede Iteration:
- Ein-/Auslass: flächengemittelter statischer und Totaldruck, Volumenstrom (Summe phi),
- Volumen: Maximum und Mittelwert des Geschwindigkeitsbetrags, Mittelwert von k.
Daraus werden die Zielgrößen berechnet (Drücke kinematisch → Pa mit der Dichte).

Konvergenz: Eine Zielgröße gilt als konvergiert, wenn ihre Schwankung (max − min) im
Analysefenster (letzte ``window`` Iterationen) kleiner ist als die Toleranz
(relativ zum Betrag des Mittelwerts). Sind alle Zielgrößen mit „für Konvergenz“
konvergiert, wird die Rechnung beendet.

Temperaturgrößen (Austrittstemperatur, Wärmestrom, höchste Bauteiltemperatur)
entstehen erst in der Energierechnung; sie werden als Endwerte ausgewiesen.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

# Schlüssel → (Bezeichnung, Einheit, iterativ während der Strömungsrechnung)
QUANTITIES: dict[str, tuple[str, str, bool]] = {
    "dp_total": ("Totaldruckverlust", "Pa", True),
    "dp_static": ("Statischer Druckverlust", "Pa", True),
    "p_in": ("Statischer Druck Einlass (relativ)", "Pa", True),
    "p_total_in": ("Totaldruck Einlass (relativ)", "Pa", True),
    "v_in": ("Mittlere Geschwindigkeit Einlass", "m/s", True),
    "v_out": ("Mittlere Geschwindigkeit Auslass", "m/s", True),
    "flow_out": ("Volumenstrom Auslass", "m³/h", True),
    "v_max": ("Maximale Geschwindigkeit", "m/s", True),
    "v_mean": ("Mittlere Geschwindigkeit (Volumen)", "m/s", True),
    "k_mean": ("Mittlere turbulente Energie (Volumen)", "m²/s²", True),
    "t_out": ("Austrittstemperatur", "°C", False),
    "heat_flow": ("Wärmestrom (+ aufgenommen)", "W", False),
    "t_wall_max": ("Höchste Wandtemperatur", "°C", False),
    "force_drag": ("Widerstandskraft (externe Strömung)", "N", False),
    "force_lift": ("Auftriebskraft (externe Strömung)", "N", False),
}

# Größen, die sich auch an einer einzelnen Öffnung auswerten lassen (Bezeichnung dort)
OPENING_QUANTITIES = {"p_in": "Statischer Druck (relativ)", "p_total_in": "Totaldruck (relativ)",
                      "flow_out": "Volumenstrom", "t_out": "Temperatur"}

FO_PREFIX = "goal_"


@dataclass
class ChtGoal:
    name: str
    fluid: str                         # Fluidname
    quantity: str                      # Schlüssel in QUANTITIES
    convergence: bool = True           # für das Konvergenzkriterium verwenden
    tolerance: float = 0.01            # relative Schwankung im Analysefenster
    opening: str = ""                  # Öffnungsname: Größe an dieser Öffnung (siehe OPENING_QUANTITIES)

    @property
    def key(self) -> str:
        """Schlüssel des Verlaufs."""
        return f"{self.quantity}@{self.opening}" if self.opening else self.quantity

    @property
    def iterative(self) -> bool:
        return QUANTITIES[self.quantity][2]

    @property
    def unit(self) -> str:
        return QUANTITIES[self.quantity][1]


def default_goals(fluids: list[str]) -> list[ChtGoal]:
    """Voreinstellung: Totaldruckverlust und mittlere Geschwindigkeit je Fluid."""
    out = []
    for f in fluids:
        out.append(ChtGoal(f"Δp_t {f}", f, "dp_total"))
        out.append(ChtGoal(f"v_mittel {f}", f, "v_mean", tolerance=0.01))
    return out


def function_objects(turbulent: bool = True) -> str:
    """Function Objects für controlDict (incompressible, Drücke kinematisch)."""
    fields_k = " k" if turbulent else ""
    surf = ""
    for patch in ("inlet", "outlet"):
        surf += (
            f"    {FO_PREFIX}{patch}\n    {{\n        type            surfaceFieldValue;\n"
            "        libs            (fieldFunctionObjects);\n        writeControl    timeStep;\n"
            "        writeInterval   1;\n        log             false;\n        writeFields     false;\n"
            f"        regionType      patch;\n        name            {patch};\n"
            "        operation       areaAverage;\n        fields          (p total(p));\n    }\n"
            # Totaldruck massenstromgewichtet wie in der Ergebnistabelle (flow_balance); flächengemittelt
            # weicht bei ungleichmäßigem Austrittsprofil deutlich ab (Rohr-in-Rohr: 42 statt 35 Pa)
            f"    {FO_PREFIX}{patch}_pt\n    {{\n        type            surfaceFieldValue;\n"
            "        libs            (fieldFunctionObjects);\n        writeControl    timeStep;\n"
            "        writeInterval   1;\n        log             false;\n        writeFields     false;\n"
            f"        regionType      patch;\n        name            {patch};\n"
            "        operation       weightedAverage;\n        weightField     phi;\n"
            "        fields          (total(p));\n    }\n"
            f"    {FO_PREFIX}{patch}_flow\n    {{\n        type            surfaceFieldValue;\n"
            "        libs            (fieldFunctionObjects);\n        writeControl    timeStep;\n"
            "        writeInterval   1;\n        log             false;\n        writeFields     false;\n"
            f"        regionType      patch;\n        name            {patch};\n"
            "        operation       sum;\n        fields          (phi);\n    }\n")
    return (
        "\nfunctions\n{\n"
        f"    {FO_PREFIX}ptot\n    {{\n        type            pressure;\n        libs            (fieldFunctionObjects);\n"
        "        mode            total;\n        rho             rhoInf;\n        rhoInf          1;\n"
        "        result          total(p);\n        executeControl  timeStep;\n        executeInterval 1;\n"
        "        writeControl    none;\n        log             false;\n    }\n"
        f"    {FO_PREFIX}magU\n    {{\n        type            mag;\n        libs            (fieldFunctionObjects);\n"
        "        field           U;\n        executeControl  timeStep;\n        executeInterval 1;\n"
        "        writeControl    none;\n        log             false;\n    }\n"
        + surf
        + f"    {FO_PREFIX}volume\n    {{\n        type            volFieldValue;\n"
        "        libs            (fieldFunctionObjects);\n        writeControl    timeStep;\n        writeInterval   1;\n"
        "        log             false;\n        writeFields     false;\n        regionType      all;\n"
        f"        operation       volAverage;\n        fields          (mag(U){fields_k});\n    }}\n"
        f"    {FO_PREFIX}volmax\n    {{\n        type            volFieldValue;\n"
        "        libs            (fieldFunctionObjects);\n        writeControl    timeStep;\n        writeInterval   1;\n"
        "        log             false;\n        writeFields     false;\n        regionType      all;\n"
        "        operation       max;\n        fields          (mag(U));\n    }\n"
        "}\n")


def add_to_control_dict(text: str, turbulent: bool = True) -> str:
    """Function Objects an ein controlDict anhängen (vorhandenen ``functions``-Block ersetzen)."""
    i = text.find("\nfunctions")
    if i >= 0:
        text = text[:i] + "\n"
    return text.rstrip() + "\n" + function_objects(turbulent)


def _read_dat(folder: Path) -> tuple[np.ndarray, list[str], np.ndarray] | None:
    """Alle Startzeit-Unterordner eines Function Objects zusammenfügen (auch nach „Fortsetzen“)."""
    if not folder.exists():
        return None
    files = []
    for d in folder.iterdir():
        try:
            t0 = float(d.name)
        except ValueError:
            continue
        files += [(t0, f) for f in sorted(d.glob("*.dat"))]
    if not files:
        return None
    header, rows = None, {}
    for _t0, f in sorted(files):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("#"):
                if "Time" in line:
                    header = line.lstrip("#").split()
                continue
            parts = line.split()
            if not parts:
                continue
            try:
                vals = [float(x.strip("()")) for x in parts]
            except ValueError:
                continue
            rows[vals[0]] = vals[1:]           # spätere Startzeiten überschreiben (Fortsetzen)
    if not rows or header is None:
        return None
    its = np.array(sorted(rows))
    n = min(len(r) for r in rows.values())
    data = np.array([rows[t][:n] for t in its])
    return its, header[1:1 + n], data


def _col(dat, name: str) -> np.ndarray | None:
    if dat is None:
        return None
    its, header, data = dat
    for i, h in enumerate(header):
        if h.replace(" ", "") == name:
            return data[:, i]
    return None


def histories(case_dir: Path, density: float, inlet_area: float | None = None,
              outlet_area: float | None = None) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Verläufe aller iterativen Zielgrößen eines Fluidfalls: Schlüssel → (Iterationen, Werte)."""
    pp = Path(case_dir) / "postProcessing"
    din = _read_dat(pp / f"{FO_PREFIX}inlet")
    dout = _read_dat(pp / f"{FO_PREFIX}outlet")
    fin = _read_dat(pp / f"{FO_PREFIX}inlet_flow")
    fout = _read_dat(pp / f"{FO_PREFIX}outlet_flow")
    vol = _read_dat(pp / f"{FO_PREFIX}volume")
    vmax = _read_dat(pp / f"{FO_PREFIX}volmax")
    out: dict[str, tuple[np.ndarray, np.ndarray]] = {}

    def common(a, b):
        ia, ib = a[0], b[0]
        it = np.intersect1d(ia, ib)
        return it, np.searchsorted(ia, it), np.searchsorted(ib, it)

    if din is not None and dout is not None:
        it, ia, ib = common(din, dout)
        p_in, p_out = _col(din, "areaAverage(p)"), _col(dout, "areaAverage(p)")
        t_in, t_out = _col(din, "areaAverage(total(p))"), _col(dout, "areaAverage(total(p))")
        if p_in is not None and p_out is not None:
            out["dp_static"] = (it, (p_in[ia] - p_out[ib]) * density)
            out["p_in"] = (din[0], p_in * density)
        win, wout = _read_dat(pp / f"{FO_PREFIX}inlet_pt"), _read_dat(pp / f"{FO_PREFIX}outlet_pt")
        w_in, w_out = _col(win, "weightedAverage(total(p))"), _col(wout, "weightedAverage(total(p))")
        if w_in is not None and w_out is not None:
            # massenstromgewichtet (Läufe ab dieser Version); ältere Läufe: flächengemittelt
            din, t_in, t_out = win, w_in, w_out
            it, ia, ib = common(win, wout)
        if t_in is not None and t_out is not None:
            out["dp_total"] = (it, (t_in[ia] - t_out[ib]) * density)
            out["p_total_in"] = (din[0], t_in * density)
    if fin is not None and inlet_area:
        q = _col(fin, "sum(phi)")
        if q is not None:
            out["v_in"] = (fin[0], np.abs(q) / inlet_area)
    if fout is not None:
        q = _col(fout, "sum(phi)")
        if q is not None:
            out["flow_out"] = (fout[0], np.abs(q) * 3600.0)
            if outlet_area:
                out["v_out"] = (fout[0], np.abs(q) / outlet_area)
    if vol is not None:
        for key, col in (("v_mean", "volAverage(mag(U))"), ("k_mean", "volAverage(k)")):
            c = _col(vol, col)
            if c is not None:
                out[key] = (vol[0], c)
    if vmax is not None:
        c = _col(vmax, "max(mag(U))")
        if c is not None:
            out["v_max"] = (vmax[0], c)
    return out


def variation(values: np.ndarray, iterations: np.ndarray, window: int) -> float:
    """Relative Schwankung (max − min)/|Mittelwert| in den letzten ``window`` Iterationen; ∞ wenn zu kurz."""
    if len(values) < 3 or iterations[-1] - iterations[0] < window:
        return math.inf
    sel = iterations >= iterations[-1] - window
    v = values[sel]
    mean = abs(float(np.mean(v)))
    spread = float(np.max(v) - np.min(v))
    if mean < 1e-12:
        return 0.0 if spread < 1e-12 else math.inf
    return spread / mean


def mean_variation(values: np.ndarray, iterations: np.ndarray, window: int) -> float:
    """Drift des Mittelwerts im Analysefenster: Fenster in drei Drittel teilen,
    (größtes − kleinstes Drittel-Mittel)/|Mittelwert|; ∞ wenn zu kurz.
    Erfasst Läufe, deren Werte um einen festen Mittelwert schwingen (z. B. Ablösewirbel)."""
    if len(values) < 9 or iterations[-1] - iterations[0] < window:
        return math.inf
    v = values[iterations >= iterations[-1] - window]
    if len(v) < 9:
        return math.inf
    mean = abs(float(np.mean(v)))
    means = [float(np.mean(t)) for t in np.array_split(v, 3)]
    drift = max(means) - min(means)
    if mean < 1e-12:
        return 0.0 if drift < 1e-12 else math.inf
    return drift / mean


# Mittelwert-Kriterium: Schwingung um einen festen Mittelwert gilt als konvergiert, solange die
# Spannweite nicht größer als dieses Vielfache der Toleranz ist (sonst echte Instabilität)
MEAN_SPREAD_FACTOR = 5.0


def analysis_window(iterations: float) -> int:
    """Analysefenster: 20 % der bisherigen Iterationen, mindestens 50, höchstens 300."""
    return int(min(max(0.2 * iterations, 50), 300))


def evaluate(goals: list[ChtGoal], hist: dict, min_iterations: int = 100,
             include_final: bool = False, window: int = 0) -> tuple[bool, dict]:
    """(alle Konvergenzziele erfüllt, je Ziel {value, variation, converged}).
    ``include_final``: auch Größen bewerten, die sonst nur Endwerte sind (z. B. Temperaturen im
    OpenFOAM-CHT-Löser), sofern ein Verlauf vorliegt. ``window``: festes Analysefenster in
    Iterationen; 0 = :func:`analysis_window`."""
    state, all_ok, any_conv = {}, True, False
    for g in goals:
        if g.key not in hist or (not g.iterative and not include_final):
            continue
        its, vals = hist[g.key]
        if len(its) == 0:
            continue
        w = window or analysis_window(its[-1])
        var = variation(vals, its, w)
        mvar = mean_variation(vals, its, w)
        # 1) Schwankung im Fenster klein  oder  2) Mittelwert stabil bei begrenzter Schwingung
        by_spread = var <= g.tolerance
        by_mean = not by_spread and mvar <= g.tolerance and var <= MEAN_SPREAD_FACTOR * g.tolerance
        ok = (by_spread or by_mean) and its[-1] >= min_iterations
        sel = its >= its[-1] - w
        state[g.name] = {"value": float(vals[-1]), "variation": var if math.isfinite(var) else None,
                         "converged": bool(ok), "window": w,
                         "mean_variation": mvar if math.isfinite(mvar) else None,
                         "criterion": ("Mittelwert" if by_mean else "Schwankung") if ok else None,
                         "mean": float(np.mean(vals[sel])),           # gemittelt im Analysefenster
                         "min": float(np.min(vals[sel])), "max": float(np.max(vals[sel])),
                         **({"fixed_window": window} if window else {})}
        if g.convergence:
            any_conv = True
            all_ok &= ok
    return (any_conv and all_ok), state


def all_converged(goals: list[ChtGoal], hists: dict[str, dict], min_iterations: int = 100,
                  window: int = 0) -> bool:
    """Ob jedes Fluid mit Konvergenzzielen diese erfüllt (``hists``: Verläufe je Fluid). Ohne ein einziges
    angekreuztes Ziel: False, sonst wäre die Rechnung beim ersten Prüfen „fertig“."""
    checked = [n for n in hists if any(g.fluid == n and g.convergence for g in goals)]
    return bool(checked) and all(
        evaluate([g for g in goals if g.fluid == n], hists[n], min_iterations, True, window)[0] for n in checked)


# Größen, die der OpenFOAM-CHT-Lauf während der Rechnung liefert (core.cht_workflow.of_cht_histories)
OPENFOAM_CHT_QUANTITIES = ("dp_static", "dp_total", "v_max", "v_mean", "k_mean", "t_out", "heat_flow",
                           "force_drag", "force_lift")


def stops_run(goal: ChtGoal, solver: str, has_openings: bool = False) -> bool:
    """Ob „für Konvergenz“ bei diesem Ziel etwas bewirkt: nur Größen mit Verlauf während der Rechnung."""
    if solver != "openfoam":
        return goal.iterative and not goal.opening
    if goal.opening:
        return goal.quantity in OPENING_QUANTITIES
    return goal.quantity in OPENFOAM_CHT_QUANTITIES or (goal.quantity == "flow_out" and has_openings)


def summarize(goals: list[ChtGoal], hist: dict, window: int = 0) -> list[dict]:
    """Zielgrößen mit Endwert, Mittel im Analysefenster, Schwankung, Konvergenz und Verlauf."""
    _ok, state = evaluate(goals, hist, include_final=True, window=window)
    out = []
    for g in goals:
        label, unit, iterative = QUANTITIES[g.quantity]
        st = state.get(g.name) or {}
        h = hist.get(g.key)
        if g.opening:
            label = f"{OPENING_QUANTITIES.get(g.quantity, label)} – {g.opening}"
        out.append({"name": g.name, "fluid": g.fluid, "quantity": g.quantity, "label": label, "unit": unit,
                    **({"opening": g.opening} if g.opening else {}),
                    "convergence": g.convergence, "tolerance": g.tolerance, "iterative": True if h else iterative,
                    "value": st.get("value"), "mean": st.get("mean"), "min": st.get("min"), "max": st.get("max"),
                    "window": st.get("window"), "variation": st.get("variation"), "converged": st.get("converged"),
                    "mean_variation": st.get("mean_variation"), "criterion": st.get("criterion"),
                    **({"fixed_window": st["fixed_window"]} if st.get("fixed_window") else {}),
                    "history": list(decimate(*h)) if h else None})
    return out


def write_summary(case_dir: Path, goals: list[ChtGoal], hist: dict) -> list[dict]:
    """Zielgrößen eines Einzelfluid-Laufs als ``zielgroessen.json`` im Laufordner."""
    import json

    data = summarize(goals, hist)
    (Path(case_dir) / "zielgroessen.json").write_text(json.dumps(data, indent=2, ensure_ascii=False),
                                                     encoding="utf-8", newline="\n")
    return data


def decimate(its: np.ndarray, vals: np.ndarray, n: int = 400) -> tuple[list, list]:
    """Verlauf auf höchstens ``n`` Punkte ausdünnen (für die Zusammenfassung)."""
    if len(its) <= n:
        return [float(x) for x in its], [float(x) for x in vals]
    idx = np.unique(np.linspace(0, len(its) - 1, n).astype(int))
    return [float(x) for x in its[idx]], [float(x) for x in vals[idx]]


__all__ = ["ChtGoal", "QUANTITIES", "default_goals", "function_objects", "add_to_control_dict", "histories",
           "evaluate", "variation", "mean_variation", "analysis_window", "decimate"]
