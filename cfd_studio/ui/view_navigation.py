"""Fensterteil der Maussteuerung: alles aus ``mouse_style``, was Qt braucht.

* Drehpunkt magenta markieren, in der Geometrie samt der angeklickten Fläche
* Mausgesten mit der rechten Taste (Ring mit vier Ansichten), Rechtsklick öffnet das Menü beim Loslassen
* Klick auf das Achsenkreuz, Ausschnitt vergrößern, vorherige Ansicht, Ansichtsmenü
* Alt-Taste und Mausrad: die Qt-Brücke von pyvistaqt meldet Alt gar nicht und zählt schnelles Drehen am Rad
  nur als eine Raste
"""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QPainter, QPainterPath, QPen, QPixmap, QRegion
from PySide6.QtWidgets import QMenu, QRubberBand, QWidget

from cfd_studio.ui import mouse_style as ms
from cfd_studio.ui import theme

MAGENTA = "#ff00ff"
HISTORY = 30                       # so viele Ansichten merkt sich „Vorherige Ansicht“
GESTURES = {"top": (0, 1), "right": (1, 0), "bottom": (0, -1), "left": (-1, 0)}       # Richtung (y nach oben)
SHORTCUTS = {**{k: f"Strg+{i}" for i, k in enumerate(ms.VIEW_LABELS, 1)}, "normal": "Strg+8",
             "previous": "Strg+Umschalt+Z", "fit": "F"}


def axis_views(axis: int, up_axis: str) -> tuple[str, str]:
    """Standardansichten, bei denen die Koordinatenachse zum Betrachter hin bzw. von ihm weg zeigt."""
    by_direction = {ms.view_vectors(k, up_axis)[0]: k for k in ms.VIEWS if k != "iso"}
    e = [0, 0, 0]
    e[axis] = 1
    return by_direction[tuple(e)], by_direction[tuple(-v for v in e)]


def face_direction(surface) -> tuple[np.ndarray, bool]:
    """(Richtung, eben): Normale einer ebenen Fläche, sonst die Achse der gekrümmten (Zylinder, Kegel)."""
    n = surface.compute_normals(cell_normals=True, point_normals=False, consistent_normals=False,
                                auto_orient_normals=False).cell_data["Normals"]
    area = surface.compute_cell_sizes(length=False, volume=False).cell_data["Area"]
    n, w = np.asarray(n, dtype=float), np.sqrt(np.asarray(area, dtype=float))[:, None]
    _u, s, vt = np.linalg.svd(np.vstack([n * w, np.zeros((3, 3))]), full_matrices=False)
    if s[1] < 0.02 * s[0]:
        return vt[0], True
    mean = (n * w ** 2).sum(axis=0) / (w ** 2).sum()           # Kegel: die Normalen kreisen um die Achse
    return np.linalg.svd(np.vstack([(n - mean) * w, np.zeros((3, 3))]), full_matrices=False)[2][2], False


def cursor_for(kind: str) -> QCursor:
    """Zeiger wie in SolidWorks: Kreispfeil (drehen, rollen), Lupe (zoomen), Vierfachpfeil (verschieben)."""
    if kind == "pan":
        return QCursor(Qt.SizeAllCursor)
    pix = QPixmap(26, 26)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    if kind == "zoom":
        path.addEllipse(QRectF(4, 4, 13, 13))
        path.moveTo(15.5, 15.5)
        path.lineTo(23, 23)
        path.moveTo(10.5, 7.5)
        path.lineTo(10.5, 13.5)
        path.moveTo(7.5, 10.5)
        path.lineTo(13.5, 10.5)
    else:
        box = QRectF(4, 4, 18, 18) if kind == "roll" else QRectF(2.5, 7, 21, 12)
        path.arcMoveTo(box, 60)
        path.arcTo(box, 60, 290)
        tip = path.currentPosition()
        path.moveTo(tip + QPointF(-6, -1))
        path.lineTo(tip)
        path.lineTo(tip + QPointF(1, 6))
    for color, width in ((QColor("white"), 4.5), (QColor("black"), 1.8)):
        p.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(path)
    p.end()
    return QCursor(pix, 13, 13)


