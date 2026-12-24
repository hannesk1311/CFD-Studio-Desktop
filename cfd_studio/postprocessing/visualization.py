"""3D-Ergebnisdarstellung mit PyVista – unabhängig von Qt.

Die Funktionen bauen eine Szene in jedem PyVista-Plotter auf: im
Hauptfenster (``pyvistaqt.QtInteractor``) ebenso wie offscreen für Berichte
und Tests.

Rohre sind schlank (L/D oft 20–100). Damit Strömungsbilder erkennbar sind,
lässt sich die Achsrichtung gestaucht darstellen (``axial_scale``). Alle
Berechnungen (Schnitte, Stromlinien) erfolgen am unverzerrten Netz; erst das
Ergebnis wird für die Anzeige skaliert.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import numpy as np
import pyvista as pv

from cfd_studio.geometry.test_models import BendGeometry
from cfd_studio.postprocessing.views import look_along
from cfd_studio.solver.case_generator import SETUP_FILE
from cfd_studio.solver.foam_io import latest_time_dir, time_directories

# Hochachse der Standardansichten wie in SolidWorks (Y). Die Oberfläche stellt sie bei anderer Wahl um.
pv.global_theme.camera.viewup = (0.0, 1.0, 0.0)


class View(str, Enum):
    LONGITUDINAL = "longitudinal"
    CROSS_SECTION = "cross_section"
    CROSS_SECTIONS = "cross_sections"
    WALL = "wall"
    STREAMLINES = "streamlines"
    VECTORS = "vectors"
    ISOSURFACE = "isosurface"


VIEW_LABELS = {
    View.LONGITUDINAL: "Längsschnitt",
    View.CROSS_SECTION: "Querschnitt (verschiebbar)",
    View.CROSS_SECTIONS: "Querschnitte entlang des Rohrs",
    View.WALL: "Wandoberfläche",
    View.STREAMLINES: "Stromlinien",
    View.VECTORS: "Vektoren im Längsschnitt",
    View.ISOSURFACE: "Isofläche (Wert mit Regler)",
}


from cfd_studio.postprocessing.colormaps import register as register_colormap  # noqa: E402


@dataclass(frozen=True)
class FieldInfo:
    key: str
    label: str
    unit: str
    cmap: str
    wall_only: bool = False     # nur auf der Wand definiert (z. B. Wärmestromdichte)


register_colormap()             # Regenbogen „solidworks“ bleibt an der Farbskala wählbar
FLOW, HEAT = "turbo", "inferno"     # Standard: Strömungsgrößen, Temperatur
FIELDS = {
    "U_mag": FieldInfo("U_mag", "Geschwindigkeit |U|", "m/s", FLOW),
    "U_z": FieldInfo("U_z", "Axialgeschwindigkeit", "m/s", FLOW),
    "vx": FieldInfo("vx", "Geschwindigkeit X", "m/s", FLOW),
    "vy": FieldInfo("vy", "Geschwindigkeit Y", "m/s", FLOW),
    "vz": FieldInfo("vz", "Geschwindigkeit Z", "m/s", FLOW),
    "vorticity": FieldInfo("vorticity", "Wirbelstärke", "1/s", FLOW),
    "p_pa": FieldInfo("p_pa", "Relativdruck", "Pa", FLOW),
    "p_abs": FieldInfo("p_abs", "Absolutdruck", "Pa", FLOW),
    "p_total": FieldInfo("p_total", "Totaldruck", "Pa", FLOW),
    "k": FieldInfo("k", "Turbulente kinetische Energie", "m²/s²", FLOW),
    "nut": FieldInfo("nut", "Turbulente Viskosität", "m²/s", FLOW),
    "T": FieldInfo("T", "Temperatur", "°C", HEAT),
    "wallHeatFlux": FieldInfo("wallHeatFlux", "Wandwärmestromdichte", "W/m²", HEAT, wall_only=True),
}


@dataclass
class Centerline:
    """Rohrachse für Schnitte, Saatpunkte und Kamera.

    Gerades Rohr: z-Achse von 0 bis L. Rohrbogen: Achse der
    :class:`BendGeometry` (Bogen in der x-y-Ebene).
    """

    length: float
    radius: float
    bend: BendGeometry | None = None

    @property
    def straight(self) -> bool:
        return self.bend is None

    def frame(self, frac: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Punkt, Tangente und eine Normale der Achse bei relativer Lage ``frac``."""
        frac = float(np.clip(frac, 0.0, 1.0))
        if self.bend is None:
            return np.array([0.0, 0.0, frac * self.length]), np.array([0.0, 0.0, 1.0]), np.array([1.0, 0.0, 0.0])
        pts, tan = self.bend.centerline(np.array([frac * self.bend.centerline_length]))
        t = tan[0] / np.linalg.norm(tan[0])
        return pts[0], t, np.cross([0.0, 0.0, 1.0], t)


@dataclass
class ResultData:
    internal: pv.UnstructuredGrid
    wall: pv.PolyData | None
    centerline: Centerline | None      # None = beliebige Geometrie (STEP)
    time: float
    inlet: pv.PolyData | None = None
    _path: tuple | None = None          # Strömungsweg (Punkte, Tangenten, Bogenlänge), lazy
    solid: bool = False                 # Festkörperbereich (nur Temperatur)
    rho: float | None = None            # Bezugsdichte (Totaldruck)
    p_ref: float | None = None          # Pa absolut, auf den sich p_pa bezieht; None = unbekannt
    region: str = ""                    # Name des Bereichs bei mehreren Fluiden und Festkörpern

    @property
    def generic(self) -> bool:
        return self.centerline is None

    @property
    def length(self) -> float:
        if self.centerline is None:
            b = np.array(self.internal.bounds).reshape(3, 2)
            return float(np.linalg.norm(b[:, 1] - b[:, 0]))
        return self.centerline.length

    @property
    def radius(self) -> float:
        if self.centerline is None:
            if self.inlet is not None and self.inlet.n_cells:
                return float(np.sqrt(self.inlet.area / np.pi))
            b = np.array(self.internal.bounds).reshape(3, 2)
            return float(np.min(b[:, 1] - b[:, 0]) / 2)
        return self.centerline.radius

    def axes(self) -> tuple[int, int, np.ndarray, np.ndarray]:
        """Kürzeste und längste Ausdehnungsrichtung sowie Begrenzung."""
        b = np.array(self.internal.bounds).reshape(3, 2)
        ext = b[:, 1] - b[:, 0]
        return int(np.argmin(ext)), int(np.argmax(ext)), b[:, 0], b[:, 1]

    @property
    def fields(self) -> list[str]:
        """Vorhandene und daraus ableitbare Größen (abgeleitete werden erst bei Bedarf gerechnet)."""
        return [k for k in FIELDS if k in self.internal.point_data or self._derivable(k)]

    def _derivable(self, key: str) -> bool:
        have = self.internal.point_data
        if key in ("vx", "vy", "vorticity"):
            return "U" in have
        if key == "vz":                                   # am geraden Rohr ist das die Axialgeschwindigkeit
            return "U" in have and "U_z" not in have
        if key == "p_total":
            return "p_pa" in have and "U" in have and self.rho is not None
        if key == "p_abs":
            return "p_pa" in have and self.p_ref is not None
        return False

    def ensure(self, key: str) -> bool:
        """Größe ``key`` bereitstellen, in Netz und Wand, an Punkten und Zellen. False: nicht möglich."""
        if key in self.internal.point_data:
            if key == "U_mag":
                self._wall_speed()
            return True
        if not self._derivable(key):
            return False
        if key == "vorticity":                            # teuer (Sekunden bei großen Netzen)
            out = self.internal.compute_derivative(scalars="U", gradient=False, vorticity=True,
                                                   preference="point")
            self.internal.point_data[key] = np.linalg.norm(np.asarray(out.point_data["vorticity"]), axis=1)
            if "U" in self.internal.cell_data:
                cells = self.internal.point_data_to_cell_data()
                self.internal.cell_data[key] = np.asarray(cells.cell_data[key])
            return True
        for mesh in (self.internal, self.wall):
            if mesh is None:
                continue
            for data in (mesh.point_data, mesh.cell_data):
                value = self._derive(key, data)
                if value is not None:
                    data[key] = value
        self._boundary_faces = None                       # zwischengespeicherte Randflächen kennen die Größe nicht
        return key in self.internal.point_data

    def on_wall(self, key: str) -> bool:
        """Liegt ``key`` auf der Wand vor oder lässt sie sich dort bilden? (Die Wirbelstärke gibt es nur innen.)"""
        if self.wall is None:
            return False
        if key not in self.wall.point_data and key != "vorticity":
            self.ensure(key)
        return key in self.wall.point_data

    def _wall_speed(self) -> None:
        """|U| auf der Wand: null bei Haftbedingung, sonst bei reibungsfreien und bewegten Wänden."""
        if self.wall is None:
            return
        for data in (self.wall.point_data, self.wall.cell_data):
            if "U" in data and "U_mag" not in data:
                data["U_mag"] = np.linalg.norm(np.asarray(data["U"], dtype=float), axis=1)

    def _derive(self, key: str, data) -> np.ndarray | None:
        if key in ("vx", "vy", "vz"):
            return np.asarray(data["U"])[:, "xyz".index(key[1])] if "U" in data else None
        if "p_pa" not in data:
            return None
        p = np.asarray(data["p_pa"], dtype=float)
        if key == "p_abs":
            return p + self.p_ref
        u = np.asarray(data["U"], dtype=float) if "U" in data else None       # Wand ohne U: Haftbedingung
        return p if u is None else p + 0.5 * self.rho * np.sum(u * u, axis=1)

    def default_axial_scale(self) -> float:
        """Gerades Rohr: so stauchen, dass es etwa 8 Durchmesser lang erscheint.
        Bögen werden unverzerrt dargestellt."""
        if self.centerline is None or not self.centerline.straight:
            return 1.0
        return float(min(1.0, 16.0 * self.radius / self.length))

    def display(self, mesh: pv.DataSet, axial_scale: float) -> pv.DataSet:
        """In Anzeigekoordinaten überführen.

        Gerades Rohr: Achse waagerecht (Strömung von links nach rechts) und
        gestaucht, Drehung (x, y, z) → (z·s, y, −x). Bogen: unverändert, die
        Bogenebene x-y wird von vorne betrachtet.
        """
        if self.centerline is None or not self.centerline.straight:
            return mesh
        out = mesh.copy()
        pts = np.asarray(out.points)
        out.points = np.column_stack([pts[:, 2] * axial_scale, pts[:, 1], -pts[:, 0]])
        return out


def _read_centerline(case_dir: Path, bounds) -> Centerline | None:
    meta_file = case_dir / SETUP_FILE
    if meta_file.exists():
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        # STEP-Fall und Fluidbereich einer Baugruppe: freie Geometrie. Eine aus den Abmessungen geratene
        # Rohrachse lag z. B. im Ringspalt eines Rohr-in-Rohr im Innenrohr → keine einzige Strömungsbahn
        if meta.get("case_type") in ("StepGeometry", "cht_fluid"):
            return None
        geom = meta.get("geometry")
        if meta.get("case_type") == "BendGeometry" and geom:
            bend = BendGeometry(**geom)
            return Centerline(bend.centerline_length, bend.radius, bend)
    if (case_dir / "wandpatches.txt").exists():       # Bereich eines OpenFOAM-CHT-Laufs: ebenfalls kein Rohr
        return None
    b = bounds
    return Centerline(b[5] - b[4], 0.5 * max(b[1] - b[0], b[3] - b[2]))


