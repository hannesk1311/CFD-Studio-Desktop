"""Einfache, gezeichnete Symbole für Analysebaum und Werkzeugleisten.

Ohne Bilddateien: jedes Symbol wird mit QPainter auf 64×64 Pixel gezeichnet
und skaliert sauber. Farben angelehnt an die Rollenfarben der 3D-Ansicht
(Einlass blau, Auslass rot, Wand grau, lokales Netz orange).
"""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

BLUE, RED, GREY, ORANGE = "#1f6fd1", "#d0362a", "#8a939c", "#f08a24"
GREEN, PURPLE, DARK, YELLOW = "#2e8b57", "#7b3fa0", "#37474f", "#f2c12e"
# Statussymbole (bestanden / nicht bestanden / Hinweis): dieselben Farben wie die Statustexte der Tabellen
STATUS_OK, STATUS_FAIL, STATUS_WARN = "#1f7a33", "#b3261e", "#b86e00"


def _pen(color: str, width: float = 4.0) -> QPen:
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    return pen


def _arrow(p: QPainter, x0, y0, x1, y1, color: str, width: float = 6.0) -> None:
    import math

    p.setPen(_pen(color, width))
    p.drawLine(QPointF(x0, y0), QPointF(x1, y1))
    ang = math.atan2(y1 - y0, x1 - x0)
    head = 14
    pts = [QPointF(x1, y1),
           QPointF(x1 - head * math.cos(ang - 0.5), y1 - head * math.sin(ang - 0.5)),
           QPointF(x1 - head * math.cos(ang + 0.5), y1 - head * math.sin(ang + 0.5))]
    p.setBrush(QBrush(QColor(color)))
    p.drawPolygon(QPolygonF(pts))


