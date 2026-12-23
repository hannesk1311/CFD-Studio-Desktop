"""KI-Hilfe: einen Prompt für ChatGPT, Claude o. Ä. erzeugen, wenn Installation oder Rechnung trotz
Anleitung nicht klappen.

Der Prompt beschreibt CFD Studio und seine Umgebung (Windows, WSL2, Ubuntu, OpenFOAM), die
üblichen Fehlerquellen und bittet um eine Schritt-für-Schritt-Hilfe für Einsteiger. Das Programm
füllt Systemdaten, das Ergebnis der Systemprüfung und die letzten Protokollzeilen selbst ein.
Benutzername und persönliche Pfade werden dabei unkenntlich gemacht; nichts wird automatisch
verschickt – der Anwender kopiert den Text selbst in die KI seiner Wahl.
"""

from __future__ import annotations

import getpass
import os
import platform
import re
import sys
from pathlib import Path

PROMPT = """Du bist ein geduldiger Support-Techniker. Hilf mir Schritt für Schritt, ein Problem mit dem
Programm „CFD Studio“ zu lösen. Ich bin Einsteiger: Erkläre jeden Schritt genau (wo klicke ich, was
tippe ich wo ein, was sollte danach zu sehen sein) und frage nach, wenn dir eine Angabe fehlt.
Schlage keine Schritte vor, die Sicherheitsfunktionen abschalten (Virenschutz, Firewall, UAC).

## Was CFD Studio ist
- Strömungs- und Wärmeübertragungssimulation für Windows mit Oberfläche wie SolidWorks Flow
  Simulation (Python 3.12, PySide6/Qt, PyVista/VTK, gmsh).
- Gerechnet wird mit OpenFOAM (ESI-Version von openfoam.com, z. B. v2506), das unter Windows in
  WSL2 (Windows-Subsystem für Linux) in Ubuntu 24.04 läuft. CFD Studio ruft OpenFOAM über wsl.exe auf
  und lädt die Umgebung aus /usr/lib/openfoam/openfoam2506/etc/bashrc.
- Installation: Setup.exe (installiert ohne Administratorrechte nach
  %LOCALAPPDATA%\\Programs\\CFD Studio, Python ist eingebaut) oder ZIP-Ordner mit
  CFD_Studio_starten.bat (braucht Python 3.12 mit „Add python.exe to PATH“).
- Voraussetzungen: Windows 10 64-Bit ab Version 2004 (Build 19041, besser 22H2) oder Windows 11,
  Virtualisierung im BIOS/UEFI eingeschaltet (Intel VT-x bzw. AMD SVM), empfohlen 16 GB RAM oder mehr.

- Ohne WSL: Extras → Einstellungen → Berechnungssystem „Windows direkt (ohne WSL)“ nutzt das
  OpenFOAM-Paket für Windows (v2606, MinGW) von openfoam.com. Es braucht die 64-Bit-msmpi.dll von
  Microsoft MPI, einen Ordner ohne Leerzeichen und kann keine Festigkeitsrechnung (CalculiX nur in WSL2).

## Übliche Einrichtung
1. Setup.exe ausführen (Warnung „Unbekannter Herausgeber“: Weitere Informationen → Trotzdem ausführen).
2. PowerShell als Administrator: `wsl --install -d Ubuntu-24.04` (auf älterem Windows 10:
   `wsl --install -d Ubuntu --web-download`), PC neu starten, in Ubuntu Benutzername/Passwort anlegen.
3. Im Ubuntu-Fenster OpenFOAM installieren:
   `curl -s https://dl.openfoam.com/add-debian-repo.sh | sudo bash && sudo apt-get install -y openfoam2506-default`
4. In CFD Studio: Extras → Systemprüfung – alle Zeilen grün?
5. Optional mehr Arbeitsspeicher für WSL: Datei %UserProfile%\\.wslconfig mit
   `[wsl2]` und `memory=24GB` (etwa 75 % des RAM), danach `wsl --shutdown`.

## Bekannte Fehler und Ursachen
- Windows direkt, Code 3221225781 (0xC0000135): msmpi.dll fehlt – Microsoft MPI installieren.
- Windows direkt, Code 3221225595 (0xC000007B): 32-Bit- statt 64-Bit-Fassung der msmpi.dll.
- „HCS_E_HYPERV_NOT_INSTALLED“ / „Virtual Machine Platform“: Virtualisierung im BIOS einschalten
  bzw. Windows-Features „Virtual Machine Platform“ und „Windows-Subsystem für Linux“ aktivieren.
- „Ungültiger Verteilungsname“: altes WSL – `wsl --update`, dann `--web-download` verwenden.
- OpenFOAM nicht gefunden: Schritt 3 fehlt oder andere Version installiert (Pfad unter
  Extras → Einstellungen anpassen).
- Projektordner mit Leerzeichen im Pfad: OpenFOAM kann damit nicht umgehen – z. B. C:\\CFD\\Projekte nutzen.
- 3D-Ansicht bleibt leer (Grafiktreiber, Remote-Desktop): Extras → Einstellungen → 3D-Ansicht „Bild“.
- Abbruch beim Vernetzen großer Modelle: zu wenig WSL-Arbeitsspeicher (siehe .wslconfig).
- Programm startet nicht: Startmenü „CFD Studio (mit Meldungsfenster)“ zeigt die Fehlermeldung.

## Mein System
{system}

## Ergebnis der Systemprüfung (Extras → Systemprüfung)
{checks}

## Letzte Meldungen im Protokoll von CFD Studio
{log}

## Mein Problem
{problem}
"""