def reference_pressure(case_dir: Path) -> float | None:
    """Absolutdruck (Pa), auf den sich die Drücke eines Bereichs einer Baugruppe beziehen (Austrittsdruck des
    Fluids laut Zusammenfassung des Laufs); None, wenn unbekannt."""
    from cfd_studio.core.cht_workflow import RESULT_FILE          # spät: der Rechenkern braucht dieses Modul

    case_dir = Path(case_dir)
    try:
        summary = json.loads((case_dir.parent / RESULT_FILE).read_text(encoding="utf-8"))
        return next((float(f["p_outlet"]) for f in summary["setup"]["fluids"] if f["name"] == case_dir.name), None)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def load_case_result(case_dir: Path, density: float) -> ResultData:
    """Letzten Zeitschritt eines Falls laden und abgeleitete Größen anlegen."""
    case_dir = Path(case_dir)
    foam = case_dir / "case.foam"
    if not foam.exists():
        foam.touch()
    decomposed = False
    try:
        latest = latest_time_dir(case_dir)  # wirft, wenn es keine Ergebnisse gibt
    except FileNotFoundError:
        proc = case_dir / "processor0"
        if proc.is_dir() and any(t > 0 for t, _ in time_directories(proc)):   # Zwischenstand einer Parallelrechnung
            latest, decomposed = latest_time_dir(proc), True
        elif not (case_dir / "0" / "T").exists():   # Festkörper: Temperatur steht in 0/
            raise
        else:
            latest = case_dir / "0"
    reader = pv.OpenFOAMReader(str(foam))
    if decomposed:                      # parallele Variante des VTK-Lesers liest processor*/ direkt (0 = zerlegt)
        from vtkmodules.vtkIOParallel import vtkPOpenFOAMReader

        preader = vtkPOpenFOAMReader()
        preader.SetCaseType(0)
        preader.SetFileName(str(foam))
        preader.UpdateInformation()
        reader._reader = preader
    reader.set_active_time_value(float(latest.name))
    reader.enable_all_patch_arrays()
    reader.cell_to_point_creation = True
    data = reader.read()

    internal = data["internalMesh"]
    centerline = _read_centerline(case_dir, internal.bounds)
    for arrays in (internal.cell_data, internal.point_data):
        if "U" in arrays:
            u = np.asarray(arrays["U"])
            arrays["U_mag"] = np.linalg.norm(u, axis=1)
            if centerline is not None and centerline.straight:  # sonst ist z keine Strömungsrichtung
                arrays["U_z"] = u[:, 2]
        if "p" in arrays:
            arrays["p_pa"] = np.asarray(arrays["p"]) * density  # kinematisch → Pa

    wall = None
    boundary = data["boundary"] if "boundary" in data.keys() else None
    wall_list = case_dir / "wandpatches.txt"         # OpenFOAM-CHT-Bereich: Wandpatches mit eigenen Namen
    if boundary is not None and "wall" not in boundary.keys() and wall_list.exists():
        names = [n for n in wall_list.read_text(encoding="utf-8").split() if n in boundary.keys()]
        parts = [boundary[n] if isinstance(boundary[n], pv.PolyData) else
                 boundary[n].extract_surface(algorithm="dataset_surface") for n in names]
        parts = [x for x in parts if x is not None and x.n_cells]
        if parts:
            wall = parts[0].merge(parts[1:]) if len(parts) > 1 else parts[0]
            if not isinstance(wall, pv.PolyData):
                wall = wall.extract_surface(algorithm="dataset_surface")
            if "p" in wall.point_data:
                wall.point_data["p_pa"] = np.asarray(wall.point_data["p"]) * density
            if "p" in wall.cell_data:
                wall.cell_data["p_pa"] = np.asarray(wall.cell_data["p"]) * density
    if boundary is not None and "wall" in boundary.keys():
        w = boundary["wall"]
        wall = w if isinstance(w, pv.PolyData) else w.extract_surface(algorithm="dataset_surface")
        if "p" in wall.point_data:
            wall.point_data["p_pa"] = np.asarray(wall.point_data["p"]) * density
        if "p" in wall.cell_data:
            wall.cell_data["p_pa"] = np.asarray(wall.cell_data["p"]) * density

    inlet = None
    if boundary is not None and "inlet" in boundary.keys():
        i = boundary["inlet"]
        inlet = i if isinstance(i, pv.PolyData) else i.extract_surface(algorithm="dataset_surface")
    elif boundary is not None and wall_list.exists():      # OpenFOAM-CHT-Bereich: Öffnungen mit eigenen Namen
        walls = set(wall_list.read_text(encoding="utf-8").split())
        inlet = _inflow([boundary[n] for n in boundary.keys() if n not in walls])
    return ResultData(internal, wall, centerline, float(latest.name), inlet, rho=density,
                      p_ref=reference_pressure(case_dir))


def load_cht_live(case_dir: Path, latest: Path, fluids: dict[str, tuple[float, float]],
                  solids: list[str]) -> list[ResultData]:
    """Zwischenstand eines laufenden OpenFOAM-Mehrbereichsfalls (chtMultiRegionSimpleFoam) je Bereich laden,
    auch zerlegt (``processorN/<Zeit>/<Bereich>``) ohne Zusammenführen. ``latest``: Zeitordner (im Fall oder
    in ``processor0``); ``fluids``: Name → (Bezugsdichte, Auslassdruck in Pa). T in °C, p_pa relativ zum
    Auslass, U_mag. Reihenfolge: Fluide, dann Festkörper."""
    case_dir, latest = Path(case_dir), Path(latest)
    foam = case_dir / "live.foam"
    if not foam.exists():
        foam.touch()
    reader = pv.OpenFOAMReader(str(foam))
    if latest.parent.name.startswith("processor"):
        from vtkmodules.vtkIOParallel import vtkPOpenFOAMReader

        preader = vtkPOpenFOAMReader()
        preader.SetCaseType(0)                 # 0 = zerlegt: liest processor*/ direkt
        preader.SetFileName(str(foam))
        preader.UpdateInformation()
        reader._reader = preader
    regions = list(fluids) + list(solids)
    names = list(reader.patch_array_names)
    for n in names:
        reader.disable_patch_array(n)
    for r in regions:
        if f"/{r}/internalMesh" in names:
            reader.enable_patch_array(f"/{r}/internalMesh")
    reader.set_active_time_value(float(latest.name))
    reader.cell_to_point_creation = True
    data = reader.read()
    grids: dict[str, pv.UnstructuredGrid] = {}

    def walk(block, path=""):
        for i in range(block.n_blocks):
            child, key = block[i], block.get_block_name(i) or ""
            if child is None:
                continue
            if isinstance(child, pv.MultiBlock):
                walk(child, f"{path}/{key}")
            elif key == "internalMesh":
                region = path.strip("/").split("/")[-1]
                if region in regions and child.n_cells:
                    grids[region] = child
    walk(data)
    out = []
    for r in regions:
        g = grids.get(r)
        if g is None:
            continue
        for arrays in (g.cell_data, g.point_data):
            if "T" in arrays:
                arrays["T"] = np.asarray(arrays["T"]) - 273.15
            if r in fluids:
                if "U" in arrays:
                    arrays["U_mag"] = np.linalg.norm(np.asarray(arrays["U"]), axis=1)
                if "p" in arrays:
                    arrays["p_pa"] = np.asarray(arrays["p"]) - fluids[r][1]
        if r in fluids:
            rho, p_out = fluids[r]
            out.append(ResultData(g, None, None, float(latest.name), rho=rho, p_ref=p_out, region=r))
        else:
            out.append(ResultData(g, g.extract_surface(algorithm="dataset_surface"), None, float(latest.name),
                                  solid=True, region=r))
    return out


def _inflow(patches: list) -> pv.PolyData | None:
    """Die Öffnungen, durch die das Fluid eintritt (Randflächen zeigen in OpenFOAM nach außen)."""
    found = []
    for patch in patches:
        if patch is None or not patch.n_cells:
            continue
        s = patch if isinstance(patch, pv.PolyData) else patch.extract_surface(algorithm="dataset_surface")
        u = s.cell_data["U"] if "U" in s.cell_data else s.point_data_to_cell_data().cell_data.get("U")
        if u is None:
            continue
        n = s.compute_normals(cell_normals=True, point_normals=False, consistent_normals=False,
                              auto_orient_normals=False, split_vertices=False).cell_data["Normals"]
        area = np.abs(np.asarray(s.compute_cell_sizes(length=False, volume=False).cell_data["Area"]))
        through = float(np.sum(np.einsum("ij,ij->i", np.asarray(u), np.asarray(n)) * area))
        if through < -0.05 * float(np.sum(np.linalg.norm(u, axis=1) * area)):     # nicht Symmetrie, nicht Auslass
            found.append(s)
    if not found:
        return None
    out = found[0].merge(found[1:]) if len(found) > 1 else found[0]
    return out if isinstance(out, pv.PolyData) else out.extract_surface(algorithm="dataset_surface")


def load_solid_result(case_dir: Path) -> ResultData:
    """Festkörperbereich (nur Temperatur) laden; Oberfläche des Körpers als „Wand“."""
    data = load_case_result(Path(case_dir), 1.0)
    data.wall = data.internal.extract_surface(algorithm="dataset_surface")
    data.solid = True
    return data


def section_frame(data: ResultData, frac: float) -> tuple[np.ndarray, np.ndarray] | None:
    """Lage (Punkt auf dem Strömungsweg) und Strömungsrichtung des Querschnitts
    bei ``frac`` (0 = Einlass, 1 = Auslass); None, wenn kein Weg bestimmbar ist."""
    if not data.generic:
        point, tangent, _ = data.centerline.frame(frac)
        return np.asarray(point, dtype=float), np.asarray(tangent, dtype=float) / np.linalg.norm(tangent)
    path = flow_path(data)
    if path is None:
        return None
    pts, tans, s = path
    target = frac * s[-1]
    point = np.array([np.interp(target, s, pts[:, k]) for k in range(3)])
    tangent = np.array([np.interp(target, s, tans[:, k]) for k in range(3)])
    tangent /= max(np.linalg.norm(tangent), 1e-30)
    # Eine im Ringspalt wendelnde Stromlinie zeigt örtlich schräg oder quer. Richtig ist die Ebene, durch
    # die der ganze Volumenstrom des Einlasses fließt (Massenerhaltung): Stromlinienrichtung und die drei
    # Achsen prüfen, die mit dem passendsten Durchfluss nehmen (bei Gleichstand achsparallel)
    q_in = _flux(data.inlet, None)
    if q_in > 0:
        best = None
        for cand in [tangent] + list(np.eye(3)):
            q = _flux(data.internal.slice(normal=cand, origin=point), point, cand)
            err = abs(q / q_in - 1.0) + (0.0 if np.count_nonzero(np.abs(cand) > 1e-12) == 1 else 0.02)
            if best is None or err < best[0]:
                best = (err, cand)
        if best[0] < 0.5:
            tangent = best[1]
    return point, tangent