def _draw(name: str, p: QPainter) -> None:
    p.setBrush(Qt.NoBrush)
    if name == "project":
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("#e3eaf2"))
        p.drawRoundedRect(QRectF(8, 14, 48, 40), 4, 4)
        p.drawLine(QPointF(8, 24), QPointF(56, 24))
    elif name == "inputs":
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("#fff7e0"))
        p.drawRect(QRectF(14, 8, 36, 48))
        for y in (20, 30, 40):
            p.drawLine(QPointF(20, y), QPointF(44, y))
    elif name == "results":
        p.setPen(_pen(DARK, 3))
        for i, (h, c) in enumerate(((20, BLUE), (34, GREEN), (46, ORANGE))):
            p.setBrush(QColor(c))
            p.drawRect(QRectF(10 + i * 16, 56 - h, 12, h))
    elif name == "geometry":
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("#c9d6e3"))
        p.drawPolygon(QPolygonF([QPointF(32, 6), QPointF(56, 18), QPointF(56, 46), QPointF(32, 58),
                                 QPointF(8, 46), QPointF(8, 18)]))
        p.drawLine(QPointF(32, 30), QPointF(32, 58))
        p.drawLine(QPointF(32, 30), QPointF(8, 18))
        p.drawLine(QPointF(32, 30), QPointF(56, 18))
    elif name == "regions":
        for x, c in ((20, RED), (42, BLUE)):
            path = QPainterPath()
            path.moveTo(x, 10)
            path.cubicTo(x + 16, 30, x + 14, 54, x, 54)
            path.cubicTo(x - 14, 54, x - 16, 30, x, 10)
            p.setPen(_pen(DARK, 3))
            p.setBrush(QColor(c))
            p.drawPath(path)
    elif name == "physics":
        p.setPen(_pen(BLUE, 4))
        path = QPainterPath()
        for y in (18, 32, 46):
            path.moveTo(6, y)
            path.cubicTo(20, y - 10, 36, y + 10, 52, y)
        p.drawPath(path)
        _arrow(p, 46, 46, 58, 46, BLUE, 4)
    elif name == "mesh":
        p.setPen(_pen(DARK, 3))
        for k in range(4):
            p.drawLine(QPointF(8 + k * 16, 8), QPointF(8 + k * 16, 56))
            p.drawLine(QPointF(8, 8 + k * 16), QPointF(56, 8 + k * 16))
        p.setPen(_pen(ORANGE, 2))
        p.drawLine(QPointF(40, 8), QPointF(40, 56))
        p.drawLine(QPointF(8, 40), QPointF(56, 40))
    elif name == "solver":
        p.setPen(_pen(DARK, 5))
        p.setBrush(QColor("#dfe6ec"))
        p.drawEllipse(QRectF(12, 12, 40, 40))
        p.setPen(_pen(RED, 5))
        p.drawLine(QPointF(32, 32), QPointF(44, 20))
        p.setBrush(QColor(DARK))
        p.drawEllipse(QRectF(28, 28, 8, 8))
    elif name == "runs" or name == "run":
        p.setPen(_pen(GREEN, 3))
        p.setBrush(QColor(GREEN))
        p.drawPolygon(QPolygonF([QPointF(16, 8), QPointF(54, 32), QPointF(16, 56)]))
    elif name == "stop":
        p.setPen(_pen(RED, 3))
        p.setBrush(QColor(RED))
        p.drawRoundedRect(QRectF(12, 12, 40, 40), 4, 4)
    elif name == "cut":
        p.setPen(_pen(DARK, 3))
        p.setBrush(QColor("#9ecbff"))
        p.drawPolygon(QPolygonF([QPointF(6, 46), QPointF(24, 14), QPointF(58, 18), QPointF(40, 50)]))
        p.setPen(_pen(RED, 4))
        p.drawLine(QPointF(22, 34), QPointF(42, 32))
    elif name == "surface":
        p.setPen(_pen(DARK, 3))
        grad_cols = (BLUE, GREEN, YELLOW, RED)
        for i, c in enumerate(grad_cols):
            p.setBrush(QColor(c))
            p.drawRect(QRectF(8 + i * 12, 18, 12, 28))
    elif name == "iso":
        p.setPen(_pen(PURPLE, 4))
        p.setBrush(QColor("#d7b8ea"))
        path = QPainterPath()
        path.moveTo(8, 40)
        path.cubicTo(18, 6, 46, 6, 56, 40)
        path.cubicTo(44, 54, 20, 54, 8, 40)
        p.drawPath(path)
    elif name == "trajectories":
        for y, c in ((16, BLUE), (32, GREEN), (48, RED)):
            p.setPen(_pen(c, 4))
            path = QPainterPath()
            path.moveTo(6, y)
            path.cubicTo(24, y - 12, 40, y + 12, 58, y)
            p.drawPath(path)
    elif name == "values":
        p.setPen(_pen(DARK, 4))
        p.drawLine(QPointF(10, 8), QPointF(10, 54))
        p.drawLine(QPointF(10, 54), QPointF(58, 54))
        p.setPen(_pen(BLUE, 4))
        p.drawPolyline(QPolygonF([QPointF(14, 44), QPointF(26, 30), QPointF(38, 36), QPointF(54, 14)]))
    elif name == "inlet":
        _arrow(p, 6, 32, 46, 32, BLUE)
        p.setPen(_pen(GREY, 6))
        p.drawLine(QPointF(54, 10), QPointF(54, 54))
    elif name == "outlet":
        p.setPen(_pen(GREY, 6))
        p.drawLine(QPointF(10, 10), QPointF(10, 54))
        _arrow(p, 18, 32, 58, 32, RED)
    elif name == "wall":
        p.setPen(_pen(DARK, 3))
        p.setBrush(QColor(GREY))
        p.drawRect(QRectF(8, 22, 48, 20))
        p.setPen(_pen(RED, 3))
        for x in (16, 30, 44):
            p.drawLine(QPointF(x, 18), QPointF(x + 6, 8))
    elif name == "refine":
        p.setPen(_pen(ORANGE, 3))
        p.setBrush(QColor("#fde3c8"))
        p.drawRect(QRectF(10, 10, 44, 44))
        for k in (21, 32, 43):
            p.drawLine(QPointF(k, 10), QPointF(k, 54))
            p.drawLine(QPointF(10, k), QPointF(54, k))
    elif name == "lid":                        # Deckel auf einem Rohrende
        p.setPen(_pen(DARK, 3))
        p.setBrush(QColor("#dfe6ec"))
        p.drawRect(QRectF(14, 26, 36, 32))
        p.setPen(_pen("#2f9e44", 3))
        p.setBrush(QColor("#c3ecc9"))
        p.drawRect(QRectF(8, 12, 48, 12))
    elif name == "leak":                       # Weg durch einen Spalt nach außen
        p.setPen(_pen(DARK, 6))
        p.drawLine(QPointF(32, 6), QPointF(32, 24))
        p.drawLine(QPointF(32, 42), QPointF(32, 58))
        _arrow(p, 8, 33, 54, 33, RED, 5)
    elif name == "wizard":
        p.setPen(_pen(DARK, 5))
        p.drawLine(QPointF(10, 54), QPointF(42, 22))
        p.setPen(_pen(YELLOW, 3))
        p.setBrush(QColor(YELLOW))
        star = QPolygonF([QPointF(46, 6), QPointF(50, 16), QPointF(60, 18), QPointF(52, 25), QPointF(54, 36),
                          QPointF(46, 30), QPointF(38, 36), QPointF(40, 25), QPointF(32, 18), QPointF(42, 16)])
        p.drawPolygon(star)
    elif name == "clone":
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("#e3eaf2"))
        p.drawRoundedRect(QRectF(8, 8, 34, 34), 3, 3)
        p.setBrush(QColor("white"))
        p.drawRoundedRect(QRectF(22, 22, 34, 34), 3, 3)
        p.setPen(_pen(BLUE, 4))
        p.drawLine(QPointF(39, 30), QPointF(39, 48))
        p.drawLine(QPointF(30, 39), QPointF(48, 39))
    elif name == "report":
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("white"))
        p.drawRect(QRectF(14, 6, 36, 52))
        p.setPen(_pen(RED, 4))
        p.drawLine(QPointF(20, 18), QPointF(44, 18))
        p.setPen(_pen(GREY, 3))
        for y in (28, 36, 44):
            p.drawLine(QPointF(20, y), QPointF(44, y))
    elif name == "ok":                         # Status: bestanden / konvergiert
        p.setPen(_pen(STATUS_OK, 9))
        p.drawPolyline(QPolygonF([QPointF(12, 34), QPointF(26, 48), QPointF(52, 16)]))
    elif name == "fail":                       # Status: nicht bestanden
        p.setPen(_pen(STATUS_FAIL, 9))
        p.drawLine(QPointF(14, 14), QPointF(50, 50))
        p.drawLine(QPointF(50, 14), QPointF(14, 50))
    elif name == "warn":                       # Status: Hinweis, prüfen
        p.setPen(_pen(STATUS_WARN, 6))
        p.setBrush(QColor(STATUS_WARN))
        p.drawPolygon(QPolygonF([QPointF(32, 7), QPointF(58, 54), QPointF(6, 54)]))
        p.setPen(_pen("white", 6))
        p.drawLine(QPointF(32, 24), QPointF(32, 40))
        p.drawPoint(QPointF(32, 47))
    elif name == "material":                   # Werkstoff: drei Blöcke
        p.setPen(_pen(DARK, 3))
        for x, y, c in ((8, 34, "#b9c2cb"), (34, 34, "#d9a066"), (21, 10, "#8fb7dd")):
            p.setBrush(QColor(c))
            p.drawRect(QRectF(x, y, 22, 22))
    elif name == "goal":                       # Zielgröße: Zielfahne
        p.setPen(_pen(DARK, 5))
        p.drawLine(QPointF(16, 8), QPointF(16, 58))
        p.setPen(_pen(GREEN, 3))
        p.setBrush(QColor(GREEN))
        p.drawPolygon(QPolygonF([QPointF(18, 10), QPointF(54, 20), QPointF(18, 34)]))
    elif name == "equation":                   # Gleichungsziel: Zielfahne mit Rechenzeichen
        p.setPen(_pen(DARK, 5))
        p.drawLine(QPointF(12, 8), QPointF(12, 58))
        p.setPen(_pen(GREEN, 3))
        p.setBrush(QColor(GREEN))
        p.drawPolygon(QPolygonF([QPointF(14, 10), QPointF(40, 18), QPointF(14, 28)]))
        p.setPen(_pen(DARK, 6))
        for y in (42, 54):
            p.drawLine(QPointF(30, y), QPointF(56, y))
    elif name == "xy":                         # XY-Diagramm: Achsen mit Kurve
        p.setPen(_pen(DARK, 5))
        p.drawLine(QPointF(10, 8), QPointF(10, 54))
        p.drawLine(QPointF(10, 54), QPointF(58, 54))
        path = QPainterPath(QPointF(16, 46))
        path.cubicTo(QPointF(28, 4), QPointF(36, 60), QPointF(56, 14))
        p.setPen(_pen(BLUE, 5))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
    elif name == "point":                      # Punktparameter: Fadenkreuz
        p.setPen(_pen(DARK, 4))
        for a, b in (((32, 6), (32, 20)), ((32, 44), (32, 58)), ((6, 32), (20, 32)), ((44, 32), (58, 32))):
            p.drawLine(QPointF(*a), QPointF(*b))
        p.setPen(_pen(RED, 3))
        p.setBrush(QColor(RED))
        p.drawEllipse(QRectF(24, 24, 16, 16))
    elif name == "area":                       # Oberflächenparameter: gewählte Fläche eines Quaders
        p.setPen(_pen(DARK, 3))
        p.setBrush(QColor("#d6dce2"))
        p.drawPolygon(QPolygonF([QPointF(42, 22), QPointF(56, 8), QPointF(56, 42), QPointF(42, 56)]))
        p.drawPolygon(QPolygonF([QPointF(8, 22), QPointF(22, 8), QPointF(56, 8), QPointF(42, 22)]))
        p.setBrush(QColor(YELLOW))
        p.drawRect(QRectF(8, 22, 34, 34))
    elif name == "volume":                     # Volumenparameter: ganzer Quader
        p.setPen(_pen(DARK, 3))
        for pts, c in ((((8, 22), (42, 22), (42, 56), (8, 56)), "#8fb7dd"),
                       (((8, 22), (22, 8), (56, 8), (42, 22)), "#b9d4ee"),
                       (((42, 22), (56, 8), (56, 42), (42, 56)), "#6a9bcb")):
            p.setBrush(QColor(c))
            p.drawPolygon(QPolygonF([QPointF(*q) for q in pts]))
    elif name == "animation":                  # Animation: Bild mit Abspielzeichen
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("#ffffff"))
        p.drawRect(QRectF(8, 12, 48, 40))
        p.setPen(_pen(BLUE, 3))
        p.setBrush(QColor(BLUE))
        p.drawPolygon(QPolygonF([QPointF(25, 22), QPointF(43, 32), QPointF(25, 42)]))
    elif name == "domain":                     # Rechengebiet: Drahtquader
        p.setPen(_pen(DARK, 4))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(8, 22, 34, 34))
        for a, b in (((8, 22), (22, 8)), ((42, 22), (56, 8)), ((42, 56), (56, 42)), ((22, 8), (56, 8)),
                     ((56, 8), (56, 42))):
            p.drawLine(QPointF(*a), QPointF(*b))
    elif name == "heat":                       # Wärmequelle: drei aufsteigende Wellen
        p.setPen(_pen(RED, 5))
        p.setBrush(Qt.NoBrush)
        for x in (16, 32, 48):
            wave = QPainterPath(QPointF(x, 56))
            wave.cubicTo(QPointF(x - 14, 42), QPointF(x + 14, 24), QPointF(x, 8))
            p.drawPath(wave)
    elif name == "contact":                    # Kontaktwiderstand: Fuge zwischen zwei Blöcken
        p.setPen(_pen(DARK, 3))
        for y, c in ((8, "#b9c2cb"), (38, "#d9a066")):
            p.setBrush(QColor(c))
            p.drawRect(QRectF(10, y, 44, 18))
        p.setPen(_pen(RED, 5))
        p.drawLine(QPointF(6, 32), QPointF(58, 32))
    elif name == "porous":                     # poröses Medium: Lochblech
        p.setPen(_pen(DARK, 3))
        p.setBrush(QColor("#b9c2cb"))
        p.drawRect(QRectF(8, 8, 48, 48))
        p.setBrush(QColor("#ffffff"))
        for x in (19, 32, 45):
            for y in (19, 32, 45):
                p.drawEllipse(QPointF(x, y), 4, 4)
    elif name == "fan":                        # Innenlüfter: Ring mit drei Flügeln
        p.setPen(_pen(DARK, 4))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(32, 32), 26, 26)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#1f6fd1"))
        for start in (90, 210, 330):
            p.drawPie(QRectF(11, 11, 42, 42), start * 16, 55 * 16)
        p.setBrush(QColor(DARK))
        p.drawEllipse(QPointF(32, 32), 5, 5)
    elif name == "study":                      # Netzstudie: grob und fein
        p.setPen(_pen(DARK, 3))
        p.setBrush(QColor("white"))
        p.drawRect(QRectF(6, 14, 24, 36))
        p.drawRect(QRectF(34, 14, 24, 36))
        p.drawLine(QPointF(6, 32), QPointF(30, 32))
        p.setPen(_pen(BLUE, 2))
        for y in (23, 32, 41):
            p.drawLine(QPointF(34, y), QPointF(58, y))
        for x in (42, 50):
            p.drawLine(QPointF(x, 14), QPointF(x, 50))
    elif name == "fem":                        # Festigkeit: gebogener Balken
        p.setPen(_pen(DARK, 6))
        p.drawLine(QPointF(8, 8), QPointF(8, 56))
        path = QPainterPath()
        path.moveTo(8, 24)
        path.cubicTo(28, 24, 44, 30, 56, 46)
        p.setPen(_pen(BLUE, 8))
        p.drawPath(path)
        _arrow(p, 50, 8, 50, 28, RED, 5)
    elif name == "monitor":                    # Rechenmonitor
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("white"))
        p.drawRoundedRect(QRectF(6, 10, 52, 36), 3, 3)
        p.drawLine(QPointF(22, 56), QPointF(42, 56))
        p.setBrush(Qt.NoBrush)
        p.setPen(_pen(RED, 4))
        p.drawPolyline(QPolygonF([QPointF(13, 18), QPointF(24, 32), QPointF(34, 37), QPointF(51, 39)]))
    elif name == "tree":                       # Reiter „Analysebaum“
        p.setPen(_pen(DARK, 4))
        p.drawPolyline(QPolygonF([QPointF(16, 18), QPointF(16, 50), QPointF(30, 50)]))
        p.drawLine(QPointF(16, 34), QPointF(30, 34))
        p.setBrush(QColor("#f2c12e"))
        p.drawRect(QRectF(8, 6, 18, 12))
        p.setBrush(QColor("#c9d6e3"))
        p.drawRect(QRectF(30, 28, 24, 11))
        p.drawRect(QRectF(30, 45, 24, 11))
    elif name == "properties":                 # Reiter „Eigenschaften“
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("white"))
        p.drawRect(QRectF(10, 6, 44, 52))
        p.setPen(_pen(BLUE, 5))
        p.drawLine(QPointF(17, 17), QPointF(47, 17))
        p.setPen(_pen(GREY, 4))
        for y in (30, 40, 50):
            p.drawLine(QPointF(17, y), QPointF(26, y))
            p.drawLine(QPointF(33, y), QPointF(47, y))
    elif name == "fit":                        # Ansicht: alles einpassen
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("white"))
        p.drawEllipse(QRectF(8, 8, 36, 36))
        p.setPen(_pen(DARK, 8))
        p.drawLine(QPointF(42, 42), QPointF(56, 56))
        p.setPen(_pen(BLUE, 4))
        p.drawRect(QRectF(18, 20, 16, 12))
    elif name in ("view_iso", "view_front", "view_top", "view_right"):      # Würfel, gewählte Seite farbig
        faces = {"view_front": [(8, 22), (38, 22), (38, 56), (8, 56)],
                 "view_top": [(8, 22), (24, 8), (56, 8), (38, 22)],
                 "view_right": [(38, 22), (56, 8), (56, 40), (38, 56)]}
        p.setPen(_pen(DARK, 3))
        for key, pts in faces.items():
            p.setBrush(QColor(BLUE if name in (key, "view_iso") else "white"))
            p.drawPolygon(QPolygonF([QPointF(*q) for q in pts]))
    elif name == "zoom_area":                  # Ausschnitt vergrößern
        p.setPen(_pen(BLUE, 4))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(6, 6, 38, 30))
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("white"))
        p.drawEllipse(QRectF(24, 22, 24, 24))
        p.setPen(_pen(DARK, 7))
        p.drawLine(QPointF(46, 44), QPointF(57, 55))
    elif name == "view_previous":              # vorherige Ansicht
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("white"))
        p.drawEllipse(QRectF(22, 20, 26, 26))
        p.setPen(_pen(DARK, 7))
        p.drawLine(QPointF(46, 44), QPointF(57, 55))
        p.setPen(_pen(BLUE, 5))
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(8, 8, 40, 40), 60 * 16, 125 * 16)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(BLUE))
        p.drawPolygon(QPolygonF([QPointF(1, 26), QPointF(17, 26), QPointF(9, 40)]))
    elif name == "edges":                      # Modellkanten
        p.setPen(_pen(DARK, 5))
        p.drawPolygon(QPolygonF([QPointF(8, 22), QPointF(38, 22), QPointF(38, 56), QPointF(8, 56)]))
        p.drawPolyline(QPolygonF([QPointF(8, 22), QPointF(24, 8), QPointF(56, 8), QPointF(56, 40),
                                  QPointF(38, 56)]))
        p.drawLine(QPointF(38, 22), QPointF(56, 8))
    elif name == "callout":                    # Fahne an einer Randbedingung
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("white"))
        p.drawRect(QRectF(16, 8, 42, 24))
        p.drawLine(QPointF(24, 32), QPointF(10, 54))
        p.setPen(_pen(BLUE, 4))
        p.drawLine(QPointF(24, 16), QPointF(50, 16))
        p.drawLine(QPointF(24, 24), QPointF(42, 24))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(RED))
        p.drawEllipse(QRectF(4, 48, 12, 12))
    elif name == "probe":                      # Sonde: Fadenkreuz mit Wertfahne
        p.setPen(_pen(DARK, 4))
        p.drawEllipse(QRectF(6, 30, 26, 26))
        p.drawLine(QPointF(19, 24), QPointF(19, 62))
        p.drawLine(QPointF(0, 43), QPointF(38, 43))
        p.setBrush(QColor("white"))
        p.drawRect(QRectF(30, 8, 30, 20))
        p.setPen(_pen(BLUE, 4))
        p.drawLine(QPointF(36, 18), QPointF(54, 18))
    elif name == "minmax":                     # Min/Max: Punkte unten und oben an einer Kurve
        p.setPen(_pen(DARK, 4))
        p.drawPolyline(QPolygonF([QPointF(6, 46), QPointF(18, 52), QPointF(40, 14), QPointF(58, 22)]))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(BLUE))
        p.drawEllipse(QRectF(10, 44, 16, 16))
        p.setBrush(QColor(RED))
        p.drawEllipse(QRectF(32, 6, 16, 16))
    elif name == "transparency":               # zwei übereinander liegende Flächen
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("#c3cbd4"))
        p.drawRect(QRectF(8, 8, 34, 34))
        fill = QColor(BLUE)
        fill.setAlpha(90)
        p.setBrush(fill)
        p.drawRect(QRectF(22, 22, 34, 34))
    elif name == "cut_drag":                   # Schnittebene mit Pfeil
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("#c3cbd4"))
        p.drawPolygon(QPolygonF([QPointF(8, 20), QPointF(30, 8), QPointF(30, 46), QPointF(8, 58)]))
        p.setPen(_pen(ORANGE, 6))
        p.drawLine(QPointF(20, 33), QPointF(56, 33))
        p.drawPolyline(QPolygonF([QPointF(46, 23), QPointF(56, 33), QPointF(46, 43)]))
    elif name == "layer_contours":             # Anzeige: farbige Flächen
        ramp = QLinearGradient(8, 56, 56, 8)
        for at, color in ((0.0, "#1f4fd8"), (0.35, "#19b7b7"), (0.6, "#7ac943"), (0.8, "#f4d03f"), (1.0, "#d0362a")):
            ramp.setColorAt(at, QColor(color))
        p.setPen(_pen(DARK, 3))
        p.setBrush(QBrush(ramp))
        p.drawRect(QRectF(8, 8, 48, 48))
    elif name == "layer_isolines":             # Linien gleichen Werts
        for y, color in ((20, "#d0362a"), (34, GREEN), (48, BLUE)):
            p.setPen(_pen(color, 5))
            path = QPainterPath()
            path.moveTo(8, y)
            path.cubicTo(22, y - 16, 40, y + 4, 56, y - 8)
            p.drawPath(path)
    elif name == "layer_vectors":
        for x, y in ((8, 20), (16, 40), (30, 54)):
            _arrow(p, x, y, x + 28, y - 12, DARK, 4)
    elif name == "layer_streamlines":
        for y in (18, 34, 50):
            p.setPen(_pen(BLUE, 4))
            path = QPainterPath()
            path.moveTo(6, y)
            path.cubicTo(20, y - 12, 34, y + 12, 50, y)
            p.drawPath(path)
            _arrow(p, 46, y + 3, 58, y - 4, BLUE, 4)
    elif name == "layer_mesh":
        p.setPen(_pen(DARK, 3))
        for k in range(4):
            p.drawLine(QPointF(8 + k * 16, 8), QPointF(8 + k * 16, 56))
            p.drawLine(QPointF(8, 8 + k * 16), QPointF(56, 8 + k * 16))
    elif name == "image":                      # Bild speichern
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("white"))
        p.drawRect(QRectF(7, 12, 50, 40))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(ORANGE))
        p.drawEllipse(QRectF(38, 18, 11, 11))
        p.setBrush(QColor(GREEN))
        p.drawPolygon(QPolygonF([QPointF(11, 48), QPointF(26, 26), QPointF(36, 40), QPointF(42, 34),
                                 QPointF(53, 48)]))
    elif name == "options":                    # Regler zur Darstellung
        for y, x in ((16, 40), (32, 22), (48, 46)):
            p.setPen(_pen(DARK, 4))
            p.drawLine(QPointF(8, y), QPointF(56, y))
            p.setBrush(QColor(BLUE))
            p.drawEllipse(QRectF(x - 6, y - 6, 12, 12))
    elif name in _RIBBON:                      # Befehlsleiste und Menüs „Flow Simulation“
        _RIBBON[name](p)
    elif name == "sel_plane":                  # Auswahl: Bezugsebene
        p.setPen(_pen(BLUE, 5))
        fill = QColor(BLUE)
        fill.setAlpha(60)
        p.setBrush(fill)
        p.drawPolygon(QPolygonF([QPointF(6, 50), QPointF(22, 12), QPointF(58, 14), QPointF(42, 52)]))
    elif name == "sel_face":                   # Auswahl: Fläche eines Körpers
        p.setPen(_pen(DARK, 3))
        for pts, color in (([(8, 22), (38, 22), (38, 56), (8, 56)], "white"),
                           ([(8, 22), (24, 8), (56, 8), (38, 22)], "white"),
                           ([(38, 22), (56, 8), (56, 40), (38, 56)], GREEN)):
            p.setBrush(QColor(color))
            p.drawPolygon(QPolygonF([QPointF(*q) for q in pts]))
    elif name == "profile_3d":                 # nach der Größe ausgelenkte Ebene
        p.setPen(_pen(DARK, 3))
        ramp = QLinearGradient(8, 50, 56, 14)
        for at, color in ((0.0, "#1f4fd8"), (0.5, "#7ac943"), (1.0, "#d0362a")):
            ramp.setColorAt(at, QColor(color))
        p.setBrush(QBrush(ramp))
        path = QPainterPath()
        path.moveTo(6, 52)
        path.cubicTo(20, 50, 24, 8, 36, 10)
        path.cubicTo(46, 12, 46, 40, 58, 36)
        path.lineTo(44, 56)
        path.closeSubpath()
        p.drawPath(path)
    elif name in ("dir_both", "dir_forward", "dir_backward"):    # Richtung der Stromlinien ab den Startpunkten
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(DARK))
        p.drawEllipse(QRectF(26, 26, 12, 12))
        if name != "dir_backward":
            _arrow(p, 34, 32, 60, 32, BLUE, 6)
        if name != "dir_forward":
            _arrow(p, 30, 32, 4, 32, BLUE, 6)
    elif name == "seed_faces":                 # Startpunkte auf Flächen
        p.setPen(_pen(DARK, 3))
        p.setBrush(QColor("#c9d6e3"))
        p.drawPolygon(QPolygonF([QPointF(6, 48), QPointF(20, 12), QPointF(58, 16), QPointF(44, 52)]))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(RED))
        for x, y in ((24, 26), (40, 28), (20, 40), (36, 42)):
            p.drawEllipse(QRectF(x - 4, y - 4, 8, 8))
    elif name == "seed_points":                # Startpunkte nach Koordinaten
        p.setPen(_pen(DARK, 5))
        p.drawLine(QPointF(10, 54), QPointF(10, 12))
        p.drawLine(QPointF(10, 54), QPointF(52, 54))
        p.drawLine(QPointF(10, 54), QPointF(28, 38))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(RED))
        p.drawEllipse(QRectF(34, 14, 18, 18))
    elif name == "seed_line":                  # Startpunkte entlang einer Linie
        p.setPen(_pen(DARK, 4))
        p.drawLine(QPointF(8, 54), QPointF(56, 10))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(RED))
        for x, y in ((8, 54), (24, 39), (40, 25), (56, 10)):
            p.drawEllipse(QRectF(x - 6, y - 6, 12, 12))
    else:   # Platzhalter
        p.setPen(_pen(GREY, 4))
        p.drawEllipse(QRectF(16, 16, 32, 32))


