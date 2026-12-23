"""STEP-Import, Flächenvorschlag und Fluidvolumen-Extraktion aus Bauteilen."""

import math
from pathlib import Path

import pytest

gmsh = pytest.importorskip("gmsh")

from cfd_studio.geometry.cad_import import (  # noqa: E402
    StepGeometry, StepImportError, check_roles, count_open_ends, extract_fluid_volume,
    inspect_step, suggest_roles,
)

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "bogen_90grad_DN50.step"


def _write(path: Path, build) -> Path:
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        # Optionen bleiben über Sitzungen erhalten → Einheit ausdrücklich setzen
        gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
        gmsh.model.add("t")
        build(gmsh.model.occ)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()
    return path


def straight_tube(path: Path, od=48.6, t=1.8, length=100.0) -> Path:
    """Rohrbauteil (Wand) in mm, Achse z."""
    def build(occ):
        outer = occ.addCylinder(0, 0, 0, 0, 0, length, od / 2)
        inner = occ.addCylinder(0, 0, -1, 0, 0, length + 2, od / 2 - t)
        occ.cut([(3, outer)], [(3, inner)])
    return _write(path, build)


def bend_tube(path: Path, d=50.0, t=3.0) -> Path:
    """Dickwandiger 90°-Bogen mit geraden Enden als Bauteil."""
    def piece(occ, r):
        a = occ.addCylinder(-100, 0, 0, 100, 0, 0, r)
        b = occ.addTorus(0, 75, 0, 75, r, angle=math.pi / 2)
        occ.rotate([(3, b)], 0, 75, 0, 0, 0, 1, -math.pi / 2)
        c = occ.addCylinder(75, 75, 0, 0, 150, 0, r)
        out, _ = occ.fuse([(3, a)], [(3, b), (3, c)])
        return out

    def build(occ):
        outer = piece(occ, d / 2 + t)
        inner = piece(occ, d / 2)
        occ.cut(outer, inner)
    return _write(path, build)


def test_inspect_example_in_metres():
    m = inspect_step(EXAMPLE)
    assert m.n_volumes == 1
    assert m.volume == pytest.approx(math.pi * 0.025**2 * (0.25 + 0.5 + 0.075 * math.pi / 2), rel=1e-6)
    assert [f.kind for f in m.faces].count("Plane") == 2


def test_suggest_inlet_at_start_of_longest_axis():
    m = inspect_step(EXAMPLE)
    roles = suggest_roles(m)
    inlet = next(f for f in m.faces if roles[f.tag] == "inlet")
    outlet = next(f for f in m.faces if roles[f.tag] == "outlet")
    assert inlet.centroid[1] < outlet.centroid[1]  # längste Ausdehnung ist y
    assert check_roles(m, roles) == []
    assert "Auslass" in " ".join(check_roles(m, {f.tag: "wall" for f in m.faces} | {inlet.tag: "inlet"}))


def test_fluid_volume_is_not_a_part():
    assert count_open_ends(EXAMPLE) == 0
    with pytest.raises(StepImportError, match="Fluidvolumen"):
        extract_fluid_volume(EXAMPLE, Path("/nonexistent/x.step"))


def test_extract_straight_tube(tmp_path):
    part = straight_tube(tmp_path / "rohr.step")
    assert count_open_ends(part) == 2
    res = extract_fluid_volume(part, tmp_path / "rohr_fluid.step")
    assert res.n_openings == 2
    assert res.opening_diameters == pytest.approx((0.045, 0.045), rel=1e-6)
    assert res.volume == pytest.approx(math.pi / 4 * 0.045**2 * 0.1, rel=1e-6)
    m = inspect_step(res.path)
    assert m.n_volumes == 1 and count_open_ends(res.path) == 0
    roles = suggest_roles(m)
    inlet = next(f for f in m.faces if roles[f.tag] == "inlet")
    assert inlet.centroid[2] == pytest.approx(0.0, abs=1e-9)  # Einlass bei z = 0
    g = StepGeometry(res.path, roles)
    assert g.diameter == pytest.approx(0.045, rel=1e-6)
    tris = g.surface()
    assert set(tris) == {"wall", "inlet", "outlet"} and all(len(v) for v in tris.values())


