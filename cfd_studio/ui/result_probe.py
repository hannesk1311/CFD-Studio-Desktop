"""Sonde wie in SolidWorks Flow: Werte unter dem Mauszeiger, ein Klick heftet sie an. Dazu Marken an Minimum
und Maximum und die Durchsichtigkeit der Modellhülle. Gehört zum Grafikfenster (``View3DPanel``)."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QSlider, QWidget

from cfd_studio.postprocessing.features import OUTLINE, _on_top
from cfd_studio.ui import theme

PIN, LOW, HIGH = "#d6336c", "#1f5fa8", "#c92a2a"
DEFAULT_KEYS = ("U_mag", "p_pa", "T")


def justification(renderer, point) -> str:
    """„right“, wenn die Stelle im rechten Viertel des Bildes liegt (sonst läuft der Text hinaus)."""
    renderer.SetWorldPoint(float(point[0]), float(point[1]), float(point[2]), 1.0)
    renderer.WorldToDisplay()
    return "right" if renderer.GetDisplayPoint()[0] > 0.75 * renderer.GetSize()[0] else "left"


def left_anchor(renderer, point, text: str) -> tuple[float, float, float]:
    """Anker um die Textbreite links von ``point``. VTK richtet nur den Text rechtsbündig aus, nicht den Kasten
    dahinter; deshalb wird die ganze Beschriftung versetzt."""
    renderer.SetWorldPoint(float(point[0]), float(point[1]), float(point[2]), 1.0)
    renderer.WorldToDisplay()
    x, y, z = renderer.GetDisplayPoint()
    renderer.SetDisplayPoint(x - 7.5 * len(text), y, z)
    renderer.DisplayToWorld()
    wx, wy, wz, w = renderer.GetWorldPoint()
    w = w or 1.0
    return wx / w, wy / w, wz / w


class ResultProbe:
    def __init__(self, panel):
        self.panel = panel
        self.pins: list[np.ndarray] = []
        self._labels: list[tuple] = []
        t = panel.toolbar
        self.probe_btn = t.add_button("probe", "Sonde", "Werte unter dem Mauszeiger, ein Klick heftet sie an",
                                      self._toggled, checkable=True)
        self.minmax_btn = t.add_button("minmax", "Min/Max", "kleinsten und größten Wert der gezeigten Größen "
                                       "markieren", lambda: panel.render(), checkable=True)
        self.alpha_btn = t.add_button("transparency", "Transparenz", "Durchsichtigkeit der Modellhülle",
                                      lambda: panel._update_bars(), checkable=True)
        self.bar = QWidget()
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(0, 0, 0, 0)
        self.alpha_box = QWidget()
        a = QHBoxLayout(self.alpha_box)
        a.setContentsMargins(0, 0, 0, 0)
        a.addWidget(QLabel("Modell durchsichtig"))
        self.transparency = QSlider(Qt.Horizontal)
        self.transparency.setRange(0, 100)
        self.transparency.setValue(90)
        self.transparency.setFixedWidth(180)
        self.transparency.setAccessibleName("Durchsichtigkeit der Modellhülle in Prozent")
        self.transparency.valueChanged.connect(self._apply_live)
        a.addWidget(self.transparency)
        self.pin_box = QPushButton("Angeheftete Werte löschen")
        self.pin_box.clicked.connect(self.clear_pins)
        row.addStretch()
        row.addWidget(self.alpha_box)
        row.addWidget(self.pin_box)
        row.addStretch()
        self.bar.hide()

        self.tip = QLabel(panel)
        self.tip.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.tip.setStyleSheet(f"QLabel {{ background: white; color: {theme.TEXT}; border: 1px solid {theme.LINE};"
                               " padding: 3px 6px; }")
        self.tip.hide()
        self._timer = QTimer(panel)
        self._timer.setSingleShot(True)
        self._timer.setInterval(60)                  # das Picken auf großen Netzen nicht bei jeder Bewegung
        self._timer.timeout.connect(self._hover)

    # ---- Knöpfe
    def update_bars(self, result: bool) -> None:
        for b in (self.probe_btn, self.minmax_btn, self.alpha_btn):
            b.setVisible(result)
        self.alpha_box.setVisible(result and self.alpha_btn.isChecked())
        self.pin_box.setVisible(result and bool(self.pins))
        self.bar.setVisible(result and (self.alpha_btn.isChecked() or bool(self.pins)))
        if not result:
            self.hide_tip()

    def active(self) -> bool:
        return self.probe_btn.isChecked() and self.panel.mode == "result" and self.panel.data is not None

    def _toggled(self) -> None:
        if not self.probe_btn.isChecked():
            self.hide_tip()

    # ---- Werte
    def _datasets(self) -> list:
        return [self.panel.data] + list(self.panel.extra_data) if self.panel.data is not None else []

    def keys(self) -> list[str]:
        """Die in den Farbskalen gezeigten Größen; ohne Skala die üblichen."""
        shown = [ov.field for ov in self.panel.colorbars if not ov.isHidden() and ov.field]
        if shown:
            return list(dict.fromkeys(shown))
        fields = self.panel.data.fields if self.panel.data is not None else []
        return [k for k in DEFAULT_KEYS if k in fields]

    def text_at(self, point) -> str:
        from cfd_studio.postprocessing.probe import value_at, value_text

        datasets = self._datasets()
        parts = [value_text(k, v) for k in self.keys() if (v := value_at(datasets, point, k)) is not None]
        return "\n".join(parts)

    # ---- Anheften
    def pin(self, point) -> bool:
        if not self.text_at(point):
            return False
        self.pins.append(np.asarray(point, dtype=float))
        self._changed()
        return True

    def clear_pins(self) -> None:
        if self.pins:
            self.pins = []
            self._changed()

    def forget(self) -> None:
        """Anderes Modell: angeheftete Stellen gelten nicht mehr."""
        self.pins = []
        self.hide_tip()
        self.update_bars(False)

    def _changed(self) -> None:
        self.panel._update_bars()
        self.panel._keep_camera = True
        self.panel.render()

    # ---- Darstellung
    def _opacity(self) -> float:
        return 1.0 - self.transparency.value() / 100.0

    def _set_hull(self, plotter) -> None:
        for name, actor in plotter.renderer.actors.items():
            if name.startswith(OUTLINE):
                actor.prop.opacity = self._opacity()

    def _apply_live(self) -> None:
        if self.panel.interactive:
            self._set_hull(self.panel.plotter)
            self.panel.plotter.render()
        else:
            self.panel.render()

    def decorate(self, plotter) -> None:
        """Hülle, angeheftete Werte und Min/Max in die fertige Szene zeichnen."""
        from cfd_studio.postprocessing.probe import extremes, value_text

        if self.panel.data is None:
            return
        self._set_hull(plotter)
        self._labels = []
        keys = self.keys()
        for i, point in enumerate(self.pins):
            text = self.text_at(point)
            if text:
                self._add(plotter, point, text, PIN, f"pin_{i}")
        if not self.minmax_btn.isChecked():
            return
        for n, key in enumerate(keys):
            found = extremes(self._datasets(), key)
            if found is None:
                continue
            for word, color, (value, at) in (("Min", LOW, found[0]), ("Max", HIGH, found[1])):
                self._add(plotter, at, f"{word}: {value_text(key, value)}", color, f"minmax_{word}{n}")

    def _add(self, plotter, point, text: str, color: str, name: str) -> None:
        self._labels.append((point, text, color, name))
        self._label(plotter, point, text, color, name)

    def align(self, plotter) -> None:
        """Nach dem Setzen der Kamera: Beschriftungen nahe am rechten Bildrand nach links wachsen lassen."""
        for point, text, color, name in self._labels:
            if justification(plotter.renderer, point) == "right":
                self._label(plotter, left_anchor(plotter.renderer, point, text), text, color, name, False)
                _on_top(plotter.add_points(np.asarray(point, dtype=float).reshape(1, 3), color=color, point_size=11,
                                           render_points_as_spheres=True, name=f"{name}_dot", pickable=False,
                                           reset_camera=False))

    @staticmethod
    def _label(plotter, point, text: str, color: str, name: str, show_point: bool = True) -> None:
        plotter.add_point_labels(np.asarray(point, dtype=float).reshape(1, 3), [text], name=name,
                                 font_size=12, text_color="#1c2b3a", shape_color="white", shape_opacity=0.9,
                                 point_color=color, point_size=11, render_points_as_spheres=True,
                                 always_visible=True, pickable=False, reset_camera=False, show_points=show_point)

    # ---- Maus
    def on_move(self, _obj=None, _event=None) -> None:
        if not self.active() or QApplication.mouseButtons() != Qt.NoButton:      # beim Drehen keine Werte
            self.hide_tip()
            return
        if not self._timer.isActive():
            self._timer.start()

    def _hover(self) -> None:
        panel = self.panel
        if not self.active() or not panel.interactive or not panel.plotter.interactor.underMouse():
            self.hide_tip()
            return
        x, y = panel.plotter.iren.interactor.GetEventPosition()
        point = panel.pick_point(x, y)
        text = self.text_at(point) if point is not None else ""
        if not text:
            self.hide_tip()
            return
        self.tip.setText(text)
        self.tip.adjustSize()
        at = panel.mapFromGlobal(QCursor.pos()) + QPoint(16, 16)
        at.setX(min(at.x(), panel.width() - self.tip.width() - 4))
        at.setY(min(at.y(), panel.height() - self.tip.height() - 4))
        self.tip.move(at)
        self.tip.show()
        self.tip.raise_()

    def hide_tip(self) -> None:
        self._timer.stop()
        self.tip.hide()