def _box(p: QPainter, x, y, w, h, fill: str, line: str = DARK, width: float = 4) -> None:
    p.setPen(_pen(line, width))
    p.setBrush(QColor(fill))
    p.drawRoundedRect(QRectF(x, y, w, h), 3, 3)


def _poly(p: QPainter, points, fill: str, line: str = DARK, width: float = 4) -> None:
    p.setPen(_pen(line, width))
    p.setBrush(QColor(fill))
    p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))


def _lines(p: QPainter, segments, color: str = DARK, width: float = 4) -> None:
    p.setPen(_pen(color, width))
    for x0, y0, x1, y1 in segments:
        p.drawLine(QPointF(x0, y0), QPointF(x1, y1))


def _new_project(p: QPainter) -> None:          # Blatt mit Stern
    _poly(p, ((12, 6), (38, 6), (50, 18), (50, 58), (12, 58)), "white")
    _lines(p, ((32, 30, 32, 48), (23, 39, 41, 39)), GREEN, 6)


def _open(p: QPainter) -> None:
    _poly(p, ((6, 16), (24, 16), (30, 22), (52, 22), (52, 52), (6, 52)), "#f5d27a")
    _poly(p, ((6, 52), (16, 32), (60, 32), (52, 52)), "#fbe4a6")


