"""Ende-zu-Ende-Test mit echtem OpenFOAM (wird ohne Installation übersprungen).

Grobes Netz, damit der Test in unter einer Minute läuft; die Toleranzen sind
deshalb weiter als die Abnahmekriterien.
"""

import pytest

from cfd_studio.core.validation_manager import run_pipe_validation
from cfd_studio.physics.materials import WATER_20C
from cfd_studio.physics.models import PipeMesh, PipeSetup, TurbulenceModel
from cfd_studio.solver.openfoam_manager import CaseRunner, detect_local_backend

backend = detect_local_backend()
pytestmark = pytest.mark.skipif(backend is None, reason="OpenFOAM nicht installiert")


def test_laminar_pipe_matches_hagen_poiseuille(tmp_path):
    setup = PipeSetup(
        diameter=0.01, length=0.7, fluid=WATER_20C, inlet_velocity=0.1,
        turbulence=TurbulenceModel.LAMINAR,
        mesh=PipeMesh(n_core=6, n_radial=6, n_axial=70, wall_grading=2.0),
    )
    report = run_pipe_validation(setup, tmp_path / "case", CaseRunner(backend))
    res = report.results
    assert report.solver_status == "converged"
    assert abs(res.mass_imbalance) < 1e-4
    assert abs(res.gradient_deviation) < 0.05
    assert res.max_velocity / res.mean_velocity == pytest.approx(2.0, abs=0.1)
    assert (tmp_path / "case" / "cfdstudio_report.json").exists()


def test_parallel_run_matches_serial(tmp_path):
    setup = PipeSetup(
        diameter=0.01, length=0.7, fluid=WATER_20C, inlet_velocity=0.1,
        turbulence=TurbulenceModel.LAMINAR,
        mesh=PipeMesh(n_core=6, n_radial=6, n_axial=70, wall_grading=2.0),
    )
    runner = CaseRunner(backend)
    serial = run_pipe_validation(setup, tmp_path / "serial", runner).results
    parallel = run_pipe_validation(setup, tmp_path / "parallel", runner, n_processes=2).results
    assert (tmp_path / "parallel" / "processor1").is_dir()
    assert parallel.pressure_gradient == pytest.approx(serial.pressure_gradient, rel=1e-3)
    assert abs(parallel.mass_imbalance) < 1e-4
