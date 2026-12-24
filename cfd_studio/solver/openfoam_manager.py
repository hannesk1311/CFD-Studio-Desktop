"""Starten, Überwachen und Abbrechen von OpenFOAM-Programmen.

Sicherheitsregel (Projektplan 3.3): Befehle werden ausschließlich als
Argumentlisten übergeben, nie als zusammengesetzter Shell-String. Bei WSL
werden Pfade und Argumente als Positionsparameter an ein festes
Bash-Skript übergeben und dort nicht interpretiert.

Backends:

* :class:`LocalBackend` – OpenFOAM auf demselben Linux-System (Entwicklung,
  CI, Tests).
* :class:`WslBackend` – Windows-Host, OpenFOAM in einer WSL2-Distribution.
  Fälle sollten im Linux-Dateisystem liegen (``/home/...``), nicht unter
  ``/mnt/c`` – dort ist die Datei-Ein-/Ausgabe um ein Vielfaches langsamer.
* :class:`WindowsBackend` – OpenFOAM direkt unter Windows (MinGW-Paket von
  openfoam.com), ohne WSL. Umgebung und Arbeitsordner setzt das Backend selbst.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Protocol

from cfd_studio.solver.case_generator import Dialect, write_decomposition
from cfd_studio.solver.log_parser import SolverLog

LineCallback = Callable[[str], None]
PID_FILE = ".cfdstudio.pid"

# Fester Skripttext: $1 = bashrc, $2 = Fallverzeichnis, $3 = PID-Datei,
# ab $4 der Befehl. ``exec`` erhält die PID, damit ein Abbruch den Solver
# selbst trifft. Vor ``source`` werden die Positionsparameter geleert, weil
# die OpenFOAM-bashrc ihre Argumente als Konfigurationsüberschreibungen
# auswertet.
_RUN_SCRIPT = (
    'rc="$1"; case_dir="$2"; pid_file="$3"; shift 3; cmd=("$@"); set --; '
    # bashrc fehlt (andere OpenFOAM-Version installiert): neueste vorhandene nehmen
    'if [ -z "$rc" ] || [ ! -f "$rc" ]; then for f in /usr/lib/openfoam/openfoam*/etc/bashrc; '
    'do [ -f "$f" ] && rc="$f"; done; fi; '
    'if [ -n "$rc" ] && [ -f "$rc" ]; then source "$rc" >/dev/null 2>&1 || true; export CFDSTUDIO_BASHRC="$rc"; fi; '
    'cd "$case_dir" || exit 97; echo $$ > "$pid_file"; exec "${cmd[@]}"'
)


STAGNATION_WINDOW = 300

# Unter Windows kein Konsolenfenster für wsl.exe-Aufrufe öffnen
NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


# OpenFOAM übernimmt eine Dateiänderung nur, wenn der neue Zeitstempel um mehr als ``fileModificationSkew``
# (v2606: 5 s) nach dem alten liegt. Wer in den ersten Sekunden einer Rechnung speichert, wird sonst ignoriert.
MODIFICATION_SKEW = 11


def request_write_now(case_dir: Path) -> bool:
    """Laufenden Solver anweisen, den aktuellen Stand zu schreiben und zu enden
    (``runTimeModifiable`` liest controlDict während der Rechnung neu).

    Die Datei wird als Ganzes ausgetauscht: Liest der Löser sie halb geschrieben, bricht er ab."""
    ctrl = Path(case_dir) / "system" / "controlDict"
    tmp = ctrl.with_name("controlDict.neu")
    try:
        text = ctrl.read_text(encoding="utf-8")
        new = re.sub(r"stopAt\s+\w+;", "stopAt          writeNow;", text)
        if new == text:
            return False
        stamp = max(time.time(), ctrl.stat().st_mtime + MODIFICATION_SKEW)
        tmp.write_text(new, encoding="utf-8", newline="\n")
        os.utime(tmp, (stamp, stamp))
        for attempt in range(40):
            try:
                os.replace(tmp, ctrl)
                return True
            except PermissionError:          # Windows: der Löser liest die Datei gerade
                if attempt == 39:
                    raise
                time.sleep(0.05)
    except OSError:
        tmp.unlink(missing_ok=True)
    return False


def write_now_requested(case_dir: Path) -> bool:
    """Wurde „speichern und enden“ schon in die controlDict eingetragen?"""
    try:
        text = (Path(case_dir) / "system" / "controlDict").read_text(encoding="utf-8")
    except OSError:
        return False
    return re.search(r"stopAt\s+writeNow;", text) is not None


def exit_reason(rc) -> str:
    """Verständlicher Grund für typische Rückgabewerte (Linux-Signale über WSL)."""
    reasons = {
        15: " – von außen beendet (WSL wurde neu gestartet, z. B. durch „wsl --shutdown“ oder "
            "WSL_Speicher_einstellen, oder der PC ging in den Ruhezustand). Einfach erneut starten",
        143: " – von außen beendet (WSL neu gestartet oder Ruhezustand). Einfach erneut starten",
        9: " – zu wenig Arbeitsspeicher (von Linux beendet). WSL mehr Speicher geben (Startmenü „CFD Studio – "
           "WSL-Speicher einstellen“) oder Grundzelle größer wählen",
        137: " – zu wenig Arbeitsspeicher (von Linux beendet). WSL mehr Speicher geben (Startmenü „CFD Studio – "
             "WSL-Speicher einstellen“) oder Grundzelle größer wählen",
    }
    windows = {
        0xC0000135: " – eine Programmbibliothek (DLL) fehlt, meist msmpi.dll von Microsoft MPI. "
                    "Extras → Systemprüfung zeigt, was fehlt",
        0xC000007B: " – eine Programmbibliothek (DLL) passt nicht, meist die 32-Bit-Fassung der msmpi.dll "
                    "statt der 64-Bit-Fassung",
        0xC0000005: " – das Programm ist abgestürzt (Speicherzugriffsfehler)",
        0xC0000017: " – zu wenig Arbeitsspeicher. Grundzelle größer wählen",
        0xC000012D: " – zu wenig Arbeitsspeicher. Grundzelle größer wählen",
        0xC000013A: " – von außen beendet. Einfach erneut starten",
        3: " – Rechenfehler im Löser (z. B. Teilen durch null), meist weil die Rechnung divergiert. "
           "Netz feiner wählen und Randbedingungen prüfen",
    }
    try:
        return windows.get(int(rc) & 0xFFFFFFFF) or reasons.get(abs(int(rc)), "")
    except (TypeError, ValueError):
        return ""


def failure_text(name: str, rc: int, log: str, n_lines: int = 15) -> str:
    """Meldung zu einem fehlgeschlagenen Schritt: Grund und die Zeilen, in denen die Ursache steht.

    Mit Microsoft MPI steht am Ende nur „job aborted“, die Ursache weiter oben."""
    lines = log.strip().splitlines()
    end = next((i for i, s in enumerate(lines) if s.startswith("job aborted")), len(lines))
    code = re.search(r"without calling finalize.*?exit code (-?\d+)", "\n".join(lines[end:]), re.S)
    fatal = next((i for i, s in enumerate(lines) if "FOAM FATAL" in s), None)
    if fatal is not None:
        # parallel schreiben alle Prozesse durcheinander: „[0]“ und Leerzeilen weglassen
        part = [s for s in (re.sub(r"^\[\d+\]\s*", "", x) for x in lines[fatal:end]) if s.strip()][:n_lines + 5]
    else:
        part = (lines[:end] or lines)[-n_lines:]
        if end < len(lines) and end > 0:
            part += lines[end:][-6:]
    reason = exit_reason(code.group(1)) if code else ""
    return f"{name} beendet mit Code {rc}{reason or exit_reason(rc)}:\n" + "\n".join(part)


class OpenFOAMError(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


@dataclass
class StepResult:
    command: list[str]
    returncode: int
    log_path: Path


class Backend(Protocol):
    dialect: Dialect

    def command(self, case_dir: Path, args: list[str]) -> list[str]: ...
    def terminate(self, case_dir: Path, proc: subprocess.Popen) -> None: ...
    def solver_command(self) -> list[str]: ...
    def mpirun(self, n_processes: int) -> list[str]: ...
    def linux_path(self, path: Path | str) -> str: ...


def default_solver_command(dialect: Dialect) -> list[str]:
    if dialect is Dialect.FOUNDATION:
        return ["foamRun"]  # Solver aus controlDict (incompressibleFluid)
    return ["simpleFoam"]


@dataclass
class LocalBackend:
    """OpenFOAM direkt unter Linux aufrufen."""

    bashrc: str | None = None
    dialect: Dialect = Dialect.ESI

    def command(self, case_dir: Path, args: list[str]) -> list[str]:
        return [
            "bash", "-c", _RUN_SCRIPT, "cfdstudio",
            self.bashrc or "", str(case_dir), str(Path(case_dir) / PID_FILE), *args,
        ]

    def terminate(self, case_dir: Path, proc: subprocess.Popen) -> None:
        proc.terminate()

    def linux_path(self, path: Path | str) -> str:
        """Pfad, wie ihn die OpenFOAM-Programme sehen."""
        return str(path)

    def solver_command(self) -> list[str]:
        return default_solver_command(self.dialect)

    def mpirun(self, n_processes: int) -> list[str]:
        cmd = ["mpirun", "--oversubscribe", "-np", str(n_processes)]
        if hasattr(os, "geteuid") and os.geteuid() == 0:  # Container/CI
            cmd.append("--allow-run-as-root")
        return cmd


def windows_to_wsl_path(path: str, distribution: str) -> str:
    """Windows-Pfad in den Linux-Pfad innerhalb der WSL-Distribution umrechnen.

    * ``\\\\wsl.localhost\\<Distro>\\home\\u\\x`` bzw. ``\\\\wsl$\\<Distro>\\...``
      → ``/home/u/x`` (schnell, Linux-Dateisystem)
    * ``C:\\Users\\u\\x`` → ``/mnt/c/Users/u/x`` (funktioniert, aber langsam)
    * Linux-Pfade bleiben unverändert.
    """
    p = path.replace("\\", "/")
    for prefix in ("//wsl.localhost/", "//wsl$/"):
        if p.lower().startswith(prefix.lower()):
            rest = p[len(prefix):]
            distro, _, inner = rest.partition("/")
            if distro.lower() != distribution.lower():
                raise ValueError(
                    f"Pfad liegt in WSL-Distribution '{distro}', eingestellt ist '{distribution}'"
                )
            return "/" + inner.strip("/")
    if len(p) >= 2 and p[1] == ":" and p[0].isalpha():
        return f"/mnt/{p[0].lower()}/" + p[2:].lstrip("/")
    return str(PurePosixPath(p))


def is_slow_wsl_path(path: str) -> bool:
    """True für Windows-Laufwerkspfade, die WSL über /mnt/<x> erreicht."""
    p = str(path).replace("\\", "/")
    return len(p) >= 2 and p[1] == ":" and p[0].isalpha()


def openfoam_path_problem(path: str | Path) -> str | None:
    """Meldung, wenn OpenFOAM mit diesem Pfad nicht umgehen kann.

    OpenFOAM entfernt Leerzeichen und Anführungszeichen aus Pfaden
    (``fileName::stripInvalid``) und rechnet dann im falschen Verzeichnis.
    Umlaute, Klammern, ``;`` und ``&`` sind unkritisch (mit v1912 geprüft).
    """
    text = str(path)
    bad = sorted({c for c in text if c.isspace() or c in "'\""})
    if not bad:
        return None
    names = ", ".join("Leerzeichen" if c == " " else repr(c) for c in bad)
    return (
        f"Der Pfad enthält Zeichen, die OpenFOAM nicht verarbeiten kann ({names}):\n{text}\n\n"
        "Bitte das Projekt in einem Ordner ohne Leerzeichen speichern, z. B. C:\\CFD\\Projekte "
        "oder im WSL-Dateisystem."
    )


@dataclass
class WslBackend:
    """OpenFOAM in WSL2 von Windows aus aufrufen.

    ``case_dir`` ist der Linux-Pfad des Falls innerhalb der Distribution.
    """

    distribution: str = "Ubuntu-24.04"
    # Standard: openfoam.com-Paket aus dem apt-Repository (Projektentscheidung ESI)
    bashrc: str = "/usr/lib/openfoam/openfoam2506/etc/bashrc"
    dialect: Dialect = Dialect.ESI
    wsl_exe: str = "wsl.exe"

    def _linux(self, case_dir: Path | str) -> str:
        return windows_to_wsl_path(str(case_dir), self.distribution)

    def linux_path(self, path: Path | str) -> str:
        """Pfad, wie ihn die OpenFOAM-Programme sehen (innerhalb der Distribution)."""
        return self._linux(path)

    def command(self, case_dir: Path, args: list[str]) -> list[str]:
        cd = self._linux(case_dir)
        return [
            self.wsl_exe, "-d", self.distribution, "--exec",
            "bash", "-c", _RUN_SCRIPT, "cfdstudio",
            self.bashrc, cd, f"{cd}/{PID_FILE}", *args,
        ]

    def terminate(self, case_dir: Path, proc: subprocess.Popen) -> None:
        # Ein Beenden von wsl.exe beendet den Linux-Prozess nicht zuverlässig.
        pid_file = f"{self._linux(case_dir)}/{PID_FILE}"
        subprocess.run(
            [self.wsl_exe, "-d", self.distribution, "--exec",
             "bash", "-c", 'kill -TERM "$(cat "$1")"', "cfdstudio", pid_file],
            check=False, timeout=30, **NO_WINDOW,
        )
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()

    def solver_command(self) -> list[str]:
        return default_solver_command(self.dialect)

    def mpirun(self, n_processes: int) -> list[str]:
        # --oversubscribe: sonst bricht Open MPI 5 (prte „alloc-error“) ab, sobald mehr Teilgebiete
        # gewählt sind, als WSL Prozessorkerne meldet (z. B. Hyperthreading, .wslconfig processors=)
        return ["mpirun", "--oversubscribe", "-np", str(n_processes)]


class _WindowsJob:
    """Windows-Auftragsobjekt: Alle Teilprozesse enden mit, auch wenn CFD Studio abstürzt.

    Ohne das rechnen die von mpiexec gestarteten Löser nach einem Absturz unsichtbar weiter."""

    KILL_ON_CLOSE = 0x2000

    def __init__(self, proc: subprocess.Popen):
        import ctypes
        from ctypes import wintypes

        self._k = k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                ctypes.c_void_p]
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k.CloseHandle.argtypes = [wintypes.HANDLE]

        class Basic(ctypes.Structure):
            _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                        ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", wintypes.DWORD),
                        ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("m", ctypes.c_size_t * 4)]

        class Accounting(ctypes.Structure):
            _fields_ = [("times", ctypes.c_int64 * 4), ("faults", wintypes.DWORD), ("total", wintypes.DWORD),
                        ("active", wintypes.DWORD), ("terminated", wintypes.DWORD)]

        self._ctypes, self._accounting = ctypes, Accounting
        self._handle = k.CreateJobObjectW(None, None)
        info = Extended()
        info.basic.LimitFlags = self.KILL_ON_CLOSE
        if not (self._handle and
                k.SetInformationJobObject(self._handle, 9, ctypes.byref(info), ctypes.sizeof(info)) and
                k.AssignProcessToJobObject(self._handle, int(proc._handle))):
            code = ctypes.get_last_error()
            self.close()
            raise OSError(f"Auftragsobjekt nicht möglich (Windows-Fehler {code})")

    def active(self) -> int:
        info = self._accounting()
        ok = self._k.QueryInformationJobObject(self._handle, 1, self._ctypes.byref(info),
                                               self._ctypes.sizeof(info), None)
        return info.active if ok else 0

    def terminate(self, timeout: float = 20.0) -> None:
        """Alle Prozesse beenden und warten, bis sie wirklich weg sind (Dateien wieder frei)."""
        self._k.TerminateJobObject(self._handle, 1)
        end = time.monotonic() + timeout
        while self.active() and time.monotonic() < end:
            time.sleep(0.02)

    def close(self) -> None:
        handle, self._handle = getattr(self, "_handle", None), None
        if handle:
            self._k.CloseHandle(handle)

    __del__ = close


def _resume(proc: subprocess.Popen) -> None:
    """Angehalten gestarteten Prozess loslaufen lassen (ohne Wirkung, wenn er schon läuft)."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    resume = ctypes.WinDLL("ntdll").NtResumeProcess
    resume.argtypes, resume.restype = [wintypes.HANDLE], ctypes.c_long
    status = resume(int(proc._handle))
    if status < 0 and proc.poll() is None:
        proc.kill()
        raise OpenFOAMError(f"Der Löser ließ sich nicht starten (Windows-Status {status & 0xffffffff:#x}).")