def _save(p: QPainter) -> None:
    _box(p, 8, 8, 48, 48, "#4a7fc1")
    _box(p, 18, 8, 28, 18, "white", DARK, 3)
    _box(p, 16, 36, 32, 20, "#e3eaf2", DARK, 3)


def _import(p: QPainter) -> None:               # Körper mit Pfeil hinein
    _poly(p, ((32, 26), (54, 36), (54, 50), (32, 60), (10, 50), (10, 36)), "#c9d6e3")
    _arrow(p, 32, 4, 32, 36, GREEN, 7)


def _check_geometry(p: QPainter) -> None:
    _poly(p, ((28, 6), (50, 17), (50, 42), (28, 53), (6, 42), (6, 17)), "#c9d6e3")
    _lines(p, ((28, 28, 28, 53), (28, 28, 6, 17), (28, 28, 50, 17)), DARK, 3)
    _lines(p, ((34, 46, 42, 56), (42, 56, 60, 32)), GREEN, 8)


def _components(p: QPainter) -> None:           # Komponentensteuerung: ein Bauteil an, eines aus
    _box(p, 6, 8, 28, 28, "#c9d6e3")
    _box(p, 28, 28, 28, 28, "white", GREY)
    _lines(p, ((34, 34, 50, 50), (50, 34, 34, 50)), RED, 5)


