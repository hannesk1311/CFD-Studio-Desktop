"""Festigkeitsrechnung, wie sie die Oberfläche startet: Einstellungen, Ablauf, Netz-Ablage, Bilder."""

import shutil

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from cfd_studio.fem.mesh import mesh_current_model  # noqa: E402
from cfd_studio.fem.study import (FemJoint, FemSettings, list_studies, load_mesh, mech_key,  # noqa: E402
                                  new_work_dir, run_study, save_mesh, suggest_size)

needs_ccx = pytest.mark.skipif(shutil.which("ccx") is None, reason="CalculiX (ccx) nicht installiert")


def _blocks(size, clip=None):
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        a = gmsh.model.occ.addBox(0, 0, 0, 0.02, 0.02, 0.02)
        b = gmsh.model.occ.addBox(0.02, 0, 0, 0.02, 0.02, 0.02)
        gmsh.model.occ.synchronize()
        return mesh_current_model(gmsh, {"body1": [a], "body2": [b]}, size), {"body1": "Stahl", "body2": "Alu"}
    finally:
        gmsh.finalize()


def test_settings_roundtrip_and_fits():
    s = FemSettings("run-1", 6.0, {"body1": "steel"},
                    [FemJoint("body1", "body2", "contact", friction=0.2), FemJoint("body1", "body3", "fit", 0.1, 0.0),
                     FemJoint("body2", "body3", "bonded")], clip=[2, -100.0, 50.0])
    s2 = FemSettings.from_dict(s.to_dict())
    assert s2 == s
    fits = {(f.a, f.b): f for f in s2.fits()}
    assert set(fits) == {("body1", "body2"), ("body1", "body3")}
    assert fits[("body1", "body2")].clearance is None and fits[("body1", "body2")].friction == 0.2
    assert fits[("body1", "body3")].clearance == 0.1 and fits[("body1", "body3")].friction is None
    assert "Ausschnitt z" in s2.describe() and "1 Passung" in s2.describe()


def test_material_mapping_and_size():
    assert mech_key("aluminium") == "aluminium"
    assert mech_key("gasket_graphite") == "gasket"
    assert mech_key("irgendwas") == "steel"
    assert suggest_size((0, 0, 0, 0.1, 0.1, 1.2)) == 20.0
    assert suggest_size((0, 0, 0, 0.1, 0.1, 1.2), clip=[2, -1260, -1100]) == 2.5


def test_mesh_file_roundtrip(tmp_path):
    m, names = _blocks(0.01)
    save_mesh(m, tmp_path / "netz.npz", names)
    m2, n2 = load_mesh(tmp_path / "netz.npz")
    assert n2 == names and np.allclose(m2.nodes, m.nodes)
    assert all((m2.elements[b] == m.elements[b]).all() for b in m.elements)
    assert m2.first_element == m.first_element


@needs_ccx
def test_run_study_with_images(tmp_path):
    """Stahl und Aluminium fest verbunden, gleichmäßig 120 °C: Spannung aus der unterschiedlichen
    Wärmedehnung, Kennwerte und Bilder im Ergebnisordner."""
    from cfd_studio.fem.images import FemView, fit_rows, result_rows
    from cfd_studio.solver.openfoam_manager import CaseRunner, LocalBackend

    run = tmp_path / "run-1"
    work = new_work_dir(run)
    s = FemSettings("run-1", 10.0, {"body1": "steel", "body2": "aluminium"}, threads=2)
    select = [{"key": "body1", "name": "Stahl", "bounds": [0, 0, 0, 0.02, 0.02, 0.02]},
              {"key": "body2", "name": "Alu", "bounds": [0.02, 0, 0, 0.04, 0.02, 0.02]}]

    def temps(mesh):
        return np.full(mesh.n_nodes, 120.0), {b: {"t_min": 120.0, "t_max": 120.0} for b in mesh.elements}

    res = run_study(None, select, None, s, work, CaseRunner(LocalBackend()), temps, say=lambda *_: None,
                    mesher=lambda size, clip: _blocks(size))
    assert set(res["bodies"]) == {"body1", "body2"}
    assert res["names"] == {"body1": "Stahl", "body2": "Alu"}
    assert 10.0 < res["bodies"]["body2"]["sigma_max"] < 400.0
    assert list_studies(run) == [work]
    for name in ("1_spannung", "2_sicherheit", "3_verformung", "4_temperatur", "5_schnitt_spannung"):
        assert (work / "bilder" / f"{name}.png").stat().st_size > 5000
    v = FemView(work)
    assert v.u_max > 0 and 0 < min(x for _, x in v.min_safety.values()) < 5.0
    rows = result_rows(res)
    assert rows[0][0] == "Stahl" and len(rows[0]) == 8
    assert fit_rows(res) == []
    _check_paraview_export(work, v)


