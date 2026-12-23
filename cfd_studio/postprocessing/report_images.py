"""Standbilder für den Ergebnisbericht.

Der Anwender hält eine Ergebnisdarstellung so fest, wie sie gerade in der
3D-Ansicht zu sehen ist (Kamera, Schnitte, Farbskalen). Die Bilder liegen im
Laufordner unter ``berichtsbilder/`` mit einer Liste ``bilder.json``
(Datei, Bildunterschrift, Zeitpunkt) und erscheinen im PDF-Bericht im
Abschnitt „Eigene Darstellungen“ in der festgehaltenen Reihenfolge.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

FOLDER = "berichtsbilder"
INDEX = "bilder.json"


def _index(run_dir: Path) -> Path:
    return Path(run_dir) / FOLDER / INDEX


def list_images(run_dir: Path) -> list[dict]:
    """Festgehaltene Bilder eines Laufs (nur vorhandene Dateien)."""
    p = _index(run_dir)
    try:
        items = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [i for i in items if (p.parent / i.get("file", "")).exists()]


def _write(run_dir: Path, items: list[dict]) -> None:
    p = _index(run_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")


def new_image_path(run_dir: Path) -> Path:
    """Freier Dateiname für das nächste Bild."""
    d = Path(run_dir) / FOLDER
    d.mkdir(parents=True, exist_ok=True)
    k = 1
    while (d / f"bild_{k:02d}.png").exists():
        k += 1
    return d / f"bild_{k:02d}.png"


def add_image(run_dir: Path, image: Path, caption: str) -> dict:
    """Bild (bereits unter ``new_image_path`` gespeichert) mit Unterschrift in die Liste aufnehmen."""
    items = list_images(run_dir)
    item = {"file": Path(image).name, "caption": caption.strip(), "time": time.strftime("%d.%m.%Y %H:%M")}
    items.append(item)
    _write(run_dir, items)
    return item


def remove_image(run_dir: Path, index: int) -> None:
    items = list_images(run_dir)
    if 0 <= index < len(items):
        f = Path(run_dir) / FOLDER / items[index]["file"]
        del items[index]
        _write(run_dir, items)
        f.unlink(missing_ok=True)


def move_image(run_dir: Path, index: int, step: int) -> None:
    items = list_images(run_dir)
    j = index + step
    if 0 <= index < len(items) and 0 <= j < len(items):
        items[index], items[j] = items[j], items[index]
        _write(run_dir, items)


def set_caption(run_dir: Path, index: int, caption: str) -> None:
    items = list_images(run_dir)
    if 0 <= index < len(items):
        items[index]["caption"] = caption.strip()
        _write(run_dir, items)


def report_images(run_dir: Path) -> list[tuple[Path, str]]:
    """(Pfad, Bildunterschrift) für den PDF-Bericht."""
    d = Path(run_dir) / FOLDER
    return [(d / i["file"], i.get("caption") or i["file"]) for i in list_images(run_dir)]


__all__ = ["list_images", "new_image_path", "add_image", "remove_image", "move_image", "set_caption",
           "report_images", "FOLDER"]
