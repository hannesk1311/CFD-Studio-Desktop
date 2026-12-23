"""Zwischenstände eines laufenden CHT-Laufs (ohne Qt, testbar).

Während der Rechnung schreiben die Strömungsfälle der Fluide (``<Lauf>/<Fluid>/``) regelmäßig
Zeitschritte (``monitor_interval``), die Energierechnung schreibt T in die Fluid- und Festkörperbereiche
(iterativ in jedem Durchgang). Dieses Modul findet den neuesten lesbaren Stand und die Zielgrößen-Verläufe,
ohne den Lauf zu stören: nur lesen, halbfertige Zeitschritte werden übersprungen."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from cfd_studio.solver.foam_io import time_directories

# so lange nach der letzten Änderung warten, bis ein Zeitschritt als vollständig geschrieben gilt
SETTLE_S = 2.0


@dataclass
class LiveState:
    """Neuester Zwischenstand eines Laufs."""
    fluid_dirs: list[Path] = field(default_factory=list)
    fluid_names: list[str] = field(default_factory=list)
    solid_dirs: list[Path] = field(default_factory=list)
    iteration: float = 0.0              # größter Zeitschritt der Fluide (stationär = Iteration)
    has_temperature: bool = False       # Energierechnung hat schon T geschrieben
    signature: tuple = ()               # ändert sich, sobald neue Daten vorliegen

    @property
    def empty(self) -> bool:
        return not self.fluid_dirs and not self.solid_dirs


def _latest(case: Path, now: float | None = None) -> Path | None:
    """Neuester Zeitschritt > 0 (zusammengeführt oder, bei Parallelrechnung, aus ``processor0``). Mit ``now``
    nur ein fertig geschriebener: ändert sich der neueste noch, gilt der davor."""
    for base in (case, case / "processor0"):
        if base.is_dir():
            times = [t for t in time_directories(base) if t[0] > 0]
            for _t, path in reversed(times):
                if now is None or _settled(path, now):
                    return path
            if times:
                return None
    return None


def _mtime(path: Path) -> float:
    """Jüngste Änderung im Ordner (oder der Datei)."""
    try:
        if path.is_file():
            return path.stat().st_mtime
        return max([path.stat().st_mtime] + [p.stat().st_mtime for p in path.iterdir()])
    except OSError:
        return 0.0


def _settled(path: Path, now: float) -> bool:
    return now - _mtime(path) >= SETTLE_S


def live_state(run_dir: Path, fluids: list[str], solids: list[str] = (), now: float | None = None) -> LiveState:
    """Lesbare Zwischenstände der Fluide und Festkörper eines laufenden Laufs.
    Ein Zeitschritt, der sich gerade noch ändert, wird ausgelassen (nächster Abruf)."""
    run_dir = Path(run_dir)
    now = time.time() if now is None else now
    st = LiveState()
    sig = []
    for name in fluids:
        case = run_dir / name
        latest = _latest(case, now)
        if latest is None:
            continue
        if not (case / "case.foam").exists():
            try:
                (case / "case.foam").touch()
            except OSError:
                continue
        st.fluid_dirs.append(case)
        st.fluid_names.append(name)
        st.iteration = max(st.iteration, float(latest.name))
        st.has_temperature |= (latest / "T").exists()
        sig.append((name, latest.name, round(_mtime(latest), 1)))
    for name in solids:
        t = run_dir / name / "0" / "T"
        if t.exists() and _settled(t, now):
            st.solid_dirs.append(run_dir / name)
            st.has_temperature = True
            sig.append((name, "0", round(_mtime(t), 1)))
    st.signature = tuple(sig)
    return st


def live_goals(run_dir: Path, setup, densities: dict[str, float] | None = None, openfoam: bool = False) -> list[dict]:
    """Zielgrößen-Verläufe bis zur aktuellen Iteration, im Format der Laufzusammenfassung
    (``goals.summarize``): Name, Einheit, Verlauf, Mittel, Konvergenz. ``densities``: Dichte je Fluid für
    die Umrechnung des kinematischen Drucks (sonst aus den Stoffwerten bei der Startschätzung)."""
    from cfd_studio.solver import goals as gl

    from cfd_studio.solver.equation_goals import with_equations

    run_dir = Path(run_dir)
    goal_list, equations = setup.active_goals(), getattr(setup, "equation_goals", None) or []
    if not goal_list:
        return []
    window = getattr(setup, "analysis_window", 0)
    out: list[dict] = []
    if openfoam:
        from cfd_studio.core.cht_workflow import of_cht_histories

        try:
            hists = of_cht_histories(run_dir, setup)
        except Exception:  # noqa: BLE001 – Datei wird gerade geschrieben
            return []
        for f in setup.fluids:
            h = hists.get(f.name)
            if h:
                out += gl.summarize([g for g in goal_list if g.fluid == f.name], h, window)
        return with_equations(out, equations)
    densities = dict(densities or {})
    for f in setup.fluids:
        sub = run_dir / f.name
        if not (sub / "postProcessing").is_dir():
            continue
        rho = densities.get(f.name) or start_density(setup, f)
        try:
            h = gl.histories(sub, rho)
        except Exception:  # noqa: BLE001
            continue
        mine = [g for g in goal_list if g.fluid == f.name]
        if h and mine:
            out += gl.summarize(mine, h, window)
    return with_equations(out, equations)


def live_convergence(run_dir: Path, fluids: list[str], goals: list[dict] | None = None) -> dict:
    """Residuen je Fluid bis jetzt (Format von ``cht_results.convergence_history``) und Δp_t-Verlauf aus den
    Zwischenständen der Zielgrößen, für den Reiter „Konvergenz“ während der Rechnung."""
    from cfd_studio.postprocessing.cht_results import convergence_history

    hist = convergence_history(Path(run_dir), {"fluids": {n: {} for n in fluids}})
    for g in goals or []:
        h = g.get("history")
        if g.get("quantity") == "dp_total" and h and g.get("fluid") in hist:
            hist[g["fluid"]]["goal_iterations"], hist[g["fluid"]]["goal_dp"] = list(h[0]), list(h[1])
    return {n: h for n, h in hist.items() if any(h["residuals"].values()) or h["goal_iterations"]}


def _clock(seconds: float) -> str:
    s = int(max(seconds, 0))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def monitor_text(goals: list[dict], iteration: float | None, elapsed: float | None) -> str:
    """Kurzer Rechenmonitor wie in SolidWorks Flow: Iteration, Laufzeit und je Zielgröße mit Konvergenz
    der Mittelwert im Analysefenster mit ✔/✘ und Schwankung."""
    per_fluid: dict[str, float] = {}             # Fluide iterieren unterschiedlich schnell (Zellzahl)
    for g in goals:
        if g.get("history") and g["history"][0] and not g.get("equation"):
            f = g.get("fluid") or ""
            per_fluid[f] = max(per_fluid.get(f, 0.0), float(g["history"][0][-1]))
    head = []
    if len(set(per_fluid.values())) > 1:
        head.append("Iteration " + ", ".join(f"{f} {v:g}" for f, v in per_fluid.items()))
    elif per_fluid or iteration:
        head.append(f"Iteration {max(per_fluid.values()) if per_fluid else iteration:g}")
    if elapsed is not None:
        head.append(f"Laufzeit {_clock(elapsed)}")
    parts = []
    for g in goals:
        v = g.get("mean") if g.get("mean") is not None else g.get("value")
        if v is None or not g.get("convergence"):
            continue
        prec = 4 if abs(v) < 1000 else 6
        mark = "✔" if g.get("converged") else "✘"
        var = g.get("variation")
        detail = ("Mittelwert stabil" if g.get("criterion") == "Mittelwert"
                  else f"±{var / 2 * 100:.1f} %" if var is not None else "Fenster läuft")
        parts.append(f"{g['name']} {v:.{prec}g} {g.get('unit', '')} {mark} ({detail})")
    n_ok = sum(1 for g in goals if g.get("convergence") and g.get("converged"))
    n_all = sum(1 for g in goals if g.get("convergence") and (g.get("mean") is not None or g.get("value") is not None))
    if n_all:
        head.append(f"Ziele konvergiert {n_ok}/{n_all}")
    return " · ".join(head) + ("\n" + "\n".join(parts) if parts else "")


def start_density(setup, f) -> float:
    """Dichte bei der Startschätzung der mittleren Temperatur (wie zu Beginn von ``run_cht``)."""
    from cfd_studio.core.cht_workflow import fluid_properties

    t_cold = min(g.t_inlet for g in setup.fluids)
    t_mean = f.t_mean if f.t_mean is not None else f.t_inlet if f.kind != "gas" else 0.5 * (f.t_inlet + t_cold)
    try:
        return float(fluid_properties(f, t_mean).density)
    except Exception:  # noqa: BLE001
        return 1000.0 if f.kind != "gas" else 1.0


__all__ = ["LiveState", "live_state", "live_goals", "start_density", "SETTLE_S"]