def _rebuild(p: QPainter) -> None:
    p.setPen(_pen(DARK, 6))
    p.drawArc(QRectF(12, 12, 40, 40), 40 * 16, 280 * 16)
    _poly(p, ((40, 20), (58, 8), (58, 30)), GREEN, GREEN, 2)


def _batch(p: QPainter) -> None:                # Stapelausführung
    for dx, fill in ((0, "#bfe0cc"), (14, "#6fb98d"), (28, GREEN)):
        _poly(p, ((8 + dx, 14), (30 + dx, 32), (8 + dx, 50)), fill, GREEN, 3)


def _conditions(p: QPainter) -> None:           # Bedingungen: hinein blau, hinaus rot
    _box(p, 20, 14, 24, 36, "#dfe6ec")
    _arrow(p, 2, 32, 24, 32, BLUE, 6)
    _arrow(p, 40, 32, 62, 32, RED, 6)


def _sources(p: QPainter) -> None:              # Quellen: Wärme aus einem Punkt
    _lines(p, ((32, 4, 32, 14), (32, 50, 32, 60), (4, 32, 14, 32), (50, 32, 60, 32), (12, 12, 19, 19),
               (45, 45, 52, 52), (52, 12, 45, 19), (19, 45, 12, 52)), ORANGE, 5)
    p.setPen(_pen(RED, 3))
    p.setBrush(QColor(ORANGE))
    p.drawEllipse(QRectF(20, 20, 24, 24))


