"""Eigenschaften eines Ergebnisparameters (Punkt, Fläche, Volumen, XY-Diagramm), Teil von ``FeatureEditor``.

Die Werte stehen direkt auf der Seite, damit die Grafik sichtbar bleibt. Sie gelten für den gezeigten Lauf und rechnen
sich beim Wechsel des Laufs neu."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QButtonGroup, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from cfd_studio.ui.area_list import AreaList
from cfd_studio.ui.geometry_tools import NoteLabel
from cfd_studio.ui.widgets import CompactDoubleSpinBox, info_label

HINTS = {
    "point": "Werte an einer Stelle. Koordinaten eingeben oder in der Grafik doppelklicken.",
    "area": "Mittel nach Fläche gewichtet, dazu Fläche und Wärmestrom. Mehrere Flächen zählen zusammen. "
            "Ein Doppelklick in der Grafik wählt eine Fläche an oder ab.",
    "volume": "Kleinster, mittlerer und größter Wert eines Fluids oder Festkörpers, Mittel nach Volumen gewichtet.",
    "xy": "Größe entlang einer geraden Linie. Ein Doppelklick in der Grafik setzt den gewählten Endpunkt.",
}


def number(x: float | None) -> str:
    return "–" if x is None or x != x else f"{x:.5g}".replace(".", ",")


class PlotWindow(QDialog):
    """XY-Diagramm groß, zum Vergleichen und Speichern."""

    def __init__(self, curve: dict, title: str, parent=None):
        super().__init__(parent)
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure

        from cfd_studio.postprocessing.parameters import plot

        self.setWindowTitle(title)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(900, 560)
        self.figure = Figure(figsize=(9, 5.2), dpi=100)
        lay = QVBoxLayout(self)
        lay.addWidget(FigureCanvasQTAgg(self.figure), 1)
        row = QHBoxLayout()
        row.addStretch()
        save = QPushButton("Bild speichern …")
        save.clicked.connect(lambda: self.save())
        close = QPushButton("Schließen")
        close.clicked.connect(self.close)
        row.addWidget(save)
        row.addWidget(close)
        lay.addLayout(row)
        plot(curve, self.figure, title)

    def save(self, path: Path | None = None) -> Path | None:
        if path is None:
            from cfd_studio.ui import outputs

            auto = outputs.auto_path(outputs.IMAGES, self.windowTitle(), ".png")
            if auto is not None:
                self.figure.savefig(auto, dpi=200)
                outputs.open_file(auto)
                return auto
            name, _ = QFileDialog.getSaveFileName(self, "Bild speichern", f"{self.windowTitle()}.png", "PNG (*.png)")
            if not name:
                return None
            path = Path(name)
        self.figure.savefig(path, dpi=200)
        return path


class ParameterEditor(QWidget):
    changed = Signal()                 # Eigenschaften geändert (Objekt bereits angepasst)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.feature = None
        self.context: Callable = lambda: None      # liefert parameters.Context des gezeigten Laufs
        self.result = None
        self._loading = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        # Punkte
        self.places = QWidget()
        pl = QVBoxLayout(self.places)
        pl.setContentsMargins(0, 0, 0, 0)
        self.end_box = QWidget()                   # XY-Diagramm: welchen Endpunkt der Doppelklick setzt
        row = QHBoxLayout(self.end_box)
        row.setContentsMargins(0, 0, 0, 0)
        self.ends = QButtonGroup(self)
        for i, text in enumerate(("Anfang", "Ende")):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setChecked(i == 0)
            self.ends.addButton(b, i)
            row.addWidget(b)
        self.ends.idToggled.connect(lambda _i, on: self._show_place() if on else None)
        pl.addWidget(self.end_box)
        form = QFormLayout()
        self.xyz = []
        for axis in "XYZ":
            w = CompactDoubleSpinBox()
            w.setRange(-1e6, 1e6)
            w.setDecimals(5)
            w.setSuffix(" mm")
            w.setKeyboardTracking(False)
            w.valueChanged.connect(self._commit_place)
            form.addRow(axis, w)
            self.xyz.append(w)
        pl.addLayout(form)
        lay.addWidget(self.places)
        # Größe, Bereich, Flächen
        form = QFormLayout()
        self.quantity, self.region = QComboBox(), QComboBox()
        form.addRow("Größe", self.quantity)
        form.addRow("Bereich", self.region)
        self.whole = QCheckBox("Summen für das ganze Modell")
        self.whole.setToolTip("Halbmodell: Fläche, Volumen, Volumen- und Wärmestrom verdoppelt")
        form.addRow("Symmetrie", self.whole)
        self.form = form
        self.quantity.currentIndexChanged.connect(self._commit)
        self.region.currentIndexChanged.connect(self._commit)
        self.whole.toggled.connect(self._commit)
        lay.addLayout(form)
        self.areas = AreaList()
        self.areas.edited.connect(self._commit)
        lay.addWidget(self.areas)
        self.hint = info_label()
        lay.addWidget(self.hint)
        # Ergebnis
        self.table = QTableWidget(0, 0)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.setWordWrap(False)
        lay.addWidget(self.table)
        self.note = NoteLabel()
        lay.addWidget(self.note)
        self.plot_host = QVBoxLayout()
        self.canvas = self.figure = None           # matplotlib erst laden, wenn ein XY-Diagramm offen ist
        lay.addLayout(self.plot_host)
        row = QHBoxLayout()
        self.big = QPushButton("Vergrößern …")
        self.big.clicked.connect(lambda: self.open_plot())
        self.csv = QPushButton("Als CSV speichern …")
        self.csv.clicked.connect(lambda: self.export())
        row.addWidget(self.big)
        row.addWidget(self.csv)
        lay.addLayout(row)

    # ----------------------------------------------------------------- Objekt
    def set_feature(self, feature) -> None:
        """Eigenschaften anzeigen und Werte rechnen. Neue Punkte und Linien bekommen einen Vorschlag."""
        from cfd_studio.postprocessing import parameters as par

        self.feature, self._loading = feature, True
        ctx, kind, p = self.context(), feature.kind, feature.params
        ready = ctx is not None and bool(ctx.regions)
        proposed = False
        if ready and kind == "point" and not p["point"]:
            p["point"], proposed = par.default_point(ctx), True
        if ready and kind == "xy" and not p["start"]:
            (p["start"], p["end"]), proposed = par.default_line(ctx), True
        self.places.setVisible(kind in ("point", "xy"))
        self.end_box.setVisible(kind == "xy")
        self.form.setRowVisible(self.quantity, kind == "xy")
        self.form.setRowVisible(self.region, kind == "volume")
        half = ready and ctx.factor != 1.0 and kind in ("area", "volume")
        self.form.setRowVisible(self.whole, half)
        self.whole.setChecked(bool(p.get("whole", True)))
        self.areas.setVisible(kind == "area")
        self.hint.setText(HINTS[kind])
        if kind == "xy":
            keys = [k for k in par.INSIDE
                    if not ready or any(k in r.data.internal.point_data for r in ctx.regions)]
            self._fill(self.quantity, [(par.label(k), k) for k in keys], p["quantity"])
        elif kind == "volume":
            names = [r.name for r in ctx.regions] if ready else [p["region"]] if p["region"] else []
            self._fill(self.region, [("Alle Bereiche", "")] + [(n, n) for n in names], p["region"])
        elif kind == "area":
            self.areas.fill(ctx, p["areas"])
        self._show_place()
        self._loading = False
        self.refresh(ctx)
        if proposed:
            self.changed.emit()

    @staticmethod
    def _fill(combo: QComboBox, entries: list[tuple[str, str]], current: str) -> None:
        combo.clear()
        for text, key in entries:
            combo.addItem(text, key)
        if combo.findData(current) < 0 and current:       # gibt es im gezeigten Lauf nicht: Wahl trotzdem behalten
            combo.addItem(f"{current} (nicht in diesem Lauf)", current)
        combo.setCurrentIndex(max(0, combo.findData(current)))

    def _place_key(self) -> str:
        return "point" if self.feature.kind == "point" else ("start", "end")[self.ends.checkedId()]

    def _show_place(self) -> None:
        if self.feature is None or self.feature.kind not in ("point", "xy"):
            return
        xyz = self.feature.params.get(self._place_key())
        for w, v in zip(self.xyz, xyz or (0.0, 0.0, 0.0)):
            w.blockSignals(True)
            w.setValue(1000.0 * v)
            w.blockSignals(False)

    def _commit_place(self) -> None:
        if self._loading or self.feature is None:
            return
        self.feature.params[self._place_key()] = [w.value() / 1000.0 for w in self.xyz]
        self.refresh()
        self.changed.emit()

    def take_point(self, point) -> bool:
        """Doppelklick in der Grafik: Stelle übernehmen; bei der Linie danach den anderen Endpunkt anbieten,
        beim Oberflächenparameter die Fläche an- oder abwählen."""
        if self.feature is not None and self.feature.kind == "area":
            ctx = self.context()
            area = ctx.area_at(point) if ctx is not None else None
            return area is not None and self.areas.toggle(area.key)
        if self.feature is None or self.feature.kind not in ("point", "xy"):
            return False
        self.feature.params[self._place_key()] = [float(x) for x in point]
        if self.feature.kind == "xy":
            self.ends.button(1 - self.ends.checkedId()).setChecked(True)
        self._show_place()
        self.refresh()
        self.changed.emit()
        return True

    def _commit(self, *_a) -> None:
        if self._loading or self.feature is None:
            return
        p, kind = self.feature.params, self.feature.kind
        if kind == "xy":
            p["quantity"] = self.quantity.currentData() or p["quantity"]
        elif kind == "volume":
            p["region"] = self.region.currentData() or ""
        elif kind == "area":
            p["areas"] = self.areas.keys()
        if kind in ("area", "volume") and self.form.isRowVisible(self.whole):
            p["whole"] = self.whole.isChecked()
        self.refresh()
        self.changed.emit()

    # --------------------------------------------------------------- Ergebnis
    def refresh(self, ctx=None) -> None:
        """Werte für den gezeigten Lauf neu rechnen."""
        from cfd_studio.postprocessing import parameters as par

        if self.feature is None:
            return
        ctx = ctx if ctx is not None else self.context()
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.result = par.compute(self.feature, ctx if ctx is not None else par.Context([]))
        except Exception as exc:  # noqa: BLE001 – eine misslungene Auswertung darf das Fenster nicht beenden
            self.result = par.Result(note=f"Auswertung nicht möglich: {exc}")
        finally:
            QGuiApplication.restoreOverrideCursor()
        r, t = self.result, self.table
        t.setColumnCount(len(r.columns))
        t.setHorizontalHeaderLabels(r.columns)
        t.setRowCount(len(r.rows))
        for i, row in enumerate(r.rows):
            for c, x in enumerate(row):
                it = QTableWidgetItem(x if c == 0 else number(x))
                it.setToolTip(row[0])
                if c:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                t.setItem(i, c, it)
        head = t.horizontalHeader()
        for c in range(len(r.columns)):
            head.setSectionResizeMode(c, QHeaderView.ResizeToContents if c else QHeaderView.Stretch)
        t.setFixedHeight(head.sizeHint().height() + 24 * len(r.rows) + 4)
        t.setVisible(bool(r.rows))
        self.note.setText(r.note)
        self.csv.setEnabled(bool(r.rows))
        self.big.setVisible(self.feature.kind == "xy")
        self.big.setEnabled(r.curve is not None)
        if r.curve is not None:
            if self.canvas is None:
                from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
                from matplotlib.figure import Figure

                self.figure = Figure(figsize=(3.5, 2.4), dpi=90)
                self.canvas = FigureCanvasQTAgg(self.figure)
                self.canvas.setFixedHeight(230)
                self.plot_host.addWidget(self.canvas)
            par.plot(r.curve, self.figure)
            self.canvas.draw_idle()
        if self.canvas is not None:
            self.canvas.setVisible(r.curve is not None)

    def open_plot(self) -> PlotWindow | None:
        if self.result is None or self.result.curve is None:
            return None
        w = PlotWindow(self.result.curve, self.feature.name, self.window())
        w.show()
        return w

    def export(self, path: Path | None = None) -> Path | None:
        from cfd_studio.postprocessing.parameters import export

        if self.result is None or not self.result.rows:
            return None
        if path is None:
            name, _ = QFileDialog.getSaveFileName(self, "Als CSV speichern", f"{self.feature.name}.csv", "CSV (*.csv)")
            if not name:
                return None
            path = Path(name)
        return export(path, self.feature, self.result)


__all__ = ["ParameterEditor", "PlotWindow"]
