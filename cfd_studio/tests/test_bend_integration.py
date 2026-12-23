"""90°-Bogen mit automatischer Vernetzung (snappyHexMesh) – Ende zu Ende.

Grobes Netz (~40 000 Zellen, < 1 Minute). Wird ohne OpenFOAM übersprungen.
"""

import json
import os

import pytest

from cfd_studio.core.validation_manager import bend_reference_setup, run_bend_validation
from cfd_studio.geometry.test_models import standard_bend
from cfd_studio.meshing.mesh_settings import SnappySettings
from cfd_studio.solver.openfoam_manager import CaseRunner, detect_local_backend

backend = detect_local_backend()
pytestmark = pytest.mark.skipif(backend is None, reason="OpenFOAM nicht installiert")


@pytest.fixture(scope="module")
def bend_case(tmp_path_factory):
    geometry = standard_bend()
    setup = bend_reference_setup(geometry)
    case = tmp_path_factory.mktemp("bend") / "case"
    report = run_bend_validation(
        setup, geometry, SnappySettings(cells_per_diameter=6), case, CaseRunner(backend),
        n_processes=min(4, os.cpu_count() or 1),
    )
    return case, report


def test_mesh_quality(bend_case):
    _, report = bend_case
    m = report.mesh
    assert m["mesh_ok"]
    assert 20_000 < m["cells"] < 80_000
    assert m["max_non_ortho"] < 65
    assert m["layer_coverage"] > 90
    assert m["prisms"] > 0


def test_bend_loss_and_balance(bend_case):
    case, report = bend_case
    r = report.results
    assert report.solver_status == "converged"
    assert abs(r.mass_imbalance) < 1e-3
    assert abs(r.deviation) < 0.3
    assert r.pressure_drop_total > 0
    assert report.passed
    saved = json.loads((case / "cfdstudio_report.json").read_text(encoding="utf-8"))
    assert saved["mesh"]["cells"] == report.mesh["cells"]


def test_bend_visualization(bend_case, tmp_path):
    pytest.importorskip("pyvista")
    from cfd_studio.postprocessing import visualization as vis

    case, _ = bend_case
    data = vis.load_case_result(case, 998.2)
    assert not data.centerline.straight
    assert "U_z" not in data.fields  # beim Bogen keine Axialkomponente in z
    assert data.default_axial_scale() == 1.0
    # Querschnitt im Bogen: nur ein zusammenhängender Kreis um die Achse
    sl = vis.cross_section(data, 0.35)
    point, tangent, _ = data.centerline.frame(0.35)
    dist = (sl.points - point) @ tangent
    assert abs(dist).max() < 1e-6
    assert ((sl.points - point) ** 2).sum(axis=1).max() ** 0.5 < 1.05 * data.radius
    lines = vis.streamlines(data, n_seeds=8)
    assert lines.bounds[3] > 0.8 * standard_bend().outlet_centre[1]  # erreichen den Auslass
    out = vis.render_image(case, 998.2, tmp_path / "b.png", vis.View.LONGITUDINAL, "U_mag",
                           size=(400, 300))
    assert out.stat().st_size > 2000


def test_step_mesh_with_local_refinement(tmp_path):
    """Lokales Netz an der Bogenfläche (F3) erhöht die Zellzahl gezielt."""
    from pathlib import Path

    from cfd_studio.core.step_workflow import generate_mesh
    from cfd_studio.geometry.cad_import import StepGeometry
    from cfd_studio.meshing.mesh_settings import LocalRefinement

    step = Path(__file__).resolve().parents[1] / "examples" / "bogen_90grad_DN50.step"
    g = StepGeometry(step, {2: "inlet", 5: "outlet"})
    runner = CaseRunner(backend)
    base = SnappySettings().with_level(1)
    plain = generate_mesh(g, base, tmp_path / "plain", runner)
    local = generate_mesh(g, SnappySettings(**{**base.__dict__, "refinements": (
        LocalRefinement("faces", 2, faces=(3,)),)}), tmp_path / "local", runner)
    assert plain.ok and local.ok
    assert local.quality.cells > 1.3 * plain.quality.cells
    assert local.quality.layer_coverage > 90
    assert (tmp_path / "local" / "constant" / "triSurface" / "local0.stl").exists()


def test_tee_part_flow_split(tmp_path):
    """T-Stück als Bauteil: Fluidvolumen, Netz, Rechnung, Aufteilung je Auslass."""
    from cfd_studio.core.step_workflow import generate_mesh, run_simulation
    from cfd_studio.geometry.cad_import import StepGeometry, extract_fluid_volume, inspect_step, suggest_roles
    from cfd_studio.physics.models import FlowSettings
    from cfd_studio.tests.test_cad_import import _write

    def build(occ):
        def tee(r):
            a = occ.addCylinder(-150, 0, 0, 300, 0, 0, r)
            b = occ.addCylinder(0, 0, 0, 0, 120, 0, 0.7 * r)
            return occ.fuse([(3, a)], [(3, b)])[0]
        occ.cut(tee(27.0), tee(24.0))

    part = _write(tmp_path / "tee.step", build)
    fluid = extract_fluid_volume(part, tmp_path / "tee_fluid.step")
    assert fluid.n_openings == 3
    model = inspect_step(fluid.path)
    g = StepGeometry(fluid.path, suggest_roles(model))
    runner = CaseRunner(backend)
    generate_mesh(g, SnappySettings().with_level(2), tmp_path / "mesh", runner)
    report = run_simulation(g, FlowSettings(), tmp_path / "mesh", tmp_path / "run", runner,
                            n_processes=min(4, os.cpu_count() or 1))
    r = report.results
    assert report.solver_status in ("converged", "goal_converged")
    assert report.passed
    outlets = [o for o in r.openings if o.role == "outlet"]
    assert len(outlets) == 2
    assert sum(o.share for o in outlets) == pytest.approx(1.0, abs=1e-6)
    branch = min(outlets, key=lambda o: o.flow_rate)
    assert 0.0 < branch.share < 0.2       # gleiche Auslassdrücke: der Abzweig erhält wenig