def _netset(p: QPainter) -> None:               # Netzeinstellungen
    _box(p, 6, 6, 44, 44, "#e3eaf2")
    _lines(p, ((21, 6, 21, 50), (35, 6, 35, 50), (6, 21, 50, 21), (6, 35, 50, 35)), DARK, 3)
    p.setPen(_pen(DARK, 3))
    p.setBrush(QColor(ORANGE))
    p.drawEllipse(QRectF(34, 34, 26, 26))
    p.setBrush(QColor("white"))
    p.drawEllipse(QRectF(43, 43, 8, 8))


def _insert(p: QPainter) -> None:
    _box(p, 6, 14, 40, 40, "#e3eaf2")
    _lines(p, ((12, 44, 22, 32), (22, 32, 30, 40), (30, 40, 40, 24)), BLUE, 4)
    _lines(p, ((48, 4, 48, 28), (36, 16, 60, 16)), GREEN, 7)


def _display(p: QPainter) -> None:              # Auge
    path = QPainterPath(QPointF(4, 32))
    path.quadTo(32, 4, 60, 32)
    path.quadTo(32, 60, 4, 32)
    p.setPen(_pen(DARK, 4))
    p.setBrush(QColor("white"))
    p.drawPath(path)
    p.setBrush(QColor(BLUE))
    p.drawEllipse(QRectF(22, 22, 20, 20))


