"""Wärmeflussdiagramm wie in Flow: Bereiche als Kästen, Wärmeströme als Pfeile; die Bereiche sind wählbar."""

from __future__ import annotations

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QListWidget, QListWidgetItem, QVBoxLayout

from cfd_studio.postprocessing.heat_links import columns, heat_links


class HeatFlowDialog(QDialog):
    def __init__(self, summary: dict, run: str, symmetry: bool = False, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Wärmeflussdiagramm – {run}")
        self.resize(940, 540)
        self.links = heat_links(summary)
        lay = QHBoxLayout(self)
        side = QVBoxLayout()
        lay.addLayout(side)
        self.all = QCheckBox("Alle Bereiche verwenden")
        self.all.setChecked(True)
        side.addWidget(self.all)
        self.list = QListWidget()
        self.list.setMaximumWidth(220)
        for name in sorted({n for a, b, _ in self.links for n in (a, b)}):
            item = QListWidgetItem(name, self.list)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
        self.list.setEnabled(False)
        side.addWidget(self.list, 1)
        self.figure = Figure(layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        lay.addWidget(self.canvas, 1)
        self.note = "Halbmodell: Werte der gerechneten Hälfte" if symmetry else ""
        self.all.toggled.connect(lambda on: (self.list.setEnabled(not on), self.draw()))
        self.list.itemChanged.connect(lambda *_: self.draw())
        self.draw()

    def shown_links(self) -> list[tuple[str, str, float]]:
        """Alle Ströme, bei eigener Auswahl nur die, die einen gewählten Bereich berühren."""
        if self.all.isChecked():
            return self.links
        items = (self.list.item(i) for i in range(self.list.count()))
        chosen = {it.text() for it in items if it.checkState() == Qt.Checked}
        return [x for x in self.links if x[0] in chosen or x[1] in chosen]

    def draw(self) -> None:
        self.figure.clear()
        ax = self.figure.add_subplot()
        ax.set_axis_off()
        links = self.shown_links()
        if not links:
            ax.text(0.5, 0.5, "Keine Wärmeströme zwischen Bereichen in diesem Lauf", ha="center", va="center")
            self.canvas.draw_idle()
            return
        col = columns(links)
        place = {}
        for c in (0, 1, 2):
            group = [n for n in col if col[n] == c]
            for k, n in enumerate(group):
                place[n] = (float(c), 1.6 * ((len(group) - 1) / 2 - k))
        boxes = {n: ax.text(x, y, n, ha="center", va="center", fontsize=9, zorder=3,
                            bbox={"boxstyle": "round", "fc": "#e8eef7", "ec": "#4a6fa5", "pad": 0.6})
                 for n, (x, y) in place.items()}
        largest = max(q for _, _, q in links)
        for a, b, q in links:
            (xa, ya), (xb, yb) = place[a], place[b]
            ax.annotate("", (xb, yb), (xa, ya), zorder=2, arrowprops={     # Pfeil endet am Rand der Kästen
                "arrowstyle": "-|>", "lw": 1.0 + 4.0 * q / largest, "color": "#d9480f", "shrinkA": 2, "shrinkB": 2,
                "mutation_scale": 16, "patchA": boxes[a].get_bbox_patch(), "patchB": boxes[b].get_bbox_patch()})
            # Wert neben den Pfeil, immer nach außen: senkrechte Pfeile links, obere darüber, untere darunter
            if xa == xb:
                offset, ha, va = (-8, 0), "right", "center"
            else:
                above, rising = ya + yb >= 0, yb > ya
                offset = (-5 if above == rising else 5, 6 if above else -6)
                ha, va = "right" if above == rising else "left", "bottom" if above else "top"
            ax.annotate(f"{q:.4g} W", (xa + 0.5 * (xb - xa), ya + 0.5 * (yb - ya)), fontsize=8, zorder=4,
                        xytext=offset, textcoords="offset points", ha=ha, va=va)
        ys = [p[1] for p in place.values()]
        ax.set_xlim(-0.35, 2.35)
        ax.set_ylim(min(ys) - 0.6, max(ys) + 0.6)
        if self.note:
            ax.set_title(self.note, fontsize=9)
        self.canvas.draw_idle()
