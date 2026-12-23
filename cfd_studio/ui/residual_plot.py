"""Live-Residuenverlauf (logarithmisch)."""

from __future__ import annotations

import math

from PySide6.QtCharts import QChart, QChartView, QLegend, QLineSeries, QLogValueAxis, QValueAxis
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen

from cfd_studio.ui.theme import SERIES, style_chart

# Feste Farben je Feld, damit Kurven zwischen Läufen wiedererkennbar sind.
FIELD_COLORS = SERIES


class ResidualPlot(QChartView):
    def __init__(self, parent=None):
        self.chart_ = QChart()
        super().__init__(self.chart_, parent)
        self.setRenderHint(QPainter.Antialiasing)
        self.chart_.setTitle("Residuen")
        self.chart_.legend().setAlignment(Qt.AlignBottom)       # der Rechenmonitor ist schmal
        self.chart_.legend().setMarkerShape(QLegend.MarkerShapeFromSeries)
        self.x_axis = QValueAxis()
        self.x_axis.setTitleText("Iteration")
        self.x_axis.setLabelFormat("%d")
        self.y_axis = QLogValueAxis()
        self.y_axis.setTitleText("Anfangsresiduum")
        self.y_axis.setLabelFormat("%.0e")
        self.y_axis.setBase(10.0)
        self.chart_.addAxis(self.x_axis, Qt.AlignBottom)
        self.chart_.addAxis(self.y_axis, Qt.AlignLeft)
        style_chart(self.chart_, (self.x_axis, self.y_axis))
        self.series: dict[str, QLineSeries] = {}
        self.clear()

    def clear(self) -> None:
        for s in self.series.values():
            self.chart_.removeSeries(s)
        self.series = {}
        self._groups: list[str] = []
        self.x_axis.setRange(0, 10)
        self.x_axis.applyNiceNumbers()
        self.y_axis.setRange(1e-7, 1.0)

    def update_residuals(self, residuals: dict[str, list[float]]) -> None:
        max_len = 1
        positives: list[float] = []
        for name, values in residuals.items():
            series = self.series.get(name)
            if series is None:
                series = QLineSeries()
                series.setName(name)
                field, _, group = name.partition(" (")            # „p (abgas)“: Farbe nach Feld, Strich nach Fluid
                pen = QPen(QColor(FIELD_COLORS.get(field, "#555555")))
                groups = self._groups
                if group not in groups:
                    groups.append(group)
                pen.setStyle((Qt.SolidLine, Qt.DashLine, Qt.DotLine)[groups.index(group) % 3])
                pen.setWidthF(1.6)
                series.setPen(pen)
                self.chart_.addSeries(series)
                series.attachAxis(self.x_axis)
                series.attachAxis(self.y_axis)
                self.series[name] = series
            series.replace([QPointF(i + 1, max(v, 1e-12)) for i, v in enumerate(values)])
            max_len = max(max_len, len(values))
            positives += [v for v in values if v > 0]
        self.x_axis.setRange(0, max(10, max_len))
        self.x_axis.applyNiceNumbers()
        if positives:
            lo = 10.0 ** math.floor(math.log10(min(positives)))
            hi = 10.0 ** math.ceil(math.log10(max(positives)))
            self.y_axis.setRange(max(lo, 1e-12), max(hi, 10 * lo))