def _check_paraview_export(work, view):
    """ParaView-Export: je Bauteil ein Block mit allen Feldern, Werte wie in der Anzeige."""
    import pyvista as pv

    from cfd_studio.fem.export import BODY_ID, VECTOR, export_paraview
    from cfd_studio.fem.images import DISP, SAFETY, STRESS, TEMP

    vtm = export_paraview(work)
    assert vtm.exists() and (vtm.parent / "LIESMICH.txt").exists()
    mb = pv.read(str(vtm))
    assert list(mb.keys()) == ["Stahl", "Alu"]
    for i, (body, g) in enumerate(zip(("body1", "body2"), mb), start=1):
        for key in (STRESS, SAFETY, TEMP, DISP, VECTOR):
            assert key in g.point_data
        assert set(np.unique(g.cell_data[BODY_ID])) == {i}
        assert np.isclose(g[STRESS].max(), view.grids[body][STRESS].max())
        assert np.allclose(g[TEMP], 120.0)
        assert (g.compute_cell_sizes(length=False, area=False)["Volume"] > 0).all()


def test_mesh_in_own_process(tmp_path):
    """Vernetzen in eigenem Prozess (gmsh nicht im Nebenfaden der Oberfläche): STEP → netz.npz."""
    from cfd_studio.fem.study import mesh_in_process

    step = tmp_path / "zwei.step"
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setString("Geometry.OCCTargetUnit", "M")
        gmsh.model.occ.addBox(0, 0, 0, 0.02, 0.02, 0.02)
        gmsh.model.occ.addBox(0.02, 0, 0, 0.02, 0.02, 0.02)
        gmsh.model.occ.synchronize()
        gmsh.write(str(step))
    finally:
        gmsh.finalize()
    select = [{"key": "body1", "name": "A", "bounds": [0, 0, 0, .02, .02, .02]},
              {"key": "body2", "name": "B", "bounds": [.02, 0, 0, .04, .02, .02]}]
    lines = []
    mesh, names = mesh_in_process(step, 0.01, select, None, 1, ((-1, -1, -1), (0.03, 1, 1)), tmp_path / "netz.npz",
                                  say=lines.append)
    assert set(mesh.elements) == {"body1", "body2"} and mesh.n_elements > 0
    assert mesh.nodes[:, 0].max() <= 30.0 + 1e-6                  # Ausschnitt bis x = 30 mm
    assert any("Tetraedernetz" in s for s in lines)
    with pytest.raises(RuntimeError, match="Vernetzung"):
        mesh_in_process(tmp_path / "fehlt.step", 0.01, select, None, 1, None, tmp_path / "n2.npz")


def test_load_progress_and_killed_message():
    """Laststufen aus der CalculiX-Ausgabe → Fortschrittsmeldung mit Restzeit; OOM-Abbruch verständlich."""
    from cfd_studio.fem.workflow import LoadProgress, ccx_error

    lines = []
    clock = iter([0.0, 600.0, 1200.0])
    watch = LoadProgress((0.35, 0.92), lines.append)
    watch.clock = lambda: next(clock)
    watch.t0 = watch.clock()
    watch(" increment 2 attempt 1 ")
    watch(" sum of previous increments=2.500000e-01")       # nach 10 min ¼ der Last → noch 30 min
    msg = [s for s in lines if s.startswith("@@")][-1]
    f0, f1, sec, text = msg[2:].split("|", 3)
    assert abs(float(f0) - (0.35 + 0.57 * 0.25)) < 1e-3 and float(f1) == 0.92
    assert abs(float(sec) - 1800.0) < 1.0 and "25 %" in text and "30 Minuten" in text
    watch(" sum of previous increments=2.500000e-01")       # gleicher Stand: keine neue Meldung
    assert len([s for s in lines if s.startswith("@@")]) == 1
    assert "Arbeitsspeicher" in ccx_error("…", -9)
    assert "Rückgabewert 1" in ccx_error("", 1)


