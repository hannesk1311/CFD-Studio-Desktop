"""Quader in der Grafik mit der Maus ziehen, wie in SolidWorks: Pfeile an den sechs Flächen ändern die Größe,
Kugel und Achspfeile in der Mitte verschieben den ganzen Quader.

Der Quader selbst gehört zur Szene (Darsteller ``BODY`` und ``EDGES``); hier entstehen nur die Griffe. Woher der
Quader kommt, sagt ``source`` bei jedem Zugriff neu: Ist die Eigenschaftenseite zu, das Netz gelöscht oder ein
anderes Projekt offen, gibt es keinen Quader und damit nichts zu ziehen. Koordinaten in m, Quader als
(x0, y0, z0, x1, y1, z1) wie in der Projektdatei."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pyvista as pv
from PySide6.QtCore import QEvent, QObject, Qt

from cfd_studio.ui.mouse_style import to_world

BODY, EDGES = "netzquader", "netzquader_kanten"      # Namen der beiden Darsteller in der Szene
PREFIX = "netzgriff_"
FACE_PX, MOVE_PX, BALL_PX = 34.0, 48.0, 9.0          # Länge der Pfeile und Radius der Kugel, Pixel
GRAB = 11.0                                          # Pixel um einen Griff, die ihn fassen
HEAD_ON = 0.97                                       # Pfeil zeigt fast genau zur Kamera: nicht zu fassen, aus
MIN_SIZE = 1e-5                                      # kleinste Kantenlänge in m (0,01 mm)
FACE_COLOR, BALL_COLOR, HOT_COLOR = "#d9480f", "#37474f", "#ffd400"
AXIS_COLORS = ("#d32f2f", "#2e7d32", "#1565c0")


@dataclass
class Grip:
    """Ein Griff. ``kind``: ``face`` (Fläche ziehen), ``axis`` (entlang der Achse schieben), ``ball`` (frei)."""

    kind: str
    axis: int = 0
    side: int = 0                        # face: 0 = Minimum, 1 = Maximum
    actor: object = None
    at: np.ndarray = field(default_factory=lambda: np.zeros(3))
    length: float = 0.0                  # in m, 0 = ausgeblendet

    @property
    def direction(self) -> np.ndarray:
        return np.eye(3)[self.axis] * (-1.0 if self.kind == "face" and not self.side else 1.0)

    @property
    def color(self) -> str:
        return {"face": FACE_COLOR, "ball": BALL_COLOR}.get(self.kind, AXIS_COLORS[self.axis])


def moved_box(start, grip: Grip, shift, step: float = 0.0) -> list[float]:
    """Quader nach dem Ziehen um ``shift`` (m). Eine Fläche hält Abstand zur gegenüberliegenden, der Quader stülpt
    sich nie um. ``step``: Raster für die geänderten Werte; die übrigen bleiben unangetastet."""
    def snap(v: float) -> float:
        return round(round(v / step) * step, 9) if step else round(v, 9)

    box = [float(v) for v in start]
    if grip.kind == "face":
        i, k = grip.axis + 3 * grip.side, grip.axis
        least = min(MIN_SIZE, box[k + 3] - box[k])
        value = snap(box[i] + float(shift[k]))
        box[i] = max(value, box[k] + least) if grip.side else min(value, box[k + 3] - least)
        return box
    for k in range(3):
        d = snap(float(shift[k]))
        if d:
            box[k], box[k + 3] = round(box[k] + d, 9), round(box[k + 3] + d, 9)
    return box


def _ray(renderer, x: float, y: float) -> tuple[np.ndarray, np.ndarray]:
    a, b = to_world(renderer, x, y, 0.0), to_world(renderer, x, y, 1.0)
    return a, (b - a) / (np.linalg.norm(b - a) or 1.0)


def _pixel(renderer, point) -> float:
    """Größe eines Pixels in m an der Stelle ``point``."""
    cam = renderer.GetActiveCamera()
    height = max(renderer.GetSize()[1], 1)
    if cam.GetParallelProjection():
        return 2.0 * cam.GetParallelScale() / height
    depth = float(np.dot(np.asarray(point) - cam.GetPosition(), cam.GetDirectionOfProjection()))
    return 2.0 * max(depth, 1e-9) * math.tan(math.radians(cam.GetViewAngle()) / 2.0) / height


def _screen(renderer, point) -> np.ndarray:
    renderer.SetWorldPoint(float(point[0]), float(point[1]), float(point[2]), 1.0)
    renderer.WorldToDisplay()
    return np.array(renderer.GetDisplayPoint()[:2])


class BoxTools(QObject):
    """Griffe am Quader eines lokalen Netzes in der Geometrieansicht."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.source: Callable[[], object] = lambda: None        # Quader, der gezogen werden darf, oder None
        self.on_drag: Callable[[list], None] = lambda box: None      # beim Ziehen: nur anzeigen
        self.on_drop: Callable[[list], None] = lambda box: None      # losgelassen: übernehmen
        self.grips: list[Grip] = []
        self.ratio = 1.0                     # Bildschirmskalierung: Griffe bleiben gleich groß
        self._box: list | None = None        # Quader, an dem die Griffe gerade stehen
        self._drag = None                    # (Griff, Quader beim Start, gefasster Punkt)
        self._hot: Grip | None = None
        self._renderer = None

    def connect_page(self, source, on_drag, on_drop) -> None:
        self._drag = None
        self.source, self.on_drag, self.on_drop = source, on_drag, on_drop

    def bounds(self) -> list | None:
        """Der Quader zum Ziehen; ``None`` ohne offene Seite oder bei Minimum ≥ Maximum."""
        box = self.source() if self.panel.mode == "geometry" else None
        if not box or len(box) != 6 or any(box[k] >= box[k + 3] for k in range(3)):
            return None
        return [float(v) for v in box]

    @property
    def dragging(self) -> bool:
        return self._drag is not None

    # ---- Zeichnen
    def draw(self, plotter) -> None:
        """Griffe in die eben neu gezeichnete Szene setzen."""
        if self._hot is not None and self.panel.interactive:
            self.panel.plotter.interactor.unsetCursor()
        self.grips, self._hot, self._drag = [], None, None
        self._box = self.bounds()
        if self._box is None:
            return
        if self.panel.interactive:
            self.ratio = self.panel.plotter.interactor.devicePixelRatioF()
        arrow = {"shaft_radius": 0.07, "tip_radius": 0.2, "tip_length": 0.5, "tip_resolution": 24}
        grips = [Grip("face", k, side) for k in range(3) for side in (0, 1)] + [Grip("axis", k) for k in range(3)]
        for grip in [*grips, Grip("ball")]:
            shape = (pv.Sphere(radius=1.0) if grip.kind == "ball"
                     else pv.Arrow(start=(0, 0, 0), direction=grip.direction, scale=1.0, **arrow))
            grip.actor = plotter.add_mesh(shape, color=grip.color, name=f"{PREFIX}{grip.kind}{grip.axis}{grip.side}",
                                          show_scalar_bar=False, pickable=False, reset_camera=False)
            grip.actor.SetUseBounds(False)              # beim Einpassen zählt nur der Quader
            mapper = grip.actor.GetMapper()             # vor allem anderen zeichnen, auch im Inneren des Modells
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
            mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(0.0, -66000.0)
            self.grips.append(grip)
        if plotter.renderer is not self._renderer:
            self._renderer = plotter.renderer
            plotter.renderer.AddObserver("StartEvent", lambda ren, _ev: self.layout(ren))

    def layout(self, renderer) -> None:
        """Griffe an den Quader setzen, in fester Größe am Bildschirm (vor jedem Bild, auch nach dem Zoomen)."""
        if self._box is None or not self.grips:
            return
        lo, hi = np.array(self._box[:3]), np.array(self._box[3:])
        centre, view = (lo + hi) / 2, np.array(renderer.GetActiveCamera().GetDirectionOfProjection())
        for g in self.grips:
            g.at = centre.copy()
            if g.kind == "face":
                g.at[g.axis] = (hi if g.side else lo)[g.axis]
            pixel = _pixel(renderer, g.at) * self.ratio
            if g.kind == "ball":
                g.length = BALL_PX * pixel
            else:
                # Achspfeile bleiben im Quader, sonst liegen sie über den Pfeilen der Flächen
                room = 0.65 * (hi - lo)[g.axis] / 2
                g.length = float(FACE_PX * pixel if g.kind == "face" else min(MOVE_PX * pixel, room))
                if abs(view[g.axis]) > HEAD_ON or g.length < 2 * BALL_PX * pixel:
                    g.length = 0.0
            g.actor.SetVisibility(g.length > 0)
            if g.length > 0:
                g.actor.SetPosition(*g.at)
                g.actor.SetScale(g.length)

    def _grip_at(self, renderer, x: float, y: float) -> Grip | None:
        """Der Griff am Bildpunkt; liegen mehrere übereinander, der nächste."""
        mouse, best = np.array((x, y), dtype=float), (GRAB * self.ratio, None)
        for g in self.grips:
            if g.length <= 0:
                continue
            a = _screen(renderer, g.at)
            if g.kind == "ball":
                dist = max(0.0, float(np.linalg.norm(mouse - a)) - BALL_PX * self.ratio)
            else:
                along = _screen(renderer, g.at + g.direction * g.length) - a
                t = np.clip(np.dot(mouse - a, along) / (np.dot(along, along) or 1.0), 0.3, 1.0)
                dist = float(np.linalg.norm(mouse - (a + t * along)))
            if dist < best[0]:
                best = (dist, g)
        return best[1]

    def _point(self, renderer, grip: Grip, x: float, y: float) -> np.ndarray:
        """Weltpunkt unter der Maus: auf der Achse des Griffs, bei der Kugel in der Bildebene durch sie."""
        origin, ray = _ray(renderer, x, y)
        gap = origin - grip.at
        if grip.kind == "ball":
            normal = np.array(renderer.GetActiveCamera().GetDirectionOfProjection())
            return origin - ray * (np.dot(gap, normal) / (np.dot(ray, normal) or 1.0))
        u = np.eye(3)[grip.axis]
        c = float(np.dot(u, ray))
        return grip.at + u * ((np.dot(gap, u) - c * np.dot(gap, ray)) / max(1.0 - c * c, 1e-9))

    # ---- Ziehen (Bildkoordinaten wie VTK: Ursprung unten links)
    def press(self, renderer, x: float, y: float) -> bool:
        box = self.bounds()
        if box is None or not self.grips:
            return False
        self._box = box
        self.layout(renderer)
        grip = self._grip_at(renderer, x, y)
        if grip is None:
            return False
        fixed = Grip(grip.kind, grip.axis, grip.side, at=grip.at.copy())      # der Griff selbst wandert mit
        self._drag = (fixed, box, self._point(renderer, fixed, x, y))
        return True

    def drag(self, renderer, x: float, y: float) -> None:
        if self._drag is None:
            return
        if self.bounds() is None:                         # Seite inzwischen zu, Netz gelöscht …
            self._drag = None
            return
        grip, start, held = self._drag
        # runde Werte, passend zur Vergrößerung: 1 Pixel ≈ 0,3 mm → Raster 0,1 mm
        step = max(1e-6, 10.0 ** math.floor(math.log10(_pixel(renderer, grip.at) * self.ratio)))
        self._move(moved_box(start, grip, self._point(renderer, grip, x, y) - held, step))

    def _move(self, box: list) -> None:
        if box == self._box:
            return
        self._box = box
        start = self._drag[1]
        if self.panel.interactive:                        # nur Quader und Griffe bewegen, nicht die Szene neu bauen
            ren = self.panel.plotter.renderer
            old, new = np.array(start), np.array(box)
            scale = (new[3:] - new[:3]) / (old[3:] - old[:3])
            for name in (BODY, EDGES):
                actor = ren.actors.get(name)
                if actor is not None:
                    actor.SetScale(*scale)
                    actor.SetPosition(*(new[:3] - scale * old[:3]))
            ren.ResetCameraClippingRange()
            self.panel.plotter.render()
        self.on_drag(list(box))

    def release(self) -> list | None:
        """Losgelassen: neuen Quader übernehmen. ``None``, wenn sich nichts geändert hat."""
        if self._drag is None:
            return None
        start, self._drag = self._drag[1], None
        if self.bounds() is None or self._box == start:
            return None
        box = list(self._box)
        self.on_drop(box)
        return box

    def cancel(self) -> None:
        """Esc beim Ziehen: Quader zurück an die Stelle vor dem Griff."""
        if self._drag is not None:
            self._move(list(self._drag[1]))
            self._drag = None

    # ---- Ereignisse der Grafik (vor der Maussteuerung)
    def _hover(self, grip: Grip | None) -> None:
        if grip is self._hot:
            return
        for g, color in ((self._hot, None), (grip, HOT_COLOR)):
            if g is not None:
                g.actor.GetProperty().SetColor(pv.Color(color or g.color).float_rgb)
        self._hot = grip
        view = self.panel.plotter.interactor
        view.setCursor(Qt.SizeAllCursor) if grip is not None else view.unsetCursor()
        self.panel.plotter.render()

    def eventFilter(self, widget, event) -> bool:  # noqa: N802 – Qt
        panel, kind = self.panel, event.type()
        if not panel.interactive or not self.grips:
            return False
        if self.dragging:
            if kind == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                self.cancel()
                return True
            if kind in (QEvent.Wheel, QEvent.KeyPress):
                return True
        if kind not in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.MouseMove,
                        QEvent.MouseButtonRelease):
            return False
        ratio = widget.devicePixelRatioF()
        x, y = event.position().x() * ratio, (widget.height() - event.position().y()) * ratio
        renderer = panel.plotter.renderer
        if self.dragging:
            if kind == QEvent.MouseMove and event.buttons() & Qt.LeftButton:
                self.drag(renderer, x, y)
            elif kind == QEvent.MouseMove or (kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton):
                self.release()                            # auch wenn das Loslassen außerhalb des Fensters verloren ging
            return True
        if panel.navigation is not None and panel.navigation.area_active:
            return False
        if kind == QEvent.MouseMove and event.buttons() == Qt.NoButton:
            self._hover(self._grip_at(renderer, x, y) if self.bounds() is not None else None)
        elif kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) and event.button() == Qt.LeftButton:
            return self.press(renderer, x, y)
        return False


__all__ = ["BODY", "BoxTools", "EDGES", "Grip", "MIN_SIZE", "moved_box"]