# Windows: klassische Pfadgrenze 260 Zeichen je Datei. Innerhalb eines Falls kommen bis etwa 80 Zeichen dazu
# (processorN, Zeitordner, Bereichs- und Auswertungsnamen).
WINDOWS_MAX_CASE_PATH = 170


@dataclass
class WindowsBackend:
    """OpenFOAM direkt unter Windows (MinGW-Paket von openfoam.com), ohne WSL.

    ``install_dir`` ist der Ordner ``OpenFOAM-v2606``, ``mpi_dir`` der Ordner mit ``mpiexec.exe`` und
    der 64-Bit-``msmpi.dll``. Auch die Programme auf einem Kern brauchen diese DLL. ``mpi_dir`` leer:
    Microsoft MPI ist installiert, die DLL liegt im Windows-Systemordner.
    """

    install_dir: str
    mpi_dir: str = ""
    dialect: Dialect = Dialect.ESI

    encoding = "mbcs"                   # OpenFOAM schreibt Umlaute in Pfaden im Windows-Zeichensatz
    # Angehalten starten (CREATE_SUSPENDED), ``started`` bindet und lässt loslaufen: Sonst kann mpiexec schon
    # Löser gestartet haben, die dann nicht zum Auftragsobjekt gehören und einen Absturz überleben
    start_flags = 0x4 if sys.platform == "win32" else 0

    def started(self, proc: subprocess.Popen) -> None:
        """Gleich nach dem Start aufgerufen: Prozessbaum an CFD Studio binden."""
        try:
            proc.cfd_job = _WindowsJob(proc)
        except (OSError, AttributeError):       # schon beendet oder nicht erlaubt: dann ohne
            proc.cfd_job = None
        finally:
            _resume(proc)

    def path_problem(self, case_dir: Path | str) -> str | None:
        """Pfade, an denen OpenFOAM für Windows scheitert, vorher verständlich melden."""
        text = str(case_dir)
        problem = openfoam_path_problem(text)
        if problem:
            return problem
        advice = "Bitte das Projekt in einem kurzen Ordner speichern, z. B. C:\\CFD\\Projekte."
        if len(text) > WINDOWS_MAX_CASE_PATH:
            return (f"Der Pfad ist zu lang für OpenFOAM unter Windows ({len(text)} Zeichen, höchstens "
                    f"{WINDOWS_MAX_CASE_PATH}):\n{text}\n\n{advice}")
        if sys.platform == "win32":
            bad = sorted({c for c in text if not _in_ansi(c)})
            if bad:
                return (f"Der Pfad enthält Zeichen, die OpenFOAM unter Windows nicht lesen kann ({', '.join(bad)}):"
                        f"\n{text}\n\n{advice}")
        return None

    @property
    def version(self) -> str:
        return Path(self.install_dir).name.removeprefix("OpenFOAM-")

    def environment(self) -> dict[str, str]:
        root = Path(self.install_dir)
        windows = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        dirs = [p / sub for p in sorted((root / "platforms").glob("win64*")) for sub in ("bin", "lib")]
        # Nur eigene Ordner und Windows: DLLs gleichen Namens aus anderen Programmen stören sonst
        dirs += [Path(self.mpi_dir)] if self.mpi_dir else []
        dirs += [windows / "System32", windows]
        # Von einem MSYS-/OpenFOAM-Fenster geerbte Variablen würden auf eine andere Installation zeigen
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("WM_", "FOAM_")) and
               k.upper() not in ("PATH", "HOME")}
        env.update(WM_PROJECT="OpenFOAM", WM_PROJECT_VERSION=self.version, WM_PROJECT_DIR=str(root),
                   HOME=str(root.parent), FOAM_SIGFPE="1", PATH=os.pathsep.join(map(str, dirs)))
        return env

    def popen_options(self, case_dir: Path) -> dict:
        """Zusätzliche Angaben für ``subprocess``: Umgebung und Arbeitsordner."""
        return {"env": self.environment(), "cwd": str(case_dir)}

    def program(self, name: str) -> str | None:
        """Voller Pfad eines OpenFOAM-Programms bzw. von mpiexec."""
        return shutil.which(name, path=self.environment()["PATH"])

    def command(self, case_dir: Path, args: list[str]) -> list[str]:
        exe = self.program(args[0])
        if exe is None:
            raise OpenFOAMError(f"Das Programm {args[0]} fehlt in der OpenFOAM-Installation "
                                f"{self.install_dir}. Extras → Systemprüfung zeigt, was fehlt.")
        return [exe, *args[1:]]

    def terminate(self, case_dir: Path, proc: subprocess.Popen) -> None:
        job = getattr(proc, "cfd_job", None)
        if job is not None:
            job.terminate()
        # /T: auch die von mpiexec gestarteten Teilprozesse
        if proc.poll() is None:
            self._taskkill(proc)

    @staticmethod
    def _taskkill(proc: subprocess.Popen) -> None:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                       check=False, timeout=30, **NO_WINDOW)
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()

    def solver_command(self) -> list[str]:
        return default_solver_command(self.dialect)

    def mpirun(self, n_processes: int) -> list[str]:
        return ["mpiexec", "-n", str(n_processes)]

    def ccx_problem(self) -> str:
        return ("Die Festigkeitsrechnung braucht CalculiX, und das läuft bisher nur in WSL2. Dafür unter "
                "Extras → Einstellungen als Berechnungssystem „WSL2“ wählen.")


