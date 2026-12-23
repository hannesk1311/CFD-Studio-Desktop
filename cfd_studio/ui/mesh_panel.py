"""Netzeinstellungen (snappyHexMesh) nach dem Vorbild von SolidWorks Flow Simulation.

* Globales Netz: Netzstufe 1 … 7 oder benutzerdefiniert
* Engstellen: Mindestzahl Zellen über enge Kanäle
* Lokale Netze: Verfeinerung an Flächen oder in Bereichen
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
    QMenu, QPushButton, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from cfd_studio.meshing.mesh_settings import (
    GLOBAL_LEVELS, KIND_LABELS, LEVEL_HINTS, LocalRefinement, SnappySettings,
)
from cfd_studio.ui.tree_help import page_heading
from cfd_studio.ui.widgets import double_spin, heading, info_label, int_spin


class MeshPanel(QWidget):
    changed = Signal()
    generate_requested = Signal()
    refinement_selected = Signal(object)     # Index oder None
    edit_refinement_requested = Signal(str, object)   # Art, Index (None = neu)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._refinements: list[LocalRefinement] = []
        self._loading = False
        layout = QVBoxLayout(self)
        layout.addWidget(page_heading("Netz – snappyHexMesh (hexaederdominant)", "mesh"))

        # ---------------------------------------------------- globales Netz
        glob = QGroupBox("Globales Netz")
        form = QFormLayout(glob)
        self.level = QComboBox()
        for lv in GLOBAL_LEVELS:
            self.level.addItem(f"Stufe {lv} – {LEVEL_HINTS[lv]}", lv)
        self.level.addItem("Benutzerdefiniert", None)
        self.cells_per_d = double_spin(4.0, 60.0, 8.0, 1, "Zellen je D", 1.0)
        self.surface_level = int_spin(0, 4, 1)
        self.n_layers = int_spin(0, 10, 3)
        self.expansion = double_spin(1.0, 2.0, 1.2, 2, "", 0.05)
        self.final_layer = double_spin(0.1, 1.0, 0.4, 2, "", 0.05)
        form.addRow("Netzstufe", self.level)
        form.addRow("Grundzellgröße", self.cells_per_d)
        form.addRow("Wandverfeinerung (Stufen)", self.surface_level)
        form.addRow("Grenzschichtlagen", self.n_layers)
        form.addRow("Wachstumsfaktor", self.expansion)
        form.addRow("Dicke äußerste Lage (relativ)", self.final_layer)
        layout.addWidget(glob)

        # ------------------------------------------------------- Engstellen
        gap = QGroupBox("Engstellen (enge Kanäle, Spalte)")
        gform = QFormLayout(gap)
        self.gap_on = QCheckBox("Engstellen automatisch auflösen")
        self.gap_cells = int_spin(2, 20, 4, "Zellen")
        self.gap_max = int_spin(1, 6, 3)
        gform.addRow(self.gap_on)
        gform.addRow("Zellen über Spaltweite", self.gap_cells)
        gform.addRow("Höchste Stufe", self.gap_max)
        layout.addWidget(gap)

        # ---------------------------------------------------- lokale Netze
        local = QGroupBox("Lokale Netze")
        lv = QVBoxLayout(local)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Name", "Art", "Stufe", "Bereich"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        hdr = self.table.horizontalHeader()
        for i in range(3):
            hdr.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        hdr.setStretchLastSection(True)
        self.table.setMinimumHeight(110)
        self.table.setWordWrap(True)
        self.table.setColumnHidden(3, False)
        lv.addWidget(self.table)
        buttons = QHBoxLayout()
        self.add_btn = QToolButton()
        self.add_btn.setText("Hinzufügen ▾")
        self.add_btn.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.add_btn)
        for kind, label in KIND_LABELS.items():
            menu.addAction(f"{label} …", lambda k=kind: self.edit_refinement_requested.emit(k, None))
        self.add_btn.setMenu(menu)
        self.edit_btn = QPushButton("Bearbeiten …")
        self.remove_btn = QPushButton("Entfernen")
        for b in (self.add_btn, self.edit_btn, self.remove_btn):
            buttons.addWidget(b)
        buttons.addStretch()
        lv.addLayout(buttons)
        layout.addWidget(local)

        self.estimate = info_label()
        layout.addWidget(self.estimate)
        self.generate_btn = QPushButton("Netz erzeugen")
        self.generate_btn.setMinimumHeight(32)
        layout.addWidget(self.generate_btn)
        self.status = info_label()
        layout.addWidget(self.status)
        layout.addWidget(info_label(
            "Ablauf: kartesisches Hexaedernetz um die Geometrie → Verfeinerung an Wand, Kanten, "
            "Engstellen und in lokalen Netzen → Zellen außerhalb des Fluidvolumens entfernen → an "
            "die Oberfläche anpassen → Grenzschichtlagen an der Wand → Qualitätsprüfung."))
        layout.addStretch()

        self.level.currentIndexChanged.connect(self._on_level)
        for w in (self.cells_per_d, self.surface_level, self.n_layers):
            w.valueChanged.connect(self._on_manual)
        for w in (self.expansion, self.final_layer, self.gap_cells, self.gap_max):
            w.valueChanged.connect(self._emit)
        self.gap_on.toggled.connect(self._on_gap_toggled)
        self.generate_btn.clicked.connect(self.generate_requested)
        self.table.itemSelectionChanged.connect(self._on_select)
        self.table.doubleClicked.connect(lambda _: self._edit_selected())
        self.edit_btn.clicked.connect(self._edit_selected)
        self.remove_btn.clicked.connect(self._remove_selected)
        self._on_gap_toggled(False)
        self._update_buttons()

    # ----------------------------------------------------------- Ereignisse
    def _emit(self) -> None:
        if not self._loading:
            self.changed.emit()

    def _on_level(self) -> None:
        lv = self.level.currentData()
        if lv is not None and not self._loading:
            self._loading = True
            values = GLOBAL_LEVELS[lv]
            self.cells_per_d.setValue(values["cells_per_diameter"])
            self.surface_level.setValue(values["surface_level"])
            self.n_layers.setValue(values["n_layers"])
            self._loading = False
        self._emit()

    def _on_manual(self) -> None:
        if self._loading:
            return
        self._sync_level()
        self._emit()

    def _sync_level(self) -> None:
        """Passt die Werte zu einer Netzstufe, wird diese angezeigt."""
        current = {"cells_per_diameter": self.cells_per_d.value(),
                   "surface_level": self.surface_level.value(), "n_layers": self.n_layers.value()}
        match = next((lv for lv, v in GLOBAL_LEVELS.items()
                      if all(v[k] == current[k] for k in current)), None)
        self.level.blockSignals(True)
        self.level.setCurrentIndex(self.level.findData(match) if match else self.level.count() - 1)
        self.level.blockSignals(False)

    def _on_gap_toggled(self, on: bool) -> None:
        self.gap_cells.setEnabled(on)
        self.gap_max.setEnabled(on)
        self._emit()

    def _selected_index(self) -> int | None:
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() if rows else None

    def _on_select(self) -> None:
        self._update_buttons()
        self.refinement_selected.emit(self._selected_index())

    def _update_buttons(self) -> None:
        has = self._selected_index() is not None
        self.edit_btn.setEnabled(has)
        self.remove_btn.setEnabled(has)

    def _edit_selected(self) -> None:
        i = self._selected_index()
        if i is not None:
            self.edit_refinement_requested.emit(self._refinements[i].kind, i)

    def _remove_selected(self) -> None:
        self.remove_refinement(self._selected_index())

    def remove_refinement(self, i: int | None) -> None:
        if i is not None and 0 <= i < len(self._refinements):
            del self._refinements[i]
            self._fill_table()
            self._emit()
            self.refinement_selected.emit(None)

    # ------------------------------------------------------------ Zugriff
    @property
    def refinements(self) -> tuple[LocalRefinement, ...]:
        return tuple(self._refinements)

    def put_refinement(self, r: LocalRefinement, index: int | None) -> None:
        if index is None:
            self._refinements.append(r)
            index = len(self._refinements) - 1
        else:
            self._refinements[index] = r
        self._fill_table()
        self.table.selectRow(index)
        self._emit()

    def _fill_table(self) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._refinements))
        for row, r in enumerate(self._refinements):
            for col, text in enumerate((r.label, KIND_LABELS[r.kind], str(r.level), r.describe())):
                self.table.setItem(row, col, QTableWidgetItem(text))
        self.table.blockSignals(False)
        self._update_buttons()

    def set_settings(self, s: SnappySettings) -> None:
        self._loading = True
        for w, v in ((self.cells_per_d, s.cells_per_diameter), (self.surface_level, s.surface_level),
                     (self.n_layers, s.n_layers), (self.expansion, s.expansion_ratio),
                     (self.final_layer, s.final_layer_thickness), (self.gap_max, s.gap_max_level)):
            w.setValue(v)
        self.gap_on.setChecked(s.gap_cells > 0)
        if s.gap_cells > 0:
            self.gap_cells.setValue(s.gap_cells)
        self._on_gap_toggled(s.gap_cells > 0)
        self._refinements = list(s.refinements)
        self._fill_table()
        self._sync_level()
        self._loading = False

    def settings(self) -> SnappySettings:
        level = self.level.currentData()
        s = SnappySettings(
            cells_per_diameter=self.cells_per_d.value(),
            surface_level=self.surface_level.value(),
            feature_level=self.surface_level.value(),
            n_layers=self.n_layers.value(),
            expansion_ratio=self.expansion.value(),
            final_layer_thickness=self.final_layer.value(),
            global_level=level,
            gap_cells=self.gap_cells.value() if self.gap_on.isChecked() else 0,
            gap_max_level=self.gap_max.value(),
            refinements=tuple(self._refinements),
        )
        return s

    def show_estimate(self, text: str) -> None:
        self.estimate.setText(text)

    def show_status(self, text: str) -> None:
        self.status.setText(text)