def _tools(p: QPainter) -> None:                # Schraubenschlüssel
    _lines(p, ((14, 52, 38, 28),), DARK, 11)
    p.setPen(_pen(DARK, 9))
    p.drawArc(QRectF(30, 6, 28, 28), 80 * 16, 290 * 16)


def _database(p: QPainter) -> None:
    for y in (38, 24, 10):
        p.setPen(_pen(DARK, 4))
        p.setBrush(QColor("#c9d6e3"))
        p.drawRect(QRectF(12, y + 6, 40, 12))
        p.drawEllipse(QRectF(12, y, 40, 14))


def _units(p: QPainter) -> None:                # Maßstab
    _box(p, 4, 22, 56, 22, "#fbe4a6")
    _lines(p, [(x, 22, x, 34 if i % 2 else 30) for i, x in enumerate(range(12, 56, 8))], DARK, 3)


def _legend(p: QPainter) -> None:
    grad = QLinearGradient(0, 6, 0, 58)
    for pos, color in ((0, RED), (0.35, YELLOW), (0.65, GREEN), (1, BLUE)):
        grad.setColorAt(pos, QColor(color))
    p.setPen(_pen(DARK, 3))
    p.setBrush(QBrush(grad))
    p.drawRect(QRectF(16, 6, 16, 52))
    _lines(p, ((38, 10, 50, 10), (38, 32, 50, 32), (38, 54, 50, 54)))


