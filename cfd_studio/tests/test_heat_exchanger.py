"""Gekoppelte Wärmeübertragung zwischen zwei synthetischen Kanälen mit gemeinsamer Trennwand."""

import numpy as np
import pytest

from cfd_studio.physics.materials import water
from cfd_studio.physics.thermal import ThermalSettings
from cfd_studio.solver import foam_io
from cfd_studio.solver.heat_exchanger import RegionInput, effectiveness_counterflow, solve_exchanger
from cfd_studio.tests.test_energy import N, _channel


def _shift_y(case, dy):
    path = case / "constant" / "polyMesh" / "points"
    text = path.read_text()
    head, body = text.split("(\n", 1)
    lines = []
    for line in body.splitlines():
        if line.startswith("(") and line.endswith(")"):
            x, y, z = map(float, line[1:-1].split())
            line = f"({x} {y + dy} {z})"
        lines.append(line)
    path.write_text(head + "(\n" + "\n".join(lines) + "\n")


@pytest.fixture
def pair(tmp_path):
    a = _channel(tmp_path / "a", u=0.01)
    b = _channel(tmp_path / "b", u=0.02)
    _shift_y(b, 1.002)                 # Trennwand 2 mm dick zwischen y = 1 und y = 1,002
    foam_io._MESH_CACHE.clear()
    return a, b


def _regions(a, b):
    return [RegionInput("warm", a, water(20), ThermalSettings(inlet_temperature=60, wall_mode="adiabatic"),
                        False, 1.0),
            RegionInput("kalt", b, water(20), ThermalSettings(inlet_temperature=10, wall_mode="adiabatic"),
                        False, 1.0)]


def test_exchanger_conserves_energy(pair):
    a, b = pair
    res = solve_exchanger(_regions(a, b), wall_conductivity=50.0, max_gap=0.01)
    warm, kalt = res.regions["warm"], res.regions["kalt"]
    assert warm.heat_flow == pytest.approx(-kalt.heat_flow, rel=1e-9)
    assert warm.heat_flow < 0 < kalt.heat_flow
    assert abs(warm.balance_error) < 1e-8 and abs(kalt.balance_error) < 1e-8
    assert 10 < kalt.outlet_temperature < warm.outlet_temperature < 60
    (itf,) = res.interfaces
    assert itf.area_a == pytest.approx(N) and itf.thickness == pytest.approx(0.002, rel=1e-6)
    assert res.hot == "warm" and res.cold == "kalt" and 0 < res.effectiveness < 1
    # schlecht leitende Wand: weniger Wärme
    weak = solve_exchanger(_regions(a, b), wall_conductivity=1e-4, max_gap=0.01)
    assert 0 < weak.regions["kalt"].heat_flow < 0.2 * kalt.heat_flow
    t = np.asarray(foam_io.read_field(b / "100" / "T").internal)
    assert t.min() >= 10 - 1e-9


def test_no_common_wall_is_reported(pair):
    a, b = pair
    with pytest.raises(ValueError, match="Trennwand"):
        solve_exchanger(_regions(a, b), wall_conductivity=50.0, max_gap=0.001)


def test_effectiveness_reference():
    assert effectiveness_counterflow(1.0, 1.0) == pytest.approx(0.5)
    assert effectiveness_counterflow(2.0, 0.0) == pytest.approx(1 - np.exp(-2.0))
