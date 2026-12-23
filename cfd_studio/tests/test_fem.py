"""Festigkeitsrechnung (CalculiX): Netz, Eingabedatei, Ergebnisse gegen analytische Lösungen."""

import shutil
import subprocess

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from cfd_studio.fem.deck import Connection, FemCase, Support, write_deck  # noqa: E402
from cfd_studio.fem.materials import MECH_MATERIALS, yield_at  # noqa: E402
from cfd_studio.fem.mesh import mesh_current_model  # noqa: E402
from cfd_studio.fem.results import body_results, read_frd, von_mises  # noqa: E402
from cfd_studio.fem.thermal import SolidField, map_to_nodes, mirror_for_full_model  # noqa: E402
from cfd_studio.fem.workflow import touching_pairs  # noqa: E402

needs_ccx = pytest.mark.skipif(shutil.which("ccx") is None, reason="CalculiX (ccx) nicht installiert")


def _bar(size=0.005):
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        b = gmsh.model.occ.addBox(0, 0, 0, 0.1, 0.02, 0.02)
        gmsh.model.occ.synchronize()
        return mesh_current_model(gmsh, {"stab": [b]}, size)
    finally:
        gmsh.finalize()


def _two_blocks():
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        a = gmsh.model.occ.addBox(0, 0, 0, 0.02, 0.02, 0.02)
        b = gmsh.model.occ.addBox(0.02, 0, 0, 0.02, 0.02, 0.02)      # berührt a bei x = 20 mm
        c = gmsh.model.occ.addBox(0.1, 0, 0, 0.02, 0.02, 0.02)       # weit weg
        gmsh.model.occ.synchronize()
        return mesh_current_model(gmsh, {"a": [a], "b": [b], "c": [c]}, 0.008)
    finally:
        gmsh.finalize()


def test_mesh_is_quadratic_positive_and_separate():
    m = _two_blocks()
    assert set(m.elements) == {"a", "b", "c"}
    for el in m.elements.values():
        assert el.shape[1] == 10
        p = m.nodes[el[:, :4] - 1]
        vol = np.einsum("ij,ij->i", np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), p[:, 3] - p[:, 0])
        assert (vol > 0).all()
        # Mittelknoten 5 (Index 4) liegt auf Kante 1-2, Knoten 9 (Index 8) auf Kante 2-4 (CalculiX-Reihenfolge)
        mid = m.nodes[el[:, 4] - 1]
        assert np.allclose(mid, (m.nodes[el[:, 0] - 1] + m.nodes[el[:, 1] - 1]) / 2, atol=1e-6)
        mid = m.nodes[el[:, 8] - 1]
        assert np.allclose(mid, (m.nodes[el[:, 1] - 1] + m.nodes[el[:, 3] - 1]) / 2, atol=1e-6)
    # Teile sind nicht verschmolzen: keine gemeinsamen Knoten
    assert not set(m.body_nodes("a")) & set(m.body_nodes("b"))
    pairs = {(x, y) for x, y, _ in touching_pairs(m)} | {(y, x) for x, y, _ in touching_pairs(m)}
    assert ("a", "b") in pairs and ("a", "c") not in pairs and ("b", "c") not in pairs


def test_von_mises_and_yield():
    s = np.array([[100.0, 0, 0, 0, 0, 0], [0, 0, 0, 50.0, 0, 0]])
    assert np.allclose(von_mises(s), [100.0, 50.0 * 3 ** 0.5])
    al = MECH_MATERIALS["aluminium"]
    assert yield_at(al, 20) == al.yield_20 and yield_at(al, 175) < yield_at(al, 100)


def test_temperature_mapping_and_mirror():
    pts = np.array([[x, y, 0.0] for x in range(-10, 1) for y in range(0, 11)], dtype=float)
    f = SolidField("fest_x", pts, 20.0 + 3.0 * pts[:, 1], "test")
    t, d = map_to_nodes(f, np.array([[-5.0, 4.0, 0.0], [-2.0, 7.0, 0.0]]))
    assert np.allclose(t, [32.0, 41.0]) and d.max() < 1e-9
    full = mirror_for_full_model(f, ("x", -1))
    t2, _ = map_to_nodes(full, np.array([[5.0, 4.0, 0.0]]))       # gespiegelte Seite x > 0
    assert np.isclose(t2[0], 32.0)