class GestureRing(QWidget):
    """Ring um den Mauszeiger mit vier Ansichten; wer beim Ziehen darüber hinausfährt, wählt sie."""

    R, HOLE = 68, 20

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFixedSize(2 * self.R, 2 * self.R)
        full = QRegion(QRect(0, 0, 2 * self.R, 2 * self.R), QRegion.Ellipse)
        c, h = self.R, self.HOLE
        self.setMask(full.subtracted(QRegion(QRect(c - h, c - h, 2 * h, 2 * h), QRegion.Ellipse)))
        self.active = ""
        self.hide()

    @staticmethod
    def sector(dx: float, dy: float) -> str:
        """Ansicht in Richtung (dx, dy), y nach oben."""
        return max(GESTURES, key=lambda k: GESTURES[k][0] * dx + GESTURES[k][1] * dy)

    def set_active(self, key: str) -> None:
        if key != self.active:
            self.active = key
            self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 – Qt
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        box = QRectF(1, 1, 2 * self.R - 2, 2 * self.R - 2)
        for key, start in (("right", -45), ("top", 45), ("left", 135), ("bottom", 225)):
            p.setPen(QPen(QColor(theme.LINE), 1.5))
            p.setBrush(QColor(theme.SEL if key == self.active else theme.BG_0))
            p.drawPie(box, start * 16, 90 * 16)
        p.setBrush(Qt.NoBrush)
        r = self.HOLE + 1
        p.drawEllipse(QPointF(self.R, self.R), r, r)
        p.setPen(QColor(theme.TEXT))
        for key, (dx, dy) in GESTURES.items():
            at = QPointF(self.R + dx * 45, self.R - dy * 45)
            p.drawText(QRectF(at.x() - 24, at.y() - 10, 48, 20), Qt.AlignCenter, ms.VIEW_LABELS[key])
        p.end()


