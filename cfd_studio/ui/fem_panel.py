"""Festigkeitsrechnung (FEM) im Baugruppen-Fenster: Start nach einem CFD-Lauf, Anzeige der Ergebnisse.

Als Mixin für :class:`cfd_studio.ui.cht_panel.ChtPanel` (nutzt dessen Projekt, Zerlegung, Grafik,
Hintergrundaufgaben und Analysebaum). Die Einstellungen kommen in einem eigenen Fenster
(:class:`cfd_studio.ui.fem_dialog.FemDialog`), die Ergebnisse im Reiter „Festigkeit“ unter der Grafik.
"""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                               QPushButton, QSlider, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)


class FemMixin:
    """Festigkeit nach CFD (wie SolidWorks Simulation mit Temperaturen aus Flow Simulation)."""

    # ------------------------------------------------------------------ Reiter
    def _build_fem_tab(self) -> QWidget:
        from cfd_studio.fem.images import QUANTITIES, RESULT_HEADER

        w = QWidget()
        lay = QVBoxLayout(w)
        self.fem_label = QLabel("Noch keine Festigkeitsrechnung. Rechtsklick auf einen Lauf im Analysebaum → "
                                "„Festigkeit rechnen (FEM) …“.")
        self.fem_label.setWordWrap(True)
        self.fem_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.fem_label)
        row = QHBoxLayout()
        row.addWidget(QLabel("Anzeige:"))
        self.fem_quantity = QComboBox()
        for key, (_f, _c, text) in QUANTITIES.items():
            self.fem_quantity.addItem(text.split(" (")[0], key)
        row.addWidget(self.fem_quantity)
        self.fem_section = QCheckBox("Schnitt")
        self.fem_section.setToolTip("Schnitt senkrecht zur gewählten Achse statt der Oberfläche")
        row.addWidget(self.fem_section)
        self.fem_axis = QComboBox()
        for i, a in enumerate("xyz"):
            self.fem_axis.addItem(a, i)
        row.addWidget(self.fem_axis)
        self.fem_pos = QSlider(Qt.Horizontal)
        self.fem_pos.setRange(0, 1000)
        self.fem_pos.setValue(500)
        self.fem_pos.setMinimumWidth(160)
        row.addWidget(self.fem_pos, 1)
        self.fem_pos_label = QLabel("")
        row.addWidget(self.fem_pos_label)
        self.fem_mirror = QCheckBox("Ganzes Bauteil")
        self.fem_mirror.setToolTip("Halbmodell an der Symmetrieebene gespiegelt zeigen")
        row.addWidget(self.fem_mirror)
        lay.addLayout(row)
        self.fem_table = QTableWidget(0, len(RESULT_HEADER))
        self.fem_table.setHorizontalHeaderLabels(RESULT_HEADER)
        self.fem_table.verticalHeader().hide()
        self.fem_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.fem_table.horizontalHeader().setStretchLastSection(True)
        self.fem_table.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(self.fem_table, 1)
        self.fem_fits = QLabel("")
        self.fem_fits.setWordWrap(True)
        lay.addWidget(self.fem_fits)
        buttons = QHBoxLayout()
        self.fem_new_btn = QPushButton("Neue Festigkeitsrechnung …")
        self.fem_new_btn.clicked.connect(lambda: self.start_fem())
        buttons.addWidget(self.fem_new_btn)
        self.fem_again_btn = QPushButton("Mit diesen Einstellungen ändern und neu rechnen …")
        self.fem_again_btn.clicked.connect(lambda: self.start_fem(previous=self.fem_work))
        buttons.addWidget(self.fem_again_btn)
        self.fem_folder_btn = QPushButton("Bilder-Ordner öffnen")
        self.fem_folder_btn.clicked.connect(lambda: self.open_fem_folder())
        buttons.addWidget(self.fem_folder_btn)
        self.fem_paraview_btn = QPushButton("Für ParaView speichern")
        self.fem_paraview_btn.setToolTip("Ergebnis als VTK-Datei (.vtm, je Bauteil ein Block) speichern – in ParaView "
                                         "mit „File > Open“ öffnen. Ein Halbmodell wird gespiegelt.")
        self.fem_paraview_btn.clicked.connect(lambda: self.export_fem_paraview())
        buttons.addWidget(self.fem_paraview_btn)
        buttons.addStretch()
        lay.addLayout(buttons)
        note = QLabel("Sicherheit = Dehngrenze Rp0,2 bei der Temperatur an der Stelle ÷ Spannung dort. Unter 1 "
                      "fließt das Material örtlich (an Kanten und Ecken oft nur eine rechnerische Spitze – mit "
                      "feinerem Netz prüfen). Für häufiges Ein- und Ausschalten zählt zusätzlich die "
                      "Dauerfestigkeit, bei Schweißnähten in Aluminium die geringere Festigkeit der Wärmeeinflusszone.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#555")
        lay.addWidget(note)
        self.fem_work: Path | None = None
        self.fem_view = None
        for sig in (self.fem_quantity.currentIndexChanged, self.fem_section.toggled, self.fem_axis.currentIndexChanged,
                    self.fem_mirror.toggled):
            sig.connect(lambda *_a: self._fem_redraw())
        self.fem_pos.sliderReleased.connect(self._fem_redraw)
        self.fem_pos.valueChanged.connect(lambda *_a: self._fem_pos_text())
        self._fem_controls(False)
        return w

    def _fem_controls(self, on: bool) -> None:
        for wdg in (self.fem_quantity, self.fem_section, self.fem_axis, self.fem_pos, self.fem_mirror,
                    self.fem_again_btn, self.fem_folder_btn):
            wdg.setEnabled(on)

    # ------------------------------------------------------------------ Daten
    def fem_studies(self, run: str) -> list[Path]:
        from cfd_studio.fem.study import list_studies

        if self.project is None:
            return []
        return list_studies(self.project.runs_dir() / run)

    def _fem_previous(self, run: str, previous: Path | None):
        from cfd_studio.fem.study import SETTINGS_FILE, FemSettings

        cands = [previous] if previous else []
        cands += list(reversed(self.fem_studies(run)))
        for r in reversed(self.project.runs if self.project else []):
            cands += list(reversed(self.fem_studies(r)))
        for c in cands:
            try:
                return FemSettings.from_dict(json.loads((Path(c) / SETTINGS_FILE).read_text(encoding="utf-8")))
            except (OSError, ValueError, TypeError):
                continue
        return None

    # ------------------------------------------------------------------ Start
    def start_fem(self, name: str | None = None, previous: Path | None = None, preset: dict | None = None) -> bool:
        """Fenster mit den Einstellungen, dann Netz → Temperaturen → CalculiX im Hintergrund.
        ``preset`` (KI-Assistent): ``{"element_mm": …, "clip": [Achse, von, bis]}`` ohne Fenster, Kontakte fest."""
        from cfd_studio.core.cht_workflow import read_cht
        from cfd_studio.fem.study import new_work_dir, run_study
        from cfd_studio.fem.thermal import solid_regions
        from cfd_studio.fem.workflow import node_temperatures
        from cfd_studio.solver.cht_case import contact_pairs
        from cfd_studio.ui.fem_dialog import FemDialog

        if self.project is None or self.geo is None or self._busy():
            return False
        if previous is not None and name is None:
            name = Path(previous).parent.parent.name
        name = name or self.current_run or (self.project.runs[-1] if self.project.runs else None)
        if not name:
            QMessageBox.information(self, "CFD Studio", "Zuerst eine CFD-Berechnung rechnen – die Festigkeit "
                                    "braucht deren Temperaturen.")
            return False
        run_dir = self.project.runs_dir() / name
        s = read_cht(run_dir)
        if s is None or s.get("transient"):
            QMessageBox.information(self, "CFD Studio", f"Der Lauf {name} hat kein stationäres Ergebnis.")
            return False
        solids = (s.get("setup") or {}).get("solids") or []
        present = set(solid_regions(run_dir)) | {so["name"] for so in solids if (run_dir / so["name"]).is_dir()
                                                 or (run_dir / "constant" / so["name"]).is_dir()}
        body_region = {b: so["name"] for so in solids for b in so["bodies"] if so["name"] in present}
        if not body_region:
            QMessageBox.warning(self, "CFD Studio", f"Im Lauf {name} sind keine Festkörper-Temperaturen gespeichert.")
            return False
        material = {b: so["material"] for so in solids for b in so["bodies"]}
        keys = [b.key for b in self.geo.bodies if b.key in body_region]
        bodies = [(k, self.geo.body(k).name, material.get(k, "steel"), body_region[k]) for k in keys]
        pairs = [p for p in contact_pairs(self.geo) if p[0] in body_region and p[1] in body_region]
        if preset is not None:
            from cfd_studio.fem.materials import MECH_MATERIALS
            from cfd_studio.fem.study import FemSettings

            clip = preset.get("clip")
            if clip:
                ax, lo, hi = int(clip[0]), float(clip[1]), float(clip[2])
                keys = [k for k in keys if self.geo.body(k).bounds[ax] < hi / 1000
                        and self.geo.body(k).bounds[ax + 3] > lo / 1000]
                bodies = [b for b in bodies if b[0] in keys]
            mat = {b[0]: (b[2] if b[2] in MECH_MATERIALS else "gasket" if str(b[2]).startswith("gasket")
                          else "steel") for b in bodies}
            settings = FemSettings(name, float(preset.get("element_mm") or 6.0), mat, [], clip or None,
                                   t_ref=20.0, threads=self.processes.value(), increments=1)
        else:
            dlg = FemDialog(name, bodies, pairs, self.geo.bounds, bool(self.geo.symmetry),
                            self._fem_previous(name, previous), threads=self.processes.value(), parent=self)
            if dlg.exec() != QDialog.Accepted:
                return False
            settings = dlg.settings()
        runner = self._runner()
        if runner is None:
            return False
        step = self.project.step_path()
        if step is None or not step.exists():
            QMessageBox.warning(self, "CFD Studio", "Die STEP-Datei der Baugruppe fehlt im Projektordner.")
            return False
        select = [{"key": k, "name": self.geo.body(k).name, "bounds": list(self.geo.body(k).bounds)} for k in keys]
        symmetry = tuple(self.geo.symmetry) if self.geo.symmetry else None
        work = new_work_dir(run_dir)

        def job(r, on_line):
            def say(text):
                on_line(str(text) + "\n")

            def temps(mesh):
                return node_temperatures(mesh, run_dir, body_region, say=say)

            return run_study(step, select, symmetry, settings, work, r, temps, say=say, images=False)

        self._fem_work_pending = work
        self.log.appendPlainText(f"Festigkeitsrechnung nach {name}: {settings.describe()}")
        self.stage_changed.emit("Festigkeitsrechnung läuft …")
        self._start("fem", job, runner)
        return True

    def _fem_finished(self, result) -> None:
        """Aus ``_on_finished``: Bilder im GUI-Thread speichern (Offscreen-Grafik), dann anzeigen."""
        from PySide6.QtGui import QGuiApplication

        from cfd_studio.fem.images import save_images

        work = self._fem_work_pending
        self._end("Festigkeitsrechnung fertig")
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            save_images(work)
        except Exception as exc:  # noqa: BLE001 – Ergebnis ist da, nur die Bilder fehlen
            self.log.appendPlainText(f"Hinweis: Ergebnisbilder konnten nicht gespeichert werden ({exc}).")
        finally:
            QGuiApplication.restoreOverrideCursor()
        self._refresh_tree()
        self.show_fem(work)

    # ------------------------------------------------------------------ Anzeige
    def show_fem(self, work: Path) -> bool:
        from PySide6.QtGui import QGuiApplication

        from cfd_studio.fem.images import FemView, fit_rows, result_rows

        work = Path(work)
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            view = FemView(work)
        except Exception as exc:  # noqa: BLE001
            QGuiApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "CFD Studio", f"Festigkeitsergebnis nicht lesbar:\n{exc}")
            return False
        QGuiApplication.restoreOverrideCursor()
        self.fem_work, self.fem_view = work, view
        s = view.summary
        rows = result_rows(s)
        self.fem_table.setRowCount(len(rows))
        from PySide6.QtGui import QBrush, QColor

        for r, row in enumerate(rows):
            for c, text in enumerate(row):
                it = QTableWidgetItem(text)
                if c == 6 and text not in ("∞", ""):
                    v = float(text)
                    it.setForeground(QBrush(QColor("#b3261e" if v < 1.0 else "#9a6700" if v < 1.5 else "#1a7f37")))
                self.fem_table.setItem(r, c, it)
        fits = fit_rows(s)
        self.fem_fits.setText("<b>Passungen und Kontakte:</b><br>" + "<br>".join(fits) if fits else "")
        st = s.get("settings") or {}
        run = work.parent.parent.name
        worst = min(s["bodies"].items(), key=lambda kv: kv[1].get("safety", 1e9)) if s.get("bodies") else None
        def de(n):
            return f"{int(n):,}".replace(",", ".")

        parts = [f"<b>Festigkeit nach {run}</b> ({work.name}): {de(s.get('n_nodes', 0))} Knoten, "
                 f"{de(s.get('n_elements', 0))} Elemente, Elementgröße {st.get('size_mm', 0):g} mm"]
        if worst:
            d = worst[1]
            if "sigma_at_safety" in d:      # neuere Auswertung: Stelle der kleinsten Sicherheit
                where = "in der Wärmeeinflusszone einer Schweißnaht" if d.get("safety_in_haz") else "dort"
                parts.append(f"Kleinste Sicherheit: {d.get('name', worst[0])} {d['safety']:.2f} "
                             f"({d['sigma_at_safety']:.0f} MPa {where}, Dehngrenze {d['yield_at_safety']:.0f} MPa; "
                             f"Spannungsspitze {d['sigma_max']:.0f} MPa bei {d['t_at_sigma_max']:.0f} °C)")
            else:
                parts.append(f"Kleinste Sicherheit: {d.get('name', worst[0])} {d['safety']:.2f} "
                             f"(Spitze {d['sigma_max']:.0f} MPa bei {d['t_at_sigma_max']:.0f} °C)")
        if s.get("straightened"):
            parts.append(f"{s['straightened']} Elemente an dünnen Stellen mit geraden Kanten.")
        self.fem_label.setText("<br>".join(parts))
        self.fem_mirror.setVisible(bool(view.symmetry))
        self.fem_axis.blockSignals(True)
        self.fem_axis.setCurrentIndex(view.long_axis)
        self.fem_axis.blockSignals(False)
        ax, pos = view.peak_section()
        span = view.hi[ax] - view.lo[ax]
        self.fem_pos.blockSignals(True)
        self.fem_pos.setValue(int(round(1000 * (pos - view.lo[ax]) / span)) if span > 0 else 500)
        self.fem_pos.blockSignals(False)
        self._fem_controls(True)
        self._select_center_tab("Festigkeit")
        self._fem_redraw()
        self.stage_changed.emit(f"Festigkeit {run}/{work.name}")
        return True

    def _fem_section(self):
        v = self.fem_view
        if v is None or not self.fem_section.isChecked():
            return None
        ax = int(self.fem_axis.currentData())
        return ax, float(v.lo[ax] + self.fem_pos.value() / 1000.0 * (v.hi[ax] - v.lo[ax]))

    def _fem_pos_text(self) -> None:
        v = self.fem_view
        if v is None:
            return
        ax = int(self.fem_axis.currentData())
        pos = v.lo[ax] + self.fem_pos.value() / 1000.0 * (v.hi[ax] - v.lo[ax])
        self.fem_pos_label.setText(f"{'xyz'[ax]} = {pos:.0f} mm")

    def _fem_redraw(self) -> None:
        v = self.fem_view
        if v is None:
            return
        self._fem_pos_text()
        for wdg in (self.fem_axis, self.fem_pos, self.fem_pos_label):
            wdg.setEnabled(self.fem_section.isChecked())
        key = self.fem_quantity.currentData()
        sec = self._fem_section()
        scene = v.scene(key, section=sec, mirror=self.fem_mirror.isChecked() and bool(v.symmetry))
        title = f"Festigkeit – {self.fem_quantity.currentText()}"
        self.view3d._keep_camera = False
        self.view3d._user_camera = False
        self.view3d.features = None
        self.view3d.show_scene(scene, title)
        self.view3d.set_caption(title)

    def export_fem_paraview(self) -> Path | None:
        """Angezeigtes Festigkeitsergebnis für ParaView speichern und den Ordner öffnen."""
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices, QGuiApplication

        from cfd_studio.fem.export import export_paraview

        if self.fem_work is None:
            QMessageBox.information(self, "CFD Studio", "Bitte zuerst ein Festigkeitsergebnis öffnen.")
            return None
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            vtm = export_paraview(self.fem_work)
        except Exception as exc:  # noqa: BLE001
            QGuiApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "CFD Studio", f"Export für ParaView nicht möglich:\n{exc}")
            return None
        QGuiApplication.restoreOverrideCursor()
        self.log.appendPlainText(f"Für ParaView gespeichert: {vtm} (in ParaView mit „File > Open“ öffnen)")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(vtm.parent)))
        return vtm

    def open_fem_folder(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        if self.fem_work is not None:
            folder = self.fem_work / "bilder"
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder if folder.exists() else self.fem_work)))