def _in_ansi(char: str) -> bool:
    """Gibt es das Zeichen im Windows-Zeichensatz dieses Rechners?"""
    try:
        return char.encode("mbcs", "strict").decode("mbcs") == char
    except UnicodeError:
        return False
    except LookupError:                 # Zeichensatz „mbcs“ gibt es nur unter Windows
        return True


def popen_options(backend, case_dir: Path) -> dict:
    """Umgebung und Arbeitsordner, falls das Backend sie vorgibt (nur Windows direkt)."""
    get = getattr(backend, "popen_options", None)
    return get(case_dir) if get else {}


def find_openfoam_dir(folder: str | Path) -> Path | None:
    """Ordner ``OpenFOAM-v…`` mit Windows-Programmen in ``folder`` (oder ``folder`` selbst), neueste zuerst."""
    base = Path(folder)
    found = [base]
    for pattern in ("OpenFOAM-v*", "msys64/home/ofuser/OpenFOAM/OpenFOAM-v*",
                    "*/msys64/home/ofuser/OpenFOAM/OpenFOAM-v*"):
        try:
            found += sorted(base.glob(pattern), reverse=True)
        except OSError:
            pass
    return next((d for d in found if any(d.glob("platforms/win64*/bin/blockMesh.exe"))), None)


def is_64bit_dll(path: Path) -> bool:
    """Ist die Windows-Datei eine 64-Bit-Fassung (x64)?"""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
        pe = int.from_bytes(head[0x3C:0x40], "little")
        return head[pe:pe + 4] == b"PE\0\0" and head[pe + 4:pe + 6] == b"\x64\x86"
    except (OSError, IndexError):
        return False


