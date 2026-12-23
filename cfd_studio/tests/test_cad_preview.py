"""Vorschau des Original-CAD, Deckel (rund und eckig) und Leckagesuche."""

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from cfd_studio.geometry import cad_preview as cad, leak  # noqa: E402
from cfd_studio.geometry.cad_import import _GMSH_LOCK, StepImportError  # noqa: E402
from cfd_studio.geometry.cht_geometry import analyze_assembly, exact_word, name_matches  # noqa: E402
from cfd_studio.geometry.gmsh_start import start_gmsh  # noqa: E402
from cfd_studio.geometry.test_models import _rename_step_products, write_cht_test_assembly  # noqa: E402


def write(path, build):
    """STEP in mm; ``build(occ)`` liefert {Name: Volumennummer}."""
    with _GMSH_LOCK:
        start_gmsh()
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
            gmsh.model.add("t")
            names = build(gmsh.model.occ)
            gmsh.model.occ.synchronize()
            for name, tag in names.items():
                gmsh.model.setEntityName(3, tag, f"Shapes/{name}")
            gmsh.write(str(path))
        finally:
            gmsh.finalize()
    _rename_step_products(path, [n for n, _ in sorted(names.items(), key=lambda x: x[1])])
    return path


def tank(occ, leak_radius=0.0):
    """Behälter 100 × 80 × 60 mm, Wand 5 mm, mit runder (außermittig) und eckiger Öffnung im Deckel."""
    outer, inner = occ.addBox(0, 0, 0, 100, 80, 60), occ.addBox(5, 5, 5, 90, 70, 50)
    cuts = [(3, inner), (3, occ.addCylinder(25, 25, 50, 0, 0, 20, 8)), (3, occ.addBox(60, 40, 50, 20, 24, 20))]
    if leak_radius:
        cuts.append((3, occ.addCylinder(90, 28, 20, 20, 0, 0, leak_radius)))
    out, _ = occ.cut([(3, outer)], cuts)
    return {"Behaelter": out[0][1]}


@pytest.fixture(scope="module")
def tank_step(tmp_path_factory):
    return write(tmp_path_factory.mktemp("t") / "behaelter.step", tank)


@pytest.fixture(scope="module")
def tank_preview(tank_step, tmp_path_factory):
    return cad.preview_process(tank_step, tmp_path_factory.mktemp("v"))


def test_preview_shows_all_parts_and_is_cached(tmp_path):
    step = write_cht_test_assembly(tmp_path / "rohr.step")
    p = cad.preview_process(step, tmp_path / "v")
    assert {"Innenrohr", "Mantel", "DECKEL_ABGAS_EIN"} <= {x["name"] for x in p.parts}
    assert set(np.unique(p.part)) == set(range(len(p.parts)))
    lo, hi = p.bounds
    assert hi[2] - lo[2] == pytest.approx(0.302, abs=1e-3)
    volume = np.einsum("ij,ij->i", p.triangles[:, 0], np.cross(p.triangles[:, 1], p.triangles[:, 2])).sum() / 6
    assert volume == pytest.approx(sum(x["volume"] for x in p.parts), rel=0.02)      # Normalen zeigen nach außen
    again = cad.CadPreview.load(tmp_path / "v", cad.step_signature(step))
    assert len(again.triangles) == len(p.triangles) and again.loops[0] == p.loops[0]
    assert cad.CadPreview.load(tmp_path / "v", "andere Datei") is None
    (tmp_path / "v" / cad.DATA_FILE).write_bytes(b"kaputt")
    assert cad.CadPreview.load(tmp_path / "v") is None


def test_open_pipe_end_is_suggested_and_screw_hole_not(tmp_path):
    def build(occ):
        out, _ = occ.cut([(3, occ.addCylinder(0, 0, 0, 0, 0, 100, 30))], [(3, occ.addCylinder(0, 0, -1, 0, 0, 102, 25))])
        plate, _ = occ.cut([(3, occ.addBox(50, -20, 0, 40, 40, 5))], [(3, occ.addCylinder(60, -10, -1, 0, 0, 7, 2))])
        return {"Rohr": out[0][1], "Platte": plate[0][1]}

    p = cad.build_preview(write(tmp_path / "r.step", build), tmp_path / "v")
    good = [lp for lp in p.loops if lp.suggested]
    assert len(good) == 2 and all(lp.round and lp.diameter == pytest.approx(0.05, rel=1e-3) for lp in good)
    assert sorted(round(lp.normal[2]) for lp in good) == [-1, 1]
    assert {round(lp.center[2], 4) for lp in good} == {0.0, 0.1}


