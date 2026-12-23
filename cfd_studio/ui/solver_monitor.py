"""Rechenmonitor wie das Solver-Fenster in SolidWorks Flow: Ziele, Verlauf, Residuen und Info.

Das Fenster zeigt nur, was die Rechnung wirklich liefert. Fortschritt steht nur bei Zielen, die als
Konvergenzkriterium gelten; eine Restzeit wird nicht geschätzt."""

from __future__ import annotations

import time

from PySide6.QtCharts import QChart, QChartView, QLineSeries, QValueAxis
from PySide6.QtCore import QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QProgressBar, QPushButton,
    QStackedWidget, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from cfd_studio.postprocessing.live import _clock
from cfd_studio.ui.icons import icon
from cfd_studio.ui.residual_plot import ResidualPlot
from cfd_studio.ui.theme import FOCUS, SEL, style_chart
from cfd_studio.ui.widgets import info_label

COLUMNS = ("Ziel", "Wert", "Mittel", "Min", "Max", "Stand")


def goal_progress(goal: dict) -> int | None:
    """Fortschritt eines Ziels in %: Toleranz zu jetziger Schwankung. ``None`` ohne Konvergenzkriterium oder
    solange das Analysefenster noch läuft."""
    if not goal.get("convergence"):
        return None
    if goal.get("converged"):
        return 100
    var, tol = goal.get("variation"), goal.get("tolerance")
    if var is None or not tol:
        return None
    return 99 if var <= tol else min(99, int(100 * tol / var))       # 100 % erst, wenn der Löser es so wertet


def _number(value) -> str:
    return "–" if value is None else f"{value:.4g}"


class GoalPlot(QChartView):
    """Verlauf eines Ziels über der Iteration."""

    def __init__(self, parent=None):
        self.chart_ = QChart()
        super().__init__(self.chart_, parent)
        self.setRenderHint(QPainter.Antialiasing)
        self.chart_.legend().hide()
        self.x_axis, self.y_axis = QValueAxis(), QValueAxis()
        self.x_axis.setTitleText("Iteration")
        self.x_axis.setLabelFormat("%d")
        self.y_axis.setLabelFormat("%.4g")
        self.chart_.addAxis(self.x_axis, Qt.AlignBottom)
        self.chart_.addAxis(self.y_axis, Qt.AlignLeft)
        style_chart(self.chart_, (self.x_axis, self.y_axis))
        self.line = QLineSeries()
        pen = QPen(QColor(FOCUS))
        pen.setWidthF(1.8)
        self.line.setPen(pen)
        self.chart_.addSeries(self.line)
        self.line.attachAxis(self.x_axis)
        self.line.attachAxis(self.y_axis)

    def show_goal(self, goal: dict | None) -> None:
        its, vals = (goal or {}).get("history") or ([], [])
        self.line.replace([QPointF(float(i), float(v)) for i, v in zip(its, vals)])
        self.chart_.setTitle(f"{goal['name']} [{goal.get('unit') or '-'}]" if goal else "")
        if not len(vals):
            return
        lo, hi = min(vals), max(vals)
        pad = 0.05 * (hi - lo) or abs(hi) * 0.05 or 1.0
        self.x_axis.setRange(min(its), max(max(its), min(its) + 1))
        self.y_axis.setRange(lo - pad, hi + pad)


