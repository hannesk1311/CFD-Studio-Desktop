"""Tests für Testgeometrie, snappyHexMesh-Einstellungen und Netzqualität."""

import json
import math

import numpy as np
import pytest

from cfd_studio.geometry.test_models import BendGeometry, standard_bend
from cfd_studio.meshing.mesh_quality import (
    MeshQuality, assess, parse_check_mesh, parse_layer_coverage,
)
from cfd_studio.meshing.mesh_settings import SnappySettings
from cfd_studio.meshing.snappy import background_block_mesh_dict, snappy_dict
from cfd_studio.physics.models import Severity
from cfd_studio.postprocessing import calculations as calc


# ---------------------------------------------------------------- Geometrie
def test_bend_validation():
    with pytest.raises(ValueError):
        BendGeometry(0.05, 0.02, 0.1, 0.1)  # Krümmungsradius < Rohrradius
    with pytest.raises(ValueError):
        BendGeometry(0.05, 0.075, 0.1, 0.1, angle_deg=200)


def test_centerline_is_continuous_and_tangent():
    g = standard_bend()
    s = np.linspace(0, g.centerline_length, 2001)
    pts, tan = g.centerline(s)
    step = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    assert step.max() == pytest.approx(s[1] - s[0], rel=1e-3)  # keine Sprünge
    np.testing.assert_allclose(np.linalg.norm(tan, axis=1), 1.0)
    np.testing.assert_allclose(g.inlet_centre, [-g.inlet_length, 0, 0], atol=1e-12)
    np.testing.assert_allclose(g.outlet_direction, [0, 1, 0], atol=1e-12)
    assert g.outlet_centre[1] == pytest.approx(g.bend_radius + g.outlet_length)


def test_location_in_mesh_lies_inside():
    g = standard_bend()
    p = g.location_in_mesh()
    assert np.hypot(p[1], p[2]) < 0.5 * g.radius
    assert -g.inlet_length < p[0] < 0


def test_surface_closed_with_correct_volume(tmp_path):
    pv = pytest.importorskip("pyvista")
    g = standard_bend()
    path = g.write_stl(tmp_path / "bend.stl")
    text = path.read_text()
    for region in ("inlet", "outlet", "wall"):
        assert f"solid {region}" in text
    surf = pv.read(path).clean()
    assert surf.is_manifold
    expected = math.pi * g.radius**2 * g.centerline_length
    assert surf.volume == pytest.approx(expected, rel=0.005)  # Polygonfehler < 0,5 %


# --------------------------------------------------------------- Einstellungen
def test_snappy_settings():
    s = SnappySettings(cells_per_diameter=10, surface_level=1, n_layers=3,
                       expansion_ratio=1.2, final_layer_thickness=0.4)
    assert s.base_cell_size(0.05) == pytest.approx(0.005)
    assert s.wall_cell_size(0.05) == pytest.approx(0.0025)
    assert s.first_layer_thickness(0.05) == pytest.approx(0.4 * 0.0025 / 1.2**2)
    assert s.refined(1.5).cells_per_diameter == pytest.approx(15)
    assert SnappySettings.from_dict(s.to_dict()) == s
    with pytest.raises(ValueError):
        SnappySettings(cells_per_diameter=2)


def test_snappy_dict_content():
    s = SnappySettings(n_layers=0)
    text = snappy_dict("geometry.stl", np.array([0.1, 0.2, 0.3]), s)
    assert "addLayers       false;" in text
    assert "locationInMesh (0.1 0.2 0.3);" in text
    for region in ("inlet", "outlet", "wall"):
        assert f"{region} {{ name {region}; }}" in text
    assert "patchInfo { type wall; }" in text
    assert '"geometry.eMesh"' in text


def test_background_mesh_has_cubic_cells():
    text = background_block_mesh_dict(np.array([0.0, 0.0, 0.0]), np.array([1.0, 0.5, 0.21]), 0.1)
    assert "(10 5 3)" in text
    assert "(1 0.5 0.3)" in text  # auf ganze Zellen erweitert


