"""Datensatz des Assistenten: jede Angabe kommt in der Berechnung an."""

import json
from types import SimpleNamespace as NS

import pytest

from cfd_studio.core import project_setup as ps
from cfd_studio.meshing.mesh_settings import GLOBAL_LEVELS, SnappySettings
from cfd_studio.physics.models import FlowSettings, TurbulenceModel
from cfd_studio.solver import cht_case as cc


def _geo():
    """Zwei Strömungsräume (Abgas, Wasser) und drei Bauteile, eines davon nicht gerechnet."""
    def space(key, names):
        return NS(key=key, volume=1e-4, openings=[NS(name=n, area=1e-4) for n in names])
    bodies = [NS(key="body1", name="Alu_Profil", point=(0, 0, 0), volume=1e-5),
              NS(key="body2", name="Mantel", point=(0, 0, 0), volume=1e-5),
              NS(key="body3", name="Schraube", point=None, volume=1e-7)]
    return NS(fluids=[space("fluid1", ["ABGAS_EIN", "ABGAS_AUS"]), space("fluid2", ["WASSER_EIN", "WASSER_AUS"])],
              bodies=bodies, bounds=(0, 0, 0, 0.1, 0.2, 0.5),
              patches={"body1__aussen": 0.1, "body2__aussen": 0.2, "fluid2__aussen": 0.01, "body3__aussen": 0.01})


HX = dict(heat_conduction=True, fluids=["fuel:natural_gas", "water"], default_fluid="fuel:natural_gas")


# ---------------------------------------------------------------- Einzelfluid
def test_single_fluid_everything_arrives():
    p = ps.ProjectSetup(fluids=["air"], default_fluid="air", flow_type="laminar", wall_kind="convection",
                        wall_htc=8.0, wall_ambient=-5.0, roughness_mm=0.05, pressure_gas=2.0, t_gas=80.0,
                        t_liquid=33.0)
    f = ps.to_flow(p)
    assert f.fluid.is_gas and f.fluid.temperature == 80.0 and f.fluid.pressure == pytest.approx(2e5)
    assert f.turbulence is TurbulenceModel.LAMINAR and f.wall_roughness == pytest.approx(5e-5)
    assert (f.thermal.wall_mode, f.thermal.external_htc, f.thermal.ambient_temperature,
            f.thermal.inlet_temperature) == ("convection", 8.0, -5.0, 80.0)
    assert ps.to_flow(ps.ProjectSetup()).thermal is None            # adiabat: kein Temperaturfeld


@pytest.mark.parametrize("kind,attr,value", [("temperature", "wall_temperature", 90.0),
                                             ("heat_flux", "wall_heat_flux", -500.0)])
def test_single_fluid_wall_kinds(kind, attr, value):
    f = ps.to_flow(ps.ProjectSetup(wall_kind=kind, **{attr: value}))
    assert f.thermal.wall_mode == kind and getattr(f.thermal, attr) == value


def test_single_fluid_only_changed_values_written():
    base = FlowSettings(inlet_kind="mass_flow", inlet_value=0.3, wall_roughness=1e-4)
    out = ps.to_flow(ps.ProjectSetup(flow_type="turbulent", roughness_mm=0.0, default_fluid="air", fluids=["air"]),
                     base, keys={"flow_type"})
    assert out.turbulence is TurbulenceModel.K_OMEGA_SST and out.wall_roughness == 1e-4
    assert out.fluid == base.fluid and out.inlet_value == 0.3


def test_database_fluid_and_unknown_fluid():
    key = "db:hydraulic_oil"
    f = ps.to_flow(ps.ProjectSetup(fluids=[key], default_fluid=key, t_liquid=50.0)).fluid
    assert "Hydraulik" in f.name and not f.is_gas and f.temperature == 50.0
    with pytest.raises(ValueError):
        ps.make_fluid("fuel:diesel", 300.0)
    with pytest.raises(ValueError):
        ps.make_fluid("db:gibtsnicht", 20.0)


@pytest.mark.parametrize("level", sorted(GLOBAL_LEVELS))
def test_resolution_single(level):
    s = ps.to_mesh(ps.ProjectSetup(level=level))
    assert s.global_level == level and s.gap_cells == 0
    s = ps.to_mesh(ps.ProjectSetup(level=level, min_gap_mm=1.0), diameter=0.05)
    assert s.gap_cells == ps.GAP_CELLS
    assert s.gap_max_level == 5 or s.cell_size_at(0.05, s.gap_max_level) <= 1e-3 / ps.GAP_CELLS


def test_resolution_keeps_local_meshes():
    from cfd_studio.meshing.mesh_settings import LocalRefinement

    r = LocalRefinement(kind="faces", faces=(3,), level=2)
    assert ps.to_mesh(ps.ProjectSetup(level=5), SnappySettings(refinements=(r,))).refinements == (r,)


