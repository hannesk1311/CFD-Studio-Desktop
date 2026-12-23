"""Auswertung eines Rohrbogens: Totaldruckverlust und Bogenverlustbeiwert.

Weil sich das Geschwindigkeitsprofil zwischen Ein- und Auslass ändert,
wird der Verlust über den **massenstromgewichteten Totaldruck**
p_t = p + ½ρ|U|² bestimmt (nicht über den statischen Druck allein).

Bogenverlustbeiwert:
    K_Bogen = Δp_t / (½ρŪ²) − f·(L_Zulauf + L_Nachlauf)/D

Die Reibung der geraden Stücke wird mit dem Colebrook-Reibungsbeiwert
abgezogen. K_Bogen enthält damit die Reibung entlang der Bogenlänge und die
Zusatzverluste durch die Sekundärströmung – wie die Korrelation von
Rennels & Hudson.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from cfd_studio.geometry.test_models import BendGeometry
from cfd_studio.physics.models import PipeSetup
from cfd_studio.postprocessing import calculations as calc
from cfd_studio.postprocessing.case_results import flow_balance


@dataclass(frozen=True)
class BendResults:
    reynolds: float
    flow_rate_inlet: float
    flow_rate_outlet: float
    mass_imbalance: float
    mean_velocity: float
    max_velocity: float
    pressure_drop_static: float     # Pa, flächengemittelt
    pressure_drop_total: float      # Pa, massenstromgewichteter Totaldruck
    zeta_total: float               # Δp_t / (½ρŪ²)
    friction_factor: float          # Colebrook
    k_bend: float                   # Bogenverlustbeiwert (CFD)
    k_reference: float              # Rennels & Hudson
    k_idelchik: float
    deviation: float                # K_CFD / K_Ref − 1

    def to_dict(self) -> dict:
        return asdict(self)


def evaluate_bend_case(case_dir: Path, setup: PipeSetup, geometry: BendGeometry) -> BendResults:
    b = flow_balance(case_dir)
    rho = setup.fluid.density
    q_in, q_out = b.flow_rate_inlet, b.flow_rate_outlet
    pt_in, pt_out = b.p_total_inlet, b.p_total_outlet

    u_mean = setup.mean_velocity
    dyn = 0.5 * rho * u_mean**2
    dp_t = (pt_in - pt_out) * rho
    re = setup.reynolds
    f = calc.friction_factor(re)
    k_bend = dp_t / dyn - f * (geometry.inlet_length + geometry.outlet_length) / geometry.diameter
    ratio = geometry.bend_radius / geometry.diameter
    k_ref = calc.bend_loss_rennels_hudson(re, ratio, geometry.angle_deg)
    return BendResults(
        reynolds=re,
        flow_rate_inlet=q_in,
        flow_rate_outlet=q_out,
        mass_imbalance=b.mass_imbalance,
        mean_velocity=q_in / calc.pipe_area(geometry.diameter),
        max_velocity=b.max_velocity,
        pressure_drop_static=(b.p_static_inlet - b.p_static_outlet) * rho,
        pressure_drop_total=dp_t,
        zeta_total=dp_t / dyn,
        friction_factor=f,
        k_bend=k_bend,
        k_reference=k_ref,
        k_idelchik=calc.bend_loss_idelchik(re, ratio, geometry.angle_deg),
        deviation=k_bend / k_ref - 1.0,
    )
