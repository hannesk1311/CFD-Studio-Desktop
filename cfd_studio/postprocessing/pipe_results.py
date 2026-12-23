"""Auswertung eines berechneten Rohrfalls und Vergleich mit Referenzlösungen.

Wichtig: Inkompressibles OpenFOAM rechnet mit kinematischem Druck p/ρ
(m²/s²). Alle hier ausgegebenen Drücke sind mit ρ in Pa umgerechnet.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from cfd_studio.physics.models import PipeSetup, TurbulenceModel
from cfd_studio.postprocessing import calculations as calc
from cfd_studio.solver import foam_io
from cfd_studio.solver.case_generator import PATCH_INLET, PATCH_OUTLET


@dataclass(frozen=True)
class PipeResults:
    reynolds: float
    flow_rate_inlet: float          # m³/s
    flow_rate_outlet: float         # m³/s
    mass_flow: float                # kg/s
    mass_imbalance: float           # relativ
    mean_velocity: float            # m/s
    max_velocity: float             # m/s
    pressure_drop_total: float      # Pa, Einlass (flächengemittelt) – Auslass
    pressure_gradient: float        # Pa/m, im ausgebildeten Bereich
    developed_region: tuple[float, float]  # z-Bereich der Gradientenbestimmung
    fully_developed: bool           # Bereich liegt hinter der Einlauflänge
    reference_method: str
    reference_gradient: float       # Pa/m
    gradient_deviation: float       # relativ (CFD/Ref − 1)
    friction_factor: float
    reference_friction_factor: float

    def to_dict(self) -> dict:
        return asdict(self)


def _patch_faces(mesh: foam_io.PolyMesh, patch: str) -> np.ndarray:
    start, n = mesh.patches[patch]
    return np.arange(start, start + n)


def _patch_scalar(field: foam_io.FoamField, mesh, patch: str, owner_values: np.ndarray) -> np.ndarray:
    faces = _patch_faces(mesh, patch)
    try:
        val = field.patch_value(patch)
    except KeyError:  # z. B. zeroGradient ohne gespeicherten Wert
        return owner_values[mesh.owner[faces]]
    if isinstance(val, np.ndarray):
        return val
    return np.full(len(faces), float(val))


def evaluate_pipe_case(case_dir: Path, setup: PipeSetup) -> PipeResults:
    case_dir = Path(case_dir)
    tdir = foam_io.latest_time_dir(case_dir)
    mesh = foam_io.read_polymesh(case_dir)
    centres, volumes = foam_io.cell_geometry(mesh)
    _, face_areas = foam_io.face_geometry(mesh)
    rho = setup.fluid.density

    p_field = foam_io.read_field(tdir / "p")
    p = np.asarray(p_field.internal, dtype=float) * rho
    u = np.asarray(foam_io.read_field(tdir / "U").internal, dtype=float)
    phi = foam_io.read_field(tdir / "phi")

    q_in = -float(np.sum(phi.patch_value(PATCH_INLET)))
    q_out = float(np.sum(phi.patch_value(PATCH_OUTLET)))
    imbalance = (q_in - q_out) / q_in

    # Flächengemittelter Druck an Ein- und Auslass
    def area_avg(patch: str) -> float:
        faces = _patch_faces(mesh, patch)
        vals = _patch_scalar(p_field, mesh, patch, p / rho) * rho
        mag = np.linalg.norm(face_areas[faces], axis=1)
        return float(np.sum(vals * mag) / np.sum(mag))

    dp_total = area_avg(PATCH_INLET) - area_avg(PATCH_OUTLET)

    # Volumengemittelter Druck je axialer Zellschicht
    L, D = setup.length, setup.diameter
    nz = setup.mesh.n_axial
    layer = np.clip((centres[:, 2] / L * nz).astype(int), 0, nz - 1)
    vol_sum = np.bincount(layer, weights=volumes, minlength=nz)
    p_layer = np.bincount(layer, weights=p * volumes, minlength=nz) / vol_sum
    z_layer = (np.arange(nz) + 0.5) * L / nz

    re = setup.reynolds
    le = calc.entrance_length(re, D)
    z_end = L - 1.0 * D
    z_start = le + D
    fully_developed = z_start < z_end - 2.0 * D
    if not fully_developed:  # Notlösung: hintere Rohrhälfte
        z_start = 0.5 * L
    mask = (z_layer >= z_start) & (z_layer <= z_end)
    if mask.sum() < 3:
        mask = z_layer >= 0.5 * L
    slope = float(np.polyfit(z_layer[mask], p_layer[mask], 1)[0])
    gradient = -slope

    u_mean = setup.mean_velocity
    laminar = setup.resolved_turbulence is TurbulenceModel.LAMINAR
    if laminar:
        method = "Hagen-Poiseuille"
        ref_gradient = calc.pressure_drop_hagen_poiseuille(
            setup.fluid.dynamic_viscosity, 1.0, setup.flow_rate, D
        )
        f_ref = calc.friction_factor_laminar(re)
    else:
        rel = setup.wall_roughness / D
        method = "Darcy-Weisbach/Colebrook (glatt)" if rel == 0 else f"Darcy-Weisbach/Colebrook (k/D = {rel:.2g})"
        f_ref = calc.friction_factor_colebrook(re, rel)
        ref_gradient = calc.pressure_drop_darcy(f_ref, 1.0, D, rho, u_mean)
    f_cfd = gradient * D / (0.5 * rho * u_mean**2)

    return PipeResults(
        reynolds=re,
        flow_rate_inlet=q_in,
        flow_rate_outlet=q_out,
        mass_flow=q_in * rho,
        mass_imbalance=imbalance,
        mean_velocity=q_in / calc.pipe_area(D),
        max_velocity=float(np.max(np.linalg.norm(u, axis=1))),
        pressure_drop_total=dp_total,
        pressure_gradient=gradient,
        developed_region=(float(z_layer[mask][0]), float(z_layer[mask][-1])),
        fully_developed=fully_developed,
        reference_method=method,
        reference_gradient=ref_gradient,
        gradient_deviation=gradient / ref_gradient - 1.0,
        friction_factor=f_cfd,
        reference_friction_factor=f_ref,
    )
