"""Schnittebenen in der Grafik: auf eine angeklickte Fläche legen und mit einem Griff verschieben."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pyvista as pv
from PySide6.QtCore import QEvent, QObject, Qt, Signal

from cfd_studio.postprocessing.features import common_bounds, face_plane, moved_plane, plane_of

GRAB = 14                      # Pixel um Pfeil und Kugel, die den Griff fassen
COLOR = "#f08a24"


@dataclass
class Handle:
    feature: object
    at: np.ndarray             # Mitte der Ebene
    normal: np.ndarray
    length: float


def _screen(renderer, point) -> np.ndarray:
    renderer.SetWorldPoint(float(point[0]), float(point[1]), float(point[2]), 1.0)
    renderer.WorldToDisplay()
    return np.array(renderer.GetDisplayPoint()[:2])


class CutTools(QObject):
    moved = Signal(object)     # Darstellung, deren Ebene sich geändert hat

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.handles: list[Handle] = []
        self.waiting = None                  # Schnitt, der auf den Klick einer Fläche wartet
        self._drag = None                    # (Handle, Mausstart, Bildrichtung je Meter, Weg in m)
        self.drag_btn = panel.toolbar.add_button("cut_drag", "Ebene ziehen", "Schnittebenen am Pfeil verschieben",
                                                 lambda: panel.render(), checkable=True)

    def _datasets(self) -> list:
        return [self.panel.data] + list(self.panel.extra_data) if self.panel.data is not None else []

    def _cuts(self) -> list:
        return [f for f in (self.panel.features or []) if f.kind == "cut" and f.visible
                and f.params.get("orientation") != "flow"]

    def update_bars(self, result: bool) -> None:
        self.drag_btn.setVisible(result and bool(self._cuts()))
        if not result:
            self.cancel()

    # ---- Griffe
    def draw(self, plotter) -> None:
        self.handles = []
        datasets = self._datasets()
        if not (self.drag_btn.isChecked() and datasets):
            return
        bounds = common_bounds(datasets)
        b = np.array(bounds, dtype=float).reshape(3, 2)
        size = float(np.linalg.norm(b[:, 1] - b[:, 0]))
        for i, feat in enumerate(self._cuts()):
            origin, normal = plane_of(datasets[0], feat.params, bounds)
            normal = np.asarray(normal, dtype=float) / np.linalg.norm(normal)
            centre = b.mean(axis=1)
            at = centre - np.dot(centre - origin, normal) * normal
            handle = Handle(feat, at, normal, 0.12 * size)
            self.handles.append(handle)
            for name, mesh in (("ball", pv.Sphere(radius=0.012 * size, center=at)),
                               ("arrow", pv.Arrow(start=at, direction=normal, scale=handle.length,
                                                  shaft_radius=0.025, tip_radius=0.08))):
                plotter.add_mesh(mesh, color=COLOR, name=f"handle_{i}_{name}", show_scalar_bar=False,
                                 pickable=False, reset_camera=False)

    # ---- Ziehen (Bildkoordinaten wie VTK: Ursprung unten links)
    def press(self, renderer, x: float, y: float) -> bool:
        mouse = np.array((x, y), dtype=float)
        for handle in self.handles:
            a = _screen(renderer, handle.at)
            b = _screen(renderer, handle.at + handle.normal * handle.length)
            along = b - a
            t = np.clip(np.dot(mouse - a, along) / (np.dot(along, along) or 1.0), 0.0, 1.0)
            if np.linalg.norm(mouse - (a + t * along)) <= GRAB:
                per_metre = along / handle.length
                if np.linalg.norm(along) < 3 * GRAB:        # Pfeil zeigt zur Kamera: nach oben = vorwärts
                    per_metre = np.array((0.0, np.linalg.norm(_screen(renderer, handle.at + _side(handle.normal)
                                                                      * handle.length) - a) / handle.length))
                self._drag = [handle, mouse, per_metre, 0.0]
                return True
        return False

    @property
    def dragging(self) -> bool:
        return self._drag is not None

    def drag(self, x: float, y: float) -> None:
        if self._drag is None:
            return
        handle, start, per_metre, _ = self._drag
        distance = float(np.dot(np.array((x, y)) - start, per_metre) / (np.dot(per_metre, per_metre) or 1.0))
        self._drag[3] = distance
        if self.panel.interactive:                       # nur der Griff läuft mit, neu gerechnet wird am Ende
            shift = handle.normal * distance
            for name, actor in self.panel.plotter.renderer.actors.items():
                if name.startswith(f"handle_{self.handles.index(handle)}_"):
                    actor.position = tuple(shift)
            self.panel.plotter.render()

    def release(self):
        """Verschiebung übernehmen; liefert die geänderte Darstellung."""
        if self._drag is None:
            return None
        handle, _start, _per, distance = self._drag
        self._drag = None
        change = moved_plane(handle.feature.params, distance, common_bounds(self._datasets()))
        if change is None:
            return None
        handle.feature.params.update(change)
        self._redraw()
        self.moved.emit(handle.feature)
        return handle.feature

    # ---- Fläche anklicken
    def request_face(self, feature) -> None:
        self.waiting = feature
        if self.panel.interactive:
            self.panel.plotter.interactor.setCursor(Qt.CrossCursor)
        self.panel.title.setText("Fläche für die Schnittebene anklicken (Esc bricht ab)")

    def cancel(self) -> None:
        if self.waiting is None:
            return
        self.waiting = None
        if self.panel.interactive:
            self.panel.plotter.interactor.unsetCursor()
        self.panel._update_title()                   # Aufforderung aus der Titelzeile nehmen

    def apply_face(self, point) -> bool:
        if self.waiting is None or point is None:
            return False
        datasets = self._datasets()
        ctx = self.panel.parameter_context()
        surfaces = ([ctx.surface] if ctx is not None and ctx.surface is not None else []) \
            + [d.wall for d in datasets if d.wall is not None]
        bounds = common_bounds(datasets)
        found = next((f for s in surfaces if (f := face_plane(s, point, bounds)) is not None), None)
        if found is None:
            return False
        feat = self.waiting
        feat.params.update(orientation="face", face_origin=[float(v) for v in found[0]],
                           face_normal=[float(v) for v in found[1]], offset=0.0)
        self.cancel()
        self._redraw()
        self.moved.emit(feat)
        return True

    def _redraw(self) -> None:
        self.panel._keep_camera = True
        self.panel.render()

    # ---- Ereignisse der Grafik (vor der Maussteuerung)
    def eventFilter(self, widget, event) -> bool:  # noqa: N802 – Qt
        if self.panel.mode != "result" or not self.panel.interactive:
            return False
        kind = event.type()
        if kind == QEvent.KeyPress and event.key() == Qt.Key_Escape and self.waiting is not None:
            self.cancel()
            return True
        if kind not in (QEvent.MouseButtonPress, QEvent.MouseMove, QEvent.MouseButtonRelease):
            return False
        ratio = widget.devicePixelRatioF()
        x, y = event.position().x() * ratio, (widget.height() - event.position().y()) * ratio
        left = kind != QEvent.MouseMove and event.button() == Qt.LeftButton
        if kind == QEvent.MouseButtonPress and left:
            if self.waiting is not None:
                self.apply_face(self.panel.pick_point(int(x), int(y)))
                return True
            return self.press(self.panel.plotter.renderer, x, y)
        if self.dragging:
            if kind == QEvent.MouseMove:
                self.drag(x, y)
            elif left:
                self.release()
            return True
        return False


def _side(normal: np.ndarray) -> np.ndarray:
    """Irgendeine Richtung quer zur Normalen (Maßstab, wenn der Pfeil zur Kamera zeigt)."""
    other = np.eye(3)[int(np.argmin(np.abs(normal)))]
    side = np.cross(normal, other)
    return side / np.linalg.norm(side)