def _flux(surface, point, normal=None) -> float:
    """|∫ U·n dA| über das zusammenhängende Stück von ``surface`` nächst ``point`` (point None: ganze Fläche,
    Normale aus den Flächennormalen)."""
    try:
        if surface is None or surface.n_cells == 0:
            return 0.0
        if point is not None:
            surface = closest_region(surface, point)
        if surface.n_cells == 0:
            return 0.0
        cells = surface if "U" in surface.cell_data else surface.point_data_to_cell_data()
        u = np.asarray(cells.cell_data["U"], dtype=float)
        area = np.asarray(surface.compute_cell_sizes(length=False, volume=False)["Area"], dtype=float)
        if normal is None:
            n = np.asarray(surface.compute_normals(cell_normals=True, point_normals=False,
                                                   auto_orient_normals=False)["Normals"], dtype=float)
            return abs(float(np.sum(np.einsum("ij,ij->i", u, n) * area)))
        return abs(float(np.sum((u @ np.asarray(normal, dtype=float)) * area)))
    except Exception:  # noqa: BLE001 – ohne Durchfluss bleibt die Stromlinienrichtung
        return 0.0


def closest_region(mesh, point):
    """Zusammenhängendes Teilstück von ``mesh``, das ``point`` am nächsten liegt.

    Eigene Umsetzung statt ``connectivity(extraction_mode="closest")``: diese liefert in
    manchen VTK-Versionen (z. B. 9.6) ein leeres Ergebnis."""
    if mesh.n_points == 0:
        return mesh
    labelled = mesh.connectivity(extraction_mode="all")
    if "RegionId" not in labelled.point_data:
        return mesh
    ids = np.asarray(labelled.point_data["RegionId"])
    k = int(np.argmin(np.linalg.norm(np.asarray(labelled.points) - np.asarray(point, dtype=float), axis=1)))
    region = ids[k]
    out = labelled.extract_points(ids == region, adjacent_cells=False)
    try:
        return out.extract_surface(algorithm="dataset_surface") if hasattr(out, "extract_surface") else out
    except TypeError:
        return out.extract_surface()


def cross_section(data: ResultData, frac: float) -> pv.PolyData:
    """Querschnitt senkrecht zur Strömung. Bei Bögen und beliebigen Geometrien
    nur das zusammenhängende Stück um den Strömungsweg (eine Ebene kann die
    Geometrie an anderer Stelle ein zweites Mal schneiden). Ohne bestimmbaren
    Weg: Ebene senkrecht zur längsten Ausdehnung."""
    frame = section_frame(data, frac)
    if frame is not None:
        point, tangent = frame
        sl = data.internal.slice(normal=tangent, origin=point)
        if sl.n_points and not (not data.generic and data.centerline.straight):
            sl = closest_region(sl, point)
        return sl
    _, long_ax, lo, hi = data.axes()
    origin = (lo + hi) / 2
    origin[long_ax] = lo[long_ax] + frac * (hi[long_ax] - lo[long_ax])
    return data.internal.slice(normal=np.eye(3)[long_ax], origin=origin)


@dataclass
class SectionProfile:
    """Werte entlang zweier Linien quer durch einen Querschnitt."""

    frac: float
    lines: dict            # Name → (Abstand von der Mitte in m, {Größe: Werte})
    centre: np.ndarray


def section_profile(data: ResultData, frac: float, fields=("U_mag", "T", "p_pa"), n: int = 160) -> SectionProfile:
    """Profile quer durch den Querschnitt bei ``frac``.

    Richtungen: gerades Rohr x und y; sonst „in der Krümmungsebene“ (senkrecht
    zu Strömung und kleinster Ausdehnung, bei Bögen innen → außen) und
    senkrecht dazu. Abstand bezogen auf den Flächenschwerpunkt des Schnitts.
    """
    sec = cross_section(data, frac)
    frame = section_frame(data, frac)
    if sec.n_points == 0 or frame is None:
        raise RuntimeError("Kein Querschnitt an dieser Stelle")
    _, tangent = frame
    c = np.asarray(sec.center, dtype=float)
    if not data.generic and data.centerline.straight:
        dirs = {"x-Richtung": np.array([1.0, 0.0, 0.0]), "y-Richtung": np.array([0.0, 1.0, 0.0])}
    else:
        small = data.axes()[0] if data.generic else 2
        ez = np.eye(3)[small]
        e1 = np.cross(tangent, ez)
        if np.linalg.norm(e1) < 1e-6:
            e1 = np.cross(tangent, np.eye(3)[(small + 1) % 3])
        e1 /= np.linalg.norm(e1)
        e2 = np.cross(tangent, e1)
        # Krümmung aus der Änderung der Strömungsrichtung: zeigt zum Krümmungsmittelpunkt (innen)
        a, b = section_frame(data, max(frac - 0.03, 0.0)), section_frame(data, min(frac + 0.03, 1.0))
        bend = None
        if a is not None and b is not None:
            dt = b[1] - a[1]
            ds = float(np.linalg.norm(b[0] - a[0]))
            if ds > 0 and np.linalg.norm(dt) / ds * data.radius > 0.05:   # merklich gekrümmt
                bend = dt
        if bend is not None:
            if np.dot(e1, bend) > 0:      # positive Richtung nach außen
                e1 = -e1
            dirs = {"Krümmungsebene (− innen, + außen)": e1, "senkrecht dazu": np.cross(tangent, e1)}
        else:
            dirs = {"Richtung 1": e1, "Richtung 2 (senkrecht)": e2}
    pts = np.asarray(sec.points)
    lines = {}
    for name, d in dirs.items():
        proj = (pts - c) @ d
        a, b = float(proj.min()), float(proj.max())
        r = np.linspace(a, b, n)
        probe = pv.PolyData(c + np.outer(r, d)).sample(data.internal)
        ok = np.asarray(probe["vtkValidPointMask"]).astype(bool)
        vals = {f: np.asarray(probe[f])[ok] for f in fields if f in probe.point_data}
        lines[name] = (r[ok], vals)
    return SectionProfile(frac, lines, c)


def plot_section_profile(prof: SectionProfile, fig) -> None:
    """Profile in eine Matplotlib-Figur: je Größe ein Diagramm, beide Richtungen."""
    fig.clear()
    fields = [f for f in ("U_mag", "T", "p_pa") if any(f in v for _, v in prof.lines.values())]
    styles = ("-", "--")
    for k, f in enumerate(fields):
        ax = fig.add_subplot(len(fields), 1, k + 1)
        info = FIELDS[f]
        for (name, (r, vals)), ls in zip(prof.lines.items(), styles):
            if f in vals and len(r):
                ax.plot(r * 1000, vals[f], ls, lw=2, label=name)
        ax.set_ylabel(f"{info.label.replace(' |U|', '')} [{info.unit}]", fontsize=8)
        ax.grid(alpha=0.3)
        if k == 0:
            ax.legend(fontsize=8)
            ax.set_title(f"Profil quer zur Strömung bei {prof.frac:.0%} des Strömungswegs", fontsize=9)
        if k == len(fields) - 1:
            ax.set_xlabel("Abstand von der Querschnittsmitte [mm]")
    fig.tight_layout()


def section_mean(section: pv.PolyData, field: str) -> dict:
    """Mittelwerte einer Größe im Schnitt: flächengemittelt und
    massenstromgewichtet (|U·n|), dazu der Volumenstrom durch den Schnitt."""
    if section.n_cells == 0 or field not in section.cell_data:
        return {}
    sized = section.compute_cell_sizes(length=False, area=True, volume=False)
    area = np.asarray(sized.cell_data["Area"])
    vals = np.asarray(section.cell_data[field], dtype=float)
    out = {"area": float(area.sum()), "mean": float(np.sum(vals * area) / max(area.sum(), 1e-300))}
    if "U" in section.cell_data:
        normals = np.asarray(section.compute_normals(cell_normals=True, point_normals=False)
                             .cell_data["Normals"])
        un = np.abs(np.einsum("ij,ij->i", np.asarray(section.cell_data["U"]), normals))
        q = float(np.sum(un * area))
        out["flow_rate"] = q
        if q > 0:
            out["mass_mean"] = float(np.sum(vals * un * area) / q)
    return out


def _mean_text(section: pv.PolyData, info: "FieldInfo") -> str:
    m = section_mean(section, info.key)
    if not m:
        return ""
    label = info.label.replace(" |U|", "")   # senkrechte Striche stellt die VTK-Schrift schlecht dar
    lines = [f"Mittel im Schnitt ({label}): {m['mean']:.4g} {info.unit}"]
    if info.key == "T" and "mass_mean" in m:
        lines.append(f"massenstromgewichtet: {m['mass_mean']:.4g} {info.unit}")
    if "flow_rate" in m:
        lines.append(f"Volumenstrom durch den Schnitt: {m['flow_rate'] * 6e4:.4g} l/min")
    return "\n".join(lines)


