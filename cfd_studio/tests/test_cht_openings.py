"""Beliebig viele Öffnungen je Fluid (wie die Randbedingungen in SolidWorks Flow): Datenmodell, Prüfung, Falldateien.

Ohne OpenFOAM: die Fallschreiber brauchen vom Netz nur die Datei ``boundary``.
"""
from pathlib import Path

import pytest

from cfd_studio.solver.cht_case import (ChtFluidSetup, ChtOpening, ChtSetup, _control_dict, setup_problems,
                                        write_region_cases)

PATCHES = {"fluid1__ein": "patch", "fluid1__aus": "patch", "fluid1__aus2": "patch", "fluid1__aussen": "wall"}


def boundary(case: Path, region: str = "fluid1", patches: dict = PATCHES) -> None:
    d = case / "constant" / region / "polyMesh"
    d.mkdir(parents=True, exist_ok=True)
    body = "".join(f"    {n}\n    {{\n        type            {t};\n        nFaces          4;\n"
                   f"        startFace       {10 + 4 * i};\n    }}\n" for i, (n, t) in enumerate(patches.items()))
    (d / "boundary").write_text("FoamFile\n{\n    class polyBoundaryMesh;\n    object boundary;\n}\n"
                                f"{len(patches)}\n(\n{body})\n", encoding="utf-8")


def fluid(**kw) -> ChtFluidSetup:
    values = dict(key="fluid1", name="fluid1", kind="liquid", inlet="ein", outlet="aus", flow_value=0.2,
                  p_outlet=1e5, inlet_area=4e-4)
    values.update(kw)
    return ChtFluidSetup(**values)


def written(tmp_path: Path, name: str, setup: ChtSetup, patches: dict = PATCHES) -> dict[str, str]:
    case = tmp_path / name
    boundary(case, patches=patches)
    write_region_cases(case, setup)
    return {p.relative_to(case).as_posix(): p.read_text() for p in sorted(case.rglob("*")) if p.is_file()}


def bc(files: dict, field: str, patch: str) -> str:
    text = files[f"0/fluid1/{field}"]
    start = text.index(f"\n    {patch}\n    {{\n")
    return text[start:text.index("\n    }\n", start)]


def setup_of(*openings, **kw) -> ChtSetup:
    f = fluid(openings=list(openings) if openings else None, **kw)
    f.sync_main()
    return ChtSetup([f], [], 0.002, n_processes=1)


def test_classic_setup_yields_two_conditions():
    ein, aus = fluid().conditions()
    assert (ein.name, ein.kind, ein.value, ein.direction, ein.area) == ("ein", "mass_flow", 0.2, "in", 4e-4)
    assert (aus.name, aus.kind, aus.value) == ("aus", "pressure", 1e5)
    assert fluid().is_classic_pair()


def test_explicit_classic_pair_writes_the_same_files(tmp_path):
    old = written(tmp_path, "old", setup_of())
    new = written(tmp_path, "new", setup_of(ChtOpening("ein", "mass_flow", 0.2, "in", 20.0, area=4e-4),
                                            ChtOpening("aus", "pressure", 1e5, temperature=20.0)))
    assert new == old
    assert _control_dict(setup_of()) == _control_dict(setup_of(*fluid().conditions()))


def test_gas_from_the_material_database_writes_a_case(tmp_path):
    """War abgestürzt: für Datenbankgase fehlten die Dichtegrenzen."""
    gas = fluid(kind="gas", medium="nitrogen", molar_mass=28.0, cp=1040.0, viscosity=1.8e-5, conductivity=0.026)
    files = written(tmp_path, "c", ChtSetup([gas], [], 0.002, n_processes=1))
    assert "rhoMax" in files["system/fluid1/fvSolution"]


def test_unused_opening_becomes_a_wall(tmp_path):
    files = written(tmp_path, "c", setup_of())
    assert "fluid1__aus2\n    {\n        type            wall;" in files["constant/fluid1/polyMesh/boundary"]
    assert "noSlip" in bc(files, "U", "fluid1__aus2")


def test_environment_pressure_in_and_two_outlets(tmp_path):
    files = written(tmp_path, "c", setup_of(
        ChtOpening("ein", "environment", 100500.0, temperature=30.0, area=4e-4),
        ChtOpening("aus", "mass_flow", 0.1, "out", area=4e-4),
        ChtOpening("aus2", "pressure", 1e5, area=4e-4)))
    assert "totalPressure" in bc(files, "p_rgh", "fluid1__ein") and "100500" in bc(files, "p_rgh", "fluid1__ein")
    assert "pressureInletOutletVelocity" in bc(files, "U", "fluid1__ein")
    assert "turbulentIntensityKineticEnergyInlet" in bc(files, "k", "fluid1__ein")
    assert "turbulentMixingLengthFrequencyInlet" in bc(files, "omega", "fluid1__ein")
    assert "303.15" in bc(files, "T", "fluid1__ein")
    assert "flowRateOutletVelocity" in bc(files, "U", "fluid1__aus") and "0.1" in bc(files, "U", "fluid1__aus")
    assert "fixedFluxPressure" in bc(files, "p_rgh", "fluid1__aus")
    assert "fixedValue" in bc(files, "p_rgh", "fluid1__aus2")
    assert "pressureInletOutletVelocity" in bc(files, "U", "fluid1__aus2")
    assert "type            patch;" in files["constant/fluid1/polyMesh/boundary"]


