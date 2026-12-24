"""Baugruppe → Bereiche für die gekoppelte Wärmeübertragung (Fluide und Festkörper).

Wie in SolidWorks Flow Simulation („Analyseart Intern“, Deckel an den
Öffnungen, Hohlräume ohne Strömungsbedingungen ausschließen):

1. Alle Körper der STEP-Baugruppe werden in einem Hüllquader „fragmentiert“
   (Boolesche Zerlegung mit gemeinsamen, konformen Grenzflächen).
2. Hohlraumteile ohne Kontakt zum Quaderrand sind innen; über gemeinsame
   Flächen zusammenhängende Teile bilden einen Fluidraum.
3. Öffnungen sind Flächen eines Fluidraums zu einem **Deckel** (Körper, dessen
   Name „Deckel“ oder „Lid“ enthält) oder – ohne Deckel – zu einer ebenen
   Kappe in einem offenen Rohrende. Fluidräume mit mindestens zwei Öffnungen
   werden berechnet, alle anderen Hohlräume ausgeschlossen (adiabat).
4. Alle Grenzflächen werden trianguliert und nach den angrenzenden Bereichen
   benannt (``fluid1__body3``, ``fluid1__DECKEL_ABGAS_EIN``, ``body3__aussen``)
   und als eine STL-Datei für snappyHexMesh geschrieben.

Ergebnis ist eine :class:`ChtGeometry` (auch als JSON gespeichert), die
Vernetzung und Fallaufbau ohne erneutes Lesen der STEP-Datei nutzen.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from cfd_studio.geometry.cad_import import (StepImportError, _cap_candidates, _gmsh_session, _ring_faces,
                                            _step_faces, _tessellate, end_faces)

LID_WORDS = ("deckel", "lid")
# Deckel, die nach ihrer Funktion benannt sind („Abgaseintritt“, „Wasser_Auslass“): nur einfache Körper
PORT_WORDS = ("eintritt", "austritt", "einlass", "auslass", "zulauf", "ablauf", "inlet", "outlet")
LID_MAX_FACES = 10
GEOMETRY_FILE = "cht_geometry.json"
CAD_FACES_FILE = "cad_faces.npz"        # Dreiecke je CAD-Fläche (m), Schlüssel wie ChtGeometry.cad_faces[i]["id"]
ANALYSIS_FILE = "analyse.json"          # Wahl beim Import, die auch für erneutes Zerlegen gilt
SURFACE_FILE = "regions.stl"


def is_lid(name: str, n_faces: int | None = None, extra: tuple[str, ...] = ()) -> bool:
    """Deckel an einer Öffnung: Name enthält „Deckel“/„Lid“ (oder einen der ``extra``-Namensteile, z. B.
    „Teil1^61014“ für eine Scheibe ohne Deckelnamen), oder er ist nach der Öffnung benannt und ein
    einfacher Körper (wenige Flächen, z. B. eine Scheibe)."""
    n = name.lower()
    if any(w in n for w in LID_WORDS) or any(w.lower() in n for w in extra if w):
        return True
    return n_faces is not None and n_faces <= LID_MAX_FACES and any(w in n for w in PORT_WORDS)


def name_matches(name: str, words) -> bool:
    """Passt ein Bauteilname zu einer Liste von Namensteilen? „=Name“ meint genau diesen Namen."""
    n = name.lower()
    return any((n == w[1:].lower()) if w.startswith("=") else (w.lower() in n) for w in words if w)


def exact_word(name: str, others) -> str:
    """Eintrag für „Teile weglassen“, der nur Teile mit diesem Namen trifft."""
    return f"={name}" if any(name.lower() in o.lower() for o in others if o != name) else name


SCREW_WORDS = ("schraube", "screw", "bolt", "mutter", "nut", "washer", "unterlegscheibe", "niet", "rivet")
SMALL_PART_VOLUME = 2e-6        # m³ (2 cm³): Kleinteile wie Schrauben, Muttern, Scheiben
SMALL_PART_MIN_COUNT = 4        # so oft muss ein kleines Teil vorkommen, damit es als Schraube vermutet wird


def part_groups(geo) -> list[dict]:
    """Bauteile nach Namen gruppiert (gleichnamige Teile, z. B. 32 Schrauben), größte Gesamtzahl zuerst:
    [{name, count, volume (mittleres Volumen m³), total (m³), keys}]."""
    groups: dict[str, list] = {}
    for b in geo.bodies:
        groups.setdefault(b.name, []).append(b)
    out = [{"name": n, "count": len(bs), "volume": sum(b.volume for b in bs) / len(bs),
            "total": sum(b.volume for b in bs), "keys": [b.key for b in bs]} for n, bs in groups.items()]
    return sorted(out, key=lambda g: (-g["count"], g["name"]))


def suggest_exclusions(groups: list[dict]) -> list[str]:
    """Namen, die für die Strömung meist unwichtig sind: Schrauben, Muttern, Scheiben (nach dem Namen) und
    kleine Teile (höchstens 2 cm³), die mehrfach vorkommen."""
    return [g["name"] for g in groups
            if any(w in g["name"].lower() for w in SCREW_WORDS)
            or (g["volume"] <= SMALL_PART_VOLUME and g["count"] >= SMALL_PART_MIN_COUNT)]


def safe_name(name: str) -> str:
    """Name für OpenFOAM-Patches (nur Buchstaben, Ziffern, Unterstrich)."""
    s = (name.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
         .replace("Ä", "Ae").replace("Ö", "Oe").replace("Ü", "Ue"))
    s = re.sub(r"[^A-Za-z0-9_]+", "_", s).strip("_")
    return s or "x"


@dataclass
class Opening:
    name: str                       # Deckelname oder „Oeffnung_<n>“
    patch: str                      # Patchname in der STL-Datei (<fluid>__<name>)
    area: float                     # m²
    centroid: tuple[float, float, float]

    @property
    def diameter(self) -> float:
        return math.sqrt(4 * self.area / math.pi)


@dataclass
class Body:
    key: str                        # body<n>
    name: str                       # Bauteilname aus der STEP-Datei
    volume: float                   # m³
    bounds: tuple                   # (xmin, ymin, zmin, xmax, ymax, zmax) in m
    point: tuple | None = None      # Punkt im Inneren (None: keiner gefunden)
    depth: float = 0.0              # m, Abstand dieses Punkts zur Oberfläche (dünne Teile: klein)
    color: tuple | None = None      # Farbe aus der STEP-Datei (r, g, b) 0…255, None = keine


@dataclass
class FluidSpace:
    key: str                        # fluid<n>
    volume: float
    bounds: tuple
    point: tuple
    openings: list[Opening] = field(default_factory=list)
    solids: list[str] = field(default_factory=list)   # angrenzende Körper (Schlüssel)


@dataclass
class ChtGeometry:
    step: str
    fluids: list[FluidSpace]
    bodies: list[Body]
    lids: list[str]
    ignored: list[str]
    excluded_volume: float          # m³, ausgeschlossene Hohlräume
    patches: dict[str, float]       # Patchname → Fläche m²
    bounds: tuple
    surface: str = SURFACE_FILE
    symmetry: tuple | None = None   # ("x", -1): Halbmodell, Seite x < 0
    # poröse Teile (Lochbleche): aus den Festkörpern genommen, Raum wird Fluid mit Porositätszone
    porous: list = field(default_factory=list)      # [{"name": …, "bounds": (x0, y0, z0, x1, y1, z1) in m}]
    # je CAD-Fläche am Rand eines Bereichs: {"id": "f<gmsh-Nummer>", "patch": Schlüssel aus patches,
    # "area": m², "center": [x, y, z] m, "normal": flächengewichtete mittlere Normale (eben: Länge 1;
    # Vorzeichen folgt der CAD-Fläche, nicht unbedingt nach außen)}; ältere Zerlegungen: leer
    cad_faces: list = field(default_factory=list)
    flow_volume: bool = False       # der (einzige) Körper ist selbst das Strömungsvolumen

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ChtGeometry":
        fluids = [FluidSpace(**{**f, "openings": [Opening(**o) for o in f["openings"]]}) for f in d["fluids"]]
        return cls(d["step"], fluids, [Body(**b) for b in d["bodies"]], list(d["lids"]), list(d["ignored"]),
                   float(d["excluded_volume"]), dict(d["patches"]), tuple(d["bounds"]), d.get("surface", SURFACE_FILE),
                   tuple(d["symmetry"]) if d.get("symmetry") else None, list(d.get("porous", [])),
                   list(d.get("cad_faces", [])), bool(d.get("flow_volume", False)))

    def save(self, directory: Path) -> Path:
        path = Path(directory) / GEOMETRY_FILE
        path.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
        return path

    @classmethod
    def load(cls, directory: Path) -> "ChtGeometry":
        return cls.from_dict(json.loads((Path(directory) / GEOMETRY_FILE).read_text(encoding="utf-8")))

    def body(self, key: str) -> Body:
        return next(b for b in self.bodies if b.key == key)


def _step_digest(step: Path) -> str:
    """Prüfsumme der STEP-Daten, ohne Text davor oder danach (den entfernt ``copy_as_step`` beim Import)."""
    data = Path(step).read_bytes()
    upper = data.upper()
    start, end = upper.find(b"ISO-10303-21"), upper.rfind(b"END-ISO-10303-21")
    return hashlib.sha256(data[max(start, 0):end if end > start else len(data)]).hexdigest()


def set_flow_volume(geometry_dir: Path, step: Path, on: bool = True, name: str | None = None,
                    external: str = "") -> None:
    """Für die STEP-Datei ``step`` festhalten: Der Körper ist selbst das Strömungsvolumen. ``name``: unter
    diesem Dateinamen wird sie zerlegt (Kopie im Projekt). ``external``: Anströmrichtung (z. B. „x+“), wenn der
    Körper der Berechnungsraum einer externen Strömung ist. Wird nur auf ausdrückliche Wahl gesetzt und gilt
    nur für genau diesen Inhalt – sonst würde ein Bauteil ohne Deckel ohne Meldung als Fluid gerechnet."""
    d = Path(geometry_dir)
    d.mkdir(parents=True, exist_ok=True)
    choice = {"flow_volume": bool(on), "step": name or Path(step).name, "sha256": _step_digest(step) if on else "",
              "external": external if on else ""}
    (d / ANALYSIS_FILE).write_text(json.dumps(choice, ensure_ascii=False), encoding="utf-8", newline="\n")


def flow_volume_mode(geometry_dir: Path, step: Path) -> bool:
    try:
        d = json.loads((Path(geometry_dir) / ANALYSIS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not d.get("flow_volume") or d.get("step") != Path(step).name:
        return False
    try:
        return d.get("sha256") == _step_digest(step)
    except OSError:
        return False


def external_direction(geometry_dir: Path, step: Path) -> str:
    """Anströmrichtung, wenn ``step`` der Berechnungsraum einer externen Strömung ist, sonst ""."""
    if not flow_volume_mode(geometry_dir, step):
        return ""
    return json.loads((Path(geometry_dir) / ANALYSIS_FILE).read_text(encoding="utf-8")).get("external") or ""


def load_face_triangles(geometry_dir: Path) -> dict[str, np.ndarray]:
    """Dreiecke je CAD-Fläche (n, 3, 3) in m; leer, wenn die Zerlegung noch keine gespeichert hat."""
    try:
        with np.load(Path(geometry_dir) / CAD_FACES_FILE) as data:
            return {k: data[k] for k in data.files}
    except (OSError, ValueError):
        return {}


def _cad_faces(occ, face_name: dict[int, str], face_tris: dict[int, np.ndarray], out_dir: Path) -> list[dict]:
    """Die Flächen hinter jedem Patch mit ihren Dreiecken festhalten, damit sich ein Netzpatch später nach
    CAD-Flächen teilen lässt. Kleine, nicht triangulierte Flächen stehen mit leerem Feld darin."""
    faces, triangles = [], {}
    for f, patch in face_name.items():
        key = f"f{f}"
        tri = np.asarray(face_tris.get(f, ()), dtype=float).reshape(-1, 3, 3)
        triangles[key] = tri
        vec = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        total = float(np.linalg.norm(vec, axis=1).sum())
        normal = vec.sum(axis=0) / total if total > 0 else np.zeros(3)
        faces.append({"id": key, "patch": patch, "area": abs(float(occ.getMass(2, f))),
                      "center": [float(x) for x in occ.getCenterOfMass(2, f)],
                      "normal": [float(x) for x in normal]})
    np.savez_compressed(Path(out_dir) / CAD_FACES_FILE, **triangles)
    return faces


class _SurfacePoints:
    """Punkt im Inneren eines Bereichs über seine geschlossene Dreiecksoberfläche:
    viele Zufallspunkte auf einmal prüfen (Strahlverfahren, unabhängig von der
    Dreiecksorientierung) und den Punkt mit dem größten echten Abstand zur Oberfläche nehmen."""

    def __init__(self, patches: dict[str, np.ndarray], n: int = 20000, seed: int = 1):
        self.patches = patches
        self.n = n
        self.rng = np.random.default_rng(seed)
        self._surf: dict = {}

    def surface(self, key: str):
        import pyvista as pv

        if key not in self._surf:
            parts = [t for name, t in self.patches.items() if key in name.split("__")]
            if not parts:
                self._surf[key] = None
            else:
                tri = np.concatenate(parts)
                pts = tri.reshape(-1, 3)
                cells = np.hstack([np.full((len(tri), 1), 3), np.arange(len(pts)).reshape(-1, 3)])
                size = float((pts.max(axis=0) - pts.min(axis=0)).max())
                self._surf[key] = pv.PolyData(pts, cells).clean(tolerance=1e-9 * size)
        return self._surf[key]

    def distance(self, key: str, points: np.ndarray) -> np.ndarray:
        surf = self.surface(key)
        _, closest = surf.find_closest_cell(np.asarray(points, dtype=float), return_closest_point=True)
        return np.linalg.norm(np.asarray(points) - closest, axis=1)

    def best(self, key: str, inside: np.ndarray) -> tuple:
        inside = np.asarray(inside, dtype=float)[:3000]
        d = self.distance(key, inside)
        k = int(np.argmax(d))
        return tuple(float(x) for x in inside[k]) + (float(d[k]),)

    def point(self, key: str) -> tuple | None:
        import warnings

        import pyvista as pv

        surf = self.surface(key)
        if surf is None or surf.n_cells == 0:
            return None
        lo, hi = np.array(surf.bounds[0::2]), np.array(surf.bounds[1::2])
        for _ in range(3):                     # bei sehr dünnen Teilen mehrfach versuchen
            cand = lo + self.rng.random((self.n, 3)) * (hi - lo)
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    sel = pv.PolyData(cand).select_enclosed_points(surf, tolerance=1e-9, check_surface=False)
            except Exception:  # noqa: BLE001 – dann der langsame Weg über den CAD-Kern
                return None
            inside = cand[np.asarray(sel.point_data["SelectedPoints"], dtype=bool)]
            if len(inside):
                return self.best(key, inside)
        return None


def _interior_point(gmsh, tags: list[int], probe: np.ndarray | None, n: int = 4000,
                    rng=np.random.default_rng(1)) -> tuple | None:
    """Punkt in einem Volumen (Teile ``tags``), möglichst weit von der Oberfläche
    (``probe``: Oberflächenpunkte für den Abstand). None, wenn keiner gefunden wird."""
    from scipy.spatial import cKDTree

    occ = gmsh.model.occ
    cands = []
    for t in sorted(tags, key=lambda t: -occ.getMass(3, t))[:20]:
        b = np.array(occ.getBoundingBox(3, t))
        pts = b[:3] + rng.random((n // min(len(tags), 20) + 50, 3)) * (b[3:] - b[:3])
        for p in pts:
            if gmsh.model.isInside(3, t, list(p)):
                cands.append(p)
    if not cands:
        return None
    cands = np.array(cands)
    if probe is None or len(probe) == 0:
        return tuple(float(x) for x in cands[0])
    d, _ = cKDTree(probe).query(cands)
    best = int(np.argmax(d))
    return tuple(float(x) for x in cands[best]) + (float(d[best]),)


SYMMETRY_PATCH = "symmetrie"

# Fortschritt: Meldungen „@@<Anteil von>|<Anteil bis>|<geschätzte Sekunden>|<Text>“ beschreiben eine
# Stufe (Anteile 0…1 am Gesamtimport); die Oberfläche zeigt damit Balken und Restzeit.
# Kalibriert an einer Baugruppe mit ~3700 CAD-Flächen (Zerlegung ≈ 420 s auf 2,1 GHz).
SEC_PER_FACE_FRAGMENT = 0.11
SEC_PER_FACE_TESSELLATE = 0.006


def stage_message(f0: float, f1: float, seconds: float, text: str) -> str:
    return f"@@{f0:.3f}|{f1:.3f}|{max(seconds, 0.5):.1f}|{text}"


def stage_plan(n_faces: int, n_solids: int, megabytes: float = 1.0) -> dict[str, tuple[float, float, float]]:
    """(Anteil von, Anteil bis, geschätzte Sekunden) je Stufe; Anteile proportional zur Dauer."""
    times = {"read": 0.5 * megabytes + 2.0,
             "fragment": SEC_PER_FACE_FRAGMENT * n_faces + 2.0,
             "tessellate": SEC_PER_FACE_TESSELLATE * n_faces + 2.0,
             "points": 1.5 * n_solids + 3.0}
    total, f0, out = sum(times.values()), 0.0, {}
    for key, t in times.items():
        f1 = f0 + t / total
        out[key] = (f0, f1, t)
        f0 = f1
    return out


def step_counts(path: Path) -> tuple[int, int, float]:
    """(Flächen, Körper, Größe in MB) direkt aus dem STEP-Text – für die Zeitschätzung vor dem Lesen."""
    try:
        text = Path(path).read_text(encoding="latin-1", errors="replace")
    except OSError:
        return 0, 0, 0.0
    return text.count("ADVANCED_FACE"), max(text.count("MANIFOLD_SOLID_BREP"), 1), len(text) / 1e6


def assembly_ports(path: Path) -> list[str]:
    """Bauteilnamen einer STEP-Baugruppe, die nach Deckeln/Öffnungen aussehen (schnell, ohne CAD-Kern).

    Leer, wenn die Datei kein mehrteiliges Produkt ist."""
    try:
        text = Path(path).read_text(encoding="latin-1", errors="replace")
    except OSError:
        return []
    names = sorted({m.group(1) for m in re.finditer(r"PRODUCT\s*\(\s*'([^']*)'", text)})
    if len(names) < 3:          # Baugruppe + mindestens zwei Teile
        return []
    return [n for n in names if any(w in n.lower() for w in LID_WORDS + PORT_WORDS)]


def step_text(name: str) -> str:
    """STEP-Zeichenkodierung (``\\X2\\00FC\\X0\\`` = ü) in lesbaren Text umwandeln."""
    def x2(m):
        h = m.group(1)
        return "".join(chr(int(h[i:i + 4], 16)) for i in range(0, len(h) - 3, 4))
    name = re.sub(r"\\X2\\([0-9A-Fa-f]+)\\X0\\", x2, name)
    return re.sub(r"\\X\\([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), name)


def step_parts(path: Path) -> list[str]:
    """Bauteilnamen einer mehrteiligen STEP-Datei (schnell, ohne CAD-Kern); leer bei nur einem Körper.

    Gezählt werden die Volumenkörper; die Namen stammen aus den PRODUCT-Einträgen ohne die
    übergeordnete Baugruppe."""
    try:
        text = Path(path).read_text(encoding="latin-1", errors="replace")
    except OSError:
        return []
    n_solids = len(re.findall(r"MANIFOLD_SOLID_BREP\s*\(|BREP_WITH_VOIDS\s*\(", text))
    if n_solids < 2:
        return []
    names = [m.group(1) for m in re.finditer(r"PRODUCT\s*\(\s*'([^']*)'", text)]
    # übergeordnete Baugruppen: Produkte, die in NEXT_ASSEMBLY_USAGE_OCCURRENCE als „relating“ vorkommen
    defs = dict(re.findall(r"#(\d+)\s*=\s*PRODUCT_DEFINITION\s*\(\s*'[^']*'\s*,\s*'[^']*'\s*,\s*#(\d+)", text))
    forms = dict(re.findall(r"#(\d+)\s*=\s*PRODUCT_DEFINITION_FORMATION\w*\s*\(\s*'[^']*'\s*,\s*'[^']*'\s*,\s*#(\d+)", text))
    prods = dict(re.findall(r"#(\d+)\s*=\s*PRODUCT\s*\(\s*'([^']*)'", text))
    parents = set()
    for rel in re.findall(r"NEXT_ASSEMBLY_USAGE_OCCURRENCE\s*\([^;]*?#(\d+)\s*,\s*#\d+", text):
        prod = prods.get(forms.get(defs.get(rel, ""), ""), None)
        if prod is not None:
            parents.add(prod)
    leaves = sorted({step_text(n) for n in names if n not in parents})
    return leaves or [f"Teil {i + 1}" for i in range(n_solids)]


def _extruded_lid(gmsh, outline: list, axis: np.ndarray) -> int:
    """Deckel auf einer nicht runden Öffnung: Randschleife füllen und entlang ``axis`` ausziehen. Die Schleife
    wird im CAD wiedergesucht (exakte Kanten); passt keine, gelten die gespeicherten Randpunkte."""
    occ = gmsh.model.occ
    pts = np.asarray(outline, dtype=float)
    size = float(np.ptp(pts, axis=0).max())
    length = float(np.linalg.norm(np.roll(pts, -1, axis=0) - pts, axis=1).sum())
    curves = None
    for loops in _ring_faces(gmsh).values():
        for lp in loops:
            if abs(sum(occ.getMass(1, c) for c in lp) - length) > 0.02 * length:
                continue
            box = np.array([occ.getBoundingBox(1, c) for c in lp])
            lo, hi = box[:, :3].min(axis=0), box[:, 3:].max(axis=0)
            if max(np.abs(lo - pts.min(axis=0)).max(), np.abs(hi - pts.max(axis=0)).max()) < 0.01 * size:
                curves = lp
    if curves is None:
        p = [occ.addPoint(*q) for q in pts]
        curves = [occ.addLine(a, b) for a, b in zip(p, p[1:] + p[:1])]
    surface = occ.addPlaneSurface([occ.addCurveLoop(curves)])
    out = occ.extrude([(2, surface)], *axis)
    return next(t for d, t in out if d == 3)


def cad_color(gmsh, tag: int) -> tuple | None:
    """Farbe eines Körpers aus der STEP-Datei (häufigste Flächenfarbe, sonst Körperfarbe); None ohne Farbe."""
    try:
        counts: dict = {}
        for _d, f in gmsh.model.getBoundary([(3, tag)], oriented=False):
            c = tuple(gmsh.model.getColor(2, abs(f)))
            if len(c) == 4 and c[3] > 0:
                counts[c[:3]] = counts.get(c[:3], 0) + 1
        if counts:
            return tuple(int(x) for x in max(counts, key=counts.get))
        c = tuple(gmsh.model.getColor(3, tag))
        return tuple(int(x) for x in c[:3]) if len(c) == 4 and c[3] > 0 else None
    except Exception:  # noqa: BLE001 – Farbe ist Zusatz
        return None


def read_cad_colors(step: Path) -> dict[str, tuple]:
    """Bauteilname → Farbe aus der STEP-Datei (für Zerlegungen ohne gespeicherte Farben)."""
    out: dict[str, tuple] = {}
    with _gmsh_session(Path(step)) as gmsh:
        for _d, t in gmsh.model.getEntities(3):
            name = gmsh.model.getEntityName(3, t).split("/")[-1] or f"Teil {t}"
            c = cad_color(gmsh, t)
            if c is not None:
                out.setdefault(name, c)
    return out


def parse_stage(message: str) -> tuple[float, float, float, str] | None:
    if not message.startswith("@@"):
        return None
    try:
        a, b, c, text = message[2:].split("|", 3)
        return float(a), float(b), float(c), text
    except ValueError:
        return None


THREADS_ENV = "CFD_STUDIO_ZERLEGUNG_KERNE"      # optionale Vorgabe der Kernzahl (Standard: alle); 1 spart Speicher


def _assembly_spaces(gmsh, solids, names, colors, ignored, lids, discs, symmetry, threads, plan, say):
    """Strömungsräume einer Baugruppe: Zerlegung im Hüllquader, Hohlräume mit mindestens zwei Öffnungen."""
    occ = gmsh.model.occ
    own_lids: set[int] = set()                     # ergänzte Deckel heißen, wie der Anwender will
    for k, d in enumerate(discs, 1):
        cx, cy, cz = (float(v) for v in d["center"])
        ax = np.array([float(v) for v in d.get("axis", (0, 0, 1))])
        ax = ax / np.linalg.norm(ax) * float(d["thickness"])
        t = (_extruded_lid(gmsh, d["outline"], ax) if d.get("outline") else
             occ.addCylinder(cx, cy, cz, *ax, float(d["diameter"]) / 2.0))
        occ.synchronize()
        names[t] = d.get("name") or f"DECKEL_Scheibe_{k}"
        own_lids.add(t)
        colors[t] = None
        gmsh.model.setEntityName(3, t, names[t])
        say(f"Deckelscheibe „{names[t]}“ ergänzt (Ø {float(d['diameter']) * 1000:.0f} mm, "
            f"Dicke {float(d['thickness']) * 1000:.0f} mm).")
    solids = gmsh.model.getEntities(3)
    n_faces_of = {t: len(gmsh.model.getBoundary([(3, t)], oriented=False)) for _, t in solids}
    n_faces = sum(n_faces_of.values())
    lid_tags = {t for _, t in solids if t in own_lids or is_lid(names[t], n_faces_of[t], tuple(lids))}
    say(f"{len(solids)} Körper, davon {len(lid_tags)} Deckel" + (f", {len(ignored)} weggelassen" if ignored else ""))

    caps = []
    for lp in _cap_candidates(gmsh):
        try:
            caps.append(occ.addPlaneSurface([occ.addCurveLoop(lp)]))
        except Exception:  # noqa: BLE001 – nicht schließbare Schleife: keine Kappe
            pass
    occ.synchronize()
    bbs = np.array([occ.getBoundingBox(3, t) for _, t in solids])
    lo, hi = bbs[:, :3].min(axis=0), bbs[:, 3:].max(axis=0)
    pad = 0.05 * float((hi - lo).max())
    bb = (*(lo - pad), *(hi + pad))
    box = occ.addBox(bb[0], bb[1], bb[2], bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2])
    tools = list(solids) + [(2, c) for c in caps]
    sym_axis = None
    if symmetry:
        sym_axis, sym_side = "xyz".index(symmetry[0]), int(symmetry[1])
        # Ebene durch den ganzen Hüllquader (Quader dünn genug, um als Fläche zu dienen: eine Seite)
        eps = 1e-6 * float((hi - lo).max())
        lo_p, size_p = list(bb[:3]), [bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2]]
        lo_p[sym_axis], size_p[sym_axis] = -eps, 2 * eps
        slab = occ.addBox(*lo_p, *size_p)
        occ.synchronize()
        face = min((f for _, f in gmsh.model.getBoundary([(3, slab)], oriented=False)),
                   key=lambda f: abs(occ.getCenterOfMass(2, abs(f))[sym_axis] + eps))
        plane = occ.copy([(2, abs(face))])
        occ.remove([(3, slab)], recursive=True)
        occ.translate(plane, *[eps if k == sym_axis else 0.0 for k in range(3)])
        occ.synchronize()
        tools += plane
    threads = max(1, threads or _default_threads())
    gmsh.option.setNumber("General.NumThreads", threads)
    gmsh.option.setNumber("Geometry.OCCParallel", 1 if threads > 1 else 0)   # OpenCASCADE-Booleans parallel
    say(stage_message(*plan["fragment"], f"Zerlegung der Baugruppe ({n_faces} CAD-Flächen)"))
    say(f"Boolesche Zerlegung der Baugruppe auf {threads} Kernen (kann einige Minuten dauern) …")
    _, outmap = occ.fragment([(3, box)], tools)
    occ.synchronize()

    owner: dict[int, int] = {}          # Volumenteil → ursprünglicher Körper
    for (_, t), pieces in zip(solids, outmap[1:1 + len(solids)]):
        for d, p in pieces:
            if d == 3:
                owner.setdefault(p, t)
    voids = [t for d, t in outmap[0] if d == 3 and t not in owner]
    dropped: set[int] = set()
    if sym_axis is not None:     # Teile auf der weggelassenen Seite der Symmetrieebene
        for _, t in gmsh.model.getEntities(3):
            if occ.getCenterOfMass(3, t)[sym_axis] * sym_side < 0:
                dropped.add(t)
        owner = {p: t for p, t in owner.items() if p not in dropped}
        voids = [t for t in voids if t not in dropped]

    def touches_box(t: int) -> bool:
        b = occ.getBoundingBox(3, t)
        return any(abs(b[i] - bb[i]) < 0.02 * pad for i in range(6))

    sym_faces: set[int] = set()
    if sym_axis is not None:
        tol_p = 1e-6 * float((hi - lo).max())
        for _, f in gmsh.model.getEntities(2):
            b = occ.getBoundingBox(2, f)
            if abs(b[sym_axis]) < 10 * tol_p and abs(b[3 + sym_axis]) < 10 * tol_p:
                sym_faces.add(f)

    exterior = {t for t in voids if touches_box(t)}
    interior = [t for t in voids if t not in exterior]
    bnd = {t: {abs(e) for _, e in gmsh.model.getBoundary([(3, t)], oriented=False)}
           for _, t in gmsh.model.getEntities(3)}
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

    lid_pieces = {p for p, t in owner.items() if t in lid_tags}
    ext_faces = set().union(*(bnd[t] for t in exterior)) if exterior else set()
    # Innere Deckel: grenzt ein Deckel nur an Hohlräume derselben Gruppe (Fluid auf beiden Seiten, z. B. ein
    # Deckel mitten im Gasweg), ist er keine Öffnung, sondern wird zu Fluid – sonst trennt er als Wand
    # den Strömungsraum in Stücke (oberer Kegel vom Kern abgeschnitten).
    void_class: dict[int, object] = {t: gi for gi, grp in enumerate(groups) for t in grp}
    void_class.update({t: "ext" for t in exterior})
    internal_lids: dict[int, int] = {}
    for p in lid_pieces:
        shared = [(t, bnd[t] & bnd[p]) for t in void_class if bnd[t] & bnd[p]]
        classes = {void_class[t] for t, _ in shared}
        if len(classes) == 1 and "ext" not in classes and sum(len(f) for _, f in shared) >= 2:
            internal_lids[p] = next(iter(classes))
    if internal_lids:
        say(f"{len({names[owner[p]] for p in internal_lids})} innere Deckel (Fluid auf beiden Seiten) werden "
            "zu Fluid: " + ", ".join(sorted({names[owner[p]] for p in internal_lids})[:12]))
    lid_faces: dict[int, str] = {}
    for p in lid_pieces:
        if p in internal_lids:
            continue
        for f in bnd[p]:
            lid_faces[f] = names[owner[p]]

    def openings_of(group) -> dict[int, str]:
        faces = set().union(*(bnd[t] for t in group))
        ops = {f: lid_faces[f] for f in faces if f in lid_faces}
        for f in faces & ext_faces:
            ops[f] = ""                  # Kappe in offenem Rohrende
        return ops

    info = [(g, openings_of(g), sum(occ.getMass(3, t) for t in g)) for g in groups]
    # Außenluft: dünne Flächenbauteile (Bleche ohne Dicke) können sie in Stücke teilen, die den Hüllquader
    # nicht berühren. Dann ist sie ein „Innenraum“ ohne Öffnung und mit Abstand der größte Hohlraum;
    # ihre Flächen zählen wie die der äußeren Hohlräume (Kappen in offenen Rohrenden = Anschlüsse).
    by_vol = sorted(info, key=lambda x: -x[2])
    if len(by_vol) > 1 and not by_vol[0][1] and by_vol[0][2] > 5 * by_vol[1][2]:
        outside = by_vol[0][0]
        ext_faces |= set().union(*(bnd[t] for t in outside))
        info = [(g, openings_of(g), v) for g, o, v in info if g is not outside]
        say(f"Außenluft als Hohlraum erkannt ({by_vol[0][2] * 1e6:.0f} cm³) – ihre Grenzflächen zählen als Öffnungen.")
    for g, o, v in sorted(info, key=lambda x: -x[2])[:12]:      # Hohlräume im Protokoll (Fehlersuche an Anschlüssen)
        if v >= 1e-6:
            say(f"Hohlraum {v * 1e6:.1f} cm³: {len({n or f for f, n in o.items()})} Öffnung(en) "
                f"({', '.join(sorted({n or 'Kappe' for n in o.values()})[:10])})")
    # Strömungsraum: mindestens zwei Öffnungen und nicht nur ein Splitter (z. B. Spalt zwischen
    # Deckel und Flansch) – unter 0,1 % des größten Hohlraums wird ausgeschlossen
    v_max = max((x[2] for x in info), default=0.0)
    flow = sorted([x for x in info if len({n or f for f, n in x[1].items()}) >= 2 and x[2] >= 1e-3 * v_max],
                  key=lambda x: -x[2])
    # Strömungsraum, der fast den ganzen freien Raum um das Gerät einnimmt = mit der Außenluft verbunden
    # (Loch nach außen, z. B. wo weggelassene Schrauben saßen, oder ein fehlender Deckel)
    free = sum(v for _, _, v in info) + sum(abs(occ.getMass(3, t)) for t in exterior)
    for g, o, v in flow:
        if free > 0 and v >= 0.8 * free:
            raise StepImportError(
                f"Ein Strömungsraum ({v * 1e6:.0f} cm³) nimmt fast den ganzen freien Raum um das Gerät ein: Er hängt "
                "mit der Außenluft zusammen. Meist gibt es ein Loch nach außen – z. B. wo weggelassene Teile "
                "(Schrauben, Muttern) Löcher abdichteten, oder es fehlt ein Deckel. Bitte „Teile weglassen“ "
                "prüfen bzw. die Öffnung mit einem Deckel schließen.")
    excluded = sum(v for g, o, v in info if all(g is not x[0] for x in flow))
    if not flow:
        raise StepImportError(
            "Kein Strömungsraum mit Ein- und Auslass gefunden. Bitte an jeder Öffnung einen Deckel "
            "(Bauteilname „Deckel…“) in die Baugruppe einfügen. Ist der Körper "
            "selbst das Strömungsvolumen (z. B. das Wasser im Rohr), über Datei → STEP importieren neu "
            "importieren und „Strömungsvolumen“ wählen.")
    say(f"{len(flow)} Strömungsräume, {len(groups) - len(flow)} Hohlräume ohne Strömung ausgeschlossen")
    return flow, groups, internal_lids, lid_faces, lid_tags, owner, excluded, sym_faces, lo, hi, solids


def _volume_space(gmsh, solids, names, symmetry, say, external: str = ""):
    """Der einzige Körper ist der Strömungsraum: ebene Randflächen sind Öffnungen, alles andere ist Wand."""
    occ = gmsh.model.occ
    if len(solids) != 1:
        raise StepImportError(
            f"„Körper ist das Strömungsvolumen“ braucht genau einen Körper, die Datei enthält {len(solids)} "
            f"({', '.join(sorted({names[t] for _, t in solids})[:6])}). Übrige Teile weglassen oder als "
            "Baugruppe mit Deckeln zerlegen.")
    vol = solids[0][1]
    lo, hi = np.array(occ.getBoundingBox(3, vol)).reshape(2, 3)
    pad = 0.05 * float((hi - lo).max())
    sym_faces: set[int] = set()
    if symmetry:
        axis, side = "xyz".index(symmetry[0]), int(symmetry[1])
        a, b = lo - pad, hi + pad
        a[axis], b[axis] = (0.0, b[axis]) if side > 0 else (a[axis], 0.0)
        if not b[axis] - a[axis] > 0:
            raise StepImportError("Die Symmetrieebene liegt außerhalb des Körpers.")
        half = occ.addBox(*a, *(b - a))
        out, _ = occ.intersect([(3, vol)], [(3, half)])
        occ.synchronize()
        parts = [t for d, t in out if d == 3]
        if len(parts) != 1:
            raise StepImportError("Die Symmetrieebene zerlegt das Strömungsvolumen nicht in eine einzige Hälfte.")
        vol = parts[0]
        lo, hi = np.array(occ.getBoundingBox(3, vol)).reshape(2, 3)
    faces = {abs(f) for _, f in gmsh.model.getBoundary([(3, vol)], oriented=False)}
    size = float(np.linalg.norm(hi - lo))
    if symmetry:
        for f in faces:
            box = occ.getBoundingBox(2, f)
            if abs(box[axis]) < 1e-5 * size and abs(box[axis + 3]) < 1e-5 * size:
                sym_faces.add(f)
    if external:
        openings = _box_openings(occ, faces, lo, hi, external)
        say("Externe Strömung: Anströmfläche, Abströmfläche und vier Seiten; die Körper sind Wand")
        return [({vol}, openings, occ.getMass(3, vol))], [{vol}], {}, {}, set(), {}, 0.0, sym_faces, lo, hi
    info = [f for f in _step_faces(gmsh) if f.tag in faces]
    points = {t: v.reshape(-1, 3) for t, v in _tessellate(gmsh, size / 40).items() if len(v) and t in faces}
    gmsh.model.mesh.clear()
    ends = [f for f in end_faces(info, points, 1e-6 + 1e-4 * float((hi - lo).max())) if f.tag not in sym_faces]
    groups = _merge_coplanar(gmsh, ends, size)
    if len(groups) < 2:
        raise StepImportError("Das Strömungsvolumen hat keine zwei ebenen Endflächen, die als Ein- und Auslass "
                              "dienen können.")
    long_axis = int(np.argmax(hi - lo))

    def position(g):
        return sum(f.centroid[long_axis] * f.area for f in g) / sum(f.area for f in g)

    groups.sort(key=position)
    ordered = [groups[0], groups[-1], *groups[1:-1]]        # 1 und 2: die beiden Enden in Längsrichtung
    width = len(str(len(ordered)))
    openings = {f.tag: f"Oeffnung_{i:0{width}d}" for i, g in enumerate(ordered, 1) for f in g}
    say(f"Körper ist das Strömungsvolumen: {len(ordered)} ebene Fläche(n) als mögliche Öffnungen, "
        "alle übrigen Flächen sind Wand")
    volume = occ.getMass(3, vol)
    return [({vol}, openings, volume)], [{vol}], {}, {}, set(), {}, 0.0, sym_faces, lo, hi


def _box_openings(occ, faces: set[int], lo, hi, direction: str) -> dict[int, str]:
    """Die sechs Außenflächen des Berechnungsraums einer externen Strömung, nach Lage benannt."""
    from cfd_studio.geometry.external import INLET, OUTLET, SIDES

    tol = 1e-5 * float(np.linalg.norm(hi - lo))
    planes: dict[tuple[int, int], list[int]] = {}
    for f in faces:
        box = occ.getBoundingBox(2, f)
        for axis in range(3):
            for end, value in enumerate((lo[axis], hi[axis])):
                if abs(box[axis] - value) < tol and abs(box[axis + 3] - value) < tol:
                    planes.setdefault((axis, end), []).append(f)
    if len(planes) != 6:
        raise StepImportError("Der Berechnungsraum der externen Strömung ist unvollständig.")
    axis, first = "xyz".index(direction[0]), 0 if direction[1] == "+" else 1
    names = {(axis, first): INLET, (axis, 1 - first): OUTLET}
    rest = iter(SIDES)
    for key in sorted(planes):
        names.setdefault(key, None)
        if names[key] is None:
            names[key] = next(rest)
    return {f: names[key] for key, group in planes.items() for f in group}


def _merge_coplanar(gmsh, faces, size: float) -> list[list]:
    """Zusammenhängende Teile derselben Ebene (z. B. eine zweigeteilte Stirnfläche) sind eine Öffnung."""
    curves = {f.tag: {abs(c) for _, c in gmsh.model.getBoundary([(2, f.tag)], oriented=False)} for f in faces}

    def joined(a, b) -> bool:
        if not curves[a.tag] & curves[b.tag] or a.normal is None or b.normal is None:
            return False
        n = np.array(a.normal)
        return abs(float(n @ b.normal)) > 0.999 and abs(float(n @ np.subtract(b.centroid, a.centroid))) < 1e-5 * size

    groups: list[list] = []
    for f in faces:
        hit = [g for g in groups if any(joined(f, other) for other in g)]
        merged = [f] + [x for g in hit for x in g]
        groups = [g for g in groups if not any(g is h for h in hit)] + [merged]
    return groups


def analyze_assembly(step: Path, out_dir: Path, ignore: tuple[str, ...] = (), mesh_size: float | None = None,
                     progress: Callable[[str], None] | None = None,
                     symmetry: tuple[str, int] | None = None, porous: tuple[str, ...] = (),
                     threads: int | None = None, lids: tuple[str, ...] = (), discs: tuple[dict, ...] = (),
                     flow_volume: bool | None = None) -> ChtGeometry:
    """Baugruppe zerlegen, Bereiche bestimmen, beschriftete Oberfläche schreiben.

    ``ignore``: Teile, deren Name einen dieser Texte enthält, werden weggelassen
    (ihr Raum wird Fluid), z. B. Lochbleche, die nicht aufgelöst werden sollen.
    ``mesh_size``: Kantenlänge der Oberflächentriangulierung (m); ohne Angabe 1/150
    der größten Abmessung.
    ``symmetry``: Halbmodell wie in SolidWorks, z. B. ``("x", -1)`` = Ebene x = 0,
    gerechnet wird die Seite x < 0. Die Schnittflächen werden Symmetrieflächen
    (Patch ``…__symmetrie``); Volumenströme gelten dann für das halbe Modell.
    ``lids``: zusätzliche Deckel (Namensteile), die nicht „Deckel“ heißen, z. B. eine Scheibe im Flansch.
    ``discs``: fehlende Deckelscheiben ergänzen, je {name, center (x, y, z), axis (x, y, z), diameter, thickness}
    in m; die Scheibe liegt ab ``center`` entlang ``axis`` und wird wie ein Deckel behandelt. Mit ``outline``
    (Randpunkte) folgt der Deckel einer nicht runden Öffnung.
    ``porous``: Teile (Namensteile), die als poröses Medium gerechnet werden, z. B. Lochbleche:
    wie weggelassene Teile wird ihr Raum Fluid, ihr Bauraum (Hüllquader) wird gespeichert und
    später als Porositätszone mit Druckverlust belegt.
    ``flow_volume``: Der einzige Körper ist selbst das Strömungsvolumen (ebene Randflächen sind mögliche
    Öffnungen, alles andere Wand, keine Festkörper). ``None``: wie beim Import gewählt (:func:`set_flow_volume`).
    """
    say = progress or (lambda s: None)
    step, out_dir = Path(step), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if flow_volume is None:
        flow_volume = flow_volume_mode(out_dir, step)
    n_faces_est, n_solids_est, mb = step_counts(step)
    # Anteile der Stufen proportional zur geschätzten Dauer → gleichmäßiger Balken, Restzeit
    plan = stage_plan(n_faces_est, n_solids_est, mb)
    say(stage_message(*plan["read"], "STEP-Datei lesen"))
    with _gmsh_session(step) as gmsh:
        occ = gmsh.model.occ
        solids = gmsh.model.getEntities(3)
        if not solids:
            raise StepImportError("Die STEP-Datei enthält keine Volumenkörper.")
        names = {t: gmsh.model.getEntityName(3, t).split("/")[-1] or f"Teil {t}" for _, t in solids}
        colors = {t: cad_color(gmsh, t) for _, t in solids}      # vor dem Zerlegen (danach verloren)
        porous_parts = [{"name": names[t], "bounds": tuple(float(v) for v in gmsh.model.getBoundingBox(3, t))}
                        for _, t in solids if name_matches(names[t], porous)]
        ignored = [names[t] for _, t in solids if name_matches(names[t], (*ignore, *porous))]
        if ignored:
            occ.remove([(3, t) for _, t in solids if names[t] in ignored], recursive=True)
            occ.synchronize()
            solids = gmsh.model.getEntities(3)
        if flow_volume:
            flow, groups, internal_lids, lid_faces, lid_tags, owner, excluded, sym_faces, lo, hi = \
                _volume_space(gmsh, solids, names, symmetry, say, external_direction(out_dir, step))
            solids = []                        # keine Festkörper
        else:
            flow, groups, internal_lids, lid_faces, lid_tags, owner, excluded, sym_faces, lo, hi, solids = \
                _assembly_spaces(gmsh, solids, names, colors, ignored, lids, discs, symmetry, threads, plan, say)
        sym_axis, sym_side = ("xyz".index(symmetry[0]), int(symmetry[1])) if symmetry else (None, 0)
        occ.synchronize()

        # Bereichszuordnung jedes Volumenteils
        label: dict[int, str] = {}
        fluids: list[FluidSpace] = []
        cap_no = 0
        for i, (g, ops, vol) in enumerate(flow, 1):
            key = f"fluid{i}"
            for t in g:
                label[t] = key
            for p, gi in internal_lids.items():          # innere Deckel gehören zum Fluid
                if groups[gi] is g:
                    label[p] = key
            gb = np.array([occ.getBoundingBox(3, t) for t in g])
            fs = FluidSpace(key, vol, tuple(float(x) for x in (*gb[:, :3].min(0), *gb[:, 3:].max(0))), ())
            by_name: dict[str, list[int]] = {}
            for f, n in ops.items():
                if not n:
                    cap_no += 1
                    n = f"Oeffnung_{cap_no}"
                by_name.setdefault(n, []).append(f)
            for n, fl in sorted(by_name.items()):
                area = sum(occ.getMass(2, f) for f in fl)
                c = np.sum([np.array(occ.getCenterOfMass(2, f)) * occ.getMass(2, f) for f in fl], axis=0) / area
                fs.openings.append(Opening(n, f"{key}__{safe_name(n)}", area, tuple(float(x) for x in c)))
                for f in fl:
                    lid_faces[f] = n           # auch Kappen über ihren Namen ansprechen
            fluids.append(fs)
        body_key = {t: f"body{k}" for k, (_, t) in enumerate(solids, 1) if t not in lid_tags}
        for p, t in owner.items():
            if t in body_key:
                label[p] = body_key[t]

        # Flächen benennen
        say(stage_message(*plan["tessellate"], "Oberflächen triangulieren"))
        say("Oberflächen werden trianguliert …")
        face_name: dict[int, str] = {}
        for _, f in gmsh.model.getEntities(2):
            up, _ = gmsh.model.getAdjacencies(2, f)
            sides = [label.get(int(v)) for v in up]
            kept = sorted({s for s in sides if s})
            if not kept:
                continue
            if f in sym_faces and len(kept) == 1:
                face_name[f] = f"{kept[0]}__{SYMMETRY_PATCH}"
            elif len(kept) == 2:
                face_name[f] = f"{kept[0]}__{kept[1]}"
            elif len(sides) == 2 and sides[0] == sides[1]:
                continue                       # Fläche im Inneren eines Bereichs (z. B. Kappe zwischen Teilen)
            elif kept[0].startswith("fluid") and f in lid_faces:
                face_name[f] = f"{kept[0]}__{safe_name(lid_faces[f])}"
            else:
                face_name[f] = f"{kept[0]}__aussen"
        size = mesh_size or float((hi - lo).max()) / 150
        face_tris, todo = _occ_triangulation(gmsh, list(face_name), size, out_dir)
        say("Triangulierung mit " + ("gmsh (langsamer)" if len(todo) == len(face_name) else "OpenCASCADE")
            + (f", {len(todo)} Flächen davon mit gmsh" if 0 < len(todo) < len(face_name) else ""))
        if 0 < len(todo) < len(face_name):
            # wenige Restflächen: kleine lässt man weg, die Oberfläche schließt solche Löcher selbst
            # (_close_holes); ihre gmsh-Triangulierung hing bei großen Baugruppen stundenlang
            small = [f for f in todo if abs(occ.getMass(2, f)) < SKIP_FACE_AREA]
            if small:
                for f in small:
                    face_tris[f] = np.zeros((0, 3, 3))
                todo = [f for f in todo if f not in set(small)]
                say(f"{len(small)} kleine Fläche(n) (< {SKIP_FACE_AREA * 1e4:.0f} cm²) ohne Triangulierung – "
                    "Lücken in der Oberfläche werden geschlossen.")
        if todo:                         # ohne OCP bzw. für nicht zugeordnete Flächen: gmsh (langsamer)
            gmsh.option.setNumber("Mesh.MeshSizeMax", size)
            gmsh.option.setNumber("Mesh.MeshSizeMin", size / 50)
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 16)
            gmsh.option.setNumber("Mesh.Algorithm", 6)
            if len(todo) < len(face_name):    # nur die übrigen Flächen vernetzen (sichtbar schalten)
                gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
                gmsh.model.setVisibility(gmsh.model.getEntities(), 0)
                gmsh.model.setVisibility([(2, f) for f in todo], 1, recursive=True)
            try:
                gmsh.model.mesh.generate(2)
            except Exception as exc:  # noqa: BLE001 – einzelne Problemflächen dürfen den Import nicht stoppen
                if len(todo) == len(face_name):
                    raise
                say(f"Warnung: {len(todo)} Fläche(n) ließen sich nicht triangulieren und fehlen in der "
                    f"Oberfläche ({str(exc)[:80]}).")
            node_tags, coords, _ = gmsh.model.mesh.getNodes()
            if not len(node_tags):
                node_tags, coords = np.zeros(1), np.zeros(3)
            lookup = np.zeros(int(node_tags.max()) + 1, dtype=np.int64)
            lookup[node_tags.astype(np.int64)] = np.arange(len(node_tags))
            xyz = coords.reshape(-1, 3)
            for f in todo:
                etypes, _, enodes = gmsh.model.mesh.getElements(2, f)
                parts = [xyz[lookup[np.asarray(en, dtype=np.int64)]].reshape(-1, 3, 3)
                         for et, en in zip(etypes, enodes) if et == 2]
                face_tris[f] = np.concatenate(parts) if parts else np.zeros((0, 3, 3))
        tris: dict[str, list[np.ndarray]] = {}
        patches: dict[str, float] = {}
        for f, n in face_name.items():
            if len(face_tris.get(f, ())):
                tris.setdefault(n, []).append(face_tris[f])
            patches[n] = patches.get(n, 0.0) + occ.getMass(2, f)
        merged = {n: np.concatenate(v) for n, v in tris.items()}
        filled = _close_holes(merged, float((hi - lo).max()))
        if filled:
            say("Kleine Löcher in der Oberfläche geschlossen: " + ", ".join(f"{k} ({a * 1e4:.2f} cm²)"
                                                                          for k, a in filled.items()))
        _write_stl(out_dir / SURFACE_FILE, merged)
        cad_faces = _cad_faces(occ, face_name, face_tris, out_dir)

        # Punkte im Inneren (für locationsInMesh): möglichst weit von der Oberfläche
        say(stage_message(*plan["points"], "Bereiche bestimmen"))
        say("Punkte in den Bereichen werden gesucht …")
        fast = _SurfacePoints(merged)

        def find_point(key, tags, n):
            pt = fast.point(key)
            if pt is not None:
                return pt
            pt = _interior_point(gmsh, tags, None, n=n)       # langsam, aber sicher innen
            return fast.best(key, [pt[:3]]) if pt is not None and fast.surface(key) is not None else pt

        for fs in fluids:
            pt = find_point(fs.key, [t for t, k in label.items() if k == fs.key], 4000)
            if pt is None:
                raise StepImportError(f"Kein Punkt im Strömungsraum {fs.key} gefunden.")
            fs.point = pt[:3]
            fs.solids = sorted({k for n in patches if fs.key in n.split("__")
                                for k in n.split("__") if k.startswith("body")})
        bodies = []
        for t, key in body_key.items():
            parts = [p for p, k in label.items() if k == key]
            vol = sum(occ.getMass(3, p) for p in parts)
            b = np.array([occ.getBoundingBox(3, p) for p in parts]) if parts else np.zeros((1, 6))
            pt = find_point(key, parts, 1500) if parts else None
            bodies.append(Body(key, names[t], vol, tuple(float(x) for x in (*b[:, :3].min(0), *b[:, 3:].max(0))),
                               pt[:3] if pt else None, pt[3] if pt and len(pt) > 3 else 0.0,
                               colors.get(t)))
    if sym_axis is not None:          # Abmessungen des gerechneten Halbmodells
        if sym_side < 0:
            hi[sym_axis] = min(hi[sym_axis], 0.0)
        else:
            lo[sym_axis] = max(lo[sym_axis], 0.0)
    geo = ChtGeometry(str(step), fluids, bodies, sorted(names[t] for t in lid_tags),
                      [n for n in ignored if n not in {p["name"] for p in porous_parts}], excluded,
                      patches, tuple(float(x) for x in (*lo, *hi)), symmetry=tuple(symmetry) if symmetry else None,
                      porous=porous_parts, cad_faces=cad_faces, flow_volume=bool(flow_volume))
    geo.save(out_dir)
    return geo


SKIP_FACE_AREA = 1e-3        # m²: Restflächen darunter werden nicht mit gmsh triangult (siehe analyze_assembly)
DEGENERATE_AREA = 1e-10      # m²: kleiner als ein Hundertstel mm² – nichts, was man vernetzen könnte


def _occ_triangulation(gmsh, faces: list[int], size: float, work: Path) -> tuple[dict[int, np.ndarray], list[int]]:
    """Flächen mit dem OpenCASCADE-Vernetzer triangulieren (BRepMesh, sehr schnell auch bei
    tausenden Flächen). Das zerlegte Modell wird als BREP übergeben; die Flächen werden über
    Schwerpunkt und Fläche den gmsh-Flächen zugeordnet. Liefert (Dreiecke je Fläche, Flächen, die gmsh
    triangulieren muss): alle Flächen, wenn OCP fehlt oder zu viele nicht zugeordnet werden konnten."""
    if os.environ.get("CFDSTUDIO_NO_OCC"):
        return {}, list(faces)
    try:
        from OCP.BRep import BRep_Builder, BRep_Tool
        from OCP.BRepGProp import BRepGProp
        from OCP.BRepMesh import BRepMesh_IncrementalMesh
        from OCP.BRepTools import BRepTools
        from OCP.GProp import GProp_GProps
        from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
        from OCP.TopLoc import TopLoc_Location
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopoDS import TopoDS, TopoDS_Shape
    except ImportError:
        return {}, list(faces)
    from scipy.spatial import cKDTree

    occ = gmsh.model.occ
    # eigener Name je Aufruf: Vorschau und Zerlegung laufen auch gleichzeitig im selben Ordner
    brep = Path(work) / f"zerlegt_{os.getpid()}_{uuid.uuid4().hex[:8]}.brep"
    shape = TopoDS_Shape()
    try:
        gmsh.write(str(brep))
        BRepTools.Read_s(shape, str(brep), BRep_Builder())
    finally:
        with contextlib.suppress(OSError):        # z. B. vom Virenscanner noch geöffnet
            brep.unlink(missing_ok=True)
    # gmsh schreibt BREP in Metern (OCCTargetUnit M) – Toleranzen entsprechend
    BRepMesh_IncrementalMesh(shape, max(size / 40, 1e-5), False, 0.12, True)   # feiner: dünne Wände
    occ_c, occ_a, occ_t = [], [], []
    seen = set()
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        f = TopoDS.Face(explorer.Current())
        explorer.Next()
        h = f.HashCode(2**31 - 1) if hasattr(f, "HashCode") else hash(f)
        if h in seen:                  # gemeinsame Flächen zweier Körper nur einmal
            continue
        seen.add(h)
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(f, props)
        c = props.CentreOfMass()
        occ_c.append((c.X(), c.Y(), c.Z()))
        occ_a.append(props.Mass())
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(f, loc)
        if tri is None:
            occ_t.append(np.zeros((0, 3, 3)))
            continue
        tr = loc.Transformation()
        nodes = np.array([(lambda p: (p.X(), p.Y(), p.Z()))(tri.Node(k).Transformed(tr))
                          for k in range(1, tri.NbNodes() + 1)])
        idx = np.array([tri.Triangle(k).Get() for k in range(1, tri.NbTriangles() + 1)]) - 1
        if f.Orientation() == TopAbs_REVERSED:
            idx = idx[:, ::-1]
        occ_t.append(nodes[idx])
    if not occ_c:
        return {}, list(faces)
    tree = cKDTree(np.array(occ_c))
    out = {}
    bad = []
    for f in faces:
        c = occ.getCenterOfMass(2, f)
        a = abs(occ.getMass(2, f))       # sehr kleine Flächen haben in gmsh manchmal ein negatives Vorzeichen
        if a < DEGENERATE_AREA:          # entartete Fläche (Splitter aus der Booleschen Zerlegung): ohne Dreiecke
            out[f] = np.zeros((0, 3, 3))
            continue
        dd, ii = tree.query(c, k=min(8, len(occ_c)))
        dd, ii = np.atleast_1d(dd), np.atleast_1d(ii)
        # gleiche Fläche: Schwerpunkt nahe (relativ zur Flächengröße), Inhalt gleich (1 %)
        cand = [(abs(occ_a[j] - a) / max(a, 1e-30), d, j) for d, j in zip(dd, ii)
                if d <= 0.02 * math.sqrt(max(a, 1e-30)) + 1e-9]
        if not cand or min(cand)[0] > 0.01:
            bad.append((f, a, float(dd[0])))
            continue
        out[f] = occ_t[min(cand)[2]]
    if len(bad) > max(10, len(faces) // 100):
        return {}, list(faces)             # Zuordnung unsicher: lieber alles mit gmsh
    return out, [b[0] for b in bad]        # wenige Ausreißer: nur diese Flächen mit gmsh triangulieren


def _split_long_triangles(patches: dict[str, np.ndarray], max_edge: float) -> dict[str, np.ndarray]:
    """Lange, schmale Dreiecke (OpenCASCADE vernetzt z. B. einen 1-m-Zylinder mit wenigen
    Streifen) konform unterteilen, bis keine Kante länger als ``max_edge`` ist. Sonst
    erkennt snappyHexMesh dünne Wände zwischen zwei Bereichen nicht zuverlässig."""
    import pyvista as pv

    names = list(patches)
    tri = np.concatenate([patches[n] for n in names])
    ids = np.concatenate([np.full(len(patches[n]), i) for i, n in enumerate(names)])
    pts = tri.reshape(-1, 3)
    cells = np.hstack([np.full((len(tri), 1), 3), np.arange(len(pts)).reshape(-1, 3)])
    m = pv.PolyData(pts, cells)
    m.cell_data["patch"] = ids
    scale = float((pts.max(axis=0) - pts.min(axis=0)).max())
    m = m.clean(tolerance=1e-9 * scale)
    try:
        sub = m.subdivide_adaptive(max_edge_len=max_edge, max_n_passes=12)
    except Exception:  # noqa: BLE001 – ohne Unterteilung weiter
        return patches
    if "patch" not in sub.cell_data or sub.n_cells < m.n_cells:
        return patches
    faces = sub.faces.reshape(-1, 4)[:, 1:]
    out_tri = np.asarray(sub.points)[faces]
    pid = np.asarray(sub.cell_data["patch"])
    return {n: out_tri[pid == i] for i, n in enumerate(names) if np.any(pid == i)}


def _close_holes(patches: dict[str, np.ndarray], size: float) -> dict[str, float]:
    """Jeden Bereich (Fluid/Körper) auf offene Kanten prüfen und kleine Löcher schließen.

    Offene Ränder entstehen, wo Bauteile sich nur teilweise überlappen (z. B. Deckel im
    Flansch). snappyHexMesh würde durch ein solches Loch aus dem Bereich „herauslaufen“.
    Die Füllflächen werden dem Patch ``<bereich>__aussen`` (adiabate Wand) zugeschlagen.
    Liefert Bereich → gefüllte Fläche (m²)."""
    import pyvista as pv

    regions = sorted({k for n in patches for k in n.split("__") if k.startswith(("fluid", "body"))})
    added: dict[str, float] = {}
    for key in regions:
        tri = np.concatenate([t for n, t in patches.items() if key in n.split("__")])
        pts = tri.reshape(-1, 3)
        cells = np.hstack([np.full((len(tri), 1), 3), np.arange(len(pts)).reshape(-1, 3)])
        m = pv.PolyData(pts, cells).clean(tolerance=1e-9 * size)
        edges = m.extract_feature_edges(boundary_edges=True, feature_edges=False, manifold_edges=False,
                                        non_manifold_edges=False)
        if edges.n_cells == 0:
            continue
        f = m.fill_holes(0.2 * size)
        n_new = f.n_cells - m.n_cells
        if n_new <= 0:
            continue
        new = f.extract_cells(np.arange(m.n_cells, f.n_cells)).extract_surface().triangulate()
        faces = new.faces.reshape(-1, 4)[:, 1:]
        t_new = np.asarray(new.points)[faces]
        name = f"{key}__aussen"
        patches[name] = np.concatenate([patches[name], t_new]) if name in patches else t_new
        added[key] = float(new.area)
    return added


def _write_stl(path: Path, regions: dict[str, np.ndarray]) -> None:
    """ASCII-STL mit einem „solid“ je Bereich (Name = Patchname)."""
    with open(path, "w", encoding="ascii", newline="\n") as fh:
        for name, tri in regions.items():
            fh.write(f"solid {name}\n")
            n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
            n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-30)
            for k in range(len(tri)):
                fh.write(f" facet normal {n[k, 0]:.6e} {n[k, 1]:.6e} {n[k, 2]:.6e}\n  outer loop\n")
                for v in tri[k]:
                    fh.write(f"   vertex {v[0]:.9e} {v[1]:.9e} {v[2]:.9e}\n")
                fh.write("  endloop\n endfacet\n")
            fh.write(f"endsolid {name}\n")


def read_surface(path: Path) -> dict[str, np.ndarray]:
    """Beschriftete STL (``regions.stl``) lesen: Patchname → Dreiecke (n, 3, 3)."""
    out: dict[str, list] = {}
    name, verts = None, []
    with open(path, encoding="ascii", errors="replace") as fh:
        for line in fh:
            t = line.split()
            if not t:
                continue
            if t[0] == "solid":
                name, verts = (t[1] if len(t) > 1 else "x"), []
            elif t[0] == "vertex":
                verts.append((float(t[1]), float(t[2]), float(t[3])))
            elif t[0] == "endsolid" and name is not None:
                out[name] = np.array(verts, dtype=float).reshape(-1, 3, 3)
                name = None
    return out


# ------------------------------------------------------------ eigener Prozess

def _analyze_worker(queue, step, out_dir, ignore, mesh_size, symmetry, porous=(), threads=None, lids=(),
                    discs=()) -> None:
    try:
        analyze_assembly(Path(step), Path(out_dir), ignore=tuple(ignore), mesh_size=mesh_size,
                         progress=lambda s: queue.put(("line", s)), symmetry=symmetry, porous=tuple(porous),
                         threads=threads, lids=tuple(lids), discs=tuple(discs))
        queue.put(("done", None))
    except BaseException as exc:  # noqa: BLE001 – an den Aufrufer weitergeben
        queue.put(("error", f"{type(exc).__name__}: {exc}"))


def analyze_assembly_process(step: Path, out_dir: Path, ignore: tuple[str, ...] = (),
                             mesh_size: float | None = None, progress=None, symmetry=None,
                             cancelled=None, porous: tuple[str, ...] = (), lids: tuple[str, ...] = (),
                             discs: tuple[dict, ...] = ()) -> ChtGeometry:
    """Wie :func:`analyze_assembly`, aber in einem eigenen Prozess: abbrechbar
    (``cancelled()`` → True beendet ihn sofort) und ohne die Oberfläche zu blockieren."""
    first = int(os.environ.get(THREADS_ENV) or 0) or None
    for threads in ((first, 1) if first != 1 else (1,)):
        try:
            return _analyze_once(step, out_dir, ignore, mesh_size, progress, symmetry, cancelled, porous, threads, lids,
                                 discs)
        except _OutOfMemory as exc:
            if threads == 1:
                raise RuntimeError(f"{exc} – auch mit einem Kern reicht der Arbeitsspeicher nicht. Abhilfe: "
                                   "Teile weglassen (z. B. Schrauben unter „Teile weglassen“), mehr Arbeitsspeicher "
                                   "für WSL (.wslconfig) oder ein größeres Modell vereinfachen.") from None
            (progress or (lambda s: None))("Zu wenig Arbeitsspeicher für die parallele Zerlegung – sie wird mit "
                                           "einem Kern wiederholt (langsamer, braucht weniger Speicher) …")


def _default_threads() -> int:
    return int(os.environ.get(THREADS_ENV) or 0) or os.cpu_count() or 1


# Beendet vom System wegen Speichermangel (Linux/WSL: SIGKILL durch den OOM-Killer) bzw. Absturz im
# Speicherzugriff (Windows: Access Violation, Heap-Beschädigung) – in beiden Fällen hilft ein Kern weniger
_OOM_EXIT_CODES = (-9, 137, 3221225477, 3221226505)
_OOM_MESSAGES = ("MemoryError", "bad_alloc", "Out of memory", "out of memory")


class _OutOfMemory(RuntimeError):
    """Zerlegungsprozess vom System beendet bzw. Speicherfehler."""


def _analyze_once(step, out_dir, ignore, mesh_size, progress, symmetry, cancelled, porous,
                  threads=None, lids=(), discs=()) -> ChtGeometry:
    import multiprocessing as mp
    import queue as _queue

    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    proc = ctx.Process(target=_analyze_worker, args=(q, str(step), str(out_dir), list(ignore), mesh_size, symmetry,
                                                     list(porous), threads, list(lids), list(discs)),
                       daemon=True)
    proc.start()
    say = progress or (lambda s: None)
    try:
        while True:
            if cancelled is not None and cancelled():
                proc.terminate()
                proc.join(5)
                raise InterruptedError("Zerlegung abgebrochen")
            try:
                kind, value = q.get(timeout=0.3)
            except _queue.Empty:
                if not proc.is_alive():
                    code = proc.exitcode
                    if code in _OOM_EXIT_CODES:
                        raise _OutOfMemory(f"Zerlegung wegen Speichermangel beendet (Code {code})") from None
                    raise RuntimeError(f"Zerlegung unerwartet beendet (Code {code})") from None
                continue
            if kind == "line":
                say(value)
            elif kind == "error":
                if any(m in str(value) for m in _OOM_MESSAGES):
                    raise _OutOfMemory(value)
                raise RuntimeError(value)
            else:
                break
    finally:
        if proc.is_alive():
            proc.join(5)
    return ChtGeometry.load(Path(out_dir))
