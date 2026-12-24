"""Fenster „Bauteile ausschließen oder zurückholen“: Bauteile (z. B. Schrauben) aus der Berechnung nehmen und zurückholen."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout,
)

from cfd_studio.geometry.cht_geometry import part_groups, suggest_exclusions


class ExcludePartsDialog(QDialog):
    """Bauteile nach Namen gruppiert (gleichnamige Teile zusammen). Angehakte Teile werden beim nächsten
    Zerlegen weggelassen: sie werden nicht vernetzt und nicht gerechnet. ``excluded``: Namen der schon
    ausgeschlossenen Teile (mit Wiederholungen); sie stehen angehakt oben, ohne Haken kommen sie zurück."""

    def __init__(self, geo, selected: list[str] | None = None, parent=None,
                 excluded: list[str] | None = None):
        super().__init__(parent)
        self.setWindowTitle("Bauteile ausschließen oder zurückholen")
        self.resize(640, 560)
        out = list(excluded or [])
        self.excluded = set(out)
        groups = part_groups(geo)
        self.suggested = set(suggest_exclusions(groups))
        known = {g["name"]: g for g in groups}             # schon entfernte Teile: Volumen nicht mehr bekannt
        self.groups = [known.get(n) or {"name": n, "count": out.count(n), "volume": None}
                       for n in sorted(self.excluded, key=str.lower)]
        self.groups += [g for g in groups if g["name"] not in self.excluded]
        lay = QVBoxLayout(self)
        intro = QLabel(
            "Angehakte Bauteile werden nicht mitgerechnet (z. B. Schrauben, Muttern, Dichtungen). Sie sind danach "
            "aus dem Modell entfernt; ihre Bohrungen bleiben leer. Haken weg holt ein ausgeschlossenes Teil zurück. "
            "Gleichnamige Teile gehören zusammen. "
            "Nach „OK“ muss die Baugruppe neu zerlegt werden.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.table = QTableWidget(len(self.groups), 4)
        self.table.setHorizontalHeaderLabels(["Bauteil", "Anzahl", "Volumen je Teil", "Hinweis"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        sel = set(selected or []) | self.excluded
        for r, g in enumerate(self.groups):
            it = QTableWidgetItem(g["name"])
            it.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            it.setCheckState(Qt.Checked if g["name"] in sel else Qt.Unchecked)
            self.table.setItem(r, 0, it)
            self.table.setItem(r, 1, QTableWidgetItem(str(g["count"])))
            self.table.setItem(r, 2, QTableWidgetItem(
                f"{g['volume'] * 1e6:.2f} cm³" if g["volume"] is not None else "–"))
            self.table.setItem(r, 3, QTableWidgetItem(
                "ausgeschlossen" if g["name"] in self.excluded else
                "Schraube/Kleinteil" if g["name"] in self.suggested else ""))
            for c in (1, 2, 3):
                self.table.item(r, c).setFlags(Qt.ItemIsEnabled)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        sug = QPushButton("Schrauben und Kleinteile vorschlagen")
        sug.setToolTip("Hakt Teile an, deren Name nach Schraube/Mutter/Scheibe klingt, und kleine Teile "
                       "(höchstens 2 cm³), die mindestens 4-mal vorkommen.")
        sug.clicked.connect(self._suggest)
        none = QPushButton("Alle abwählen")
        none.clicked.connect(lambda: self._set_all(False))
        row.addWidget(sug)
        row.addWidget(none)
        row.addStretch()
        lay.addLayout(row)
        self.count_label = QLabel("")
        lay.addWidget(self.count_label)
        self.table.itemChanged.connect(self._update_count)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._update_count()

    def _set_all(self, on: bool) -> None:
        for r in range(self.table.rowCount()):
            self.table.item(r, 0).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def _suggest(self) -> None:
        for r, g in enumerate(self.groups):
            if g["name"] in self.suggested:
                self.table.item(r, 0).setCheckState(Qt.Checked)

    def names(self) -> list[str]:
        return [g["name"] for r, g in enumerate(self.groups) if self.table.item(r, 0).checkState() == Qt.Checked]

    def _update_count(self, *_args) -> None:
        n = sum(g["count"] for r, g in enumerate(self.groups) if self.table.item(r, 0).checkState() == Qt.Checked)
        back = sum(g["count"] for r, g in enumerate(self.groups)
                   if g["name"] in self.excluded and self.table.item(r, 0).checkState() != Qt.Checked)
        self.count_label.setText(f"{n} Bauteile werden ausgeschlossen."
                                 + (f" {back} werden zurückgeholt." if back else ""))


__all__ = ["ExcludePartsDialog"]
