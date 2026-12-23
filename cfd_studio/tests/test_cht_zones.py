"""Poröse Medien aus Messpunkten und Innenlüfter."""
import numpy as np
import pytest

from cfd_studio.solver.cht_case import ChtSetup, porosity_files, setup_problems
from cfd_studio.solver.zones import fan_zone, fit_darcy_forchheimer, porous_coefficients
from cfd_studio.tests.test_cht_openings import fluid

RHO, MU = 998.0, 1e-3


def test_curve_fit_recovers_both_coefficients():
    d, f, t = 2e8, 300.0, 0.01
    curve = [[v, t * (MU * d * v + 0.5 * RHO * f * v * v)] for v in (0.1, 0.2, 0.4)]
    assert fit_darcy_forchheimer(curve, t, RHO, MU) == pytest.approx((d, f), rel=1e-6)
    d2, f2 = fit_darcy_forchheimer([[1.0, 100.0]], 0.01, RHO, MU)        # ein Punkt: nur ein Anteil
    assert min(d2, f2) == 0 and max(d2, f2) > 0
    with pytest.raises(ValueError):
        fit_darcy_forchheimer([[0.0, 10.0]], 0.01, RHO, MU)


def test_direction_and_unchanged_isotropic_zone():
    zone = {"zone": "z", "bounds": (0, 0, 0, 1, 1, 0.01), "zeta": 5.0, "thickness": 0.01}
    assert porosity_files([zone]) == porosity_files([zone], RHO, MU)
    assert "d   (0 0 0);" in porosity_files([zone])[1] and "f   (500 500 500);" in porosity_files([zone])[1]
    d, f = porous_coefficients({**zone, "direction": "y"}, RHO, MU)
    assert f == (500000.0, 500.0, 500000.0)


def test_fan_zone_text():
    actions, option = fan_zone({"name": "luefter_0", "axis": "x", "position": 0.15, "direction": 1,
                                "curve": [[0.0, 400.0], [4e-4, 0.0]]}, 0.004)
    assert "fanMomentumSource" in option and "flowDir         (1 0 0);" in option and "(0.0004 0)" in option
    assert "setsToFaceZone" in actions and "thickness       0.006;" in option
    assert np.isfinite(0.0)


def test_fan_and_media_checks():
    s = ChtSetup([fluid()], [], 0.002, internal_fans=[{"name": "L1", "fluid": "fluid1", "axis": "q", "curve": []}],
                 porous_media={"Filter": {"curve": [[0, 1]]}}, solver="own")
    text = " | ".join(setup_problems(s))
    assert "Achse" in text and "Kennlinie" in text and "Filter" in text and "eigene Löser" in text
    back = ChtSetup.from_dict(s.to_dict())
    assert back.internal_fans == s.internal_fans and back.porous_media == s.porous_media
    assert "internal_fans" not in ChtSetup([fluid()], [], 0.002).to_dict()


def test_internal_fan_drives_the_flow():
    from cfd_studio.solver.cht_case import ChtOpening
    from cfd_studio.tests.test_cht_openings import setup_of

    s = setup_of(ChtOpening("ein", "environment", 1e5), ChtOpening("aus", "pressure", 1e5))
    assert "treibt" in " | ".join(setup_problems(s))
    s.internal_fans = [{"name": "L", "fluid": "fluid1", "axis": "x", "position": 0.1, "curve": [[0, 10], [1e-3, 0]]}]
    assert setup_problems(s) == []


def test_porous_thickness_follows_the_flow_direction():
    from cfd_studio.core.cht_workflow import porous_zones

    class Geo:
        porous = [{"name": "Wabe", "bounds": (0.1, 0.0, 0.0, 0.3, 0.02, 0.02)}]      # länger als dick

    s = ChtSetup([fluid()], [], 0.002, porous_media={"Wabe": {"curve": [[1.0, 100.0]], "direction": "x"}})
    z = porous_zones(Geo(), s)[0]
    assert z["thickness"] == pytest.approx(0.2)
    s.porous_media["Wabe"].pop("direction")
    assert porous_zones(Geo(), s)[0]["thickness"] == pytest.approx(0.02)