class Navigation(QObject):
    """Verbindet die Maussteuerung mit einem :class:`View3DPanel` (Methoden von ``mouse_style.Hooks``)."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.history: list[tuple] = []
        self.area_start: QPoint | None = None
        self.area_active = False
        self.band: QRubberBand | None = None
        self.ring = GestureRing(panel)
        self.gesture_done = False

    # ---- Zugriff
    @property
    def options(self) -> ms.MouseOptions:
        return self.panel.mouse_opts or ms.MouseOptions()

    def renderer(self):
        return self.panel.plotter.renderer

    def _iren(self):
        return self.panel.plotter.iren.interactor

    def attach(self) -> None:
        """An die Grafik des Fensters hängen (nach dem Anlegen des Plotters)."""
        self.panel.plotter.interactor.installEventFilter(self)

    def _logical(self, x: float, y: float) -> QPoint:
        """Bildpunkt der Grafik (Gerätepixel, y nach oben) → Punkt im Widget."""
        w = self.panel.plotter.interactor
        s = w.devicePixelRatioF()
        return QPoint(round(x / s), round(w.height() - 1 - y / s))

    def _device(self, pos) -> tuple[float, float]:
        w = self.panel.plotter.interactor
        s = w.devicePixelRatioF()
        return pos.x() * s, (w.height() - pos.y() - 1) * s

    # ---- Hooks der Maussteuerung
    def pick(self, x: int, y: int):
        from cfd_studio.ui.view3d_panel import pick_position

        try:
            return pick_position(self.renderer(), x, y)
        except Exception:  # noqa: BLE001 – ohne Treffer dreht die Ansicht um die Modellmitte
            return None

    def before_change(self) -> None:
        state = ms.camera_state(self.renderer().GetActiveCamera())
        if not self.history or self.history[-1] != state:
            self.history = [*self.history[-HISTORY + 1:], state]

    def mark(self, point, chosen: bool = False) -> None:
        pl = self.panel.plotter
        for name in ("mouse_pivot", "mouse_face"):
            pl.remove_actor(name, reset_camera=False, render=False)
        if point is not None:
            import pyvista as pv

            shown = [pl.add_mesh(pv.PolyData(np.asarray(point, dtype=float).reshape(1, 3)), color=MAGENTA,
                                 name="mouse_pivot", point_size=13 * pl.interactor.devicePixelRatioF(),
                                 render_points_as_spheres=True, reset_camera=False, pickable=False, render=False)]
            shown[0].GetMapper().SetResolveCoincidentTopologyToPolygonOffset()       # nicht halb im Modell versteckt
            shown[0].GetMapper().SetRelativeCoincidentTopologyPointOffsetParameter(-1e5)
            face = self.panel.face_cells(point) if chosen else None
            if face is not None:
                shown.append(pl.add_mesh(face, color=MAGENTA, name="mouse_face", opacity=0.55, lighting=False,
                                         reset_camera=False, pickable=False, render=False))
                shown[-1].GetMapper().SetResolveCoincidentTopologyToPolygonOffset()
                shown[-1].GetMapper().SetRelativeCoincidentTopologyPolygonOffsetParameters(-2.0, -2.0)
            for a in shown:
                a.SetUseBounds(False)
        pl.render()

    def cursor(self, kind: str | None) -> None:
        w = self.panel.plotter.interactor
        w.unsetCursor() if kind is None else w.setCursor(cursor_for(kind))

    def fit(self) -> None:
        self.panel.fit()

    def command(self, name: str, shift: bool = False) -> None:
        if name == "menu":
            QTimer.singleShot(0, lambda: self.view_menu().exec(QCursor.pos()))
        elif name == "previous":
            self.previous_view()
        elif name == "normal":
            self.normal_to()
        else:
            self.panel.set_camera(name)

    def context_menu(self, x: int, y: int) -> None:
        pos = self._logical(x, y)
        QTimer.singleShot(0, lambda: self.panel._show_context_menu(pos))      # nicht mitten im VTK-Ereignis

    def gesture(self, start: tuple | None, pos: tuple | None = None) -> None:
        if start is None:
            self.ring.hide()
            self.gesture_done = False
            return
        if self.gesture_done:
            return
        s = self.panel.plotter.interactor.devicePixelRatioF()
        dx, dy = (pos[0] - start[0]) / s, (pos[1] - start[1]) / s
        key = self.ring.sector(dx, dy)
        if math.hypot(dx, dy) > self.ring.R:
            self.gesture_done = True
            self.ring.hide()
            self.panel.set_camera(key)
            return
        self.ring.set_active(key)
        if self.ring.isHidden():
            at = self.panel.plotter.interactor.mapTo(self.panel, self._logical(*start))
            self.ring.move(at - QPoint(self.ring.R, self.ring.R))
            self.ring.show()
            self.ring.raise_()

    # ---- Befehle
    def previous_view(self) -> None:
        now = ms.camera_state(self.renderer().GetActiveCamera())
        while self.history:
            state = self.history.pop()
            if state != now:
                ms.restore_camera(self.renderer(), state)
                self.panel.plotter.render()
                return

    def normal_to(self) -> None:
        """Senkrecht auf die gewählte Fläche blicken, bei einem Zylinder entlang seiner Achse."""
        face = self.panel.chosen_face()
        if face is None:
            return
        d, _flat = face_direction(face)
        ren = self.renderer()
        cam = ren.GetActiveCamera()
        if np.dot(d, cam.GetDirectionOfProjection()) > 0:            # von der Seite, von der man schon schaut
            d = -d
        self.before_change()
        up = np.array(ms.view_vectors("iso", self.options.up_axis)[1], dtype=float)
        if abs(np.dot(up, d)) > 0.95:
            up = np.array(ms.view_vectors("top", self.options.up_axis)[1], dtype=float)
        f = np.array(face.center)
        cam.SetFocalPoint(*f)
        cam.SetPosition(*(f + d * cam.GetDistance()))
        cam.SetViewUp(*up)
        cam.OrthogonalizeViewUp()
        ren.ResetCameraClippingRange()
        self.panel.plotter.render()

    def view_menu(self, title: str = "", parent=None) -> QMenu:
        """Ausrichtung wie nach der Leertaste in SolidWorks."""
        menu = QMenu(title, parent or self.panel)
        for key, label in ms.VIEW_LABELS.items():
            menu.addAction(f"{label}\t{SHORTCUTS[key]}", lambda k=key: self.panel.set_camera(k))
        menu.addSeparator()
        menu.addAction(f"Normal auf gewählte Fläche\t{SHORTCUTS['normal']}", self.normal_to).setEnabled(
            self.panel.chosen_face() is not None)
        menu.addAction(f"Vorherige Ansicht\t{SHORTCUTS['previous']}", self.previous_view).setEnabled(
            bool(self.history))
        menu.addAction(f"Ganzes Modell zeigen\t{SHORTCUTS['fit']}", self.panel.fit)
        return menu

    # ---- Achsenkreuz unten links
    def axis_at(self, x: float, y: float) -> int | None:
        """Pfeil des Achsenkreuzes (0 = x, 1 = y, 2 = z) am Bildpunkt oder ``None``."""
        widget = getattr(self.renderer(), "axes_widget", None)
        ren = widget.GetRenderer() if widget is not None and widget.GetEnabled() else None
        if ren is None or not ren.IsInViewport(int(x), int(y)):
            return None
        o = np.array(ms.to_display(ren, (0, 0, 0))[:2])
        best = None
        for i, e in enumerate(np.eye(3)):
            v = np.array(ms.to_display(ren, e)[:2]) - o
            length = np.linalg.norm(v)
            if length < 6:                                   # zeigt auf den Betrachter: nur sein Ansatz ist zu sehen
                dist = np.linalg.norm(np.array((x, y)) - o) - 2
            else:
                t = np.clip(np.dot(np.array((x, y)) - o, v) / length ** 2, 0.15, 1.15)
                dist = np.linalg.norm(np.array((x, y)) - o - t * v)
            if dist < 9 and (best is None or dist < best[0]):
                best = (dist, i)
        return None if best is None else best[1]

    def click_axis(self, axis: int, shift: bool = False, alt: bool = False, ctrl: bool = False) -> None:
        """Klick: entlang der Achse blicken, noch einmal: von der anderen Seite. Umschalt dreht 90° um die
        Achse, Alt 15°, mit Strg andersherum."""
        ren = self.renderer()
        cam = ren.GetActiveCamera()
        e = np.eye(3)[axis]
        if shift or alt:
            self.before_change()
            ms.rotate_about(cam, ms.model_center(ren), e, (90.0 if shift else ms.KEY_STEP) * (-1 if ctrl else 1))
            ren.ResetCameraClippingRange()
            self.panel.plotter.render()
            return
        towards, away = axis_views(axis, self.options.up_axis)
        self.panel.set_camera(away if np.dot(cam.GetDirectionOfProjection(), e) < -0.999 else towards)

    # ---- Ausschnitt vergrößern
    def set_area_zoom(self, on: bool) -> None:
        self.area_active, self.area_start = on, None
        if self.band is not None:
            self.band.hide()
        if self.panel.plotter is not None:
            w = self.panel.plotter.interactor
            w.setCursor(Qt.CrossCursor) if on else w.unsetCursor()

    def _area_event(self, w, event) -> bool:
        kind = event.type()
        if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) and event.button() == Qt.LeftButton:
            self.area_start = event.position().toPoint()
            self.band = self.band or QRubberBand(QRubberBand.Rectangle, w)
            self.band.setGeometry(QRect(self.area_start, QSize()))
            self.band.show()
            return True
        if self.area_start is None:
            return False
        if kind == QEvent.MouseMove:
            self.band.setGeometry(QRect(self.area_start, event.position().toPoint()).normalized())
            return True
        if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            a, b = self._device(self.area_start), self._device(event.position())
            self.area_start = None
            self.band.hide()
            self.before_change()
            ms.zoom_to_area(self.renderer(), a, b)
            self.panel.plotter.render()
            self.panel.area_btn.setChecked(False)
            self.set_area_zoom(False)
            return True
        return False

    # ---- Ereignisse, die die Qt-Brücke von VTK nicht richtig weitergibt
    def eventFilter(self, w, event) -> bool:  # noqa: N802 – Qt
        kind = event.type()
        if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.Wheel):
            self.panel.ensure_mouse()     # falls inzwischen die VTK-Standardsteuerung gesetzt wurde (links drehte)
        if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.MouseButtonRelease,
                    QEvent.MouseMove, QEvent.KeyPress, QEvent.Wheel):
            self._iren().SetAltKey(int(bool(event.modifiers() & Qt.AltModifier)))
        if self.area_active:
            if kind == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                self.panel.area_btn.setChecked(False)
                self.set_area_zoom(False)
                return True
            if self._area_event(w, event):
                return True
        control = getattr(self.panel._mouse_style, "control", None)
        if kind == QEvent.Wheel and control is not None:
            delta = event.angleDelta().y()
            if not delta and event.modifiers() & Qt.AltModifier:             # mit Alt meldet Qt das Rad quer
                delta = event.angleDelta().x()
            control.wheel(*self._device(event.position()), delta / 120.0)
            return True
        return False
