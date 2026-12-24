"""Anwendungseinstellungen (JSON im Benutzerprofil) und Backend-Auswahl."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from cfd_studio.solver.openfoam_manager import (
    Backend, LocalBackend, WslBackend, detect_local_backend, detect_windows_openfoam,
)

APP_NAME = "CFD Studio"
APP_VERSION = "0.1.1"


def settings_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "CFD Studio" / "settings.json"


@dataclass
class AppSettings:
    backend: str = "auto"                      # auto | local | wsl | windows
    windows_openfoam_dir: str = ""             # OpenFOAM direkt unter Windows; leer = automatisch suchen
    wsl_distribution: str = "Ubuntu-24.04"
    wsl_bashrc: str = "/usr/lib/openfoam/openfoam2506/etc/bashrc"
    local_bashrc: str = ""                     # leer = automatisch suchen
    view3d: str = "interactive"                # interactive | static (Bild, ohne OpenGL-Fenster)
    recent_projects: list[str] = field(default_factory=list)
    units: dict = field(default_factory=dict)  # Einheitensystem der Ergebnisanzeige (core.units.UnitSystem)
    tree_folders: dict = field(default_factory=dict)   # „Baumstruktur anpassen“: leere Ordner zeigen (ui.tree_folders)
    domain_box: bool = True                    # Quader des Rechengebiets in der Geometrie- und Netzansicht
    goal_order: str = "chrono"                 # Ziele im Analysebaum: chrono | alpha („Baumstrukturordnung“)
    mouse: str = "solidworks"                  # Maussteuerung 3D: solidworks | vtk
    mouse_opts: dict = field(default_factory=dict)   # Feineinstellung (ui.mouse_style.MouseOptions)
    # KI-Assistent (core/assistant.py): Ollama lokal, OpenAI-kompatibel (Foundry Local …) oder Azure OpenAI
    ai_kind: str = "ollama"                    # ollama | openai | azure
    ai_base_url: str = "http://localhost:11434"
    ai_model: str = "qwen3:8b"
    ai_api_key: str = ""                       # nur Azure/gesicherte Dienste; steht im Klartext in settings.json
    ai_num_ctx: int = 16384                    # Ollama: Kontextlänge je Anfrage
    ai_models: list = field(default_factory=list)   # zuletzt beim Dienst abgefragte Modelle (Auswahlliste)
    ai_temperature: float = 0.2                # niedrig = genauere Werkzeugaufrufe; < 0 = Modellstandard
    ai_api_version: str = ""                   # Azure (klassische Endpunkte), z. B. 2024-10-21
    ai_think: str = "aus"                      # Ollama „Denken“: aus | niedrig | mittel | hoch | an | standard
    ai_keep_alive: str = "30m"                 # Ollama: Modell so lange geladen halten (leer = Ollama-Standard 5 min)
    ai_stream: bool = True                     # Antwort Stück für Stück anzeigen (Streaming)

    def add_recent(self, path: Path, limit: int = 8) -> None:
        p = str(path)
        self.recent_projects = [p] + [r for r in self.recent_projects if r != p][: limit - 1]


def load_settings(path: Path | None = None) -> AppSettings:
    path = path or settings_path()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return AppSettings()
    try:
        data = json.loads(text)
        default = AppSettings()
        known = {k: v for k, v in data.items() if k in AppSettings.__dataclass_fields__
                 and (getattr(default, k) is None or isinstance(v, type(getattr(default, k)))
                      or (type(getattr(default, k)) is float and type(v) is int))}
        return AppSettings(**known)
    except (ValueError, TypeError, AttributeError):
        try:                            # aufheben: das nächste Speichern schreibt sonst Standardwerte darüber
            path.with_name(path.name + ".defekt").write_text(text, encoding="utf-8", newline="\n")
        except OSError:
            pass
        return AppSettings()


def save_settings(settings: AppSettings, path: Path | None = None) -> None:
    path = path or settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")        # als Ganzes austauschen, nie halb geschrieben
    tmp.write_text(json.dumps(asdict(settings), indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    os.replace(tmp, path)


class BackendUnavailable(RuntimeError):
    pass


def backend_kind(settings: AppSettings) -> str:
    """Berechnungssystem auflösen: ``local``, ``wsl`` oder ``windows``.

    ``auto`` unter Windows: WSL2, wenn dort eine Linux-Distribution installiert ist, sonst OpenFOAM direkt
    unter Windows, falls vorhanden. Fehlt beides, bleibt es bei WSL2 (Meldungen und Systemprüfung dazu)."""
    if settings.backend != "auto":
        return settings.backend
    if sys.platform != "win32":
        return "local"
    from cfd_studio.solver.openfoam_manager import wsl_distributions

    if not wsl_distributions() and detect_windows_openfoam(settings.windows_openfoam_dir):
        return "windows"
    return "wsl"


def create_backend(settings: AppSettings) -> Backend:
    """Backend gemäß Einstellungen, siehe :func:`backend_kind`."""
    kind = backend_kind(settings)
    if kind == "windows":
        windows = detect_windows_openfoam(settings.windows_openfoam_dir)
        if windows is None:
            where = settings.windows_openfoam_dir or "an den üblichen Stellen"
            raise BackendUnavailable(
                f"OpenFOAM für Windows wurde nicht gefunden ({where}). Den Ordner unter "
                "Extras → Einstellungen angeben oder dort WSL2 wählen.")
        return windows
    if kind == "wsl":
        from cfd_studio.solver.openfoam_manager import pick_distribution, wsl_distributions

        distro = pick_distribution(settings.wsl_distribution, wsl_distributions())
        return WslBackend(distribution=distro, bashrc=settings.wsl_bashrc)
    if settings.local_bashrc:
        return LocalBackend(bashrc=settings.local_bashrc)
    backend = detect_local_backend()
    if backend is None:
        raise BackendUnavailable(
            "Keine OpenFOAM-Installation gefunden. Pfad zur OpenFOAM-bashrc unter "
            "Extras → Einstellungen angeben."
        )
    return backend
