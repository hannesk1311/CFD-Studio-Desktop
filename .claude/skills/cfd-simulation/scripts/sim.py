"""Kurzaufruf für den Skill und die lokale API: leitet an ``python -m cfd_studio.core.sim_cli`` weiter.

Die eigentlichen Befehle (teile, neu, zeige, setup, netz, netzbilder, rechnen, ergebnis, festigkeit)
liegen im Programmpaket, damit sie auch in der Setup.exe-Installation und im KI-Assistenten verfügbar sind.
"""
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
runpy.run_module("cfd_studio.core.sim_cli", run_name="__main__", alter_sys=True)
