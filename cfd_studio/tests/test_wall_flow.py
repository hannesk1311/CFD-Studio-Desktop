"""Wandseite: ideale, raue und bewegte Wand; einzelne Flächen anklicken."""

from __future__ import annotations

import numpy as np
import pytest

from cfd_studio.solver.cht_case import ChtWallCondition
from cfd_studio.tests.test_boundary_page import app, choices, classic, panel  # noqa: F401  (Fixtures)
from cfd_studio.ui.wall_flow import face_label, nearest_face


def quad(x0, x1, z=0.0):
    a, b, c, d = (x0, 0, z), (x1, 0, z), (x1, 0.1, z), (x0, 0.1, z)
    return np.array([[a, b, c], [a, c, d]], float)


def test_nearest_face_and_label():
    from types import SimpleNamespace

    tri = {"f1": quad(0, 0.1), "f2": quad(0.1, 0.2), "f3": np.zeros((0, 3, 3))}
    assert nearest_face(tri, (0.05, 0.05, 0.001)) == "f1" and nearest_face(tri, (0.19, 0.05, 0)) == "f2"
    geo = SimpleNamespace(cad_faces=[{"id": "f1", "patch": "body1__aussen", "area": 0.0023}],
                          bodies=[SimpleNamespace(key="body1", name="Rohr")])
    assert face_label(geo, "f1") == "Fläche f1 – Rohr, Außenfläche (23 cm²)"
    assert face_label(geo, "f9") == "Fläche f9"


def open_wall(p):
    classic(p)
    choices(p)["Wandbedingung …"]()
    assert p.walls
    return p.wall_list.currentRow()


def test_wall_flow_fields_are_stored(panel):  # noqa: F811
    row = open_wall(panel)
    group = panel.w_flow_group
    group.rough.setValue(50)
    group.moving.setChecked(True)
    group.velocity[0].setValue(1.5)
    w = panel.walls[row]
    assert w.roughness == 50 and w.velocity == [1.5, 0.0, 0.0] and not w.slip
    group.kind.setCurrentIndex(1)                          # ideale Wand: keine Rauheit, keine Bewegung
    w = panel.walls[row]
    assert w.slip and w.roughness == 0 and w.velocity is None
    panel._apply_wall_preset(1)
    assert panel.walls[row].slip                           # Vorlage ändert nur die Wärmeangaben


def test_click_adds_and_removes_a_face(panel, monkeypatch):  # noqa: F811
    from cfd_studio.geometry import cht_geometry

    row = open_wall(panel)
    path = panel.project.geometry_dir() / "cad_faces.npz"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    monkeypatch.setattr(cht_geometry, "load_face_triangles", lambda d: {"f1": quad(0, 0.1), "f2": quad(0.1, 0.2)},
                        raising=False)
    panel.w_flow_group.pick.setChecked(True)
    panel.view3d.last_pick = np.array((0.15, 0.05, 0.0))
    assert panel._pick_wall_face()
    assert "face:f2" in panel.walls[row].targets
    texts = [panel.w_targets.item(i).text() for i in range(panel.w_targets.count())]
    assert any(t.startswith("Fläche f2") for t in texts)
    assert len(panel._wall_face_overlays()) == 1
    assert "face:f2" in [t for w in panel.current_setup().walls for t in w.targets]
    assert panel._pick_wall_face()
    assert "face:f2" not in panel.walls[row].targets
    assert panel._wall_face_overlays() == []


def test_fields_without_ui_survive_and_picking_stays_on_the_wall_page(panel):  # noqa: F811
    row = open_wall(panel)
    setup = panel.current_setup()
    setup.porous_media = {"Sieb": {"curve": [[1.0, 50.0]], "direction": "x"}}
    setup.internal_fans = [{"name": "L1", "fluid": setup.fluids[0].name, "axis": "x", "position": 0.1,
                            "direction": 1, "curve": [[0.0, 100.0], [0.01, 0.0]]}]
    panel._fill_tables(setup)
    out = panel.current_setup()
    assert out.porous_media == setup.porous_media and out.internal_fans == setup.internal_fans
    panel.add_wall(ChtWallCondition("Fläche", ["face:f1"]))
    panel.select_page("fluids")
    assert panel._wall_face_overlays() == []
