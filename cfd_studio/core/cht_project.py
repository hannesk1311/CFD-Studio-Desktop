"""Projekt „Wärmetauscher aus Baugruppe“ (Fluide und Festkörper gekoppelt).

Ordneraufbau::

    <Projekt>/<name>.cfdcht      Einstellungen (JSON)
    <Projekt>/baugruppe/         importierte STEP-Datei
    <Projekt>/geometrie/         Zerlegung (cht_geometry.json, regions.stl)
    <Projekt>/netz/              gemeinsames Netz aller Bereiche
    <Projekt>/laeufe/run-…/      je Rechnung: Fluid-Fälle, Festkörper, cht_ergebnis.json
"""

from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from cfd_studio.core.project_manager import ProjectError, safe_name
from cfd_studio.core.step_file import NotStepError, copy_as_step, step_stem

SUFFIX = ".cfdcht"
SYMMETRY_CHOICES = {
    "none": ("ganzes Modell", None),
    "x-": ("Halbmodell, Symmetrie x = 0 (Seite x < 0)", ("x", -1)),
    "x+": ("Halbmodell, Symmetrie x = 0 (Seite x > 0)", ("x", 1)),
    "y-": ("Halbmodell, Symmetrie y = 0 (Seite y < 0)", ("y", -1)),
    "y+": ("Halbmodell, Symmetrie y = 0 (Seite y > 0)", ("y", 1)),
    "z-": ("Halbmodell, Symmetrie z = 0 (Seite z < 0)", ("z", -1)),
    "z+": ("Halbmodell, Symmetrie z = 0 (Seite z > 0)", ("z", 1)),
}


def step_file_name(source: Path) -> str:
    """Name, unter dem :meth:`ChtProject.import_step` eine STEP-Datei im Projektordner ablegt."""
    return safe_name(step_stem(Path(source))) + ".step"


