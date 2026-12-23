"""Lüfter mit Kennlinie und Lochplatte (Widerstand ζ) an Öffnungen."""
import re

import pytest

from cfd_studio.core.fan_curves import FAN_PRESETS, curve_problem, perforated_curve
from cfd_studio.solver.cht_case import ChtOpening, ChtSetup, setup_problems
from cfd_studio.tests.test_cht_openings import bc, setup_of, written

CURVE = [[0.0, 400.0], [2e-4, 250.0], [4e-4, 0.0]]


def test_fan_at_an_opening(tmp_path):
    files = written(tmp_path, "c", setup_of(ChtOpening("ein", "fan", 1e5, "in", area=4e-4, curve=CURVE),
                                            ChtOpening("aus", "pressure", 1e5)))
    p = bc(files, "p_rgh", "fluid1__ein")
    assert "fanPressure" in p and "direction in;" in p and "(0 400)" in p and "(0.0004 0)" in p
    assert "pressureInletOutletVelocity" in bc(files, "U", "fluid1__ein")


def test_perforated_plate_is_a_negative_curve(tmp_path):
    files = written(tmp_path, "c", setup_of(ChtOpening("ein", "mass_flow", 0.2, "in", area=4e-4),
                                            ChtOpening("aus", "pressure", 1e5, "out", area=4e-4, zeta=10.0)))
    p = bc(files, "p_rgh", "fluid1__aus")
    assert "fanPressure" in p and "direction out;" in p and "100000" in p
    pairs = [(float(a), float(b)) for a, b in re.findall(r"\(([\d.e+-]+) (-?[\d.e+-]+)\)", p.split("fanCurve")[1])]
    q, dp = pairs[5]
    assert dp == pytest.approx(-10.0 * 0.5 * 998.0 * (q / 4e-4) ** 2, rel=1e-6)
    assert max(q for q, _ in pairs) > 20 * 0.2 / 998.0                    # weit über den Betriebspunkt hinaus


def test_fan_and_plate_checks():
    def problems(*ops):
        return " | ".join(setup_problems(setup_of(*ops)))

    out = ChtOpening("aus", "pressure", 1e5)
    assert problems(ChtOpening("ein", "fan", 1e5, "in", area=4e-4, curve=CURVE), out) == ""   # Lüfter treibt
    assert "Kennlinie" in problems(ChtOpening("ein", "fan", 1e5, "in", curve=[[0, 100]]), out)
    assert "Widerstand" in problems(ChtOpening("ein", "mass_flow", 0.2, "in", zeta=2.0), out)
    s = setup_of(ChtOpening("ein", "fan", 1e5, "in", curve=CURVE), out)
    s.solver = "own"
    assert "eigene Löser" in " | ".join(setup_problems(s))
    assert not s.fluids[0].is_classic_pair()
    assert s.pressure_driven() == ["fluid1"]
    back = ChtSetup.from_dict(s.to_dict()).fluids[0].openings[0]
    assert (back.kind, back.curve) == ("fan", CURVE)


def test_presets_and_curve_checks():
    assert len(FAN_PRESETS) >= 4
    for name, curve in FAN_PRESETS.items():
        assert curve_problem(curve) == "", name
    assert curve_problem([[0, 10], [1e-3, 20], [5e-4, 0]])          # Volumenstrom nicht steigend
    assert perforated_curve(2.0, 998.0, 4e-4, 1e-3)[0] == [0.0, -0.0]
