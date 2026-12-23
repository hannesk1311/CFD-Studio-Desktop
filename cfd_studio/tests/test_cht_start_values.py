"""Temperaturgrenzen, eigene Starttemperaturen und Projektdateien der Baugruppe."""

import json
import re

import pytest

from cfd_studio.core import cht_templates as ct, cht_workflow as cw
from cfd_studio.solver import cht_case as cc


def _setup(**kw):
    f = cc.ChtFluidSetup("fluid1", "abgas", "gas", "a", "b", "mass_flow", 0.002, 300.0)
    w = cc.ChtFluidSetup("fluid2", "wasser", "liquid", "c", "d", "volume_flow", 1e-4, 60.0)
    return cc.ChtSetup([f, w], [cc.ChtSolidSetup("fest_steel", "steel", ["body1"])], 0.004, **kw)


def _wall(kind, **kw):
    return cc.ChtWallCondition("Wand", ["body1__aussen"], kind, **kw)


def test_limits_cover_inlets_only_by_default():
    lo, hi = cc.temperature_limits(_setup())
    assert lo == pytest.approx(60 + 273.15 - 5) and hi == pytest.approx(300 + 273.15 + 5)


@pytest.mark.parametrize("wall,lo_max,hi_min", [
    (_wall("temperature", temperature=450.0), None, 450 + 273.15),
    (_wall("temperature", temperature=5.0), 5 + 273.15, None),
    (_wall("convection", ambient=-20.0, htc=10.0), -20 + 273.15, None),
    (_wall("heat_flux", heat_flux=5000.0), None, 300 + 273.15 + 500),
    (_wall("heat_flow", heat_flow=-200.0), 60 + 273.15 - 50, None),
])
def test_limits_include_wall_conditions(wall, lo_max, hi_min):
    """limitTemperature darf die vorgegebene Wandtemperatur nicht abschneiden."""
    lo, hi = cc.temperature_limits(_setup(walls=[wall]))
    assert lo_max is None or lo <= lo_max
    assert hi_min is None or hi >= hi_min
    assert lo > 100


def test_limits_include_heat_sources_and_start_temperatures():
    assert cc.temperature_limits(_setup(heat_sources={"body1": 500.0}))[1] > 300 + 273.15 + 500
    lo, hi = cc.temperature_limits(_setup(t_start_fluid=10.0, t_start_solid=600.0))
    assert lo <= 283.15 and hi >= 873.15


def test_wall_without_targets_does_not_widen_limits():
    w = cc.ChtWallCondition("leer", [], "temperature", temperature=900.0)
    assert cc.temperature_limits(_setup(walls=[w])) == cc.temperature_limits(_setup())


def test_new_keys_only_written_when_used_and_unknown_keys_ignored():
    """Dateien ohne eigene Starttemperatur bleiben für ältere Programmstände lesbar."""
    d = _setup().to_dict()
    assert "t_start_fluid" not in d and "t_start_solid" not in d
    d = _setup(t_start_solid=80.0).to_dict()
    assert d["t_start_solid"] == 80.0
    d["kommt_spaeter"] = 1
    d["fluids"][0]["auch_neu"] = 2
    s = cc.ChtSetup.from_dict(d)
    assert s.t_start_solid == 80.0 and s.t_start_fluid is None and s.fluids[0].name == "abgas"


def _region(case, region, t="uniform 333.15"):
    d = case / "0" / region
    d.mkdir(parents=True)
    (d / "T").write_text("FoamFile\n{\n    class volScalarField;\n    object T;\n}\ndimensions [0 0 0 1 0 0 0];\n"
                         f"internalField   {t};\nboundaryField\n{{\n}}\n", encoding="utf-8")


def test_own_start_temperatures_replace_mapped_fields(tmp_path):
    setup = _setup(t_start_fluid=20.0, t_start_solid=150.0)
    for r in setup.region_names:
        _region(tmp_path, r, "nonuniform List<scalar>\n3\n(\n300\n310\n320\n)")
    msg = []
    cw.apply_start_temperatures(tmp_path, setup, msg.append)

    def internal(region):
        return re.search(r"internalField\s+(.*?);", (tmp_path / "0" / region / "T").read_text(encoding="utf-8"),
                         re.S).group(1)
    assert internal("abgas").startswith("uniform") and float(internal("abgas").split()[1]) == pytest.approx(293.15)
    assert float(internal("wasser").split()[1]) == pytest.approx(293.15)
    assert float(internal("fest_steel").split()[1]) == pytest.approx(423.15)
    assert "150" in "".join(msg)


def test_no_own_start_temperature_leaves_fields_untouched(tmp_path):
    setup = _setup()
    for r in setup.region_names:
        _region(tmp_path, r)
    before = {r: (tmp_path / "0" / r / "T").read_text(encoding="utf-8") for r in setup.region_names}
    cw.apply_start_temperatures(tmp_path, setup, lambda s: None)
    assert before == {r: (tmp_path / "0" / r / "T").read_text(encoding="utf-8") for r in setup.region_names}


def test_template_keeps_radiation_and_turbulence():
    setup = _setup(radiation="P1", wall_emissivity=0.3, gas_absorption=0.7, turbulence_model="kEpsilon",
                   t_start_solid=90.0)
    t = json.loads(json.dumps(ct.template_from_setup("X", setup, None, False)))
    t["solids"] = []
    out = ct.apply_template(t, None, False, base=_setup())
    assert (out.radiation, out.wall_emissivity, out.gas_absorption, out.turbulence_model, out.t_start_solid) == \
        ("P1", 0.3, 0.7, "kEpsilon", 90.0)


def test_periodic_drive_survives_temperature_limit(tmp_path):
    """Die treibende Kraft periodischer Fluide steht in derselben Datei wie die Temperaturgrenze."""
    from cfd_studio.tests.test_openfoam_options import _periodic_mesh

    setup = _setup()
    f = setup.fluids[0]
    f.periodic_pair, f.periodic_axis = (f.inlet, f.outlet), "y"
    setup.fluids, setup.solids = [f], []
    _periodic_mesh(tmp_path, setup, "cyclic")
    cc.write_region_cases(tmp_path, setup)
    txt = (tmp_path / "constant" / f.name / "fvOptions").read_text(encoding="utf-8")
    assert "meanVelocityForce" in txt and "limitTemperature" in txt