@needs_ccx
def test_welded_joint_heat_affected_zone(tmp_path):
    """„geschweißt“: im Aluminium neben der Naht gilt die Dehngrenze der Wärmeeinflusszone (≈ 65 MPa);
    Tabelle (festigkeit.json) und Bild (FemView) bewerten dieselbe kleinste Sicherheit."""
    from cfd_studio.fem.images import FemView
    from cfd_studio.fem.materials import MECH_MATERIALS, mech, yield_at
    from cfd_studio.fem.workflow import HAZ_FILE, haz_nodes
    from cfd_studio.solver.openfoam_manager import CaseRunner, LocalBackend

    mesh, _ = _blocks(5.0)
    mats = {"body1": mech("steel"), "body2": mech("aluminium")}
    near = haz_nodes(mesh, [("body1", "body2")], mats, width=6.0)
    alu = mesh.body_nodes("body2") - 1
    assert near[alu].any() and not near[alu].all()                 # nur der Streifen an der Naht (x = 20 mm)
    assert mesh.nodes[alu[near[alu]], 0].max() <= 26.0 + 1e-6
    assert not near[mesh.body_nodes("body1") - 1].any()            # Stahl: keine Abminderung

    run = tmp_path / "run-1"
    work = new_work_dir(run)
    s = FemSettings("run-1", 10.0, {"body1": "steel", "body2": "aluminium"}, threads=2,
                    joints=[FemJoint("body1", "body2", "welded")])
    assert s.fits() == [] and s.welds() == [("body1", "body2")] and "Schweiß" in s.describe()
    assert FemSettings.from_dict(s.to_dict()).welds() == s.welds()
    select = [{"key": "body1", "name": "Stahl", "bounds": [0, 0, 0, 0.02, 0.02, 0.02]},
              {"key": "body2", "name": "Alu", "bounds": [0.02, 0, 0, 0.04, 0.02, 0.02]}]

    def temps(mesh):
        return np.full(mesh.n_nodes, 120.0), {b: {"t_min": 120.0, "t_max": 120.0} for b in mesh.elements}

    res = run_study(None, select, None, s, work, CaseRunner(LocalBackend()), temps, say=lambda *_: None,
                    mesher=lambda size, clip: _blocks(size), images=False)
    d = res["bodies"]["body2"]
    assert (work / HAZ_FILE).exists() and d["haz_nodes"] > 0 and d["safety_in_haz"]
    assert abs(d["yield_at_safety"] - yield_at(MECH_MATERIALS["aluminium_haz"], 120.0)) < 0.5
    assert abs(d["safety"] - d["yield_at_safety"] / d["sigma_at_safety"]) < 1e-6
    v = FemView(work)
    assert abs(v.min_safety["body2"][1] - min(d["safety"], 5.0)) < 1e-6


def test_refine_slab_in_own_process(tmp_path):
    """Örtlich feiner: Quader zwischen zwei Ebenen, im eigenen Vernetzungsprozess."""
    from cfd_studio.fem.study import mesh_in_process, slab

    assert slab(0, 30.0, 10.0) == ((0.01, -1e3, -1e3), (0.03, 1e3, 1e3))
    step = tmp_path / "block.step"
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setString("Geometry.OCCTargetUnit", "M")
        gmsh.model.occ.addBox(0, 0, 0, 0.06, 0.02, 0.02)
        gmsh.model.occ.synchronize()
        gmsh.write(str(step))
    finally:
        gmsh.finalize()
    select = [{"key": "body1", "name": "A", "bounds": [0, 0, 0, .06, .02, .02]}]
    coarse, _ = mesh_in_process(step, 0.01, select, None, 1, None, tmp_path / "a.npz")
    fine, _ = mesh_in_process(step, 0.01, select, None, 1, None, tmp_path / "b.npz",
                              refine=[(*slab(0, 0.0, 15.0), 0.003)])
    x = fine.nodes[:, 0]
    assert fine.n_nodes > 1.5 * coarse.n_nodes
    assert (x < 15.0).sum() > 2 * (x > 45.0).sum()                 # links (fein) viel dichter als rechts


def test_paraview_mirror_keeps_positive_volume_and_flips_vector():
    """Gespiegeltes Halbmodell: gleiche Werte, Vektor an der Ebene gespiegelt, Elemente nicht umgestülpt."""
    import pyvista as pv

    from cfd_studio.fem.export import _mirrored

    pts = np.array([[1, 0, 0], [2, 0, 0], [1, 1, 0], [1, 0, 1], [1.5, 0, 0], [1.5, 0.5, 0], [1, 0.5, 0],
                    [1, 0, 0.5], [1.5, 0, 0.5], [1, 0.5, 0.5]], dtype=float)
    g = pv.UnstructuredGrid(np.array([10, *range(10)]), np.array([pv.CellType.QUADRATIC_TETRA]), pts)
    g["s"] = np.arange(10.0)
    g["v"] = np.tile([1.0, 2.0, 3.0], (10, 1))
    assert g.compute_cell_sizes()["Volume"][0] > 0
    m = _mirrored(g, 0)
    assert m.n_cells == 2 and m.n_points == 20
    vol = m.compute_cell_sizes(length=False, area=False)["Volume"]
    assert np.allclose(vol, vol[0]) and vol[0] > 0
    assert np.allclose(m.points[10:, 0], -pts[:, 0]) and np.allclose(m["s"][10:], g["s"])
    assert np.allclose(m["v"][10:], [-1.0, 2.0, 3.0])
