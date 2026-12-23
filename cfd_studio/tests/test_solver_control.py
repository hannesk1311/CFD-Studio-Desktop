"""Tests für Protokollauswertung und Prozesssteuerung (ohne OpenFOAM)."""

import sys

import pytest

from cfd_studio.solver.case_generator import Dialect
from cfd_studio.solver.log_parser import SolverLog
from cfd_studio.solver.openfoam_manager import (
    Cancelled, CaseRunner, LocalBackend, OpenFOAMError, WslBackend, dialect_from_install_dir,
)

LOG = """\
trapFpe: Floating point exception trapping enabled (FOAM_SIGFPE).
Time = 1

smoothSolver:  Solving for Ux, Initial residual = 1, Final residual = 0.05, No Iterations 2
GAMG:  Solving for p, Initial residual = 1, Final residual = 0.04, No Iterations 5
GAMG:  Solving for p, Initial residual = 0.5, Final residual = 0.01, No Iterations 3
time step continuity errors : sum local = 1e-05, global = 1e-07, cumulative = 1e-07
bounding k, min: -1e-08 max: 0.1 average: 0.01
Time = 2

smoothSolver:  Solving for Ux, Initial residual = 0.1, Final residual = 0.005, No Iterations 2
GAMG:  Solving for p, Initial residual = 0.2, Final residual = 0.01, No Iterations 4

SIMPLE solution converged in 2 iterations

End
"""


def test_log_parser_residuals_and_convergence():
    log = SolverLog()
    for line in LOG.splitlines():
        log.feed(line)
    assert log.iterations == 2
    assert log.residuals["p"] == [1.0, 0.2]  # nur erstes Residuum je Iteration
    assert log.final_residuals() == {"Ux": 0.1, "p": 0.2}
    assert log.continuity_local == [1e-05]
    assert log.bounding_events == {"k": 1}
    assert log.status == "converged"
    assert log.fatal_error is None  # FPE-Hinweis im Kopf ist kein Fehler


def test_log_parser_fatal_error():
    log = SolverLog()
    for line in ["Time = 1", "", "--> FOAM FATAL ERROR: ", "", "    cannot find patch wall", "", "FOAM exiting"]:
        log.feed(line)
    assert log.status == "failed"
    assert "cannot find patch wall" in log.fatal_error


def test_install_dir_dialect():
    assert dialect_from_install_dir("openfoam13") is Dialect.FOUNDATION
    assert dialect_from_install_dir("openfoam2412") is Dialect.ESI
    assert dialect_from_install_dir("openfoam") is Dialect.ESI


def test_wsl_command_passes_arguments_verbatim():
    evil = "/home/u/case; rm -rf ~"
    cmd = WslBackend(distribution="Ubuntu-24.04").command(evil, ["foamRun"])
    assert cmd[:4] == ["wsl.exe", "-d", "Ubuntu-24.04", "--exec"]
    assert evil in cmd  # als einzelnes Argument, nicht im Skripttext
    script = cmd[cmd.index("-c") + 1]
    assert "rm -rf" not in script


def _fake_backend(tmp_path):
    """Backend, das statt OpenFOAM ein Python-Skript ausführt."""
    return LocalBackend(bashrc=None)


@pytest.mark.skipif(sys.platform == "win32", reason="braucht eine native Linux-bash")
def test_runner_streams_and_logs(tmp_path):
    runner = CaseRunner(_fake_backend(tmp_path))
    lines = []
    res = runner.run_step(tmp_path, [sys.executable, "-c", "print('Time = 1'); print('End')"],
                          "fake", lines.append)
    assert res.returncode == 0
    assert [line.strip() for line in lines] == ["Time = 1", "End"]
    assert (tmp_path / "log.fake").read_text().splitlines() == ["Time = 1", "End"]
    assert (tmp_path / ".cfdstudio.pid").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="braucht eine native Linux-bash")
def test_runner_raises_on_failure(tmp_path):
    runner = CaseRunner(_fake_backend(tmp_path))
    with pytest.raises(OpenFOAMError, match="Code 3"):
        runner.run_step(tmp_path, [sys.executable, "-c", "import sys; print('boom'); sys.exit(3)"], "fail")


@pytest.mark.skipif(sys.platform == "win32", reason="braucht eine native Linux-bash")
def test_runner_cancel(tmp_path):
    runner = CaseRunner(_fake_backend(tmp_path))
    script = "import time\nfor i in range(100):\n    print(i, flush=True)\n    time.sleep(0.05)\n"

    def on_line(line):
        if line.strip() == "3":
            runner.cancel()

    with pytest.raises(Cancelled):
        runner.run_step(tmp_path, [sys.executable, "-c", script], "cancel", on_line)
    assert len((tmp_path / "log.cancel").read_text().splitlines()) < 50


def test_stagnation_detection():
    log = SolverLog()
    log.residuals = {"p": [1e-1 * 0.99**i for i in range(600)], "Ux": [1e-3] * 600}
    assert not log.stagnated()                      # p fällt noch deutlich
    log.residuals = {"p": [1e-3] * 300 + [9e-4] * 300, "Ux": [2e-3] * 600}
    assert log.stagnated()                          # < 20 % Verbesserung in 300 Iterationen
    log.residuals = {"p": [1e-3] * 500}
    assert not log.stagnated()                      # zu wenige Iterationen


def test_request_write_now(tmp_path):
    from cfd_studio.solver.openfoam_manager import request_write_now

    (tmp_path / "system").mkdir()
    ctrl = tmp_path / "system" / "controlDict"
    ctrl.write_text("startFrom startTime;\nstopAt          endTime;\nendTime 2000;\n")
    assert request_write_now(tmp_path)
    assert "stopAt          writeNow;" in ctrl.read_text()
    assert not request_write_now(tmp_path / "fehlt")


def test_divergence_detected_from_continuity():
    log = SolverLog()
    for line in ["Time = 1", "time step continuity errors : sum local = 0.04, global = 1e-3, cumulative = 1e-3",
                 "Time = 2", "time step continuity errors : sum local = 7.5e+06, global = 1, cumulative = 1",
                 "End"]:
        log.feed(line)
    assert log.diverged and log.status == "diverged"


def test_startup_continuity_spike_is_not_divergence():
    """Große Kontinuitätsfehler in den ersten Iterationen (feines Netz, Anfangsfeld) sind normal."""
    log = SolverLog()
    values = [1.5, 11.9, 8.0, 3.0] + [0.5 * 0.97**i for i in range(200)]
    for i, v in enumerate(values, 1):
        log.feed(f"Time = {i}")
        log.feed(f"time step continuity errors : sum local = {v}, global = 1e-3, cumulative = 1e-3")
        assert not log.diverged, i
    log2 = SolverLog()                              # dauerhaft wachsend nach der Anlaufphase → divergiert
    for i, v in enumerate([0.01] * 60 + [2.0 * 1.05**k for k in range(25)], 1):
        log2.feed(f"time step continuity errors : sum local = {v}, global = 1e-3, cumulative = 1e-3")
    assert log2.diverged
