"""„Baumstruktur anpassen“ (Customize Tree wie in SolidWorks Flow): welche leeren Ordner der Analysebaum zeigt.

Ordner mit Einträgen stehen immer im Baum. Die Auswahl gilt für alle Projekte (``AppSettings.tree_folders``)."""

from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QGroupBox, QVBoxLayout

from cfd_studio.ui.widgets import info_label

# Schlüssel, Bezeichnung, leer sichtbar, Teil des Baums, Betriebsarten (a = Baugruppe, e = Einzelfluid)
FOLDERS = (("sims", "Simulationen", False, "Dateneingabe", "a"),
           ("geometry", "Geometrie (Baugruppe, Deckel)", False, "Dateneingabe", "a"),
           ("walls", "Wand-Grundeinstellung (adiabat)", False, "Dateneingabe", "a"),
           ("solver", "Rechensteuerung", False, "Dateneingabe", "a"),
           ("heat", "Wärmequellen", False, "Dateneingabe", "a"),
           ("contacts", "Kontaktwiderstände", False, "Dateneingabe", "a"),
           ("porous", "Poröse Medien", False, "Dateneingabe", "a"),
           ("fans", "Innenlüfter", False, "Dateneingabe", "a"),
           ("fixedT", "Feste Temperaturen", False, "Dateneingabe", "a"),
           ("surface", "Oberflächendarstellungen", True, "Ergebnisse", "e"),
           ("iso", "ISO-Flächen", True, "Ergebnisse", "ae"),
           ("trajectories", "Stromlinien", True, "Ergebnisse", "e"),
           ("xy", "XY-Darstellungen", True, "Ergebnisse", "ae"),
           ("point", "Punktparameter", True, "Ergebnisse", "ae"),
           ("area", "Oberflächenparameter", True, "Ergebnisse", "ae"),
           ("volume", "Volumenparameter", True, "Ergebnisse", "ae"))


def shown(settings, key: str) -> bool:
    """Soll der Ordner auch leer im Baum stehen?"""
    default = next(f[2] for f in FOLDERS if f[0] == key)
    return bool((getattr(settings, "tree_folders", None) or {}).get(key, default))


class TreeFoldersDialog(QDialog):
    def __init__(self, settings, assembly: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Baumstruktur anpassen")
        self.setMinimumWidth(380)
        lay = QVBoxLayout(self)
        lay.addWidget(info_label("Angekreuzte Ordner stehen auch leer im Analysebaum. Ordner mit Einträgen sind immer "
                                 "zu sehen."))
        self.boxes: dict[str, QCheckBox] = {}
        for part in ("Dateneingabe", "Ergebnisse"):
            rows = [f for f in FOLDERS if f[3] == part and ("a" if assembly else "e") in f[4]]
            if not rows:
                continue
            group = QGroupBox(part)
            gl = QVBoxLayout(group)
            for key, label, *_rest in rows:
                b = self.boxes[key] = QCheckBox(label)
                b.setChecked(shown(settings, key))
                gl.addWidget(b)
            lay.addWidget(group)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def values(self) -> dict[str, bool]:
        return {k: b.isChecked() for k, b in self.boxes.items()}


__all__ = ["FOLDERS", "TreeFoldersDialog", "shown"]
