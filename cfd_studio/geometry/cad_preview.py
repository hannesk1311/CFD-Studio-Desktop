"""Vorschau des Original-CAD: Oberfläche aller Teile, ebene Flächen mit Loch (mögliche Öffnungen).

Die Vorschau braucht keine Zerlegung. Sie zeigt das Modell sofort nach dem Import, während der Zerlegung und
nach einem Fehler, und liefert die Flächen für „Deckel erstellen“ und „Leckage suchen“. Sie läuft in einem
eigenen Prozess (gmsh/OpenCASCADE kann bei schwierigen Dateien abstürzen) und wird im Projekt gespeichert.
Alle Längen in Meter.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from cfd_studio.geometry.cad_import import _cap_candidates, _gmsh_session, _ring_faces

DATA_FILE = "cad_vorschau.npz"
INFO_FILE = "cad_vorschau.json"
VERSION = 2


@dataclass
class Loop:
    """Loch in einer ebenen Fläche. ``open_end``: mittig in der Fläche und nach außen offen (Rohrende); solche
    Löcher schließt die Zerlegung selbst. ``suggested``: davon die großen, also Ein- und Auslässe statt
    Schraubenlöcher."""

    face: int                       # Nummer der ebenen Fläche in der Vorschau
    part: int
    center: tuple[float, float, float]
    normal: tuple[float, float, float]     # aus dem Material heraus
    area: float                     # m², Fläche des Lochs
    diameter: float                 # m, Durchmesser des flächengleichen Kreises
    round: bool
    open_end: bool
    suggested: bool = False
    outline: list = field(default_factory=list)       # Randpunkte (x, y, z) der Reihe nach


@dataclass
class CadPreview:
    triangles: np.ndarray           # (n, 3, 3)
    face: np.ndarray                # (n,) Flächennummer je Dreieck
    part: np.ndarray                # (n,) Teilnummer je Dreieck
    parts: list[dict]               # {name, volume, bounds, color}
    face_part: list[int]
    loops: list[Loop]

    @property
    def bounds(self) -> np.ndarray:
        p = self.triangles.reshape(-1, 3)
        return np.array([p.min(axis=0), p.max(axis=0)])

    def loops_of(self, face: int) -> list[Loop]:
        return [lp for lp in self.loops if lp.face == face]

    def save(self, directory: Path, signature: str = "") -> None:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(directory / DATA_FILE, triangles=self.triangles.astype(np.float32),
                            face=self.face.astype(np.int32), part=self.part.astype(np.int32))
        info = {"version": VERSION, "signature": signature, "parts": self.parts, "face_part": self.face_part,
                "loops": [asdict(lp) for lp in self.loops]}
        (directory / INFO_FILE).write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8", newline="\n")

    @classmethod
    def load(cls, directory: Path, signature: str = "") -> "CadPreview | None":
        """Gespeicherte Vorschau; None, wenn sie fehlt, unlesbar ist oder zu einer anderen Datei gehört."""
        directory = Path(directory)
        try:
            info = json.loads((directory / INFO_FILE).read_text(encoding="utf-8"))
            if info.get("version") != VERSION or (signature and info.get("signature") != signature):
                return None
            with np.load(directory / DATA_FILE) as z:
                return cls(z["triangles"], z["face"], z["part"], info["parts"], info["face_part"],
                           [Loop(**d) for d in info["loops"]])
        except (OSError, ValueError, KeyError, TypeError):
            return None


def step_signature(step: Path) -> str:
    st = Path(step).stat()
    return f"{Path(step).name}|{st.st_size}|{st.st_mtime_ns}"


def _outline(gmsh, curves: list[int], n: int = 48) -> np.ndarray:
    """Randpunkte einer geschlossenen Schleife der Reihe nach (Kurven aneinandergehängt)."""
    pieces = []
    for c in curves:
        lo, hi = gmsh.model.getParametrizationBounds(1, c)
        straight = gmsh.model.getType(1, c) == "Line"
        k = 2 if straight else max(5, n // max(1, len(curves)) + 1)
        t = np.linspace(lo[0], hi[0], k)
        pieces.append(np.array(gmsh.model.getValue(1, c, list(t))).reshape(-1, 3))
    out = [pieces.pop(0)]
    while pieces:
        end = out[-1][-1]
        d = [(min(np.linalg.norm(p[0] - end), np.linalg.norm(p[-1] - end)), i) for i, p in enumerate(pieces)]
        _, i = min(d)
        p = pieces.pop(i)
        if len(out) == 1 and np.linalg.norm(p[0] - end) > 1e-9 and np.linalg.norm(p[-1] - end) > 1e-9:
            first = out[0]                                # erste Kurve läuft andersherum
            if min(np.linalg.norm(p[0] - first[0]), np.linalg.norm(p[-1] - first[0])) < d[0][0]:
                out[0] = first[::-1]
                end = out[0][-1]
        out.append(p if np.linalg.norm(p[0] - end) <= np.linalg.norm(p[-1] - end) else p[::-1])
    pts = np.concatenate([p[:-1] for p in out])
    return pts


def polygon_area_vector(points: np.ndarray) -> np.ndarray:
    """Flächenvektor eines ebenen Polygons (Betrag = Fläche, Richtung = Normale)."""
    p = np.asarray(points, dtype=float)
    c = p.mean(axis=0)
    return 0.5 * np.cross(p - c, np.roll(p, -1, axis=0) - c).sum(axis=0)


def _polygon_center(points: np.ndarray) -> np.ndarray:
    p = np.asarray(points, dtype=float)
    m = p.mean(axis=0)
    n = polygon_area_vector(p)
    q = np.roll(p, -1, axis=0)
    w = 0.5 * np.einsum("ij,j->i", np.cross(p - m, q - m), n / (np.linalg.norm(n) + 1e-300))
    return m if abs(w.sum()) < 1e-300 else (w[:, None] * (p + q + m) / 3.0).sum(axis=0) / w.sum()


def ray_hits(triangles: np.ndarray, origin: np.ndarray, direction: np.ndarray, boxes=None) -> np.ndarray:
    """Abstände (> 0) aller Schnittpunkte eines Strahls mit den Dreiecken (Möller–Trumbore).
    ``boxes``: (kleinste, größte Ecke) je Dreieck, wenn viele Strahlen dasselbe Modell treffen."""
    d = np.asarray(direction, dtype=float)
    d = d / np.linalg.norm(d)
    origin = np.asarray(origin, dtype=float)
    lo, hi = boxes if boxes is not None else (triangles.min(axis=1), triangles.max(axis=1))
    near, far = np.zeros(len(triangles)), np.full(len(triangles), np.inf)
    for k in range(3):                                   # nur Dreiecke, deren Hüllquader der Strahl trifft
        if abs(d[k]) < 1e-9:
            far[(lo[:, k] > origin[k] + 1e-7) | (hi[:, k] < origin[k] - 1e-7)] = -1.0
            continue
        t0, t1 = (lo[:, k] - origin[k]) / d[k], (hi[:, k] - origin[k]) / d[k]
        near, far = np.maximum(near, np.minimum(t0, t1)), np.minimum(far, np.maximum(t0, t1))
    triangles = triangles[near <= far + 1e-7]
    if not len(triangles):
        return np.zeros(0)
    a, b, c = (triangles[:, k].astype(float) for k in range(3))
    e1, e2 = b - a, c - a
    h = np.cross(d, e2)
    det = np.einsum("ij,ij->i", e1, h)
    ok = np.abs(det) > 1e-18
    inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    s = origin - a
    u = np.einsum("ij,ij->i", s, h) * inv
    q = np.cross(s, e1)
    v = (q @ d) * inv
    t = np.einsum("ij,ij->i", e2, q) * inv
    return np.sort(t[ok & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9) & (t > 1e-7)])


def build_preview(step: Path, work: Path) -> CadPreview:
    """Vorschau aus der STEP-Datei (im aufrufenden Prozess)."""
    from cfd_studio.geometry.cht_geometry import _occ_triangulation, cad_color

    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    with _gmsh_session(Path(step)) as gmsh:
        occ = gmsh.model.occ
        solids = [t for _, t in gmsh.model.getEntities(3)]
        parts, part_of, order = [], {}, []
        for i, t in enumerate(solids):
            bb = occ.getBoundingBox(3, t)
            parts.append({"name": gmsh.model.getEntityName(3, t).split("/")[-1] or f"Teil {t}",
                          "volume": abs(float(occ.getMass(3, t))), "bounds": [float(x) for x in bb],
                          "color": cad_color(gmsh, t)})
            faces_of = gmsh.model.getBoundary([(3, t)], oriented=False)
            parts[-1]["faces"] = len(faces_of)
            for _, f in faces_of:
                if abs(f) not in part_of:
                    part_of[abs(f)] = i
                    order.append(abs(f))
        if not solids:                                       # Flächenmodell ohne Volumen: trotzdem zeigen
            parts.append({"name": Path(step).stem, "volume": 0.0, "bounds": [0.0] * 6, "color": None})
            order = [t for _, t in gmsh.model.getEntities(2)]
            part_of = {f: 0 for f in order}
        ext = np.array(gmsh.model.getBoundingBox(-1, -1))
        size = float((ext[3:] - ext[:3]).max())
        tris, todo = _occ_triangulation(gmsh, order, size / 40, work)
        exact = set(tris)                                    # hier zeigen die Dreiecke sicher aus dem Material
        (work / "zerlegt.brep").unlink(missing_ok=True)
        if todo:
            tris.update(_gmsh_triangles(gmsh, todo, size / 60))
        number = {f: k for k, f in enumerate(order)}
        tri = [np.asarray(tris.get(f, np.zeros((0, 3, 3))), dtype=float).reshape(-1, 3, 3) for f in order]
        n = [len(t) for t in tri]
        all_tri = np.concatenate(tri) if tri else np.zeros((0, 3, 3))
        face = np.repeat(np.arange(len(order)), n)
        part = np.repeat([part_of[f] for f in order], n)

        boxes = (all_tri.min(axis=1), all_tri.max(axis=1)) if len(all_tri) else None
        caps = {tuple(lp) for lp in _cap_candidates(gmsh)}
        loops, largest = [], 0.0
        for f, rings in _ring_faces(gmsh).items():
            if f not in number:
                continue
            for curves in rings[:-1]:
                pts = _outline(gmsh, curves)
                vec = polygon_area_vector(pts)
                area = float(np.linalg.norm(vec))
                if area < 1e-10:
                    continue
                normal, edge = vec / area, 1e-4 * size
                circles = {gmsh.model.getType(1, c) for c in curves}
                r = np.linalg.norm(pts - _polygon_center(pts), axis=1)
                is_round = "Line" not in circles and float(r.max() - r.min()) < 1e-3 * float(r.mean())
                if is_round:
                    area = math.pi * float(r.mean()) ** 2
                if f in exact and len(tris[f]):
                    t = tris[f]
                    if np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]).sum(axis=0) @ normal < 0:
                        normal = -normal
                elif solids and _inside(gmsh, solids[part_of[f]], pts, normal, edge):
                    normal = -normal
                c = _polygon_center(pts)
                end = tuple(curves) in caps and not len(ray_hits(all_tri, c + normal * edge, normal, boxes))
                open_end = end and not _has_lid(all_tri, part, parts, c, normal, area, edge, boxes)
                if end:                                # Maßstab für „groß“, auch wenn schon ein Deckel sitzt
                    largest = max(largest, math.sqrt(4 * area / math.pi))
                loops.append(Loop(number[f], part_of[f], tuple(map(float, c)), tuple(map(float, normal)), area,
                                  math.sqrt(4 * area / math.pi), is_round, bool(open_end),
                                  outline=[[float(x) for x in p] for p in pts]))
        for lp in loops:
            lp.suggested = lp.open_end and lp.diameter >= 0.2 * largest
    return CadPreview(all_tri, face, part, parts, [part_of[f] for f in order], loops)


def _has_lid(tri: np.ndarray, part: np.ndarray, parts: list[dict], c: np.ndarray, normal: np.ndarray, area: float,
             edge: float, boxes) -> bool:
    """Sitzt schon ein Deckel in der Öffnung (bündig oder etwas nach innen versetzt)?"""
    from cfd_studio.geometry.cht_geometry import is_lid

    depth = 0.5 * math.sqrt(4 * area / math.pi) + edge
    near = [i for i, p in enumerate(parts) if is_lid(p["name"], p.get("faces"))]
    lid = np.isin(part, near)
    flush = ray_hits(tri, c + normal * edge, -normal, boxes)
    if len(flush) and flush[0] <= 3 * edge:
        return True
    hits = ray_hits(tri[lid], c + normal * edge, -normal, (boxes[0][lid], boxes[1][lid]))
    return bool(len(hits) and hits[0] <= depth)


def _inside(gmsh, solid: int, pts: np.ndarray, normal: np.ndarray, eps: float) -> bool:
    """Liegt das Material auf der Seite, in die ``normal`` zeigt? Gefragt wird dicht neben dem Lochrand."""
    c = _polygon_center(pts)
    for k in range(0, len(pts), max(1, len(pts) // 6)):
        out = pts[k] - c
        q = pts[k] + out / (np.linalg.norm(out) + 1e-300) * eps
        up = gmsh.model.isInside(3, solid, list(q + normal * eps))
        down = gmsh.model.isInside(3, solid, list(q - normal * eps))
        if up != down:
            return bool(up)
    return False


def _gmsh_triangles(gmsh, faces: list[int], size: float) -> dict[int, np.ndarray]:
    """Ersatz ohne OpenCASCADE-Vernetzer: Flächen mit gmsh triangulieren (langsamer)."""
    gmsh.option.setNumber("Mesh.MeshSizeMax", size)
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 24)
    gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
    gmsh.model.setVisibility(gmsh.model.getEntities(), 0)
    gmsh.model.setVisibility([(2, f) for f in faces], 1, recursive=True)
    try:
        gmsh.model.mesh.generate(2)
    except Exception:  # noqa: BLE001 – einzelne Problemflächen fehlen dann in der Vorschau
        pass
    tags, xyz, _ = gmsh.model.mesh.getNodes()
    if not len(tags):
        return {}
    at = np.zeros(int(tags.max()) + 1, dtype=np.int64)
    at[tags.astype(np.int64)] = np.arange(len(tags))
    xyz = xyz.reshape(-1, 3)
    out = {}
    for f in faces:
        kinds, _, nodes = gmsh.model.mesh.getElements(2, f)
        out[f] = np.concatenate([xyz[at[np.asarray(n, dtype=np.int64)]].reshape(-1, 3, 3)
                                 for k, n in zip(kinds, nodes) if k == 2] or [np.zeros((0, 3, 3))])
    return out


# ------------------------------------------------------------ eigener Prozess
def _worker(queue, step: str, out_dir: str) -> None:
    try:
        build_preview(Path(step), Path(out_dir)).save(Path(out_dir), step_signature(Path(step)))
        queue.put("")
    except BaseException as exc:  # noqa: BLE001 – an den Aufrufer weitergeben
        queue.put(f"{type(exc).__name__}: {exc}")


def preview_process(step: Path, out_dir: Path, cancelled=None) -> CadPreview:
    """Vorschau erzeugen (eigener Prozess) oder die gespeicherte laden."""
    import multiprocessing as mp
    import queue as _queue

    sig = step_signature(step)
    saved = CadPreview.load(out_dir, sig)
    if saved is not None:
        return saved
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    proc = ctx.Process(target=_worker, args=(q, str(step), str(out_dir)), daemon=True)
    proc.start()
    try:
        while True:
            if cancelled is not None and cancelled():
                raise InterruptedError("Vorschau abgebrochen")
            try:
                error = q.get(timeout=0.2)
                break
            except _queue.Empty:
                if not proc.is_alive():
                    raise RuntimeError(f"Vorschau unerwartet beendet (Code {proc.exitcode})") from None
    finally:
        if proc.is_alive():
            proc.join(3)
        if proc.is_alive():
            proc.terminate()
    if error:
        raise RuntimeError(error)
    out = CadPreview.load(out_dir, sig)
    if out is None:
        raise RuntimeError("Vorschau konnte nicht gelesen werden")
    return out


# ------------------------------------------------------------------- Deckel
def lid_thickness(loop: Loop) -> float:
    """Übliche Deckeldicke: 5 % des Durchmessers, 1 bis 10 mm."""
    return min(max(0.05 * loop.diameter, 1e-3), 1e-2)


def make_lid(loop: Loop, name: str, thickness: float | None = None) -> dict:
    """Eintrag für ``ChtProject.discs``: Scheibe außen auf der Öffnung. Runde Löcher als Zylinder; andere mit
    ``outline`` (ältere Programmstände nehmen dafür die flächengleiche Scheibe)."""
    d = {"name": name, "center": [float(x) for x in loop.center], "axis": [float(x) for x in loop.normal],
         "diameter": float(loop.diameter), "thickness": float(thickness or lid_thickness(loop))}
    if not loop.round:
        d["outline"] = [[float(x) for x in p] for p in loop.outline]
    return d


__all__ = ["CadPreview", "Loop", "build_preview", "preview_process", "step_signature", "make_lid", "lid_thickness",
           "polygon_area_vector", "ray_hits"]
