"""Voreinstellung der externen Strömung: Anströmung, Druckauslass, reibungsfreie Seitenflächen."""

from __future__ import annotations

from dataclasses import asdict

from cfd_studio.geometry.external import INLET, OUTLET, SIDES
from cfd_studio.solver.goals import ChtGoal
from cfd_studio.solver.cht_case import P_ATM, ChtOpening, ChtWallCondition, default_setup

FAR_FIELD = "Fernfeld (reibungsfrei)"


def external_setup(geo, velocity: float, temperature: float = 20.0, pressure: float = P_ATM) -> dict:
    """Setup (wie ``ChtSetup.to_dict``) für den zerlegten Berechnungsraum ``geo``: Luft mit ``velocity`` m/s."""
    if not velocity > 0:
        raise ValueError("Die Anströmgeschwindigkeit muss größer als 0 sein.")
    setup = default_setup(geo, cells_across=24, with_boundaries=False)
    fluid = setup.fluids[0]
    areas = {o.name: o.area for o in geo.fluids[0].openings}
    fluid.name, fluid.kind = "luft", "gas"
    fluid.inlet, fluid.outlet = INLET, OUTLET
    fluid.t_inlet, fluid.p_outlet, fluid.inlet_area = temperature, pressure, areas[INLET]
    fluid.flow_kind, fluid.flow_value = "velocity", velocity
    fluid.openings = [ChtOpening(INLET, "velocity", velocity, "in", temperature, area=areas[INLET]),
                      ChtOpening(OUTLET, "pressure", pressure, temperature=temperature, area=areas[OUTLET])]
    setup.walls = [ChtWallCondition(FAR_FIELD, [f"{fluid.key}__{n}" for n in SIDES], "adiabatic", slip=True)]
    setup.surface_level = 2
    setup.goals = [ChtGoal("Widerstand", "luft", "force_drag"),
                   ChtGoal("Auftrieb", "luft", "force_lift", convergence=False, tolerance=0.05),
                   ChtGoal("v_max", "luft", "v_max", convergence=False)]
    return asdict(setup) if not hasattr(setup, "to_dict") else setup.to_dict()