def test_two_flow_inlets_keep_their_own_values(tmp_path):
    files = written(tmp_path, "c", setup_of(
        ChtOpening("ein", "volume_flow", 1e-4, "in", 60.0, area=4e-4),
        ChtOpening("aus2", "velocity", 0.3, "in", 10.0, area=4e-4),
        ChtOpening("aus", "pressure", 1e5, area=4e-4)))
    assert "volumetricFlowRate 0.0001" in bc(files, "U", "fluid1__ein") and "333.15" in bc(files, "T", "fluid1__ein")
    assert "surfaceNormalFixedValue" in bc(files, "U", "fluid1__aus2") and "-0.3" in bc(files, "U", "fluid1__aus2")
    assert "283.15" in bc(files, "T", "fluid1__aus2")
    assert "inletOutlet" in bc(files, "U", "fluid1__aus")          # einziger Druck bei festem Zulauf: Auslass


def test_main_pair_follows_the_list():
    f = fluid(openings=[ChtOpening("aus2", "pressure", 1e5, area=1e-4),
                        ChtOpening("ein", "total_pressure", 101000.0, temperature=80.0, area=2e-4)])
    f.sync_main()
    assert (f.inlet, f.outlet, f.t_inlet, f.p_outlet, f.inlet_area) == ("ein", "aus2", 80.0, 1e5, 2e-4)
    assert f.flow_kind == "volume_flow" and f.flow_value > 0      # Schätzwert aus der Druckdifferenz


def test_setup_problems_name_missing_conditions():
    def problems(*openings, **kw):
        return " | ".join(setup_problems(setup_of(*openings, **kw)))

    assert setup_problems(setup_of()) == []
    ein = ChtOpening("ein", "mass_flow", 0.2, "in", area=4e-4)
    assert "Druckbedingung" in problems(ein)
    assert "treibt" in problems(ChtOpening("ein", "pressure", 1e5), ChtOpening("aus", "pressure", 1e5))
    assert "zwei Bedingungen" in problems(ein, ChtOpening("ein", "pressure", 1e5))
    assert "größer als null" in problems(ChtOpening("ein", "mass_flow", 0.0), ChtOpening("aus", "pressure", 1e5))
    assert "Machzahl" in problems(ChtOpening("ein", "mach", 0.1), ChtOpening("aus", "pressure", 1e5))


def test_own_solver_refuses_more_than_the_classic_pair():
    s = setup_of(ChtOpening("ein", "environment", 101000.0), ChtOpening("aus", "pressure", 1e5))
    assert setup_problems(s) == []
    s.solver = "own"
    assert "eigene Löser" in " | ".join(setup_problems(s))


def test_openings_survive_saving_and_old_files_stay_unchanged():
    s = setup_of(ChtOpening("ein", "environment", 101000.0), ChtOpening("aus", "mass_flow", 0.1, "out"))
    back = ChtSetup.from_dict(s.to_dict())
    assert back.fluids[0].openings == s.fluids[0].openings
    assert "openings" not in setup_of().to_dict()["fluids"][0]
    assert ChtSetup.from_dict(setup_of().to_dict()).fluids[0].openings is None


def test_study_and_cases_change_the_opening_not_only_the_copy():
    """Studien, Vorlagen und Kommandozeile schreiben Werte am Fluid: sie müssen in der Öffnung ankommen."""
    from cfd_studio.core.cht_study import ChtStudy

    s = setup_of(ChtOpening("ein", "mass_flow", 0.2, "in", area=4e-4), ChtOpening("aus", "pressure", 1e5),
                 ChtOpening("aus2", "pressure", 1.01e5))
    study = ChtStudy(parameter="flow_value", fluid="fluid1", values=[360.0])
    changed = study.setup_for(s, 360.0).fluids[0]
    assert changed.flow_value == pytest.approx(0.1)
    assert next(o for o in changed.openings if o.name == "ein").value == pytest.approx(0.1)
    f = setup_of(*s.fluids[0].openings).fluids[0]
    f.set_main(p_outlet=2e5, t_inlet=70.0)
    assert sorted(o.value for o in f.openings if o.kind == "pressure") == pytest.approx([2e5, 2.01e5])
    assert next(o for o in f.openings if o.name == "ein").temperature == 70.0


