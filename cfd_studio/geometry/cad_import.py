"""STEP-Import mit Gmsh/OpenCASCADE.

Voraussetzung (Version 1): Die STEP-Datei enthält das **Fluidvolumen** als
geschlossenen Volumenkörper, also den Raum, den das Fluid ausfüllt, nicht die
Rohrwand. In SolidWorks entsteht er z. B. über „Kavität“ oder durch
Modellieren des Innenraums. Die automatische Fluidvolumenextraktion aus
Bauteilen ist ein eigener, späterer Schritt (Projektplan Phase 4).

Ablauf:
1. :func:`inspect_step` liest die Datei, rechnet in Meter um und listet alle
   Flächen mit Typ, Fläche und Lage.
2. :func:`suggest_roles` schlägt eine Zuordnung vor: ebene Flächen sind
   Öffnungen (erste = Einlass, weitere = Auslass), alle anderen Wand. Die
   Zuordnung muss der Benutzer prüfen.
3. :class:`StepGeometry` zerlegt die Flächen in Dreiecke und schreibt die
   STL-Oberfläche mit den Bereichen ``inlet``, ``outlet`` und ``wall`` für
   snappyHexMesh.

Gmsh hält globalen Zustand und ist nicht threadsicher; alle Funktionen
öffnen und schließen eine eigene Sitzung und werden nacheinander aufgerufen.
"""

from __future__ import annotations

import math
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

ROLES = ("wall", "inlet", "outlet")
ROLE_LABELS = {"wall": "Wand", "inlet": "Einlass", "outlet": "Auslass"}
_GMSH_LOCK = threading.Lock()


class StepImportError(RuntimeError):
    pass

from cfd_studio.core.step_file import NotStepError, as_step_path  # noqa: E402
from cfd_studio.geometry.gmsh_start import start_gmsh  # noqa: E402


@contextmanager
def _gmsh_session(step_path: Path):
    import gmsh

    with _GMSH_LOCK:
        start_gmsh()
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.option.setString("Geometry.OCCTargetUnit", "M")  # Koordinaten in Meter
            gmsh.model.add("cfdstudio")
            try:
                with as_step_path(step_path) as readable:
                    gmsh.model.occ.importShapes(str(readable))
            except NotStepError as exc:
                raise StepImportError(str(exc)) from exc
            except Exception as exc:  # noqa: BLE001
                raise StepImportError(f"STEP-Datei konnte nicht gelesen werden: {exc}") from exc
            gmsh.model.occ.synchronize()
            yield gmsh
        finally:
            gmsh.finalize()


@dataclass(frozen=True)
class StepFace:
    tag: int
    kind: str                     # Plane, Cylinder, Torus, BSpline surface, …
    area: float                   # m²
    centroid: tuple[float, float, float]
    perimeter: float | None = None   # m, Randlänge (für den hydraulischen Durchmesser)
    normal: tuple[float, float, float] | None = None   # nur ebene Flächen

    @property
    def is_planar(self) -> bool:
        return self.kind == "Plane"

    @property
    def equivalent_diameter(self) -> float:
        """Durchmesser eines Kreises gleicher Fläche."""
        return math.sqrt(4.0 * self.area / math.pi)

    @property
    def hydraulic_diameter(self) -> float:
        """D_h = 4A/U (Kreis: = D; Ringspalt: D_a − D_i); ohne Randlänge der flächengleiche Durchmesser."""
        if not self.perimeter:
            return self.equivalent_diameter
        return 4.0 * self.area / self.perimeter


@dataclass(frozen=True)
class StepModel:
    path: Path
    faces: tuple[StepFace, ...]
    n_volumes: int
    volume: float                 # m³
    bounds: tuple[tuple[float, float, float], tuple[float, float, float]]

    def face(self, tag: int) -> StepFace:
        for f in self.faces:
            if f.tag == tag:
                return f
        raise KeyError(tag)