def test_extract_thick_bend(tmp_path):
    part = bend_tube(tmp_path / "bogen.step")
    assert count_open_ends(part) == 2
    res = extract_fluid_volume(part, tmp_path / "bogen_fluid.step")
    expected = math.pi * 0.025**2 * (0.1 + 0.15 + 0.075 * math.pi / 2)
    assert res.volume == pytest.approx(expected, rel=1e-4)
    m = inspect_step(res.path)
    assert len([f for f in m.faces if f.is_planar]) == 2


def test_assembly_with_flange(tmp_path):
    """Baugruppe: zwei Rohrsegmente und ein Flansch (drei Körper).

    Die Flanschrückseite ist ebenfalls ein Kreisring, aber keine Öffnung –
    ihr Innenrand grenzt an die Rohraußenseite, nicht an die Bohrung.
    """
    from cfd_studio.geometry.cad_import import merge_bodies

    def build(occ):
        def tube(x0, length, ro, ri):
            o = occ.addCylinder(x0, 0, 0, length, 0, 0, ro)
            i = occ.addCylinder(x0 - 1, 0, 0, length + 2, 0, 0, ri)
            occ.cut([(3, o)], [(3, i)])
        tube(0, 200, 30.15, 27.0)
        tube(200, 200, 30.15, 27.0)
        tube(380, 20, 70.0, 27.0)

    part = _write(tmp_path / "baugruppe.step", build)
    assert inspect_step(part).n_volumes == 3
    merged = tmp_path / "vereinigt.step"
    assert merge_bodies(part, merged) == 1
    assert count_open_ends(merged) == 2
    res = extract_fluid_volume(merged, tmp_path / "fluid.step")
    assert res.volume == pytest.approx(math.pi * 0.027**2 * 0.4, rel=1e-6)
    assert res.opening_diameters == pytest.approx((0.054, 0.054), rel=1e-6)


def test_flange_with_bolt_holes_stepped_bore_and_liner(tmp_path):
    """Wie eine Abgasleitung: Flansch mit Schraubenlöchern und gestufter Bohrung, Rohr
    endet in der Bohrung, im Rohr ein kurzes Innenrohr (Liner). Schraubenlöcher sind
    keine Öffnungen; Absätze und Linerenden liegen im Strömungsraum."""
    from cfd_studio.geometry.cad_import import merge_bodies

    def build(occ):
        flange = occ.addCylinder(0, 0, 0, 0, 0, 15, 75)
        bore = occ.addCylinder(0, 0, -1, 0, 0, 17, 33.25)
        holes = [occ.addCylinder(60 * math.cos(a), 60 * math.sin(a), -1, 0, 0, 17, 5.5)
                 for a in (0.3, 0.3 + math.pi / 2, 0.3 + math.pi, 0.3 + 1.5 * math.pi)]
        occ.cut([(3, flange)], [(3, bore)] + [(3, h) for h in holes])
        pipe = occ.addCylinder(0, 0, 5, 0, 0, 295, 33.25)          # Rohr steckt in der Bohrung
        pipe_in = occ.addCylinder(0, 0, 4, 0, 0, 297, 30.0)
        occ.cut([(3, pipe)], [(3, pipe_in)])
        liner = occ.addCylinder(0, 0, 100, 0, 0, 100, 30.0)       # Innenrohr an der Rohrwand
        liner_in = occ.addCylinder(0, 0, 99, 0, 0, 102, 28.0)
        occ.cut([(3, liner)], [(3, liner_in)])

    part = _write(tmp_path / "flansch.step", build)
    merged = tmp_path / "flansch_vereinigt.step"
    assert merge_bodies(part, merged) == 1
    res = extract_fluid_volume(merged, tmp_path / "flansch_fluid.step")
    expected = math.pi * (0.0300**2 * 0.295 + 0.03325**2 * 0.005 - (0.0300**2 - 0.0280**2) * 0.1)
    assert res.volume == pytest.approx(expected, rel=1e-3)
    assert res.n_openings == 2
    m = inspect_step(res.path)
    assert m.n_volumes == 1
    roles = suggest_roles(m)
    openings = [f for f in m.faces if roles[f.tag] != "wall"]
    assert len(openings) == 2                                       # keine Absätze, keine Linerenden
    assert sorted(round(f.centroid[2] * 1000) for f in openings) == [0, 300]
