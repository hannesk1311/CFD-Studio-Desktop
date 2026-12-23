"""„Netzvorschau im Schnitt“: ungefähre Zellgrößen ansehen, bevor vernetzt wird."""

from __future__ import annotations

from pathlib import Path

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.collections import LineCollection, PolyCollection
from matplotlib.figure import Figure
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QSlider, QVBoxLayout

from cfd_studio.meshing.mesh_preview import cut_segments, preview_cells
from cfd_studio.solver.cht_case import background_grid


class MeshPreviewDialog(QDialog):
    def __init__(self, geo, setup, surface_file: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Netzvorschau im Schnitt")
        self.resize(900, 620)
        self.geo, self.setup, self.surface_file = geo, setup, Path(surface_file)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Schnittebene"))
        self.axis = QComboBox()
        for a in "xyz":
            self.axis.addItem(f"quer zu {a.upper()}", "xyz".index(a))
        extent = [geo.bounds[i + 3] - geo.bounds[i] for i in range(3)]
        self.axis.setCurrentIndex(extent.index(min(extent)))
        top.addWidget(self.axis)
        top.addWidget(QLabel("Lage"))
        self.position = QSlider(Qt.Horizontal)
        self.position.setRange(1, 99)
        self.position.setValue(50)
        top.addWidget(self.position, 1)
        lay.addLayout(top)
        self.info = QLabel()
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        self.figure = Figure(layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        lay.addWidget(NavigationToolbar2QT(self.canvas, self))     # Lupe: in die feinen Zellen hineinzoomen
        lay.addWidget(self.canvas, 1)
        self.cells = None
        self.axis.currentIndexChanged.connect(self.draw)
        self.position.sliderReleased.connect(self.draw)
        self.position.valueChanged.connect(lambda *_: None if self.position.isSliderDown() else self.draw())
        self.draw()

    def draw(self, *_a) -> None:
        axis = self.axis.currentData()
        u, v = [a for a in range(3) if a != axis]
        origin, sizes, count, _hi = background_grid(self.geo, self.setup)
        g = self.geo.bounds
        value = g[axis] + self.position.value() / 100.0 * (g[axis + 3] - g[axis])
        self.figure.clear()
        ax = self.figure.add_subplot()
        try:
            segments = cut_segments(self.surface_file, axis, value)
            self.cells = preview_cells((origin[u], origin[v]), (sizes[u], sizes[v]), (count[u], count[v]),
                                       segments, self.setup.surface_level)
        except (ValueError, OSError) as exc:
            self.cells = None
            self.info.setText(str(exc))
            self.canvas.draw_idle()
            return
        x, y, w, h = (self.cells[:, i] * 1000 for i in range(4))
        corners = [[(a, b), (a + c, b), (a + c, b + d), (a, b + d)] for a, b, c, d in zip(x, y, w, h)]
        ax.add_collection(PolyCollection(corners, facecolors="none", edgecolors="#5c6b7a", linewidths=0.4))
        ax.add_collection(LineCollection(segments * 1000, colors="#d9480f", linewidths=1.4))
        ax.autoscale_view()
        ax.set_aspect("equal")
        ax.set_xlabel(f"{'XYZ'[u]} [mm]")
        ax.set_ylabel(f"{'XYZ'[v]} [mm]")
        coarse = float(sizes[u]) * 1000
        fine = coarse / 2 ** self.setup.surface_level
        extra = " Lokale Netze sind nicht dargestellt." if self.setup.local_meshes else ""
        self.info.setText(f"Grundzelle {coarse:.3g} mm, an Flächen {fine:.3g} mm (Stufe {self.setup.surface_level}). "
                          f"Grobe Vorschau: Anschmiegen an die Flächen und Grenzschichtzellen fehlen.{extra}")
        self.canvas.draw_idle()
