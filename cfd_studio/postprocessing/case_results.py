"""Geometrieunabhängige Auswertung: Volumenströme, Massenbilanz, Druckverlust.

Der Druckverlust wird als Differenz des **massenstromgewichteten
Totaldrucks** p_t = p + ½ρ|U|² zwischen allen Einlass- und allen
Auslassflächen bestimmt. Das ist die für Verlustbeiwerte maßgebliche
Größe; der flächengemittelte statische Druck wird zusätzlich ausgegeben.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from cfd_studio.physics.models import PipeSetup
from cfd_studio.solver import foam_io
from cfd_studio.solver.case_generator import PATCH_INLET, PATCH_OUTLET


@dataclass(frozen=True)
class FlowBalance:
    flow_rate_inlet: float        # m³/s
    flow_rate_outlet: float       # m³/s
    mass_imbalance: float         # relativ
    p_static_inlet: float         # kinematisch, flächengemittelt
    p_static_outlet: float
    p_total_inlet: float          # kinematisch, massenstromgewichtet
    p_total_outlet: float
    max_velocity: float
    inlet_area: float


def _values(field: foam_io.FoamField, name: str, owner_vals: np.ndarray, faces, mesh) -> np.ndarray:
    try:
        v = field.patch_value(name)
    except KeyError:  # zeroGradient ohne gespeicherten Wert
        return owner_vals[mesh.owner[faces]]
    if isinstance(v, np.ndarray):
        return v
    return np.broadcast_to(np.asarray(v, dtype=float), owner_vals[mesh.owner[faces]].shape).copy()


def flow_balance(case_dir: Path, time_dir: Path | None = None) -> FlowBalance:
    case_dir = Path(case_dir)
    tdir = Path(time_dir) if time_dir else foam_io.latest_time_dir(case_dir)
    mesh = foam_io.read_polymesh(case_dir)
    _, areas = foam_io.face_geometry(mesh)
    p_f = foam_io.read_field(tdir / "p")
    u_f = foam_io.read_field(tdir / "U")
    phi_f = foam_io.read_field(tdir / "phi")
    p_cells = np.asarray(p_f.internal, dtype=float)
    u_cells = np.asarray(u_f.internal, dtype=float)
    if u_cells.ndim == 1:  # gleichförmiges Feld (sollte nach einer Rechnung nicht vorkommen)
        u_cells = np.broadcast_to(u_cells, (mesh.n_cells, 3))

    def state(name: str):
        start, n = mesh.patches[name]
        faces = np.arange(start, start + n)
        phi = np.asarray(phi_f.patch_value(name), dtype=float)
        p = _values(p_f, name, p_cells, faces, mesh)
        u = _values(u_f, name, u_cells, faces, mesh)
        a = np.linalg.norm(areas[faces], axis=1)
        pt = p + 0.5 * np.sum(u * u, axis=1)
        w = np.abs(phi)
        return float(phi.sum()), float(np.sum(p * a) / a.sum()), float(np.sum(pt * w) / w.sum()), float(a.sum())

    q_in, p_in, pt_in, a_in = state(PATCH_INLET)
    q_out, p_out, pt_out, _ = state(PATCH_OUTLET)
    q_in = -q_in
    return FlowBalance(
        flow_rate_inlet=q_in, flow_rate_outlet=q_out, mass_imbalance=(q_in - q_out) / q_in,
        p_static_inlet=p_in, p_static_outlet=p_out, p_total_inlet=pt_in, p_total_outlet=pt_out,
        max_velocity=float(np.max(np.linalg.norm(u_cells, axis=1))), inlet_area=a_in,
    )


@dataclass(frozen=True)
class OpeningResult:
    """Ergebnis je Öffnung (STEP-Fläche) – z. B. Aufteilung in Verteilern."""

    face: int                     # Flächennummer der STEP-Datei
    role: str                     # inlet | outlet
    flow_rate: float              # m³/s, positiv in Strömungsrichtung
    share: float                  # Anteil am Gesamtvolumenstrom der Rolle
    p_static: float               # Pa, flächengemittelt
    p_total: float                # Pa, massenstromgewichtet
    mean_velocity: float          # m/s
    temperature: float | None = None   # °C, massenstromgewichtet (nur mit Wärmeübertragung)


def assign_openings(mesh: foam_io.PolyMesh, face_centres: np.ndarray, patch: str,
                    openings: dict[int, tuple[str, tuple[float, float, float]]], role: str
                    ) -> tuple[np.ndarray, list[int], np.ndarray]:
    """Flächen eines Patches den STEP-Öffnungen derselben Rolle zuordnen
    (nächster Flächenschwerpunkt). Liefert (Flächenindizes, Flächennummern,
    Index der Öffnung je Fläche)."""
    tags = [t for t, (r, _) in openings.items() if r == role]
    if not tags or patch not in mesh.patches:
        return np.array([], dtype=int), tags, np.array([], dtype=int)
    start, n = mesh.patches[patch]
    faces = np.arange(start, start + n)
    refs = np.array([openings[t][1] for t in tags])
    nearest = np.argmin(np.linalg.norm(face_centres[faces][:, None, :] - refs[None, :, :], axis=2), axis=1)
    return faces, tags, nearest


def opening_results(case_dir: Path, openings: dict[int, tuple[str, tuple[float, float, float]]],
                    density: float) -> tuple[OpeningResult, ...]:
    """Patchflächen den STEP-Öffnungen zuordnen (nächster Flächenschwerpunkt
    derselben Rolle) und je Öffnung auswerten.

    ``openings``: Flächennummer → (Rolle, Schwerpunkt in m).
    """
    case_dir = Path(case_dir)
    tdir = foam_io.latest_time_dir(case_dir)
    mesh = foam_io.read_polymesh(case_dir)
    centres, areas = foam_io.face_geometry(mesh)
    p_f = foam_io.read_field(tdir / "p")
    u_f = foam_io.read_field(tdir / "U")
    phi_f = foam_io.read_field(tdir / "phi")
    p_cells = np.asarray(p_f.internal, dtype=float)
    u_cells = np.asarray(u_f.internal, dtype=float)
    t_f = foam_io.read_field(tdir / "T") if (tdir / "T").exists() else None
    out = []
    for role, patch in (("inlet", PATCH_INLET), ("outlet", PATCH_OUTLET)):
        faces, tags, nearest = assign_openings(mesh, centres, patch, openings, role)
        if not tags or len(faces) == 0:
            continue
        temp = None
        if t_f is not None:
            temp = _values(t_f, patch, np.asarray(t_f.internal, dtype=float), faces, mesh)
        phi = np.asarray(phi_f.patch_value(patch), dtype=float)
        p = _values(p_f, patch, p_cells, faces, mesh)
        u = _values(u_f, patch, u_cells, faces, mesh)
        a = np.linalg.norm(areas[faces], axis=1)
        pt = p + 0.5 * np.sum(u * u, axis=1)
        total = abs(phi.sum())
        for k, tag in enumerate(tags):
            sel = nearest == k
            if not sel.any():
                continue
            q = abs(float(phi[sel].sum()))
            w = np.abs(phi[sel])
            out.append(OpeningResult(
                face=tag, role=role, flow_rate=q, share=q / total if total else 0.0,
                p_static=float(np.sum(p[sel] * a[sel]) / a[sel].sum()) * density,
                p_total=float(np.sum(pt[sel] * w) / max(w.sum(), 1e-300)) * density,
                mean_velocity=q / float(a[sel].sum()),
                temperature=None if temp is None else float(np.sum(temp[sel] * w) / max(w.sum(), 1e-300)),
            ))
    return tuple(out)


@dataclass(frozen=True)
class GeneralResults:
    reynolds: float
    flow_rate_inlet: float
    flow_rate_outlet: float
    mass_flow: float
    mass_imbalance: float
    mean_velocity_inlet: float
    max_velocity: float
    pressure_drop_static: float   # Pa
    pressure_drop_total: float    # Pa
    zeta_total: float             # Δp_t / (½ρŪ_Einlass²)
    reference_diameter: float     # m
    openings: tuple[OpeningResult, ...] = ()

    def to_dict(self) -> dict:
        return asdict(self)


def evaluate_case(case_dir: Path, setup: PipeSetup,
                  openings: dict[int, tuple[str, tuple[float, float, float]]] | None = None) -> GeneralResults:
    b = flow_balance(case_dir)
    per_opening = opening_results(case_dir, openings, setup.fluid.density) if openings else ()
    rho = setup.fluid.density
    u_in = b.flow_rate_inlet / b.inlet_area
    dp_t = (b.p_total_inlet - b.p_total_outlet) * rho
    return GeneralResults(
        # aus dem Ergebnis, nicht aus der Vorgabe (bei Druckvorgabe nur geschätzt)
        reynolds=u_in * setup.diameter / setup.fluid.kinematic_viscosity,
        flow_rate_inlet=b.flow_rate_inlet,
        flow_rate_outlet=b.flow_rate_outlet,
        mass_flow=b.flow_rate_inlet * rho,
        mass_imbalance=b.mass_imbalance,
        mean_velocity_inlet=u_in,
        max_velocity=b.max_velocity,
        pressure_drop_static=(b.p_static_inlet - b.p_static_outlet) * rho,
        pressure_drop_total=dp_t,
        zeta_total=dp_t / (0.5 * rho * u_in**2),
        reference_diameter=setup.diameter,
        openings=per_opening,
    )


GOAL_TOLERANCE = 0.01   # Zielgröße gilt als stabil bei < 1 % Schwankung


@dataclass(frozen=True)
class GoalHistory:
    """Verlauf der Zielgröße Totaldruckverlust über die gespeicherten Zwischenstände."""

    iterations: tuple[float, ...]
    pressure_drop: tuple[float, ...]   # Pa

    @property
    def variation(self) -> float:
        """(max − min) / |Mittelwert| der letzten Werte; ∞ wenn zu wenige."""
        if len(self.pressure_drop) < 3:
            return float("inf")
        v = np.array(self.pressure_drop[-3:])
        mean = abs(v.mean())
        return float((v.max() - v.min()) / mean) if mean > 0 else float("inf")

    @property
    def stable(self) -> bool:
        return self.variation < GOAL_TOLERANCE


def goal_history(case_dir: Path, density: float) -> GoalHistory:
    times = [(t, d) for t, d in foam_io.time_directories(Path(case_dir)) if t > 0 and (d / "phi").exists()]
    its, dps = [], []
    for t, d in times:
        b = flow_balance(case_dir, d)
        its.append(t)
        dps.append((b.p_total_inlet - b.p_total_outlet) * density)
    return GoalHistory(tuple(its), tuple(dps))


def energy_rows(e: dict) -> list[tuple[str, str]]:
    """Tabellenzeilen zur Wärmeübertragung (aus ``ValidationReport.energy``)."""
    rows = []
    thermal = e.get("thermal")
    th = None
    if thermal:
        from cfd_studio.physics.thermal import ThermalSettings

        th = ThermalSettings.from_dict(thermal)
        rows.append(("Thermische Randbedingung", th.describe()))
        if th.inlet_temperatures:
            rows.append(("Mischtemperatur der Einlässe (massenstromgewichtet)", f"{e['inlet_temperature']:.2f} °C"))
    adiabatic = th is not None and not th.transfers_heat
    rows += [
        ("Austrittstemperatur (massenstromgemittelt)", f"{e['outlet_temperature']:.2f} °C"),
        ("Temperaturänderung", f"{round(e['outlet_temperature'] - e['inlet_temperature'], 2) + 0.0:+.2f} K"),
    ]
    if not adiabatic:   # bei adiabater Wand (reine Mischung) gibt es keinen Wärmeübergang
        rows += [
            ("Wärmestrom Wand → Fluid", _watt(e["heat_flow"])),
            ("Wandtemperatur (innen) mittel / max.",
             f"{e['wall_temperature_mean']:.2f} / {e['wall_temperature_max']:.2f} °C"),
            ("Wärmeübergangskoeffizient h (mittel)", f"{e['heat_transfer_coefficient']:.4g} W/(m²·K)"),
            ("Nusselt-Zahl (bez. Einlassdurchmesser)", f"{e['nusselt']:.4g}"),
            ("Bezugstemperaturdifferenz", e.get("method", "–")),
            ("Wärmeübertragende Wandfläche", f"{e['wall_area'] * 1e4:.4g} cm²"),
        ]
    else:
        rows.append(("Fluidtemperatur min. / max.", f"{e['temperature_min']:.2f} / {e['temperature_max']:.2f} °C"))
    faces = e.get("wall_faces") or []
    if len(faces) > 1 and not adiabatic:
        for f in faces:
            rows.append((f"Wandfläche F{f['face']}",
                         f"Q = {_watt(f['heat_flow'])} · T_Wand = {f['wall_temperature']:.2f} °C · "
                         f"A = {f['area'] * 1e4:.4g} cm²"))
    rows.append(("Energiebilanzfehler", f"{abs(e['balance_error']):.2e}"))
    return rows


def _watt(q: float) -> str:
    return f"{q / 1000:.4g} kW" if abs(q) >= 1000 else f"{q:.4g} W"