def _step_faces(gmsh) -> list[StepFace]:
    """Alle Flächen des geladenen Modells mit Art, Größe, Schwerpunkt und (ebene) Normale."""
    faces = []
    for _, tag in gmsh.model.getEntities(2):
        com = gmsh.model.occ.getCenterOfMass(2, tag)
        try:
            edges = gmsh.model.getBoundary([(2, tag)], oriented=False)
            perimeter = sum(gmsh.model.occ.getMass(1, abs(e)) for d, e in edges if d == 1)
        except Exception:  # noqa: BLE001 – Randlänge nur für den hydraulischen Durchmesser
            perimeter = None
        kind = gmsh.model.getType(2, tag)
        normal = None
        if kind == "Plane":
            try:
                uv = gmsh.model.getParametrization(2, tag, list(com))
                normal = tuple(float(x) for x in gmsh.model.getNormal(tag, list(uv))[:3])
            except Exception:  # noqa: BLE001 – Normale nur für den Öffnungsvorschlag
                normal = None
        faces.append(StepFace(
            tag=tag, kind=kind,
            area=gmsh.model.occ.getMass(2, tag), centroid=tuple(float(c) for c in com),
            perimeter=perimeter or None, normal=normal,
        ))
    return faces


def inspect_step(path: Path) -> StepModel:
    path = Path(path)
    if not path.exists():
        raise StepImportError(f"Datei nicht gefunden: {path}")
    with _gmsh_session(path) as gmsh:
        vols = gmsh.model.getEntities(3)
        if not vols:
            raise StepImportError(
                "Die STEP-Datei enthält keinen Volumenkörper. Bitte das Fluidvolumen "
                "als geschlossenen Körper exportieren."
            )
        faces = _step_faces(gmsh)
        volume = sum(gmsh.model.occ.getMass(3, t) for _, t in vols)
        bb = gmsh.model.getBoundingBox(-1, -1)
    return StepModel(path, tuple(faces), len(vols), volume, (tuple(bb[:3]), tuple(bb[3:])))


def end_faces(faces, points: dict[int, np.ndarray], tol: float) -> list[StepFace]:
    """Ebene Flächen am Rand des Fluids (mögliche Öffnungen)."""

    def one_sided(f: StepFace) -> bool:
        """Öffnungen liegen am Rand des Fluids: in der Umgebung der Fläche (1,5-facher
        Radius) liegt das übrige Fluid nur auf einer Seite der Ebene. Absätze in einer
        Bohrung oder Enden von Innenrohren haben Fluid auf beiden Seiten."""
        if f.normal is None or not points or f.tag not in points:
            return True
        n, c = np.array(f.normal), np.array(f.centroid)
        own = points[f.tag] - c
        radius = float(np.max(np.linalg.norm(own - np.outer(own @ n, n), axis=1)))
        other = np.vstack([v for t, v in points.items() if t != f.tag]) - c
        d = other @ n
        lateral = np.linalg.norm(other - np.outer(d, n), axis=1)
        d = d[lateral <= 1.5 * radius]
        return bool(np.all(d >= -tol) or np.all(d <= tol))

    return [f for f in faces if f.is_planar and one_sided(f)]


def suggest_roles(model: StepModel) -> dict[int, str]:
    """Vorschlag: ebene Flächen am Rand des Fluids sind Öffnungen. Einlass ist die Öffnung am
    Anfang der längsten Ausdehnung (kleinste Koordinate), alle weiteren sind
    Auslässe. Der Benutzer muss den Vorschlag prüfen."""
    roles = {f.tag: "wall" for f in model.faces}
    lo, hi = map(np.array, model.bounds)
    axis = int(np.argmax(hi - lo))
    tol = 1e-6 + 1e-4 * float(np.max(hi - lo))
    points = _face_points(model)

    planar = sorted(end_faces(model.faces, points, tol),
                    key=lambda f: (f.centroid[axis], f.tag))
    for i, f in enumerate(planar):
        roles[f.tag] = "inlet" if i == 0 else "outlet"
    return roles


