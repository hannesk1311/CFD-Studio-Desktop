"""Ablage für Berichte, Bilder und Animationen im Projektordner: ohne Dateidialog speichern und gleich öffnen.

    <Projektordner>/Berichte/Bericht_<Projekt>_<Lauf>_<Zeit>.pdf
    <Projektordner>/Bilder/<Lauf>/<Titel>_<Zeit>.png
    <Projektordner>/Animationen/<Lauf>/<Titel>_<Zeit>.gif|mp4
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

REPORTS, IMAGES, ANIMATIONS = "Berichte", "Bilder", "Animationen"

_target: Callable[[], tuple | None] | None = None


def set_target(target: Callable[[], tuple | None] | None) -> None:
    """``target()`` liefert (Projektordner, Lauf) oder ``None``; dann fragt die Oberfläche nach dem Ort."""
    global _target
    _target = target


def clean(text: str) -> str:
    """Als Dateiname brauchbar, auch unter Windows."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f\s–]+', "_", text).strip("_. ")[:80] or "Ansicht"


def new_path(project_dir: Path, folder: str, stem: str, suffix: str, run: str = "") -> Path:
    """Noch freier Dateiname mit Datum und Uhrzeit; der Ordner wird angelegt."""
    d = Path(project_dir) / folder
    if run:
        d /= clean(run)
    d.mkdir(parents=True, exist_ok=True)
    base = f"{clean(stem)}_{time.strftime('%Y-%m-%d_%H-%M-%S')}"
    path, n = d / f"{base}{suffix}", 2
    while path.exists():
        path, n = d / f"{base}_{n}{suffix}", n + 1
    return path


def auto_path(folder: str, stem: str, suffix: str) -> Path | None:
    """Ablageort im offenen Projekt, nach Läufen geordnet (Berichte liegen zusammen). ``None``: kein Projekt."""
    target = _target() if _target is not None else None
    if target is None:
        return None
    project_dir, run = target
    if folder == REPORTS:
        return new_path(project_dir, folder, f"{stem}_{run}" if run else stem, suffix)
    return new_path(project_dir, folder, stem, suffix, run)


def open_file(path: Path) -> None:
    """Mit dem Standardprogramm des Rechners öffnen."""
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
