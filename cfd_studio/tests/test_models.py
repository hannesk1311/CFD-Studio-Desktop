import pytest

from cfd_studio.physics.materials import AIR_20C, WATER_20C, Fluid, get_fluid
from cfd_studio.physics.models import (
    PipeMesh, PipeSetup, Severity, TurbulenceModel, check_pipe_setup, has_errors,
)


def codes(issues):
    return {i.code for i in issues}


def test_fluid_validation_and_library():
    with pytest.raises(ValueError):
        Fluid("x", density=0, dynamic_viscosity=1e-3)
    assert get_fluid("water_20C").kinematic_viscosity == pytest.approx(1.004e-6, rel=1e-3)
    with pytest.raises(KeyError):
        get_fluid("unobtainium")


def test_exactly_one_inlet_quantity_required():
    with pytest.raises(ValueError):
        PipeSetup(diameter=0.01, length=1, fluid=WATER_20C)
    with pytest.raises(ValueError):
        PipeSetup(diameter=0.01, length=1, fluid=WATER_20C, inlet_velocity=1, volumetric_flow_rate=1e-4)


def test_flow_rate_and_velocity_consistent():
    s = PipeSetup(diameter=0.02, length=1, fluid=WATER_20C, volumetric_flow_rate=3.14159265e-4)
    assert s.mean_velocity == pytest.approx(1.0, rel=1e-6)


def test_auto_turbulence_selection():
    lam = PipeSetup(diameter=0.01, length=1, fluid=WATER_20C, inlet_velocity=0.1)
    turb = PipeSetup(diameter=0.05, length=3, fluid=WATER_20C, inlet_velocity=1.0)
    assert lam.resolved_turbulence is TurbulenceModel.LAMINAR
    assert turb.resolved_turbulence is TurbulenceModel.K_OMEGA_SST


def test_laminar_at_high_reynolds_is_blocked():
    s = PipeSetup(diameter=0.05, length=3, fluid=WATER_20C, inlet_velocity=1.0,
                  turbulence=TurbulenceModel.LAMINAR)
    issues = check_pipe_setup(s)
    assert "laminar_at_high_re" in codes(issues)
    assert has_errors(issues)


def test_turbulence_model_at_low_reynolds_warns():
    s = PipeSetup(diameter=0.01, length=1, fluid=WATER_20C, inlet_velocity=0.1,
                  turbulence=TurbulenceModel.K_OMEGA_SST)
    assert "turbulent_at_low_re" in codes(check_pipe_setup(s))


def test_transitional_warning():
    s = PipeSetup(diameter=0.01, length=2, fluid=WATER_20C, inlet_velocity=0.3)
    assert 2300 < s.reynolds < 4000
    assert "transitional" in codes(check_pipe_setup(s))


def test_short_pipe_warning():
    s = PipeSetup(diameter=0.01, length=0.2, fluid=WATER_20C, inlet_velocity=0.1)
    assert "short_pipe" in codes(check_pipe_setup(s))


def test_high_speed_gas_blocked():
    s = PipeSetup(diameter=0.05, length=5, fluid=AIR_20C, inlet_velocity=150.0)
    assert has_errors(check_pipe_setup(s))


def test_setup_dict_roundtrip():
    s = PipeSetup(diameter=0.03, length=2, fluid=WATER_20C, volumetric_flow_rate=1e-3,
                  turbulence=TurbulenceModel.K_OMEGA_SST, mesh=PipeMesh(n_core=6))
    assert PipeSetup.from_dict(s.to_dict()) == s


def test_mesh_refinement_and_cell_count():
    m = PipeMesh(n_core=10, n_radial=10, n_axial=100)
    assert m.cell_count == (100 + 400) * 100
    r = m.refined(2.0)
    assert (r.n_core, r.n_radial, r.n_axial) == (20, 20, 200)


def test_wall_cell_height_sums_to_span():
    m = PipeMesh(n_radial=8, wall_grading=4.0, core_fraction=0.5)
    radius = 1.0
    h0 = m.wall_cell_height(radius)
    ratio = 4.0 ** (1 / 7)
    assert sum(h0 * ratio**i for i in range(8)) == pytest.approx(0.5)


def test_info_issues_are_not_errors():
    s = PipeSetup(diameter=0.01, length=1, fluid=WATER_20C, inlet_velocity=0.1)
    issues = check_pipe_setup(s)
    assert all(i.severity is not Severity.ERROR for i in issues)


# ------------------------------------------------------------ Stoffwerte
from cfd_studio.physics.materials import air, water  # noqa: E402
from cfd_studio.physics.models import FlowSettings, check_flow  # noqa: E402


@pytest.mark.parametrize("t, rho, mu", [
    (20.0, 998.21, 1.0016e-3),   # IAPWS
    (80.0, 971.79, 0.3544e-3),
])
def test_water_properties(t, rho, mu):
    w = water(t)
    assert w.density == pytest.approx(rho, rel=1e-3)
    assert w.dynamic_viscosity == pytest.approx(mu, rel=0.02)
    assert not w.is_gas
    with pytest.raises(ValueError):
        water(120)


def test_air_properties():
    a = air(20.0)
    assert a.density == pytest.approx(1.204, rel=1e-3)
    assert a.dynamic_viscosity == pytest.approx(1.81e-5, rel=0.01)
    assert a.speed_of_sound == pytest.approx(343.2, rel=1e-3)
    hot = air(150.0, 3e5)
    assert hot.density == pytest.approx(3e5 / (287.05 * 423.15), rel=1e-9)
    assert hot.is_gas and hot.pressure == 3e5


def test_fluid_dict_roundtrip_keeps_gas_data():
    a = air(60, 2e5)
    assert Fluid.from_dict(a.to_dict()) == a
    old = {"name": "Alt", "density": 1000, "dynamic_viscosity": 1e-3}  # Format ohne neue Felder
    assert Fluid.from_dict(old).kind == "liquid"


@pytest.mark.parametrize("u, code, severity", [
    (10.0, "mach", Severity.INFO), (75.0, "compressible", Severity.WARNING),
    (120.0, "compressible", Severity.ERROR),
])
def test_mach_check(u, code, severity):
    setup = FlowSettings(fluid=air(20), inlet_value=u).to_setup(0.05, 0.05**2 * 3.14159 / 4, 1.0)
    found = {i.code: i.severity for i in check_flow(setup)}
    assert found[code] is severity


def test_no_mach_check_for_liquids():
    setup = FlowSettings(fluid=water(20), inlet_value=50.0).to_setup(0.05, 0.002, 1.0)
    assert not {"mach", "compressible"} & {i.code for i in check_flow(setup)}


@pytest.mark.parametrize("kind, value, expected", [
    ("velocity", 1.5, 1.5),
    ("flow_rate", 2e-3, 2e-3 / 0.002),
    ("mass_flow", 1.996, 1.996 / (998.2336 * 0.002)),
    ("pressure", 998.2336, 1.0),          # Δp = ρ·u² → u = 1 m/s (Schätzung)
])
def test_inlet_kinds_mean_velocity(kind, value, expected):
    f = FlowSettings(fluid=water(20), inlet_kind=kind, inlet_value=value)
    assert f.mean_velocity(0.002) == pytest.approx(expected, rel=1e-4)
    assert f.pressure_driven == (kind == "pressure")
    assert FlowSettings.from_dict(f.to_dict()) == f


def test_unknown_inlet_kind_rejected():
    with pytest.raises(ValueError):
        FlowSettings(inlet_kind="massflow")