class SolverMonitor(QWidget):
    """Inhalt des Monitor-Docks. Der Besitzer ruft ``start``, ``set_goals``, ``set_residuals``, ``finish``."""

    cancel_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(420)          # Zielname bleibt lesbar, Tabelle ohne Querrollen
        self.goals: list[dict] = []
        self._t0: float | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        self.status = QLabel("Keine Rechnung aktiv")
        self.status.setStyleSheet("font-weight: 600;")
        self.status.setWordWrap(True)
        self.cancel_btn = QPushButton("Abbrechen")
        self.cancel_btn.setIcon(icon("stop"))
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(lambda: self.cancel_requested.emit())
        top.addWidget(self.status, 1)
        top.addWidget(self.cancel_btn)
        lay.addLayout(top)

        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(QHeaderView.ResizeToContents)
        head.setSectionResizeMode(0, QHeaderView.Stretch)
        head.setMinimumSectionSize(50)
        self.table.cellDoubleClicked.connect(lambda r, _c: self._open_history(r))
        self.no_goals = info_label("")
        self.no_goals.setAlignment(Qt.AlignTop)
        self.no_goals.setMargin(8)
        self.goal_stack = QStackedWidget()
        self.goal_stack.addWidget(self.no_goals)
        self.goal_stack.addWidget(self.table)
        self.tabs.addTab(self.goal_stack, "Ziele")

        page = QWidget()
        pl = QVBoxLayout(page)
        pl.setContentsMargins(2, 4, 2, 2)
        self.goal_choice = QComboBox()
        self.goal_choice.setAccessibleName("Ziel für den Verlauf")
        self.goal_choice.currentIndexChanged.connect(self._plot_goal)
        self.goal_plot = GoalPlot()
        pl.addWidget(self.goal_choice)
        pl.addWidget(self.goal_plot, 1)
        self.tabs.addTab(page, "Verlauf")

        self.residual_plot = ResidualPlot()
        self.tabs.addTab(self.residual_plot, "Residuen")

        info = QWidget()
        form = QFormLayout(info)
        self.info: dict[str, QLabel] = {}
        for key, label in (("run", "Lauf"), ("solver", "Löser"), ("iteration", "Iteration"),
                           ("elapsed", "Laufzeit"), ("cells", "Zellen"), ("cores", "Kerne")):
            self.info[key] = QLabel("–")
            self.info[key].setTextInteractionFlags(Qt.TextSelectableByMouse)
            form.addRow(label, self.info[key])
        self.tabs.addTab(info, "Info")
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._set_goal_hint(True)

    # ------------------------------------------------------------------ Ablauf
    def running(self) -> bool:
        return self._t0 is not None

    def start(self, run: str, solver: str = "", cells: int | None = None, cores: int | None = None,
              has_goals: bool = True, title: str = "Rechnung läuft") -> None:
        """Neue Rechnung: alles leeren. ``has_goals=False``: diese Rechnung verfolgt keine Ziele."""
        self.goals = []
        self.table.setRowCount(0)
        self.goal_choice.clear()
        self.goal_plot.show_goal(None)
        self.residual_plot.clear()
        self._set_goal_hint(has_goals)
        self.goal_stack.setCurrentWidget(self.no_goals)
        self.status.setText(title)
        for key, value in (("run", run), ("solver", solver), ("iteration", ""), ("elapsed", ""),
                           ("cells", f"{cells:,}".replace(",", ".") if cells else ""),
                           ("cores", str(cores) if cores else "")):
            self.info[key].setText(value or "–")
        self.tabs.setCurrentIndex(0 if has_goals else 2)
        self.cancel_btn.setEnabled(True)
        self._t0 = time.monotonic()
        self._tick()
        self._timer.start()

    def finish(self, text: str) -> None:
        """Rechnung beendet: letzter Stand bleibt stehen."""
        if self._t0 is None:
            return
        self._tick()
        self._timer.stop()
        self._t0 = None
        self.cancel_btn.setEnabled(False)
        self.status.setText(text)

    def _tick(self) -> None:
        if self._t0 is not None:
            self.info["elapsed"].setText(_clock(time.monotonic() - self._t0))

    def _set_goal_hint(self, has_goals: bool) -> None:
        self.no_goals.setText("Die Ziele erscheinen mit dem ersten Zwischenstand." if has_goals else
                              "Diese Rechnung verfolgt keine Ziele. Sie endet nach den Residuen, dem stabilen "
                              "Druckverlust oder an der Iterationsgrenze.")

    # ------------------------------------------------------------------- Daten
    def set_goals(self, goals: list[dict]) -> None:
        if not goals:
            return
        self.goals = list(goals)
        self.goal_stack.setCurrentWidget(self.table)
        row = self.table.currentRow()
        self.table.setRowCount(len(goals))
        for r, g in enumerate(goals):
            unit = g.get("unit") or ""
            texts = [g["name"], f"{_number(g.get('value'))} {unit}".strip()] + [
                _number(g.get(k)) for k in ("mean", "min", "max")]
            for c, text in enumerate(texts):
                it = QTableWidgetItem(text)
                it.setToolTip(g["name"] if c == 0 else "Mittel, Min und Max gelten im Analysefenster")
                if c:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(r, c, it)
            self._set_progress(r, goal_progress(g))
        self.table.resizeRowsToContents()                    # lange Zielnamen umbrechen
        if row >= 0:
            self.table.selectRow(min(row, len(goals) - 1))
        names = [g["name"] for g in goals]
        if names != [self.goal_choice.itemText(i) for i in range(self.goal_choice.count())]:
            old = self.goal_choice.currentText()
            self.goal_choice.blockSignals(True)
            self.goal_choice.clear()
            self.goal_choice.addItems(names)
            self.goal_choice.setCurrentIndex(max(0, self.goal_choice.findText(old)))
            self.goal_choice.blockSignals(False)
        self._plot_goal()
        self._set_iterations({g.get("fluid") or "": g["history"][0][-1] for g in goals
                              if not g.get("equation") and g.get("history") and len(g["history"][0])})

    def _set_progress(self, row: int, value: int | None) -> None:
        col = len(COLUMNS) - 1
        if value is None:
            self.table.removeCellWidget(row, col)
            it = QTableWidgetItem("–")
            it.setTextAlignment(Qt.AlignCenter)
            it.setToolTip("Kein Konvergenzkriterium oder das Analysefenster läuft noch")
            self.table.setItem(row, col, it)
            return
        bar = self.table.cellWidget(row, col)
        if bar is None:
            self.table.setItem(row, col, QTableWidgetItem(""))
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setMinimumWidth(56)
            bar.setStyleSheet(f"QProgressBar::chunk {{ background: {SEL}; }}")     # Zahl auf dem Balken lesbar
            bar.setToolTip("Toleranz im Verhältnis zur jetzigen Schwankung; 100 % = Ziel erreicht")
            self.table.setCellWidget(row, col, bar)
        bar.setValue(value)

    def set_residuals(self, residuals: dict) -> None:
        """Einzelfluid: Feld → Werte je Iteration."""
        self.residual_plot.update_residuals(residuals)
        n = max((len(v) for v in residuals.values()), default=0)
        if n:
            self._set_iterations({"": n})

    def set_region_residuals(self, history: dict) -> None:
        """Baugruppe: je Fluid ``{"residuals": {Feld: Werte}}`` (``live.live_convergence``)."""
        data = {f"{name} ({fluid})": vals for fluid, h in history.items()
                for name, vals in h.get("residuals", {}).items() if len(vals)}
        if data:
            self.residual_plot.update_residuals(data)

    def _set_iterations(self, per_fluid: dict) -> None:
        if not per_fluid:
            return
        values = set(per_fluid.values())
        self.info["iteration"].setText(f"{max(values):g}" if len(values) == 1 else
                                       ", ".join(f"{f} {v:g}" for f, v in per_fluid.items()))

    def _plot_goal(self, *_args) -> None:
        i = self.goal_choice.currentIndex()
        self.goal_plot.show_goal(self.goals[i] if 0 <= i < len(self.goals) else None)

    def _open_history(self, row: int) -> None:
        self.goal_choice.setCurrentIndex(row)
        self.tabs.setCurrentIndex(1)
