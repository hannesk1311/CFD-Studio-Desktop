"""Ergebnistabelle mit Abnahmeprüfung."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QSlider, QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)

from cfd_studio.core.units import convert_text
from cfd_studio.core.validation_manager import ValidationReport
from cfd_studio.postprocessing.case_results import GeneralResults, energy_rows
from cfd_studio.postprocessing.series_plots import plot_curve, plot_study
from cfd_studio.ui import icons

try:  # Diagramm nur, wenn matplotlib/pyvista vorhanden sind
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
    from matplotlib.figure import Figure
except ImportError:  # pragma: no cover
    FigureCanvasQTAgg = None

OK_COLOR = QColor("#1e7b34")
CHECK_LABELS = {
    "convergence": "Konvergenz",
    "mass_balance": "Massenbilanz",
    "pressure_gradient": "Druckverlust",
    "developed_flow": "Ausgebildete Strömung",
    "mesh_quality": "Netzqualität",
    "bend_loss": "Bogenverlust",
    "compressibility": "Kompressibilität",
    "energy_balance": "Energiebilanz",
}
FAIL_COLOR = QColor("#b3261e")


def _status_item(ok: bool, text: str) -> QTableWidgetItem:
    """Tabellenzelle mit Statussymbol (Haken/Kreuz) statt eines Zeichens im Text."""
    item = QTableWidgetItem(text)
    item.setIcon(icons.status_icon(ok))
    item.setData(Qt.UserRole, "ok" if ok else "fail")
    return item


class ResultsPanel(QWidget):
    report_requested = Signal()
    images_requested = Signal()
    pump_requested = Signal()
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.summary = QLabel("Noch keine Ergebnisse. Berechnung über „Berechnung → Starten“.")
        self.summary.setWordWrap(True)
        top.addWidget(self.summary, 1)
        self.report_btn = QPushButton("Bericht als PDF …")
        self.report_btn.setEnabled(False)
        self.report_btn.clicked.connect(self.report_requested)
        top.addWidget(self.report_btn)
        self.images_btn = QPushButton("Bilder für den Bericht …")
        self.images_btn.setToolTip("Mit „Für Bericht festhalten“ (unter der 3D-Ansicht) gespeicherte Standbilder "
                                   "ordnen, beschriften, löschen")
        self.images_btn.clicked.connect(self.images_requested)
        top.addWidget(self.images_btn)
        self.csv_btn = QPushButton("Tabelle als CSV …")
        self.csv_btn.setEnabled(False)
        self.csv_btn.setToolTip("Tabelle bzw. Daten des offenen Diagramms für Excel speichern (Semikolon-getrennt)")
        self.csv_btn.clicked.connect(lambda: self.export_csv())
        top.addWidget(self.csv_btn)
        self.pump_btn = QPushButton("Pumpenkennlinie …")
        self.pump_btn.setToolTip("Datenblatt-Kennlinie der Pumpe eingeben → Betriebspunkt")
        self.pump_btn.clicked.connect(self.pump_requested)
        self.pump_btn.hide()
        top.addWidget(self.pump_btn)
        layout.addLayout(top)

        self.cards = QHBoxLayout()
        self.cards.setSpacing(8)
        layout.addLayout(self.cards)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 4, 0, 0)
        self.tabs.addTab(page, "Kennwerte")

        self.values = QTableWidget(0, 2)
        self.values.setHorizontalHeaderLabels(["Größe", "Wert"])
        self.values.verticalHeader().setVisible(False)
        self.values.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.values.horizontalHeader().setStretchLastSection(True)
        self.values.setEditTriggers(QTableWidget.NoEditTriggers)
        page_layout.addWidget(self.values, 3)

        self.checks = QTableWidget(0, 2)
        self.checks.setHorizontalHeaderLabels(["Prüfung", "Ergebnis"])
        self.checks.verticalHeader().setVisible(False)
        self.checks.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.checks.horizontalHeader().setStretchLastSection(True)
        self.checks.setEditTriggers(QTableWidget.NoEditTriggers)
        page_layout.addWidget(self.checks, 2)

        profile_page = QWidget()
        pl = QVBoxLayout(profile_page)
        pl.setContentsMargins(0, 4, 0, 0)
        self.profile_note = QLabel()
        self.profile_note.setWordWrap(True)
        self.profile_note.setStyleSheet("color: palette(mid);")
        pl.addWidget(self.profile_note)
        if FigureCanvasQTAgg is not None:
            self.figure = Figure(figsize=(6, 4), dpi=100)
            self.canvas = FigureCanvasQTAgg(self.figure)
            pl.addWidget(self.canvas, 1)
        else:
            self.figure = self.canvas = None
        self.tabs.addTab(profile_page, "Verlauf entlang der Strömung")

        # Reiter 3: Profil quer zur Strömung an wählbarer Stelle
        section_page = QWidget()
        sl = QVBoxLayout(section_page)
        sl.setContentsMargins(0, 4, 0, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel("Lage entlang des Strömungswegs"))
        self.section_pos = QSlider(Qt.Horizontal)
        self.section_pos.setRange(2, 98)
        self.section_pos.setValue(50)
        self.section_pos_label = QLabel("50 %")
        row.addWidget(self.section_pos, 1)
        row.addWidget(self.section_pos_label)
        sl.addLayout(row)
        self.section_note = QLabel()
        self.section_note.setWordWrap(True)
        self.section_note.setStyleSheet("color: palette(mid);")
        sl.addWidget(self.section_note)
        if FigureCanvasQTAgg is not None:
            self.section_figure = Figure(figsize=(6, 4), dpi=100)
            self.section_canvas = FigureCanvasQTAgg(self.section_figure)
            sl.addWidget(self.section_canvas, 1)
        else:
            self.section_figure = self.section_canvas = None
        self.tabs.addTab(section_page, "Profil im Querschnitt")
        self.section_pos.valueChanged.connect(lambda v: self.section_pos_label.setText(f"{v} %"))
        self.section_pos.sliderReleased.connect(self._update_section)
        self.section_pos.valueChanged.connect(
            lambda: None if self.section_pos.isSliderDown() else self._update_section())
        self._data = None          # geladenes Ergebnis (für Profile wiederverwendet)
        self._profile_data = None  # zuletzt gezeichnete Diagrammdaten (für den CSV-Export)
        self._section_data = None
        self.tabs.currentChanged.connect(self._on_tab)
        self._last_dir = Path.home()
        self._case: tuple[Path, float] | None = None
        self._profile_for: Path | None = None

    # ------------------------------------------------------------- Kacheln
    def _set_cards(self, cards: list[tuple[str, str]]) -> None:
        while self.cards.count():
            item = self.cards.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for label, value in cards:
            frame = QFrame()
            frame.setFrameShape(QFrame.StyledPanel)
            frame.setStyleSheet("QFrame { border: 1px solid palette(mid); border-radius: 6px; }"
                                "QLabel { border: none; }")
            v = QVBoxLayout(frame)
            v.setContentsMargins(10, 6, 10, 6)
            big = QLabel(convert_text(value))
            big.setStyleSheet("font-size: 16pt; font-weight: 600;")
            small = QLabel(label)
            small.setStyleSheet("color: palette(mid);")
            v.addWidget(big)
            v.addWidget(small)
            self.cards.addWidget(frame)
        self.cards.addStretch()

    @staticmethod
    def _cards(report: ValidationReport) -> list[tuple[str, str]]:
        r = report.results
        cards = [("Druckverlust (Totaldruck)", f"{r.pressure_drop_total:.4g} Pa"),
                 ("Volumenstrom", f"{r.flow_rate_inlet * 6e4:.4g} l/min")]
        if isinstance(r, GeneralResults):
            cards.append(("Verlustbeiwert ζ", f"{r.zeta_total:.3g}"))
        else:
            cards.append(("Abweichung zur Theorie", f"{r.gradient_deviation:+.1%}"))
        e = report.energy
        if e:
            q = e["heat_flow"]
            cards.append(("Austrittstemperatur", f"{e['outlet_temperature']:.1f} °C"))
            from cfd_studio.physics.thermal import ThermalSettings

            if e.get("thermal") and not ThermalSettings.from_dict(e["thermal"]).transfers_heat:
                cards.append(("Mischtemperatur Einlässe", f"{e['inlet_temperature']:.1f} °C"))
            else:
                cards.append(("Wärmestrom", f"{q / 1000:.3g} kW" if abs(q) >= 1000 else f"{q:.3g} W"))
        return cards

    # ------------------------------------------------------------- Verlauf
    def set_case(self, case_dir: Path | None, density: float = 1000.0) -> None:
        """Lauf für das Verlaufsdiagramm (wird erst beim Öffnen des Reiters berechnet)."""
        self.tabs.setTabText(1, "Verlauf entlang der Strömung")
        self.pump_btn.hide()
        self._case = (Path(case_dir), density) if case_dir else None
        self._profile_for = None
        self._data = None
        self._profile_data = self._section_data = None
        self.tabs.setTabEnabled(2, case_dir is not None)
        if self.section_figure is not None:
            self.section_figure.clear()
            self.section_canvas.draw_idle()
        self.section_note.setText("")
        if self.figure is not None:
            self.figure.clear()
            self.canvas.draw_idle()
        self.profile_note.setText("" if case_dir else "Kein Lauf ausgewählt.")
        if self.tabs.currentIndex() == 1:
            self._update_profile()
        elif self.tabs.currentIndex() == 2:
            self._update_section()

    def _on_tab(self, index: int) -> None:
        if index == 1:
            self._update_profile()
        elif index == 2:
            self._update_section()

    def _result_data(self):
        """Ergebnis des gewählten Laufs (einmal geladen, für beide Diagramme)."""
        from cfd_studio.postprocessing import visualization as vis

        if self._data is None and self._case is not None:
            self._data = vis.load_case_result(*self._case)
        return self._data

    def _update_section(self) -> None:
        if self._case is None or self.section_figure is None:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            from cfd_studio.postprocessing import visualization as vis

            prof = vis.section_profile(self._result_data(), self.section_pos.value() / 100.0)
            self._section_data = prof
            vis.plot_section_profile(prof, self.section_figure)
            self.section_canvas.draw_idle()
            self.section_note.setText(
                "Werte entlang zweier Linien quer durch den Querschnitt (Mitte = Flächenschwerpunkt). "
                "Laminar ergibt sich eine Parabel, turbulent ein flaches Profil; im Bogen verschiebt sich "
                "das Maximum, und der Druck steigt zur Außenseite.")
        except Exception as exc:  # noqa: BLE001
            self.section_note.setText(f"Profil nicht verfügbar: {exc}")
        finally:
            QApplication.restoreOverrideCursor()

    def _update_profile(self) -> None:
        if self._case is None or self.figure is None or self._profile_for == self._case[0]:
            return
        case_dir, density = self._case
        self.profile_note.setText("Verlauf wird berechnet …")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            from cfd_studio.postprocessing import visualization as vis

            data = self._result_data()
            profile = vis.flow_profile(data, density)
            self._profile_data = profile
            vis.plot_profile(profile, self.figure)
            self.canvas.draw_idle()
            self._profile_for = case_dir
            self.profile_note.setText(
                "Mittelwerte entlang von Stromlinien ab dem Einlass. Ein steiler Abfall des Totaldrucks zeigt, "
                "wo im Bauteil die Verluste entstehen (z. B. Abzweig, Umlenkung, Querschnittssprung)."
                + (" Temperatur: Mittel entlang der Stromlinien (nicht massenstromgewichtet)."
                   if profile.temperature is not None else ""))
        except Exception as exc:  # noqa: BLE001 – Fehler gehören in die Anzeige
            self.profile_note.setText(f"Verlauf nicht verfügbar: {exc}")
        finally:
            QApplication.restoreOverrideCursor()

    def clear(self) -> None:
        self.csv_btn.setEnabled(False)
        self.values.setRowCount(0)
        self.checks.setRowCount(0)
        self._set_cards([])
        self.summary.setText("Berechnung läuft …")
        self.report_btn.setEnabled(False)

    def show_report(self, report: ValidationReport, run_name: str = "") -> None:
        r = report.results
        if r is None:
            self.summary.setText("Berechnung wurde wegen physikalischer Fehler nicht gestartet.")
            return
        rows = self._general_rows(r, report) if isinstance(r, GeneralResults) else self._pipe_rows(r, report)
        rows = list(rows) + self._goal_rows(run_name)
        self._fill(rows, report, run_name)

    def _goal_rows(self, run_name: str = "") -> list[tuple[str, str]]:
        """Zielgrößen des angezeigten Laufs (zielgroessen.json im Laufordner)."""
        import json

        if not self._case or (run_name and Path(self._case[0]).name != run_name):
            return []
        try:
            goals = json.loads((Path(self._case[0]) / "zielgroessen.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        rows = []
        for g in goals:
            v = g.get("mean") if g.get("mean") is not None else g.get("value")
            if v is None:
                continue
            var = g.get("variation")
            mark = "" if not g.get("convergence") else (" – konvergiert" if g.get("converged") else " – nicht konvergiert")
            rows.append((f"Zielgröße {g['name']} ({g['label']}){mark}",
                         f"{v:.4g} {g['unit']}" + (f" · Schwankung {var * 100:.2f} %" if var is not None else "")))
        return rows

    def show_comparison(self, runs) -> None:
        """Übersicht aller Läufe des Projekts."""
        self.report_btn.setEnabled(False)
        self.summary.setText(f"<b>Vergleich der Läufe</b> ({len(runs)}) – Lauf im Projektbaum anklicken "
                             "für Details.")
        thermal = any(s.heat_flow is not None for s in runs)
        headers = ["Lauf", "Fluid", "Einlass", "Zellen", "Volumenstrom", "Δp Totaldruck", "ζ"]
        if thermal:
            headers += ["T Austritt", "Wärmestrom"]
        headers.append("Prüfungen")
        self.values.clear()
        self.values.setColumnCount(len(headers))
        self.values.setHorizontalHeaderLabels(headers)
        self.values.setRowCount(len(runs))
        fmt = lambda v, f: "–" if v is None else f(v)  # noqa: E731
        for row, s in enumerate(runs):
            cells = [s.name + (f" – {s.note}" if getattr(s, "note", "") else ""), s.fluid, s.inlet,
                     fmt(s.cells, lambda n: f"{n:,}".replace(",", ".")),
                     fmt(s.flow_rate, lambda q: f"{q * 6e4:.4g} l/min"),
                     fmt(s.pressure_drop, lambda p: f"{p:.4g} Pa"), fmt(s.zeta, lambda z: f"{z:.4g}")]
            if thermal:
                cells += [fmt(s.outlet_temperature, lambda v: f"{v:.2f} °C"),
                          fmt(s.heat_flow, lambda q: f"{q:.4g} W")]
            cells.append("–" if s.passed is None else ("bestanden" if s.passed else "nicht bestanden"))
            for col, text in enumerate(cells):
                item = QTableWidgetItem(convert_text(text))
                if col == len(cells) - 1 and s.passed is not None:
                    item.setForeground(OK_COLOR if s.passed else FAIL_COLOR)
                    item.setIcon(icons.status_icon(s.passed))
                    item.setData(Qt.UserRole, "ok" if s.passed else "fail")
                self.values.setItem(row, col, item)
        self.values.resizeColumnsToContents()
        self.checks.setRowCount(0)
        self._set_cards([])
        self.set_case(None)
        self.csv_btn.setEnabled(bool(runs))
        self._plot_comparison(runs)

    def _plot_comparison(self, runs) -> None:
        """Balkendiagramm der Läufe im zweiten Reiter."""
        self.tabs.setTabText(1, "Diagramm")
        if self.figure is None:
            return
        self.figure.clear()
        valid = [s for s in runs if s.pressure_drop is not None]
        if not valid:
            self.profile_note.setText("Keine auswertbaren Läufe.")
            self.canvas.draw_idle()
            return
        thermal = [s for s in valid if s.outlet_temperature is not None]
        names = [s.name.replace("run-", "") for s in valid]
        ax = self.figure.add_subplot(2 if thermal else 1, 1, 1)
        colors = ["#1e7b34" if s.passed else "#b3261e" if s.passed is False else "#777777" for s in valid]
        bars = ax.bar(range(len(valid)), [s.pressure_drop for s in valid], color=colors, width=0.6)
        ax.set_xlim(-0.8, max(len(valid), 4) - 0.2)
        ax.bar_label(bars, labels=[f"{s.pressure_drop:.4g}" for s in valid], fontsize=8)
        ax.set_ylabel("Δp Totaldruck [Pa]")
        ax.set_xticks(range(len(valid)), names, rotation=20, ha="right", fontsize=8)
        ax.grid(axis="y", alpha=0.3)
        ax.set_title("Druckverlust je Lauf (grün: Prüfungen bestanden)", fontsize=9)
        if thermal:
            ax2 = self.figure.add_subplot(2, 1, 2)
            idx = [valid.index(s) for s in thermal]
            b2 = ax2.bar(idx, [s.outlet_temperature for s in thermal], color="#c62828", width=0.6)
            ax2.set_xlim(-0.8, max(len(valid), 4) - 0.2)
            ax2.bar_label(b2, labels=[f"{s.outlet_temperature:.2f}" for s in thermal], fontsize=8)
            ax2.set_ylabel("T Austritt [°C]")
            ax2.set_xticks(range(len(valid)), names, rotation=20, ha="right", fontsize=8)
            ax2.grid(axis="y", alpha=0.3)
            lo = min(s.outlet_temperature for s in thermal)
            hi = max(s.outlet_temperature for s in thermal)
            ax2.set_ylim(lo - 0.2 * (hi - lo + 1), hi + 0.2 * (hi - lo + 1))
        self.figure.tight_layout()
        self.canvas.draw_idle()
        self.profile_note.setText("Vergleich aller Läufe des Projekts.")

    def show_exchanger(self, summary: dict, name: str = "") -> None:
        """Wärmetauscher: übertragene Wärme, Wirkungsgrad, Bereiche und Trennwand."""
        regions = summary.get("regions", {})
        flows = summary.get("regions_flow", {})
        q = summary.get("heat_flow")
        hot, cold = summary.get("hot"), summary.get("cold")
        cards = []
        if q is not None:
            cards.append(("Übertragene Wärme", f"{q / 1000:.3g} kW" if abs(q) >= 1000 else f"{q:.4g} W"))
        if summary.get("effectiveness") is not None:
            cards.append(("Wirkungsgrad ε", f"{summary['effectiveness']:.3f}"))
        for label, key in (("warm", hot), ("kalt", cold)):
            if key in regions:
                r = regions[key]
                cards.append((f"{key} ({label})", f"{r['inlet_temperature']:.1f} → {r['outlet_temperature']:.1f} °C"))
        self._set_cards(cards)
        rows = []
        for reg_name, r in regions.items():
            fl = flows.get(reg_name, {})
            rows += [
                (f"{reg_name}: Fluid / Volumenstrom", f"{fl.get('fluid', '–')} · "
                                                       f"{fl.get('flow_rate', 0) * 6e4:.4g} l/min · Re {fl.get('reynolds', 0):,.0f}"
                 .replace(",", ".")),
                (f"{reg_name}: Temperatur Ein → Aus", f"{r['inlet_temperature']:.2f} → {r['outlet_temperature']:.2f} °C"),
                (f"{reg_name}: Wärmestrom (+ aufgenommen)", f"{r['heat_flow']:.4g} W"),
                (f"{reg_name}: Wärmeübergang h (mittel)", f"{r['heat_transfer_coefficient']:.4g} W/(m²·K)"),
                (f"{reg_name}: Druckverlust", f"{fl.get('pressure_drop', 0):.4g} Pa"),
            ]
        for itf in summary.get("interfaces", []):
            rows += [(f"Trennwand {itf['region_a']} / {itf['region_b']}",
                      f"{itf['area_a'] * 1e4:.4g} / {itf['area_b'] * 1e4:.4g} cm², Wanddicke "
                      f"{itf['thickness'] * 1000:.3g} mm, λ = {summary.get('wall_conductivity', 0):g} W/(m·K)")]
        if summary.get("lmtd") is not None:
            rows.append(("Mittlere log. Temperaturdifferenz (Gegenstrom)", f"{summary['lmtd']:.3g} K"))
            rows.append(("k·A = Q / LMTD", f"{q / summary['lmtd']:.4g} W/K"))
        if summary.get("ntu") is not None:
            rows.append(("NTU", f"{summary['ntu']:.3g}"))
        self._reset_value_table()
        self.values.setRowCount(len(rows))
        for i, (k, v) in enumerate(rows):
            self.values.setItem(i, 0, QTableWidgetItem(k))
            self.values.setItem(i, 1, QTableWidgetItem(convert_text(v)))
        checks = []
        for reg_name, r in regions.items():
            err = abs(r.get("balance_error", 0.0))
            checks.append((f"Energiebilanz {reg_name}", err < 0.01, f"Fehler {err:.1e}"))
        for reg_name, fl in flows.items():
            checks.append((f"Strömung {reg_name}", bool(fl.get("passed")), f"Status {fl.get('status')}"))
        self.checks.setRowCount(len(checks))
        for i, (label, ok, msg) in enumerate(checks):
            self.checks.setItem(i, 0, QTableWidgetItem(label))
            item = _status_item(ok, convert_text(msg))
            item.setForeground(OK_COLOR if ok else FAIL_COLOR)
            self.checks.setItem(i, 1, item)
        self.report_btn.setEnabled(False)
        self.csv_btn.setEnabled(True)
        self.set_case(None)
        prefix = f"{name}: " if name else ""
        self.summary.setText(f"<b>{prefix}Wärmetauscher</b> – {len(regions)} Fluidbereiche, Energie gekoppelt "
                             "(Grafik zeigt alle Bereiche gemeinsam)")

    def show_curve(self, curve, name: str = "") -> None:
        """Anlagenkennlinie: Punkte, Potenzgesetz und Diagramm."""
        unit = {"velocity": "m/s", "flow_rate": "l/min", "mass_flow": "kg/s", "pressure": "Pa"}.get(
            curve.inlet_kind, "")
        factor = 6e4 if curve.inlet_kind == "flow_rate" else 1.0
        headers = ["Punkt", "Vorgabe", "Volumenstrom", "Δp Totaldruck", "ζ", "Status"]
        thermal = any(p.heat_flow is not None for p in curve.points)
        if thermal:
            headers[5:5] = ["T Austritt", "Wärmestrom"]
        self.values.clear()
        self.values.setColumnCount(len(headers))
        self.values.setHorizontalHeaderLabels(headers)
        self.values.setRowCount(len(curve.points))
        fmt = lambda v, f: "–" if v is None else f(v)  # noqa: E731
        for row, pt in enumerate(curve.points):
            cells = [pt.run_dir, f"{pt.inlet_value * factor:.4g} {unit}",
                     fmt(pt.flow_rate, lambda q: f"{q * 6e4:.4g} l/min"),
                     fmt(pt.pressure_drop, lambda v: f"{v:.4g} Pa"), fmt(pt.zeta, lambda z: f"{z:.4g}")]
            if thermal:
                cells += [fmt(pt.outlet_temperature, lambda v: f"{v:.2f} °C"),
                          fmt(pt.heat_flow, lambda v: f"{v:.4g} W")]
            cells.append(pt.status)
            for col, text in enumerate(cells):
                item = QTableWidgetItem(convert_text(text))
                if col == len(cells) - 1:
                    item.setForeground(OK_COLOR if pt.ok else FAIL_COLOR)
                self.values.setItem(row, col, item)
        self.values.resizeColumnsToContents()
        self.checks.setRowCount(1)
        self.checks.setItem(0, 0, QTableWidgetItem("Kennlinie"))
        ok = curve.exponent is not None and 0.9 <= curve.exponent <= 2.2
        item = _status_item(ok, curve.message)
        item.setForeground(OK_COLOR if ok else FAIL_COLOR)
        self.checks.setItem(0, 1, item)
        self.report_btn.setEnabled(False)
        self.csv_btn.setEnabled(True)
        self.set_case(None)
        cards = []
        if curve.exponent is not None:
            a_lmin = curve.coefficient * (1 / 6e4) ** curve.exponent   # Q in l/min
            cards = [("Kennlinie Δp = a·Q^b", f"b = {curve.exponent:.2f}"),
                     ("a (Q in l/min, Δp in Pa)", f"{a_lmin:.4g}"),
                     ("Punkte", f"{sum(p.ok for p in curve.points)}/{len(curve.points)}")]
        op = curve.operating_point()
        if op is not None:
            cards.append(("Betriebspunkt mit Pumpe" + (" – extrapoliert!" if curve.extrapolated(op[0]) else ""),
                          f"{op[0] * 3600:.3g} m³/h · {op[1]:.4g} Pa"))
        self._set_cards(cards)
        self._plot_curve(curve)
        self.pump_btn.show()
        prefix = f"{name}: " if name else ""
        self.summary.setText(f"<b>{prefix}Anlagenkennlinie</b> – Druckverlust über dem Volumenstrom")

    def _plot_curve(self, curve) -> None:
        self.tabs.setTabText(1, "Diagramm")
        if self.figure is None:
            return
        plot_curve(curve, self.figure)
        self.canvas.draw_idle()
        self.profile_note.setText("Punkte: Rechnungen auf demselben Netz; Linie: angepasstes Potenzgesetz.")

    def _plot_study(self, study) -> None:
        """Konvergenzdiagramm der Netzstudie im zweiten Reiter."""
        self.tabs.setTabText(1, "Diagramm")
        if self.figure is None:
            return
        plot_study(study, self.figure)
        self.canvas.draw_idle()
        self.profile_note.setText("Band = Unsicherheit: ± GCI um den extrapolierten Wert bzw. bei Oszillation die "
                                  "Schwankungsbreite der drei Netze. Netzunabhängig, wenn die Unsicherheit unter "
                                  "der Grenze bleibt (GCI < 5 %, Schwankung < ±2,5 %).")

    def export_csv(self, path: Path | None = None) -> Path | None:
        """Angezeigte Wertetabelle als CSV (UTF-8 mit BOM, Semikolon) speichern."""
        if path is None:
            name, _ = QFileDialog.getSaveFileName(self, "Tabelle speichern", str(self._last_dir / "ergebnisse.csv"),
                                                  "CSV-Datei (*.csv)")
            if not name:
                return None
            path = Path(name)
        import csv

        rows = self._diagram_rows()
        if rows is not None:   # Diagramm-Reiter offen: dessen Daten exportieren
            with open(path, "w", newline="", encoding="utf-8-sig") as fh:
                csv.writer(fh, delimiter=";").writerows(rows)
            self._last_dir = Path(path).parent
            return Path(path)
        cols = self.values.columnCount()
        header = [self.values.horizontalHeaderItem(c).text() for c in range(cols)]
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh, delimiter=";")
            w.writerow(header)
            for r in range(self.values.rowCount()):
                w.writerow([(self.values.item(r, c).text() if self.values.item(r, c) else "") for c in range(cols)])
            if self.checks.rowCount():
                w.writerow([])
                for r in range(self.checks.rowCount()):
                    w.writerow([self.checks.item(r, c).text() for c in range(2)])
        self._last_dir = Path(path).parent
        return Path(path)

    def _diagram_rows(self) -> list[list] | None:
        """Zeilen der Diagrammdaten des offenen Reiters (Dezimalkomma für deutsches Excel)."""
        num = lambda v: f"{v:.6g}".replace(".", ",")  # noqa: E731
        idx = self.tabs.currentIndex()
        if idx == 1 and self._profile_data is not None and self.tabs.tabText(1).startswith("Verlauf"):
            pr = self._profile_data
            head = ["Weglänge [m]", "p statisch [Pa]", "p total [Pa]", "|U| [m/s]"]
            temp = pr.temperature is not None
            rows = [head + (["T [°C]"] if temp else [])]
            for i in range(len(pr.s)):
                rows.append([num(pr.s[i]), num(pr.p_static[i]), num(pr.p_total[i]), num(pr.velocity[i])]
                            + ([num(pr.temperature[i])] if temp else []))
            return rows
        if idx == 2 and self._section_data is not None:
            rows = [[f"Querschnitt bei {self._section_data.frac:.0%} des Strömungswegs"]]
            for name, (r, vals) in self._section_data.lines.items():
                keys = list(vals)
                rows += [[], [name], ["Abstand [m]"] + keys]
                rows += [[num(r[i])] + [num(vals[k][i]) for k in keys] for i in range(len(r))]
            return rows
        return None

    def _reset_value_table(self) -> None:
        if self.values.columnCount() != 2:
            self.values.clear()
            self.values.setColumnCount(2)
            self.values.setHorizontalHeaderLabels(["Größe", "Wert"])
            self.values.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
            self.values.horizontalHeader().setStretchLastSection(True)

    def show_study(self, study, name: str = "") -> None:
        """Ergebnis einer Netzstudie (drei Netze, GCI) anzeigen."""
        rows = []
        for i, lv in enumerate(sorted(study.levels, key=lambda lv: lv.cells), 1):
            rows.append((f"Netz {i} (Faktor {lv.factor:g})",
                         f"{lv.cells:,} Zellen".replace(",", ".")
                         + f" · Δp = {lv.pressure_drop:.4g} Pa · ζ = {lv.zeta:.4g}"
                         + (f" · Q = {lv.heat_flow:.4g} W" if getattr(lv, "heat_flow", None) is not None else "")
                         + f" · {lv.status}"))
        if study.extrapolated is not None:
            rows.append(("Extrapolierter Druckverlust (Richardson)", f"{study.extrapolated:.4g} Pa"))
            rows.append(("Beobachtete Konvergenzordnung", f"{study.observed_order:.2f}"))
            rows.append(("GCI feinstes Netz", f"{study.gci_fine:.2%}"))
        elif study.uncertainty is not None:
            rows.append(("Unsicherheit (halbe Spannweite)", f"±{study.uncertainty:.2%}"))
        heat = getattr(study, "heat", None)
        if heat:
            if heat.get("extrapolated") is not None:
                rows.append(("Extrapolierter Wärmestrom (Richardson)", f"{heat['extrapolated']:.4g} W"))
                rows.append(("GCI Wärmestrom", f"{heat['gci_fine']:.2%}"))
            elif heat.get("uncertainty") is not None:
                rows.append(("Unsicherheit Wärmestrom (halbe Spannweite)", f"±{heat['uncertainty']:.2%}"))
        self._reset_value_table()
        self.values.setRowCount(len(rows))
        for i, (k, v) in enumerate(rows):
            self.values.setItem(i, 0, QTableWidgetItem(k))
            self.values.setItem(i, 1, QTableWidgetItem(convert_text(v)))
        from cfd_studio.core.step_workflow import TOL_STUDY_GCI, TOL_STUDY_OSC

        dp_ok = (study.uncertainty is not None and study.monotonic is not None
                 and study.uncertainty < (TOL_STUDY_GCI if study.monotonic else TOL_STUDY_OSC))
        entries = [("Netzunabhängigkeit Δp", dp_ok, study.message.split(" Wärmestrom:")[0])]
        if heat:
            entries.append(("Netzunabhängigkeit Q", bool(heat.get("passed")), heat.get("message", "")))
        self.checks.setRowCount(len(entries))
        for row, (label, ok, msg) in enumerate(entries):
            self.checks.setItem(row, 0, QTableWidgetItem(label))
            item = _status_item(ok, convert_text(msg))
            item.setForeground(OK_COLOR if ok else FAIL_COLOR)
            self.checks.setItem(row, 1, item)
        self.report_btn.setEnabled(False)
        self._set_cards([])
        self.set_case(None)
        self._plot_study(study)
        prefix = f"{name}: " if name else ""
        verdict = "Netzunabhängig" if study.passed else "Netzunabhängigkeit nicht nachgewiesen"
        self.summary.setText(f"<b>{prefix}Netzstudie – {verdict}</b>")

    @staticmethod
    def _general_rows(r: GeneralResults, report: ValidationReport) -> list[tuple[str, str]]:
        rows = [
            ("Reynolds-Zahl (Einlass)", f"{r.reynolds:,.0f}".replace(",", ".")),
            ("Bezugsdurchmesser Einlass", f"{r.reference_diameter * 1000:.4g} mm"),
            ("Volumenstrom Einlass", f"{r.flow_rate_inlet * 6e4:.4g} l/min"),
            ("Massenstrom", f"{r.mass_flow:.4g} kg/s"),
            ("Mittlere Geschwindigkeit Einlass", f"{r.mean_velocity_inlet:.4g} m/s"),
            ("Maximale Geschwindigkeit", f"{r.max_velocity:.4g} m/s"),
            ("Druckverlust (Totaldruck)", f"{r.pressure_drop_total:.4g} Pa"),
            ("Druckdifferenz (statisch)", f"{r.pressure_drop_static:.4g} Pa"),
            ("Hydraulische Verlustleistung P = Q·Δp_t", f"{r.flow_rate_inlet * r.pressure_drop_total:.4g} W"),
            ("Verlustbeiwert ζ (bez. Einlass)", f"{r.zeta_total:.4g}"),
            ("Massenbilanzfehler", f"{abs(r.mass_imbalance):.2e}"),
        ]
        if len(r.openings) > 2:   # Aufteilung nur bei mehreren Ein- oder Auslässen interessant
            for o in r.openings:
                kind = "Einlass" if o.role == "inlet" else "Auslass"
                rows.append((f"{kind} F{o.face}",
                             f"{o.flow_rate * 6e4:.4g} l/min ({o.share:.1%}) · {o.mean_velocity:.3g} m/s · "
                             f"p_t = {o.p_total:.4g} Pa"
                             + (f" · T = {o.temperature:.2f} °C" if o.temperature is not None else "")))
        if report.energy:
            rows += energy_rows(report.energy)
        if report.mesh:
            rows.append(("Netz", f"{report.mesh['cells']:,} Zellen".replace(",", ".")))
        rows += [
            ("Iterationen", str(report.iterations)),
            ("Rechenzeit", f"{report.wall_time_s:.0f} s mit {report.n_processes} Prozess(en)"),
        ]
        return rows

    @staticmethod
    def _pipe_rows(r, report: ValidationReport) -> list[tuple[str, str]]:
        return [
            ("Reynolds-Zahl", f"{r.reynolds:,.0f}".replace(",", ".")),
            ("Volumenstrom Einlass", f"{r.flow_rate_inlet * 6e4:.4g} l/min"),
            ("Massenstrom", f"{r.mass_flow:.4g} kg/s"),
            ("Mittlere Geschwindigkeit", f"{r.mean_velocity:.4g} m/s"),
            ("Maximale Geschwindigkeit", f"{r.max_velocity:.4g} m/s"),
            ("Druckverlust gesamt (Einlass – Auslass)", f"{r.pressure_drop_total:.4g} Pa"),
            ("Druckgradient ausgebildete Strömung", f"{r.pressure_gradient:.4g} Pa/m"),
            (f"Referenz ({r.reference_method})", f"{r.reference_gradient:.4g} Pa/m"),
            ("Abweichung zur Referenz", f"{r.gradient_deviation:+.2%}"),
            ("Reibungsbeiwert f (CFD / Referenz)", f"{r.friction_factor:.5f} / {r.reference_friction_factor:.5f}"),
            ("Massenbilanzfehler", f"{abs(r.mass_imbalance):.2e}"),
            ("Auswertebereich z", f"{r.developed_region[0]:.3g} … {r.developed_region[1]:.3g} m"),
            ("Iterationen", str(report.iterations)),
            ("Rechenzeit", f"{report.wall_time_s:.0f} s mit {report.n_processes} Prozess(en)"),
        ]

    def _fill(self, rows: list[tuple[str, str]], report: ValidationReport, run_name: str) -> None:
        self._reset_value_table()
        self._set_cards(self._cards(report))
        self.values.setRowCount(len(rows))
        for i, (k, v) in enumerate(rows):
            self.values.setItem(i, 0, QTableWidgetItem(k))
            self.values.setItem(i, 1, QTableWidgetItem(convert_text(v)))

        self.checks.setRowCount(len(report.checks))
        for i, c in enumerate(report.checks):
            self.checks.setItem(i, 0, QTableWidgetItem(CHECK_LABELS.get(c.name, c.name)))
            item = _status_item(c.passed, c.message)
            item.setForeground(OK_COLOR if c.passed else FAIL_COLOR)
            self.checks.setItem(i, 1, item)

        self.report_btn.setEnabled(True)
        self.csv_btn.setEnabled(True)
        verdict = "Alle Prüfungen bestanden" if report.passed else "Prüfungen NICHT bestanden"
        prefix = f"{run_name}: " if run_name else ""
        self.summary.setText(f"<b>{prefix}{verdict}</b>")
