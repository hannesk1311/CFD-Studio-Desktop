"""Dialog „Werkstoff- und Fluiddatenbank“ (Extras-Menü).

Eingebaute Stoffe werden grau und schreibgeschützt angezeigt; „Kopieren“ legt
daraus einen eigenen, bearbeitbaren Stoff an. Gespeichert wird beim Schließen
mit „Speichern“ in ``werkstoffe.json`` im Benutzerprofil.
"""

from __future__ import annotations

import math

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton,
    QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from cfd_studio.core import material_db as mdb

# Spalten: (Überschrift, Attribut, Faktor Anzeige = Wert·Faktor)
SOLID_COLS = (("Name", "name", None), ("λ [W/(m·K)]", "conductivity", 1.0), ("ρ [kg/m³]", "density", 1.0),
              ("c_p [J/(kg·K)]", "cp", 1.0), ("T max [°C]", "t_max", 1.0),
              ("Temperaturtabelle", "table", "table"), ("Bemerkung", "note", None))
FLUID_COLS = (("Name", "name", None), ("Art", "kind", None), ("ρ [kg/m³]", "density", 1.0),
              ("μ [mPa·s]", "viscosity", 1000.0), ("c_p [J/(kg·K)]", "cp", 1.0),
              ("λ [W/(m·K)]", "conductivity", 1.0), ("M [g/mol]", "molar_mass", 1.0),
              ("Temperaturtabelle", "table", "table"), ("Bemerkung", "note", None))
KIND_LABELS = {"liquid": "Flüssigkeit", "gas": "Gas"}
GREY = QColor("#7a828a")
GROUPS = (("gas", "Gase"), ("liquid", "Flüssigkeiten"), ("solid", "Festkörper"))
CURVES = {"fluid": (("ρ [kg/m³]", 1, 1.0), ("c_p [J/(kg·K)]", 2, 1.0), ("λ [W/(m·K)]", 3, 1.0),
                    ("μ [mPa·s]", 4, 1000.0)),
          "solid": (("λ [W/(m·K)]", 1, 1.0), ("c_p [J/(kg·K)]", 2, 1.0))}


def _water_and_air():
    """Wasser und Luft rechnet das Programm aus Formeln; hier als Tabelle zum Ansehen und Kopieren."""
    from cfd_studio.physics.materials import air, water

    for key, name, kind, fn, temps, molar in (
            ("water", "Wasser", "liquid", water, range(0, 101, 5), 18.015),
            ("air", "Luft", "gas", air, range(-50, 401, 25), 28.96)):
        rows = [[float(t), f.density, f.cp, f.conductivity, f.dynamic_viscosity] for t in temps for f in (fn(t),)]
        ref = fn(20.0)
        yield key, mdb.FluidMaterial(name, kind, ref.density, ref.dynamic_viscosity, ref.cp, ref.conductivity, molar,
                                     f"Tabelle {temps[0]} … {temps[-1]} °C", table=rows,
                                     source="Kell, Sutherland, VDI-Wärmeatlas (gerundet)")


def _number(text: str) -> float:
    """Zahl aus einem Feld (Komma oder Punkt); „nan“, „inf“ und Text werden abgelehnt."""
    try:
        v = float(text.replace(",", "."))
    except ValueError:
        v = math.nan
    if not math.isfinite(v):
        raise ValueError(f"„{text}“ ist keine Zahl.")
    return v


