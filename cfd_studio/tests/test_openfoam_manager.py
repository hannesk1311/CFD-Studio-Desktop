import pytest
import sys


def test_pick_distribution():
    from cfd_studio.solver.openfoam_manager import pick_distribution

    assert pick_distribution("Ubuntu-24.04", ["Ubuntu-24.04", "Ubuntu"]) == "Ubuntu-24.04"
    assert pick_distribution("Ubuntu-24.04", ["docker-desktop", "Ubuntu"]) == "Ubuntu"   # wsl --install -d Ubuntu
    assert pick_distribution("ubuntu", ["Ubuntu"]) == "Ubuntu"
    assert pick_distribution("Ubuntu-24.04", []) == "Ubuntu-24.04"


@pytest.mark.skipif(sys.platform == "win32", reason="braucht eine native Linux-bash")
def test_run_script_ignores_missing_bashrc(tmp_path):
    import subprocess

    from cfd_studio.solver.openfoam_manager import _RUN_SCRIPT

    r = subprocess.run(["bash", "-c", _RUN_SCRIPT, "x", "/gibt/es/nicht/bashrc", str(tmp_path),
                        str(tmp_path / "pid"), "echo", "ok"], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "ok"