@needs_ccx
def test_clamped_bar_thermal_stress(tmp_path):
    """Stab in Längsrichtung eingespannt, gleichmäßig +100 K: σ = −E·α·ΔT."""
    m = _bar()
    x = m.nodes[:, 0]
    sup = [Support(np.where(np.abs(x) < 1e-6)[0] + 1, (1,), "L"),
           Support(np.where(np.abs(x - 100) < 1e-6)[0] + 1, (1,), "R"),
           Support(np.where(np.abs(m.nodes[:, 1]) < 1e-6)[0] + 1, (2,), "Y"),
           Support(np.where(np.abs(m.nodes[:, 2]) < 1e-6)[0] + 1, (3,), "Z")]
    st = MECH_MATERIALS["steel"]
    case = FemCase(m, {"stab": st}, np.full(m.n_nodes, 120.0), supports=sup)
    write_deck(case, tmp_path / "job.inp")
    r = subprocess.run(["ccx", "-i", "job"], cwd=tmp_path, capture_output=True, text=True, timeout=300)
    assert "Job finished" in r.stdout
    frd = read_frd(tmp_path / "job.frd")
    sxx = frd.field("STRESS").values[:, 0]
    assert np.allclose(sxx, -st.youngs * st.expansion * 100.0, rtol=2e-3)
    res = body_results(m, frd, case.temperatures)["stab"]
    assert abs(res.sigma_max - 252.0) < 1.0 and res.t_max == 120.0


@needs_ccx
def test_free_bar_no_stress_with_soft_springs(tmp_path):
    """Frei gelagert (nur weiche Federn): reine Wärmedehnung, praktisch keine Spannung."""
    m = _bar(0.01)
    al = MECH_MATERIALS["aluminium"]
    case = FemCase(m, {"stab": al}, np.full(m.n_nodes, 220.0))
    write_deck(case, tmp_path / "job.inp")
    r = subprocess.run(["ccx", "-i", "job"], cwd=tmp_path, capture_output=True, text=True, timeout=300)
    assert "Job finished" in r.stdout
    res = body_results(m, read_frd(tmp_path / "job.frd"), case.temperatures)["stab"]
    assert res.sigma_max < 0.5                                    # MPa
    free = al.expansion * 200.0 * np.linalg.norm([100, 20, 20])   # Längenänderung der Diagonale
    assert 0.3 * free < res.disp_max < 1.2 * free


@needs_ccx
def test_bonded_blocks_tie(tmp_path):
    """Zwei verklebte Blöcke (Stahl/Aluminium) bei gleicher Temperatur: Spannung aus Dehnungsunterschied."""
    m = _two_blocks()
    st, al = MECH_MATERIALS["steel"], MECH_MATERIALS["aluminium"]
    m.elements.pop("c")
    m.first_element.pop("c")
    case = FemCase(m, {"a": st, "b": al}, np.full(m.n_nodes, 120.0),
                   connections=[Connection("bonded", "a", "b", tolerance=0.3)])
    info = write_deck(case, tmp_path / "job.inp")
    assert info["connections"][0]["slave_faces"] > 0
    r = subprocess.run(["ccx", "-i", "job"], cwd=tmp_path, capture_output=True, text=True, timeout=300)
    assert "Job finished" in r.stdout, r.stdout[-800:]
    res = body_results(m, read_frd(tmp_path / "job.frd"), case.temperatures)
    # Verbindung wirkt: deutliche Spannung, aber unter der voll behinderten Dehnung
    assert 10.0 < res["b"].sigma_max < al.youngs * al.expansion * 100.0 * 1.5


def _quarter_rings(size=0.006):
    """Viertel eines Rings (r 60…73,5 mm) in einem Rohr (73,5…90 mm), 8 mm hoch – CAD-Maß ohne Spiel."""
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ

        def ann(r1, r2):
            o = occ.addCylinder(0, 0, 0, 0, 0, 0.008, r2, angle=np.pi / 2)
            i = occ.addCylinder(0, 0, 0, 0, 0, 0.008, r1, angle=np.pi / 2)
            return occ.cut([(3, o)], [(3, i)])[0][0][1]

        ring, tube = ann(0.060, 0.0735), ann(0.0735, 0.090)
        occ.synchronize()
        return mesh_current_model(gmsh, {"ring": [ring], "rohr": [tube]}, size)
    finally:
        gmsh.finalize()


@needs_ccx
@pytest.mark.parametrize("clearance,friction", [(0.1, None), (0.5, None), (0.1, 0.3)])
def test_clearance_fit_matches_lame(tmp_path, clearance, friction):
    """Ring 220 °C im Rohr 20 °C (Aluminium): freie Aufweitung 0,344 mm. Spiel 0,5 mm bleibt offen
    (keine Spannung), Spiel 0,1 mm schließt sich – Fugenpressung nach Lamé 22,9 MPa."""
    from cfd_studio.fem.workflow import FitSpec, build_connections, fit_pressure

    m = _quarter_rings()
    al = MECH_MATERIALS["aluminium"]
    t = np.full(m.n_nodes, 20.0)
    t[m.body_nodes("ring") - 1] = 220.0
    x = m.nodes
    sup = [Support(np.where(np.abs(x[:, k]) < 1e-6)[0] + 1, (k + 1,), f"S{k}") for k in range(3)]
    conns = build_connections(m, [FitSpec("ring", "rohr", clearance, friction)])
    assert [c.kind for c in conns] == ["contact"]
    case = FemCase(m, {"ring": al, "rohr": al}, t, connections=conns, supports=sup, soft_springs=False)
    info = write_deck(case, tmp_path / "job.inp")
    assert info["connections"][0]["slave_faces"] > 50
    r = subprocess.run(["ccx", "-i", "job"], cwd=tmp_path, capture_output=True, text=True, timeout=600)
    assert "Job finished" in r.stdout, r.stdout[-800:]
    frd = read_frd(tmp_path / "job.frd")
    p = fit_pressure(m, frd, conns[0], tmp_path / "job.inp")
    res = body_results(m, frd, t)
    assert p["closed"] == (clearance < 0.344)
    if clearance > 0.344:
        assert p["pressure_mean"] < 1.0 and res["rohr"].sigma_max < 1.0
        assert abs(p["gap_mean"] - (clearance - 0.344)) < 0.03     # Restspalt nach der Aufweitung
    else:
        assert abs(p["pressure_mean"] - 22.9) < 0.15 * 22.9