def test_pressure_driven_flow_cannot_be_prescribed():
    f = setup_of(ChtOpening("ein", "environment", 101000.0, area=4e-4), ChtOpening("aus", "pressure", 1e5)).fluids[0]
    with pytest.raises(ValueError, match="Drücken"):
        f.set_main(flow_value=1.0)


def test_flow_estimate_uses_the_flow_outlet():
    f = setup_of(ChtOpening("ein", "environment", 1e5, area=4e-4),
                 ChtOpening("aus", "mass_flow", 0.15, "out", area=4e-4),
                 ChtOpening("aus2", "pressure", 1e5, area=4e-4)).fluids[0]
    assert (f.flow_kind, f.flow_value) == ("mass_flow", 0.15)
    assert (f.inlet, f.outlet) == ("ein", "aus2")


def test_equal_pressures_are_allowed_with_gravity():
    s = setup_of(ChtOpening("ein", "environment", 1e5), ChtOpening("aus", "environment", 1e5))
    assert "treibt" in " | ".join(setup_problems(s))
    s.gravity = "-z"
    assert setup_problems(s) == []


def test_temperature_limit_covers_every_opening(tmp_path):
    """War falsch: die Grenze kannte nur den Haupt-Einlass und hat eine kalte Zuströmung aufgeheizt."""
    files = written(tmp_path, "c", setup_of(
        ChtOpening("ein", "mass_flow", 0.1, "in", 60.0, area=4e-4),
        ChtOpening("aus2", "velocity", 0.25, "in", 10.0, area=4e-4),
        ChtOpening("aus", "pressure", 1e5, temperature=20.0)))
    assert "min 278.15;" in files["constant/fluid1/fvOptions"]
    assert "max 338.15;" in files["constant/fluid1/fvOptions"]


def test_mesh_with_a_single_region_moves_to_the_region_folder(tmp_path):
    from cfd_studio.core.cht_workflow import _single_region_mesh

    (tmp_path / "constant" / "polyMesh").mkdir(parents=True)
    (tmp_path / "constant" / "polyMesh" / "owner").write_text("x")
    (tmp_path / "system").mkdir()
    for name in ("fvSchemes", "fvSolution"):
        (tmp_path / "system" / name).write_text(name)
    _single_region_mesh(tmp_path, ["fluid1", "fest"])
    assert not (tmp_path / "constant" / "fluid1").exists()
    _single_region_mesh(tmp_path, ["fluid1"])
    assert (tmp_path / "constant" / "fluid1" / "polyMesh" / "owner").read_text() == "x"
    for name in ("fvSchemes", "fvSolution"):                       # sonst bricht checkMesh -region ab
        assert (tmp_path / "system" / "fluid1" / name).read_text() == name


def test_goal_at_a_single_opening(tmp_path):
    from cfd_studio.core.cht_workflow import of_cht_histories
    from cfd_studio.solver import goals as gl

    s = setup_of(ChtOpening("ein", "mass_flow", 0.2, "in", area=4e-4), ChtOpening("aus", "pressure", 1e5),
                 ChtOpening("aus2", "pressure", 1e5))
    for role, t, p, phi in (("inlet", 293.15, 100100.0, -0.2), ("outlet", 303.15, 1e5, 0.15),
                            ("op0", 303.15, 1e5, 0.05)):
        for name, head, row in ((f"fluid1_{role}", "weightedAverage(T) weightedAverage(p) weightedAverage(total(p))",
                                 f"{t} {p} {p + 50}"), (f"fluid1_{role}_flow", "sum(phi)", f"{phi}")):
            d = tmp_path / "postProcessing" / "fluid1" / name / "0"
            d.mkdir(parents=True)
            (d / "surfaceFieldValue.dat").write_text(f"# Time {head}\n10 {row}\n20 {row}\n")
    h = of_cht_histories(tmp_path, s)["fluid1"]
    goal = gl.ChtGoal("Q Abzweig", "fluid1", "flow_out", opening="aus2")
    out = gl.summarize([goal], h)[0]
    assert out["value"] == pytest.approx(0.05 / 998 * 3600)
    assert "aus2" in out["label"] and out["opening"] == "aus2"
    assert h["p_in@ein"][1][-1] == pytest.approx(100.0)


def test_report_rows_and_sides_cover_every_opening():
    from cfd_studio.postprocessing.report import _opening_rows

    s = setup_of(ChtOpening("ein", "mass_flow", 0.2, "in", area=4e-4), ChtOpening("aus", "pressure", 1e5),
                 ChtOpening("aus2", "fan", 1e5, "in", curve=[[0, 10], [1e-3, 0]]))
    f = s.fluids[0]
    assert [f.opening_side(c) for c in f.conditions()] == ["inlet", "outlet", "inlet"]
    rows = _opening_rows(s)
    assert [r[1] for r in rows[1:]] == ["ein", "aus", "aus2"] and "kg/h" in rows[1][3] and rows[3][2] == "Lüfter"
    assert _opening_rows(ChtSetup([fluid()], [], 0.002)) == []


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