PLACEHOLDER_SYSTEM = "(bitte eintragen: Windows-Version, z. B. „Windows 11 23H2“ oder „Windows 10 22H2“, RAM)"
PLACEHOLDER_CHECKS = "(bitte die Tabelle aus Extras → Systemprüfung hier hineinkopieren, falls das Programm startet)"
PLACEHOLDER_LOG = "(bitte die Fehlermeldung bzw. den Text aus dem Reiter „Protokoll“ hier hineinkopieren)"
PLACEHOLDER_PROBLEM = ("(bitte beschreiben: Was wollte ich tun? Was habe ich gemacht? Was ist passiert – "
                       "genaue Fehlermeldung?)")


def anonymize(text: str) -> str:
    """Benutzername und persönliche Ordner unkenntlich machen."""
    if not text:
        return text
    out = text
    home = str(Path.home())
    for h in {home, home.replace("\\", "/")}:
        if len(h) > 3:
            out = out.replace(h, "%USERPROFILE%")
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if user and len(user) >= 3:
        out = re.sub(re.escape(user), "<Benutzer>", out, flags=re.I)
    out = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "<E-Mail>", out)
    return out


def system_text() -> str:
    """Systemdaten ohne persönliche Angaben."""
    from cfd_studio.app.config import APP_VERSION
    from cfd_studio.core.updater import installed_build, program_dir

    from cfd_studio.core.system_check import windows_version

    name, build, display = windows_version()
    if name:
        lines = [f"- Betriebssystem: {name} {display} (Build {build}), {platform.machine()}".replace("  ", " ")]
    else:
        lines = [f"- Betriebssystem: {platform.system()} {platform.release()}, {platform.machine()}"]
    try:
        from cfd_studio.core.resource_manager import detect_local_hardware

        hw = detect_local_hardware()
        if getattr(hw, "memory_total_gb", None):
            lines.append(f"- Arbeitsspeicher: {hw.memory_total_gb:.0f} GB, Prozessorkerne: {getattr(hw, 'physical_cores', '?')}")
    except Exception:  # noqa: BLE001 – Zusatzangabe
        pass
    build = installed_build().replace("\n", ", ")
    kind = "Setup.exe" if build else ("ZIP/Git-Ordner" if (program_dir() / ".git").exists() else "ZIP-Ordner")
    lines.append(f"- CFD Studio {APP_VERSION}, Installation: {kind}" + (f" ({build})" if build else ""))
    lines.append(f"- Python {platform.python_version()} ({'eingebaut' if build else sys.executable})")
    return anonymize("\n".join(lines))


def checks_text(items) -> str:
    out = []
    for i in items or ():
        mark = "OK" if i.ok else ("HINWEIS" if getattr(i, "optional", False) else "FEHLER")
        out.append(f"- [{mark}] {i.name}: {i.detail}" + (f" → Vorschlag: {i.hint}" if not i.ok and i.hint else ""))
    return anonymize("\n".join(out))


def build_prompt(problem: str = "", system: str | None = None, checks: str | None = None,
                 log: str | None = None, max_log_lines: int = 60) -> str:
    """Fertiger Prompt; fehlende Angaben bleiben als Platzhalter zum Ausfüllen stehen."""
    log_lines = [ln for ln in (log or "").splitlines() if ln.strip()][-max_log_lines:]
    return PROMPT.format(
        system=system or PLACEHOLDER_SYSTEM,
        checks=checks or PLACEHOLDER_CHECKS,
        log=("```\n" + anonymize("\n".join(log_lines)) + "\n```") if log_lines else PLACEHOLDER_LOG,
        problem=anonymize(problem.strip()) or PLACEHOLDER_PROBLEM)


def template() -> str:
    """Prompt zum Selbstausfüllen (Datei neben der Setup.exe)."""
    return build_prompt()


def main() -> int:            # python -m cfd_studio.core.ai_help > KI_Hilfe_Prompt.txt
    sys.stdout.reconfigure(encoding="utf-8")
    print(template())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["build_prompt", "template", "anonymize", "system_text", "checks_text", "PROMPT"]
