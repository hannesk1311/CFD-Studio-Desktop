"""Reine Strömung ohne Festkörper: Die Energierechnung läuft durch, statt eine Grenzfläche zu verlangen."""

import numpy as np
import pytest

from cfd_studio.physics.materials import water
from cfd_studio.physics.thermal import ThermalSettings
from cfd_studio.solver import foam_io
from cfd_studio.solver.cht_case import ChtFluidSetup, ChtSetup, ChtSolidSetup, ChtWallCondition
from cfd_studio.solver.cht_energy import solve_cht
from cfd_studio.solver.heat_exchanger import RegionInput
from cfd_studio.tests.test_energy import _channel


@pytest.fixture
def region(tmp_path):
    foam_io._MESH_CACHE.clear()
    return RegionInput("wasser", _channel(tmp_path / "wasser", u=0.01), water(20),
                       ThermalSettings(inlet_temperature=20, wall_mode="adiabatic"), False, 1.0)


def test_adiabatic_flow_keeps_the_inlet_temperature(region):
    res = solve_cht([region], [])
    w = res.fluids["wasser"]
    assert w.outlet_temperature == pytest.approx(20.0, abs=1e-6)
    assert w.heat_flow == pytest.approx(0.0, abs=1e-3)
    assert not res.solids and not res.interfaces
    t = np.asarray(foam_io.read_field(region.case_dir / "100" / "T").internal)
    assert t == pytest.approx(20.0, abs=1e-6)


def test_wall_condition_on_the_fluid_heats_the_flow(region):
    wall = ChtWallCondition("Heizung", ["fluid:wasser"], kind="heat_flow", heat_flow=500.0)
    res = solve_cht([region], [], walls=[wall])
    w = res.fluids["wasser"]
    assert w.heat_flow == pytest.approx(500.0, rel=1e-3)
    assert w.outlet_temperature > 20.0
    assert abs(w.balance_error) < 1e-6


def test_isothermal_only_without_any_heat_input():
    f = ChtFluidSetup("fluid1", "wasser", "liquid", "a", "b", "volume_flow", 0.002, 20.0)
    assert ChtSetup([f], [], 0.006).isothermal()
    assert not ChtSetup([f], [ChtSolidSetup("rohr", "steel", ["body1"])], 0.006).isothermal()
    wall = ChtWallCondition("Heizung", ["fluid:wasser"], kind="heat_flow", heat_flow=500.0)
    assert not ChtSetup([f], [], 0.006, walls=[wall]).isothermal()
    assert not ChtSetup([f], [], 0.006, radiation="P1").isothermal()


def test_no_heat_balance_without_heat(tmp_path, monkeypatch):
    """m·c_p·ΔT ist hier nur Rundungsrauschen; gegen den Wandwärmestrom null wären das immer 100 % Abweichung."""
    from cfd_studio.core import cht_workflow as wf

    monkeypatch.setattr(wf, "_wall_heat_now", lambda *a: 0.0)
    f = ChtFluidSetup("fluid1", "wasser", "liquid", "a", "b", "volume_flow", 0.002, 20.0)
    hists = {"wasser": {"heat_flow": (np.array([10.0]), np.array([0.4]))}}
    assert wf.heat_balance_error(tmp_path, ChtSetup([f], [], 0.006), hists) is None
    wall = ChtWallCondition("Heizung", ["fluid:wasser"], kind="heat_flow", heat_flow=500.0)
    assert wf.heat_balance_error(tmp_path, ChtSetup([f], [], 0.006, walls=[wall]), hists) == pytest.approx(1.0)
