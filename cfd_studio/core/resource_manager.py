"""Hardware erkennen und MPI-Prozesszahl vorschlagen (Projektplan Phase 2).

Ermittelt wird auf dem System, auf dem OpenFOAM rechnet, unter Windows also
innerhalb von WSL2. Die Parser arbeiten deshalb auf Textausgaben (``lscpu``,
``/proc/meminfo``), die lokal gelesen oder per WSL abgefragt werden können.

Hinweis zu WSL2: Standardmäßig sieht WSL2 nur 50 % des Arbeitsspeichers.
Die Grenze lässt sich in ``%UserProfile%\\.wslconfig`` (``memory=``) anheben.
"""

from __future__ import annotations

import functools
import os
import subprocess
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from cfd_studio.solver.openfoam_manager import NO_WINDOW

# Unterhalb davon überwiegt der Kommunikationsaufwand. Gemessen: 34 000 Zellen
# rechnen mit 4 Prozessen 2,5× schneller als mit einem.
MIN_CELLS_PER_PROCESS = 10_000
# Grobwerte für stationäre inkompressible Rechnungen (Doppelpräzision).
MEMORY_PER_MILLION_CELLS_GB = 1.5
MEMORY_PER_PROCESS_GB = 0.15


class Profile(str, Enum):
    BACKGROUND = "background"   # andere Programme bleiben flüssig
    BALANCED = "balanced"       # Normalbetrieb
    MAXIMUM = "maximum"         # große Berechnungen


@dataclass(frozen=True)
class Hardware:
    cpu_model: str
    physical_cores: int
    logical_processors: int
    memory_total_gb: float
    memory_available_gb: float


def parse_lscpu(text: str) -> tuple[str, int, int]:
    """Modell, physische Kerne, logische Prozessoren aus ``lscpu``-Ausgabe."""
    info: dict[str, str] = {}
    for line in text.splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            info[key.strip()] = value.strip()
    logical = int(info.get("CPU(s)", "1"))
    cores = int(info.get("Core(s) per socket", "0")) * int(info.get("Socket(s)", "1"))
    if cores <= 0:
        threads = int(info.get("Thread(s) per core", "1")) or 1
        cores = max(1, logical // threads)
    return info.get("Model name", "unbekannt"), cores, logical


def parse_meminfo(text: str) -> tuple[float, float]:
    """Gesamter und verfügbarer Arbeitsspeicher in GB aus ``/proc/meminfo``."""
    values = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":"):
            values[parts[0][:-1]] = int(parts[1])  # kB
    total = values.get("MemTotal", 0) / 1024**2
    avail = values.get("MemAvailable", values.get("MemFree", 0)) / 1024**2
    return total, avail


@functools.lru_cache(maxsize=1)
def _windows_physical_cores() -> int | None:
    """Physische Kerne unter Windows (lscpu fehlt dort); None, wenn nicht ermittelbar."""
    if sys.platform != "win32":
        return None
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "(Get-CimInstance Win32_Processor | Measure-Object NumberOfCores -Sum).Sum"],
                             capture_output=True, text=True, timeout=15,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        n = int(out.strip())
        return n if n > 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _windows_cpu_name() -> str:
    if sys.platform != "win32":
        return ""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            return str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
    except (OSError, ImportError):
        return ""