def _export(p: QPainter) -> None:
    _poly(p, ((8, 22), (8, 56), (42, 56), (42, 22)), "#e3eaf2")
    _arrow(p, 24, 40, 56, 8, GREEN, 7)


def _more(p: QPainter) -> None:                 # »
    for x in (12, 32):
        _lines(p, ((x, 14, x + 18, 32), (x + 18, 32, x, 50)), DARK, 6)


_RIBBON = {
    "new_project": _new_project, "open": _open, "save": _save, "import": _import, "check_geometry": _check_geometry,
    "components": _components, "rebuild": _rebuild, "batch": _batch, "conditions": _conditions, "sources": _sources,
    "netset": _netset, "insert": _insert, "display": _display, "tools": _tools, "database": _database,
    "units": _units, "legend": _legend, "export": _export, "more": _more,
}


@lru_cache(maxsize=None)
def icon(name: str) -> QIcon:
    """Symbol nach Namen (project, inputs, results, geometry, regions, physics, mesh, solver,
    runs, cut, surface, iso, trajectories, values, inlet, outlet, wall, refine, wizard, report, run, stop)."""
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    try:
        _draw(name, p)
    finally:
        p.end()
    return QIcon(pix)


_STATUS_NAMES = {"ok": "bestanden", "fail": "nicht bestanden", "warn": "Hinweis"}


def status_icon(ok: bool | None) -> QIcon:
    """Statussymbol: True = Haken (grün), False = Kreuz (rot), None = Warndreieck (gelb)."""
    return icon("ok" if ok else "warn" if ok is None else "fail")


def inline_html(name: str, size: int = 14) -> str:
    """Symbol als <img>-Tag für Beschriftungen mit Rich Text (ersetzt Zeichen wie ⚠ im Fließtext)."""
    import base64

    from PySide6.QtCore import QBuffer, QByteArray, QIODevice

    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    icon(name).pixmap(64, 64).save(buf, "PNG")
    buf.close()
    b64 = base64.b64encode(bytes(data)).decode("ascii")
    alt = _STATUS_NAMES.get(name, name)
    return f'<img src="data:image/png;base64,{b64}" width="{size}" height="{size}" alt="{alt}"/>'