def find_msmpi(openfoam_dir: Path) -> str | None:
    """Ordner mit Microsoft MPI: neben OpenFOAM mitgeliefert (Unterordner ``msmpi``) oder installiert.
    "" = installiert, aber ohne eigenen Ordner für die DLL nötig; None = nicht gefunden."""
    for parent in [openfoam_dir, *list(openfoam_dir.parents)[:6]]:
        d = parent / "msmpi"
        if (d / "mpiexec.exe").is_file() and is_64bit_dll(d / "msmpi.dll"):
            return str(d)
    system_dll = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "msmpi.dll"
    if not is_64bit_dll(system_dll):
        return None
    candidates = [os.environ.get("MSMPI_BIN", ""),
                  str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft MPI" / "Bin")]
    return next((c for c in candidates if c and (Path(c) / "mpiexec.exe").is_file()), "")


def windows_openfoam_folders() -> list[Path]:
    """Ordner, in denen OpenFOAM für Windows üblicherweise liegt."""
    out = []
    if os.environ.get("LOCALAPPDATA"):
        out.append(Path(os.environ["LOCALAPPDATA"]) / "CFD-Studio-OpenFOAM")
    out.append(Path(os.environ.get("SystemDrive", "C:") + "/") / "CFD-Studio-OpenFOAM")
    for var in ("APPDATA", "LOCALAPPDATA", "ProgramFiles"):      # Installationsprogramm von openfoam.com
        if os.environ.get(var):
            out.append(Path(os.environ[var]) / "ESI-OpenCFD" / "OpenFOAM")
    return out


def detect_windows_openfoam(folder: str = "") -> WindowsBackend | None:
    """OpenFOAM für Windows im angegebenen Ordner, sonst an den üblichen Stellen suchen."""
    if sys.platform != "win32":
        return None
    for base in ([Path(folder)] if folder else windows_openfoam_folders()):
        found = find_openfoam_dir(base)
        if found is not None:
            return WindowsBackend(str(found), find_msmpi(found) or "")
    return None


def wsl_distributions() -> list[str]:
    """Installierte WSL-Distributionen (leer, wenn WSL fehlt oder nicht unter Windows)."""
    if sys.platform != "win32":
        return []
    try:
        r = subprocess.run(["wsl.exe", "-l", "-q"], capture_output=True, timeout=30, **NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return []
    raw = r.stdout
    text = raw.decode("utf-16-le", errors="replace") if b"\x00" in raw else raw.decode("utf-8", errors="replace")
    return [d.strip() for d in text.replace("\x00", "").splitlines() if d.strip()] if r.returncode == 0 else []


def pick_distribution(configured: str, installed: list[str]) -> str:
    """Eingestellte Distribution, wenn vorhanden; sonst die erste Ubuntu-Distribution
    (``wsl --install -d Ubuntu`` heißt einfach „Ubuntu“), sonst die erste installierte."""
    for d in installed:
        if d.lower() == configured.lower():
            return d
    ubuntu = [d for d in installed if d.lower().startswith("ubuntu")]
    return (ubuntu or installed or [configured])[0]


def dialect_from_install_dir(name: str) -> Dialect:
    """openfoam.org: ``openfoam13`` (Versionsnummer zweistellig);
    openfoam.com: ``openfoam2412`` (Jahr+Monat) bzw. Debian ``openfoam``."""
    suffix = name.lower().removeprefix("openfoam")
    return Dialect.FOUNDATION if suffix.isdigit() and len(suffix) <= 2 else Dialect.ESI


def detect_local_backend() -> LocalBackend | None:
    """Lokale OpenFOAM-Installation suchen (bekannte bashrc-Pfade)."""
    # ESI zuerst (Projektentscheidung), jeweils neueste Version zuerst
    candidates = sorted(Path("/usr/lib/openfoam").glob("openfoam*/etc/bashrc"), reverse=True)
    candidates += [Path("/usr/share/openfoam/etc/bashrc")]
    candidates += sorted(Path("/opt").glob("openfoam*/etc/bashrc"), reverse=True)
    for rc in candidates:
        if rc.exists():
            return LocalBackend(bashrc=str(rc), dialect=dialect_from_install_dir(rc.parent.parent.name))
    if shutil.which("simpleFoam"):
        return LocalBackend(bashrc=None, dialect=Dialect.ESI)
    return None


class CaseRunner:
    """Führt die Schritte eines Falls nacheinander aus, mit Live-Protokoll."""

    def __init__(self, backend: Backend):
        self.backend = backend
        self._proc: subprocess.Popen | None = None
        self._case_dir: Path | None = None
        self._cancelled = threading.Event()
        self._lock = threading.Lock()
        self._step = ""                     # Name des laufenden Schritts (Protokollname)
        self._user_stop = False             # „Ergebnis speichern“ wurde gewählt
        self.children: list["CaseRunner"] = []   # parallel laufende Teil-Runner (mehrere Fluide)

    def child(self) -> "CaseRunner":
        """Eigener Runner für einen parallel laufenden Fall; Abbrechen/Speichern wirken mit."""
        c = CaseRunner(self.backend)
        if self._cancelled.is_set():
            c._cancelled.set()
        self.children.append(c)
        return c

    def solver_running(self) -> bool:
        """Läuft gerade ein Strömungslöser (dann ist „Ergebnis speichern“ möglich)?"""
        if any(c.solver_running() for c in self.children):
            return True
        with self._lock:
            running = self._proc is not None and self._proc.poll() is None
        return running and (self._step == "solver" or self._step.endswith("Foam"))

    def stop_and_save(self) -> bool:
        """Laufenden Löser sauber beenden (stopAt writeNow): der aktuelle Stand wird geschrieben und
        wie ein normales Rechenende ausgewertet. Liefert False, wenn gerade kein Löser läuft."""
        if not self.solver_running():
            return False
        if any(c.solver_running() for c in self.children):
            return any([c.stop_and_save() for c in self.children if c.solver_running()])
        with self._lock:
            case_dir = self._case_dir
        # schon angefordert (zweiter Klick, Ziel gerade erreicht): nicht als „läuft nicht“ melden,
        # sonst würde stattdessen abgebrochen und der Stand ginge verloren
        ok = bool(case_dir is not None and (request_write_now(case_dir) or write_now_requested(case_dir)))
        if ok:
            self._user_stop = True
        return ok

    def cancel(self) -> None:
        """Laufenden Schritt abbrechen (thread-sicher, z. B. aus der GUI)."""
        self._cancelled.set()
        for c in self.children:
            c.cancel()
        with self._lock:
            if self._proc and self._proc.poll() is None and self._case_dir:
                self.backend.terminate(self._case_dir, self._proc)

    def run_step(
        self,
        case_dir: Path,
        args: list[str],
        log_name: str,
        on_line: LineCallback | None = None,
        check: bool = True,
    ) -> StepResult:
        if self._cancelled.is_set():
            raise Cancelled("Berechnung wurde abgebrochen")
        case_dir = Path(case_dir)
        path_problem = getattr(self.backend, "path_problem", None)
        problem = path_problem(case_dir) if path_problem else None
        if problem:
            raise OpenFOAMError(problem)
        cmd = self.backend.command(case_dir, args)
        log_path = case_dir / f"log.{log_name}"
        with open(log_path, "w", encoding="utf-8") as log:
            with self._lock:
                if self._cancelled.is_set():        # Abbruch kam zwischen Prüfung und Start
                    raise Cancelled("Berechnung wurde abgebrochen")
                self._case_dir = case_dir
                self._step = log_name
                flags = NO_WINDOW.get("creationflags", 0) | getattr(self.backend, "start_flags", 0)
                self._proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding=getattr(self.backend, "encoding", "utf-8"), errors="replace", bufsize=1,
                    creationflags=flags, **popen_options(self.backend, case_dir),
                )
                started = getattr(self.backend, "started", None)
                if started:
                    started(self._proc)
            assert self._proc.stdout is not None
            for line in self._proc.stdout:
                log.write(line)
                if on_line:
                    on_line(line)
            rc = self._proc.wait()
        with self._lock:
            self._proc = None
        if self._cancelled.is_set():
            raise Cancelled("Berechnung wurde abgebrochen")
        if check and rc != 0:
            raise OpenFOAMError(failure_text(args[0], rc, log_path.read_text(encoding="utf-8", errors="replace")))
        return StepResult(cmd, rc, log_path)

    def run_pipe(
        self,
        case_dir: Path,
        on_line: LineCallback | None = None,
        before_solve: Callable[[Path], None] | None = None,
        n_processes: int = 1,
    ) -> SolverLog:
        """Gerades Rohr: blockMesh → checkMesh → … (siehe :meth:`run_case`)."""
        return self.run_case(case_dir, [["blockMesh"]], on_line, before_solve, n_processes)

    def run_case(
        self,
        case_dir: Path,
        mesh_steps: list[list[str]],
        on_line: LineCallback | None = None,
        before_solve: Callable[[Path], None] | None = None,
        n_processes: int = 1,
        decompose_axis: str = "z",
        stop_on_stagnation: bool = True,
        max_skewness: float | None = None,
        goal_check: Callable[[int], str | None] | None = None,
    ) -> SolverLog:
        """Vernetzung (``mesh_steps``) → checkMesh → (before_solve) →
        [decomposePar] → Solver → [reconstructPar].

        ``before_solve`` erhält das Fallverzeichnis, z. B. um Anfangsfelder
        aus dem fertigen Netz zu berechnen. Bei ``n_processes > 1`` wird
        parallel mit MPI gerechnet (Zerlegung in Scheiben entlang
        ``decompose_axis``) und das Ergebnis anschließend zusammengeführt.
        ``goal_check(iteration)`` wird alle 25 Iterationen aufgerufen; liefert sie einen Text,
        sind die Zielgrößen konvergiert und die Rechnung wird beendet (wie in SolidWorks Flow).
        Liefert das Solverprotokoll."""
        problem = openfoam_path_problem(case_dir)
        if problem:
            raise OpenFOAMError(problem)
        for step in mesh_steps:
            self.run_step(case_dir, step, step[0], on_line)
        mesh = self.run_step(case_dir, ["checkMesh"], "checkMesh", on_line, check=False)
        text = mesh.log_path.read_text(encoding="utf-8", errors="replace")
        from cfd_studio.meshing.mesh_quality import SKEW_ERROR, hard_failures, parse_check_mesh

        q = parse_check_mesh(text)
        if not q.mesh_ok:
            raise OpenFOAMError(
                "Das Rechennetz ist fehlerhaft (checkMesh): " + "; ".join(hard_failures(q)[:3])
                + ". Abhilfe: feinere Netzstufe wählen oder die Geometrie prüfen (Protokoll log.checkMesh).")
        skew_limit = max_skewness or SKEW_ERROR
        if q.max_skewness >= skew_limit:
            raise OpenFOAMError(
                f"Das Rechennetz hat zu stark verzerrte Zellen (Schiefe {q.max_skewness:.1f}, Grenze "
                f"{skew_limit:g}). Abhilfe: feinere Netzstufe oder lokales Netz an engen Stellen.")
        if before_solve:
            before_solve(Path(case_dir))

        log = SolverLog()
        stop_requested = [False]
        last_check = [0]
        last_goal = [0]

        def feed(line: str) -> None:
            log.feed(line)
            if on_line:
                on_line(line)
            # Stagnation (wie das Ende über „Goals“ in SolidWorks Flow): Solver
            # sauber über stopAt writeNow beenden; die Zielgrößenprüfung bewertet danach.
            if not stop_requested[0] and log.diverged:
                stop_requested[0] = request_write_now(case_dir)
                if on_line:
                    on_line("CFD Studio: Die Rechnung divergiert (Kontinuitätsfehler wächst dauerhaft) – Abbruch.\n")
            if goal_check is not None and not stop_requested[0] and log.iterations - last_goal[0] >= 25:
                last_goal[0] = log.iterations
                try:
                    msg = goal_check(log.iterations)
                except Exception:  # noqa: BLE001 – Auswertung darf die Rechnung nicht stören
                    msg = None
                if msg:
                    stop_requested[0] = request_write_now(case_dir)
                    log.goals_converged = True
                    if on_line:
                        on_line(f"CFD Studio: {msg}\n")
            if stop_on_stagnation and not stop_requested[0] and log.iterations - last_check[0] >= 50:
                last_check[0] = log.iterations
                if log.stagnated():
                    stop_requested[0] = request_write_now(case_dir)
                    if on_line:
                        on_line(f"CFD Studio: Residuen stagnieren seit {STAGNATION_WINDOW} Iterationen – "
                                "Rechnung wird beendet und die Zielgröße bewertet.\n")

        solver = self.backend.solver_command()
        if n_processes > 1:
            write_decomposition(case_dir, n_processes, axis=decompose_axis)
            self.run_step(case_dir, ["decomposePar", "-force"], "decomposePar", on_line)
            solver = [*self.backend.mpirun(n_processes), *solver, "-parallel"]
        self._user_stop = False
        result = self.run_step(case_dir, solver, "solver", feed, check=False)
        log.user_stopped, self._user_stop = self._user_stop, False
        if log.fatal_error:
            raise OpenFOAMError(f"Solver abgebrochen:\n{log.fatal_error}")
        if result.returncode != 0:
            text = result.log_path.read_text(encoding="utf-8", errors="replace")
            raise OpenFOAMError(failure_text("Solver", result.returncode, text) + "\n\nMehr dazu in log.solver")
        if n_processes > 1:
            # alle verbliebenen Zwischenstände (purgeWrite) für die Zielgrößen-Bewertung
            self.run_step(case_dir, ["reconstructPar"], "reconstructPar", on_line)
        return log