def _face_points(model: StepModel) -> dict[int, np.ndarray]:
    """Grob vernetzte Punkte je Fläche (für den Öffnungsvorschlag); leer, wenn nicht lesbar."""
    try:
        lo, hi = map(np.array, model.bounds)
        size = float(np.linalg.norm(hi - lo)) / 40
        with _gmsh_session(model.path) as gmsh:
            tris = _tessellate(gmsh, size)
        return {t: v.reshape(-1, 3) for t, v in tris.items() if len(v)}
    except Exception:  # noqa: BLE001 – ohne Punkte gilt jede ebene Fläche als Öffnung
        return {}


def check_roles(model: StepModel, roles: dict[int, str]) -> list[str]:
    """Fehlermeldungen zur Flächenzuordnung (leer = in Ordnung)."""
    errors = []
    if model.n_volumes != 1:
        errors.append(f"Die Datei enthält {model.n_volumes} Volumenkörper – erwartet wird genau einer "
                      "(das Fluidvolumen).")
    used = set(roles.get(f.tag, "wall") for f in model.faces)
    if "inlet" not in used:
        errors.append("Es ist keine Fläche als Einlass zugeordnet.")
    if "outlet" not in used:
        errors.append("Es ist keine Fläche als Auslass zugeordnet.")
    return errors


def _tessellate(gmsh, size: float) -> dict[int, np.ndarray]:
    """Dreiecke je Fläche als Array (n, 3, 3)."""
    gmsh.option.setNumber("Mesh.MeshSizeMax", size)
    gmsh.option.setNumber("Mesh.MeshSizeMin", size / 20)
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 24)  # Elemente je 2π Krümmung
    gmsh.option.setNumber("Mesh.Algorithm", 6)
    gmsh.model.mesh.generate(2)
    tags, coords, _ = gmsh.model.mesh.getNodes()
    lookup = np.empty(int(tags.max()) + 1, dtype=np.int64)
    lookup[tags.astype(np.int64)] = np.arange(len(tags))
    xyz = coords.reshape(-1, 3)
    result = {}
    for _, ftag in gmsh.model.getEntities(2):
        etypes, _, enodes = gmsh.model.mesh.getElements(2, ftag)
        tris = []
        for et, nodes in zip(etypes, enodes):
            if et == 2:  # 3-Knoten-Dreieck
                tris.append(xyz[lookup[nodes.astype(np.int64)]].reshape(-1, 3, 3))
        result[ftag] = np.concatenate(tris) if tris else np.zeros((0, 3, 3))
    return result


