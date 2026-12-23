"""„Projekt löschen“: nur entfernen, was sicher zu diesem Projekt gehört.

Gelöscht werden die Projektdatei(en) und die Datenordner, die CFD Studio selbst anlegt. Alles andere bleibt
liegen; der Ordner verschwindet nur, wenn er danach leer ist. Datenordner bleiben, wenn sich ein weiteres
Projekt den Ordner teilt oder der Ordner auch Fremdes enthält und nicht wie das Projekt heißt („Speichern unter“
in einen beliebigen Ordner)."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from cfd_studio.core import cht_project as cp
from cfd_studio.core import project_manager as pm

DATA_DIRS = ("geometry", "mesh", "mesh_regions", "runs")
ASSEMBLY_DIRS = ("baugruppe", "geometrie", "netz", "laeufe")


@dataclass
class DeletePlan:
    directory: Path
    files: list[Path] = field(default_factory=list)
    folders: list[Path] = field(default_factory=list)
    kept: str = ""                          # Grund, warum Datenordner stehen bleiben

    def question(self, name: str, note: str = "") -> str:
        """Text der Rückfrage: genau das, was verschwindet. ``note``: was damit alles verloren geht."""
        lines = [f"Projekt „{name}“ wirklich löschen?", *(["", note] if note else []), "",
                 "Dauerhaft gelöscht (nicht in den Papierkorb):", *(f"  • {f.name}" for f in self.files),
                 *(f"  • Ordner {d.name} mit allem Inhalt" for d in self.folders), "", f"Ort: {self.directory}", ""]
        lines.append(f"{self.kept}: Die Datenordner bleiben erhalten." if self.kept
                     else "Berichte und andere Dateien in diesem Ordner bleiben erhalten.")
        return "\n".join(lines)


def plan_delete(project_path: Path, assembly: bool = False) -> DeletePlan:
    """Was „Projekt löschen“ für die Projektdatei ``project_path`` entfernen würde (ändert nichts).
    ``assembly``: Das Projekt ist eine Baugruppe. Sonst sind Baugruppen-Einstellungen im Ordner fremd."""
    path = Path(project_path)
    directory = path.parent
    plan = DeletePlan(directory, [p for p in (path, path.with_suffix(pm.SUFFIX + ".tmp")) if p.is_file()])
    if not directory.is_dir():
        return plan
    if any(p.name != path.name for p in directory.glob("*" + pm.SUFFIX)):
        plan.kept = "Im Ordner liegt noch eine weitere Projektdatei"
        return plan
    settings = sorted(directory.glob("*" + cp.SUFFIX))
    named_like_project = directory.name.casefold() == pm.safe_name(path.stem).casefold()
    own = [p for p in settings if assembly and (p.name in ("baugruppe" + cp.SUFFIX, path.stem + cp.SUFFIX)
                                                or (len(settings) == 1 and named_like_project))]
    if len(own) != len(settings):
        plan.kept = "Im Ordner liegen weitere Baugruppen-Einstellungen"
        return plan
    plan.files += own
    data = DATA_DIRS + (ASSEMBLY_DIRS if own else ())
    known = {p.name for p in plan.files} | set(data)
    foreign = [p for p in directory.iterdir()
               if p.name not in known and not (p.name.startswith("Bericht_") and p.suffix.lower() == ".pdf")]
    if foreign and not named_like_project:
        plan.kept = "Der Ordner enthält auch andere Dateien und heißt nicht wie das Projekt"
        return plan
    plan.folders = [directory / n for n in data if (directory / n).is_dir() and not (directory / n).is_symlink()]
    return plan


def delete(plan: DeletePlan) -> list[str]:
    """Plan ausführen; liefert Meldungen. Die Projektdatei bleibt, solange ein Datenordner nicht wegging."""
    errors = []
    for folder in plan.folders:
        try:
            shutil.rmtree(folder)
        except OSError as exc:
            errors.append(f"{folder.name}: {exc}")
    if errors:
        return errors
    for path in plan.files:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            errors.append(f"{path.name}: {exc}")
    try:
        if not any(plan.directory.iterdir()):
            plan.directory.rmdir()
    except OSError:
        pass                                 # z. B. Ordner noch im Explorer geöffnet: bleibt leer stehen
    return errors


__all__ = ["ASSEMBLY_DIRS", "DATA_DIRS", "DeletePlan", "delete", "plan_delete"]
