"""Geometrie prüfen, Deckel erstellen, Leckage suchen (wie „Check Geometry“, „Create Lids“, „Leak Tracking“ in
SolidWorks Flow Simulation) und die Vorschau des Original-CAD.

Das Modell ist damit schon vor und während der Zerlegung sichtbar und bleibt es auch, wenn sie fehlschlägt.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QTableWidget,
    QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from cfd_studio.core import cht_project as cp
from cfd_studio.geometry.cht_geometry import exact_word, name_matches
from cfd_studio.ui.widgets import double_spin, heading, info_label

INPUT_FILE = "eingaben.json"       # womit die gespeicherte Zerlegung erzeugt wurde
LID_COLOR, PATH_COLOR = "#2f9e44", "#e03131"


def ignore_words(off: list[str], names: list[str], current: list[str]) -> list[str]:
    """„Teile weglassen“ für abgewählte Teile: vorhandene Einträge bleiben, solange sie nur Abgewähltes treffen."""
    keep = [w for w in current if all(n in off for n in names if name_matches(n, [w]))]
    return keep + [exact_word(n, names) for n in dict.fromkeys(off) if not name_matches(n, keep)]


def millimetres(value: float) -> str:
    return f"{value * 1000:.3g}".replace(".", ",") + " mm"


def loop_size(loop) -> str:
    """„Ø 65 mm“ oder „20 × 24 mm“ (Seiten des Hüllrechtecks in der Lochebene)."""
    if loop.round:
        return f"Ø {millimetres(loop.diameter)}"
    p = np.asarray(loop.outline, dtype=float)
    edge = np.roll(p, -1, axis=0) - p
    u = edge[int(np.argmax(np.linalg.norm(edge, axis=1)))]
    u = u / np.linalg.norm(u)
    a, b = sorted((float(np.ptp(p @ u)), float(np.ptp(p @ np.cross(np.asarray(loop.normal), u)))))
    return f"{millimetres(a)[:-3]} × {millimetres(b)}"


def lid_mesh(disc: dict):
    """Deckel als Körper für die Grafik."""
    import pyvista as pv

    axis = np.asarray(disc["axis"], dtype=float)
    axis = axis / np.linalg.norm(axis)
    c, t = np.asarray(disc["center"], dtype=float), float(disc["thickness"])
    if not disc.get("outline"):
        return pv.Cylinder(center=c + axis * t / 2, direction=axis, radius=float(disc["diameter"]) / 2, height=t,
                           resolution=48)
    p = np.asarray(disc["outline"], dtype=float)
    n = len(p)
    return pv.PolyData(p, np.concatenate([[n], np.arange(n)])).triangulate().extrude(axis * t, capping=True)


class NoteLabel(QLabel):
    """Mehrzeiliger Text, der seine Höhe selbst durchsetzt (in Gruppen und Bildlaufbereichen wird ein
    umbrechender QLabel sonst abgeschnitten)."""

    def __init__(self, text: str = ""):
        super().__init__(text)
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)

    def _fit(self) -> None:
        h = self.heightForWidth(max(self.width(), 200)) if self.text() else 0
        if h != self.minimumHeight():
            self.setMinimumHeight(h)

    def setText(self, text: str) -> None:  # noqa: N802 – Qt
        super().setText(text)
        self._fit()

    def resizeEvent(self, event) -> None:  # noqa: N802 – Qt
        super().resizeEvent(event)
        QTimer.singleShot(0, self, self._fit)          # nach dem laufenden Layout, sonst überlappt der Rest


class GeometryMixin:
    """Teil von ``ChtPanel``: Vorschau und Geometriewerkzeuge. Die Signale ``_preview_ready`` und
    ``_leak_ready`` (Auftragsnummer, Ergebnis oder None, Fehlertext) stehen dort."""

    def _init_geometry_tools(self) -> None:
        self.preview = None
        self._preview_surf = None
        self._preview_job = 0
        self._preview_stop: threading.Event | None = None
        self._preview_running = False
        self._leak_job = 0
        self._leak_stop: threading.Event | None = None
        self._tool = ""                       # "lids" oder "leak", solange die Seite offen ist
        self._lids_before: list[dict] = []
        self._check_error = ""
        self._pick_field = "inner"
        self._leak_faces: dict[str, int | None] = {"inner": None, "outer": None}
        self._leak_result = self._leak_point = None
        self._preview_ready.connect(self._on_preview_ready)
        self._leak_ready.connect(self._on_leak_ready)

    # ---------------------------------------------------------------- Seiten
    def _build_geometry_page(self) -> QWidget:
        page = QWidget()
        gl = QVBoxLayout(page)
        gl.addWidget(self._hh("Geometrie prüfen", "geometry"))
        self.part_tree = QTreeWidget()
        self.part_tree.setColumnCount(2)
        self.part_tree.setHeaderLabels(["Bauteil", "Volumen"])
        self.part_tree.setRootIsDecorated(False)
        self.part_tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.part_tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.part_tree.header().setStretchLastSection(False)
        self.part_tree.setFixedHeight(90)
        self.part_tree.setToolTip("Haken weg: Das Teil wird nicht mitgerechnet, sein Raum wird Fluid.")
        self.part_tree.itemChanged.connect(self._on_part_check)
        gl.addWidget(self.part_tree)
        self.exclude_btn = QPushButton("Teile ausschließen oder zurückholen …")
        self.exclude_btn.setToolTip("Bauteile aus der Berechnung nehmen, z. B. Schrauben und Muttern. "
                                    "Ein Vorschlag erkennt Schrauben und Kleinteile.")
        self.exclude_btn.clicked.connect(lambda: self.exclude_from_simulation())
        gl.addWidget(self.exclude_btn)
        form = QFormLayout()
        self.ignore = QLineEdit()
        self.ignore.setPlaceholderText("z. B. Lochblech; Schraube")
        self.ignore.setToolTip("Namensteile, durch Strichpunkt getrennt. „=Name“ trifft nur genau diesen Namen.")
        self.ignore.editingFinished.connect(self._on_ignore_text)
        form.addRow("Weglassen", self.ignore)
        self.porous_edit = QLineEdit()
        self.porous_edit.setPlaceholderText("z. B. Lochblech")
        self.porous_edit.setToolTip("Teile, die als poröses Medium gerechnet werden (Lochbleche, Siebe, Kat-Waben): "
                                    "ihr Raum wird Fluid mit dem Druckverlust einer Lochplatte. Danach neu prüfen.")
        form.addRow("Poröse Teile", self.porous_edit)
        gl.addLayout(form)
        self.porous_table = QTableWidget(0, 3)
        self.porous_table.setHorizontalHeaderLabels(["Poröses Teil", "Öffnungsverhältnis", "ζ (Idelchik)"])
        self.porous_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.porous_table.verticalHeader().hide()
        self.porous_table.setMaximumHeight(110)
        self.porous_table.hide()
        gl.addWidget(self.porous_table)

        gl.addWidget(heading("Prüfen"))
        form = QFormLayout()
        self.symmetry = QComboBox()
        for key, (label, _) in cp.SYMMETRY_CHOICES.items():
            self.symmetry.addItem(label, key)
        form.addRow("Modell", self.symmetry)
        gl.addLayout(form)
        self.analyze_btn = QPushButton("Prüfen")
        self.analyze_btn.setToolTip("Zerlegt die Baugruppe in Strömungsräume und Festkörper und prüft, ob sie dicht "
                                    "ist. Fluide, Werkstoffe und Randbedingungen bleiben erhalten.")
        self.analyze_btn.clicked.connect(self.start_analysis)
        gl.addWidget(self.analyze_btn)
        self.geo_label = NoteLabel("Noch keine Baugruppe importiert.")
        gl.addWidget(self.geo_label)
        self.check_tree = QTreeWidget()
        self.check_tree.setColumnCount(2)
        self.check_tree.setHeaderLabels(["Ergebnis", "Wert"])
        self.check_tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.check_tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.check_tree.header().setStretchLastSection(False)
        self.check_tree.setMinimumHeight(180)
        gl.addWidget(self.check_tree)
        self.fluid_volume = QCheckBox("Fluidvolumen anzeigen")
        self.fluid_volume.setToolTip("Nur die Strömungsräume farbig zeigen, die Bauteile durchscheinend.")
        self.fluid_volume.toggled.connect(lambda _on: self._show_model())
        gl.addWidget(self.fluid_volume)
        row = QHBoxLayout()
        self.lids_btn = QPushButton("Deckel erstellen …")
        self.lids_btn.clicked.connect(lambda: self.open_lids())
        self.leak_btn = QPushButton("Leckage suchen …")
        self.leak_btn.clicked.connect(lambda: self.open_leak())
        row.addWidget(self.lids_btn)
        row.addWidget(self.leak_btn)
        gl.addLayout(row)
        gl.addWidget(info_label(
            "Jede Öffnung braucht einen Deckel. Bauteile aus dem CAD gelten als Deckel, wenn sie „Deckel…“, „Lid…“ "
            "oder z. B. „Abgaseintritt“ heißen. Hohlräume ohne zwei Öffnungen werden ausgeschlossen. "
            "Beim Halbmodell gelten Volumenströme für das halbe Modell."))
        gl.addStretch()
        return page

    def _build_lid_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.addWidget(self._hh("Deckel erstellen", "lids"))
        lay.addWidget(info_label("Ebene Fläche mit Loch in der Grafik anklicken. Jeder Deckel wird später "
                                 "Einlass oder Auslass."))
        b = self.suggest_btn = QPushButton("Öffnungen vorschlagen")
        b.setToolTip("Findet die großen offenen Rohrenden. Kleine Bohrungen (unter einem Fünftel des größten "
                     "Durchmessers) bleiben außen vor.")
        b.clicked.connect(self.suggest_lids)
        lay.addWidget(b)
        t = self.lid_table = QTableWidget(0, 3)
        t.setHorizontalHeaderLabels(["Name", "Öffnung", "Dicke"])
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for c in (1, 2):
            t.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        t.verticalHeader().hide()
        t.verticalHeader().setDefaultSectionSize(26)
        t.setSelectionBehavior(QTableWidget.SelectRows)
        t.setMinimumHeight(190)
        t.itemChanged.connect(self._on_lid_edited)
        t.itemSelectionChanged.connect(self._draw_tool)
        lay.addWidget(t)
        b = self.lid_remove = QPushButton("Deckel entfernen")
        b.clicked.connect(self.remove_lid)
        lay.addWidget(b)
        lay.addWidget(heading("Dicke"))
        self.lid_auto = QCheckBox("Automatisch (5 % des Durchmessers, 1 bis 10 mm)")
        self.lid_auto.setChecked(True)
        lay.addWidget(self.lid_auto)
        self.lid_thickness = double_spin(0.1, 100.0, 2.0, 1, " mm")
        self.lid_thickness.setEnabled(False)
        self.lid_auto.toggled.connect(lambda on: (self.lid_thickness.setEnabled(not on), self._set_lid_thickness()))
        self.lid_thickness.valueChanged.connect(lambda _v: self._set_lid_thickness())
        lay.addWidget(self.lid_thickness)
        self.lid_note = NoteLabel()
        lay.addWidget(self.lid_note)
        lay.addWidget(info_label("✓ übernimmt die Deckel und prüft die Geometrie neu, ✗ verwirft sie."))
        lay.addStretch()
        return page

    def _build_leak_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.addWidget(self._hh("Leckage suchen", "leak"))
        lay.addWidget(info_label("Sucht den kürzesten Weg vom Strömungsraum nach außen. Feld wählen, dann Fläche in "
                                 "der Grafik anklicken. Mit „Schnitt“ über der Grafik kommst du an Innenflächen."))
        self.leak_fields = {}
        for key, label, hint in (("inner", "Fläche innen", "eine Wand, die das Fluid berührt"),
                                 ("outer", "Fläche außen", "leer = bis zur Außenluft")):
            lay.addWidget(QLabel(label))
            row = QHBoxLayout()
            b = QPushButton(hint)
            b.setCheckable(True)
            b.setProperty("hint", hint)
            b.clicked.connect(lambda _c=False, k=key: self._choose_leak_field(k))
            x = QPushButton("Leeren")
            x.clicked.connect(lambda _c=False, k=key: self._set_leak_face(k, None))
            row.addWidget(b, 1)
            row.addWidget(x)
            lay.addLayout(row)
            self.leak_fields[key] = b
        form = QFormLayout()
        self.leak_quality = QComboBox()
        for key, label in (("grob", "Grob"), ("mittel", "Mittel"), ("fein", "Fein (braucht etwa 1 GB)")):
            self.leak_quality.addItem(label, key)
        self.leak_quality.setCurrentIndex(1)
        form.addRow("Genauigkeit", self.leak_quality)
        lay.addLayout(form)
        b = self.leak_start = QPushButton("Suchen")
        b.clicked.connect(self.search_leak)
        lay.addWidget(b)
        self.leak_note = NoteLabel()
        lay.addWidget(self.leak_note)
        lay.addStretch()
        return page

    # -------------------------------------------------------------- Vorschau
    def start_preview(self) -> None:
        """Original-CAD im Hintergrund laden (gespeichert je STEP-Datei) und zeigen, solange nichts anderes da ist."""
        self.stop_preview()
        p = self.project
        step = p.step_path() if p is not None else None
        if step is None or not step.exists():
            return
        from cfd_studio.geometry.cad_preview import preview_process

        job, stop, out = self._preview_job, threading.Event(), p.geometry_dir()
        self._preview_stop, self._preview_running = stop, True

        def work() -> None:
            result, error = None, ""
            try:
                result = preview_process(step, out, cancelled=stop.is_set)
            except InterruptedError:
                return
            except Exception as exc:  # noqa: BLE001 – ohne Vorschau geht es weiter
                error = str(exc)
            try:
                self._preview_ready.emit(job, result, error)
            except RuntimeError:              # Fenster inzwischen geschlossen
                pass

        threading.Thread(target=work, name="cad-vorschau", daemon=True).start()

    def stop_preview(self) -> None:
        self._preview_job += 1
        if self._preview_stop is not None:
            self._preview_stop.set()
        self._preview_stop, self._preview_running = None, False
        self.preview = self._preview_surf = None

    def _need_preview(self) -> bool:
        """Vorschau vorhanden? Sonst laden; sie erscheint, sobald sie fertig ist."""
        if self.preview is None and not self._preview_running:
            self.start_preview()
        return self.preview is not None

    def _on_preview_ready(self, job: int, preview, error: str) -> None:
        if job != self._preview_job:
            return
        self._preview_running = False
        if preview is None:
            self.log.appendPlainText(f"Vorschau des Modells nicht möglich: {error}")
            if self._tool:
                (self.lid_note if self._tool == "lids" else self.leak_note).setText(
                    "Das Modell lässt sich nicht anzeigen, siehe Protokoll.")
            return
        self.preview = preview
        self._fill_part_tree()
        if self._tool:
            self._enter_tool()
        elif self.geo is None:
            self.show_preview()

    def _preview_view(self, overlays: tuple = (), ghost: bool = False, highlight: int | None = None) -> None:
        from cfd_studio.postprocessing.assembly_view import color_preview, preview_surface

        if self._preview_surf is None:
            self._preview_surf = preview_surface(self.preview)
        words = [w.strip() for w in self.ignore.text().split(";") if w.strip()]
        color_preview(self._preview_surf, self.preview,
                      [i for i, p in enumerate(self.preview.parts) if name_matches(p["name"], words)])
        if ghost:                                      # Grau: der farbige Weg soll auffallen
            self._preview_surf.cell_data["rgb"] = np.full((self._preview_surf.n_cells, 3), 175, dtype=np.uint8)
        self.view3d.show_geometry(self._preview_surf, highlight=highlight, labels={}, overlays=overlays, ghost=ghost)
        self.center.setCurrentWidget(self.view3d)

    def show_preview(self) -> None:
        """Original-CAD mit den angelegten Deckeln zeigen."""
        if self.preview is not None:
            self._preview_view(self._lid_overlays())

    def showing_preview(self) -> bool:
        return self._preview_surf is not None and self.view3d.surface is self._preview_surf

    def _show_model(self) -> None:
        """Zerlegtes Modell zeigen, ohne Zerlegung das Original-CAD."""
        if self.geo is not None:
            self._show_geometry()
        else:
            self.show_preview()

    # ------------------------------------------------------ Geometrie prüfen
    def _part_names(self) -> list[str]:
        """Namen aller Bauteile (mit Wiederholungen), auch der weggelassenen."""
        if self.preview is not None:
            return [p["name"] for p in self.preview.parts]
        if self.geo is None:
            return []
        return [b.name for b in getattr(self.geo, "bodies", [])] + list(getattr(self.geo, "ignored", []))

    def _fill_part_tree(self) -> None:
        t = self.part_tree
        t.blockSignals(True)
        t.clear()
        volume: dict[str, float] = {}
        source = ([(p["name"], p["volume"]) for p in self.preview.parts] if self.preview is not None else
                  [(b.name, b.volume) for b in getattr(self.geo, "bodies", [])])
        for name, v in source:
            volume[name] = volume.get(name, 0.0) + v
        names = self._part_names()
        words = [w.strip() for w in self.ignore.text().split(";") if w.strip()]
        for name in sorted(dict.fromkeys(names), key=str.lower):
            n = names.count(name)
            v = volume.get(name)
            it = QTreeWidgetItem([name + (f"  × {n}" if n > 1 else ""), f"{v * 1e6:,.1f} cm³".replace(",", " ").replace(
                ".", ",") if v is not None else "–"])
            it.setData(0, Qt.UserRole, name)
            it.setToolTip(0, name)
            it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Unchecked if name_matches(name, words) else Qt.Checked)
            t.addTopLevelItem(it)
        t.blockSignals(False)
        row = t.sizeHintForRow(0) if t.topLevelItemCount() else 18
        t.setFixedHeight(t.header().sizeHint().height() + 8 + row * min(max(t.topLevelItemCount(), 3), 11))

    def _on_part_check(self, *_args) -> None:
        items = [self.part_tree.topLevelItem(i) for i in range(self.part_tree.topLevelItemCount())]
        off = [it.data(0, Qt.UserRole) for it in items if it.checkState(0) == Qt.Unchecked]
        current = [w.strip() for w in self.ignore.text().split(";") if w.strip()]
        self.ignore.setText("; ".join(ignore_words(off, self._part_names(), current)))
        self._after_ignore()

    def _on_ignore_text(self) -> None:
        self._fill_part_tree()
        self._after_ignore()

    def _after_ignore(self) -> None:
        if self.project is None:
            return
        self.project.ignore = [w.strip() for w in self.ignore.text().split(";") if w.strip()]
        self.project.save()
        self._describe_geometry()
        self._refresh_tree_keep()
        if self.showing_preview():
            self._draw_tool() if self._tool else self.show_preview()

    def _geometry_inputs(self) -> dict:
        """Eingaben, von denen die Zerlegung abhängt."""
        p = self.project
        return {"symmetry": p.symmetry, "ignore": sorted(p.ignore), "porous": sorted(p.porous),
                "lids": sorted(p.lids), "discs": json.loads(json.dumps(p.discs))}

    def _save_geometry_inputs(self, inputs: dict) -> None:
        f = self.project.geometry_dir() / INPUT_FILE
        f.write_text(json.dumps(inputs, ensure_ascii=False), encoding="utf-8", newline="\n")

    def geometry_stale(self) -> bool:
        """Wurden Teile, Deckel oder Halbmodell seit der letzten Zerlegung geändert?"""
        if self.project is None or self.geo is None:
            return False
        try:
            saved = json.loads((self.project.geometry_dir() / INPUT_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False                      # Zerlegung aus einem älteren Programmstand
        return saved != self._geometry_inputs()

    def _describe_geometry(self) -> None:
        """Ergebnis der Prüfung: Klartext und Tabelle mit Volumen und Öffnungen."""
        p, g = self.project, self.geo
        tree = self.check_tree
        tree.clear()
        tree.setVisible(g is not None)
        self.fluid_volume.setVisible(g is not None)
        for b in (self.lids_btn, self.leak_btn):
            b.setEnabled(p is not None and bool(p.step_file))
        if p is None or not p.step_file:
            self.geo_label.setText("Noch keine Baugruppe importiert.")
            return
        name = Path(p.step_file).name
        if self._check_error:
            from cfd_studio.ui.icons import inline_html

            self.geo_label.setText(f"{inline_html('fail')} <b>Prüfung nicht bestanden.</b><br>{self._check_error}")
            return
        if g is None:
            self.geo_label.setText(f"<b>{name}</b> – noch nicht geprüft.")
            return
        from cfd_studio.ui.icons import inline_html

        n = len(g.fluids)
        if self.geometry_stale():
            text = f"{inline_html('warn')} <b>Geometrie geändert.</b> Bitte neu prüfen."
        else:
            text = (f"{inline_html('ok')} <b>Das Modell ist dicht.</b> {n} "
                    f"{'Strömungsraum' if n == 1 else 'Strömungsräume'}" + (", Halbmodell" if g.symmetry else "") + ".")
        self.geo_label.setText(text)

        def cm3(v: float) -> str:
            return f"{v * 1e6:,.1f} cm³".replace(",", " ").replace(".", ",")

        def add(parent, key: str, value: str):
            it = QTreeWidgetItem(parent, [key, value])
            it.setToolTip(0, key)
            it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            return it

        fluids = add(tree, "Fluidvolumen", cm3(sum(f.volume for f in g.fluids)))
        k = 2 ** 0.5 if g.symmetry else 1.0
        for i, f in enumerate(g.fluids, 1):
            it = add(fluids, f"Strömungsraum {i}", cm3(f.volume))
            for o in f.openings:
                add(it, o.name, f"Ø {millimetres(o.diameter * k)}")
        add(tree, f"Festkörpervolumen ({len(g.bodies)} Teile)", cm3(sum(b.volume for b in g.bodies)))
        if g.excluded_volume > 0:
            add(tree, "Hohlräume ohne Strömung", cm3(g.excluded_volume))
        lids = add(tree, "Deckel", str(len(g.lids)))
        used = {o.name for f in g.fluids for o in f.openings}
        for name in (n for n in g.lids if n not in used):
            add(lids, name, "an keinem Strömungsraum")
        if g.ignored:
            add(tree, "Weggelassene Teile", str(len(g.ignored)))
        fluids.setExpanded(True)
        for i in range(fluids.childCount()):
            fluids.child(i).setExpanded(True)

    def open_check(self) -> None:
        self.select_page("geometry")
        self.open_page("Geometrie prüfen", self._icon("geometry"))
        if self.project is not None and self.project.step_file and self._need_preview():
            self._fill_part_tree()

    # ---------------------------------------------------------------- Deckel
    def open_lids(self) -> bool:
        if self.project is None or not self.project.step_file or self._busy():
            return False
        import copy

        self._lids_before = copy.deepcopy(self.project.discs)
        self._start_tool("lids", "Deckel erstellen", self._restore_lids)
        return True

    def open_leak(self) -> bool:
        if self.project is None or not self.project.step_file or self._busy():
            return False
        self._leak_faces, self._leak_result = {"inner": None, "outer": None}, None
        self.leak_note.setText("")
        self._start_tool("leak", "Leckage suchen", lambda: None)
        return True

    def _start_tool(self, key: str, title: str, restore) -> None:
        self.select_page(key)
        self.open_page(title, self._icon("lid" if key == "lids" else "leak"), restore)
        self._tool = key
        self._enter_tool()

    def _enter_tool(self) -> None:
        ready = self._need_preview()
        self.suggest_btn.setEnabled(ready)
        self.leak_start.setEnabled(ready)
        if self._tool == "lids":
            self._fill_lid_table()
            self.lid_note.setText("" if ready else "Das Modell wird geladen …")
        else:
            self._choose_leak_field("inner")
            if not ready:
                self.leak_note.setText("Das Modell wird geladen …")
        self._draw_tool()

    def _on_sidebar_closed(self, accepted: bool) -> None:
        """Werkzeugseite verlassen: Modell wieder normal zeigen; ✓ mit geänderten Deckeln prüft neu."""
        tool, self._tool = self._tool, ""
        if not tool:
            return
        if self._leak_stop is not None:
            self._leak_stop.set()
        changed = tool == "lids" and self.project is not None and self.project.discs != self._lids_before
        if accepted and changed and not self._busy():
            self.start_analysis()
        elif self.showing_preview():
            self._show_model()
        self._describe_geometry()
        self._refresh_tree_keep()

    def _restore_lids(self) -> None:
        if self.project is not None:
            self.project.discs = self._lids_before
            self.project.save()

    def _lid_overlays(self, selected: int = -1, opacity: float = 1.0) -> tuple:
        return tuple({"mesh": lid_mesh(d), "color": "#ffd400" if i == selected else LID_COLOR, "label": d["name"],
                      "opacity": opacity,
                      "at": np.asarray(d["center"], dtype=float)}
                     for i, d in enumerate(self.project.discs if self.project is not None else []))

    def _draw_tool(self) -> None:
        if self.preview is None or not self._tool:
            return
        if self._tool == "lids":
            self._preview_view(self._lid_overlays(self.lid_table.currentRow() if self.lid_table.selectedItems() else -1))
            return
        import pyvista as pv

        r = self._leak_result
        through = r is not None and r.found                 # Weg gefunden: alles davor durchscheinend
        overlays = list(self._lid_overlays(opacity=0.3 if through else 1.0))
        for key, face in self._leak_faces.items():
            if face is not None:
                tri = np.asarray(self.preview.triangles[self.preview.face == face], dtype=float).reshape(-1, 3)
                mesh = pv.PolyData(tri, np.hstack([np.full((len(tri) // 3, 1), 3), np.arange(len(tri)).reshape(-1, 3)]))
                overlays.append({"mesh": mesh, "color": "#ffd400" if key == "inner" else "#4dabf7",
                                 "opacity": 0.4 if through else 1.0,
                                 "label": "innen" if key == "inner" else "außen"})
        if through:
            size = float(np.linalg.norm(np.subtract(*self.preview.bounds[::-1])))
            line = pv.lines_from_points(r.path[:: max(1, len(r.path) // 400)])
            overlays.append({"mesh": line.tube(radius=0.004 * size), "color": PATH_COLOR})
            overlays.append({"mesh": pv.Sphere(radius=0.011 * size, center=r.narrow), "color": PATH_COLOR,
                             "label": "engste Stelle"})
        self._preview_view(tuple(overlays), ghost=through)

    def _free_lid_name(self) -> str:
        used = {d["name"].lower() for d in self.project.discs} | {n.lower() for n in self._part_names()}
        k = 1
        while f"deckel_{k}" in used:
            k += 1
        return f"DECKEL_{k}"

    def _lid_at(self, loop) -> int | None:
        """Vorhandener Deckel auf diesem Loch."""
        for i, d in enumerate(self.project.discs):
            if np.linalg.norm(np.subtract(d["center"], loop.center)) < 0.05 * loop.diameter + 1e-6:
                return i
        return None

    def add_lids(self, loops) -> int:
        """Deckel auf Löcher setzen, die noch keinen haben. Liefert die Zahl der neuen Deckel."""
        from cfd_studio.geometry.cad_preview import make_lid

        n = 0
        for lp in loops:
            if self._lid_at(lp) is None:
                self.project.discs.append(make_lid(lp, self._free_lid_name(), self._lid_thickness_value()))
                n += 1
        if n:
            self.project.save()
            self._fill_lid_table()
            self._draw_tool()
        return n

    def suggest_lids(self) -> None:
        if self.preview is None:
            return
        words = [w.strip() for w in self.ignore.text().split(";") if w.strip()]
        loops = [lp for lp in self.preview.loops
                 if lp.suggested and not name_matches(self.preview.parts[lp.part]["name"], words)]
        n = self.add_lids(loops)
        self.lid_note.setText(
            f"{n} Deckel vorgeschlagen. Nicht benötigte entfernen, Namen per Doppelklick ändern." if n else
            "Alle erkannten Rohrenden haben schon einen Deckel." if loops else
            "Keine offenen Rohrenden gefunden (vorhandene Deckel zählen als geschlossen). Fehlt einer, bitte die "
            "Fläche mit der Öffnung in der Grafik anklicken.")

    def _lid_thickness_value(self) -> float | None:
        return None if self.lid_auto.isChecked() else self.lid_thickness.value() / 1000

    def _set_lid_thickness(self) -> None:
        """Dicke gilt für den gewählten Deckel, ohne Auswahl für alle."""
        if self.project is None or self._tool != "lids":
            return
        rows = {i.row() for i in self.lid_table.selectedItems()} or range(len(self.project.discs))
        for r in rows:
            d = self.project.discs[r]
            d["thickness"] = self._lid_thickness_value() or min(max(0.05 * d["diameter"], 1e-3), 1e-2)
        self.project.save()
        self._fill_lid_table()
        self._draw_tool()

    def _fill_lid_table(self) -> None:
        t = self.lid_table
        t.blockSignals(True)
        row = t.currentRow() if t.selectedItems() else -1
        t.setRowCount(len(self.project.discs))
        for r, d in enumerate(self.project.discs):
            t.setItem(r, 0, QTableWidgetItem(d["name"]))
            loop = next((lp for lp in (self.preview.loops if self.preview is not None else [])
                         if np.linalg.norm(np.subtract(d["center"], lp.center)) < 1e-6), None)
            size = loop_size(loop) if loop is not None else f"Ø {millimetres(d['diameter'])}"
            for c, text in ((1, size), (2, millimetres(d["thickness"]))):
                it = QTableWidgetItem(text)
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                t.setItem(r, c, it)
        if 0 <= row < t.rowCount():
            t.selectRow(row)
        t.blockSignals(False)
        self.lid_remove.setEnabled(t.rowCount() > 0)

    def _on_lid_edited(self, item) -> None:
        if item.column() != 0 or self.project is None or not item.row() < len(self.project.discs):
            return
        name = item.text().replace(";", " ").strip()
        others = {d["name"].lower() for i, d in enumerate(self.project.discs) if i != item.row()}
        others |= {n.lower() for n in self._part_names()}
        if not name or name.lower() in others:
            self.lid_note.setText("Der Name ist leer oder schon vergeben.")
        else:
            self.project.discs[item.row()]["name"] = name
            self.project.save()
            self.lid_note.setText("")
        self._fill_lid_table()
        self._draw_tool()

    def remove_lid(self) -> None:
        rows = sorted({i.row() for i in self.lid_table.selectedItems()}, reverse=True)
        if not rows:
            self.lid_note.setText("Bitte zuerst einen Deckel in der Liste wählen.")
            return
        for r in rows:
            del self.project.discs[r]
        self.project.save()
        self.lid_table.clearSelection()
        self._fill_lid_table()
        self._draw_tool()

    # -------------------------------------------------------------- Leckage
    def _choose_leak_field(self, key: str) -> None:
        self._pick_field = key
        for k, b in self.leak_fields.items():
            face = self._leak_faces[k]
            b.setChecked(k == key)
            b.setText(b.property("hint") if face is None or self.preview is None else
                      f"{self.preview.parts[self.preview.face_part[face]]['name']}, Fläche {face + 1}")

    def _set_leak_face(self, key: str, face: int | None) -> None:
        self._leak_faces[key] = face
        self._leak_result = None
        self.leak_note.setText("")
        self._choose_leak_field("outer" if key == "inner" and face is not None else key)
        self._draw_tool()

    def search_leak(self) -> None:
        """Suche im Hintergrund starten."""
        face = self._leak_faces["inner"]
        if self.preview is None or self.project is None:
            return
        if face is None:
            self.leak_note.setText("Bitte zuerst eine Fläche innen anklicken.")
            return
        from cfd_studio.geometry.leak import find_leak

        if self._leak_stop is not None:
            self._leak_stop.set()
        self._leak_job += 1
        job, stop, preview = self._leak_job, threading.Event(), self.preview
        self._leak_stop = stop
        ignore = tuple(self.project.ignore)
        closed = [np.asarray(d["outline"], dtype=float) if d.get("outline") else _circle(d) for d in self.project.discs]
        point = self._leak_point
        outer, quality = self._leak_faces["outer"], self.leak_quality.currentData()
        self.leak_note.setText("Suche läuft …")
        self.leak_start.setEnabled(False)

        def work() -> None:
            result, error = None, ""
            try:
                result = find_leak(preview, face, outer, ignore=ignore, closed=closed, quality=quality,
                                   start_point=point, cancelled=stop.is_set)
            except InterruptedError:
                return
            except MemoryError:
                error = "Zu wenig Arbeitsspeicher. Bitte eine gröbere Genauigkeit wählen."
            except Exception as exc:  # noqa: BLE001 – als Text zeigen
                error = str(exc)
            try:
                self._leak_ready.emit(job, result, error)
            except RuntimeError:
                pass

        threading.Thread(target=work, name="leckage", daemon=True).start()

    def _on_leak_ready(self, job: int, result, error: str) -> None:
        if job != self._leak_job:
            return
        self._leak_stop = None
        self.leak_start.setEnabled(True)
        self._leak_result = result
        self.leak_note.setText(error or result.text)
        self.log.appendPlainText("Leckagesuche: " + (error or result.text))
        self._draw_tool()

    # ------------------------------------------------------ Klick ins Modell
    def _on_preview_face(self, face: int) -> None:
        """Klick auf eine Fläche des Original-CAD."""
        part = self.preview.parts[self.preview.face_part[face]]["name"]
        if self._tool == "lids":
            loops = self.preview.loops_of(face)
            n = self.add_lids(loops)
            self.lid_note.setText(
                f"{n} Deckel auf „{part}“ gesetzt." if n else
                "Diese Öffnung hat schon einen Deckel." if loops else
                "Diese Fläche hat kein Loch. Bitte die ebene Stirnfläche um die Öffnung anklicken.")
        elif self._tool == "leak":
            if self._pick_field == "inner":
                self._leak_point = getattr(self.view3d, "last_pick", None)
                self.view3d.last_pick = None
            self._set_leak_face(self._pick_field, face)
        else:
            self.log.appendPlainText(f"Gewählt: {part}")
            self._preview_view(self._lid_overlays(), highlight=face)


def _circle(disc: dict, n: int = 48) -> np.ndarray:
    axis = np.asarray(disc["axis"], dtype=float)
    axis = axis / np.linalg.norm(axis)
    u = np.cross(axis, np.eye(3)[int(np.argmin(np.abs(axis)))])
    u = u / np.linalg.norm(u)
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)[:, None]
    return np.asarray(disc["center"], dtype=float) + 0.5 * float(disc["diameter"]) * (
        np.cos(a) * u + np.sin(a) * np.cross(axis, u))


__all__ = ["GeometryMixin", "ignore_words", "lid_mesh", "loop_size"]
