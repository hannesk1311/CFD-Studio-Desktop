"""Wandarten wie in SolidWorks Flow: ideale (reibungsfreie), raue und bewegte Wand; feste Temperatur im Festkörper."""
import pytest

from cfd_studio.solver.cht_case import (ChtSetup, ChtSolidSetup, ChtWallCondition, setup_problems,
                                        temperature_limits, write_region_cases)
from cfd_studio.tests.test_cht_openings import bc, boundary, fluid

FLUID = {"fluid1__ein": "patch", "fluid1__aus": "patch", "fluid1__aussen": "wall", "fluid1_to_rohr": "mappedWall"}
SOLID = {"rohr_to_fluid1": "mappedWall", "body1__aussen": "wall"}


def case(tmp_path, name="c", walls=(), flow=0.2, model="kOmegaSST", **kw):
    setup = ChtSetup([fluid(flow_value=flow)], [ChtSolidSetup("rohr", "steel", ["body1"])], 0.002, n_processes=1,
                     walls=list(walls), turbulence_model=model, **kw)
    d = tmp_path / name
    boundary(d, patches=FLUID)
    boundary(d, "rohr", SOLID)
    write_region_cases(d, setup)
    return {p.relative_to(d).as_posix(): p.read_text() for p in d.rglob("*") if p.is_file()}


def wall(**kw):
    return ChtWallCondition("w", ["fluid:fluid1"], "adiabatic", **kw)


def test_ideal_wall_slips_and_is_adiabatic_outside(tmp_path):
    files = case(tmp_path, walls=[wall(slip=True)])
    for patch in ("fluid1__aussen", "fluid1_to_rohr"):
        assert "slip" in bc(files, "U", patch)
        assert "zeroGradient" in bc(files, "k", patch) and "zeroGradient" in bc(files, "omega", patch)
        assert "calculated" in bc(files, "nut", patch) and "calculated" in bc(files, "alphat", patch)
    assert "Coupled" in bc(files, "T", "fluid1_to_rohr")                  # Wärme läuft weiter durch die Wand
    assert "noSlip" in bc(case(tmp_path, "d"), "U", "fluid1__aussen")


def test_moving_wall(tmp_path):
    files = case(tmp_path, walls=[wall(velocity=[0.5, 0.0, 0.0])])
    assert "fixedValue" in bc(files, "U", "fluid1__aussen") and "(0.5 0 0)" in bc(files, "U", "fluid1__aussen")


def test_roughness_only_when_it_matters(tmp_path):
    rough = case(tmp_path, walls=[wall(roughness=500.0)], flow=2.0)
    nut = bc(rough, "nut", "fluid1__aussen")
    assert "nutURoughWallFunction" in nut and "0.0005" in nut
    smooth = case(tmp_path, "s", walls=[wall(roughness=0.5)], flow=2.0)       # hydraulisch glatt
    assert "nutUSpaldingWallFunction" in bc(smooth, "nut", "fluid1__aussen")


def test_problems_with_wall_types():
    def problems(**kw):
        setup_kw = {k: kw.pop(k) for k in ("turbulence_model", "solver") if k in kw}
        s = ChtSetup([fluid()], [], 0.002, walls=[wall(**kw)], **setup_kw)
        return " | ".join(setup_problems(s))

    assert problems(roughness=100.0) == ""
    assert "Rauheit" in problems(roughness=100.0, turbulence_model="SpalartAllmaras")
    assert "Rauheit" in problems(roughness=100.0, turbulence_model="laminar")
    assert "eigene Löser" in problems(slip=True, solver="own")
    assert problems(solver="own") == ""


def test_fixed_temperature_in_a_solid(tmp_path):
    files = case(tmp_path, fixed_temperatures={"body1": 150.0})
    fvo = files["constant/rohr/fvOptions"]
    assert "fixedTemperatureConstraint" in fvo and "423.15" in fvo
    setup = ChtSetup([fluid()], [ChtSolidSetup("rohr", "steel", ["body1"])], 0.002,
                     fixed_temperatures={"body1": 150.0})
    assert temperature_limits(setup)[1] >= 423.15
    assert ChtSetup.from_dict(setup.to_dict()).fixed_temperatures == {"body1": 150.0}
    assert "fixed_temperatures" not in ChtSetup([fluid()], [], 0.002).to_dict()


def test_part_with_fixed_temperature_gets_its_own_region():
    from cfd_studio.solver.cht_case import solid_groups

    groups = solid_groups(_Geo(), {"body1": "steel", "body2": "steel"}, [], fixed_temperatures={"body2": 80.0})
    assert sorted(len(g.bodies) for g in groups) == [1, 1]


class _Geo:
    class _B:
        def __init__(self, key):
            self.key, self.name = key, key

    bodies = [_B("body1"), _B("body2")]
    patches: dict = {}


def test_new_wall_fields_keep_old_files_readable():
    w = ChtSetup.from_dict({"fluids": [{"key": "fluid1", "name": "a", "kind": "liquid", "inlet": "x",
                                        "outlet": "y"}], "solids": [], "cell_size": 0.002,
                            "walls": [{"name": "w", "targets": ["fluid:a"]}]}).walls[0]
    assert (w.slip, w.roughness, w.velocity) == (False, 0.0, None)
