"""„Basisnetz anzeigen“: die Linien in der 3D-Ansicht entsprechen dem geschriebenen blockMeshDict."""

from __future__ import annotations

import os
import re

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import numpy as np
import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")

from cfd_studio.meshing.base_grid import grid_lines, single_grid  # noqa: E402
from cfd_studio.solver.cht_case import background_grid, default_setup, write_mesh_case  # noqa: E402
from cfd_studio.tests.test_property_manager import app, panel, window  # noqa: E402,F401
from cfd_studio.tests.test_simulations import _geo  # noqa: E402


def _block_mesh(path):
    text = path.read_text(encoding="utf-8")
    verts = np.array([[float(v) for v in line.split()] for line in
                      re.findall(r"\n    \(([^()]*)\)", text.split("blocks")[0])])
    n = [int(v) for v in re.search(r"hex \([\d ]+\) \((\d+) (\d+) (\d+)\)", text).groups()]
    return verts.min(axis=0), verts.max(axis=0), n


@pytest.mark.parametrize("symmetry, stretch", [("", 1.0), ("", 3.0), ("y0", 1.0), ("y0", 2.0)])
def test_assembly_grid_is_the_one_in_blockmeshdict(tmp_path, symmetry, stretch):
    geo = _geo()
    geo.bounds = (0.0, 0.0, 0.0, 0.203, 0.0517, 0.049)
    geo.symmetry = symmetry
    (tmp_path / "geo").mkdir()
    (tmp_path / "geo" / geo.surface).write_text(
        "solid fluid1__aussen\n facet normal 0 0 0\n  outer loop\n   vertex 0 0 0\n   vertex 1 0 0\n"
        "   vertex 0 1 0\n  endloop\n endfacet\nendsolid fluid1__aussen\n", encoding="ascii")
    setup = default_setup(geo)
    setup.cell_size, setup.axial_stretch = 0.008, stretch
    write_mesh_case(tmp_path / "case", geo, tmp_path / "geo", setup)
    lo, hi, n = _block_mesh(tmp_path / "case" / "system" / "blockMeshDict")
    origin, sizes, count = background_grid(geo, setup)[:3]
    assert list(count) == n
    np.testing.assert_allclose(origin, lo, atol=1e-6)
    np.testing.assert_allclose(origin + np.array(count) * sizes, hi, atol=1e-6)


def test_single_grid_is_the_one_in_blockmeshdict(window, tmp_path):
    from cfd_studio.meshing.snappy import write_mesh_files

    settings = window.mesh_panel.settings()
    write_mesh_files(tmp_path / "case", window.geometry, settings)
    lo, hi, n = _block_mesh(tmp_path / "case" / "system" / "blockMeshDict")
    origin, sizes, count = single_grid(window.geometry, settings)
    assert list(count) == n
    np.testing.assert_allclose(origin, lo, atol=1e-6)
    np.testing.assert_allclose(origin + np.array(count) * sizes, hi, atol=1e-6)


def test_grid_lines_cover_three_planes_and_the_box():
    lines = grid_lines(np.zeros(3), np.array([0.01, 0.01, 0.02]), (4, 6, 5))
    assert lines.n_lines > 0
    np.testing.assert_allclose(lines.bounds, (0, 0.04, 0, 0.06, 0, 0.1))
    pts = np.asarray(lines.points)
    assert np.any(np.isclose(pts[:, 0], 0.02)) and np.any(np.isclose(pts[:, 2], 0.04))    # Schnittebenen


def test_grid_lines_stay_small_for_huge_grids():
    """Sehr feine Netze: nicht jede Linie zeichnen, sonst steht die Grafik."""
    lines = grid_lines(np.zeros(3), np.full(3, 1e-4), (5000, 5000, 5000))
    assert lines.n_lines < 3000


def test_view_shows_and_hides_base_mesh(window, app, monkeypatch):
    drawn = []                                                   # Namen der Teile je gezeichneter Szene
    render = window.view3d._render_offscreen

    def spy(path, scene, *args):
        def seen(p):
            scene(p)
            drawn.append(set(p.renderer.actors))
        render(path, seen, *args)

    monkeypatch.setattr(window.view3d, "_render_offscreen", spy)
    assert window.view3d.base_grid is None
    window.act_base_mesh.setChecked(True)
    app.processEvents()
    first = window.view3d.base_grid
    assert first is not None and window.view3d.mode == "geometry"
    assert "basisnetz" in drawn[-1]
    window.mesh_panel.cells_per_d.setValue(window.mesh_panel.cells_per_d.value() * 2)
    app.processEvents()
    assert window.view3d.base_grid.n_lines > first.n_lines                      # feiner → mehr Linien
    window.act_base_mesh.setChecked(False)
    app.processEvents()
    assert window.view3d.base_grid is None and "basisnetz" not in drawn[-1]


def test_assembly_base_mesh_follows_cell_size(app, tmp_path):
    from cfd_studio.app.config import AppSettings
    from cfd_studio.core import project_manager as pm
    from cfd_studio.ui.main_window import MainWindow

    w = MainWindow(AppSettings(view3d="static"), settings_file=tmp_path / "s.json", backend_factory=lambda s: None)
    project = pm.create_project(tmp_path, "A")
    project.analysis = "assembly"
    pm.save_project(project)
    w._load_project_into_ui(project)
    w.cht.geo = _geo()
    w.cht._load_into_ui()
    w.cht.geo = _geo()
    w.cht.cell.setValue(10.0)
    w.act_base_mesh.setChecked(True)
    first = w.cht.view3d.base_grid
    assert first is not None
    w.cht.cell.setValue(5.0)
    assert w.cht.view3d.base_grid.n_lines > first.n_lines
    w.act_base_mesh.setChecked(False)
    assert w.cht.view3d.base_grid is None
    w.modified = False
    w.close()
