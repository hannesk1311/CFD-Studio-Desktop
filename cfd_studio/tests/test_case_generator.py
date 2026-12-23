import json

import pytest

from cfd_studio.physics.materials import WATER_20C
from cfd_studio.physics.models import PipeSetup, TurbulenceModel
from cfd_studio.solver.case_generator import (
    SETUP_FILE, Dialect, block_mesh_dict, read_case_setup, write_case,
)


@pytest.fixture
def laminar():
    return PipeSetup(diameter=0.01, length=0.8, fluid=WATER_20C, inlet_velocity=0.1)


@pytest.fixture
def turbulent():
    return PipeSetup(diameter=0.05, length=2.0, fluid=WATER_20C, volumetric_flow_rate=2e-3,
                     turbulence=TurbulenceModel.K_OMEGA_SST)


def test_esi_laminar_case_files(tmp_path, laminar):
    write_case(laminar, tmp_path / "c", Dialect.ESI)
    c = tmp_path / "c"
    assert (c / "constant" / "transportProperties").exists()
    assert "simulationType  laminar;" in (c / "constant" / "turbulenceProperties").read_text()
    assert "application     simpleFoam;" in (c / "system" / "controlDict").read_text()
    assert sorted(p.name for p in (c / "0").iterdir()) == ["U", "p"]


def test_foundation_turbulent_case_files(tmp_path, turbulent):
    write_case(turbulent, tmp_path / "c", Dialect.FOUNDATION)
    c = tmp_path / "c"
    ctrl = (c / "system" / "controlDict").read_text()
    assert "foamRun" in ctrl and "incompressibleFluid" in ctrl
    assert "viscosityModel  constant;" in (c / "constant" / "physicalProperties").read_text()
    mt = (c / "constant" / "momentumTransport").read_text()
    assert "model           kOmegaSST;" in mt
    assert sorted(p.name for p in (c / "0").iterdir()) == ["U", "k", "nut", "omega", "p"]
    assert "flowRateInletVelocity" in (c / "0" / "U").read_text()


def test_block_mesh_topology(laminar):
    text = block_mesh_dict(laminar)
    assert text.count("hex (") == 5
    assert text.count("arc ") == 8
    for patch in ("inlet", "outlet", "wall"):
        assert f"    {patch}\n" in text


def test_setup_is_stored_reproducibly(tmp_path, turbulent):
    write_case(turbulent, tmp_path / "c", Dialect.FOUNDATION)
    meta = json.loads((tmp_path / "c" / SETUP_FILE).read_text(encoding="utf-8"))
    assert meta["dialect"] == "foundation"
    setup, dialect = read_case_setup(tmp_path / "c")
    assert setup == turbulent and dialect is Dialect.FOUNDATION


def test_refuses_to_overwrite_foreign_directory(tmp_path, laminar):
    (tmp_path / "foreign").mkdir()
    (tmp_path / "foreign" / "important.txt").write_text("x")
    with pytest.raises(FileExistsError):
        write_case(laminar, tmp_path / "foreign")


def test_rewrite_switches_field_set(tmp_path, laminar, turbulent):
    write_case(turbulent, tmp_path / "c")
    write_case(laminar, tmp_path / "c")
    assert sorted(p.name for p in (tmp_path / "c" / "0").iterdir()) == ["U", "p"]


def test_pressure_and_flow_rate_inlets(laminar):
    from cfd_studio.solver.case_generator import field_files

    files = field_files(laminar, axial=False, inlet_total_pressure=laminar.fluid.density)
    assert "type            totalPressure;" in files["p"]
    assert "p0              uniform 1;" in files["p"]         # kinematisch: Δp/ρ
    assert "pressureInletOutletVelocity" in files["U"]
    files = field_files(laminar, axial=False, inlet_flow_rate=2e-3)
    assert "flowRateInletVelocity" in files["U"] and "volumetricFlowRate constant 0.002;" in files["U"]
    assert "inletOutlet" in files["U"]                          # Auslass ohne Rückströmung


def test_robust_solver_settings(turbulent):
    from cfd_studio.solver.case_generator import fv_solution

    fast, robust = fv_solution(turbulent), fv_solution(turbulent, robust=True)
    assert "consistent      yes;" in fast and "fields" not in fast
    assert "consistent      no;" in robust
    assert "p               0.3;" in robust and "U               0.7;" in robust


def test_k_epsilon_case_files(tmp_path):
    from cfd_studio.physics.materials import WATER_20C
    from cfd_studio.physics.models import PipeSetup, TurbulenceModel
    from cfd_studio.solver.case_generator import fv_schemes, fv_solution, write_case

    s = PipeSetup(diameter=0.05, length=2.0, fluid=WATER_20C, inlet_velocity=1.0,
                  turbulence=TurbulenceModel.K_EPSILON)
    write_case(s, tmp_path / "c")
    assert sorted(p.name for p in (tmp_path / "c" / "0").iterdir()) == ["U", "epsilon", "k", "nut", "p"]
    eps = (tmp_path / "c" / "0" / "epsilon").read_text()
    assert "epsilonWallFunction" in eps and "turbulentMixingLengthDissipationRateInlet" in eps
    assert "realizableKE" in (tmp_path / "c" / "constant" / "turbulenceProperties").read_text()
    assert "div(phi,epsilon)" in fv_schemes(s) and '"(U|k|epsilon)"' in fv_solution(s)
    assert "omega" not in fv_schemes(s)


def test_rough_wall_function(turbulent):
    from dataclasses import replace

    from cfd_studio.physics.models import check_flow
    from cfd_studio.solver.case_generator import field_files

    rough = replace(turbulent, wall_roughness=1e-4)
    nut = field_files(rough, axial=False)["nut"]
    assert "nutkRoughWallFunction" in nut and "Ks              uniform 0.0001;" in nut
    assert "nutUSpaldingWallFunction" in field_files(turbulent, axial=False)["nut"]
    codes = {i.code for i in check_flow(rough, first_layer=5e-5)}
    assert {"roughness", "roughness_layer", "roughness_transitional"} <= codes    # k_s⁺ ≈ 5
    fully = replace(turbulent, wall_roughness=5e-4)                                  # k_s⁺ ≈ 30
    assert "roughness_transitional" not in {i.code for i in check_flow(fully)}
    assert type(rough).from_dict(rough.to_dict()) == rough
    with pytest.raises(ValueError):
        replace(turbulent, wall_roughness=-1.0)
