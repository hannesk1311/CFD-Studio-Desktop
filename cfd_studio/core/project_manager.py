"""Projektdatei (JSON) laden und speichern – unabhängig von der Oberfläche.

Aufbau eines Projektordners::

    MeinProjekt/
        MeinProjekt.cfdproj      Projektdatei (JSON, menschenlesbar)
        geometry/<Modell>.step   Kopie der importierten STEP-Datei
        mesh/                    aktuelles Netz (snappyHexMesh)
        runs/<Lauf>/             Rechnungen, je Lauf ein Ordner

Die Projektdatei enthält Flächenzuordnung, Netz- und Strömungseinstellungen.
Ergebnisse werden über die Laufordner referenziert; jeder Laufordner
enthält zusätzlich ``cfdstudio_setup.json`` und ``cfdstudio_report.json``
und ist damit für sich reproduzierbar.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from cfd_studio.core.resource_manager import Profile
from cfd_studio.core.step_file import NotStepError, copy_as_step, step_stem
from cfd_studio.meshing.mesh_settings import SnappySettings
from cfd_studio.physics.models import FlowSettings
from cfd_studio.postprocessing.features import ResultFeature

FORMAT_VERSION = 2
SUFFIX = ".cfdproj"


class ProjectError(RuntimeError):
    pass


@dataclass
class RunRecord:
    name: str
    created: str
    status: str = "created"
    note: str = ""                    # Notiz des Anwenders (z. B. „Variante mit Radius 2D“)


@dataclass
class FluidRegion:
    """Zusätzlicher Fluidbereich (eigenes Fluidvolumen, z. B. Mantelseite eines Wärmetauschers)."""

    name: str
    step_file: str | None = None                  # relativ zum Projektordner
    face_roles: dict[int, str] = field(default_factory=dict)
    flow: FlowSettings = field(default_factory=FlowSettings)

    def to_dict(self) -> dict:
        return {"name": self.name, "step_file": self.step_file,
                "face_roles": {str(k): v for k, v in sorted(self.face_roles.items())},
                "flow": self.flow.to_dict()}

    @classmethod
    def from_dict(cls, data: dict) -> "FluidRegion":
        return cls(str(data["name"]), data.get("step_file"),
                   {int(k): str(v) for k, v in data.get("face_roles", {}).items()},
                   FlowSettings.from_dict(data["flow"]) if data.get("flow") else FlowSettings())


MAIN_REGION = "Hauptbereich"


@dataclass
class Project:
    name: str
    step_file: str | None = None                  # relativ zum Projektordner
    face_roles: dict[int, str] = field(default_factory=dict)
    mesh_settings: SnappySettings = field(default_factory=SnappySettings)
    flow: FlowSettings = field(default_factory=FlowSettings)
    profile: Profile = Profile.BALANCED
    runs: list[RunRecord] = field(default_factory=list)
    # Ergebnis-Darstellungen (Schnitte, Bahnen …) – gelten für den jeweils angezeigten Lauf
    result_features: list = field(default_factory=list)
    # weitere Fluidbereiche (Wärmetauscher) und Trennwand zwischen den Bereichen
    regions: list[FluidRegion] = field(default_factory=list)
    wall_material: str = "Stahl"
    wall_conductivity: float = 50.0               # W/(m·K)
    max_wall_gap: float = 0.005                   # m: größter Abstand gegenüberliegender Wände
    # Analyseart: "single" = ein Fluidvolumen (STEP-Flächen zuordnen), "assembly" = Baugruppe mit
    # Deckeln, mehreren Fluiden und Festkörpern (Einstellungen in baugruppe.cfdcht im Projektordner)
    analysis: str = "single"
    comment: str = ""
    inlet_set: bool = True                        # False: neues Projekt, Einlassvorgabe noch nicht gewählt
    path: Path | None = None                      # Projektdatei; None = noch nicht gespeichert

    @property
    def directory(self) -> Path:
        if self.path is None:
            raise ProjectError("Projekt wurde noch nicht gespeichert")
        return self.path.parent

    def runs_dir(self) -> Path:
        return self.directory / "runs"

    def mesh_dir(self) -> Path:
        return self.directory / "mesh"

    def step_path(self) -> Path | None:
        return self.directory / self.step_file if self.step_file else None

    def import_step(self, source: Path) -> Path:
        """STEP-Datei in den Projektordner kopieren (Projekt bleibt in sich
        vollständig, auch wenn die Originaldatei verschoben wird)."""
        source = Path(source)
        target = self.directory / "geometry" / (safe_name(step_stem(source)) + ".step")
        _copy_step(source, target)
        self.step_file = target.relative_to(self.directory).as_posix()
        self.face_roles = {}
        return target

    def import_region_step(self, name: str, source: Path) -> FluidRegion:
        """STEP-Datei eines weiteren Fluidbereichs in den Projektordner kopieren und den Bereich anlegen."""
        source = Path(source)
        if name == MAIN_REGION or any(r.name == name for r in self.regions):
            raise ProjectError(f"Fluidbereich „{name}“ gibt es bereits")
        target = self.directory / "geometry" / (safe_name(name) + "_" + safe_name(step_stem(source)) + ".step")
        _copy_step(source, target)
        region = FluidRegion(name=name, step_file=target.relative_to(self.directory).as_posix())
        self.regions.append(region)
        return region

    def new_run(self) -> tuple[RunRecord, Path]:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        name = f"run-{stamp}"
        i = 2
        while (self.runs_dir() / name).exists() or any(r.name == name for r in self.runs):
            name = f"run-{stamp}-{i}"
            i += 1
        rec = RunRecord(name=name, created=datetime.now().isoformat(timespec="seconds"))
        self.runs.append(rec)
        return rec, self.runs_dir() / name

    def run_size(self, name: str) -> int:
        """Speicherbedarf eines Laufs in Byte."""
        d = self.runs_dir() / name
        return sum(f.stat().st_size for f in d.rglob("*") if f.is_file()) if d.is_dir() else 0

    def delete_run(self, name: str) -> None:
        """Lauf aus dem Projekt entfernen und seinen Ordner löschen (nur innerhalb von runs/)."""
        if not any(r.name == name for r in self.runs):
            raise ProjectError(f"Lauf {name} gehört nicht zum Projekt")
        target = (self.runs_dir() / name).resolve()
        if target.parent != self.runs_dir().resolve() or not name or name in (".", ".."):
            raise ProjectError(f"Ungültiger Laufname {name!r}")
        if target.exists():
            shutil.rmtree(target)
        self.runs = [r for r in self.runs if r.name != name]

    def to_dict(self) -> dict:
        return {
            "format": "CFD Studio Project",
            "format_version": FORMAT_VERSION,
            "name": self.name,
            "step_file": self.step_file,
            "face_roles": {str(k): v for k, v in sorted(self.face_roles.items())},
            "mesh_settings": self.mesh_settings.to_dict(),
            "flow": self.flow.to_dict(),
            "profile": self.profile.value,
            "runs": [r.__dict__ for r in self.runs],
            "result_features": [f.to_dict() for f in self.result_features],
            "regions": [r.to_dict() for r in self.regions],
            "wall_material": self.wall_material,
            "wall_conductivity": self.wall_conductivity,
            "max_wall_gap": self.max_wall_gap,
            "analysis": self.analysis,
            "comment": self.comment,
            "inlet_set": self.inlet_set,
        }

    @classmethod
    def from_dict(cls, data: dict, path: Path | None = None) -> "Project":
        if not isinstance(data, dict) or data.get("format") != "CFD Studio Project":
            raise ProjectError("Keine CFD-Studio-Projektdatei")
        version = int(data.get("format_version", 0))
        if version > FORMAT_VERSION:
            raise ProjectError(
                f"Projektdatei hat Format {version}, diese Version unterstützt bis {FORMAT_VERSION}"
            )
        if version < 2:
            raise ProjectError(
                "Älteres Projektformat (gerades Rohr ohne STEP-Geometrie) – bitte ein neues "
                "Projekt anlegen und die STEP-Datei importieren."
            )
        try:
            return cls(
                name=str(data["name"]),
                step_file=data.get("step_file"),
                face_roles={int(k): str(v) for k, v in data.get("face_roles", {}).items()},
                mesh_settings=SnappySettings.from_dict(data.get("mesh_settings", {})),
                flow=FlowSettings.from_dict(data["flow"]),
                profile=Profile(data.get("profile", Profile.BALANCED.value)),
                runs=[RunRecord(**r) for r in data.get("runs", [])],
                result_features=[ResultFeature.from_dict(f) for f in data.get("result_features", [])],
                regions=[FluidRegion.from_dict(r) for r in data.get("regions", [])],
                wall_material=str(data.get("wall_material", "Stahl")),
                wall_conductivity=float(data.get("wall_conductivity", 50.0)),
                max_wall_gap=float(data.get("max_wall_gap", 0.005)),
                analysis=str(data.get("analysis", "single")),
                comment=str(data.get("comment", "")),
                inlet_set=bool(data.get("inlet_set", True)),
                path=path,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProjectError(f"Projektdatei beschädigt oder unvollständig: {exc}") from exc


def _copy_step(source: Path, target: Path) -> None:
    try:
        copy_as_step(source, target)
    except NotStepError as exc:
        raise ProjectError(str(exc)) from exc


def safe_name(name: str) -> str:
    """Dateisystemtauglicher Name (Windows-kompatibel).

    Leerzeichen und Apostrophe werden ersetzt, weil OpenFOAM sie in Pfaden
    nicht verarbeitet.
    """
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f\s\']', "_", name.strip()).strip(" ._")
    return cleaned or "Projekt"


def create_project(parent_dir: Path, name: str) -> Project:
    directory = Path(parent_dir) / safe_name(name)
    if directory.exists() and any(directory.iterdir()):
        raise ProjectError(f"Ordner {directory} existiert bereits und ist nicht leer")
    directory.mkdir(parents=True, exist_ok=True)
    project = Project(name=name, path=directory / f"{safe_name(name)}{SUFFIX}")
    save_project(project)
    return project


def clone_project(project: Project, parent_dir: Path, name: str, with_results: bool = False, copy=None) -> Project:
    """Projektordner unter neuem Namen kopieren: Modell, Netz und Einstellungen, auf Wunsch mit allen Läufen.
    ``copy(quelle, ziel, ausgelassene Namen)``: eigene Kopierfunktion mit Fortschritt; Ausnahme = Abbruch."""
    target = Path(parent_dir) / safe_name(name)
    if target.exists():
        raise ProjectError(f"Den Ordner {target} gibt es schon.")
    if project.directory.resolve() in target.resolve().parents:
        raise ProjectError("Der Klon kann nicht im Ordner des Projekts selbst liegen.")
    skip = {project.path.name} | (set() if with_results else {"runs"})
    try:
        if copy is not None:
            copy(project.directory, target, skip)
        else:
            shutil.copytree(project.directory, target,
                            ignore=lambda d, names: skip & set(names) if Path(d) == project.directory else ())
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    clone = Project.from_dict(project.to_dict())
    clone.name = name
    if not with_results:
        clone.runs = []
    save_project(clone, target / f"{safe_name(name)}{SUFFIX}")
    return clone


def save_project(project: Project, path: Path | None = None) -> Path:
    """Atomar speichern: erst temporäre Datei, dann umbenennen."""
    target = Path(path or project.path or "")
    if not target.name:
        raise ProjectError("Kein Speicherort angegeben")
    if target.suffix != SUFFIX:
        target = target.with_suffix(SUFFIX)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(SUFFIX + ".tmp")
    tmp.write_text(json.dumps(project.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    os.replace(tmp, target)
    project.path = target
    return target


def load_project(path: Path) -> Project:
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ProjectError(f"Projektdatei ist kein gültiges JSON: {exc}") from exc
    except OSError as exc:
        raise ProjectError(f"Projektdatei nicht lesbar: {exc}") from exc
    return Project.from_dict(data, path)
