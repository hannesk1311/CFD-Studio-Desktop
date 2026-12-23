import json

import pytest

from cfd_studio.core import project_manager as pm
from cfd_studio.core.resource_manager import Profile
from cfd_studio.meshing.mesh_settings import SnappySettings
from cfd_studio.physics.models import FlowSettings
from cfd_studio.solver.openfoam_manager import (
    CaseRunner, LocalBackend, OpenFOAMError, is_slow_wsl_path, openfoam_path_problem,
    windows_to_wsl_path,
)


def test_create_save_load_roundtrip(tmp_path):
    project = pm.create_project(tmp_path, "Rohr DN50 Wasser")
    assert project.path.name == "Rohr_DN50_Wasser.cfdproj"
    assert project.name == "Rohr DN50 Wasser"
    project.profile = Profile.MAXIMUM
    project.mesh_settings = SnappySettings(cells_per_diameter=12, n_layers=5)
    project.flow = FlowSettings(inlet_kind="flow_rate", inlet_value=2e-3)
    project.face_roles = {1: "wall", 2: "inlet", 5: "outlet"}
    rec, run_dir = project.new_run()
    assert run_dir.parent == project.directory / "runs"
    pm.save_project(project)
    loaded = pm.load_project(project.path)
    assert loaded.flow == project.flow
    assert loaded.mesh_settings == project.mesh_settings
    assert loaded.face_roles == project.face_roles
    assert loaded.profile is Profile.MAXIMUM
    assert [r.name for r in loaded.runs] == [rec.name]


def test_import_step_copies_file(tmp_path):
    src = tmp_path / "mein modell.STEP"
    src.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", newline="\n")
    project = pm.create_project(tmp_path, "P")
    project.face_roles = {1: "inlet"}
    target = project.import_step(src)
    assert target == project.directory / "geometry" / "mein_modell.step"
    assert target.read_text() == "ISO-10303-21;\nEND-ISO-10303-21;\n"
    assert project.step_file == "geometry/mein_modell.step"
    assert project.face_roles == {}  # alte Zuordnung gilt nicht für neue Geometrie
    with pytest.raises(pm.ProjectError):
        project.import_step(tmp_path / "modell.stl")


def test_old_format_rejected(tmp_path):
    f = tmp_path / "alt.cfdproj"
    f.write_text(json.dumps({"format": "CFD Studio Project", "format_version": 1, "name": "x"}))
    with pytest.raises(pm.ProjectError, match="Älteres Projektformat"):
        pm.load_project(f)


def test_create_refuses_non_empty_directory(tmp_path):
    (tmp_path / "X").mkdir()
    (tmp_path / "X" / "datei.txt").write_text("x")
    with pytest.raises(pm.ProjectError):
        pm.create_project(tmp_path, "X")


def test_corrupt_and_foreign_files(tmp_path):
    bad = tmp_path / "bad.cfdproj"
    bad.write_text("{kein json")
    with pytest.raises(pm.ProjectError, match="JSON"):
        pm.load_project(bad)
    bad.write_text(json.dumps({"format": "etwas anderes"}))
    with pytest.raises(pm.ProjectError, match="Keine CFD-Studio"):
        pm.load_project(bad)
    data = pm.Project(name="x").to_dict()
    data["format_version"] = 99
    bad.write_text(json.dumps(data))
    with pytest.raises(pm.ProjectError, match="Format 99"):
        pm.load_project(bad)
    data = pm.Project(name="x").to_dict()
    del data["flow"]["fluid"]
    bad.write_text(json.dumps(data))
    with pytest.raises(pm.ProjectError, match="beschädigt"):
        pm.load_project(bad)


def test_save_is_atomic_and_adds_suffix(tmp_path):
    project = pm.Project(name="a")
    target = pm.save_project(project, tmp_path / "a.json")
    assert target.suffix == ".cfdproj"
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("name, expected", [
    ("Rohr DN50", "Rohr_DN50"), ("Rohrströmung", "Rohrströmung"),
    ("a/b:c?", "a_b_c"), ("O'Neil", "O_Neil"), ("   ", "Projekt"),
])
def test_safe_name(name, expected):
    assert pm.safe_name(name) == expected


def test_openfoam_path_problem():
    assert openfoam_path_problem("/home/u/Rohrströmung/(1)/a;b&c") is None
    assert "Leerzeichen" in openfoam_path_problem(r"C:\Users\Max Mustermann\CFD")
    assert openfoam_path_problem("/home/u/O'Neil") is not None


def test_runner_refuses_invalid_path(tmp_path):
    case = tmp_path / "mit leerzeichen"
    case.mkdir()
    with pytest.raises(OpenFOAMError, match="Leerzeichen"):
        CaseRunner(LocalBackend()).run_pipe(case)


@pytest.mark.parametrize("win, linux", [
    (r"\\wsl.localhost\Ubuntu-24.04\home\max\cfd\run1", "/home/max/cfd/run1"),
    (r"\\wsl$\Ubuntu-24.04\home\max", "/home/max"),
    (r"C:\CFD\Projekt\runs\r1", "/mnt/c/CFD/Projekt/runs/r1"),
    ("/home/max/x", "/home/max/x"),
])
def test_windows_to_wsl_path(win, linux):
    assert windows_to_wsl_path(win, "Ubuntu-24.04") == linux


def test_wsl_path_other_distribution_rejected():
    with pytest.raises(ValueError):
        windows_to_wsl_path(r"\\wsl.localhost\Debian\home\x", "Ubuntu-24.04")


def test_slow_path_detection():
    assert is_slow_wsl_path(r"C:\CFD")
    assert not is_slow_wsl_path(r"\\wsl.localhost\Ubuntu-24.04\home")


def test_delete_run(tmp_path):
    import pytest

    from cfd_studio.core import project_manager as pm

    project = pm.create_project(tmp_path, "P")
    rec, d = project.new_run()
    d.mkdir(parents=True)
    (d / "x.dat").write_bytes(b"0" * 1000)
    assert project.run_size(rec.name) == 1000
    project.delete_run(rec.name)
    assert not d.exists() and project.runs == []
    with pytest.raises(pm.ProjectError):
        project.delete_run("../../etwas")