def test_inverted_curved_element_is_straightened():
    """Mittelknoten weit über die Gegenseite gebogen → Element ungültig; nach dem Begradigen gültig."""
    from cfd_studio.fem.mesh import FemMesh, invalid_elements, straighten_invalid

    corners = np.array([[0, 0, 0], [10, 0, 0], [0, 10, 0], [0, 0, 10]], float)
    edges = ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))
    mids = np.array([(corners[i] + corners[j]) / 2 for i, j in edges])
    nodes = np.vstack([corners, mids])
    el = np.arange(1, 11)[None, :]
    m = FemMesh(nodes=nodes.copy(), elements={"a": el}, first_element={"a": 1})
    assert not invalid_elements(m.nodes, el).any()
    m.nodes[4] = [5.0, 0.0, 12.0]                                # Mittelknoten Kante 1-2 weit nach oben
    assert invalid_elements(m.nodes, el).all()
    assert straighten_invalid(m) == 1
    assert not invalid_elements(m.nodes, el).any()
    assert np.allclose(m.nodes, nodes)


def test_clearance_keeps_nodes_off_the_fit_and_unflipped():
    """Übermaß einarbeiten: Knoten weit weg von der Gegenfläche bleiben stehen, und kippt ein Element
    durch die Verschiebung, wird sie für seine Knoten zurückgenommen."""
    from cfd_studio.fem.deck import _revert_flipped, apply_clearance, facing_faces
    from cfd_studio.fem.mesh import FemMesh, invalid_elements

    m = _quarter_rings(0.008)
    fs, fm = facing_faces(m, "ring", "rohr", 0.3)
    new, gap, shift = apply_clearance(m, m.nodes, fs, fm, -0.05)
    moved = np.any(new != m.nodes, axis=1)
    assert moved.any() and shift < 0.3                                 # nur Hundertstel bis Zehntel
    assert np.all(np.hypot(*m.nodes[moved, :2].T) > 73.5 - 0.3)       # nur Knoten am Außenradius des Rings
    for el in m.elements.values():
        assert not (invalid_elements(new, el) & ~invalid_elements(m.nodes, el)).any()

    # Facettenfehler: grob vernetzt weicht die runde Passfläche um Zehntel ab → Warnung bei 0,05 mm Übermaß
    from cfd_studio.fem.deck import facet_error
    from cfd_studio.fem.workflow import coarse_fit

    coarse = facet_error(m, m.nodes, fs, fm)
    assert coarse > 0.05 and coarse_fit({"facet_error": coarse, "clearance": -0.05})
    fine = _quarter_rings(0.002)
    ffs, ffm = facing_faces(fine, "ring", "rohr", 0.3)
    assert facet_error(fine, fine.nodes, ffs, ffm) < 0.3 * coarse

    corners = np.array([[0, 0, 0], [10, 0, 0], [0, 10, 0], [0, 0, 10]], float)
    edges = ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))
    nodes = np.vstack([corners, [(corners[i] + corners[j]) / 2 for i, j in edges]])
    t = FemMesh(nodes=nodes.copy(), elements={"a": np.arange(1, 11)[None, :]}, first_element={"a": 1})
    pushed = nodes.copy()
    pushed[3] = [0.0, 0.0, -5.0]                                       # Spitze durch die Grundfläche
    kept = _revert_flipped(t, nodes, pushed, np.array([3]))
    assert not kept.any() and np.allclose(pushed, nodes)


def test_local_refinement_box():
    """Netzverfeinerung in einem Quader: dort deutlich kürzere Kanten als außerhalb."""
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        b = gmsh.model.occ.addBox(0, 0, 0, 0.1, 0.02, 0.02)
        gmsh.model.occ.synchronize()
        m = mesh_current_model(gmsh, {"stab": [b]}, 0.01, refine=[((-1, -1, -1), (0.02, 1, 1), 0.002)])
    finally:
        gmsh.finalize()
    el = m.elements["stab"]
    p = m.nodes[el[:, :4] - 1]
    edge = np.linalg.norm(p[:, 1] - p[:, 0], axis=1)
    cx = p.mean(axis=1)[:, 0]
    assert np.median(edge[cx < 15]) < 0.5 * np.median(edge[cx > 50])