def test_ports_with_a_flush_lid_are_not_suggested(tmp_path):
    def build(occ):
        out, _ = occ.cut([(3, occ.addCylinder(0, 0, 0, 0, 0, 100, 30))], [(3, occ.addCylinder(0, 0, -1, 0, 0, 102, 25))])
        return {"Rohr": out[0][1], "Abgaseintritt": occ.addCylinder(0, 0, 0, 0, 0, 5, 25),
                "Abgasaustritt": occ.addCylinder(0, 0, 90, 0, 0, 3, 25)}       # 7 mm nach innen versetzt

    p = cad.build_preview(write(tmp_path / "r.step", build), tmp_path / "v")
    assert len(p.parts) == 3 and not [lp for lp in p.loops if lp.suggested]


def test_lids_on_round_and_rectangular_openings(tank_step, tank_preview, tmp_path):
    outside = [lp for lp in tank_preview.loops if lp.normal[2] > 0.9 and lp.center[2] > 0.059]
    round_, square = sorted(outside, key=lambda lp: not lp.round)
    assert round_.round and not square.round
    assert square.area == pytest.approx(20 * 24e-6, rel=1e-3) and square.center[:2] == pytest.approx((0.07, 0.052), abs=1e-5)
    with pytest.raises(StepImportError):                       # außermittige Öffnungen schließt die Zerlegung nicht selbst
        analyze_assembly(tank_step, tmp_path / "offen")
    discs = (cad.make_lid(round_, "DECKEL_EIN"), cad.make_lid(square, "DECKEL_AUS", 0.003))
    assert "outline" not in discs[0] and len(discs[1]["outline"]) == 4
    geo = analyze_assembly(tank_step, tmp_path / "zu", discs=discs)
    assert len(geo.fluids) == 1 and geo.lids == ["DECKEL_AUS", "DECKEL_EIN"]
    area = {o.name: o.area for o in geo.fluids[0].openings}
    assert area["DECKEL_EIN"] == pytest.approx(np.pi * 0.008 ** 2, rel=1e-3)
    assert area["DECKEL_AUS"] == pytest.approx(20 * 24e-6, rel=1e-3)
    inside = 90 * 70 * 50e-9 + (np.pi * 64 + 480) * 5e-9
    assert geo.fluids[0].volume == pytest.approx(inside, rel=1e-3)
    # auch wenn die Schleife im CAD nicht wiederzufinden ist, hält der Deckel über die Randpunkte dicht
    bigger = dict(discs[1], outline=[[0.058, 0.038, 0.06], [0.082, 0.038, 0.06], [0.082, 0.066, 0.06], [0.058, 0.066, 0.06]])
    assert len(analyze_assembly(tank_step, tmp_path / "zu2", discs=(discs[0], bigger)).fluids) == 1


def inner_face(p):
    """Boden innen (z = 5 mm)."""
    c = p.triangles.mean(axis=1)
    return int(p.face[np.argmin(np.linalg.norm(c - [0.05, 0.04, 0.005], axis=1))])


def test_leak_search(tank_preview, tmp_path):
    lids = [np.array(lp.outline) for lp in tank_preview.loops if lp.normal[2] > 0.9 and lp.center[2] > 0.059]
    start = inner_face(tank_preview)
    tight = leak.find_leak(tank_preview, start, closed=lids, quality="grob")
    assert not tight.found and "dicht" in tight.text and tight.voxel < 0.001
    open_ = leak.find_leak(tank_preview, start, closed=lids[:1], quality="grob")       # ein Deckel fehlt
    assert open_.found and open_.path[-1][2] > 0.06

    tri = tank_preview.triangles[tank_preview.face == start]                # angeklickte Stelle statt ganzer Fläche
    at = leak.find_leak(tank_preview, start, closed=lids[:1], quality="grob", start_point=tri[0].mean(axis=0))
    assert at.found and np.linalg.norm(at.path[0] - tri[0].mean(axis=0)) < 0.005

    holed = cad.build_preview(write(tmp_path / "loch.step", lambda occ: tank(occ, leak_radius=2.0)), tmp_path / "v")
    r = leak.find_leak(holed, inner_face(holed), closed=lids, quality="grob")
    assert r.found and r.part == holed.parts[0]["name"]
    assert r.narrow == pytest.approx((0.0975, 0.028, 0.02), abs=0.004)
    assert r.clearance == pytest.approx(0.004, abs=0.0015)
    assert "x = 9" in r.text


def test_leak_search_needs_a_face_that_touches_the_fluid(tmp_path):
    p = cad.build_preview(write_cht_test_assembly(tmp_path / "r.step"), tmp_path / "v")
    lid = next(i for i, x in enumerate(p.parts) if x["name"] == "DECKEL_ABGAS_EIN")
    with pytest.raises(ValueError):
        leak.find_leak(p, p.face_part.index(lid), ignore=("DECKEL_ABGAS",))


def test_exact_part_names():
    assert name_matches("Rohr2", ["rohr"]) and not name_matches("Rohr2", ["=Rohr"]) and name_matches("Rohr", ["=rohr"])
    assert exact_word("Rohr", ["Rohr", "Rohr2"]) == "=Rohr" and exact_word("Blech", ["Rohr", "Blech"]) == "Blech"
