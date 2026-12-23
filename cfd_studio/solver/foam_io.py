"""Lesen von OpenFOAM-ASCII-Dateien (Felder und polyMesh) ohne OpenFOAM.

Die Zellgeometrie (Mittelpunkte, Volumina) wird hier nach demselben Verfahren
wie in OpenFOAM (``primitiveMesh``) berechnet. Dadurch entfällt die
Abhängigkeit von ``postProcess``-Hilfsprogrammen, deren Verfügbarkeit und
Syntax zwischen OpenFOAM-Linien und -Versionen schwankt.

Voraussetzung: ``writeFormat ascii`` und ``writeCompression off``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

_COMMENT_RE = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)
_LIST_RE = re.compile(r"List<(scalar|vector)>\s*(\d+)\s*\(")
_NUM_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def _strip(text: str) -> str:
    text = _COMMENT_RE.sub("", text)
    # FoamFile-Header entfernen
    m = re.search(r"FoamFile\s*\{.*?\}", text, re.DOTALL)
    return text[m.end():] if m else text


_PAIR_RE = {pair: re.compile("[" + re.escape(pair) + "]") for pair in ("()", "{}")}
_VECTOR_END_RE = re.compile(r"\)\s*\)")


def _matching_paren(text: str, open_idx: int, pair: str = "()") -> int:
    """Index der schließenden Klammer zu ``text[open_idx]`` (nur Klammerzeichen
    werden betrachtet – die Suche läuft in C, nicht Zeichen für Zeichen)."""
    depth = 0
    o = pair[0]
    for m in _PAIR_RE[pair].finditer(text, open_idx):
        if m.group() == o:
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return m.start()
    raise ValueError("Unvollständige Liste in OpenFOAM-Datei")


def _list_end(text: str, start: int, kind: str) -> int:
    """Ende einer ``List<scalar|vector>`` ab der öffnenden Klammer ``start``."""
    if kind == "scalar":            # keine verschachtelten Klammern
        end = text.find(")", start)
    else:                           # letzter Vektor ")" gefolgt von der Listenklammer ")"
        inner = text.find("(", start + 1)
        if inner == -1 or text.find(")", start) < inner:
            end = text.find(")", start)                  # leere Liste "()"
        else:
            m = _VECTOR_END_RE.search(text, start)
            end = m.end() - 1 if m else -1
    if end == -1:
        raise ValueError("Unvollständige Liste in OpenFOAM-Datei")
    return end


def _parse_value(expr: str) -> np.ndarray | float | tuple:
    """Wert eines Eintrags ``uniform …`` oder ``nonuniform List<…> N (…)``."""
    expr = expr.strip()
    if expr.startswith("uniform"):
        rest = expr[len("uniform"):].strip()
        nums = [float(x) for x in _NUM_RE.findall(rest)]
        return nums[0] if len(nums) == 1 else tuple(nums)
    m = _LIST_RE.search(expr)
    if not m:
        raise ValueError(f"Unbekanntes Feldformat: {expr[:60]!r}")
    kind, n = m.group(1), int(m.group(2))
    start = m.end() - 1
    end = _list_end(expr, start, kind)
    data = np.array(_NUM_RE.findall(expr[start + 1:end]), dtype=float)
    if kind == "vector":
        data = data.reshape(-1, 3)
    if len(data) != n:
        raise ValueError(f"Listenlänge {len(data)} ≠ angegeben {n}")
    return data


def _entry(text: str, key: str, start: int = 0, end: int | None = None) -> str:
    """Rohtext eines Eintrags ``key … ;`` (Listen mit Klammern berücksichtigt)."""
    region = text[start:end]
    m = re.search(rf"(?<![\w.]){re.escape(key)}\s", region)
    if not m:
        raise KeyError(key)
    i = m.end()
    j = i
    while j < len(region) and region[j] != ";":
        if region[j] == "(":
            j = _matching_paren(region, j)
        j += 1
    return region[i:j]


def _patch_block(text: str, patch: str) -> str:
    bf = re.search(r"boundaryField\s*\{", text)
    if not bf:
        raise KeyError("boundaryField")
    bf_end = _matching_paren(text, bf.end() - 1, "{}")
    region = text[bf.end():bf_end]
    m = re.search(rf"(?<![\w\"]){re.escape(patch)}\s*\{{", region)
    if not m:
        raise KeyError(f"Patch '{patch}' nicht gefunden")
    close = _matching_paren(region, m.end() - 1, "{}")
    return region[m.end():close]


@dataclass
class FoamField:
    internal: np.ndarray | float | tuple
    text: str

    def patch_value(self, patch: str):
        return _parse_value(_entry(_patch_block(self.text, patch), "value"))

    def patch_type(self, patch: str) -> str:
        return _entry(_patch_block(self.text, patch), "type").strip()


def read_field(path: Path) -> FoamField:
    text = _strip(Path(path).read_text(encoding="utf-8", errors="replace"))
    return FoamField(_parse_value(_entry(text, "internalField")), text)


# --------------------------------------------------------------------------
# polyMesh
# --------------------------------------------------------------------------

def _read_list_body(path: Path) -> str:
    text = _strip(Path(path).read_text(encoding="utf-8", errors="replace"))
    m = re.search(r"(\d+)\s*\(", text)
    if not m:
        raise ValueError(f"Keine Liste in {path}")
    end = text.rfind(")")           # polyMesh-Dateien enthalten genau eine äußere Liste
    if end < m.end():
        raise ValueError(f"Unvollständige Liste in {path}")
    return text[m.end():end]


def _read_labels(path: Path) -> np.ndarray:
    return np.array(_read_list_body(path).split(), dtype=np.int64)


class FaceList:
    """Flächen kompakt als flaches Punktindex-Array mit Offsets (wie
    OpenFOAMs faceCompactList). ``faces[i]`` liefert die Punkte der Fläche i;
    :meth:`block` alle Flächen gleicher Eckenzahl auf einmal."""

    def __init__(self, flat: np.ndarray, offsets: np.ndarray):
        self.flat = np.asarray(flat, dtype=np.int64)
        self.offsets = np.asarray(offsets, dtype=np.int64)

    def __len__(self) -> int:
        return len(self.offsets) - 1

    def __getitem__(self, i: int) -> np.ndarray:
        return self.flat[self.offsets[i]:self.offsets[i + 1]]

    def __iter__(self):
        for i in range(len(self)):
            yield self[i]

    @property
    def sizes(self) -> np.ndarray:
        return np.diff(self.offsets)

    def block(self, ids: np.ndarray, size: int) -> np.ndarray:
        """Punktindizes der Flächen ``ids`` (alle mit ``size`` Ecken) als (m, size)."""
        return self.flat[self.offsets[ids][:, None] + np.arange(size)]


def _read_faces(path: Path) -> FaceList:
    raw = Path(path).read_text(encoding="utf-8", errors="replace")
    if "faceCompactList" in raw:
        text = _strip(raw)
        lists = []
        pos = 0
        for _ in range(2):
            m = re.compile(r"(\d+)\s*\(").search(text, pos)
            end = text.find(")", m.end() - 1)        # Ganzzahllisten: keine verschachtelten Klammern
            lists.append(np.array(text[m.end():end].split(), dtype=np.int64))
            pos = end + 1
        offsets, idx = lists
        return FaceList(idx, offsets)
    # faceList: "n(p0 p1 …)" je Fläche → alle Zahlen auf einmal lesen, Eckenzahlen herauslösen
    body = _read_list_body(path)
    tok = np.array(body.replace("(", " ").replace(")", " ").split(), dtype=np.int64)
    heads, pos, n_tok = [], 0, len(tok)
    tl = tok.tolist()
    while pos < n_tok:
        heads.append(pos)
        pos += tl[pos] + 1
    heads = np.asarray(heads, dtype=np.int64)
    sizes = tok[heads]
    keep = np.ones(n_tok, dtype=bool)
    keep[heads] = False
    return FaceList(tok[keep], np.concatenate([[0], np.cumsum(sizes)]))


@dataclass
class PolyMesh:
    points: np.ndarray
    faces: FaceList
    owner: np.ndarray
    neighbour: np.ndarray
    patches: dict[str, tuple[int, int]]  # name -> (startFace, nFaces)
    _face_geom: tuple | None = field(default=None, repr=False, compare=False)   # Zwischenspeicher

    @property
    def n_cells(self) -> int:
        return int(max(self.owner.max(), self.neighbour.max() if len(self.neighbour) else -1)) + 1


def read_boundary(path: Path) -> dict[str, tuple[int, int]]:
    text = _strip(Path(path).read_text(encoding="utf-8", errors="replace"))
    patches = {}
    for m in re.finditer(r"(\w+)\s*\{([^}]*)\}", text):
        body = m.group(2)
        nf = re.search(r"nFaces\s+(\d+)", body)
        sf = re.search(r"startFace\s+(\d+)", body)
        if nf and sf:
            patches[m.group(1)] = (int(sf.group(1)), int(nf.group(1)))
    return patches


_MESH_CACHE: dict = {}


def read_polymesh(case_dir: Path) -> PolyMesh:
    """polyMesh lesen. Das zuletzt gelesene Netz wird zwischengespeichert
    (Schlüssel: Pfad und Änderungszeit der Dateien), da die Auswertung es
    mehrfach braucht – bei 400 000 Zellen dauert das Einlesen ≈ 6 s."""
    d = Path(case_dir) / "constant" / "polyMesh"
    key = (str(d.resolve()),) + tuple((f.stat().st_mtime_ns, f.stat().st_size)
                                      for f in (d / "owner", d / "faces", d / "points"))
    if key in _MESH_CACHE:
        mesh = _MESH_CACHE.pop(key)
        _MESH_CACHE[key] = mesh                  # zuletzt benutzt ans Ende
        return mesh
    mesh = _read_polymesh(d)
    _MESH_CACHE[key] = mesh
    # mehrere Netze behalten (gekoppelte Rechnung: alle Bereiche je Durchlauf), solange sie nur einen
    # kleinen Teil des freien Speichers belegen – sonst nur das zuletzt gelesene
    budget = _mesh_cache_budget()
    while len(_MESH_CACHE) > 1 and (len(_MESH_CACHE) > MESH_CACHE_MAX or
                                    sum(len(m.owner) for m in _MESH_CACHE.values()) * MESH_BYTES_PER_FACE > budget):
        _MESH_CACHE.pop(next(iter(_MESH_CACHE)))
    return mesh


MESH_CACHE_MAX = 6
MESH_BYTES_PER_FACE = 400        # Punkte, Flächen, owner/neighbour, Flächengeometrie (grob)


def _mesh_cache_budget() -> float:
    try:
        from cfd_studio.core.resource_manager import available_memory_gb

        avail = available_memory_gb()
    except Exception:          # noqa: BLE001 - ohne Angabe: nur ein Netz
        avail = None
    return 0.0 if avail is None else 0.1 * avail * 1e9


def _read_polymesh(d: Path) -> PolyMesh:
    points = np.array(
        _NUM_RE.findall(_read_list_body(d / "points")), dtype=float
    ).reshape(-1, 3)
    return PolyMesh(
        points=points,
        faces=_read_faces(d / "faces"),
        owner=_read_labels(d / "owner"),
        neighbour=_read_labels(d / "neighbour"),
        patches=read_boundary(d / "boundary"),
    )


def face_geometry(mesh: PolyMesh) -> tuple[np.ndarray, np.ndarray]:
    """Flächenmittelpunkte und Flächennormalen (Betrag = Fläche); je Netz
    nur einmal berechnet (Ergebnis nicht verändern)."""
    if mesh._face_geom is not None:
        return mesh._face_geom
    nf = len(mesh.faces)
    centres = np.zeros((nf, 3))
    areas = np.zeros((nf, 3))
    sizes = mesh.faces.sizes
    chunk = 100_000   # blockweise: begrenzt den Speicher der Zwischenergebnisse
    for size in np.unique(sizes):
        all_ids = np.nonzero(sizes == size)[0]
        for k in range(0, len(all_ids), chunk):
            ids = all_ids[k:k + chunk]
            _face_block(mesh, ids, centres, areas)
    centres.flags.writeable = False     # gemeinsam genutzt: versehentliches Ändern verhindern
    areas.flags.writeable = False
    mesh._face_geom = (centres, areas)
    return centres, areas


def _face_block(mesh: PolyMesh, ids: np.ndarray, centres: np.ndarray, areas: np.ndarray) -> None:
    """Mittelpunkte und Flächenvektoren gleich großer Flächen (Dreieckszerlegung um den Mittelwert)."""
    verts = mesh.points[mesh.faces.block(ids, mesh.faces.sizes[ids[0]])]  # (m, size, 3)
    p_avg = verts.mean(axis=1)
    p_next = np.roll(verts, -1, axis=1)
    n = np.cross(p_next - verts, p_avg[:, None, :] - verts)
    a = np.linalg.norm(n, axis=2)
    c = verts + p_next + p_avg[:, None, :]
    sum_a = a.sum(axis=1)
    centres[ids] = (a[:, :, None] * c).sum(axis=1) / (3.0 * sum_a[:, None])
    areas[ids] = 0.5 * n.sum(axis=1)


def cell_geometry(mesh: PolyMesh, faces: tuple[np.ndarray, np.ndarray] | None = None
                  ) -> tuple[np.ndarray, np.ndarray]:
    """Zellmittelpunkte und Zellvolumina nach OpenFOAM-Verfahren.
    ``faces``: bereits berechnete :func:`face_geometry` (spart Zeit und Speicher)."""
    fc, fa = faces if faces is not None else face_geometry(mesh)
    nc = mesh.n_cells
    nint = len(mesh.neighbour)
    own, nei = mesh.owner, mesh.neighbour

    est = np.zeros((nc, 3))
    count = np.zeros(nc)
    np.add.at(est, own, fc)
    np.add.at(count, own, 1)
    np.add.at(est, nei, fc[:nint])
    np.add.at(count, nei, 1)
    est /= count[:, None]

    vol = np.zeros(nc)
    ctr = np.zeros((nc, 3))
    pyr = np.einsum("ij,ij->i", fa, fc - est[own])
    pc = 0.75 * fc + 0.25 * est[own]
    np.add.at(vol, own, pyr)
    np.add.at(ctr, own, pyr[:, None] * pc)
    pyr_n = np.einsum("ij,ij->i", fa[:nint], est[nei] - fc[:nint])
    pc_n = 0.75 * fc[:nint] + 0.25 * est[nei]
    np.add.at(vol, nei, pyr_n)
    np.add.at(ctr, nei, pyr_n[:, None] * pc_n)

    ctr /= vol[:, None]
    vol /= 3.0
    return ctr, vol


def time_directories(case_dir: Path) -> list[tuple[float, Path]]:
    out = []
    for p in Path(case_dir).iterdir():
        if p.is_dir():
            try:
                out.append((float(p.name), p))
            except ValueError:
                continue
    return sorted(out)


def latest_time_dir(case_dir: Path) -> Path:
    times = [t for t in time_directories(case_dir) if t[0] > 0]
    if not times:
        raise FileNotFoundError(f"Keine Ergebniszeitschritte in {case_dir}")
    return times[-1][1]
