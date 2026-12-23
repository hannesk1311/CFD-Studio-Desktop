"""Baugruppe aus nur einem Körper, der selbst das Strömungsvolumen ist (z. B. das Wasser im Rohrbogen)."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from cfd_studio.core.step_file import copy_as_step
from cfd_studio.geometry.cad_import import _GMSH_LOCK, StepImportError, inspect_step
from cfd_studio.geometry.cht_geometry import (ChtGeometry, analyze_assembly, flow_volume_mode, set_flow_volume)
from cfd_studio.geometry.gmsh_start import start_gmsh
from cfd_studio.core.cht_workflow import _spare_patches
from cfd_studio.solver.cht_case import (ChtWallCondition, _patch_state, default_setup, spare_openings, wall_targets,
                                        write_mesh_case, write_region_cases)
from cfd_studio.tests.test_wall_targets import boundary

BEND = Path(__file__).resolve().parents[1] / "examples" / "bogen_90grad_DN50.step"


def step(path: Path, build) -> Path:
    """STEP-Datei in mm aus einem Aufbau mit dem OpenCASCADE-Kern von gmsh."""
    import gmsh

    with _GMSH_LOCK:
        start_gmsh()
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
            gmsh.model.add("t")
            build(gmsh.model.occ)
            gmsh.model.occ.synchronize()
            gmsh.write(str(path))
        finally:
            gmsh.finalize()
    return path


def duct(path: Path) -> Path:
    return step(path, lambda occ: occ.addBox(0, 0, 0, 20, 30, 200))


def tee(path: Path) -> Path:
    def build(occ):
        run = occ.addCylinder(0, 0, 0, 200, 0, 0, 10)
        branch = occ.addCylinder(100, 0, 0, 0, 0, 80, 10)
        occ.fuse([(3, run)], [(3, branch)])

    return step(path, build)


def names(geo) -> list[str]:
    return sorted(o.name for o in geo.fluids[0].openings)


def test_bend_is_one_fluid_with_two_openings(tmp_path):
    geo = analyze_assembly(BEND, tmp_path, flow_volume=True)
    assert geo.flow_volume and len(geo.fluids) == 1 and geo.bodies == [] and geo.lids == []
    fs = geo.fluids[0]
    assert names(geo) == ["Oeffnung_1", "Oeffnung_2"] and fs.solids == []
    area = math.pi * 0.025 ** 2                                        # DN50
    assert [o.area for o in fs.openings] == pytest.approx([area, area], rel=0.08)
    assert set(geo.patches) == {"fluid1__Oeffnung_1", "fluid1__Oeffnung_2", "fluid1__aussen"}
    assert fs.point is not None and fs.volume > 0 and geo.excluded_volume == 0
    loaded = ChtGeometry.load(tmp_path)
    assert loaded.flow_volume and loaded.patches == geo.patches


def test_without_the_choice_the_bend_is_refused_with_a_hint(tmp_path):
    with pytest.raises(StepImportError, match="Strömungsvolumen"):
        analyze_assembly(BEND, tmp_path)


def test_box_duct_names_its_ends_first(tmp_path):
    geo = analyze_assembly(duct(tmp_path / "kanal.step"), tmp_path / "g", flow_volume=True)
    ops = {o.name: o for o in geo.fluids[0].openings}
    assert sorted(ops) == [f"Oeffnung_{i}" for i in range(1, 7)]       # jede ebene Randfläche wählbar
    assert ops["Oeffnung_1"].centroid[2] == pytest.approx(0.0, abs=1e-6)
    assert ops["Oeffnung_2"].centroid[2] == pytest.approx(0.2, abs=1e-6)
    s = default_setup(geo)
    assert (s.fluids[0].inlet, s.fluids[0].outlet) == ("Oeffnung_1", "Oeffnung_2")


def test_tee_has_three_openings(tmp_path):
    geo = analyze_assembly(tee(tmp_path / "t.step"), tmp_path / "g", flow_volume=True)
    assert names(geo) == ["Oeffnung_1", "Oeffnung_2", "Oeffnung_3"]


def test_split_end_face_is_one_opening(tmp_path):
    def build(occ):
        body = occ.addCylinder(0, 0, 0, 0, 0, 100, 10)
        line = occ.addLine(occ.addPoint(-10, 0, 0), occ.addPoint(10, 0, 0))
        occ.fragment([(3, body)], [(1, line)])                         # Stirnfläche in zwei Hälften

    path = step(tmp_path / "halb.step", build)
    model = inspect_step(path)
    assert model.n_volumes == 1 and sum(f.is_planar for f in model.faces) == 3
    geo = analyze_assembly(path, tmp_path / "g", flow_volume=True)
    assert names(geo) == ["Oeffnung_1", "Oeffnung_2"]
    assert geo.fluids[0].openings[0].area == pytest.approx(math.pi * 0.01 ** 2, rel=0.01)


def test_several_bodies_are_refused(tmp_path):
    def build(occ):
        occ.addBox(0, 0, 0, 20, 20, 100)
        occ.addBox(50, 0, 0, 20, 20, 100)

    with pytest.raises(StepImportError, match="genau einen Körper"):
        analyze_assembly(step(tmp_path / "zwei.step", build), tmp_path / "g", flow_volume=True)


def test_half_model_gets_a_symmetry_face(tmp_path):
    path = step(tmp_path / "halb.step", lambda occ: occ.addBox(-10, 0, 0, 20, 30, 200))
    geo = analyze_assembly(path, tmp_path / "g", symmetry=("x", -1), flow_volume=True)
    assert "fluid1__symmetrie" in geo.patches and geo.bounds[3] == pytest.approx(0.0, abs=1e-6)
    assert geo.fluids[0].volume == pytest.approx(0.01 * 0.03 * 0.2, rel=1e-3)
    assert names(geo) == [f"Oeffnung_{i}" for i in range(1, 6)]        # ohne die Schnittfläche


def test_choice_is_kept_with_the_geometry(tmp_path):
    set_flow_volume(tmp_path, BEND)
    assert flow_volume_mode(tmp_path, BEND) and not flow_volume_mode(tmp_path, tmp_path / "anderes.step")
    assert analyze_assembly(BEND, tmp_path).flow_volume                # erneutes Zerlegen ohne Angabe
    set_flow_volume(tmp_path, BEND, False)
    assert not flow_volume_mode(tmp_path, BEND)


def test_changed_file_of_the_same_name_is_not_taken_as_flow_volume(tmp_path):
    """Z. B. neu importiert, ohne gefragt zu werden: Die Wahl galt nur für genau diesen Inhalt."""
    path = duct(tmp_path / "teil.step")
    set_flow_volume(tmp_path / "g", path)
    step(path, lambda occ: occ.addBox(0, 0, 0, 25, 30, 200))           # geändertes Modell, gleicher Name
    assert not flow_volume_mode(tmp_path / "g", path)


def test_copy_without_surrounding_text_keeps_the_choice(tmp_path):
    """STEP als Textdatei mit Zusatztext: Beim Import ins Projekt wird er entfernt."""
    source = tmp_path / "quelle" / "bogen.step"
    source.parent.mkdir()
    source.write_bytes(b"E-Mail-Anhang:\r\n" + BEND.read_bytes() + b"\r\nGruss\r\n")
    set_flow_volume(tmp_path / "g", source)
    copy = copy_as_step(source, tmp_path / "bogen.step")
    assert flow_volume_mode(tmp_path / "g", copy)


def test_case_without_solids_can_be_written(tmp_path):
    geo = analyze_assembly(BEND, tmp_path / "g", flow_volume=True)
    setup = default_setup(geo)
    assert setup.solids == [] and setup.region_names == [setup.fluids[0].name]
    write_mesh_case(tmp_path / "netz", geo, tmp_path / "g", setup)
    snappy = (tmp_path / "netz" / "system" / "snappyHexMeshDict").read_text()
    assert "patchInfo { type wall; }" in snappy and "patchInfo { type patch; }" in snappy


def test_old_geometry_files_load_without_the_field(tmp_path):
    geo = analyze_assembly(BEND, tmp_path, flow_volume=True)
    d = geo.to_dict()
    del d["flow_volume"]
    assert ChtGeometry.from_dict(d).flow_volume is False


def box(tmp_path):
    geo = analyze_assembly(duct(tmp_path / "kanal.step"), tmp_path / "g", flow_volume=True)
    return geo, default_setup(geo)


def test_faces_without_condition_are_walls(tmp_path):
    """Die vier Seitenflächen des Kanals sind ebene Flächen ohne Bedingung, also gewöhnliche Wände."""
    geo, s = box(tmp_path)
    f = s.fluids[0]
    spare = spare_openings(geo, f)
    assert sorted(spare) == [f"fluid1__Oeffnung_{i}" for i in range(3, 7)]
    assert {_patch_state(geo, s, p) for p in spare} == {"fluid"}
    assert _patch_state(geo, s, "fluid1__Oeffnung_1") == "opening"
    area = {target: a for target, _label, a in wall_targets(geo, s)}[f"fluid:{f.name}"]
    assert area == pytest.approx(2 * 0.02 * 0.2 + 2 * 0.03 * 0.2, rel=1e-3)          # nur die Seitenflächen


def test_boundary_layers_grow_on_faces_without_condition(tmp_path):
    _geo, s = box(tmp_path)
    mesh = {"fluid1__Oeffnung_1": ("patch", 10), "fluid1__Oeffnung_3": ("patch", 40), "fluid1__aussen": ("wall", 5)}
    assert _spare_patches(s, s.fluids[0].name, mesh) == ["fluid1__Oeffnung_3"]
    s.fluids[0].inlet = s.fluids[0].outlet = ""                          # noch keine Bedingung: nichts festlegen
    assert _spare_patches(s, s.fluids[0].name, mesh) == []


def test_wall_condition_of_the_fluid_reaches_faces_without_condition(tmp_path):
    _geo, s = box(tmp_path)
    name = s.fluids[0].name
    s.n_processes = 1
    s.walls = [ChtWallCondition("W", [f"fluid:{name}"], "temperature", temperature=80.0)]
    boundary(tmp_path / "fall", name, {f"fluid1__Oeffnung_{i}": "patch" for i in range(1, 7)})
    write_region_cases(tmp_path / "fall", s)
    t = (tmp_path / "fall" / "0" / name / "T").read_text()

    def entry(patch):
        start = t.index(f"\n    {patch}\n    {{\n")
        return t[start:t.index("\n    }\n", start)]

    assert "353.15" in entry("fluid1__Oeffnung_3") and "353.15" not in entry("fluid1__Oeffnung_1")