@dataclass
class ChtProject:
    name: str
    step_file: str | None = None              # relativ zum Projektordner
    symmetry: str = "none"
    ignore: list[str] = field(default_factory=list)
    porous: list[str] = field(default_factory=list)          # Namensteile poröser Teile (Lochbleche)
    lids: list[str] = field(default_factory=list)            # zusätzliche Deckel (Namensteile, z. B. Scheibe im Flansch)
    discs: list[dict] = field(default_factory=list)          # ergänzte Deckelscheiben {name, center, axis, diameter, thickness}
    setup: dict | None = None                 # ChtSetup.to_dict()
    general: dict | None = None               # Projekteinstellungen aus dem Assistenten (core.project_setup)
    mesh_signature: str | None = None         # Einstellungen, mit denen das Netz erzeugt wurde
    runs: list[str] = field(default_factory=list)
    # Referenzwerte (z. B. SolidWorks, Messung): {"label", "whole" (ganzes Bauteil), "values": {Größe: Wert}}
    references: dict = field(default_factory=dict)
    result_features: list = field(default_factory=list)   # eigene Ergebnisdarstellungen (ResultFeature.to_dict)
    # Mehrere Simulationen (wie „Projekte“ in SolidWorks Flow): ``setup``/``references``/``result_features`` oben
    # gehören immer zur aktiven Simulation, die übrigen liegen in ``simulations`` (Name → Zustand).
    active_sim: str = "Simulation 1"
    simulations: dict = field(default_factory=dict)
    run_sims: dict = field(default_factory=dict)          # Lauf → Simulation, in der er gerechnet wurde
    path: Path | None = None

    @property
    def directory(self) -> Path:
        assert self.path is not None
        return self.path.parent

    def geometry_dir(self) -> Path:
        return self.directory / "geometrie"

    def mesh_dir(self) -> Path:
        return self.directory / "netz"

    def runs_dir(self) -> Path:
        return self.directory / "laeufe"

    def step_path(self) -> Path | None:
        return self.directory / self.step_file if self.step_file else None

    def import_step(self, source: Path) -> Path:
        source = Path(source)
        target = self.directory / "baugruppe" / step_file_name(source)
        try:
            copy_as_step(source, target)
        except NotStepError as exc:
            raise ProjectError(str(exc)) from exc
        self.step_file = target.relative_to(self.directory).as_posix()
        self.setup = None
        for sim in self.simulations.values():     # neue Geometrie: alte Einstellungen passen nirgends mehr
            sim["setup"] = None
        self.mesh_signature = None
        return target

    def new_run_dir(self) -> Path:
        base = time.strftime("run-%Y%m%d-%H%M%S")
        name, n = base, 2
        while (self.runs_dir() / name).exists():          # zwei Läufe in derselben Sekunde
            name, n = f"{base}-{n}", n + 1
        d = self.runs_dir() / name
        d.mkdir(parents=True, exist_ok=False)
        self.runs.append(name)
        self.run_sims[name] = self.active_sim
        return d

    # ------------------------------------------------------------- Simulationen
    def sim_names(self) -> list[str]:
        """Alle Simulationen in der Reihenfolge der Anlage; die aktive ist immer dabei."""
        names = list(self.simulations)
        if self.active_sim not in names:
            names.insert(0, self.active_sim)
        return names

    def _snapshot(self) -> dict:
        import copy

        return {"setup": copy.deepcopy(self.setup), "references": copy.deepcopy(self.references),
                "result_features": copy.deepcopy(self.result_features), "general": copy.deepcopy(self.general)}

    def store_active(self) -> None:
        """Zustand der aktiven Simulation in ``simulations`` ablegen (vor Wechsel und Speichern)."""
        self.simulations[self.active_sim] = self._snapshot()

    def run_sim(self, run: str) -> str:
        """Simulation eines Laufs; ältere Läufe ohne Eintrag gehören zur ersten Simulation."""
        return self.run_sims.get(run) or self.sim_names()[0]

    def runs_of(self, sim: str | None = None) -> list[str]:
        sim = sim or self.active_sim
        return [r for r in self.runs if self.run_sim(r) == sim]

    def unique_sim_name(self, base: str) -> str:
        base = (base or "Simulation").strip() or "Simulation"
        names, name, i = set(self.sim_names()), base, 2
        while name in names:
            name, i = f"{base} ({i})", i + 1
        return name

    def switch_sim(self, name: str) -> None:
        """Aktive Simulation wechseln: Zustand der alten ablegen, den der neuen laden."""
        if name not in self.sim_names():
            raise KeyError(name)
        if name == self.active_sim:
            return
        self.store_active()
        state = self.simulations.get(name) or {}
        self.setup = state.get("setup")
        self.references = state.get("references") or {}
        self.result_features = state.get("result_features") or []
        self.general = state.get("general")
        self.active_sim = name

    def add_sim(self, name: str, copy_active: bool = True) -> str:
        """Neue Simulation anlegen (Kopie der aktiven oder leer: Einstellungen kommen dann aus den Vorgaben)."""
        name = self.unique_sim_name(name)
        self.store_active()
        state = self._snapshot() if copy_active else {"setup": None, "references": {}, "result_features": []}
        if not copy_active:
            state["setup"] = None
        self.simulations[name] = state
        return name

    def clone_sim(self, name: str, with_results: bool = False, copy=None) -> str:
        """Aktive Simulation klonen, auf Wunsch mit ihren Läufen (Ordner werden kopiert, die Originale bleiben).
        ``copy(quelle, ziel)``: eigene Kopierfunktion, z. B. mit Fortschritt; Ausnahme = Abbruch ohne Rest."""
        import shutil

        copy = copy or shutil.copytree
        pairs = []
        if with_results:
            for run in self.runs_of():
                k = 2
                while (self.runs_dir() / f"{run}-k{k}").exists():
                    k += 1
                if (self.runs_dir() / run).is_dir():
                    pairs.append((run, f"{run}-k{k}"))
        try:
            for old, new in pairs:
                copy(self.runs_dir() / old, self.runs_dir() / new)
        except BaseException:
            for _old, new in pairs:
                shutil.rmtree(self.runs_dir() / new, ignore_errors=True)
            raise
        for _old, new in pairs:                       # Studien nennen ihre Einzelläufe: auf die Kopien zeigen lassen
            for f in (self.runs_dir() / new).glob("*.json"):
                text = out = f.read_text(encoding="utf-8")
                for old, repl in sorted(pairs, key=lambda p: -len(p[0])):
                    out = out.replace(f'"{old}"', f'"{repl}"')
                if out != text:
                    f.write_text(out, encoding="utf-8", newline="\n")
        clone = self.add_sim(name, copy_active=True)
        for _old, new in pairs:
            self.runs.append(new)
            self.run_sims[new] = clone
        return clone

    def rename_sim(self, old: str, new: str) -> str:
        new = (new or "").strip()
        if not new or new == old:
            return old
        if new in self.sim_names():
            raise ValueError(f"Es gibt schon eine Simulation „{new}“.")
        self.store_active()
        self.simulations = {(new if k == old else k): v for k, v in self.simulations.items()}
        self.run_sims = {r: (new if s == old else s) for r, s in self.run_sims.items()}
        if self.active_sim == old:
            self.active_sim = new
        return new

    def delete_sim(self, name: str) -> None:
        """Simulation entfernen (nicht die letzte). Ihre Läufe verschwinden aus der Liste, die Ordner bleiben."""
        names = self.sim_names()
        if len(names) < 2:
            raise ValueError("Die letzte Simulation lässt sich nicht löschen.")
        if name == self.active_sim:
            self.switch_sim(next(n for n in names if n != name))
        self.simulations.pop(name, None)
        gone = [r for r in self.runs if self.run_sims.get(r) == name]
        self.runs = [r for r in self.runs if r not in gone]
        self.run_sims = {r: s for r, s in self.run_sims.items() if r not in gone}

    def save(self) -> Path:
        assert self.path is not None
        self.store_active()
        data = {k: v for k, v in asdict(self).items() if k != "path"}
        tmp = self.path.with_name(self.path.name + ".tmp")        # erst ganz schreiben, dann ersetzen
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
        os.replace(tmp, self.path)
        return self.path


def create(parent: Path, name: str) -> ChtProject:
    d = Path(parent) / safe_name(name)
    d.mkdir(parents=True, exist_ok=True)
    p = ChtProject(name, path=d / (safe_name(name) + SUFFIX))
    p.save()
    return p


def load(path: Path) -> ChtProject:
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "name" not in data:
        raise ValueError(f"Die Einstellungsdatei {path.name} ist beschädigt.")
    known = {k: v for k, v in data.items() if k in ChtProject.__dataclass_fields__ and k != "path"}
    return ChtProject(**known, path=path)
