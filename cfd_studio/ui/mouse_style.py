"""Maussteuerung der 3D-Ansicht wie in SolidWorks.

Vorlage: „How do I manipulate my model view“ (Jim Wilkinson, SolidWorks-Entwicklung) und die SolidWorks-Hilfe.

* Mausradtaste ziehen: drehen. Ist das ganze Modell im Bild, um die Modellmitte, sonst um eine sichtbare
  Stelle (magenta), damit das Modell nicht aus dem Bild fliegt
* Mausradtaste klicken: Stelle auf dem Modell wählen; das nächste Ziehen dreht um sie
* Strg / Umschalt / Alt + Mausradtaste: verschieben / zoomen / rollen
* Doppelklick Mausradtaste: ganzes Modell zeigen
* Mausrad zum Anwender hin: heran, dabei rückt die Stelle unter dem Zeiger zur Bildmitte; von ihm weg:
  heraus, immer um die Bildmitte
* linke Taste: nur wählen; rechte Taste: Klick = Menü, ziehen = Mausgesten
* Tasten: Pfeile 15°, Umschalt 90°, Alt rollen, Strg verschieben; F, Z, Umschalt+Z, Strg+1 bis 8, Leertaste

Umgesetzt über Beobachter an einem ``vtkInteractorStyleTrackballCamera``: hat der Stil einen Beobachter für ein
Ereignis, ruft VTK diesen statt der eingebauten Behandlung auf. Verschieben und Zoomen durch Ziehen macht
weiterhin VTK. Alles, was ein Fenster braucht (Markierung, Menü, Gesten), liegt hinter :class:`Hooks`.
"""

from __future__ import annotations

import math
import time
from dataclasses import asdict, dataclass

import numpy as np

from cfd_studio.postprocessing.views import VIEW_LABELS, VIEWS, view_along, view_vectors

WHEEL_FACTOR = 1.15       # Zoom je Rastung (Standard)

LEFT_CHOICES = {"select": "Nur wählen (kein Drehen)", "rotate": "Drehen", "pan": "Verschieben", "zoom": "Zoomen"}
MIDDLE_CHOICES = {"rotate": "Drehen", "pan": "Verschieben", "zoom": "Zoomen"}
UP_CHOICES = {"y": "Y-Achse (wie SolidWorks)", "z": "Z-Achse"}


@dataclass
class MouseOptions:
    """Einstellbare Maussteuerung (Stil „SolidWorks“). Strg = verschieben, Umschalt = zoomen, Alt = rollen
    gilt für jede Taste, die dreht, verschiebt oder zoomt."""

    left: str = "select"              # linke Taste: select | rotate | pan | zoom
    middle: str = "rotate"            # Mausradtaste gedrückt: rotate | pan | zoom
    invert_wheel: bool = False        # False: Rad zurück = heranzoomen (SolidWorks)
    zoom_at_cursor: bool = True       # Zoom auf die Stelle unter dem Zeiger (sonst auf die Bildmitte)
    wheel_factor: float = WHEEL_FACTOR  # Zoom je Rastung (1,05 = fein … 1,5 = grob)
    rotate_speed: float = 1.0         # Drehgeschwindigkeit (1 = Standard)
    double_click_fit: bool = True     # Doppelklick der drehenden Taste: Ansicht einpassen
    gestures: bool = True             # rechte Taste ziehen: Mausgesten (Oben, Rechts, Unten, Links)
    perspective: bool = False         # SolidWorks zeigt ohne Perspektive (parallel)
    up_axis: str = "y"                # Hochachse der Standardansichten: y (SolidWorks) | z

    @classmethod
    def from_dict(cls, d) -> "MouseOptions":
        o = cls()
        d = d if isinstance(d, dict) else {}
        if d.get("left") in LEFT_CHOICES:
            o.left = d["left"]
        if d.get("middle") in MIDDLE_CHOICES:
            o.middle = d["middle"]
        if d.get("up_axis") in UP_CHOICES:
            o.up_axis = d["up_axis"]
        for key in ("invert_wheel", "zoom_at_cursor", "double_click_fit", "gestures", "perspective"):
            if isinstance(d.get(key), bool):
                setattr(o, key, d[key])
        for key, lo, hi in (("wheel_factor", 1.02, 2.0), ("rotate_speed", 0.1, 5.0)):
            try:
                setattr(o, key, min(hi, max(lo, float(d[key]))))
            except (KeyError, TypeError, ValueError):
                pass
        return o

    def to_dict(self) -> dict:
        return asdict(self)

    def describe(self) -> str:
        """Kurztext zum Weitergeben (z. B. als Standard festlegen)."""
        ja = lambda v: "ja" if v else "nein"  # noqa: E731
        return (f"Maussteuerung: linke Taste={LEFT_CHOICES[self.left]}, Mausradtaste={MIDDLE_CHOICES[self.middle]}, "
                f"Rad umkehren={ja(self.invert_wheel)}, Zoom auf Zeiger={ja(self.zoom_at_cursor)}, "
                f"Zoomstufe={self.wheel_factor:.2f}, Drehgeschwindigkeit={self.rotate_speed:.1f}, "
                f"Doppelklick einpassen={ja(self.double_click_fit)}, Mausgesten={ja(self.gestures)}, "
                f"Perspektive={ja(self.perspective)}, oben={UP_CHOICES[self.up_axis]}")


