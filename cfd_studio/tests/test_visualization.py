"""Tests der 3D-Darstellung an einem sehr kleinen, echt gerechneten Fall."""

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"  # ohne Grafikkarte kein OpenGL-Fenster
pv = pytest.importorskip("pyvista")

from cfd_studio.core.validation_manager import run_pipe_validation  # noqa: E402
from cfd_studio.physics.materials import WATER_20C  # noqa: E402
from cfd_studio.physics.models import PipeMesh, PipeSetup, TurbulenceModel  # noqa: E402
from cfd_studio.postprocessing import visualization as vis  # noqa: E402
from cfd_studio.solver import foam_io  # noqa: E402
from cfd_studio.solver.openfoam_manager import CaseRunner, detect_local_backend  # noqa: E402

backend = detect_local_backend()
pytestmark = pytest.mark.skipif(backend is None, reason="OpenFOAM nicht installiert")

SETUP = PipeSetup(
    diameter=0.05, length=1.0, fluid=WATER_20C, inlet_velocity=1.0,
    turbulence=TurbulenceModel.K_OMEGA_SST,
    mesh=PipeMesh(n_core=6, n_radial=4, n_axial=40, wall_grading=1.5),  # 2 400 Zellen
)


@pytest.fixture(scope="module")
def case(tmp_path_factory):
    d = tmp_path_factory.mktemp("vis") / "case"
    run_pipe_validation(SETUP, d, CaseRunner(backend))
    return d


@pytest.fixture(scope="module")
def data(case):
    return vis.load_case_result(case, SETUP.fluid.density)


def test_fields_and_pressure_in_pascal(data, case):
    assert {"U_mag", "U_z", "p_pa", "k", "nut"} <= set(data.fields)
    p_kin = foam_io.read_field(foam_io.latest_time_dir(case) / "p").internal
    np.testing.assert_allclose(
        np.sort(data.internal.cell_data["p_pa"]), np.sort(np.asarray(p_kin) * SETUP.fluid.density), rtol=1e-5
    )
    assert data.length == pytest.approx(1.0)
    assert data.radius == pytest.approx(0.025, rel=1e-3)
    assert data.wall is not None and "p_pa" in data.wall.point_data


def test_display_transform_puts_axis_horizontal(data):
    shown = data.display(data.internal, 0.5)
    b = shown.bounds
    assert b[1] - b[0] == pytest.approx(0.5)          # Länge in x, gestaucht
    assert b[3] - b[2] == pytest.approx(0.05, rel=1e-3)
    assert data.internal.bounds[5] == pytest.approx(1.0)  # Original unverändert


def test_streamlines_follow_flow(data):
    lines = vis.streamlines(data, n_seeds=10)
    assert lines.n_points > 0
    assert lines.bounds[5] > 0.9 * data.length  # erreichen den Auslass


@pytest.mark.parametrize("view, field", [
    (vis.View.LONGITUDINAL, "U_mag"), (vis.View.CROSS_SECTION, "U_z"),
    (vis.View.CROSS_SECTIONS, "k"), (vis.View.WALL, "p_pa"), (vis.View.STREAMLINES, "U_mag"),
])
def test_all_views_render(case, tmp_path, view, field):
    out = vis.render_image(case, 998.2, tmp_path / "v.png", view, field, size=(400, 250))
    assert out.stat().st_size > 2000


def test_unknown_field_rejected(data):
    plotter = pv.Plotter(off_screen=True)
    try:
        with pytest.raises(KeyError):
            vis.build_scene(plotter, data, vis.View.LONGITUDINAL, "temperature")
        with pytest.raises(KeyError):
            vis.build_scene(plotter, data, vis.View.WALL, "U_z")
    finally:
        plotter.close()


def test_view3d_panel_static(case, tmp_path):
    from PySide6.QtWidgets import QApplication

    from cfd_studio.ui.view3d_panel import View3DPanel

    app = QApplication.instance() or QApplication([])
    panel = View3DPanel()
    panel.resize(800, 500)
    panel.show()
    assert panel.load(case, 998.2)
    app.processEvents()
    assert not panel.interactive
    assert not panel.image.pixmap().isNull()
    panel.view.setCurrentIndex(panel.view.findData("wall"))
    assert panel.field.currentData() == "p_pa"  # Wand: Druck wird automatisch gewählt
    saved = panel.save_image(tmp_path / "bild.png")
    assert saved.stat().st_size > 5000
    assert not panel.load(tmp_path / "gibt_es_nicht", 998.2)
    assert "nicht geladen" in panel.message.text()
    panel.close()


def test_view_labels_include_vectors():
    from cfd_studio.postprocessing import visualization as vis

    assert vis.View.VECTORS in vis.VIEW_LABELS and vis.View.ISOSURFACE in vis.VIEW_LABELS
    assert vis.FIELDS["wallHeatFlux"].wall_only and not vis.FIELDS["T"].wall_only
