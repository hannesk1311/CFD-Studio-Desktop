"""gmsh darf den Prozess nicht für abgebrochene Verbindungen anfällig machen."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

CODE = """
import socket, sys, threading
import gmsh
from cfd_studio.geometry.gmsh_start import start_gmsh

def arbeit():
    start_gmsh()
    gmsh.finalize()

if sys.argv[1] == "thread":
    t = threading.Thread(target=arbeit); t.start(); t.join()
else:
    arbeit()
a, b = socket.socketpair()
b.close()
try:
    a.send(b"x")
except BrokenPipeError:
    print("ueberlebt")
"""


@pytest.mark.skipif(sys.platform == "win32", reason="SIGPIPE gibt es unter Windows nicht")
@pytest.mark.parametrize("wo", ["haupt", "thread"])
def test_broken_connection_after_gmsh_does_not_kill_process(wo):
    pytest.importorskip("gmsh")
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])}      # Paket auch im Kindprozess
    r = subprocess.run([sys.executable, "-c", CODE, wo], capture_output=True, text=True, timeout=60, env=env)
    assert r.returncode == 0 and "ueberlebt" in r.stdout, (r.returncode, r.stderr)