# --------------------------------------------------------------- Netzqualität
CHECK_MESH_OK = """\
Mesh stats
    points:           145536
    cells:            130248
    hexahedra:     115497
    prisms:        7592
    polyhedra:     7151
Checking geometry...
    Max aspect ratio = 21.3 OK.
    Mesh non-orthogonality Max: 44.4306944 average: 7.693523485
    Max skewness = 0.5049896667 OK.

Mesh OK.
"""

CHECK_MESH_BAD = """\
    cells:            1000
 ***High aspect ratio cells found, Max aspect ratio: 1500, number of cells 3
    Mesh non-orthogonality Max: 83.2 average: 20.1
 ***Max skewness = 9.1, 4 highly skew faces detected
Failed 2 mesh checks.
"""


def test_parse_check_mesh_ok():
    q = parse_check_mesh(CHECK_MESH_OK)
    assert (q.cells, q.hexahedra, q.prisms, q.polyhedra) == (130248, 115497, 7592, 7151)
    assert q.max_non_ortho == pytest.approx(44.43, abs=0.01)
    assert q.avg_non_ortho == pytest.approx(7.69, abs=0.01)
    assert q.max_skewness == pytest.approx(0.505, abs=0.001)
    assert q.mesh_ok and q.failed_checks == 0
    issues = assess(q)
    assert [i.severity for i in issues] == [Severity.INFO]
    assert "130.248 Zellen" in issues[0].message


CHECK_MESH_SKEW = """\
    cells:            23063
    Mesh non-orthogonality Max: 62.37 average: 8.34
 ***Max skewness = 6.363257944, 29 highly skew faces detected which may impair the quality of the results
Failed 1 mesh checks.
"""

CHECK_MESH_BROKEN = """\
    cells:            1000
 ***Zero or negative cell volume detected.  Minimum negative volume: -1e-12, Number of negative volume cells: 2
Failed 1 mesh checks.
"""


def test_parse_check_mesh_bad():
    q = parse_check_mesh(CHECK_MESH_BAD)          # nur Qualitätskennzahlen, aber über den Fehlergrenzen
    assert q.failed_checks == 2 and q.mesh_ok
    assert len(q.check_messages) == 2
    codes = {i.code: i.severity for i in assess(q)}
    assert "mesh_failed" not in codes
    assert codes["non_ortho"] is Severity.ERROR
    assert codes["skewness"] is Severity.ERROR


def test_check_mesh_soft_and_hard_failures():
    q = parse_check_mesh(CHECK_MESH_SKEW)          # einzelne schiefe Flächen: Warnung, Rechnung möglich
    assert q.mesh_ok
    codes = {i.code: i.severity for i in assess(q)}
    assert codes == {"mesh_summary": Severity.INFO, "skewness": Severity.WARNING}
    q = parse_check_mesh(CHECK_MESH_BROKEN)        # negative Volumen: echter Fehler
    assert not q.mesh_ok
    assert {i.code: i.severity for i in assess(q)}["mesh_failed"] is Severity.ERROR


def test_layer_coverage():
    log = "Extruding 900 out of 1000 faces (90%).\n...\nExtruding 800 out of 1000 faces (80%).\n"
    assert parse_layer_coverage(log) == pytest.approx(80.0)
    assert parse_layer_coverage("keine Schichten") is None
    q = MeshQuality(cells=10, mesh_ok=True, layer_coverage=80.0)
    assert any(i.code == "layers" and i.severity is Severity.WARNING for i in assess(q))


# ---------------------------------------------------------- Bogenkorrelationen
def test_bend_loss_correlations():
    # Idelchik, 90°, R/D = 1,5: A1·B1 = 0,21/√1,5 ≈ 0,171 plus Reibung im Bogen
    f = calc.friction_factor(1e6)
    assert calc.bend_loss_idelchik(1e6, 1.5) == pytest.approx(0.21 / math.sqrt(1.5) + 0.0175 * f * 90 * 1.5)
    k_low, k_high = calc.bend_loss_rennels_hudson(5e4, 1.5), calc.bend_loss_rennels_hudson(1e6, 1.5)
    assert 0.2 < k_low < 0.3 and k_high < k_low  # Verlust sinkt mit Re
    assert calc.bend_loss_rennels_hudson(5e4, 3.0, 45) < calc.bend_loss_rennels_hudson(5e4, 3.0, 90)