def test_flow_roundtrip():
    p = ps.ProjectSetup(fluids=["air"], default_fluid="air", flow_type="turbulent", wall_kind="temperature",
                        wall_temperature=77.0, roughness_mm=0.05, pressure_gas=1.5, t_gas=60.0, level=4)
    q = ps.from_flow(ps.to_flow(p), ps.to_mesh(p))
    assert not q.changed(p)


# ------------------------------------------------------------------ Baugruppe
def test_assembly_everything_arrives():
    p = ps.ProjectSetup(**HX, radiation="P1", gravity="-z", condensation=True, air_ratio=1.0, solid="stainless",
                        flow_type="laminar", wall_kind="convection", wall_htc=7.0, wall_ambient=15.0,
                        pressure_gas=1.02, pressure_liquid=2.5, t_gas=320.0, t_liquid=55.0, own_start=True,
                        t_start_fluid=40.0, t_start_solid=45.0, level=5)
    geo = _geo()
    s = ps.to_cht(p, geo)
    gas, wat = s.fluids
    assert (gas.name, gas.kind, gas.fuel, gas.air_ratio, gas.t_inlet, gas.p_outlet) == \
        ("abgas", "gas", "natural_gas", 1.0, 320.0, pytest.approx(1.02e5))
    assert (wat.name, wat.kind, wat.t_inlet, wat.p_outlet) == ("wasser", "liquid", 55.0, pytest.approx(2.5e5))
    assert not gas.inlet and not gas.outlet and not wat.inlet and not wat.outlet     # Randbedingungen offen
    assert len(cc.setup_problems(s)) >= 2
    assert {b: x.material for x in s.solids for b in x.bodies} == {"body1": "aluminium", "body2": "stainless"}
    assert (s.radiation, s.gravity, s.condensation, s.turbulence_model) == ("P1", "-z", True, "laminar")
    w, = s.walls
    assert (w.kind, w.htc, w.ambient) == ("convection", 7.0, 15.0)
    assert set(w.targets) == {"body1__aussen", "body2__aussen", "fluid:wasser"}
    assert (s.t_start_fluid, s.t_start_solid) == (40.0, 45.0)
    assert s.cell_size == pytest.approx(0.2 / ps.CELLS_ACROSS[5])
    assert cc.ChtSetup.from_dict(json.loads(json.dumps(s.to_dict()))).to_dict() == s.to_dict()


def test_assembly_default_matches_previous_proposal():
    """Stufe 3 ohne Spaltweite: Grundzelle und Netzstufe wie der bisherige Vorschlag."""
    geo = _geo()
    s, old = ps.to_cht(ps.ProjectSetup(**HX), geo), cc.default_setup(geo, with_boundaries=False)
    assert s.cell_size == pytest.approx(old.cell_size) and s.surface_level == old.surface_level
    assert not s.walls and s.t_start_fluid is None and s.radiation == "off"


def test_assembly_fluid_choice():
    geo = _geo()
    s = ps.to_cht(ps.ProjectSetup(heat_conduction=True, fluids=["water"], default_fluid="water"), geo)
    assert [(f.kind, f.name) for f in s.fluids] == [("liquid", "wasser"), ("liquid", "wasser2")]
    assert s.fluids[0].flow_kind == "volume_flow"
    s = ps.to_cht(ps.ProjectSetup(heat_conduction=True, fluids=["db:glycol30", "db:helium"],
                                  default_fluid="db:glycol30"), geo)
    assert [f.medium for f in s.fluids] == ["helium", "glycol30"] and all(f.table for f in s.fluids)
    assert s.fluids[0].molar_mass == pytest.approx(4.0, abs=0.1)
    assert all(f.name.isascii() and f.name.isalnum() for f in s.fluids)


def test_assembly_without_aluminium_rule():
    s = ps.to_cht(ps.ProjectSetup(**HX, solid="copper", aluminium_by_name=False), _geo())
    assert [(x.material, x.bodies) for x in s.solids] == [("copper", ["body1", "body2"])]


def test_min_gap_refines_surfaces():
    geo = _geo()
    for gap in (3.0, 1.0):
        cell, level = ps.cell_sizes(ps.ProjectSetup(min_gap_mm=gap), geo)
        assert cell / 2 ** level <= gap / 1000 / ps.GAP_CELLS * 1.001
    cell, level = ps.cell_sizes(ps.ProjectSetup(min_gap_mm=0.01), geo)       # Grenze: nicht beliebig fein
    assert level == ps.MAX_SURFACE_LEVEL and cell >= 0.2 / 200 * 0.999