# Vorlagen zum Ausprobieren (Name → (Stil, Optionen))
PRESETS: dict[str, tuple[str, MouseOptions]] = {
    "SolidWorks (Standard)": ("solidworks", MouseOptions()),
    "Linke Taste dreht, Mausradtaste verschiebt": ("solidworks", MouseOptions(left="rotate", middle="pan")),
    "Wie SolidWorks, Rad umgekehrt, feiner Zoom": ("solidworks", MouseOptions(invert_wheel=True, wheel_factor=1.08)),
    "VTK-Standard": ("vtk", MouseOptions()),
}

# Zustände von vtkInteractorStyle
_ROTATE, _PAN, _SPIN, _DOLLY = 1, 2, 3, 4
KEY_STEP = 15.0           # Grad je Pfeiltaste (mit Umschalt 90°)
KEY_ZOOM = 1.25           # Z / Umschalt+Z
TURN = 200.0              # Grad je mittlerer Fensterseite beim Ziehen
CLICK_TOLERANCE = 4       # Pixel: weiter bewegt = Ziehen, kein Klick
FIT_MARGIN = 1.1          # Rand beim Einpassen


# ------------------------------------------------------------------ Kamera
def _axes(cam) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rechts, oben und Blickrichtung im Raum."""
    d = np.array(cam.GetDirectionOfProjection())
    right = np.cross(d, np.array(cam.GetViewUp()))
    right /= np.linalg.norm(right) or 1.0
    return right, np.cross(right, d), d


def rotate_about(cam, pivot, axis, degrees: float) -> None:
    """Kamera starr um eine Achse durch ``pivot`` drehen: dieser Punkt bleibt im Bild, wo er ist."""
    import vtk

    t = vtk.vtkTransform()
    t.Translate(*pivot)
    t.RotateWXYZ(degrees, *axis)
    t.Translate(*(-np.asarray(pivot, dtype=float)))
    cam.ApplyTransform(t)


def turn(cam, pivot, right: float, up: float) -> None:
    """Modell um die senkrechte und waagerechte Bildschirmachse drehen (Grad; + = nach rechts bzw. nach oben)."""
    if right:
        rotate_about(cam, pivot, _axes(cam)[1], -right)
    if up:
        rotate_about(cam, pivot, _axes(cam)[0], up)
    cam.OrthogonalizeViewUp()


def set_projection(cam, perspective: bool) -> None:
    """Zwischen paralleler und perspektivischer Darstellung wechseln, das Modell bleibt gleich groß."""
    if bool(cam.GetParallelProjection()) != perspective:
        return
    half = math.tan(math.radians(cam.GetViewAngle()) / 2.0)
    if perspective:
        f, d = np.array(cam.GetFocalPoint()), np.array(cam.GetDirectionOfProjection())
        cam.SetPosition(*(f - d * cam.GetParallelScale() / half))
        cam.SetParallelProjection(False)
    else:
        cam.SetParallelScale(cam.GetDistance() * half)
        cam.SetParallelProjection(True)


def camera_state(cam) -> tuple:
    return (cam.GetPosition(), cam.GetFocalPoint(), cam.GetViewUp(), cam.GetParallelScale(), cam.GetViewAngle())


def restore_camera(renderer, state: tuple) -> None:
    cam = renderer.GetActiveCamera()
    cam.SetPosition(*state[0])
    cam.SetFocalPoint(*state[1])
    cam.SetViewUp(*state[2])
    cam.SetParallelScale(state[3])
    cam.SetViewAngle(state[4])
    renderer.ResetCameraClippingRange()


def to_display(renderer, point) -> tuple[float, float, float]:
    renderer.SetWorldPoint(*point, 1.0)
    renderer.WorldToDisplay()
    return renderer.GetDisplayPoint()


def to_world(renderer, x: float, y: float, depth: float) -> np.ndarray:
    renderer.SetDisplayPoint(float(x), float(y), depth)
    renderer.DisplayToWorld()
    *p, w = renderer.GetWorldPoint()
    return np.array(p) / (w or 1.0)


def zoom_at(renderer, x: float, y: float, factor: float, to_center: bool = False) -> None:
    """Um ``factor`` zoomen (>1 = heran). Die Stelle am Bildpunkt (x, y) bleibt dort; mit ``to_center`` rückt
    sie dabei zur Bildmitte."""
    cam = renderer.GetActiveCamera()
    f, p = np.array(cam.GetFocalPoint()), np.array(cam.GetPosition())
    at = to_world(renderer, x, y, to_display(renderer, f)[2])
    side = (1.0 - 1.0 / factor ** (2 if to_center else 1)) * (at - f)
    if cam.GetParallelProjection():
        cam.SetParallelScale(cam.GetParallelScale() / factor)
        p = p + side
    else:
        p = p + side + (1.0 - 1.0 / factor) * (f - p)
    cam.SetFocalPoint(*(f + side))
    cam.SetPosition(*p)
    renderer.ResetCameraClippingRange()


def zoom_to_area(renderer, a: tuple, b: tuple) -> None:
    """Das Rechteck zwischen zwei Bildpunkten füllt danach das Bild (Ausschnitt vergrößern)."""
    w, h = renderer.GetSize()
    dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
    if max(dx, dy) < CLICK_TOLERANCE:
        return
    cam = renderer.GetActiveCamera()
    f = np.array(cam.GetFocalPoint())
    side = to_world(renderer, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, to_display(renderer, f)[2]) - f
    cam.SetFocalPoint(*(f + side))
    cam.SetPosition(*(np.array(cam.GetPosition()) + side))
    zoom_at(renderer, w / 2, h / 2, min(w / max(dx, 1), h / max(dy, 1)))


def fit_view(renderer, pad: tuple[int, int] = (0, 0)) -> None:
    """Ganzes Modell zeigen, Blickrichtung bleibt; ohne Perspektive füllt es die Grafik wie in SolidWorks.
    ``pad``: zusätzlich je Seite freizuhaltende Pixel (waagrecht, senkrecht), z. B. für Fahnen."""
    renderer.ResetCamera()                                    # richtet auf die Modellmitte aus
    cam = renderer.GetActiveCamera()
    b = renderer.ComputeVisiblePropBounds()
    if not cam.GetParallelProjection() or b[0] > b[1]:
        return
    right, up, _d = _axes(cam)
    pts = _corners(b)
    w, h = renderer.GetSize()
    room_x, room_y = (max(n / max(n - 2 * p, n / 2), 1.0) if n > 0 else 1.0 for n, p in zip((w, h), pad))
    size = max(np.ptp(pts @ up) * room_y, np.ptp(pts @ right) / (renderer.GetTiledAspectRatio() or 1.0) * room_x)
    if size > 0:
        cam.SetParallelScale(size / 2.0 * FIT_MARGIN)
    renderer.ResetCameraClippingRange()


# --------------------------------------------------------------- Drehpunkt
def model_center(renderer) -> np.ndarray:
    b = renderer.ComputeVisiblePropBounds()
    if b[0] > b[1]:
        return np.array(renderer.GetActiveCamera().GetFocalPoint())
    return np.array([(b[0] + b[1]) / 2, (b[2] + b[3]) / 2, (b[4] + b[5]) / 2])


def _corners(b) -> np.ndarray:
    return np.array([(x, y, z) for x in b[:2] for y in b[2:4] for z in b[4:6]])


def fully_visible(renderer, samples: int = 4000) -> bool:
    """Ist das ganze Modell im Bild? Erst über den Hüllquader, ragt der hinaus, über Punkte der Oberflächen."""
    from vtkmodules.util.numpy_support import vtk_to_numpy

    m = renderer.GetActiveCamera().GetCompositeProjectionTransformMatrix(renderer.GetTiledAspectRatio(), -1, 1)
    m = np.array([[m.GetElement(i, j) for j in range(4)] for i in range(4)])

    def inside(pts) -> bool:
        q = np.c_[pts, np.ones(len(pts))] @ m.T
        return bool((np.abs(q[:, :2]) <= np.abs(q[:, 3:]) * 1.001).all() and (q[:, 3] > 0).all())

    b = renderer.ComputeVisiblePropBounds()
    if b[0] > b[1] or inside(_corners(b)):
        return True
    props = renderer.GetViewProps()
    for i in range(props.GetNumberOfItems()):
        a = props.GetItemAsObject(i)
        box = a.GetBounds() if a.GetVisibility() and a.GetUseBounds() else None
        if not box or box[0] > box[1] or inside(_corners(box)):
            continue
        mapper = a.GetMapper() if hasattr(a, "GetMapper") else None
        data = mapper.GetInputDataObject(0, 0) if mapper is not None else None
        points = data.GetPoints() if hasattr(data, "GetPoints") else None
        if points is None or not points.GetNumberOfPoints():
            return False
        pts = vtk_to_numpy(points.GetData())
        pts = pts[:: max(1, len(pts) // samples)].astype(float)
        t = a.GetMatrix()
        t = np.array([[t.GetElement(r, c) for c in range(4)] for r in range(4)])
        if not inside(pts @ t[:3, :3].T + t[:3, 3]):
            return False
    return True


def nearest_visible(renderer, x: float, y: float):
    """Weltpunkt der gezeichneten Fläche, die dem Bildpunkt am nächsten liegt, oder ``None``. Liest die
    Tiefenkarte des gezeigten Bildes; das dauert auch bei Modellen mit Millionen Dreiecken nur Millisekunden."""
    import vtk
    from vtkmodules.util.numpy_support import vtk_to_numpy

    win = renderer.GetRenderWindow()
    w, h = win.GetSize()
    buffer = vtk.vtkFloatArray()
    if win.GetZbufferData(0, 0, w - 1, h - 1, buffer) != 1 or buffer.GetNumberOfTuples() != w * h:
        return None
    z = np.array(vtk_to_numpy(buffer)).reshape(h, w)
    others = win.GetRenderers()
    for i in range(others.GetNumberOfItems()):                    # Achsenkreuz unten links zählt nicht
        x0, y0, x1, y1 = others.GetItemAsObject(i).GetViewport()
        if (x1 - x0) * (y1 - y0) < 0.5:
            z[int(y0 * h):int(np.ceil(y1 * h)), int(x0 * w):int(np.ceil(x1 * w))] = 1.0
    rows, cols = np.nonzero((z > 0.0) & (z < 1.0))
    if not len(rows):
        return None
    i = int(np.argmin((cols - x) ** 2 + (rows - y) ** 2))
    return to_world(renderer, cols[i], rows[i], float(z[rows[i], cols[i]]))


class Hooks:
    """Was die Steuerung vom Fenster braucht. Diese Fassung kommt ohne Fenster aus (Tests, Bilder)."""

    def __init__(self, renderer_getter):
        self.renderer = renderer_getter

    def pick(self, x: int, y: int):
        """Weltpunkt der sichtbaren Fläche am Bildpunkt oder ``None``."""
        import vtk

        picker = vtk.vtkCellPicker()
        picker.SetTolerance(0.0005)
        return picker.GetPickPosition() if picker.Pick(x, y, 0, self.renderer()) and picker.GetCellId() >= 0 else None

    def before_change(self) -> None:
        """Ansicht ändert sich gleich („Vorherige Ansicht“)."""

    def mark(self, point, chosen: bool = False) -> None:
        """Drehpunkt zeigen (``None``: ausblenden). ``chosen``: vom Anwender angeklickt."""

    def cursor(self, kind: str | None) -> None:
        """Mauszeiger beim Ziehen: rotate, pan, zoom, roll oder ``None``."""

    def fit(self) -> None:
        fit_view(self.renderer())

    def command(self, name: str, shift: bool = False) -> None:
        """Taste: Name einer Standardansicht, ``normal``, ``previous`` oder ``menu``."""

    def context_menu(self, x: int, y: int) -> None:
        """Rechtsklick ohne Ziehen."""

    def gesture(self, start: tuple | None, pos: tuple | None = None) -> None:
        """Rechte Taste wird gezogen (``None``: losgelassen)."""


class _Control:
    """Zustand einer Maussteuerung; die Beobachter des Stils rufen die Methoden auf."""

    def __init__(self, style, options: MouseOptions, hooks: Hooks):
        self.style, self.opt, self.hooks = style, options, hooks
        self.entity = None            # mit der Mausradtaste gewählter Drehpunkt
        self.pivot = None             # Drehpunkt der laufenden Drehung
        self.start = self.last = None
        self.moved = self.double = self.sets_point = False
        self.right_start = None
        self.gesturing = False
        self.zoom_target = None       # (Weltpunkt, Mausposition, Kamera danach)
        self.last_wheel = 0.0

    @property
    def renderer(self):
        return self.hooks.renderer()

    def visible_point(self, x: int, y: int):
        """Sichtbare Stelle, um die gedreht wird, wenn das Modell über den Rand ragt: unter dem Zeiger, sonst die
        nächste daneben. Durchscheinendes steht nicht in der Tiefenkarte und wird einzeln gesucht."""
        hit = nearest_visible(self.renderer, x, y)
        return hit if hit is not None else self.hooks.pick(x, y)

    # ---- Taste, die dreht, verschiebt oder zoomt
    def down(self, action: str, sets_point: bool = False):
        """``sets_point``: ein Klick ohne Ziehen wählt den Drehpunkt (nur die Mausradtaste)."""
        def handler(style, _ev):
            self.sets_point = sets_point
            iren = style.GetInteractor()
            x, y = iren.GetEventPosition()
            style.FindPokedRenderer(x, y)
            self.start = self.last = (x, y)
            self.moved, self.pivot = False, None
            self.double = iren.GetRepeatCount() > 0
            kind = ("pan" if iren.GetControlKey() else "roll" if iren.GetAltKey() else
                    "zoom" if iren.GetShiftKey() else action)
            {"pan": style.StartPan, "roll": style.StartSpin, "zoom": style.StartDolly}.get(kind, style.StartRotate)()
            self.hooks.cursor(kind)
        return handler

    def move(self, style, _ev) -> None:
        iren = style.GetInteractor()
        x, y = iren.GetEventPosition()
        if self.right_start is not None:
            if self.gesturing or math.dist(self.right_start, (x, y)) > CLICK_TOLERANCE:
                self.gesturing = True
                self.hooks.gesture(self.right_start, (x, y))
            return
        state = style.GetState()
        if state not in (_ROTATE, _PAN, _SPIN, _DOLLY) or self.start is None:
            style.OnMouseMove()
            return
        if not self.moved:
            if math.dist(self.start, (x, y)) <= CLICK_TOLERANCE:
                return
            self.moved = True
            self.hooks.before_change()
        if state in (_PAN, _DOLLY):
            style.OnMouseMove()
            return
        ren = self.renderer
        cam = ren.GetActiveCamera()
        if self.pivot is None:
            self.pivot = self.entity
            if self.pivot is None and not fully_visible(ren):
                self.pivot = self.visible_point(*self.start)
                self.hooks.mark(self.pivot)
            if self.pivot is None:
                self.pivot = model_center(ren)
        if state == _ROTATE:
            per_pixel = TURN * self.opt.rotate_speed / (sum(ren.GetSize()) / 2.0)
            turn(cam, self.pivot, (x - self.last[0]) * per_pixel, (y - self.last[1]) * per_pixel)
        else:
            cx, cy, _z = to_display(ren, self.pivot)
            a0 = math.atan2(self.last[1] - cy, self.last[0] - cx)
            a1 = math.atan2(y - cy, x - cx)
            rotate_about(cam, self.pivot, _axes(cam)[2], math.degrees(a1 - a0))
        self.last = (x, y)
        ren.ResetCameraClippingRange()
        iren.Render()

    def up(self, style, _ev) -> None:
        state = style.GetState()
        {_ROTATE: style.EndRotate, _PAN: style.EndPan, _SPIN: style.EndSpin,
         _DOLLY: style.EndDolly}.get(state, lambda: None)()
        self.hooks.cursor(None)
        if self.start is None:
            return
        start, self.start = self.start, None
        if self.moved:
            if state in (_ROTATE, _SPIN):               # SolidWorks: die Auswahl gilt für eine Drehung
                self.entity = None
                self.hooks.mark(None)
        elif self.double and self.opt.double_click_fit:
            self.entity = None
            self.hooks.mark(None)
            self.fit()
        elif state == _ROTATE and self.sets_point and not self.double:
            hit = self.hooks.pick(*start)
            self.entity = None if hit is None else np.array(hit)
            self.hooks.mark(self.entity, chosen=True)

    def fit(self) -> None:
        self.hooks.before_change()
        self.hooks.fit()
        self.style.GetInteractor().Render()

    # ---- rechte Taste
    def right_down(self, style, _ev) -> None:
        self.right_start, self.gesturing = style.GetInteractor().GetEventPosition(), False

    def right_up(self, _style, _ev) -> None:
        start, self.right_start = self.right_start, None
        if self.gesturing:
            self.gesturing = False
            self.hooks.gesture(None)
        elif start is not None:
            self.hooks.context_menu(*start)

    # ---- Mausrad
    def wheel(self, x: float, y: float, steps: float) -> None:
        """``steps``: Rasten, + = vom Anwender weg. SolidWorks: weg = heraus, her = heran."""
        ren = self.renderer
        if ren is None or not steps:
            return
        now = time.monotonic()
        if now - self.last_wheel > 1.0:                   # ein Zug am Rad = eine „vorherige Ansicht“
            self.hooks.before_change()
        self.last_wheel = now
        closer = (steps < 0) != self.opt.invert_wheel
        factor = self.opt.wheel_factor ** abs(steps)
        cam = ren.GetActiveCamera()
        if closer and self.opt.zoom_at_cursor:
            t = self.zoom_target           # dieselbe Stelle weiter zur Mitte holen, solange der Zeiger ruht
            if t is None or math.dist(t[1], (x, y)) > CLICK_TOLERANCE or t[2] != camera_state(cam):
                t = (to_world(ren, x, y, to_display(ren, cam.GetFocalPoint())[2]), (x, y), None)
            zoom_at(ren, *to_display(ren, t[0])[:2], factor, to_center=True)
            self.zoom_target = (t[0], t[1], camera_state(cam))
        else:
            w, h = ren.GetSize()
            zoom_at(ren, w / 2.0, h / 2.0, factor if closer else 1.0 / factor)
        self.style.GetInteractor().Render()

    # ---- Tastatur
    def key(self, style, _ev) -> None:
        iren, ren = style.GetInteractor(), self.renderer
        sym = iren.GetKeySym() or ""
        if ren is None:
            return
        ctrl, shift, alt = iren.GetControlKey(), iren.GetShiftKey(), iren.GetAltKey()
        cam = ren.GetActiveCamera()
        if sym in ("Left", "Right", "Up", "Down"):
            sx, sy = {"Left": -1, "Right": 1}.get(sym, 0), {"Up": 1, "Down": -1}.get(sym, 0)
            self.hooks.before_change()
            if ctrl:
                w, h = ren.GetSize()
                f = np.array(cam.GetFocalPoint())
                x, y, z = to_display(ren, f)
                d = to_world(ren, x - sx * w * 0.05, y - sy * h * 0.05, z) - f
                cam.SetFocalPoint(*(f + d))
                cam.SetPosition(*(np.array(cam.GetPosition()) + d))
            elif alt:
                rotate_about(cam, model_center(ren), _axes(cam)[2], -KEY_STEP * (sx or sy))
            else:
                step = 90.0 if shift else KEY_STEP
                turn(cam, model_center(ren), sx * step, sy * step)
        elif sym.lower() == "z" and ctrl and shift:
            self.hooks.command("previous")
        elif ctrl and sym in "12345678" and sym:
            self.hooks.command([*VIEW_LABELS, "normal"][int(sym) - 1])
        elif ctrl or alt:
            return
        elif sym.lower() == "z":
            self.hooks.before_change()
            w, h = ren.GetSize()
            zoom_at(ren, w / 2, h / 2, KEY_ZOOM if shift else 1.0 / KEY_ZOOM)
        elif sym.lower() == "f":
            self.fit()
        elif sym == "space":
            self.hooks.command("menu")
        else:
            return
        ren.ResetCameraClippingRange()
        iren.Render()


def solidworks_style(renderer_getter, options: MouseOptions | None = None, hooks: Hooks | None = None):
    """Interaktionsstil wie SolidWorks; ``renderer_getter()`` liefert den aktiven Renderer."""
    import vtk

    opt = options or MouseOptions()
    style = vtk.vtkInteractorStyleTrackballCamera()
    c = _Control(style, opt, hooks or Hooks(renderer_getter))

    def noop(_obj, _ev):
        """Linke Taste wählt nur (macht die Ansicht); Buchstaben haben nicht die Bedeutung aus VTK."""

    def wheel(steps):
        return lambda obj, _ev: c.wheel(*obj.GetInteractor().GetEventPosition(), steps)

    left = (noop, noop) if opt.left == "select" else (c.down(opt.left), c.up)
    for event, handler in (
            ("MiddleButtonPressEvent", c.down(opt.middle, sets_point=True)), ("MiddleButtonReleaseEvent", c.up),
            ("LeftButtonPressEvent", left[0]), ("LeftButtonReleaseEvent", left[1]),
            ("RightButtonPressEvent", c.right_down if opt.gestures else noop),
            ("RightButtonReleaseEvent", c.right_up if opt.gestures else lambda o, e: c.hooks.context_menu(
                *o.GetInteractor().GetEventPosition())),
            ("MouseMoveEvent", c.move), ("KeyPressEvent", c.key), ("CharEvent", noop),
            ("MouseWheelForwardEvent", wheel(1)), ("MouseWheelBackwardEvent", wheel(-1))):
        style.AddObserver(event, handler)
    style.control = c
    return style


def install(plotter, options: MouseOptions | None = None, hooks: Hooks | None = None) -> object | None:
    """Stil im PyVista-/pyvistaqt-Plotter setzen; liefert den Stil (Referenz halten)."""
    try:
        style = solidworks_style(lambda: plotter.renderer, options, hooks)
        plotter.iren.style = style     # auch PyVista merkt ihn sich; sonst setzt update_style() wieder den VTK-Standard
        plotter.iren.interactor.SetInteractorStyle(style)
        style.SetDefaultRenderer(plotter.renderer)
        plotter.iren.clear_key_event_callbacks()       # PyVista: Pfeil hoch/runter zoomt, q beendet …
        return style
    except Exception:  # noqa: BLE001 – Standardsteuerung bleibt
        return None


__all__ = ["install", "solidworks_style", "zoom_at", "WHEEL_FACTOR", "MouseOptions", "PRESETS", "Hooks", "VIEWS",
           "VIEW_LABELS", "view_vectors", "view_along"]
