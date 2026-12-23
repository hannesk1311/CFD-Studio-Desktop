"""gmsh starten, ohne den Prozess für abgebrochene Verbindungen anfällig zu machen."""

from __future__ import annotations

import ctypes
import signal


def start_gmsh() -> None:
    """``gmsh.initialize`` und danach SIGPIPE wieder ignorieren.

    gmsh stellt SIGPIPE auf „Prozess beenden“ zurück. Unter Linux und macOS stirbt das Programm dann ohne
    Meldung, sobald eine Gegenstelle die Verbindung schließt. ``signal.signal`` geht nur im Hauptthread, gmsh
    läuft aber auch im Hintergrund, deshalb der direkte Aufruf der C-Bibliothek. Windows kennt SIGPIPE nicht.
    """
    import gmsh

    gmsh.initialize(interruptible=False)
    if hasattr(signal, "SIGPIPE"):
        c_signal = ctypes.CDLL(None).signal
        c_signal.argtypes = [ctypes.c_int, ctypes.c_void_p]
        c_signal.restype = ctypes.c_void_p
        c_signal(int(signal.SIGPIPE), int(signal.SIG_IGN))
