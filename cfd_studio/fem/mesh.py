"""Tetraedernetz (quadratisch, C3D10) je Bauteil mit gmsh.

Die Bauteile werden bewusst nicht verschmolzen (kein ``fragment``): jedes hat eigene Knoten.
So kann zwischen zwei Teilen später eine feste Verbindung (``*TIE``) oder Kontakt mit Spiel
(``*CONTACT PAIR``) stehen. Koordinaten werden in mm ausgegeben.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

# gmsh-Tet10 → CalculiX/Abaqus-C3D10: gmsh hat Kante (2,3) an Stelle 8 und (1,3) an Stelle 9
GMSH_TO_CCX = np.array([0, 1, 2, 3, 4, 5, 6, 7, 9, 8])
# Flächen des C3D10 (Eckknoten, 0-basiert) in CalculiX-Nummerierung S1..S4
TET_FACES = ((0, 1, 2), (0, 3, 1), (1, 3, 2), (2, 3, 0))


class FemMeshError(RuntimeError):
    pass


# Kanten des C3D10 zu den Mittelknoten 5…10 (CalculiX-Reihenfolge, 0-basiert)
TET_EDGES = ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))


def _shape_derivatives() -> np.ndarray:
    """Ableitungen der C3D10-Formfunktionen an 4 Gaußpunkten und 4 Ecken: (8, 10, 3)."""
    a, b = 0.1381966011250105, 0.5854101966249685
    dl = np.array([[-1, -1, -1], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float)
    out = []
    for r, s, t in ((a, a, a), (b, a, a), (a, b, a), (a, a, b), (0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)):
        lam = (1 - r - s - t, r, s, t)
        d = np.zeros((10, 3))
        for i in range(4):
            d[i] = (4 * lam[i] - 1) * dl[i]
        for k, (i, j) in enumerate(TET_EDGES):
            d[4 + k] = 4 * (lam[i] * dl[j] + lam[j] * dl[i])
        out.append(d)
    return np.array(out)


_DN = _shape_derivatives()


def invalid_elements(nodes: np.ndarray, el: np.ndarray, chunk: int = 50000) -> np.ndarray:
    """Maske der C3D10-Elemente mit Jacobi-Determinante ≤ 0 an einem Gaußpunkt oder einer Ecke."""
    bad = np.zeros(len(el), bool)
    for s in range(0, len(el), chunk):
        p = nodes[el[s:s + chunk] - 1]                              # (n, 10, 3)
        det = np.linalg.det(np.einsum("nki,pkj->npij", p, _DN))
        bad[s:s + chunk] = (det <= 0).any(axis=1)
    return bad


def straighten_invalid(mesh: "FemMesh", rounds: int = 4) -> int:
    """Gebogene Mittelknoten verzerrter Elemente auf die Kantenmitte legen.

    gmsh biegt die Mittelknoten auf die CAD-Fläche; an dünnen Rippen kippt dabei das Element
    (CalculiX: „nonpositive jacobian“). Mit geraden Kanten ist jedes Element mit positivem
    Eckvolumen gültig. Rückgabe: Anzahl gerade gemachter Elemente."""
    total = 0
    for _ in range(rounds):
        fixed = 0
        for el in mesh.elements.values():
            bad = invalid_elements(mesh.nodes, el)
            if not bad.any():
                continue
            e = el[bad] - 1
            for k, (i, j) in enumerate(TET_EDGES):
                mesh.nodes[e[:, 4 + k]] = 0.5 * (mesh.nodes[e[:, i]] + mesh.nodes[e[:, j]])
            fixed += int(bad.sum())
        total += fixed
        if not fixed:
            return total
    remaining = sum(int(invalid_elements(mesh.nodes, el).sum()) for el in mesh.elements.values())
    if remaining:
        raise FemMeshError(f"{remaining} Elemente bleiben verzerrt – andere Elementgröße wählen.")
    return total


@dataclass
class FemMesh:
    """Netz in mm. ``elements[body]``: (n, 10) Knotennummern (1-basiert, CalculiX-Reihenfolge)."""
    nodes: np.ndarray                                # (N, 3) mm, Zeile i = Knoten i+1
    elements: dict[str, np.ndarray] = field(default_factory=dict)
    first_element: dict[str, int] = field(default_factory=dict)   # erste Elementnummer je Bauteil
    symmetry: tuple[str, int] | None = None          # Halbmodell: ("x", -1) …
    straightened: int = 0                            # Elemente mit gerade gemachten Kanten
    skipped: list = field(default_factory=list)      # Bauteile ohne Volumenelemente (zu dünn)

    @property
    def n_nodes(self) -> int:
        return len(self.nodes)

    @property
    def n_elements(self) -> int:
        return sum(len(e) for e in self.elements.values())

    def body_nodes(self, body: str) -> np.ndarray:
        """Knotennummern (1-basiert) eines Bauteils."""
        return np.unique(self.elements[body])

    def outer_faces(self, body: str) -> np.ndarray:
        """Außenflächen eines Bauteils: (k, 5) = Element, Flächennummer (1..4), drei Eckknoten."""
        el = self.elements[body]
        first = self.first_element[body]
        rows = []
        for f, (a, b, c) in enumerate(TET_FACES, 1):
            tri = el[:, [a, b, c]]
            rows.append(np.column_stack([np.arange(first, first + len(el)), np.full(len(el), f), tri]))
        faces = np.vstack(rows)
        key = np.sort(faces[:, 2:], axis=1)
        _, inv, cnt = np.unique(key, axis=0, return_inverse=True, return_counts=True)
        return faces[cnt[inv.ravel()] == 1]

    def face_centers(self, faces: np.ndarray) -> np.ndarray:
        return self.nodes[faces[:, 2:] - 1].mean(axis=1)


def _collect(gmsh, volumes: dict[str, list[int]], symmetry=None) -> FemMesh:
    node_tags, xyz, _ = gmsh.model.mesh.getNodes()
    xyz = xyz.reshape(-1, 3) * 1000.0                     # m → mm
    index = {int(t): i for i, t in enumerate(node_tags)}
    used: dict[int, int] = {}
    elements: dict[str, np.ndarray] = {}
    skipped: list[str] = []
    for body, tags in volumes.items():
        blocks = []
        for tag in tags:
            types, _, conn = gmsh.model.mesh.getElements(3, tag)
            for t, c in zip(types, conn):
                if int(t) != 11:
                    raise FemMeshError(f"{body}: unerwarteter Elementtyp {t} (erwartet quadratische Tetraeder)")
                blocks.append(np.asarray(c, dtype=np.int64).reshape(-1, 10)[:, GMSH_TO_CCX])
        if not blocks:
            skipped.append(body)          # z. B. dünner Dichtring: passt kein Tetraeder hinein
            continue
        elements[body] = np.vstack(blocks)
    if not elements:
        raise FemMeshError("Keine Volumenelemente – Bauteile zu klein für die Netzgröße?")
    # Knoten dicht nummerieren (nur benutzte)
    all_tags = np.unique(np.concatenate([e.ravel() for e in elements.values()]))
    for k, t in enumerate(all_tags, 1):
        used[int(t)] = k
    lut = np.zeros(int(all_tags.max()) + 1, dtype=np.int64)
    lut[all_tags] = np.arange(1, len(all_tags) + 1)
    nodes = xyz[[index[int(t)] for t in all_tags]]
    mesh = FemMesh(nodes=nodes, symmetry=symmetry)
    first = 1
    for body, el in elements.items():
        el = lut[el]
        # Orientierung prüfen: positives Volumen (Knoten 1-2-3 gegen den Uhrzeigersinn von Knoten 4 gesehen)
        p = nodes[el[:, :4] - 1]
        vol = np.einsum("ij,ij->i", np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), p[:, 3] - p[:, 0])
        neg = vol < 0
        if neg.any():
            el[neg] = el[neg][:, [0, 2, 1, 3, 6, 5, 4, 7, 9, 8]]
        mesh.elements[body] = el
        mesh.first_element[body] = first
        first += len(el)
    mesh.straightened = straighten_invalid(mesh)
    mesh.skipped = skipped
    return mesh


class HxtFailed(FemMeshError):
    """Paralleles Vernetzen gescheitert – mit ``threads=1`` (Delaunay) neu versuchen."""


def _empty_volumes(gmsh, volumes: dict[str, list[int]]) -> list[str]:
    """Bauteile, deren Volumen nach dem Vernetzen keine Tetraeder haben."""
    out = []
    for body, tags in volumes.items():
        if not any(len(c) for t in tags for c in gmsh.model.mesh.getElements(3, t)[2]):
            out.append(body)
    return out


def mesh_current_model(gmsh, volumes: dict[str, list[int]], size: float, order: int = 2,
                       symmetry=None, threads: int = 1, refine: list | None = None) -> FemMesh:
    """Aktuelles gmsh-Modell vernetzen. ``volumes``: Bauteilname → Volumen-Tags, ``size`` in m.

    ``refine``: Netzverfeinerung in Quadern, Liste von ``(min_xyz, max_xyz, elementgröße)`` in m."""
    gmsh.option.setNumber("Mesh.MeshSizeMax", size)
    fine = min([size] + [r[2] for r in refine or []])
    gmsh.option.setNumber("Mesh.MeshSizeMin", fine / 20.0)
    if refine:
        boxes = []
        for lo, hi, h in refine:
            f = gmsh.model.mesh.field.add("Box")
            for k, ax in enumerate("XYZ"):
                gmsh.model.mesh.field.setNumber(f, f"{ax}Min", lo[k])
                gmsh.model.mesh.field.setNumber(f, f"{ax}Max", hi[k])
            gmsh.model.mesh.field.setNumber(f, "VIn", h)
            gmsh.model.mesh.field.setNumber(f, "VOut", size)
            gmsh.model.mesh.field.setNumber(f, "Thickness", 3 * size)       # weicher Übergang
            boxes.append(f)
        fmin = gmsh.model.mesh.field.add("Min")
        gmsh.model.mesh.field.setNumbers(fmin, "FieldsList", boxes)
        gmsh.model.mesh.field.setAsBackgroundMesh(fmin)
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)        # Rippen/Fasen geben die Feinheit ohnehin vor
    gmsh.option.setNumber("Mesh.Algorithm3D", 10 if threads > 1 else 1)     # HXT parallel, sonst Delaunay
    gmsh.option.setNumber("General.NumThreads", max(1, threads))
    gmsh.option.setNumber("Mesh.ElementOrder", 1)
    keep = {t for tags in volumes.values() for t in tags}
    others = [(3, t) for _, t in gmsh.model.getEntities(3) if t not in keep]
    if others:
        gmsh.model.occ.remove(others, recursive=True)
        gmsh.model.occ.synchronize()
    try:
        gmsh.model.mesh.generate(3)
        failed = threads > 1 and bool(_empty_volumes(gmsh, volumes))
    except Exception:  # noqa: BLE001 – HXT scheitert gelegentlich (z. B. mit Verfeinerung)
        if threads <= 1:
            raise
        failed = True
    if failed:
        # HXT meldet manche Fehlschläge nur im Protokoll („HXT 3D mesh failed“), lässt die Volumen leer
        # und gmsh danach „busy“ (Eintritt mit Flansch, Rohr und Dichtringen) – ein zweites
        # generate() im selben Modell tut nichts. Der Aufrufer baut das Modell neu auf (Delaunay).
        raise HxtFailed("paralleles 3D-Vernetzen (HXT) gescheitert")
    if order == 2:
        gmsh.option.setNumber("Mesh.SecondOrderLinear", 0)
        gmsh.model.mesh.setOrder(2)
    return _collect(gmsh, volumes, symmetry)


def cut_half(gmsh, tags: list[int], symmetry: tuple[str, int]) -> dict[int, list[int]]:
    """Jeden Körper einzeln an der Symmetrieebene halbieren (kein Verschmelzen der Teile).
    Rückgabe: alter Tag → neue Tags."""
    occ = gmsh.model.occ
    axis, side = "xyz".index(symmetry[0]), int(symmetry[1])
    out: dict[int, list[int]] = {}
    for t in tags:
        x0, y0, z0, x1, y1, z1 = occ.getBoundingBox(3, t)
        lo, hi = np.array([x0, y0, z0]) - 1.0, np.array([x1, y1, z1]) + 1.0
        if side < 0:
            hi[axis] = 0.0
        else:
            lo[axis] = 0.0
        if hi[axis] <= lo[axis]:
            out[t] = []
            continue
        box = occ.addBox(*lo, *(hi - lo))
        res, _ = occ.intersect([(3, t)], [(3, box)], removeObject=True, removeTool=True)
        out[t] = [tag for d, tag in res if d == 3]
    occ.synchronize()
    return out


def match_bodies(names: dict[int, str], boxes: dict[int, tuple], select: list[dict],
                 symmetry=None) -> dict[str, int]:
    """Bauteile der Zerlegung (``cht_geometry.json``: key, name, bounds) den STEP-Körpern zuordnen –
    gleicher Name, nächstgelegener Hüllquader (beim Halbmodell ohne die Symmetrieachse)."""
    skip = "xyz".index(symmetry[0]) if symmetry else None
    comp = [i for i in range(6) if skip is None or i % 3 != skip]
    free = dict(names)
    out: dict[str, int] = {}
    for b in select:
        cand = [t for t, n in free.items() if n == b["name"]] or list(free)
        if not cand:
            raise FemMeshError(f"Bauteil „{b['name']}“ nicht in der STEP-Datei gefunden.")
        ref = np.array(b["bounds"], dtype=float)[comp]
        t = min(cand, key=lambda t: float(np.abs(np.array(boxes[t], dtype=float)[comp] - ref).sum()))
        out[b["key"]] = t
        free.pop(t)
    return out


def clip_bodies(gmsh, volumes: dict[str, list[int]], lo, hi) -> dict[str, list[int]]:
    """Ausschnitt: jeden Körper einzeln mit dem Quader ``lo``…``hi`` (m) schneiden. Teile ganz
    außerhalb fallen weg. Die Schnittflächen bleiben frei (keine Lagerung)."""
    occ = gmsh.model.occ
    out: dict[str, list[int]] = {}
    lo, hi = np.asarray(lo, dtype=float), np.asarray(hi, dtype=float)
    for body, tags in volumes.items():
        kept = []
        for t in tags:
            bb = np.array(occ.getBoundingBox(3, t))
            if (bb[3:] < lo).any() or (bb[:3] > hi).any():
                occ.remove([(3, t)], recursive=True)
                continue
            if (bb[:3] >= lo).all() and (bb[3:] <= hi).all():
                kept.append(t)
                continue
            box = occ.addBox(*lo, *(hi - lo))
            res, _ = occ.intersect([(3, t)], [(3, box)], removeObject=True, removeTool=True)
            kept += [tag for d, tag in res if d == 3]
        if kept:
            out[body] = kept
    occ.synchronize()
    return out


def mesh_step(step: Path, size: float, select: list[dict] | None = None, symmetry=None,
              ignore: tuple[str, ...] = (), order: int = 2, threads: int = 1, say=print,
              clip: tuple | None = None, refine: list | None = None) -> tuple[FemMesh, dict]:
    """STEP-Baugruppe lesen und je Körper vernetzen.

    ``select``: Bauteile wie in ``cht_geometry.json`` (``key``, ``name``, ``bounds`` in m) – nur
    diese werden vernetzt und heißen im Netz wie ``key``. Ohne Angabe alle Körper als ``body1`` …
    in STEP-Reihenfolge. Rückgabe: Netz und STEP-Name je Bauteil.
    """
    if threads > 1:
        try:
            return _mesh_step(step, size, select, symmetry, ignore, order, threads, say, clip, refine)
        except HxtFailed:
            say("Paralleles Vernetzen gescheitert – neuer Versuch mit dem robusteren Verfahren (Delaunay, 1 Kern) …")
    return _mesh_step(step, size, select, symmetry, ignore, order, 1, say, clip, refine)


def _mesh_step(step, size, select, symmetry, ignore, order, threads, say, clip, refine):
    import gmsh

    from cfd_studio.geometry.gmsh_start import start_gmsh

    start_gmsh()          # läuft auch im Hintergrundthread der Oberfläche
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setString("Geometry.OCCTargetUnit", "M")
        say("STEP-Datei lesen …")
        gmsh.model.occ.importShapes(str(step))
        gmsh.model.occ.synchronize()
        solids = [t for _, t in gmsh.model.getEntities(3)]
        names = {t: gmsh.model.getEntityName(3, t).split("/")[-1] or f"Teil {t}" for t in solids}
        names = {t: n for t, n in names.items() if not any(w and w.lower() in n.lower() for w in ignore)}
        if select is not None:
            boxes = {t: gmsh.model.occ.getBoundingBox(3, t) for t in names}
            if symmetry:      # Vergleich mit den Hüllquadern der halbierten Körper
                axis, side = "xyz".index(symmetry[0]), int(symmetry[1])
                for t, bb in boxes.items():
                    bb = list(bb)
                    if side < 0:
                        bb[axis + 3] = min(bb[axis + 3], 0.0)
                    else:
                        bb[axis] = max(bb[axis], 0.0)
                    boxes[t] = tuple(bb)
            chosen = match_bodies(names, boxes, select, symmetry)
        else:
            chosen = {f"body{k}": t for k, t in enumerate(names, 1)}
        volumes = {key: [t] for key, t in chosen.items()}
        info = {key: names[t] for key, t in chosen.items()}
        if symmetry:
            say("Halbmodell: Körper an der Symmetrieebene schneiden …")
            mapping = cut_half(gmsh, [t for tags in volumes.values() for t in tags], symmetry)
            volumes = {b: [n for t in tags for n in mapping[t]] for b, tags in volumes.items()}
            volumes = {b: tags for b, tags in volumes.items() if tags}
        if clip is not None:
            say("Ausschnitt bilden …")
            volumes = clip_bodies(gmsh, volumes, clip[0], clip[1])
            info = {b: n for b, n in info.items() if b in volumes}
        say(f"Tetraedernetz für {len(volumes)} Bauteile (Elementgröße {size * 1000:.1f} mm) …")
        if refine:
            say("Netzverfeinerung: " + ", ".join(f"{r[2] * 1000:.1f} mm" for r in refine))
        mesh = mesh_current_model(gmsh, volumes, size, order, symmetry, threads, refine)
        say(f"Netz: {mesh.n_nodes} Knoten, {mesh.n_elements} Elemente")
        if mesh.skipped:
            say("Hinweis: zu dünn für diese Elementgröße, ohne diese Bauteile gerechnet: "
                + ", ".join(info.get(b, b) for b in mesh.skipped)
                + " (für sie eine kleinere Elementgröße oder „Örtlich feiner“ wählen).")
            info = {b: n for b, n in info.items() if b not in mesh.skipped}
        return mesh, info
    finally:
        gmsh.finalize()
