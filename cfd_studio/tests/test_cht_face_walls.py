"""Wandbedingungen je angeklickter CAD-Fläche: Zuordnung der Netzflächen und Teilnamen."""
import numpy as np
import pytest

from cfd_studio.solver.cht_case import ChtSetup, ChtWallCondition, setup_problems
from cfd_studio.solver.patch_split import assign, face_targets, split_walls, sub_name
from cfd_studio.tests.test_cht_openings import fluid


def quad(x0, x1, y0, y1, z=0.0):
    a, b, c, d = (x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)
    return np.array([[a, b, c], [a, c, d]], float)


def test_assign_picks_only_faces_on_the_selected_cad_face():
    centres = np.array([[0.05, 0.05, 0.0], [0.15, 0.05, 0.0], [0.05, 0.05, 0.5], [0.0, 0.05, 0.05]])
    area = np.array([[0, 0, -1e-4], [0, 0, -1e-4], [0, 0, 1e-4], [-1e-4, 0, 0]], float)
    left, right = quad(0, 0.1, 0, 0.1), quad(0.1, 0.2, 0, 0.1)
    got = assign(centres, area, {0: left}, right, 0.01)
    assert got.tolist() == [0, -1, -1, -1]        # andere Fläche, weit weg, quer dazu
    assert assign(centres, area, {0: left, 1: left}, right, 0.01)[0] == 1        # spätere Bedingung gilt


def test_sub_names_keep_the_patch_pattern():
    assert sub_name("body1__aussen", 2) == "body1__f2__aussen"
    assert sub_name("wasser_to_rohr", 0) == "wasser__f0_to_rohr"
    assert sub_name("wasser_to_rohr", 0).split("_to_", 1)[1] == "rohr"


def test_face_targets_and_guards():
    walls = [ChtWallCondition("a", ["body1__aussen"]), ChtWallCondition("b", ["face:f3", "face:f4"])]
    s = ChtSetup([fluid()], [], 0.002, walls=walls, solver="own")
    assert face_targets(s) == {1: ["f3", "f4"]}
    assert "je Fläche" in " | ".join(setup_problems(s))
    with pytest.raises(ValueError, match="Geometrie neu prüfen"):
        split_walls("/nirgends", s, {"f3": quad(0, 1, 0, 1)}, None)
    plain = ChtSetup([fluid()], [], 0.002, walls=walls[:1])
    assert split_walls("/nirgends", plain, {}, None) is plain


def test_total_heat_flow_is_shared_between_the_patches(tmp_path):
    from cfd_studio.solver.patch_split import distribute_heat_flow

    d = tmp_path / "constant" / "fluid1" / "polyMesh"
    d.mkdir(parents=True)
    head = "FoamFile\n{\n    class x;\n    object x;\n}\n"
    pts = [(0, 0, 0), (0.1, 0, 0), (0.1, 0.1, 0), (0, 0.1, 0), (0.3, 0, 0), (0.3, 0.1, 0)]
    (d / "points").write_text(head + f"{len(pts)}\n(\n" + "".join(f"({x} {y} {z})\n" for x, y, z in pts) + ")\n")
    (d / "faces").write_text(head + "2\n(\n4(0 1 2 3)\n4(1 4 5 2)\n)\n")
    (d / "owner").write_text(head + "2\n(\n0\n0\n)\n")
    (d / "neighbour").write_text(head + "0\n(\n)\n")
    (d / "boundary").write_text(head + "2\n(\n    a__aussen\n    {\n        type wall;\n        nFaces 1;\n"
                                "        startFace 0;\n    }\n    b__aussen\n    {\n        type wall;\n"
                                "        nFaces 1;\n        startFace 1;\n    }\n)\n")
    w = ChtWallCondition("Heizung", ["a__aussen", "b__aussen"], kind="heat_flow", heat_flow=30.0)
    s = ChtSetup([fluid()], [], 0.002, walls=[w])
    out = distribute_heat_flow(tmp_path, s)
    assert out.walls[0].kind == "heat_flux" and out.walls[0].heat_flux == pytest.approx(30.0 / 0.03)
    assert s.walls[0].kind == "heat_flow"                                  # Eingabe bleibt
    s.walls[0].targets = ["a__aussen"]
    assert distribute_heat_flow(tmp_path, s) is s                         # ein Rand: Leistung wie bisher


def test_faces_are_found_again_after_reanalysis():
    from types import SimpleNamespace

    from cfd_studio.core.setup_carry import face_map

    def face(i, x, area, normal=(1, 0, 0)):
        return {"id": i, "patch": "body1__aussen", "area": area, "center": [x, 0, 0], "normal": list(normal)}

    old = SimpleNamespace(bounds=(0, 0, 0, 1, 1, 1), cad_faces=[face("f1", 0.0, 0.5), face("f2", 1.0, 0.5),
                                                                 face("f3", 0.5, 0.1)])
    new = SimpleNamespace(bounds=old.bounds, cad_faces=[face("f7", 1.0, 0.5, (-1, 0, 0)), face("f8", 0.0, 0.501),
                                                        face("f9", 0.5, 0.3)])        # f3 ist gewachsen
    assert face_map(old, new) == {"f1": "f8", "f2": "f7"}