def _windows_memory() -> tuple[float, float] | None:
    """(gesamt, verfügbar) in GB unter Windows, sonst None."""
    if os.name != "nt":
        return None
    try:
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        st = MemoryStatus()
        st.dwLength = ctypes.sizeof(MemoryStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return st.ullTotalPhys / 1024 ** 3, st.ullAvailPhys / 1024 ** 3
    except Exception:  # noqa: BLE001 – unbekannt
        pass
    return None


def detect_local_hardware() -> Hardware:
    try:
        lscpu = subprocess.run(["lscpu"], capture_output=True, text=True, check=True).stdout
        model, cores, logical = parse_lscpu(lscpu)
    except (OSError, subprocess.CalledProcessError):
        logical = os.cpu_count() or 1
        model, cores = _windows_cpu_name() or "unbekannt", _windows_physical_cores() or logical
    try:
        total, avail = parse_meminfo(Path("/proc/meminfo").read_text())
    except OSError:
        total, avail = _windows_memory() or (0.0, 0.0)
    return Hardware(model, cores, logical, total, avail)


DEFAULT_PROCESSES = 5        # Standard für „Prozesse (Kerne)“ (Oberfläche und neue Projekte)


def physical_cores() -> int:
    """Physische Kerne dieses Rechners, nie mehr als das Betriebssystem Prozessoren meldet."""
    logical = os.cpu_count() or 1
    try:
        return min(max(1, int(_local_cores() or logical)), logical)
    except Exception:  # noqa: BLE001 – Erkennung fehlgeschlagen
        return logical


@functools.lru_cache(maxsize=1)
def _local_cores() -> int:
    return detect_local_hardware().physical_cores


def default_processes() -> int:
    """Standard-Prozesszahl: ``DEFAULT_PROCESSES``, nie mehr als physische Kerne."""
    return max(1, min(DEFAULT_PROCESSES, physical_cores()))


def process_limits() -> tuple[int, int, str]:
    """(Höchstzahl, Vorschlag, Hinweistext) für „Prozesse (Kerne)“.

    Höchstens so viele Prozesse wie **physische** Kerne: OpenFOAM ist durch die Speicherbandbreite begrenzt,
    virtuelle Kerne (Hyperthreading/SMT) bringen in der Regel nichts. Standard: ``DEFAULT_PROCESSES`` (5), auf
    kleineren Rechnern die Zahl der Kerne."""
    logical, physical = os.cpu_count() or 1, physical_cores()
    virtual = f" ({logical} mit virtuellen Kernen)" if logical > physical else ""
    tip = (f"Dieser Rechner hat {physical} physische Kerne{virtual}. Mehr lassen sich nicht wählen: Virtuelle Kerne "
           "beschleunigen die Rechnung in der Regel nicht. Begrenzt WSL die Prozessoren (.wslconfig „processors=“), "
           "höchstens diese Zahl wählen.")
    return physical, default_processes(), tip


def available_memory_gb() -> float | None:
    """Verfügbarer Arbeitsspeicher dieses Prozesses' Rechners in GB (Linux: /proc/meminfo, Windows:
    GlobalMemoryStatusEx); None, wenn unbekannt."""
    try:
        if os.name == "nt":
            memory = _windows_memory()
            return memory[1] if memory else None
        _total, avail = parse_meminfo(Path("/proc/meminfo").read_text())
        return avail or None
    except Exception:  # noqa: BLE001 – unbekannt
        return None


def detect_wsl_hardware(distribution: str, wsl_exe: str = "wsl.exe") -> Hardware:
    """Hardware so, wie WSL2 sie sieht (Kerne und Speichergrenze der VM)."""
    def run(*args: str) -> str:
        return subprocess.run(
            [wsl_exe, "-d", distribution, "--exec", *args],
            capture_output=True, text=True, check=True, timeout=60, **NO_WINDOW,
        ).stdout

    model, cores, logical = parse_lscpu(run("lscpu"))
    total, avail = parse_meminfo(run("cat", "/proc/meminfo"))
    return Hardware(model, cores, logical, total, avail)


def suggest_processes(hw: Hardware, profile: Profile, cell_count: int) -> int:
    """MPI-Prozesszahl vorschlagen.

    Grundlage sind die **physischen** Kerne: Hyperthreading/SMT bringt bei
    OpenFOAM (speicherbandbreitenbegrenzt) in der Regel keinen Gewinn.
    """
    cores = max(1, hw.physical_cores)
    if profile is Profile.BACKGROUND:
        n = max(1, cores // 4)
    elif profile is Profile.BALANCED:
        n = max(1, cores - max(1, cores // 4))
    else:
        n = cores
    by_cells = max(1, cell_count // MIN_CELLS_PER_PROCESS)
    return max(1, min(n, by_cells))


def estimate_memory_gb(cell_count: int, processes: int) -> float:
    return cell_count / 1e6 * MEMORY_PER_MILLION_CELLS_GB + processes * MEMORY_PER_PROCESS_GB


def memory_warning(hw: Hardware, cell_count: int, processes: int) -> str | None:
    need = estimate_memory_gb(cell_count, processes)
    if hw.memory_available_gb and need > 0.8 * hw.memory_available_gb:
        return (
            f"Geschätzter Speicherbedarf {need:.1f} GB bei {hw.memory_available_gb:.1f} GB "
            "verfügbar. Netz vergröbern oder unter WSL2 die Speichergrenze in .wslconfig anheben."
        )
    return None