@dataclass
class StepGeometry:
    """STEP-Fluidvolumen mit Flächenzuordnung; Schnittstelle wie BendGeometry
    für :func:`cfd_studio.meshing.snappy.write_mesh_files`."""

    path: Path
    roles: dict[int, str]
    model: StepModel = field(init=False)

    def __post_init__(self) -> None:
        self.path = Path(self.path)
        self.model = inspect_step(self.path)
        self.roles = {int(k): v for k, v in self.roles.items()}

    @classmethod
    def from_model(cls, model: StepModel, roles: dict[int, str]) -> "StepGeometry":
        """Aus bereits gelesenem Modell erzeugen (ohne die Datei erneut zu lesen)."""
        geom = cls.__new__(cls)
        geom.path = Path(model.path)
        geom.roles = {int(k): v for k, v in roles.items()}
        geom.model = model
        return geom

    @property
    def inlet_faces(self) -> list[StepFace]:
        return [f for f in self.model.faces if self.roles.get(f.tag) == "inlet"]

    @property
    def diameter(self) -> float:
        """Bezugsdurchmesser: hydraulischer Durchmesser 4A/U des (größten) Einlasses
        (Kreisrohr: Innendurchmesser; Ringspalt: Spaltweite × 2)."""
        inlets = self.inlet_faces
        if not inlets:
            raise StepImportError("Kein Einlass zugeordnet")
        return max(inlets, key=lambda f: f.area).hydraulic_diameter

    @property
    def inlet_area(self) -> float:
        return sum(f.area for f in self.inlet_faces)

    @property
    def characteristic_length(self) -> float:
        lo, hi = map(np.array, self.model.bounds)
        return float(np.linalg.norm(hi - lo))

    def bounds(self, margin: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
        lo, hi = map(np.array, self.model.bounds)
        return lo - margin, hi + margin

    def location_in_mesh(self) -> np.ndarray:
        """Punkt sicher im Fluid: vom Einlass ein Stück ins Volumen hinein,
        mit Gmsh geprüft."""
        inlet = max(self.inlet_faces, key=lambda f: f.area)
        c = np.array(inlet.centroid)
        d = self.diameter
        with _gmsh_session(self.path) as gmsh:
            vol = gmsh.model.getEntities(3)[0][1]
            u, v = gmsh.model.getParametrization(2, inlet.tag, list(c))
            normal = np.array(gmsh.model.getNormal(inlet.tag, [u, v]))
            for dist in (0.25, 0.5, 0.1, 1.0):
                for sign in (1.0, -1.0):
                    p = c + sign * dist * d * normal + np.array([0.0123, 0.0137, 0.0071]) * d
                    if gmsh.model.isInside(3, vol, list(p)):
                        return p
            # Ringförmiger Einlass (z. B. Ringspalt): der Schwerpunkt liegt im Loch –
            # Punkte auf der Einlassfläche selbst verwenden (Dreiecksschwerpunkte)
            tris = _tessellate(gmsh, d / 10.0).get(inlet.tag, np.zeros((0, 3, 3)))
            for tri in tris[:: max(1, len(tris) // 20)]:
                q = tri.mean(axis=0)
                for dist in (0.1, 0.25, 0.05):
                    for sign in (1.0, -1.0):
                        p = q + sign * dist * d * normal
                        if gmsh.model.isInside(3, vol, list(p)):
                            return p
        raise StepImportError("Kein Punkt im Fluidvolumen hinter dem Einlass gefunden")

    def surface(self, size: float | None = None) -> dict[str, np.ndarray]:
        """Dreiecke je Bereich (inlet/outlet/wall), Normalen einheitlich nach außen."""
        size = size or self.diameter / 25.0
        with _gmsh_session(self.path) as gmsh:
            per_face = _tessellate(gmsh, size)
        surf = _to_polydata(per_face, self.roles)
        # Für geschlossene Flächen richtet VTK alle Dreiecke konsistent nach außen aus.
        surf = surf.compute_normals(cell_normals=True, point_normals=False, split_vertices=False,
                                    consistent_normals=True, auto_orient_normals=True)
        tris = np.asarray(surf.points)[surf.faces.reshape(-1, 4)[:, 1:]]
        role = np.asarray(surf.cell_data["role"])
        return {r: tris[role == i] for i, r in enumerate(ROLES)}

    def write_stl(self, path: Path, **kwargs) -> Path:
        from cfd_studio.geometry.test_models import write_regions_stl

        return write_regions_stl(path, self.surface(**kwargs))

    def face_triangles(self, tags, size: float | None = None) -> np.ndarray:
        """Dreiecke ausgewählter Flächen (für flächenbezogene lokale Netze)."""
        size = size or self.diameter / 25.0
        wanted = {int(t) for t in tags}
        unknown = wanted - {f.tag for f in self.model.faces}
        if unknown:
            raise StepImportError(f"Flächen nicht vorhanden: {sorted(unknown)}")
        with _gmsh_session(self.path) as gmsh:
            per_face = _tessellate(gmsh, size)
        return np.concatenate([per_face[t] for t in sorted(wanted)])

    def classify_points(self, points: np.ndarray, tags=None, size: float | None = None) -> np.ndarray:
        """Nächste STEP-Fläche je Punkt (z. B. Mittelpunkte der Netz-Wandflächen).

        Grundlage sind die Schwerpunkte einer feinen Triangulierung (Kantenlänge
        ``size``, Standard D/40); an Flächengrenzen kann die Zuordnung um etwa
        eine Dreiecksgröße schwanken. ``tags`` schränkt auf diese Flächen ein.
        """
        from scipy.spatial import cKDTree

        size = size or self.diameter / 40.0
        with _gmsh_session(self.path) as gmsh:
            per_face = _tessellate(gmsh, size)
        wanted = None if tags is None else {int(x) for x in tags}
        cents, owners = [], []
        for tag, tris in per_face.items():
            if len(tris) and (wanted is None or tag in wanted):
                cents.append(tris.mean(axis=1))
                owners.append(np.full(len(tris), tag))
        if not cents:
            raise StepImportError("Keine Flächen für die Zuordnung")
        _, idx = cKDTree(np.concatenate(cents)).query(np.asarray(points, dtype=float))
        return np.concatenate(owners)[idx]


def _to_polydata(per_face: dict[int, np.ndarray], roles: dict[int, str]):
    import pyvista as pv

    pts, faces, face_ids, role_ids = [], [], [], []
    offset = 0
    for tag, tris in per_face.items():
        n = len(tris)
        if not n:
            continue
        pts.append(tris.reshape(-1, 3))
        idx = offset + np.arange(3 * n).reshape(n, 3)
        faces.append(np.column_stack([np.full(n, 3), idx]).ravel())
        face_ids.append(np.full(n, tag))
        role_ids.append(np.full(n, ROLES.index(roles.get(tag, "wall"))))
        offset += 3 * n
    mesh = pv.PolyData(np.concatenate(pts), np.concatenate(faces))
    mesh.cell_data["face"] = np.concatenate(face_ids)
    mesh.cell_data["role"] = np.concatenate(role_ids)
    return mesh.clean(tolerance=1e-9, absolute=True)


def preview_mesh(path: Path, roles: dict[int, str], size: float | None = None):
    """PyVista-Oberfläche zur Vorschau; Zelldaten ``face`` (Flächennummer)
    und ``role`` (0 Wand, 1 Einlass, 2 Auslass)."""

    model = inspect_step(path)
    lo, hi = map(np.array, model.bounds)
    size = size or float(np.linalg.norm(hi - lo)) / 80.0
    with _gmsh_session(Path(path)) as gmsh:
        per_face = _tessellate(gmsh, size)
    return _to_polydata(per_face, roles)


# --------------------------------------------------------------------------
# Fluidvolumen aus einem Rohrbauteil (Wand mit offenen Enden)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class FluidExtraction:
    path: Path                    # neue STEP-Datei mit dem Fluidvolumen
    n_openings: int               # verschlossene Öffnungen (Deckel = Ein-/Auslässe)
    volume: float                 # m³
    opening_diameters: tuple[float, ...]


def _ring_faces(gmsh) -> dict[int, list[list[int]]]:
    """Ebene Flächen mit mehr als einer Randschleife (Stirnflächen mit Loch).
    Rückgabe: Fläche → Schleifen (Kurvenlisten), innere (kürzeste) zuerst."""
    occ = gmsh.model.occ
    rings = {}
    for _, f in gmsh.model.getEntities(2):
        if gmsh.model.getType(2, f) != "Plane":
            continue
        _, curves = occ.getCurveLoops(f)
        loops = [sorted({int(c) for c in loop}) for loop in curves]
        if len(loops) < 2:
            continue
        loops.sort(key=lambda lp: sum(occ.getMass(1, c) for c in lp))
        rings[f] = loops
    return rings


def _face_boundaries(gmsh, exclude=()) -> dict[int, set[int]]:
    return {f: {abs(int(c)) for _, c in gmsh.model.getBoundary([(2, f)], oriented=False)}
            for _, f in gmsh.model.getEntities(2) if f not in exclude}


def _components(boundary: dict[int, set[int]]) -> dict[int, int]:
    """Zusammenhängende Flächengruppen (über gemeinsame Kanten): Fläche → Gruppe."""
    comp: dict[int, int] = {}
    for start in boundary:
        if start in comp:
            continue
        comp[start] = start
        todo = [start]
        while todo:
            f = todo.pop()
            for g, cs in boundary.items():
                if g not in comp and cs & boundary[f]:
                    comp[g] = start
                    todo.append(g)
    return comp


def _openings(gmsh) -> dict[int, list[list[int]]]:
    """Echte Öffnungen: Stirnflächen mit Loch, deren Innenrand in den Hohlraum führt.

    Ringflächen gibt es auch außen (z. B. Flanschrückseite zwischen Rohr und
    Flanschrand). Unterscheidung über die Topologie: Die Wandflächen zerfallen
    ohne Ringflächen in Gruppen; die Außenhaut ist die Gruppe an den
    Außenrändern der Ringflächen. Eine Öffnung liegt vor, wenn der Innenrand
    an eine Gruppe grenzt, die nicht zur Außenhaut gehört (die Bohrung).
    """
    rings = _ring_faces(gmsh)
    if not rings:
        return {}
    boundary = _face_boundaries(gmsh, exclude=rings)
    comp = _components(boundary)

    def groups_at(curves) -> set[int]:
        return {comp[f] for f, cs in boundary.items() if cs & set(curves)}

    outer_skin = set()
    for loops in rings.values():
        for lp in loops[1:]:
            outer_skin |= groups_at(lp)
    openings = {f: loops for f, loops in rings.items() if not (groups_at(loops[0]) & outer_skin)}
    return openings


def count_open_ends(path: Path) -> int:
    """Anzahl der offenen Rohrenden. > 0 bedeutet: die Datei enthält
    vermutlich ein Bauteil (Rohrwand), nicht das Fluidvolumen."""
    with _gmsh_session(Path(path)) as gmsh:
        return len(_openings(gmsh))


def extract_fluid_volume(path: Path, out_path: Path) -> FluidExtraction:
    """Fluidvolumen eines Rohrbauteils oder einer vereinigten Baugruppe erzeugen.

    Zuerst als Hohlraum über eine Boolesche Zerlegung (``_extract_by_fragments``,
    auch für Flansche mit Schraubenlöchern, gestufte Bohrungen und Innenrohre);
    gelingt das nicht, über das Sammeln der Innenwände."""
    path, out_path = Path(path), Path(out_path)
    try:
        with _gmsh_session(path) as gmsh:
            if len(gmsh.model.getEntities(3)) != 1:
                raise StepImportError(
                    f"Erwartet wird genau ein Bauteil, gefunden: {len(gmsh.model.getEntities(3))} Volumenkörper.")
            n, volume, diameters = _extract_by_fragments(gmsh)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            gmsh.write(str(out_path))
        return FluidExtraction(out_path, n, volume, diameters)
    except Exception as first:  # noqa: BLE001 – zweites Verfahren versuchen
        try:
            return _extract_by_walls(path, out_path)
        except StepImportError:
            raise
        except Exception:  # noqa: BLE001 – Fehler des ersten Verfahrens melden
            raise first from None


def _extract_by_walls(path: Path, out_path: Path) -> FluidExtraction:
    """Fluidvolumen eines Rohrbauteils mit offenen Enden erzeugen (Innenwände sammeln).

    1. Stirnflächen mit Loch finden; die kürzeste Randschleife ist die
       Innenkontur der Öffnung.
    2. Jede Öffnung mit einer ebenen Deckelfläche verschließen.
    3. Ausgehend von den Innenkonturen alle zusammenhängenden Wandflächen
       sammeln, ohne über die Stirnflächen auf die Außenseite zu gelangen.
    4. Innenwand und Deckel zu einem geschlossenen Volumen vernähen.

    Gilt für Bauteile, deren Strömungsraum vollständig von Innenwänden und
    Öffnungen in ebenen Stirnflächen begrenzt ist (Rohre, Bögen, T-Stücke,
    Reduzierungen). Seitliche Bohrungen in gekrümmten Wänden werden nicht
    erkannt.
    """
    path, out_path = Path(path), Path(out_path)
    with _gmsh_session(path) as gmsh:
        occ = gmsh.model.occ
        solids = [t for _, t in gmsh.model.getEntities(3)]
        if len(solids) != 1:
            raise StepImportError(f"Erwartet wird genau ein Bauteil, gefunden: {len(solids)} Volumenkörper.")
        all_rings = _ring_faces(gmsh)
        rings = _openings(gmsh)
        if not rings:
            raise StepImportError("Keine offenen Rohrenden gefunden (Stirnflächen mit Loch). "
                                  "Enthält die Datei bereits das Fluidvolumen?")
        inner_curves = {c for loops in rings.values() for c in loops[0]}
        outer_curves = {c for loops in all_rings.values() for lp in loops[1:] for c in lp}
        outer_curves |= {c for f, loops in all_rings.items() if f not in rings for c in loops[0]}
        diameters = tuple(sum(occ.getMass(1, c) for c in loops[0]) / math.pi for loops in rings.values())

        # Nachbarschaft der Wandflächen über gemeinsame Kanten (ohne Stirnflächen)
        # Ringflächen, die keine Öffnungen sind (Flanschrückseiten), gehören zur Außenseite
        boundary = {f: cs for f, cs in _face_boundaries(gmsh, exclude=all_rings).items()}
        start = [f for f, cs in boundary.items() if cs & inner_curves]
        inner, todo = set(start), list(start)
        while todo:
            f = todo.pop()
            for g, cs in boundary.items():
                if g not in inner and cs & boundary[f]:
                    inner.add(g)
                    todo.append(g)
        if any(boundary[f] & outer_curves for f in inner):
            raise StepImportError(
                "Innen- und Außenwand hängen zusammen – der Strömungsraum lässt sich nicht "
                "automatisch abgrenzen. Bitte das Fluidvolumen im CAD-Programm erzeugen.")

        caps = [occ.addPlaneSurface([occ.addCurveLoop(loops[0])]) for loops in rings.values()]
        occ.synchronize()
        loop = occ.addSurfaceLoop(sorted(inner) + caps, sewing=True)
        fluid = occ.addVolume([loop])
        occ.synchronize()
        copy = occ.copy([(3, fluid)])
        occ.remove([(3, solids[0]), (3, fluid)], recursive=True)
        occ.removeAllDuplicates()
        occ.synchronize()
        vols = gmsh.model.getEntities(3)
        if len(vols) != 1:
            raise StepImportError("Fluidvolumen konnte nicht als einzelner Körper erzeugt werden.")
        volume = abs(occ.getMass(3, vols[0][1]))
        if volume <= 0:
            raise StepImportError("Das erzeugte Fluidvolumen ist leer.")
        del copy
        out_path.parent.mkdir(parents=True, exist_ok=True)
        gmsh.write(str(out_path))
    return FluidExtraction(out_path, len(rings), volume, diameters)


def _cap_candidates(gmsh) -> list[list[int]]:
    """Randschleifen in ebenen Stirnflächen, die als Deckel in Frage kommen:
    alle inneren Schleifen, die mittig zur Außenkontur liegen (Bohrung, Rohrende);
    außermittige Bohrungen (Schraubenlöcher) nicht."""
    occ = gmsh.model.occ

    def centre(loop):
        m = np.array([occ.getMass(1, c) for c in loop])
        pts = np.array([occ.getCenterOfMass(1, c) for c in loop])
        return (pts * m[:, None]).sum(axis=0) / m.sum(), m.sum()

    out = []
    for loops in _ring_faces(gmsh).values():
        c_out, length = centre(loops[-1])
        r_out = length / (2 * math.pi)
        for lp in loops[:-1]:
            if np.linalg.norm(centre(lp)[0] - c_out) <= 0.1 * r_out:
                out.append(lp)
    return out


def _extract_by_fragments(gmsh) -> tuple[int, float, tuple[float, ...]]:
    """Fluidvolumen als Hohlraum: Hüllquader minus Bauteil, unterteilt durch Deckel in
    allen in Frage kommenden Öffnungen. Hohlraumteile ohne Kontakt zum Quaderrand sind
    innen; die größte über Deckel zusammenhängende Gruppe ist der Strömungsraum.
    Deckel zwischen zwei inneren Teilen (Absätze, Innenrohre) verschwinden beim
    Vereinigen; Deckel zur Außenseite sind die Öffnungen.
    Liefert (Zahl der Öffnungen, Volumen, Öffnungsdurchmesser)."""
    occ = gmsh.model.occ
    solids = gmsh.model.getEntities(3)
    caps = [occ.addPlaneSurface([occ.addCurveLoop(lp)]) for lp in _cap_candidates(gmsh)]
    occ.synchronize()
    if not caps:
        raise StepImportError("Keine offenen Rohrenden gefunden (Stirnflächen mit Loch).")
    x0, y0, z0, x1, y1, z1 = occ.getBoundingBox(*solids[0])
    pad = 0.1 * max(x1 - x0, y1 - y0, z1 - z0)
    bb = (x0 - pad, y0 - pad, z0 - pad, x1 + pad, y1 + pad, z1 + pad)
    box = occ.addBox(bb[0], bb[1], bb[2], bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2])
    _, outmap = occ.fragment([(3, box)], list(solids) + [(2, c) for c in caps])
    occ.synchronize()
    solid_parts = {t for dmap in outmap[1:1 + len(solids)] for d, t in dmap if d == 3}
    pieces = [t for d, t in outmap[0] if d == 3 and t not in solid_parts]

    def touches_box(t: int) -> bool:
        b = occ.getBoundingBox(3, t)
        return any(abs(b[i] - bb[i]) < 0.02 * pad for i in range(6))

    exterior = [t for t in pieces if touches_box(t)]
    interior = [t for t in pieces if not touches_box(t)]
    if not interior:
        raise StepImportError("Kein geschlossener Strömungsraum gefunden.")
    bnd = {t: {abs(e) for _, e in gmsh.model.getBoundary([(3, t)], oriented=False)} for t in pieces}
    groups, seen = [], set()
    for t in interior:
        if t in seen:
            continue
        group, todo = {t}, [t]
        seen.add(t)
        while todo:
            u = todo.pop()
            for v in interior:
                if v not in seen and bnd[u] & bnd[v]:
                    seen.add(v)
                    group.add(v)
                    todo.append(v)
        groups.append(group)
    best = max(groups, key=lambda g: sum(occ.getMass(3, t) for t in g))
    ext_faces = set().union(*(bnd[t] for t in exterior)) if exterior else set()
    openings = sorted(set().union(*(bnd[t] for t in best)) & ext_faces)
    if not openings:
        raise StepImportError("Der Strömungsraum hat keine Öffnung nach außen.")
    diameters = tuple(math.sqrt(4 * occ.getMass(2, f) / math.pi) for f in openings)
    keep = sorted(best)
    if len(keep) > 1:
        fused, _ = occ.fuse([(3, keep[0])], [(3, t) for t in keep[1:]])
        keep = [t for d, t in fused if d == 3]
    occ.synchronize()
    occ.remove([e for e in gmsh.model.getEntities(3) if e[1] not in keep], recursive=True)
    occ.synchronize()
    occ.removeAllDuplicates()
    occ.synchronize()
    vols = gmsh.model.getEntities(3)
    if len(vols) != 1:
        raise StepImportError("Fluidvolumen konnte nicht als einzelner Körper erzeugt werden.")
    return len(openings), abs(occ.getMass(3, vols[0][1])), diameters


def merge_bodies(path: Path, out_path: Path) -> int:
    """Alle Volumenkörper einer STEP-Datei zu einem Körper vereinigen
    (Baugruppen aus Rohrsegmenten, Flanschen, Formstücken).

    Liefert die Zahl der Körper nach dem Vereinigen (1 = Erfolg; > 1, wenn
    sich Körper nicht berühren).
    """
    path, out_path = Path(path), Path(out_path)
    with _gmsh_session(path) as gmsh:
        occ = gmsh.model.occ
        vols = gmsh.model.getEntities(3)
        if len(vols) > 1:
            occ.fuse(vols[:1], vols[1:])
            occ.removeAllDuplicates()
            occ.synchronize()
        n = len(gmsh.model.getEntities(3))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        gmsh.write(str(out_path))
    return n