def flow_path(data: ResultData) -> tuple | None:
    """Strömungsweg einer beliebigen Geometrie: Stromlinie ab der Mitte des
    (ersten) Einlasses, gleichmäßig neu abgetastet und geglättet. Liefert
    (Punkte, Tangenten, Bogenlänge) oder None. Bei Verzweigungen folgt der Weg
    dem Ast, in den die Mittelstromlinie läuft."""
    if data._path is not None:
        return data._path or None
    data._path = ()
    if data.inlet is None or data.inlet.n_cells == 0 or "U" not in data.internal.point_data:
        return None
    try:
        conn = data.inlet.connectivity(extraction_mode="largest")
        centres = np.asarray(conn.cell_centers().points)
        n = np.asarray(conn.compute_normals(cell_normals=True, point_normals=False)["Normals"]).mean(axis=0)
        n /= max(np.linalg.norm(n), 1e-30)
        c = centres.mean(axis=0)
        if np.dot(np.array(data.internal.center) - c, n) < 0:
            n = -n
        # Mitte und acht Punkte auf 0,3·R: die Mittelstromlinie allein kann an
        # einer Wand stehen bleiben; verwendet wird die längste durchgehende
        e1 = np.cross(n, [1.0, 0.0, 0.0] if abs(n[0]) < 0.9 else [0.0, 1.0, 0.0])
        e1 /= np.linalg.norm(e1)
        e2 = np.cross(n, e1)
        r = 0.3 * data.radius
        seeds = [c] + [c + r * (np.cos(a) * e1 + np.sin(a) * e2) for a in np.linspace(0, 2 * np.pi, 8, endpoint=False)]
        # dazu Punkte über die ganze Einlassfläche: ein Strahl aus der Stutzenmitte kann auf eine Wand
        # prallen und im Wirbel enden (Rohr-in-Rohr, Wasser trifft aufs Innenrohr)
        pick = np.random.default_rng(0).choice(len(centres), size=min(30, len(centres)), replace=False)
        seeds += list(c + 0.9 * (centres[pick] - c))
        lines = data.internal.streamlines_from_source(
            pv.PolyData(np.array(seeds) + n * 0.05 * data.radius), vectors="U", integration_direction="forward",
            max_length=4.0 * data.length, initial_step_length=0.2, max_step_length=1.0, interpolator_type="cell")
    except Exception:  # noqa: BLE001 – ohne Weg wird achsparallel geschnitten
        return None
    best = None
    conn_arr = np.asarray(lines.lines) if lines.n_cells else np.array([], dtype=int)
    i = 0
    all_pts = np.asarray(lines.points)
    while i < len(conn_arr):
        m = int(conn_arr[i])
        idx = conn_arr[i + 1:i + 1 + m]
        i += m + 1
        if m < 5:
            continue
        # weitester Weg vom Start, nicht längste Linie: eine im Einlasswirbel kreisende Stromlinie ist lang,
        # kommt aber nicht voran (Rohr-in-Rohr: Wasserweg blieb am Einlass, Querschnitte lagen dort)
        length = float(np.max(np.linalg.norm(all_pts[idx] - all_pts[idx[0]], axis=1)))
        if best is None or length > best[0]:
            best = (length, all_pts[idx])
    if best is None:
        return None
    pts = best[1]
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    if s[-1] < 2 * data.radius:
        return None
    s_new = np.linspace(0.0, s[-1], 200)
    res = np.column_stack([np.interp(s_new, s, pts[:, k]) for k in range(3)])
    k = 7   # gleitender Mittelwert gegen Knicke der Stromlinie
    kernel = np.ones(k) / k
    pad = np.pad(res, ((k // 2, k // 2), (0, 0)), mode="edge")
    smooth = np.column_stack([np.convolve(pad[:, j], kernel, mode="valid") for j in range(3)])
    tans = np.gradient(smooth, s_new, axis=0)
    data._path = (smooth, tans, s_new)
    return data._path


def streamlines(data: ResultData, n_seeds: int = 40, max_length: float | None = None) -> pv.PolyData:
    """Stromlinien ab einer Saatfläche kurz hinter dem Einlass."""
    rng = np.random.default_rng(0)  # reproduzierbare Saatpunkte
    if data.generic:
        return _streamlines_from_inlet(data, n_seeds, rng, max_length)
    r = data.radius * 0.95 * np.sqrt(rng.random(n_seeds))
    phi = 2 * np.pi * rng.random(n_seeds)
    point, tangent, normal = data.centerline.frame(0.02)
    binormal = np.cross(tangent, normal)
    pts = (point[None, :] + (r * np.cos(phi))[:, None] * normal[None, :]
           + (r * np.sin(phi))[:, None] * binormal[None, :])
    return data.internal.streamlines_from_source(
        pv.PolyData(pts), vectors="U", integration_direction="forward",
        max_length=max_length or 2.0 * data.length, initial_step_length=0.2, max_step_length=1.0,
        interpolator_type="cell",
    )


def _streamlines_from_inlet(data: ResultData, n_seeds: int, rng, max_length: float | None = None) -> pv.PolyData:
    """Saatpunkte auf den Einlassflächen, leicht ins Fluid verschoben."""
    if data.inlet is None or data.inlet.n_cells == 0:
        raise RuntimeError("Kein Einlass im Ergebnis gefunden")
    centres = np.asarray(data.inlet.cell_centers().points)
    pick = centres[rng.choice(len(centres), size=min(n_seeds, len(centres)), replace=False)]
    normals = data.inlet.compute_normals(cell_normals=True, point_normals=False)["Normals"]
    n = np.asarray(normals).mean(axis=0)
    n /= max(np.linalg.norm(n), 1e-30)
    inner = np.array(data.internal.center)
    if np.dot(inner - centres.mean(axis=0), n) < 0:
        n = -n
    c = centres.mean(axis=0)
    seeds = c + 0.9 * (pick - c) + n * 0.05 * data.radius
    return data.internal.streamlines_from_source(
        pv.PolyData(seeds), vectors="U", integration_direction="forward",
        max_length=max_length or 4.0 * data.length, initial_step_length=0.2, max_step_length=1.0,
        interpolator_type="cell",
    )


MAX_SEEDS = 2000                  # mehr Startpunkte sind nicht zu erkennen und bremsen die Grafik


def streamlines_from(data: ResultData, surfaces: list, n_seeds: int, direction: str = "both",
                     max_length: float | None = None, spacing: float | None = None,
                     mesh_based: bool = False) -> pv.PolyData:
    """Stromlinien ab beliebigen Flächen, z. B. rückwärts ab dem Auslass. ``direction``: forward, backward, both.

    Die Startpunkte verteilen sich gleichmäßig über die Fläche und liegen knapp dahinter im Fluid: ``n_seeds``
    Stück, im Abstand ``spacing`` (m) oder mit ``mesh_based`` einer je Netzfläche."""
    rng = np.random.default_rng(0)                  # reproduzierbare Startpunkte
    corners, sizes = [], []
    for s in surfaces:
        tri = s.triangulate()
        corners.append(np.asarray(tri.points)[np.asarray(tri.faces).reshape(-1, 4)[:, 1:]])
        sizes.append(np.sqrt(s.area / max(s.n_cells, 1)))
    c = np.concatenate(corners).astype(float)
    normal = np.cross(c[:, 1] - c[:, 0], c[:, 2] - c[:, 0])
    area = np.linalg.norm(normal, axis=1)

    def random_points(count: int) -> tuple[np.ndarray, np.ndarray]:
        pick = rng.choice(len(c), size=count, p=area / area.sum())
        a, b = np.sqrt(rng.random(count)), rng.random(count)
        on = (1 - a)[:, None] * c[pick, 0] + (a * (1 - b))[:, None] * c[pick, 1] + (a * b)[:, None] * c[pick, 2]
        return on, normal[pick] / area[pick][:, None]

    if mesh_based:
        on = np.concatenate([np.asarray(s.cell_centers().points, dtype=float) for s in surfaces])
        n = np.concatenate([np.asarray(s.compute_normals(cell_normals=True, point_normals=False,
                                                         consistent_normals=False,
                                                         split_vertices=False).cell_data["Normals"], dtype=float)
                            for s in surfaces])
        if len(on) > MAX_SEEDS:                     # gleichmäßig ausgedünnt
            keep = np.linspace(0, len(on) - 1, MAX_SEEDS).astype(int)
            on, n = on[keep], n[keep]
    elif spacing:
        from cfd_studio.postprocessing.surface_flow import spread

        total = 0.5 * float(area.sum())
        step_on = max(float(spacing), float(np.sqrt(total / MAX_SEEDS)))
        on, n = random_points(int(min(200000, max(200, 30 * total / step_on ** 2))))
        keep = spread(on, step_on)
        on, n = on[keep][:MAX_SEEDS], n[keep][:MAX_SEEDS]
    else:
        on, n = random_points(n_seeds)
    seeds, open_ = on.copy(), np.ones(len(on), bool)
    step = min(0.5 * float(np.mean(sizes)), 0.02 * data.length)
    for shift in (step, -step, 0.2 * step, -0.2 * step):              # die Seite im Fluid, an engen Stellen näher dran
        trial = on + shift * n
        inside = open_ & (np.atleast_1d(data.internal.find_containing_cell(trial)) >= 0)
        seeds[inside], open_ = trial[inside], open_ & ~inside
    if open_.all():
        raise RuntimeError("Hinter den gewählten Flächen liegt kein Fluid")
    return _trace(data, seeds[~open_], direction, max_length)


def _trace(data: ResultData, seeds: np.ndarray, direction: str, max_length: float | None) -> pv.PolyData:
    return data.internal.streamlines_from_source(
        pv.PolyData(seeds), vectors="U", integration_direction=direction,
        max_length=max_length or 4.0 * data.length, initial_step_length=0.2, max_step_length=1.0,
        interpolator_type="cell",
    )


def line_points(line, count: int, spacing: float | None = None) -> np.ndarray:
    """Startpunkte entlang der Strecke ``line`` = [Anfang, Ende] (m): ``count`` Stück oder im Abstand ``spacing``."""
    a, b = np.asarray(line, dtype=float).reshape(2, 3)
    if spacing:
        count = int(np.linalg.norm(b - a) / float(spacing) + 1e-6) + 1
        step = float(spacing) * (b - a) / max(float(np.linalg.norm(b - a)), 1e-30)
        return a + np.arange(min(count, MAX_SEEDS))[:, None] * step
    t = np.linspace(0.0, 1.0, count) if count > 1 else np.array([0.5])
    return a + t[:, None] * (b - a)


def streamlines_at(data: ResultData, points, direction: str = "both",
                   max_length: float | None = None) -> pv.PolyData | None:
    """Stromlinien ab einzelnen Punkten (m). Ein Punkt auf einer Wand (dort steht das Fluid) oder knapp daneben
    rückt in die Mitte der nächsten Zelle; Punkte weiter außerhalb entfallen. None: keiner liegt in diesem
    Fluid."""
    pts = np.asarray(points, dtype=float).reshape(-1, 3)
    if not len(pts):
        return None
    probe = pv.PolyData(pts).sample(data.internal)
    moving = np.asarray(probe["vtkValidPointMask"], bool)
    if "U" in probe.point_data:
        speed = np.linalg.norm(np.asarray(probe["U"], dtype=float), axis=1)
        moving &= speed > 1e-6 * max(float(speed.max()), 1e-30)
    seeds = []
    for point, inside in zip(pts, moving):
        if inside:
            seeds.append(point)
            continue
        cell = data.internal.extract_cells([int(data.internal.find_closest_cell(point))])
        centre = np.asarray(cell.center, dtype=float)
        if np.linalg.norm(point - centre) <= cell.length:       # höchstens eine Zelle daneben
            seeds.append(centre)
    return _trace(data, np.array(seeds), direction, max_length) if seeds else None


MAX_VECTORS = 8000          # mehr Pfeile je Schnitt sind nicht zu erkennen und bremsen die Grafik


def vector_glyphs(volume: pv.DataSet, section: pv.PolyData, normal: np.ndarray, to_physical=None,
                  vec_to_display=None, n_target: int = 900, spacing: float | None = None,
                  vmin: float | None = None, vmax: float | None = None, keep=None, place=None) -> pv.PolyData:
    """Pfeile der Geschwindigkeit in einer Schnittebene auf gleichmäßigem Raster.

    ``section`` ist der (ggf. für die Anzeige gestauchte) Schnitt; die Raster-
    punkte werden mit ``to_physical`` in echte Koordinaten umgerechnet, dort
    aus ``volume`` interpoliert und an der Anzeigeposition gezeichnet. Die
    Komponente normal zur Ebene wird entfernt; längster Pfeil ≈ 1,5 Rasterweiten.

    ``spacing``: Abstand der Pfeile in m (sonst aus der Fläche). ``vmin``/``vmax`` (m/s) begrenzen die
    Pfeillänge wie in Flow: schnellere Pfeile sind so lang wie bei ``vmax``, langsamere so lang wie bei ``vmin``.
    ``place``: verschiebt die Fußpunkte der Pfeile vor dem Zeichnen (3D-Profil).
    """
    if section.n_cells == 0:
        raise RuntimeError("Leerer Schnitt")
    n = np.asarray(normal, dtype=float) / np.linalg.norm(normal)
    e1 = np.cross(n, [1.0, 0.0, 0.0] if abs(n[0]) < 0.9 else [0.0, 1.0, 0.0])
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(n, e1)
    pts = np.asarray(section.points)
    origin = pts.mean(axis=0)
    a, b = (pts - origin) @ e1, (pts - origin) @ e2
    h = float(np.sqrt(section.area / n_target)) if not spacing else max(
        float(spacing), float(np.sqrt(section.area / MAX_VECTORS)))
    ga, gb = np.meshgrid(np.arange(a.min() + h / 2, a.max(), h), np.arange(b.min() + h / 2, b.max(), h))
    grid = origin + ga.reshape(-1, 1) * e1 + gb.reshape(-1, 1) * e2
    phys = to_physical(grid) if to_physical is not None else grid
    probe = pv.PolyData(phys).sample(volume)
    valid = np.asarray(probe["vtkValidPointMask"]).astype(bool)
    if keep is not None:                                        # Bereichsausschnitt
        valid &= keep(phys)
    if "U" not in probe.point_data or not valid.any():
        raise RuntimeError("Kein Geschwindigkeitsfeld im Schnitt")
    u = np.asarray(probe["U"], dtype=float)[valid]
    if vec_to_display is not None:
        u = vec_to_display(u)
    u_plane = u - np.outer(u @ n, n)
    out = pv.PolyData(grid[valid])
    out.point_data["U_plane"] = u_plane
    for name in probe.point_data.keys():
        arr = np.asarray(probe.point_data[name])
        if arr.ndim == 1 and name != "vtkValidPointMask":
            out.point_data[name] = arr[valid]
    speed = np.linalg.norm(u_plane, axis=1)
    umax = float(vmax) if vmax else float(np.max(speed)) or 1.0
    # stehendes Fluid hat keine Richtung und bekommt auch mit ``vmin`` keinen Pfeil
    out.point_data["laenge"] = np.where(speed > 1e-9 * umax, np.clip(speed, min(vmin or 0.0, umax), umax), 0.0)
    if place is not None:
        out = place(out)
    glyphs = out.glyph(orient="U_plane", scale="laenge", factor=1.5 * h / umax,
                       geom=pv.Arrow(tip_length=0.35, tip_radius=0.2, shaft_radius=0.07))
    for name in out.field_data.keys():
        glyphs.field_data[name] = out.field_data[name]
    return glyphs


def section_streamlines(section: pv.PolyData, normal, n_seeds: int = 60) -> pv.PolyData:
    """Stromlinien in einer Schnittfläche (Flow: „Stromlinien“ im Schnitt-Diagramm): der Geschwindigkeit ohne
    ihren Anteil senkrecht zur Ebene folgend, gleichmäßig über die Fläche gestartet."""
    n = np.asarray(normal, dtype=float) / np.linalg.norm(normal)
    mesh = section.triangulate()
    if not mesh.n_cells or "U" not in mesh.point_data:
        raise RuntimeError("Kein Geschwindigkeitsfeld im Schnitt")
    u = np.asarray(mesh.point_data["U"], dtype=float)
    mesh.point_data["U_plane"] = u - np.outer(u @ n, n)
    e1 = np.cross(n, [1.0, 0.0, 0.0] if abs(n[0]) < 0.9 else [0.0, 1.0, 0.0])
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(n, e1)
    pts = np.asarray(mesh.points)
    origin = pts.mean(axis=0)
    a, b = (pts - origin) @ e1, (pts - origin) @ e2
    h = float(np.sqrt(mesh.area / n_seeds))
    ga, gb = np.meshgrid(np.arange(a.min() + h / 2, a.max(), h), np.arange(b.min() + h / 2, b.max(), h))
    grid = origin + ga.reshape(-1, 1) * e1 + gb.reshape(-1, 1) * e2
    cell, foot = mesh.find_closest_cell(grid, return_closest_point=True)
    seeds = np.atleast_2d(foot)[np.linalg.norm(np.atleast_2d(foot) - grid, axis=1) < 1e-3 * h]
    if not len(seeds):
        raise RuntimeError("Keine Startpunkte in der Schnittfläche")
    return mesh.streamlines_from_source(
        pv.PolyData(seeds), vectors="U_plane", surface_streamlines=True, integration_direction="both",
        max_length=0.4 * float(np.hypot(np.ptp(a), np.ptp(b))), initial_step_length=0.3, max_step_length=0.8,
    )


def isosurface_value(data: ResultData, field: str, position: float) -> float:
    """Wert der Isofläche: ``position`` (0…1) zwischen Minimum und Maximum der Zellwerte."""
    cells = data.internal.cell_data
    vals = np.asarray(cells[field] if field in cells else data.internal.point_data[field], dtype=float)
    lo, hi = float(vals.min()), float(vals.max())
    return lo + float(np.clip(position, 0.02, 0.98)) * (hi - lo)


def _add_isosurface(plotter, data: ResultData, field: str, info, position: float, style: dict, show=None) -> None:
    value = isosurface_value(data, field, position)
    iso = data.internal.contour([value], scalars=field)
    if iso.n_points == 0:
        raise RuntimeError(f"Keine Isofläche bei {value:.4g} {info.unit}")
    shown = show(iso) if show else iso
    plotter.add_mesh(shown, color="#1f77b4" if "U" in field else "#d84315", opacity=0.85, smooth_shading=True,
                     show_scalar_bar=False)
    label = info.label.replace(" |U|", "")
    plotter.add_text(f"Isofläche {label} = {value:.4g} {info.unit}", position="upper_right", font_size=10,
                     color="#333333")


def _view_along(plotter, axis: int) -> None:
    """Blick entlang einer Koordinatenachse (kürzeste Ausdehnung)."""
    look_along(plotter, axis)


def build_scene(
    plotter,
    data: ResultData,
    view: View,
    field: str,
    axial_scale: float | None = None,
    position: float = 0.5,
    clim: tuple[float, float] | None = None,
) -> None:
    """Szene in ``plotter`` aufbauen (vorher geleert).

    ``position``: relative Lage des Querschnitts (0 = Einlass, 1 = Auslass).
    ``clim``: feste Farbskala; ``None`` = Wertebereich des ganzen Felds.
    """
    if field not in data.fields:
        raise KeyError(f"Feld '{field}' ist in diesem Ergebnis nicht vorhanden")
    data.ensure(field)
    info = FIELDS[field]
    if info.wall_only:
        view = View.WALL
    scale = data.default_axial_scale() if axial_scale is None else axial_scale
    if clim is None:
        # Zellwerte: Punktwerte an der Wand enthalten Randwerte (z. B. Wandtemperatur)
        cells = data.internal.cell_data
        values = cells[field] if field in cells else data.internal.point_data[field]
        clim = (float(np.min(values)), float(np.max(values)))
        if view is View.WALL and data.wall is not None and field in data.wall.point_data:
            w = data.wall.point_data[field]
            clim = (float(np.min(w)), float(np.max(w)))
        if clim[0] == clim[1]:
            clim = (clim[0] - 1e-12, clim[1] + 1e-12)

    plotter.clear()
    plotter.set_background("white")
    bar = {"title": f"{info.label} [{info.unit}]", "color": "black", "fmt": "%.3g",
           "vertical": False, "position_x": 0.2, "position_y": 0.04, "width": 0.6, "height": 0.07,
           "title_font_size": 14, "label_font_size": 12}
    if data.generic or not data.centerline.straight:  # Farbskala rechts daneben
        bar.update({"vertical": True, "position_x": 0.84, "position_y": 0.2,
                    "width": 0.06, "height": 0.6})
    style = {"scalars": field, "cmap": info.cmap, "clim": clim, "scalar_bar_args": bar}

    show = lambda mesh: data.display(mesh, scale)  # noqa: E731
    outline = show(data.wall) if data.wall is not None else None
    if view not in (View.WALL, View.CROSS_SECTION) and outline is not None:
        plotter.add_mesh(outline, color="#9aa4ad", opacity=0.12, show_scalar_bar=False)

    straight = not data.generic and data.centerline.straight
    if data.generic:
        small, _, lo, hi = data.axes()
        plane = (lo + hi) / 2               # Längsebene, mit dem Regler quer verschiebbar
        plane[small] = lo[small] + float(np.clip(position, 0.02, 0.98)) * (hi[small] - lo[small])
        if view is View.LONGITUDINAL:
            normal = np.eye(3)[small]
            plotter.add_mesh(data.internal.slice(normal=normal, origin=plane), **style)
            _view_along(plotter, small)
        elif view is View.CROSS_SECTION:
            frac = float(np.clip(position, 0.001, 0.999))
            sec = cross_section(data, frac)
            plotter.add_mesh(sec, **style)
            path = flow_path(data)
            if path is not None and sec.n_points:   # senkrecht auf den Schnitt blicken (stromaufwärts)
                pts, tans, s = path
                tan = np.array([np.interp(frac * s[-1], s, tans[:, k]) for k in range(3)])
                tan /= max(np.linalg.norm(tan), 1e-30)
                c = np.array(sec.center)
                up = np.eye(3)[small] if abs(np.dot(np.eye(3)[small], tan)) < 0.9 else np.eye(3)[(small + 1) % 3]
                plotter.camera_position = [tuple(c - 8 * data.radius * tan), tuple(c), tuple(up)]
                plotter.add_text(_mean_text(sec, info), position="upper_left", font_size=9, color="#333333")
                plotter.reset_camera()
                return
            plotter.view_isometric()
            plotter.add_text(_mean_text(sec, info), position="upper_left", font_size=9, color="#333333")
        elif view is View.CROSS_SECTIONS:
            for frac in (0.05, 0.25, 0.5, 0.75, 0.95):
                sl = cross_section(data, frac)
                if sl.n_points:
                    plotter.add_mesh(sl, **style)
        elif view is View.WALL:
            if data.wall is None or field not in data.wall.point_data:
                raise KeyError(f"Feld '{field}' liegt auf der Wand nicht vor")
            plotter.add_mesh(data.wall, **style)
        elif view is View.STREAMLINES:
            lines = streamlines(data)
            if lines.n_points == 0:
                raise RuntimeError("Keine Stromlinien erzeugt")
            plotter.add_mesh(lines.tube(radius=data.radius * 0.015), **style)
        elif view is View.ISOSURFACE:
            _add_isosurface(plotter, data, field, info, position, style)
            if outline is not None:
                plotter.add_mesh(outline, color="#9aa4ad", opacity=0.12, show_scalar_bar=False)
            _view_along(plotter, small)
            plotter.camera.Elevation(20)
            plotter.camera.Azimuth(-20)
            plotter.reset_camera()
            return
        elif view is View.VECTORS:
            normal = np.eye(3)[small]
            sl = data.internal.slice(normal=normal, origin=plane)
            plotter.add_mesh(sl, color="#eef0f2", show_scalar_bar=False)
            plotter.add_mesh(vector_glyphs(data.internal, sl, normal), **style)
            _view_along(plotter, small)
            plotter.reset_camera()
            plotter.camera.zoom(1.25)
            return
        if view in (View.CROSS_SECTIONS, View.WALL, View.STREAMLINES):
            _view_along(plotter, small)
            plotter.camera.Elevation(20)
            plotter.camera.Azimuth(-20)
        plotter.reset_camera()
        return
    if view is View.LONGITUDINAL:
        # Ebene durch die Rohrachse: gerades Rohr x = 0, Bogen in seiner Ebene z = 0
        normal = "x" if straight else "z"
        offset = (float(np.clip(position, 0.02, 0.98)) - 0.5) * 2.0 * data.radius
        sl = data.internal.slice(normal=normal, origin=(offset, 0.0, 0.0) if straight else (0.0, 0.0, offset))
        plotter.add_mesh(show(sl), **style)
        plotter.view_xy()
    elif view is View.CROSS_SECTION:
        frac = float(np.clip(position, 0.001, 0.999))
        sec = cross_section(data, frac)
        plotter.add_mesh(show(sec), **style)
        plotter.add_text(_mean_text(sec, info), position="upper_left", font_size=9, color="#333333")
        if straight:
            plotter.view_yz(negative=True)
        else:  # von stromaufwärts auf den Schnitt blicken
            point, tangent, _ = data.centerline.frame(frac)
            plotter.camera_position = [tuple(point - 8 * data.radius * tangent), tuple(point), (0, 0, 1)]
            plotter.camera.parallel_scale = 2.2 * data.radius            # gleiche Größe ohne Perspektive
    elif view is View.CROSS_SECTIONS:
        for frac in (0.02, 0.25, 0.5, 0.75, 0.98):
            plotter.add_mesh(show(cross_section(data, frac)), **style)
    elif view is View.WALL:
        if data.wall is None or field not in data.wall.point_data:
            raise KeyError(f"Feld '{field}' liegt auf der Wand nicht vor")
        plotter.add_mesh(show(data.wall), **style)
    elif view is View.STREAMLINES:
        lines = streamlines(data)
        if lines.n_points == 0:
            raise RuntimeError("Keine Stromlinien erzeugt")
        plotter.add_mesh(show(lines).tube(radius=data.radius * 0.015), **style)
    elif view is View.ISOSURFACE:
        _add_isosurface(plotter, data, field, info, position, style, show)
    elif view is View.VECTORS:
        normal = np.array([1.0, 0.0, 0.0]) if straight else np.array([0.0, 0.0, 1.0])
        offset = (float(np.clip(position, 0.02, 0.98)) - 0.5) * 2.0 * data.radius
        sl = data.internal.slice(normal=normal, origin=normal * offset)
        shown = show(sl)
        plotter.add_mesh(shown, color="#eef0f2", show_scalar_bar=False)
        if straight:   # Anzeige: (x, y, z) → (z·s, y, −x); Raster zurückrechnen, Pfeile drehen
            plotter.add_mesh(vector_glyphs(
                data.internal, shown, np.array([0.0, 0.0, 1.0]),
                to_physical=lambda q: np.column_stack([-q[:, 2], q[:, 1], q[:, 0] / scale]),
                vec_to_display=lambda u: np.column_stack([u[:, 2], u[:, 1], -u[:, 0]])), **style)
        else:
            plotter.add_mesh(vector_glyphs(data.internal, shown, normal), **style)
        plotter.view_xy()

    if view in (View.CROSS_SECTIONS, View.WALL, View.STREAMLINES):
        _oblique_camera(plotter)
    if scale != 1.0 and straight:
        plotter.add_text(f"Achse gestaucht 1:{1 / scale:.0f}", position="upper_left",
                         font_size=9, color="#444444")
    plotter.reset_camera()
    if straight:
        plotter.camera.zoom(1.15)


def _oblique_camera(plotter) -> None:
    """Schräg von vorne oben; Strömungsrichtung bleibt links → rechts."""
    plotter.view_xy()
    plotter.camera.Elevation(25)
    plotter.camera.Azimuth(-20)


def render_image(case_dir: Path, density: float, path: Path, view: View, field: str,
                 size: tuple[int, int] = (1200, 700), **kwargs) -> Path:
    """Offscreen-Bild erzeugen (Berichte, Tests)."""
    data = load_case_result(case_dir, density)
    plotter = pv.Plotter(off_screen=True, window_size=size)
    try:
        build_scene(plotter, data, view, field, **kwargs)
        plotter.screenshot(str(path))
    finally:
        plotter.close()
    return Path(path)


# --------------------------------------------------------------------------
# Geometrievorschau und Netzansicht
# --------------------------------------------------------------------------

ROLE_COLORS = ["#c9ced4", "#1f6fd1", "#d1361f", "#e04f8f"]   # Wand, Einlass, Auslass, Wandbedingung
ROLE_NAMES = ["Wand", "Einlass", "Auslass", "Wandbedingung"]  # Legende zeigt die Oberfläche (Qt)
SECTION_AXES = ("x", "y", "z")


def add_domain_box(plotter, bounds) -> None:
    """Rechengebiet als Drahtquader, einen Hauch größer als das Modell, damit die Linien nicht in Flächen liegen."""
    lo, hi = np.array(bounds[::2], dtype=float), np.array(bounds[1::2], dtype=float)
    pad = 0.004 * float(np.linalg.norm(hi - lo))
    box = pv.Box([x for a, b in zip(lo - pad, hi + pad) for x in (a, b)]).extract_all_edges()
    plotter.add_mesh(box, color="#55606b", line_width=1.2, lighting=False, name="rechengebiet", pickable=False)


def section_plane(bounds, section) -> tuple[np.ndarray, np.ndarray] | None:
    """Schnittebene (Normale, Punkt). ``section`` = (Achse 0…2, Lage 0…1, Seite wechseln) oder None;
    weggeschnitten wird die Seite, in die die Normale zeigt. ``bounds`` wie PyVista (x0, x1, y0, …)."""
    if not section:
        return None
    axis, frac, flip = section
    b = np.asarray(bounds, float).reshape(3, 2)
    origin = b.mean(axis=1)
    origin[axis] = b[axis, 0] + float(frac) * (b[axis, 1] - b[axis, 0])
    normal = np.zeros(3)
    normal[axis] = -1.0 if flip else 1.0
    return normal, origin


def section_keep(points: np.ndarray, plane) -> np.ndarray:
    """Maske der Punkte auf der sichtbaren Seite der Schnittebene."""
    if plane is None:
        return np.ones(len(points), dtype=bool)
    return (np.asarray(points) - plane[1]) @ plane[0] <= 0.0


REFINE_COLOR = "#ff8c1a"


def refinement_shape(r) -> pv.PolyData | None:
    """Darstellungskörper eines lokalen Netzes (Bereiche; Flächen: None)."""
    if r.kind == "box":
        (x0, y0, z0), (x1, y1, z1) = r.point1, r.point2
        return pv.Box(bounds=(x0, x1, y0, y1, z0, z1))
    if r.kind == "cylinder":
        a, b = np.array(r.point1), np.array(r.point2)
        return pv.Cylinder(center=(a + b) / 2, direction=b - a, radius=r.radius,
                           height=float(np.linalg.norm(b - a)), resolution=48)
    if r.kind == "sphere":
        return pv.Sphere(radius=r.radius, center=r.point1, theta_resolution=36, phi_resolution=24)
    return None


_EDGE_CACHE: dict[int, tuple] = {}


def face_edges(surface: pv.PolyData) -> pv.PolyData:
    """Kanten der CAD-Flächen (wie in SolidWorks): Dreieckskanten, an denen zwei
    verschiedene STEP-Flächen aneinanderstoßen, und offene Ränder.
    Zwischengespeichert je Oberfläche (die Zuordnung ändert die Kanten nicht)."""
    hit = _EDGE_CACHE.get(id(surface))
    if hit is not None and hit[0] is surface and hit[1] == surface.n_cells:
        return hit[2]
    tri_surf = surface if surface.is_all_triangles else surface.triangulate()
    tri = np.asarray(tri_surf.faces).reshape(-1, 4)[:, 1:]
    tags = np.asarray(tri_surf.cell_data["face"]) if "face" in tri_surf.cell_data else np.zeros(len(tri), int)
    e = np.sort(np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1)
    t = np.concatenate([tags, tags, tags])
    uniq, inv, counts = np.unique(e, axis=0, return_inverse=True, return_counts=True)
    inv = inv.ravel()
    tmin = np.full(len(uniq), np.iinfo(np.int64).max)
    tmax = np.full(len(uniq), np.iinfo(np.int64).min)
    np.minimum.at(tmin, inv, t)
    np.maximum.at(tmax, inv, t)
    keep = uniq[(counts == 1) | (tmin != tmax)]
    lines = np.hstack([np.full((len(keep), 1), 2), keep]).ravel() if len(keep) else np.array([], int)
    edges = pv.PolyData(np.asarray(tri_surf.points), lines=lines)
    if len(_EDGE_CACHE) > 8:
        _EDGE_CACHE.clear()
    _EDGE_CACHE[id(surface)] = (surface, surface.n_cells, edges)
    return edges


def _merged(surface: pv.PolyData) -> pv.PolyData:
    """Oberfläche mit zusammengeführten Punkten (für Umrisslinien; zwischengespeichert)."""
    key = -id(surface)
    hit = _EDGE_CACHE.get(key)
    if hit is not None and hit[0] is surface and hit[1] == surface.n_cells:
        return hit[2]
    out = surface.clean(tolerance=1e-9)
    _EDGE_CACHE[key] = (surface, surface.n_cells, out)
    return out


SILHOUETTE_MAX_CELLS = 150_000      # darüber keine blickabhängigen Umrisse (ruckelt beim Drehen)
FEATURE_ANGLE = 30.0               # Konturlinien an Kanten mit mehr als 30° Knick


def contour_lines(surface: pv.PolyData) -> pv.PolyData:
    """Konturen wie im CAD: Grenzen der CAD-Flächen und scharfe Kanten (> 30°), einmal je Oberfläche
    berechnet und zwischengespeichert – beim Drehen muss nichts neu berechnet werden."""
    key = ("contour", id(surface))
    hit = _EDGE_CACHE.get(key)
    if hit is not None and hit[0] is surface and hit[1] == surface.n_cells:
        return hit[2]
    edges = face_edges(surface)
    try:
        sharp = _merged(surface).extract_feature_edges(feature_angle=FEATURE_ANGLE, boundary_edges=False,
                                                       non_manifold_edges=False, manifold_edges=False,
                                                       feature_edges=True)
        if sharp.n_points:
            edges = edges.merge(sharp) if edges.n_points else sharp
    except Exception:  # noqa: BLE001 – nur Flächengrenzen
        pass
    _EDGE_CACHE[key] = (surface, surface.n_cells, edges)
    return edges


CALLOUT_COLORS = {"inlet": "#1a4f9c", "outlet": "#a8261a", "wall": "#93256a"}     # Schrift und Punkt der Fahnen


def build_geometry_scene(plotter, surface: pv.PolyData, highlight_face: int | None = None,
                         show_labels: bool = True, refinements=(), selected: int | None = None,
                         extra_surfaces: tuple = (), show_edges: bool = True, section=None,
                         labels: dict | None = None, callouts: dict | None = None, overlays: tuple = (),
                         ghost: bool = False, names: dict | None = None) -> None:
    """STEP-Oberfläche, gefärbt nach Zuordnung; ausgewählte Fläche gelb; Flächenkanten schwarz.
    Lokale Netze: Bereiche als halbtransparente Körper, Flächen orange.
    ``section``: Schnitt (Achse, Lage 0…1, Seite wechseln) – zeigt innere Flächen.
    ``labels``: eigene Beschriftung je Flächennummer (Standard: „F<n>“ an allen Flächen).
    ``callouts``: Fahnen an Randbedingungen, je Flächennummer (Text, Art inlet/outlet/wall, hervorgehoben).
    ``overlays``: zusätzliche Körper oder Linien darüber (Deckel, Leckageweg) als dict mit ``mesh``, ``color`` und
    wahlweise ``opacity``, ``width``, ``label``, ``name`` (Darsteller) und ``region`` (Netzbereich: Modell leicht
    durchscheinend). ``ghost``: Modell durchscheinend, damit man sie innen sieht. ``names``: Nummer eines lokalen
    Netzes → Namen der Darsteller (Körper, Kanten), damit sich der Bereich mit der Maus ziehen lässt."""
    from matplotlib.colors import ListedColormap

    plotter.clear()
    plotter.set_background("white")
    full = surface
    allb0 = [surface.bounds] + [x.bounds for _, x in extra_surfaces]
    bb = [min(x[2 * k] for x in allb0) if j == 0 else max(x[2 * k + 1] for x in allb0)
          for k in range(3) for j in (0, 1)]
    plane = section_plane(bb, section)
    if plane is not None:
        surface = surface.clip(normal=plane[0], origin=plane[1])
        extra_surfaces = tuple((n, x.clip(normal=plane[0], origin=plane[1])) for n, x in extra_surfaces)
    cmap, clim = ListedColormap(ROLE_COLORS), (-0.5, len(ROLE_COLORS) - 0.5)
    regions = any(r.kind != "faces" for r in refinements) or any(o.get("region") for o in overlays)
    opacity = 0.18 if ghost else 0.55 if regions else 1.0
    for o in overlays:
        plotter.add_mesh(o["mesh"], color=o["color"], opacity=o.get("opacity", 1.0), line_width=o.get("width", 2),
                         show_scalar_bar=False, name=o.get("name"))
        if o.get("label"):
            at = o.get("at", o["mesh"].center)
            plotter.add_point_labels(np.array([at]), [o["label"]], font_size=13, point_size=8, point_color=o["color"],
                                     text_color="#1c2329", shape="rounded_rect", shape_color="white",
                                     shape_opacity=0.95, margin=5, always_visible=True)
    if surface.n_cells:
        sel = np.asarray(surface.cell_data["sel"], bool) if "sel" in surface.cell_data else None
        if sel is not None and sel.any():          # innere Auswahl (Kontaktfläche): Rest durchsichtig
            plotter.add_mesh(surface.extract_cells(np.flatnonzero(~sel)), scalars="rgb" if "rgb" in
                             surface.cell_data else "role", rgb="rgb" in surface.cell_data, show_scalar_bar=False,
                             opacity=0.15)
            plotter.add_mesh(surface.extract_cells(np.flatnonzero(sel)), color="#ffd400", show_scalar_bar=False)
        elif "rgb" in surface.cell_data:           # Farben der Bauteile (Baugruppe)
            tr = np.asarray(surface.cell_data["transp"], bool) if "transp" in surface.cell_data else None
            if tr is not None and tr.any():        # einzelne Bauteile transparent: Rest deckend darüber/dahinter
                if (~tr).any():
                    plotter.add_mesh(surface.extract_cells(np.flatnonzero(~tr)), scalars="rgb", rgb=True,
                                     show_scalar_bar=False, smooth_shading=True, opacity=opacity)
                plotter.add_mesh(surface.extract_cells(np.flatnonzero(tr)), scalars="rgb", rgb=True,
                                 show_scalar_bar=False, smooth_shading=True, opacity=0.25)
            else:
                plotter.add_mesh(surface, scalars="rgb", rgb=True, show_scalar_bar=False, smooth_shading=True,
                                 opacity=opacity)
        else:
            plotter.add_mesh(surface, scalars="role", cmap=cmap, clim=clim,
                             show_scalar_bar=False, smooth_shading=True, opacity=opacity)
    # weitere Fluidbereiche (Wärmetauscher): halbtransparent, nach Zuordnung gefärbt, Name als Beschriftung
    for name, extra in extra_surfaces:
        if not extra.n_cells:
            continue
        plotter.add_mesh(extra, scalars="role", cmap=cmap, clim=clim,
                         show_scalar_bar=False, smooth_shading=True, opacity=0.35)
        if show_edges and extra.n_cells:
            plotter.add_mesh(face_edges(extra), color="#4a5560", line_width=1, show_scalar_bar=False)
        b = np.array(extra.bounds).reshape(3, 2)
        plotter.add_point_labels(np.array([[b[0, 1], (b[1, 0] + b[1, 1]) / 2, (b[2, 0] + b[2, 1]) / 2]]), [name],
                                 font_size=12, point_size=1, shape_opacity=0.6, text_color="#1f4e79",
                                 always_visible=True)
    if show_edges and surface.n_cells:
        edges = contour_lines(full)                    # Konturen des ganzen Modells (zwischengespeichert)
        if plane is not None:
            edges = edges.clip(normal=plane[0], origin=plane[1])
        if edges.n_points:
            plotter.add_mesh(edges, color="#1c2329", line_width=1.5, show_scalar_bar=False)
        if plane is None and full.n_cells <= SILHOUETTE_MAX_CELLS:
            try:    # Umrisslinien (blickabhängig, z. B. die Seitenlinien eines Rohrs)
                plotter.add_silhouette(_merged(surface), color="#1c2329", line_width=1.5)
            except Exception:  # noqa: BLE001 – ältere PyVista-Versionen: nur Flächenkanten
                pass
    if plane is not None:                              # Lage der Schnittebene als Rahmen
        b = np.asarray(bb).reshape(3, 2)
        size = float(np.max(b[:, 1] - b[:, 0])) * 1.15
        frame = pv.Plane(center=plane[1], direction=plane[0], i_size=size, j_size=size)
        plotter.add_mesh(frame.extract_feature_edges(boundary_edges=True, feature_edges=False,
                                                     manifold_edges=False, non_manifold_edges=False),
                         color="#5f6b7a", line_width=1, show_scalar_bar=False)
    faces_of = np.asarray(surface.cell_data["face"]) if surface.n_cells else np.zeros(0, int)
    for i, r in enumerate(refinements):
        strong = selected is None or i == selected
        if r.kind == "faces":
            sel = surface.extract_cells(np.flatnonzero(np.isin(faces_of, list(r.faces))))
            if sel.n_cells:
                plotter.add_mesh(sel, color=REFINE_COLOR, opacity=1.0 if strong else 0.5,
                                 show_scalar_bar=False)
            continue
        shape = refinement_shape(r)
        body, outline = (names or {}).get(i, (None, None))
        plotter.add_mesh(shape, color=REFINE_COLOR, opacity=0.35 if strong else 0.12,
                         show_scalar_bar=False, name=body)
        edges = shape.extract_feature_edges(45)
        if edges.n_points:                             # eine Kugel hat keine Kanten
            plotter.add_mesh(edges, color=REFINE_COLOR, line_width=3 if strong else 1, show_scalar_bar=False,
                             name=outline)
    if highlight_face is not None and surface.n_cells:
        sel = surface.extract_cells(np.flatnonzero(faces_of == highlight_face))
        if sel.n_cells:
            plotter.add_mesh(sel, color="#ffd400", show_scalar_bar=False)
    if show_labels and surface.n_cells:
        centres = np.asarray(surface.cell_centers().points)
        flags = {t: c for t, c in (callouts or {}).items() if np.any(faces_of == t)}
        for t, (text, kind, strong) in flags.items():
            color = CALLOUT_COLORS.get(kind, CALLOUT_COLORS["wall"])
            plotter.add_point_labels(np.array([centres[faces_of == t].mean(axis=0)]), [text], font_size=13,
                                     point_size=10, point_color=color, text_color=color, shape="rounded_rect",
                                     shape_color="#ffe27a" if strong or t == highlight_face else "white",
                                     shape_opacity=0.95, margin=5, always_visible=True)
        tags = np.unique(faces_of) if labels is None else [t for t in labels if np.any(faces_of == t)]
        tags = [t for t in tags if t not in flags]
        if len(tags):
            pts = np.array([centres[faces_of == t].mean(axis=0) for t in tags])
            texts = [f"F{t}" if labels is None else labels[t] for t in tags]
            plotter.add_point_labels(pts, texts, font_size=12, point_size=1,
                                     shape_opacity=0.6, text_color="black", always_visible=True)
    b = np.asarray(bb).reshape(3, 2)
    _view_along(plotter, int(np.argmin(b[:, 1] - b[:, 0])))
    plotter.camera.Elevation(20)
    plotter.camera.Azimuth(-25)
    plotter.reset_camera()
    plotter.camera.zoom(0.9)                           # Rand für die Beschriftungen


CELL_TYPE_NAMES = ["Hexaeder", "Prismen", "Polyeder", "Sonstige"]
CELL_TYPE_COLORS = ["#7fa7d9", "#f29e4c", "#7cc47f", "#b07cc6"]


@dataclass
class MeshData:
    internal: pv.UnstructuredGrid
    wall: pv.PolyData | None

    @property
    def n_cells(self) -> int:
        return self.internal.n_cells


def _base_cell_size(case_dir: Path) -> float | None:
    """Grundzellgröße aus den Netz-Metadaten (für die Stufenfärbung)."""
    meta = Path(case_dir) / "cfdstudio_mesh.json"
    try:
        return float(json.loads(meta.read_text(encoding="utf-8"))["base_cell_size"])
    except (OSError, KeyError, ValueError, TypeError):
        return None


def load_mesh(case_dir: Path) -> MeshData:
    """Netz ohne Ergebnisse laden (Polyeder bleiben erhalten)."""
    case_dir = Path(case_dir)
    foam = case_dir / "case.foam"
    if not foam.exists():
        foam.touch()
    reader = pv.OpenFOAMReader(str(foam))
    try:  # ältere VTK-Versionen zerlegen Polyeder sonst in Teilzellen
        reader.decompose_polyhedra = False
    except AttributeError:
        pass
    reader.enable_all_patch_arrays()
    data = reader.read()
    internal = data["internalMesh"]
    types = np.asarray(internal.celltypes)
    code = np.full(len(types), 3)
    code[types == pv.CellType.HEXAHEDRON] = 0
    code[types == pv.CellType.WEDGE] = 1
    code[types == pv.CellType.POLYHEDRON] = 2
    internal.cell_data["cell_type"] = code
    # Verfeinerungsstufe aus der Zellgröße (Würfelwurzel des Volumens): jede Stufe
    # halbiert die Kantenlänge. Dünne Grenzschichtzellen erscheinen dadurch höherstufig.
    vol = np.abs(np.asarray(internal.compute_cell_sizes(length=False, area=False, volume=True)["Volume"]))
    size = np.cbrt(np.maximum(vol, 1e-300))
    base = _base_cell_size(case_dir) or np.percentile(size, 99)
    internal.cell_data["refine_level"] = np.clip(np.round(np.log2(base / size)), 0, len(LEVEL_COLORS) - 1)
    wall = None
    boundary = data["boundary"] if "boundary" in data.keys() else None
    wall_list = case_dir / "wandpatches.txt"         # OpenFOAM-CHT-Bereich: Wandpatches mit eigenen Namen
    if boundary is not None and "wall" not in boundary.keys() and wall_list.exists():
        names = [n for n in wall_list.read_text(encoding="utf-8").split() if n in boundary.keys()]
        parts = [boundary[n] if isinstance(boundary[n], pv.PolyData) else
                 boundary[n].extract_surface(algorithm="dataset_surface") for n in names]
        parts = [x for x in parts if x is not None and x.n_cells]
        if parts:
            wall = parts[0].merge(parts[1:]) if len(parts) > 1 else parts[0]
            if not isinstance(wall, pv.PolyData):
                wall = wall.extract_surface(algorithm="dataset_surface")
            if "p" in wall.point_data:
                wall.point_data["p_pa"] = np.asarray(wall.point_data["p"]) * density
            if "p" in wall.cell_data:
                wall.cell_data["p_pa"] = np.asarray(wall.cell_data["p"]) * density
    if boundary is not None and "wall" in boundary.keys():
        w = boundary["wall"]
        wall = w if isinstance(w, pv.PolyData) else w.extract_surface(algorithm="dataset_surface")
    return MeshData(internal, wall)


LEVEL_COLORS = ["#d7e3f4", "#9ec1e6", "#5b9bd5", "#f4b183", "#e06c4f", "#a3324a", "#5c1a3a"]
LEVEL_NAMES = [f"Stufe {i}" for i in range(len(LEVEL_COLORS) - 1)] + [f"Stufe ≥ {len(LEVEL_COLORS) - 1}"]


def build_mesh_scene(plotter, mesh: MeshData, position: float = 0.5,
                     orientation: str = "longitudinal", color_by: str = "cell_type") -> None:
    """Netzschnitt aus ganzen Zellen (zeigt Zellgeometrie und Prismenschichten).

    ``longitudinal``: Ebene senkrecht zur kürzesten Ausdehnung (bei ebenen
    Rohrleitungen die Leitungsebene). ``cross``: Ebene senkrecht zur längsten
    Ausdehnung – zeigt den Rohrquerschnitt mit den Prismenringen an der Wand.
    """
    from matplotlib.colors import ListedColormap

    plotter.clear()
    plotter.set_background("white")
    b = np.array(mesh.internal.bounds).reshape(3, 2)
    ext = b[:, 1] - b[:, 0]
    axis = int(np.argmin(ext)) if orientation == "longitudinal" else int(np.argmax(ext))
    origin = b.mean(axis=1)
    origin[axis] = b[axis, 0] + float(np.clip(position, 0.01, 0.99)) * ext[axis]
    normal = np.eye(3)[axis]
    cut = mesh.internal.clip(normal=normal, origin=origin, crinkle=True)
    if orientation == "cross":
        # nur eine Zellschicht um die Ebene, nur das geschnittene Rohrstück
        layer = mesh.internal.slice(normal=normal, origin=origin)
        if layer.n_points:
            cut = cut.clip(normal=-normal, origin=origin + normal * 1e-9, crinkle=True)
            near = closest_region(cut, layer.center)
            cut = near if near.n_cells else cut
    if color_by == "refine_level":
        colors, n = LEVEL_COLORS, len(LEVEL_COLORS)
    else:
        colors, n = CELL_TYPE_COLORS, len(CELL_TYPE_COLORS)
    # Bei vielen kleinen Zellen verdecken die Kanten die Stufenfarben
    edges = orientation == "cross" or color_by == "cell_type"
    plotter.add_mesh(cut, scalars=color_by, cmap=ListedColormap(colors), clim=(-0.5, n - 0.5),
                     show_edges=edges, edge_color="#333333", line_width=0.5, show_scalar_bar=False)
    if mesh.wall is not None and orientation == "longitudinal":
        plotter.add_mesh(mesh.wall, color="#c9ced4", opacity=0.15, show_scalar_bar=False)
    _view_along(plotter, axis)
    plotter.reset_camera()


# --------------------------------------------------------------------------
# Verlauf entlang der Strömung
# --------------------------------------------------------------------------

@dataclass
class FlowProfile:
    """Mittelwerte über Stromlinien in Abhängigkeit der Weglänge ab Einlass.

    Für jede Stromlinie wird die Bogenlänge s berechnet und die Größen auf
    feste Stützstellen interpoliert; gemittelt wird über alle Stromlinien,
    die eine Stützstelle erreichen (mindestens 30 % der Linien). Damit ist der
    Verlauf für beliebige Geometrien (Bogen, T-Stück) definiert.
    """

    s: np.ndarray              # m, Abschnittsmitte
    p_static: np.ndarray       # Pa
    p_total: np.ndarray        # Pa
    velocity: np.ndarray       # m/s
    temperature: np.ndarray | None
    n_lines: int

    @property
    def total_loss(self) -> float:
        return float(self.p_total[0] - self.p_total[-1])


def flow_profile(data: ResultData, density: float, n_seeds: int = 60, n_bins: int = 40) -> FlowProfile:
    lines = streamlines(data, n_seeds)
    if lines.n_points == 0 or lines.n_cells == 0:
        raise RuntimeError("Keine Stromlinien für den Verlauf")
    pts = np.asarray(lines.points)
    u = np.linalg.norm(np.asarray(lines.point_data["U"]), axis=1)
    p = np.asarray(lines.point_data["p_pa"]) if "p_pa" in lines.point_data else np.zeros(len(pts))
    temp = np.asarray(lines.point_data["T"]) if "T" in lines.point_data else None
    conn = np.asarray(lines.lines)
    i, tracks = 0, []
    while i < len(conn):
        n = int(conn[i])
        idx = conn[i + 1:i + 1 + n]
        i += n + 1
        if n < 3:
            continue
        seg = np.linalg.norm(np.diff(pts[idx], axis=0), axis=1)
        tracks.append((idx, np.concatenate([[0.0], np.cumsum(seg)])))
    if not tracks:
        raise RuntimeError("Keine Stromlinien für den Verlauf")
    s_max = float(np.median([s[-1] for _, s in tracks]))
    centres = np.linspace(0.0, s_max, n_bins + 1)[:-1] + 0.5 * s_max / n_bins
    sums = np.zeros((4, n_bins))
    count = np.zeros(n_bins)
    p_tot = p + 0.5 * density * u**2
    t_any = temp if temp is not None else np.zeros(len(pts))
    for idx, s in tracks:
        keep = centres <= s[-1]          # nur Stützstellen, die diese Stromlinie erreicht
        for row, values in enumerate((p, p_tot, u, t_any)):
            sums[row, keep] += np.interp(centres[keep], s, values[idx])
        count[keep] += 1
    ok = count >= max(3, 0.3 * len(tracks))
    mean = sums[:, ok] / count[ok]
    centres = centres[ok]
    return FlowProfile(centres, mean[0], mean[1], mean[2], mean[3] if temp is not None else None, len(tracks))


def plot_profile(profile: FlowProfile, fig) -> None:
    """Verlauf in eine Matplotlib-Figur zeichnen (Druck oben, Geschwindigkeit/Temperatur unten)."""
    fig.clear()
    ax1 = fig.add_subplot(2, 1, 1)
    ax1.plot(profile.s * 1000, profile.p_total, color="#1f5fa8", lw=2, label="Totaldruck")
    ax1.plot(profile.s * 1000, profile.p_static, color="#7aa6d6", lw=1.5, ls="--", label="statischer Druck")
    ax1.set_ylabel("Druck [Pa]")
    ax1.grid(alpha=0.3)
    ax1.legend(loc="center right", fontsize=8, frameon=True, framealpha=0.9)
    ax1.set_title(f"Mittel über {profile.n_lines} Stromlinien – Totaldruckverlust {profile.total_loss:.4g} Pa",
                  fontsize=9)
    ax2 = fig.add_subplot(2, 1, 2, sharex=ax1)
    ax2.plot(profile.s * 1000, profile.velocity, color="#2e7d32", lw=2)
    ax2.set_ylabel("|U| [m/s]", color="#2e7d32")
    ax2.set_xlabel("Weglänge entlang der Stromlinien ab Einlass [mm]")
    ax2.grid(alpha=0.3)
    if profile.temperature is not None:
        ax3 = ax2.twinx()
        ax3.plot(profile.s * 1000, profile.temperature, color="#c62828", lw=2)
        ax3.set_ylabel("T [°C]", color="#c62828")
    fig.tight_layout()


MESH_VIEW_FILE = "netz_ansicht.foam"
REGION_COLORS = ("#4f8fd6", "#e0703a", "#6bb36b", "#b07ad1", "#d4b03c", "#59b8b8", "#c75a8a", "#8a8a8a")


def load_mesh_regions(mesh_dir: Path, regions: list[str]) -> dict[str, pv.UnstructuredGrid]:
    """Teilnetze einer Mehrbereichs-Vernetzung (``constant/<Bereich>/polyMesh``) als VTK-Gitter."""
    mesh_dir = Path(mesh_dir)
    for r in regions:                       # der Leser erkennt Bereiche an ihren Zeitordnern
        (mesh_dir / "0" / r).mkdir(parents=True, exist_ok=True)
    foam = mesh_dir / MESH_VIEW_FILE
    foam.touch()
    reader = pv.OpenFOAMReader(str(foam))
    names = [n for n in reader.patch_array_names]
    for n in names:
        reader.disable_patch_array(n)
    wanted = [f"/{r}/internalMesh" for r in regions if f"/{r}/internalMesh" in names]
    for n in wanted:
        reader.enable_patch_array(n)
    reader.cell_to_point_creation = False
    data = reader.read()
    out: dict[str, pv.UnstructuredGrid] = {}

    def walk(block, path=""):
        for i in range(block.n_blocks):
            child, key = block[i], block.get_block_name(i) or ""
            if child is None:
                continue
            if isinstance(child, pv.MultiBlock):
                walk(child, f"{path}/{key}")
            elif key == "internalMesh":
                region = path.strip("/").split("/")[-1]
                if region in regions:
                    out[region] = child
    walk(data)
    return out


def mesh_context(surfaces: dict, axis: int, position: float, toward_camera: float = 1.0) -> dict:
    """Äußere Fläche der Bauteile auf der abgewandten Seite eines Netzschnitts (zur Orientierung hinter dem
    Schnitt). ``surfaces``: Bereich → Oberfläche (``extract_surface``); ``toward_camera`` = +1/−1: auf welcher
    Seite der Ebene die Kamera steht – diese Hälfte wird weggelassen."""
    normal = [0.0, 0.0, 0.0]
    normal[axis] = 1.0 if toward_camera >= 0 else -1.0
    origin = [0.0, 0.0, 0.0]
    origin[axis] = position
    out = {}
    for name, surf in surfaces.items():
        try:
            far = surf.clip(normal=normal, origin=origin, invert=True)     # behält die Seite gegen die Normale
        except Exception:  # noqa: BLE001 – Orientierungshilfe, kein Muss
            continue
        if far.n_cells:
            out[name] = far
    return out


def attach_cell_field(grids: dict, mesh_dir: Path, name: str) -> dict:
    """Von checkMesh geschriebenes Zellfeld ``name`` an die Teilnetze hängen (nur Bereiche, deren Zellzahl passt).
    Rückgabe: {Bereich: Gitter mit Feld}; leer, wenn kein Bereich ein passendes Feld hat."""
    from cfd_studio.core.cht_workflow import read_cell_field

    out = {}
    for region, g in grids.items():
        vals = read_cell_field(Path(mesh_dir) / "constant" / region / name)
        if vals is None or len(vals) != g.n_cells:
            continue
        h = g.copy()
        h.cell_data[name] = vals
        out[region] = h
    return out


def mesh_section(grids: dict[str, pv.UnstructuredGrid], axis: int, position: float) -> dict[str, pv.UnstructuredGrid]:
    """Zellen, die eine Ebene senkrecht zur Achse ``axis`` schneiden (ganze Zellen, wie die
    Netzdarstellung in SolidWorks) – je Bereich."""
    normal = [0.0, 0.0, 0.0]
    normal[axis] = 1.0
    origin = [0.0, 0.0, 0.0]
    origin[axis] = position
    out = {}
    for name, g in grids.items():
        try:
            cut = g.slice(normal=normal, origin=origin)
        except Exception:  # noqa: BLE001
            continue
        if cut.n_cells:
            out[name] = cut
    return out