class MaterialDbDialog(QDialog):
    def __init__(self, parent=None, db: mdb.MaterialDatabase | None = None, path=None):
        super().__init__(parent)
        self.setWindowTitle("Werkstoff- und Fluiddatenbank")
        self.resize(980, 560)
        self.path = path
        self.db = db if db is not None else mdb.load_db(path)
        self.resize(1180, 680)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Eigene Stoffe stehen danach in allen Auswahllisten (Festkörper, Fluide). Eingebaute "
                             "Stoffe (grau) lassen sich kopieren und dann ändern. Gase: Dichte aus dem idealen Gas "
                             "mit der Molmasse M."))
        self.tabs = QTabWidget()
        self.solid_table = self._table(SOLID_COLS)
        self.fluid_table = self._table(FLUID_COLS)
        self.tabs.addTab(self._page(self.solid_table, "solid"), "Festkörper")
        self.tabs.addTab(self._page(self.fluid_table, "fluid"), "Fluide")
        self.tabs.tabBar().hide()                        # gewählt wird im Baum, wie in Flow
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        curves = QWidget()
        cl = QVBoxLayout(curves)
        cl.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        head.addWidget(QLabel("<b>Tabellen und Kurven</b>"))
        self.curve_combo = QComboBox()
        head.addWidget(self.curve_combo)
        head.addStretch()
        cl.addLayout(head)
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure

        self.figure = Figure(layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setMinimumHeight(220)
        cl.addWidget(self.canvas, 1)
        right = QSplitter(Qt.Vertical)
        right.addWidget(self.tabs)
        right.addWidget(curves)
        right.setSizes([300, 320])
        split = QSplitter()
        split.addWidget(self.tree)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([280, 900])
        lay.addWidget(split, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText("Speichern")
        bb.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._fill()
        self.tree.currentItemChanged.connect(lambda item, _old: self._tree_selected(item))
        self.curve_combo.currentIndexChanged.connect(lambda _i: self._plot())
        self.solid_table.currentCellChanged.connect(lambda *_a: self._show_curves("solid"))
        self.fluid_table.currentCellChanged.connect(lambda *_a: self._show_curves("fluid"))
        self.tree.setCurrentItem(self.tree.topLevelItem(0))

    # ------------------------------------------------------------------ Baum und Kurven (wie in Flow)
    def _fill_tree(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        for group, title in GROUPS:
            top = QTreeWidgetItem(self.tree, [title])
            top.setData(0, Qt.UserRole, (group, None, None))
            kind = "solid" if group == "solid" else "fluid"
            rows = [r for r in self._rows(kind) if group == "solid" or r[1].kind == group]
            for builtin, label in ((True, "Vordefiniert"), (False, "Benutzerdefiniert")):
                folder = QTreeWidgetItem(top, [label])
                folder.setData(0, Qt.UserRole, (group, builtin, None))
                for key, m, b in rows:
                    if b == builtin:
                        QTreeWidgetItem(folder, [m.name]).setData(0, Qt.UserRole, (group, builtin, key))
                folder.setExpanded(True)
            top.setExpanded(True)
        self.tree.blockSignals(False)

    def _tree_selected(self, item) -> None:
        if item is None:
            return
        group, builtin, key = item.data(0, Qt.UserRole)
        kind = "solid" if group == "solid" else "fluid"
        table = self.solid_table if kind == "solid" else self.fluid_table
        self.tabs.setCurrentIndex(0 if kind == "solid" else 1)
        first = None
        for r, (k, m, b) in enumerate(self._rows(kind)):
            shown = (group == "solid" or m.kind == group) and builtin in (None, b)
            table.setRowHidden(r, not shown)
            if shown and (k == key or (first is None and key is None)):
                first = r
        if first is not None:
            table.setCurrentCell(first, 0)
        else:
            table.setCurrentCell(-1, -1)
        self._show_curves(kind)

    def _show_curves(self, kind: str) -> None:
        if (0 if kind == "solid" else 1) != self.tabs.currentIndex():
            return
        key = self._selected_key(kind)
        self._curve_of = (kind, {k: m for k, m, _b in self._rows(kind)}.get(key))
        names = [c[0] for c in CURVES[kind]]
        if [self.curve_combo.itemText(i) for i in range(self.curve_combo.count())] != names:
            self.curve_combo.blockSignals(True)
            self.curve_combo.clear()
            self.curve_combo.addItems(names)
            self.curve_combo.blockSignals(False)
        self._plot()

    def _plot(self) -> None:
        kind, m = getattr(self, "_curve_of", ("fluid", None))
        self.figure.clear()
        ax = self.figure.add_subplot()
        label, column, factor = CURVES[kind][max(0, self.curve_combo.currentIndex())]
        if m is not None and m.table:
            ax.plot([r[0] for r in m.table], [r[column] * factor for r in m.table], color="#1464a5", marker=".")
            ax.set_title(m.name, fontsize=10)
        else:
            ax.text(0.5, 0.5, "Keine Temperaturtabelle – unter „Temperaturtabelle …“ anlegen",
                    ha="center", va="center", transform=ax.transAxes)
        ax.set_xlabel("Temperatur [°C]")
        ax.set_ylabel(label)
        ax.grid(True, alpha=0.3)
        self.canvas.draw_idle()

    @staticmethod
    def _table(cols) -> QTableWidget:
        t = QTableWidget(0, len(cols))
        t.setHorizontalHeaderLabels([c[0] for c in cols])
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        t.horizontalHeader().setStretchLastSection(True)
        t.verticalHeader().hide()
        t.setSelectionBehavior(QTableWidget.SelectRows)
        return t

    def _page(self, table: QTableWidget, kind: str) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(table, 1)
        row = QHBoxLayout()
        buttons = [("Neu", lambda: self.add(kind)), ("Kopieren", lambda: self.copy(kind)),
                   ("Löschen", lambda: self.delete(kind))]
        buttons.append(("Temperaturtabelle …", lambda: self.edit_table(kind)))
        for text, fn in buttons:
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        return w

    # ------------------------------------------------------------------ Tabellen
    def _rows(self, kind: str):
        if kind == "solid":
            for key, m in mdb.solid_rows():
                yield key, m, True
            for key, m in self.db.solids.items():
                yield key, m, False
        else:
            for key, m in _water_and_air():
                yield key, m, True
            for key, m in mdb.BUILTIN_FLUIDS.items():
                yield key, m, True
            for key, m in self.db.fluids.items():
                yield key, m, False

    def _fill(self) -> None:
        for kind, table, cols in (("solid", self.solid_table, SOLID_COLS), ("fluid", self.fluid_table, FLUID_COLS)):
            table.blockSignals(True)
            table.setRowCount(0)
            for key, m, builtin in self._rows(kind):
                r = table.rowCount()
                table.insertRow(r)
                for c, (_h, attr, factor) in enumerate(cols):
                    if attr == "kind" and not builtin:
                        combo = QComboBox()
                        for k, lab in KIND_LABELS.items():
                            combo.addItem(lab, k)
                        combo.setCurrentIndex(combo.findData(m.kind))
                        combo.currentIndexChanged.connect(lambda _i, key=key, combo=combo:
                                                          setattr(self.db.fluids[key], "kind", combo.currentData()))
                        table.setCellWidget(r, c, combo)
                        continue
                    v = getattr(m, attr)
                    if factor == "table":
                        text = "–"
                        if m.table:
                            lo, hi = float(m.table[0][0]), float(m.table[-1][0])
                            text = f"{lo:g} … {hi:g} °C"
                        item = QTableWidgetItem(text)
                        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                        item.setData(Qt.UserRole, (key, attr, factor))
                        if builtin:
                            item.setForeground(QBrush(GREY))
                        table.setItem(r, c, item)
                        continue
                    if attr == "kind":
                        text = KIND_LABELS.get(v, v)
                    elif factor is None:
                        text = str(v or "")
                    elif v is None:
                        text = ""
                    else:
                        text = f"{v * factor:.6g}"
                    item = QTableWidgetItem(text)
                    item.setData(Qt.UserRole, (key, attr, factor))
                    from_table = bool(m.table) and attr in ("density", "viscosity", "cp", "conductivity") \
                        and not (kind == "solid" and attr == "density")
                    if builtin or from_table:
                        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                        item.setForeground(QBrush(GREY))
                    if from_table:
                        item.setToolTip("Aus der Temperaturtabelle – dort ändern")
                    table.setItem(r, c, item)
            table.blockSignals(False)
            try:
                table.itemChanged.disconnect()
            except (RuntimeError, TypeError):
                pass
            table.itemChanged.connect(lambda item, kind=kind: self._edited(kind, item))
        self._fill_tree()

    def _edited(self, kind: str, item: QTableWidgetItem) -> None:
        key, attr, factor = item.data(Qt.UserRole) or (None, None, None)
        store = self.db.solids if kind == "solid" else self.db.fluids
        if key not in store or factor == "table":
            return
        m = store[key]
        text = item.text().strip()
        if factor is None:
            setattr(m, attr, text or getattr(m, attr))
            return
        try:
            v = _number(text) / factor if text else None
        except ValueError as exc:
            v = getattr(m, attr)
            QMessageBox.warning(self, "CFD Studio", str(exc))
        if v is not None and attr == "t_max" and v <= -273.15:
            QMessageBox.warning(self, "CFD Studio", "Die Einsatzgrenze liegt unter dem absoluten Nullpunkt.")
            v = getattr(m, attr)
        if v is not None and v <= 0 and attr != "t_max":
            QMessageBox.warning(self, "CFD Studio", "Stoffwerte müssen positiv sein.")
            v = getattr(m, attr)
        if v is None and attr != "t_max":
            v = getattr(m, attr)
        setattr(m, attr, v)
        self.blockSignals(True)
        item.tableWidget().blockSignals(True)
        item.setText("" if v is None else f"{v * factor:.6g}")
        item.tableWidget().blockSignals(False)
        self.blockSignals(False)

    # ------------------------------------------------------------------ Aktionen
    def _selected_key(self, kind: str):
        table = self.solid_table if kind == "solid" else self.fluid_table
        r = table.currentRow()
        if r < 0:
            return None
        item = table.item(r, 0)
        return item.data(Qt.UserRole)[0] if item is not None else None

    def add(self, kind: str, template=None) -> str:
        if kind == "solid":
            m = template or mdb.SolidMaterial("Neuer Werkstoff", 50.0, 7800.0, 500.0, 300.0)
            key = mdb.new_key(m.name, self.db.solids)
            self.db.solids[key] = m
        else:
            # auch ein neues Fluid ist temperaturabhängig: Startwerte (wie Wasser) zum Überschreiben
            m = template or mdb.FluidMaterial("Neues Fluid", density=998.2, viscosity=1.0e-3, cp=4182.0,
                                              conductivity=0.598, table=[[20.0, 998.2, 4182.0, 0.598, 1.0e-3],
                                                                         [80.0, 971.8, 4197.0, 0.670, 3.54e-4]])
            key = mdb.new_key(m.name, self.db.fluids)
            self.db.fluids[key] = m
        self._fill()
        table = self.solid_table if kind == "solid" else self.fluid_table
        self.tabs.setCurrentIndex(0 if kind == "solid" else 1)
        for r in range(table.rowCount()):
            table.setRowHidden(r, False)
            if table.item(r, 0) and table.item(r, 0).data(Qt.UserRole)[0] == key:
                table.setCurrentCell(r, 0)
        return key

    def copy(self, kind: str) -> str | None:
        key = self._selected_key(kind)
        if key is None:
            return None
        m = {k: m for k, m, _b in self._rows(kind)}.get(key)
        if m is None:
            return None
        import copy
        from dataclasses import replace

        return self.add(kind, replace(copy.deepcopy(m), name=f"{m.name} (Kopie)"))

    def edit_table(self, kind: str = "fluid") -> None:
        """Temperaturtabelle des gewählten Stoffs bearbeiten (eingebaute nur ansehen)."""
        key = self._selected_key(kind)
        if key is None:
            return
        m = {k: x for k, x, _b in self._rows(kind)}.get(key)
        store = self.db.solids if kind == "solid" else self.db.fluids
        if m is None:
            return
        cls = SolidTableDialog if kind == "solid" else FluidTableDialog
        dlg = cls(self, m, editable=key in store)
        if dlg.exec() == QDialog.Accepted and key in store:
            store[key] = dlg.result_material()
            self._fill()

    def delete(self, kind: str) -> None:
        key = self._selected_key(kind)
        store = self.db.solids if kind == "solid" else self.db.fluids
        if key in store:
            del store[key]
            self._fill()

    def accept(self) -> None:
        mdb.save_db(self.db, self.path)
        mdb.apply(self.db)
        super().accept()


class FluidTableDialog(QDialog):
    """Temperaturabhängige Stoffwerte eines Fluids: Zeilen T, ρ, c_p, λ, μ (μ in mPa·s)."""

    HEAD = ("T [°C]", "ρ [kg/m³]", "c_p [J/(kg·K)]", "λ [W/(m·K)]", "μ [mPa·s]")
    SCALE = (1.0, 1.0, 1.0, 1.0, 1000.0)
    REMOVABLE = False                     # Fluide bleiben temperaturabhängig
    INTRO = ("Stoffwerte bei verschiedenen Temperaturen; dazwischen wird linear interpoliert, außerhalb gilt der "
             "Randwert. Gase: ρ nur zur Anzeige (gerechnet wird mit dem idealen Gas). ")

    def __init__(self, parent, material: mdb.FluidMaterial, editable: bool = True):
        super().__init__(parent)
        self.material = material
        self.editable = editable
        self.setWindowTitle(f"Temperaturtabelle – {material.name}")
        self.resize(640, 520)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            self.INTRO
            + ("Zeilen lassen sich aus Excel einfügen (Tab- oder Semikolon-getrennt)."
               if editable else "Eingebaute Tabelle – zum Ändern das Fluid kopieren.")
            + (f"\nQuelle: {material.source}" if material.source else "")))
        self.table = QTableWidget(0, len(self.HEAD))
        self.table.setHorizontalHeaderLabels(list(self.HEAD))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        for row in material.table or []:
            self._add_row(row)
        if editable:
            row = QHBoxLayout()
            buttons = [("Zeile hinzufügen", lambda: self._add_row(None)), ("Zeile löschen", self._del_row),
                       ("Aus Zwischenablage einfügen", self._paste), ("CSV laden …", self._load_csv)]
            if self.REMOVABLE:
                buttons.append(("Tabelle entfernen", self._clear))
            for text, fn in buttons:
                b = QPushButton(text)
                b.clicked.connect(fn)
                row.addWidget(b)
            row.addStretch()
            lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel if editable else QDialogButtonBox.Close)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _add_row(self, values) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        for c in range(len(self.HEAD)):
            text = "" if values is None else f"{values[c] * self.SCALE[c]:.6g}"
            item = QTableWidgetItem(text)
            if not self.editable:
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(r, c, item)

    def _del_row(self) -> None:
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)

    def _clear(self) -> None:
        self.table.setRowCount(0)

    def _paste(self) -> None:
        from PySide6.QtWidgets import QApplication

        self._import_text(QApplication.clipboard().text())

    def _load_csv(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        path, _ = QFileDialog.getOpenFileName(self, "CSV mit T, ρ, c_p, λ, μ", "", "CSV (*.csv *.txt);;Alle (*)")
        if path:
            try:
                with open(path, encoding="utf-8-sig") as fh:
                    self._import_text(fh.read())
            except OSError as exc:
                QMessageBox.warning(self, "CFD Studio", str(exc))

    def _import_text(self, text: str) -> None:
        """Zeilen mit 5 Zahlen übernehmen (Trenner Tab, Semikolon oder Leerzeichen; Dezimalkomma erlaubt)."""
        import re

        rows = []
        for line in text.splitlines():
            parts = [p for p in re.split(r"[\t;]+|\s{2,}|\s(?=[-+\d])", line.strip()) if p.strip()]
            try:
                vals = [float(p.replace(",", ".")) for p in parts]
            except ValueError:
                continue                                    # Kopfzeile o. Ä.
            if len(vals) == len(self.HEAD):
                rows.append([v / s for v, s in zip(vals, self.SCALE)])
        if not rows:
            QMessageBox.warning(self, "CFD Studio", f"Keine Zeilen mit {len(self.HEAD)} Zahlen gefunden "
                                f"({', '.join(self.HEAD)}).")
            return
        self.table.setRowCount(0)
        for r in rows:
            self._add_row(r)

    @staticmethod
    def _clean(rows):
        from cfd_studio.physics import fluid_table as ft

        return ft.clean(rows)

    def _read(self) -> list[list[float]]:
        rows = []
        for r in range(self.table.rowCount()):
            vals = []
            for c in range(len(self.HEAD)):
                it = self.table.item(r, c)
                txt = it.text().strip().replace(",", ".") if it else ""
                vals.append(_number(txt) / self.SCALE[c] if txt else float("nan"))
            rows.append(vals)
        return self._clean(rows)

    def _accept(self) -> None:
        if not self.editable:
            self.reject()
            return
        if self.table.rowCount() == 0 and self.REMOVABLE:
            self._table = None
            self.accept()
            return
        try:
            self._table = self._read()
        except ValueError as exc:
            QMessageBox.warning(self, "CFD Studio", str(exc))
            return
        self.accept()

    def result_material(self) -> mdb.FluidMaterial:
        """Fluid mit der bearbeiteten Tabelle; die konstanten Werte folgen der Tabelle bei der Bezugstemperatur."""
        from dataclasses import replace

        from cfd_studio.physics import fluid_table as ft

        tab = getattr(self, "_table", None)
        if not tab:
            return replace(self.material, table=None, source="")
        lo, hi = ft.t_range(tab)
        ref = min(max(20.0, lo), hi)
        rho, cp, k, mu = ft.properties(tab, ref)
        return replace(self.material, table=tab, ref_t=ref, density=rho, cp=cp, conductivity=k, viscosity=mu,
                       source="eigene Tabelle")


class SolidTableDialog(FluidTableDialog):
    """Temperaturabhängige Werte eines Festkörpers: Zeilen T, λ, c_p. Die Dichte bleibt konstant."""

    HEAD = ("T [°C]", "λ [W/(m·K)]", "c_p [J/(kg·K)]")
    SCALE = (1.0, 1.0, 1.0)
    REMOVABLE = True
    INTRO = ("Wärmeleitfähigkeit λ (und c_p) bei verschiedenen Temperaturen; dazwischen wird linear interpoliert, "
             "außerhalb gilt der Randwert. Die Rechnung nutzt λ(T); die Dichte bleibt konstant. ")

    @staticmethod
    def _clean(rows):
        from cfd_studio.physics import solid_table as st

        return st.clean(rows)

    def result_material(self):
        """Werkstoff mit der bearbeiteten Tabelle; λ und c_p folgen der Tabelle bei 20 °C (bzw. am Rand)."""
        from dataclasses import replace

        from cfd_studio.physics import solid_table as st

        tab = getattr(self, "_table", None)
        if not tab:
            return replace(self.material, table=None, source="")
        lam, cp = st.properties(tab, 20.0)
        return replace(self.material, table=tab, conductivity=lam, cp=cp, source="eigene Tabelle")


__all__ = ["MaterialDbDialog", "FluidTableDialog", "SolidTableDialog"]
