"""Programm aktualisieren (Hilfe → Nach Updates suchen).

Zwei Installationsarten:

* **Git-Ordner** (ZIP + ``CFD_Studio_aktualisieren.bat`` oder ``git clone``): neueste Version
  des Hauptzweigs ``main`` holen (``git fetch``), Änderungen anzeigen, auf Wunsch übernehmen
  (``git reset --hard``) und die Python-Pakete prüfen. Projekte liegen außerhalb und bleiben.
* **Setup.exe**: Der Programmordner ist kein Git-Ordner. Updates kommen als neue Setup.exe
  (GitHub → Releases); sie installiert über die alte Version.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_URL = "https://github.com/hannesk1311/cfd-studio-desktop.git"
BRANCH = "main"
SETUP_PAGE = "https://github.com/hannesk1311/cfd-studio-desktop/releases/latest"
TIMEOUT = 120


def program_dir() -> Path:
    """Ordner, der ``cfd_studio`` enthält."""
    return Path(__file__).resolve().parents[2]


def installed_build(root: Path | None = None) -> str:
    """Versionsangabe einer Setup-Installation (``cfd_studio/BUILD.txt``), sonst ''."""
    p = (root or program_dir()) / "cfd_studio" / "BUILD.txt"
    try:
        return p.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


@dataclass
class UpdateInfo:
    kind: str                       # "git" | "setup" | "error"
    current: str = ""               # aktueller Stand (Datum, Text)
    available: bool = False
    changes: list[str] = field(default_factory=list)   # neue Änderungen (neueste zuerst)
    message: str = ""


def _git(root: Path, *args: str, check: bool = True) -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    res = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=TIMEOUT,
                         encoding="utf-8", errors="replace", creationflags=flags)
    if check and res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout).strip() or f"git {' '.join(args)} fehlgeschlagen")
    return res.stdout.strip()


def check(root: Path | None = None, remote: str | None = None, branch: str = BRANCH) -> UpdateInfo:
    """Gibt es eine neuere Version? ``remote``: Quelle (Standard: ``origin`` bzw. GitHub)."""
    root = Path(root or program_dir())
    if not (root / ".git").exists():
        return UpdateInfo("setup", installed_build(root) or "Setup-Installation",
                          message="Diese Installation stammt aus der Setup.exe. Neue Versionen gibt es als neue "
                                  "Setup.exe – sie installiert über die alte, Projekte bleiben erhalten.")
    if shutil.which("git") is None:
        return UpdateInfo("error", message="Git wurde nicht gefunden. Bitte „Git for Windows“ (git-scm.com) "
                                           "installieren oder die Setup.exe verwenden.")
    try:
        current = _git(root, "log", "-1", "--format=%cd – %s", "--date=format:%d.%m.%Y %H:%M", check=False)
        src = remote or ("origin" if _git(root, "remote", check=False) else REPO_URL)
        _git(root, "fetch", "-q", src, branch)
        new = _git(root, "log", "--format=%cd – %s", "--date=format:%d.%m.%Y", "HEAD..FETCH_HEAD")
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        return UpdateInfo("error", message=f"Neueste Version konnte nicht geladen werden: {exc}. "
                                           "Internetverbindung prüfen.")
    changes = [x for x in new.splitlines() if x.strip()]
    return UpdateInfo("git", current, bool(changes), changes,
                      f"{len(changes)} neue Änderung(en)." if changes else "CFD Studio ist aktuell.")


def apply(root: Path | None = None, install_packages: bool = True, on_line=None) -> str:
    """Geholte Version übernehmen (nach :func:`check`). Liefert den neuen Stand."""
    root = Path(root or program_dir())
    say = on_line or (lambda s: None)
    _git(root, "reset", "-q", "--hard", "FETCH_HEAD")
    stand = _git(root, "log", "-1", "--format=%cd – %s", "--date=format:%d.%m.%Y %H:%M", check=False)
    say(f"Neuer Stand: {stand}\n")
    req = root / "cfd_studio" / "requirements.txt"
    if install_packages and req.exists():
        say("Python-Pakete werden geprüft …\n")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(req)], capture_output=True,
                             text=True, timeout=1800, creationflags=flags)
        if res.returncode != 0:
            say("Pakete konnten nicht vollständig installiert werden:\n" + (res.stderr or "")[-2000:] + "\n")
    return stand


__all__ = ["UpdateInfo", "check", "apply", "program_dir", "installed_build", "SETUP_PAGE"]
