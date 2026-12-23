"""Wandbedingungen je Fläche ohne Netz prüfen (sofortige Meldung) und Vorrang Einzelfläche vor Bauteil bzw. Fluid."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from cfd_studio.solver.cht_case import (ChtSetup, ChtSolidSetup, ChtWallCondition, wall_face_problems,
                                        wall_messages, write_region_cases)
from cfd_studio.solver.patch_split import split_walls
from cfd_studio.tests.test_cht_openings import boundary, fluid


def geometry():
    """Ein Fluid (fluid1), Rohr (body1, gerechnet), Mantel (body2, gleicher Werkstoff), Klotz (body3, ohne)."""
    patches = ["body1__aussen", "fluid1__body1", "body1__body2", "body2__aussen", "fluid1__aussen", "fluid1__ein",
               "body1__body3", "body3__aussen", "body1__symmetrie"]
    faces = [{"id": f"f{i}", "patch": p, "area": 1e-3, "center": [0, 0, 0], "normal": [1, 0, 0]}
             for i, p in enumerate(patches)]
    return SimpleNamespace(
        patches={p: 1e-3 for p in patches}, cad_faces=faces,
        bodies=[SimpleNamespace(key=f"body{i}", name=n) for i, n in ((1, "Rohr"), (2, "Mantel"), (3, "Klotz"))],
        fluids=[SimpleNamespace(key="fluid1", openings=[SimpleNamespace(name="ein", patch="fluid1__ein")])])


def face(patch: str) -> str:
    return next(f"face:{f['id']}" for f in geometry().cad_faces if f["patch"] == patch)


def setup_with(*walls, solids=None, **kw) -> ChtSetup:
    solids = solids or [ChtSolidSetup("rohr", "steel", ["body1", "body2"])]
    return ChtSetup([fluid(name="wasser")], solids, 0.002, walls=list(walls), n_processes=1, **kw)


def wall(target, kind="adiabatic", **kw) -> ChtWallCondition:
    return ChtWallCondition("W", [target] if isinstance(target, str) else list(target), kind, **kw)


def messages(w, **kw) -> str:
    return " | ".join(wall_messages(geometry(), setup_with(w, **kw), w))


def fatal(w, **kw) -> bool:
    return any(f for _w, _t, f in wall_face_problems(geometry(), setup_with(w, **kw)))


@pytest.mark.parametrize("kind", ["temperature", "heat_flux", "heat_flow", "convection"])
def test_thermal_condition_on_a_wetted_face_is_reported(kind):
    w = wall(face("fluid1__body1"), kind)
    assert "Außenflächen" in messages(w) and "Rohr, benetzt von wasser" in messages(w) and fatal(w)


def test_flow_properties_on_a_wetted_face_are_fine():
    for kw in ({"slip": True}, {"roughness": 50.0}, {"velocity": [1.0, 0, 0]}, {}):
        w = wall(face("fluid1__body1"), **kw)
        assert messages(w) == "" and not fatal(w), kw


def test_outer_faces_take_heat_but_no_flow_properties():
    for target in (face("body1__aussen"), "body1__aussen"):
        assert messages(wall(target, "temperature")) == ""
        w = wall(target, slip=True)
        assert "strömt nichts" in messages(w) and not fatal(w)
    for target in (face("fluid1__aussen"), "fluid:wasser"):       # Fluidwand ohne Festkörper: beides wirkt
        assert messages(wall(target, "temperature", slip=True)) == ""


def test_places_without_mesh_faces():
    for patch, word in (("fluid1__ein", "Öffnung"), ("body1__symmetrie", "Symmetrie"),
                        ("body1__body2", "gleichen Werkstoffs")):
        w = wall(face(patch), "temperature")
        assert word in messages(w) and fatal(w), patch
    both = wall([face("fluid1__ein"), face("body1__aussen")], "temperature")     # eine Fläche wirkt
    assert "Öffnung" in messages(both) and not fatal(both)


def test_neighbour_without_material_leaves_an_outer_wall():
    assert messages(wall(face("body1__body3"), "temperature")) == ""
    w = wall("body3__aussen", "temperature")
    assert "nicht gerechnet" in messages(w) and not fatal(w)


def test_contact_between_two_calculated_parts():
    solids = [ChtSolidSetup("rohr", "steel", ["body1"]), ChtSolidSetup("mantel", "aluminium", ["body2"])]
    w = wall(face("body1__body2"), "temperature")
    assert "zwischen zwei Bereichen" in messages(w, solids=solids) and fatal(w, solids=solids)


def test_unknown_face_and_solver_limits():
    w = wall("face:f99", "temperature")
    assert "Geometrie neu prüfen" in messages(w) and fatal(w)
    old = geometry()
    old.cad_faces = []
    assert "Geometrie neu prüfen" in " ".join(wall_messages(old, setup_with(wall("face:f1")), wall("face:f1")))
    assert "eigene Löser" in messages(wall("fluid:wasser", slip=True), solver="own")
    assert "Rauheit" in messages(wall("fluid:wasser", roughness=50.0), turbulence_model="laminar")


def test_heat_on_a_fluid_without_outer_wall_has_no_effect():
    geo = geometry()
    del geo.patches["fluid1__aussen"]
    w = wall("fluid:wasser", "temperature")
    assert "wirken nicht" in " ".join(wall_messages(geo, setup_with(w), w))
    assert not wall_messages(geo, setup_with(wall("fluid:wasser", slip=True)), wall("fluid:wasser", slip=True))


# ------------------------------------------------------------------ Vorrang Einzelfläche
class _Runner:
    """Statt topoSet/createPatch: die geplanten Teilränder in die boundary-Datei schreiben."""

    def __init__(self, patches):
        self.patches = patches

    def run_step(self, case_dir, cmd, _log, _on_line=None):
        if cmd[0] != "createPatch":
            return
        region = cmd[2]
        new = [line.split()[1] for line in (case_dir / "system" / region / "createPatchDict").read_text().splitlines()
               if line.strip().startswith("name ")]
        boundary(case_dir, region, {**self.patches[region], **{n: "wall" for n in new}})


def _two_faces(case_dir, region: str, patch: str) -> None:
    """Netz mit zwei Randflächen desselben Patches: eine liegt auf der CAD-Fläche f0, die andere auf f1."""
    d = case_dir / "constant" / region / "polyMesh"
    d.mkdir(parents=True, exist_ok=True)
    head = "FoamFile\n{\n    class x;\n    object x;\n}\n"
    pts = [(0, 0, 0), (0.1, 0, 0), (0.1, 0.1, 0), (0, 0.1, 0), (0.2, 0, 0), (0.2, 0.1, 0)]
    (d / "points").write_text(head + f"{len(pts)}\n(\n" + "".join(f"({x} {y} {z})\n" for x, y, z in pts) + ")\n")
    (d / "faces").write_text(head + "2\n(\n4(0 1 2 3)\n4(1 4 5 2)\n)\n")
    (d / "owner").write_text(head + "2\n(\n0\n0\n)\n")
    (d / "neighbour").write_text(head + "0\n(\n)\n")
    (d / "boundary").write_text(head + f"1\n(\n    {patch}\n    {{\n        type wall;\n        nFaces 2;\n"
                                "        startFace 0;\n    }\n)\n")


def quad(x0, x1):
    a, b, c, d = (x0, 0, 0), (x1, 0, 0), (x1, 0.1, 0), (x0, 0.1, 0)
    return np.array([[a, b, c], [a, c, d]], float)


TRIANGLES = {"f0": quad(0, 0.1), "f1": quad(0.1, 0.2)}
SOLID = {"body1__aussen": "wall", "rohr_to_wasser": "mappedWall"}
FLUID = {"fluid1__ein": "patch", "fluid1__aus": "patch", "fluid1__aussen": "wall", "wasser_to_rohr": "mappedWall"}


def _files(tmp_path, setup, region, patch, patches):
    """``split_walls`` und danach die Randbedingungen schreiben; Ergebnis: alle Dateien des Falls."""
    _two_faces(tmp_path, region, patch)
    split = split_walls(tmp_path, setup, TRIANGLES, _Runner({region: {patch: "wall"}}))
    boundary(tmp_path, region, {**patches, f"{patch[:-len('__aussen')]}__f{_index(split)}__aussen": "wall"})
    for other, default in (("wasser", FLUID), ("rohr", SOLID)):
        if other != region:
            boundary(tmp_path, other, default)
    write_region_cases(tmp_path, split)
    return {p.relative_to(tmp_path).as_posix(): p.read_text() for p in tmp_path.rglob("*") if p.is_file()}


def bc(files: dict, field: str, patch: str, region: str) -> str:
    text = files[f"0/{region}/{field}"]
    start = text.index(f"\n    {patch}\n    {{\n")
    return text[start:text.index("\n    }\n", start)]


def _index(split) -> int:
    return next(i for i, w in enumerate(split.walls) if any("__f" in t for t in w.targets))


@pytest.mark.parametrize("face_first", [False, True])
def test_face_beats_body_condition_on_a_solid(tmp_path, face_first):
    body = ChtWallCondition("Bauteil", ["body1__aussen"], "temperature", temperature=80.0)
    one = ChtWallCondition("Fläche", ["face:f0"], "temperature", temperature=150.0)
    s = ChtSetup([fluid(name="wasser")], [ChtSolidSetup("rohr", "steel", ["body1"])], 0.002, n_processes=1,
                 walls=[one, body] if face_first else [body, one])
    files = _files(tmp_path, s, "rohr", "body1__aussen", SOLID)
    k = 0 if face_first else 1
    assert "423.15" in bc(files, "T", f"body1__f{k}__aussen", "rohr")        # Fläche: 150 °C
    assert "353.15" in bc(files, "T", "body1__aussen", "rohr")               # übriges Bauteil: 80 °C


@pytest.mark.parametrize("face_first", [False, True])
def test_face_beats_fluid_wall_condition(tmp_path, face_first):
    all_walls = ChtWallCondition("Fluid", ["fluid:wasser"], "temperature", temperature=80.0, slip=True)
    one = ChtWallCondition("Fläche", ["face:f0"], "temperature", temperature=150.0)       # Haftwand
    s = ChtSetup([fluid(name="wasser")], [ChtSolidSetup("rohr", "steel", ["body1"])], 0.002, n_processes=1,
                 walls=[one, all_walls] if face_first else [all_walls, one])
    files = _files(tmp_path, s, "wasser", "fluid1__aussen", FLUID)
    part = f"fluid1__f{0 if face_first else 1}__aussen"
    assert "423.15" in bc(files, "T", part, "wasser") and "353.15" in bc(files, "T", "fluid1__aussen", "wasser")
    assert "noSlip" in bc(files, "U", part, "wasser")                        # ganze Bedingung der Fläche gilt
    assert "slip" in bc(files, "U", "fluid1__aussen", "wasser") and "slip" in bc(files, "U", "wasser_to_rohr", "wasser")


def test_description_names_the_flow_properties():
    assert wall("fluid:wasser", slip=True).describe() == "ideale Wand"
    assert wall("fluid:wasser", "temperature", temperature=80.0, roughness=25.0).describe() == "80 °C, Rz 25 µm"
    assert wall("fluid:wasser", velocity=[1.0, 0, 0]).describe() == "bewegt"
    assert wall("fluid:wasser").describe() == "adiabat"
