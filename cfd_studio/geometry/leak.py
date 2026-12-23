"""Leckage suchen wie in SolidWorks Flow: Weg von einer Innenfläche nach außen durch das Original-CAD.

Die Oberflächen werden in ein Würfelgitter eingetragen, danach sucht eine Breitensuche den kürzesten freien
Weg. Spalte, die schmaler als etwa zwei Würfel sind, gelten als dicht; die Würfelgröße gehört deshalb zum
Ergebnis. Alle Längen in Meter.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np

from cfd_studio.geometry.cad_preview import CadPreview

BUDGET = {"grob": 2_000_000, "mittel": 12_000_000, "fein": 120_000_000}      # Zahl der Würfel
SPACING = 0.65                  # Punktabstand auf der Oberfläche in Würfeln; bis 0,7 bleibt eine Wand lückenlos
_STEPS = np.array([(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)])


@dataclass
class LeakResult:
    found: bool
    voxel: float                    # m, Kantenlänge der Würfel
    path: np.ndarray                # (n, 3) Weg von innen nach außen, leer wenn dicht
    narrow: tuple | None = None     # engste Stelle des Wegs
    clearance: float = 0.0          # m, etwa die lichte Weite dort
    part: str = ""                  # Teil, an dem die engste Stelle liegt

    @property
    def text(self) -> str:
        if not self.found:
            return (f"Kein Weg nach außen gefunden. Bis zur Prüfgenauigkeit von {_mm(self.voxel)} ist das Modell dicht; "
                    f"Spalte unter etwa {_mm(2 * self.voxel)} findet die Suche nicht.")
        x, y, z = (f"{v * 1000:.0f}" for v in self.narrow)
        return (f"Leck gefunden. Engste Stelle bei x = {x}, y = {y}, z = {z} mm"
                + (f" an „{self.part}“" if self.part else "")
                + f", lichte Weite etwa {_mm(max(self.clearance, self.voxel))} (Prüfgenauigkeit {_mm(self.voxel)}).")


def _mm(value: float) -> str:
    v = value * 1000
    return (f"{v:.0f}" if v >= 10 else f"{v:.1f}" if v >= 1 else f"{v:.2f}").replace(".", ",") + " mm"


def _samples(tri: np.ndarray, spacing: float, chunk: int = 3_000_000):
    """Punkte auf allen Dreiecken im Abstand ``spacing``, stückweise als (Punkte, Dreiecksnummern). Abgetastet
    wird in Zeilen entlang der längsten Kante, damit lange schmale Dreiecke wenige Punkte brauchen."""
    if not len(tri):
        return
    edge = np.linalg.norm(np.roll(tri, -1, axis=1) - tri, axis=2)
    first = edge.argmax(axis=1)
    pick = (first[:, None] + np.arange(3)) % 3
    tri = np.take_along_axis(tri, pick[:, :, None], axis=1)           # längste Kante liegt zwischen Ecke 0 und 1
    length = edge.max(axis=1)
    height = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1) / np.maximum(length, 1e-300)
    nu = np.maximum(1, np.ceil(length / spacing)).astype(np.int64)
    nv = np.maximum(1, np.ceil(height / spacing)).astype(np.int64)
    code = nu * (int(nv.max()) + 1) + nv
    order = np.argsort(code, kind="stable")
    cuts = np.nonzero(np.diff(code[order]))[0] + 1
    pts, ids, n = [], [], 0
    for group in np.split(order, cuts):
        u, v = np.meshgrid(np.linspace(0, 1, int(nu[group[0]]) + 1), np.linspace(0, 1, int(nv[group[0]]) + 1),
                           indexing="ij")
        w = np.stack([(1 - u) * (1 - v), u * (1 - v), v], axis=-1).reshape(-1, 3)
        step = max(1, chunk // len(w))
        for i in range(0, len(group), step):
            part = group[i:i + step]
            pts.append((w @ tri[part]).reshape(-1, 3))
            ids.append(np.repeat(part, len(w)))
            n += len(ids[-1])
            if n >= chunk:
                yield np.concatenate(pts), np.concatenate(ids)
                pts, ids, n = [], [], 0
    if n:
        yield np.concatenate(pts), np.concatenate(ids)


def fan(outline: np.ndarray) -> np.ndarray:
    """Fläche einer Randschleife als Dreiecksfächer um ihre Mitte."""
    p = np.asarray(outline, dtype=float)
    return np.stack([np.repeat(p.mean(axis=0)[None], len(p), axis=0), p, np.roll(p, -1, axis=0)], axis=1)


def find_leak(preview: CadPreview, start_face: int, end_face: int | None = None, ignore: tuple[str, ...] = (),
              closed: list[np.ndarray] | None = None, quality: str = "mittel", start_point=None,
              progress: Callable[[str], None] | None = None, cancelled: Callable[[], bool] | None = None) -> LeakResult:
    """Kürzester freier Weg von ``start_face`` (innen) zu ``end_face`` oder, ohne Angabe, zur Außenluft.

    ``start_point``: angeklickte Stelle der Innenfläche; ohne Angabe zählt die ganze Fläche (sie kann über den
    Rand der Öffnung nach außen reichen). ``ignore``: weggelassene Teile (Namensteile). ``closed``: Randschleifen vorhandener Deckel. Offene
    Rohrenden gelten als geschlossen, wie bei der Zerlegung."""
    from cfd_studio.geometry.cht_geometry import name_matches

    say = progress or (lambda s: None)
    gone = [i for i, p in enumerate(preview.parts) if name_matches(p["name"], ignore)]
    if preview.face_part[start_face] in gone:
        raise ValueError("Die gewählte Innenfläche gehört zu einem weggelassenen Teil.")
    keep = ~np.isin(preview.part, gone)
    tri, face, part = preview.triangles[keep].astype(float), preview.face[keep], preview.part[keep]
    caps = [fan(lp.outline) for lp in preview.loops if lp.open_end and lp.part not in gone]
    caps += [fan(o) for o in closed or []]
    n_model = len(tri)
    if caps:
        tri = np.concatenate([tri, *caps])
    lo, hi = tri.reshape(-1, 3).min(axis=0), tri.reshape(-1, 3).max(axis=0)
    h = float((np.prod(np.maximum(hi - lo, 1e-3 * (hi - lo).max())) / BUDGET[quality]) ** (1 / 3))
    lo, hi = lo - 3 * h, hi + 3 * h
    shape = tuple(int(x) for x in np.ceil((hi - lo) / h).astype(int) + 1)
    say(f"Oberfläche in {shape[0]} × {shape[1]} × {shape[2]} Würfel eintragen …")
    strides = np.array([shape[1] * shape[2], shape[2], 1])
    came = np.full(int(np.prod(shape)), -1, dtype=np.int8)     # Schritt, mit dem der Würfel erreicht wurde
    for pts, _ids in _samples(tri, SPACING * h):
        came[((pts - lo) / h).astype(np.int64) @ strides] = 7  # Wand: nie betreten
        if cancelled is not None and cancelled():
            raise InterruptedError("Leckagesuche abgebrochen")

    def beside(f: int, point=None) -> np.ndarray:
        """Freie Würfel vor einer Fläche (auf der Seite, die nicht im Material liegt)."""
        t = tri[:n_model][face == f]
        n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        n = n / (np.linalg.norm(n, axis=1, keepdims=True) + 1e-300)
        found = []
        for p, i in _samples(t, h):
            if point is not None:
                near = np.linalg.norm(p - np.asarray(point, dtype=float), axis=1)
                p, i = p[near < near.min() + 2 * h], i[near < near.min() + 2 * h]
            for d in (1.5, 2.0, 2.5):
                cell = np.clip(((p + n[i] * d * h - lo) / h).astype(np.int64), 0, np.array(shape) - 1) @ strides
                cell = np.unique(cell[came[cell] != 7])
                if len(cell):
                    found.append(cell)
                    break
        return np.unique(np.concatenate(found)) if found else np.zeros(0, dtype=np.int64)

    start = beside(start_face, start_point)
    if not len(start):
        raise ValueError("Vor der gewählten Innenfläche ist kein freier Raum. Bitte eine Fläche wählen, die das "
                         "Fluid berührt.")
    border = np.zeros(len(came), dtype=bool)               # Rand: Schritte dürfen das Gitter nicht verlassen
    b3 = border.reshape(shape)
    b3[0], b3[-1], b3[:, 0], b3[:, -1], b3[:, :, 0], b3[:, :, -1] = (True,) * 6
    target = border
    if end_face is not None:
        target = np.zeros_like(border)
        target[beside(end_face)] = True
        if not target.any():
            raise ValueError("Vor der gewählten Außenfläche ist kein freier Raum.")

    say("Weg suchen …")
    came[start] = 6
    moves = _STEPS @ strides
    front, goal, turn = start, None, 0
    while len(front):
        hit = front[target[front]]
        if len(hit):
            goal = int(hit[0])
            break
        front = front[~border[front]]
        new = []
        for k, m in enumerate(moves):
            nb = front + m
            nb = nb[came[nb] == -1]
            came[nb] = k
            new.append(nb)
        front = np.concatenate(new) if new else front[:0]
        turn += 1
        if turn % 50 == 0 and cancelled is not None and cancelled():
            raise InterruptedError("Leckagesuche abgebrochen")
    if goal is None:
        return LeakResult(False, h, np.zeros((0, 3)))
    chain = [goal]
    while came[chain[-1]] != 6:
        chain.append(chain[-1] - int(moves[came[chain[-1]]]))
    flat = np.array(chain[::-1])
    path = lo + (np.stack(np.unravel_index(flat, shape), axis=1) + 0.5) * h
    # engste Stelle: kleinster Abstand zur Oberfläche, ohne die Umgebung der Start- und Zielfläche
    from scipy.spatial import cKDTree

    block = 20                                             # nur Oberfläche in der Nähe des Wegs, in Blöcken
    coarse = tuple(x // block + 3 for x in shape)
    near = np.zeros(coarse, dtype=bool)
    at = ((path - lo) / h).astype(np.int64) // block + 1
    for i in np.ndindex(3, 3, 3):
        near[tuple((at + np.array(i) - 1).T)] = True
    kept = []
    for pts, ids in _samples(tri[:n_model], SPACING * h):
        sel = near[tuple((((pts - lo) / h).astype(np.int64) // block + 1).T)]
        kept.append((pts[sel], ids[sel]))
    src, sid = np.concatenate([k[0] for k in kept]), np.concatenate([k[1] for k in kept])
    if not len(src):
        return LeakResult(True, h, path, tuple(float(x) for x in path[len(path) // 2]), 0.0)
    tree = cKDTree(src)
    path = _centered(tree, path, h)
    dist, hit = tree.query(path)
    skip = min(6, len(path) // 4)
    mid = slice(skip, len(path) - skip if len(path) > 2 * skip else None)
    d = dist[mid]
    low = np.nonzero(d <= d.min() + 0.6 * h)[0]            # Mitte des engen Stücks statt seines Anfangs
    runs = np.split(low, np.nonzero(np.diff(low) > 3)[0] + 1)
    run = max(runs, key=len)
    i = int(run[len(run) // 2]) + skip
    owner = int(sid[hit[i]])
    name = preview.parts[int(part[owner])]["name"] if owner < n_model else ""
    return LeakResult(True, h, path, tuple(float(x) for x in path[i]), 2 * float(dist[i]), name)


def _centered(tree, path: np.ndarray, h: float) -> np.ndarray:
    """Weg in die Mitte der Durchgänge rücken: Der kürzeste Weg schmiegt sich an die Wände, die lichte Weite
    misst man in der Mitte. Bewegt wird nur quer zum Weg und höchstens 20 Würfel weit."""
    n = len(path)
    k = np.arange(n)
    along = path[np.minimum(k + 4, n - 1)] - path[np.maximum(k - 4, 0)]
    along = along / (np.linalg.norm(along, axis=1, keepdims=True) + 1e-300)
    x, best = path.copy(), tree.query(path)[0]
    active, step = np.ones(n, dtype=bool), 0.5 * h
    for _ in range(40):
        i = np.nonzero(active)[0]
        if not len(i):
            break
        away = x[i] - tree.data[tree.query(x[i])[1]]
        away -= np.einsum("ij,ij->i", away, along[i])[:, None] * along[i]
        new = x[i] + step * away / (np.linalg.norm(away, axis=1, keepdims=True) + 1e-300)
        d = tree.query(new)[0]
        better = d > best[i] + 0.05 * step
        x[i[better]], best[i[better]] = new[better], d[better]
        active[i[~better]] = False
    return x


__all__ = ["LeakResult", "find_leak", "fan", "BUDGET"]