def test_general_settings_keep_individual_values():
    """Allgemeine Einstellungen schreiben nur Geändertes; im Baum gesetzte Werte bleiben."""
    geo = _geo()
    geo.bodies[2].point = (0, 0, 0)
    s = ps.to_cht(ps.ProjectSetup(**HX, wall_kind="convection"), geo)
    gas, wat = s.fluids
    wat.inlet, wat.t_inlet, wat.name = "WASSER_EIN", 61.0, "heizung"
    s.walls[0].targets = [t.replace("wasser", "heizung") for t in s.walls[0].targets]
    s.walls.append(cc.ChtWallCondition("Boden", ["body2__aussen"], "adiabatic"))
    s.solids = [cc.ChtSolidSetup("fest_brass", "brass", ["body1"]), cc.ChtSolidSetup("fest_steel", "steel", ["body2", "body3"])]
    cell = s.cell_size
    old = ps.from_cht(s, geo)
    new = ps.ProjectSetup.from_dict(old.to_dict())
    new.t_gas, new.t_liquid, new.wall_htc, new.solid, new.gravity = 250.0, 30.0, 12.0, "copper", "-y"
    out = ps.to_cht(new, geo, s, keys=new.changed(old))
    assert out.fluids[0].t_inlet == 250.0                       # Einlass noch offen: neue Vorbelegung
    assert out.fluids[1].t_inlet == 61.0 and out.fluids[1].name == "heizung"    # gesetzter Einlass bleibt
    assert [w.name for w in out.walls] == [ps.DEFAULT_WALL, "Boden"] and out.walls[0].htc == 12.0
    mats = {b: x.material for x in out.solids for b in x.bodies}
    assert mats == {"body1": "brass", "body2": "copper", "body3": "copper"}      # Messing war einzeln gewählt
    assert out.gravity == "-y" and out.cell_size == cell


def test_changed_fluid_keeps_wall_and_goal_references():
    from cfd_studio.solver.goals import ChtGoal

    geo = _geo()
    s = ps.to_cht(ps.ProjectSetup(**HX, wall_kind="convection"), geo)
    s.goals = [ChtGoal("dp", "wasser", "pressure_drop_total")]
    old = ps.from_cht(s, geo)
    new = ps.ProjectSetup.from_dict(old.to_dict())
    new.fluids = ["fuel:natural_gas", "db:glycol30"]
    out = ps.to_cht(new, geo, s, keys=new.changed(old))
    name = out.fluids[1].name
    assert name != "wasser" and out.fluids[0].name == "abgas"
    assert out.goals[0].fluid == name and f"fluid:{name}" in out.walls[0].targets


def test_cht_roundtrip():
    p = ps.ProjectSetup(**HX, radiation="P1", gravity="-z", condensation=True, air_ratio=1.0, solid="stainless",
                        wall_kind="temperature", wall_temperature=70.0, t_gas=320.0, own_start=True)
    q = ps.from_cht(ps.to_cht(p, _geo()), _geo())
    assert not q.changed(p)


# -------------------------------------------------------------------- Prüfung
def test_problems():
    assert ps.problems(ps.ProjectSetup()) == {}
    assert "fluids" in ps.problems(ps.ProjectSetup(fluids=[], default_fluid=""))
    assert "fluids" in ps.problems(ps.ProjectSetup(fluids=["fuel:diesel"], default_fluid="fuel:diesel"))
    assert "fluids" in ps.problems(ps.ProjectSetup(heat_conduction=True, condensation=True))
    assert "analysis" in ps.problems(ps.ProjectSetup(heat_conduction=True, radiation="P1"))
    assert "initial" in ps.problems(ps.ProjectSetup(t_liquid=140.0))
    assert ps.problems(ps.ProjectSetup(**HX, condensation=True, radiation="P1")) == {}


def test_unknown_keys_are_ignored_and_tree_complete():
    assert ps.ProjectSetup.from_dict({"level": 5, "spaeter": 1}).level == 5
    groups = dict(ps.fluid_tree())
    assert ("air", "Luft") in groups["Gase"] and ("water", "Wasser") in groups["Flüssigkeiten"]
    assert all(ps.is_gas(k) for k, _ in groups["Gase"] + groups["Abgas (Verbrennung)"])
    assert not any(ps.is_gas(k) for k, _ in groups["Flüssigkeiten"])
    assert "Abgas (Verbrennung)" not in dict(ps.fluid_tree(False))
    assert ps.default_temperature("fuel:diesel") == 300.0


def test_inspect_model(tmp_path):
    from pathlib import Path

    from cfd_studio.geometry.test_models import write_cht_test_assembly

    assert ps.inspect_model(write_cht_test_assembly(tmp_path / "a.step"))["kind"] == "assembly"
    bend = Path(ps.__file__).parents[1] / "examples" / "bogen_90grad_DN50.step"
    assert ps.inspect_model(bend)["kind"] == "single"