# ----------------------------------------------------- lokale Netze / Stufen
from cfd_studio.meshing.mesh_settings import GLOBAL_LEVELS, LocalRefinement  # noqa: E402
from cfd_studio.meshing.snappy import local_refinement_entries  # noqa: E402


def test_local_refinement_validation():
    with pytest.raises(ValueError):
        LocalRefinement("faces", 2)                         # keine Flächen
    with pytest.raises(ValueError):
        LocalRefinement("box", 2, point1=(0, 0, 0), point2=(1, -1, 1))
    with pytest.raises(ValueError):
        LocalRefinement("sphere", 2, radius=0)
    with pytest.raises(ValueError):
        LocalRefinement("cylinder", 2, point1=(0, 0, 0), point2=(0, 0, 0), radius=1)
    with pytest.raises(ValueError):
        LocalRefinement("box", 9, point1=(0, 0, 0), point2=(1, 1, 1))


def test_local_refinement_geometry():
    cyl = LocalRefinement("cylinder", 2, point1=(0, 0, 0), point2=(0, 0, 2), radius=0.5)
    assert cyl.volume() == pytest.approx(math.pi * 0.25 * 2)
    inside = cyl.contains(np.array([[0, 0, 1], [0.6, 0, 1], [0, 0, 2.1], [0.3, 0.3, 0.1]]))
    assert inside.tolist() == [True, False, False, True]
    sph = LocalRefinement("sphere", 1, point1=(1, 1, 1), radius=1)
    assert sph.bounds() == ((0, 0, 0), (2, 2, 2))
    box = LocalRefinement("box", 3, point1=(0, 0, 0), point2=(1, 2, 3))
    assert box.volume() == pytest.approx(6)
    assert "mm" in box.describe()


def test_settings_roundtrip_with_refinements():
    s = SnappySettings(gap_cells=4, refinements=(
        LocalRefinement("faces", 2, name="Bogen", faces=(3, 4)),
        LocalRefinement("cylinder", 3, point1=(0, 0, 0), point2=(0, 0.1, 0), radius=0.02),
    ))
    again = SnappySettings.from_dict(json.loads(json.dumps(s.to_dict())))
    assert again == s
    assert SnappySettings.from_dict({"cells_per_diameter": 9}).global_level is None  # altes Format


def test_global_levels_monotonic():
    s = SnappySettings()
    sizes = [s.with_level(lv).wall_cell_size(0.05) for lv in sorted(GLOBAL_LEVELS)]
    assert sizes == sorted(sizes, reverse=True)
    assert s.with_level(5).global_level == 5
    assert s.refined(1.5).global_level is None


def test_snappy_dict_local_and_gap_entries():
    s = SnappySettings(cells_per_diameter=10, gap_cells=4, gap_max_level=3, refinements=(
        LocalRefinement("faces", 2, faces=(3,), distance_cells=3),
        LocalRefinement("box", 2, point1=(0, 0, 0), point2=(0.1, 0.1, 0.1)),
        LocalRefinement("cylinder", 3, point1=(0, 0, 0), point2=(0, 0.1, 0), radius=0.02),
        LocalRefinement("sphere", 1, point1=(0.01, 0, 0), radius=0.03),
    ))
    geom, regions = local_refinement_entries(s, 0.05)
    assert "local0.stl" in geom and "type searchableBox;" in geom
    assert "type searchableCylinder;" in geom and "type searchableSphere;" in geom
    assert "mode distance;" in regions and "levels ((0.00375 2));" in regions  # 3 × D/10/4
    assert regions.count("mode inside;") == 3
    text = snappy_dict("geometry.stl", np.zeros(3), s, 0.05)
    assert "gapLevel (4 0 3);" in text and "gapMode mixed;" in text
    assert "nCellsBetweenLevels 4;" in text
    assert "gapLevel" not in snappy_dict("geometry.stl", np.zeros(3), SnappySettings(), 0.05)
