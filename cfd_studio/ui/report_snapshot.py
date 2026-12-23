"""Standbilder für den Bericht: festhalten und verwalten (Einzelfluid und Baugruppe)."""

from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QVBoxLayout,
)

from cfd_studio.postprocessing import report_images as ri
from cfd_studio.ui import outputs


def take_snapshot(parent, view3d, run_dir: Path | None, run_name: str = "", caption: str | None = None) -> Path | None:
    """Aktuelle 3D-Darstellung als Bild beim Lauf ablegen; Bildunterschrift erfragen."""
    if run_dir is None or not Path(run_dir).exists():
        QMessageBox.information(parent, "CFD Studio", "Zuerst einen Lauf unter „Ergebnisse“ anzeigen – das Bild "
                                                      "gehört zum Bericht dieses Laufs.")
        return None
    by_hand = caption is None
    if by_hand:
        caption, ok = QInputDialog.getText(parent, "Für Bericht festhalten",
                                           f"Bildunterschrift (Bericht {run_name}):", text=view3d.caption_text())
        if not ok:
            return None
    path = ri.new_image_path(run_dir)
    out = view3d.save_image(path)
    if out is None or not Path(out).exists():
        QMessageBox.warning(parent, "CFD Studio", "Die Darstellung konnte nicht als Bild gespeichert werden.")
        return None
    ri.add_image(run_dir, out, caption)
    if by_hand:                  # zusätzlich sichtbar im Ordner „Bilder“ ablegen und zeigen
        shown = outputs.auto_path(outputs.IMAGES, caption or "Berichtsbild", ".png")
        if shown is not None:
            shutil.copyfile(out, shown)
            outputs.open_file(shown)
    return Path(out)


class ReportImagesDialog(QDialog):
    """Festgehaltene Bilder eines Laufs: Reihenfolge, Unterschrift, löschen."""

    def __init__(self, run_dir: Path, parent=None):
        super().__init__(parent)
        self.run_dir = Path(run_dir)
        self.setWindowTitle(f"Bilder für den Bericht – {self.run_dir.name}")
        self.resize(760, 480)
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._preview)
        row.addWidget(self.list, 1)
        self.preview = QLabel()
        self.preview.setMinimumSize(360, 240)
        self.preview.setAlignment(Qt.AlignCenter)
        row.addWidget(self.preview, 1)
        lay.addLayout(row, 1)
        buttons = QHBoxLayout()
        for text, fn in (("↑ nach oben", lambda: self._move(-1)), ("↓ nach unten", lambda: self._move(1)),
                         ("Unterschrift …", self._caption), ("Löschen", self._delete)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            buttons.addWidget(b)
        buttons.addStretch()
        lay.addLayout(buttons)
        lay.addWidget(QLabel("Die Bilder erscheinen in dieser Reihenfolge im PDF-Bericht unter „Eigene Darstellungen“."))
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._fill(0)

    def _fill(self, row: int) -> None:
        self.list.clear()
        for i, it in enumerate(ri.list_images(self.run_dir), 1):
            item = QListWidgetItem(f"{i}. {it.get('caption') or it['file']}")
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(max(0, min(row, self.list.count() - 1)))
        else:
            self.preview.setText("Noch keine Bilder. In der 3D-Ansicht „Für Bericht festhalten“ wählen.")

    def _preview(self, row: int) -> None:
        items = ri.list_images(self.run_dir)
        if 0 <= row < len(items):
            pm = QPixmap(str(self.run_dir / ri.FOLDER / items[row]["file"]))
            self.preview.setPixmap(pm.scaled(self.preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _move(self, step: int) -> None:
        r = self.list.currentRow()
        ri.move_image(self.run_dir, r, step)
        self._fill(r + step)

    def _caption(self) -> None:
        r = self.list.currentRow()
        items = ri.list_images(self.run_dir)
        if 0 <= r < len(items):
            text, ok = QInputDialog.getText(self, "Bildunterschrift", "Unterschrift:", text=items[r].get("caption", ""))
            if ok:
                ri.set_caption(self.run_dir, r, text)
                self._fill(r)

    def _delete(self) -> None:
        r = self.list.currentRow()
        if r >= 0:
            ri.remove_image(self.run_dir, r)
            self._fill(r)


__all__ = ["take_snapshot", "ReportImagesDialog"]
