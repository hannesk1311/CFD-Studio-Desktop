"""Ergebnisparameter wie in SolidWorks Flow Simulation: Punkt-, Flächen- und Volumenparameter, XY-Diagramm.

Ohne Qt. Die Oberfläche reicht einen :class:`Context` herein: die geladenen Bereiche des gezeigten Laufs und die
Flächen des Modells. :func:`compute` wertet daraus ein Objekt der Arten ``PARAMETER_KINDS`` (``features.py``) aus.
Die Objekte liegen mit den Schnitten im Projekt und gelten für jeden Lauf.

Mittelwerte sind nach Zellvolumen bzw. Fläche gewichtet. Auf Wänden der Fluide gelten die Randwerte der Rechnung, auf
Ein- und Auslässen und an Festkörpern die Werte der angrenzenden Zellen."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pyvista as pv

from cfd_studio.core import units
from cfd_studio.postprocessing.features import PARAMETER_KINDS, display_conversion
from cfd_studio.postprocessing.visualization import FIELDS, ResultData

QUANTITIES = ("T", "U_mag", "p_pa", "k", "wallHeatFlux")     # Reihenfolge in Tabellen
INSIDE = tuple(k for k in QUANTITIES if not FIELDS[k].wall_only)    # im Inneren definiert
NEAR = 0.02                    # so weit (Anteil der Modellgröße) darf ein Punkt neben dem Netz liegen


@dataclass
class Region:
    name: str
    data: ResultData


@dataclass
class Area:
    """Fläche des Modells: Schlüssel im Projekt, Text, Bereich, aus dem die Werte kommen, und Werte von
    ``cell_data["face"]``. ``other``: Bereich auf der anderen Seite, für den die Fläche ebenfalls Rand ist.
    ``opening``: Ein- oder Auslass, dort gibt es Volumenstrom und Mischtemperatur."""

    key: str
    label: str
    region: int
    faces: tuple[int, ...]
    other: int | None = None
    opening: bool = False


@dataclass
class Context:
    regions: list[Region]
    areas: list[Area] = field(default_factory=list)
    surface: pv.PolyData | None = None
    factor: float = 1.0          # 2 beim Halbmodell: Summen für das ganze Modell

    @property
    def bounds(self) -> np.ndarray:
        """Gemeinsame Abmessungen als [[x0, x1], [y0, y1], [z0, z1]]."""
        b = np.array([r.data.internal.bounds for r in self.regions]).reshape(-1, 3, 2)
        return np.column_stack([b[:, :, 0].min(axis=0), b[:, :, 1].max(axis=0)])

    @property
    def size(self) -> float:
        b = self.bounds
        return float(np.linalg.norm(b[:, 1] - b[:, 0]))

    def area_at(self, point) -> Area | None:
        """Fläche des Modells, die diesem Punkt am nächsten liegt."""
        if self.surface is None or not self.surface.n_cells:
            return None
        face = int(np.asarray(self.surface.cell_data["face"])[self.surface.find_closest_cell(point)])
        return next((a for a in self.areas if face in a.faces), None)


@dataclass
class Result:
    columns: list[str] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)       # Text, dann Zahlen (None = gibt es hier nicht)
    note: str = ""
    curve: dict | None = None                            # XY-Diagramm: s [m], values, regions, names, label


TABLE = ["Größe", "Min", "Mittel", "Max"]


def label(key: str) -> str:
    info, conv = FIELDS[key], display_conversion(key)
    return f"{info.label.replace(' |U|', '')} [{conv[2] if conv else info.unit}]"


def _shown(key: str, values):
    conv = display_conversion(key)
    return values if conv is None else np.asarray(values) * conv[0] + conv[1]


def _stats(key: str, values: np.ndarray, weights: np.ndarray) -> list:
    v = _shown(key, values)
    return [label(key), float(np.min(v)), float(np.average(v, weights=weights)), float(np.max(v))]


WHOLE = " Summen für das ganze Modell (Halbmodell verdoppelt)."


def _factor(params: dict, ctx: Context) -> float:
    """Faktor für Summen (Fläche, Ströme, Volumen): beim Halbmodell 2, wenn das ganze Modell gewünscht ist."""
    return ctx.factor if params.get("whole", True) else 1.0


# ------------------------------------------------------------------------------------- Punkt
def _probe(regions: list[Region], point: np.ndarray) -> tuple[int, pv.PolyData] | None:
    pt = pv.PolyData(point.reshape(1, 3))
    for i, r in enumerate(regions):
        out = pt.sample(r.data.internal)
        if bool(np.asarray(out["vtkValidPointMask"])[0]):
            return i, out
    return None


def _point(params: dict, ctx: Context) -> Result:
    if not params.get("point"):
        return Result(note="Bitte einen Punkt wählen.")
    p = np.asarray(params["point"], dtype=float)
    hit = _probe(ctx.regions, p)
    if hit is not None:
        i, data = hit
        values, note = {k: float(data[k][0]) for k in INSIDE if k in data.point_data}, "Der Punkt liegt in"
    else:                                   # auf einer Wand angeklickt: Rundung legt ihn knapp neben das Netz
        near = []
        for r in ctx.regions:
            n = int(r.data.internal.find_closest_point(p))
            near.append((float(np.linalg.norm(np.asarray(r.data.internal.points[n]) - p)), n))
        i = int(np.argmin([d for d, _n in near]))
        dist, n = near[i]
        if dist > NEAR * ctx.size:
            return Result(note="Der Punkt liegt außerhalb der gerechneten Bereiche.")
        pd = ctx.regions[i].data.internal.point_data
        values = {k: float(pd[k][n]) for k in INSIDE if k in pd}
        note = f"Werte vom nächsten Netzpunkt ({dist * 1000:.2g} mm entfernt) in"
    return Result(["Größe", "Wert"], [[label(k), float(_shown(k, v))] for k, v in values.items()],
                  f"{note} „{ctx.regions[i].name}“.")


# ----------------------------------------------------------------------------------- Volumen
def _cell_volumes(data: ResultData) -> np.ndarray:
    cached = getattr(data, "_cell_volumes", None)
    if cached is None:
        sized = data.internal.compute_cell_sizes(length=False, area=False, volume=True)
        cached = data._cell_volumes = np.abs(np.asarray(sized["Volume"], dtype=float))
    return cached


def _cell_values(mesh, key: str) -> np.ndarray | None:
    if key in mesh.cell_data:
        return np.asarray(mesh.cell_data[key], dtype=float)
    if key in mesh.point_data:
        only = pv.wrap(mesh).copy(deep=False)
        only.clear_data()
        only.point_data[key] = mesh.point_data[key]
        return np.asarray(only.point_data_to_cell_data().cell_data[key], dtype=float)
    return None


def _volume(params: dict, ctx: Context) -> Result:
    name = params.get("region") or ""
    regions = [r for r in ctx.regions if not name or r.name == name]
    if not regions:
        return Result(note=f"Den Bereich „{name}“ gibt es in diesem Lauf nicht mehr.")
    volumes = [_cell_volumes(r.data) for r in regions]
    rows = []
    for key in INSIDE:
        parts = [(v, w) for r, w in zip(regions, volumes) if (v := _cell_values(r.data.internal, key)) is not None]
        if parts:
            rows.append(_stats(key, np.concatenate([v for v, _w in parts]), np.concatenate([w for _v, w in parts])))
    factor = _factor(params, ctx)
    rows.append(["Volumen [Liter]", None, factor * 1000.0 * float(sum(v.sum() for v in volumes)), None])
    return Result(list(TABLE), rows, "Mittelwerte nach Zellvolumen gewichtet, Min und Max sind Zellwerte. Wandwerte zeigt der "
                  "Oberflächenparameter." + (WHOLE if factor != 1.0 else ""))


# ------------------------------------------------------------------------------------- Fläche
def _boundary(data: ResultData) -> dict:
    """Randflächen des Bereichs: Mittelpunkte, Flächen und Werte; auf Wänden die Randwerte der Rechnung."""
    cached = getattr(data, "_boundary_faces", None)
    if cached is not None:
        return cached
    from scipy.spatial import cKDTree

    surf = data.internal.extract_surface(algorithm="dataset_surface")
    centres = np.asarray(surf.cell_centers().points, dtype=float)
    area = np.abs(np.asarray(surf.compute_cell_sizes(length=False, volume=False)["Area"], dtype=float))
    values = {k: v.copy() for k in INSIDE if (v := _cell_values(surf, k)) is not None}
    wall = np.full(len(centres), -1)                        # Nummer der Wandfläche, −1 = Öffnung oder Symmetrie
    if data.wall is not None and data.wall.n_cells:
        dist, idx = cKDTree(np.asarray(data.wall.cell_centers().points)).query(centres)
        on_wall = dist < 1e-3 * np.sqrt(area) + 1e-9
        wall[on_wall] = idx[on_wall]
        for key in QUANTITIES:
            w = _cell_values(data.wall, key)
            if w is None and key == "U_mag" and "U" in data.wall.cell_data:       # Haftbedingung: 0
                w = np.linalg.norm(np.asarray(data.wall.cell_data["U"], dtype=float), axis=1)
            if w is None:
                continue
            v = values.setdefault(key, np.full(len(centres), np.nan))
            v[on_wall] = w[idx[on_wall]]
    flux = through = None                                   # Volumenstrom je Randfläche, + nach außen
    if "U" in surf.cell_data:
        normals = surf.compute_normals(cell_normals=True, point_normals=False, consistent_normals=False,
                                       auto_orient_normals=False, split_vertices=False)["Normals"]
        u = np.asarray(surf.cell_data["U"], dtype=float)
        flux = np.einsum("ij,ij->i", u, np.asarray(normals)) * area
        through = np.linalg.norm(u, axis=1) * area
    data._boundary_faces = {"centres": centres, "area": area, "values": values, "flux": flux,
                            "through": through, "surface": surf, "wall": wall}
    return data._boundary_faces


def _on_faces(centres: np.ndarray, area: np.ndarray, surface: pv.PolyData, faces: set[int], own: set[int]) -> np.ndarray:
    """Nummern der Randflächen, deren nächste Modellfläche gewählt ist. ``own``: alle Flächen, die den Bereich
    begrenzen; fehlt eine, landen ihre Randflächen bei der nächstbesten. Weiter als eine Netzfläche zählt nicht."""
    tags = np.asarray(surface.cell_data["face"])
    chosen = surface.extract_cells(np.isin(tags, list(faces)))
    margin = 2.0 * float(np.sqrt(area.max())) if len(area) else 0.0
    lo, hi = np.array(chosen.bounds[::2]) - margin, np.array(chosen.bounds[1::2]) + margin
    cand = np.flatnonzero(((centres >= lo) & (centres <= hi)).all(axis=1))
    if not len(cand):
        return cand
    ids = np.flatnonzero(np.isin(tags, list(own)))
    near = surface.extract_cells(ids)                       # Reihenfolge der Zellen bleibt erhalten
    hit, foot = near.find_closest_cell(centres[cand], return_closest_point=True)
    dist = np.linalg.norm(np.atleast_2d(foot) - centres[cand], axis=1)
    return cand[np.isin(tags[ids[np.atleast_1d(hit)]], list(faces)) & (dist <= np.sqrt(area[cand]))]


def _through(flux: np.ndarray, temperature: np.ndarray, factor: float = 1.0) -> list[list]:
    """Volumenstrom durch Ein- und Auslässe und die damit gewichtete Temperatur (Mischtemperatur). Ein- und
    Auslass zusammen heben sich auf, dann gibt es keine."""
    unit, total = units.current().volume_flow, float(flux.sum())
    rows = [[f"Volumenstrom [{unit}]", None, factor * abs(total) / units.VOLUME_FLOW[unit], None]]
    if abs(total) > 0.05 * float(np.abs(flux).sum()):
        mixed = float(_shown("T", np.dot(flux, temperature) / total))
        rows.insert(0, [label("T").replace("Temperatur", "Mischtemperatur"), None, mixed, None])
    return rows


def _selected(ctx: Context, i: int, chosen: list[Area]) -> tuple[dict, np.ndarray]:
    """Randflächen des Bereichs ``i`` und die Nummern derer, die auf den gewählten Flächen liegen."""
    b = _boundary(ctx.regions[i].data)
    faces = {f for a in chosen if a.region == i for f in a.faces}
    own = {f for a in ctx.areas if i in (a.region, a.other) for f in a.faces}
    return b, _on_faces(b["centres"], b["area"], ctx.surface, faces, own)


def area_problem(keys: list[str], ctx: Context | None, fluid: bool = False) -> str:
    """Warum sich die gewählten Flächen nicht nutzen lassen; leer, wenn alles passt. ``fluid``: Es muss an
    mindestens einer davon ein Fluid geben (Stromlinien)."""
    if not keys:
        return "keine Fläche gewählt"
    if ctx is None or ctx.surface is None or not any(a.key in keys for a in ctx.areas):
        return "die gewählten Flächen gibt es in diesem Modell nicht"
    if fluid and all(ctx.regions[a.region].data.solid for a in ctx.areas if a.key in keys):
        return "an den gewählten Flächen ist kein Fluid"
    return ""


def area_meshes(data: ResultData, keys: list[str], ctx: Context) -> list[pv.PolyData]:
    """Oberflächennetz von ``data`` auf den gewählten Flächen: Wände mit den Randwerten der Rechnung, Öffnungen
    mit den Werten der Zellen dahinter. Leer, wenn keine der Flächen zu diesem Bereich gehört."""
    i = next((n for n, r in enumerate(ctx.regions) if r.data is data), None)
    chosen = [a for a in ctx.areas if a.key in keys and a.region == i]
    if not chosen:
        return []
    b, idx = _selected(ctx, i, chosen)
    wall = b["wall"][idx]
    out = []
    for mesh, cells in ((data.wall, np.unique(wall[wall >= 0])), (b["surface"], idx[wall < 0])):
        if len(cells):
            out.append(mesh.extract_cells(cells).extract_surface(algorithm="dataset_surface"))
    return out


def _area(params: dict, ctx: Context) -> Result:
    keys = params.get("areas") or []
    if not keys:
        return Result(note="Bitte mindestens eine Fläche wählen.")
    chosen = [a for a in ctx.areas if a.key in keys]
    if not chosen or ctx.surface is None:
        return Result(note="Die gewählten Flächen gibt es im Modell nicht mehr.")
    parts, flux = [], []
    for i in sorted({a.region for a in chosen}):
        b, idx = _selected(ctx, i, chosen)
        if len(idx):
            parts.append((b["area"][idx], {k: v[idx] for k, v in b["values"].items()}))
            flux.append(b["flux"][idx] if b["flux"] is not None else None)
    if not parts:
        return Result(note="An den gewählten Flächen liegt kein Netz.")
    area = np.concatenate([a for a, _v in parts])
    # die Symmetriefläche selbst gibt es im ganzen Modell nicht zweimal
    plane = [a for a in chosen if a.key.endswith("__symmetrie")]
    factor = 1.0 if len(plane) == len(chosen) else _factor(params, ctx)
    single = 0.0
    for i in sorted({a.region for a in plane}):
        b, idx = _selected(ctx, i, plane)
        single += float(b["area"][idx].sum())
    rows = [["Fläche [cm²]", None, 1e4 * (factor * float(area.sum()) - (factor - 1.0) * single), None]]
    for key in QUANTITIES:
        v = np.concatenate([p.get(key, np.full(len(a), np.nan)) for a, p in parts])
        ok = np.isfinite(v)
        if not ok.any():
            continue
        rows.append(_stats(key, v[ok], area[ok]))
        if key == "T" and all(a.opening for a in chosen) and all(f is not None for f in flux):
            rows += _through(np.concatenate(flux), v, factor)
        if key == "wallHeatFlux":
            rows.append(["Wärmestrom [W]", None, factor * float(np.sum(v[ok] * area[ok])), None])
    missing = len(keys) - len({a.key for a in chosen})
    note = "Mittelwerte nach Fläche gewichtet. Wärmestrom: Summe über die Fläche, + ins Fluid."
    note += WHOLE if factor != 1.0 else ""
    return Result(list(TABLE), rows, note + (f" {missing} gewählte Flächen gibt es nicht mehr." if missing else ""))


# -------------------------------------------------------------------------------- XY-Diagramm
def _line(params: dict, ctx: Context, n: int = 400) -> Result:
    from cfd_studio.postprocessing.cht_results import sample_line

    a, b, key = params.get("start"), params.get("end"), params.get("quantity") or "T"
    if not a or not b or np.allclose(a, b):
        return Result(note="Bitte Anfang und Ende der Linie wählen.")
    datas = [r.data for r in ctx.regions]
    if key not in FIELDS or not any(key in d.internal.point_data for d in datas):
        return Result(note="Diese Größe ist in diesem Lauf nicht vorhanden.")
    s = sample_line(datas, a, b, n, (key,))
    v = np.asarray(_shown(key, s[key]), dtype=float)
    ok = np.isfinite(v)
    if not ok.any():
        return Result(note="Die Linie liegt außerhalb der Bereiche mit dieser Größe.")
    names = [r.name for r in ctx.regions]
    hit = [names[i] for i in dict.fromkeys(s["region"].tolist()) if i >= 0]
    return Result(list(TABLE), [[label(key), float(v[ok].min()), float(v[ok].mean()), float(v[ok].max())]],
                  "Bereiche entlang der Linie: " + ", ".join(hit) + ".",
                  {"s": s["s"], "values": v, "regions": s["region"], "names": names, "label": label(key)})


COLORS = ("#fde0d9", "#dbeafd", "#e6e6e6", "#efe3f7", "#e3f5e1", "#fff3cd")


def plot(curve: dict, fig, title: str = "") -> None:
    """XY-Diagramm: Größe über der Lauflänge, durchlaufene Bereiche farbig hinterlegt."""
    fig.clear()
    ax = fig.add_subplot(111)
    s, reg = curve["s"] * 1000, curve["regions"]
    ax.plot(s, curve["values"], color="#1f5fa8", lw=1.8)
    ax.set_xlabel("Lauflänge [mm]")
    ax.set_ylabel(curve["label"])
    ax.set_xlim(s[0], s[-1])
    ax.grid(True, alpha=0.3)
    cuts = [0, *(np.flatnonzero(np.diff(reg)) + 1), len(reg)]
    seen = set()
    for a, b in zip(cuts[:-1], cuts[1:]):
        if reg[a] >= 0:
            name = curve["names"][reg[a]]
            ax.axvspan(s[a], s[min(b, len(s) - 1)], color=COLORS[reg[a] % len(COLORS)], alpha=0.7, lw=0,
                       label=None if name in seen else name)
            seen.add(name)
    if len(seen) > 1:
        ax.legend(fontsize=7, loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=4, frameon=False)
    if title:
        fig.suptitle(title, fontsize=10)
    fig.tight_layout()


# --------------------------------------------------------------------------------- Auswertung
def compute(feature, ctx: Context) -> Result:
    """Werte eines Ergebnisparameters im gezeigten Lauf."""
    if not ctx.regions:
        return Result(note="Werte erscheinen, sobald ein Lauf geladen ist.")
    return {"point": _point, "volume": _volume, "area": _area, "xy": _line}[feature.kind](feature.params, ctx)


def export(path: Path, feature, result: Result) -> Path:
    """Als CSV: beim XY-Diagramm die Kurve, sonst die Tabelle."""
    from cfd_studio.postprocessing.cht_results import export_csv

    def cell(x) -> str:
        return "" if x is None or not np.isfinite(x) else f"{x:.6g}".replace(".", ",")

    if result.curve is not None:
        c = result.curve
        rows = [(cell(1000 * s), cell(v), c["names"][r] if r >= 0 else "")
                for s, v, r in zip(c["s"], c["values"], c["regions"])]
        return export_csv(path, rows, ("Lauflänge [mm]", c["label"], "Bereich"))
    return export_csv(path, [(r[0], *map(cell, r[1:])) for r in result.rows], tuple(result.columns))


def report_rows(features: list, ctx: Context | None) -> list[list[str]]:
    """Alle Ergebnisparameter als Tabelle für den Bericht, mit Kopfzeile (leer ohne Parameter)."""
    out = []
    for f in features:
        if f.kind in PARAMETER_KINDS and ctx is not None:
            for name, *numbers in compute(f, ctx).rows:
                lo, mean, hi = numbers if len(numbers) == 3 else (None, numbers[0], None)
                out.append([f.name, name] + ["" if x is None else f"{x:.5g}".replace(".", ",") for x in (lo, mean, hi)])
    return [["Parameter", "Größe", "Min", "Mittel / Wert", "Max"], *out] if out else []


def default_point(ctx: Context) -> list[float]:
    """Vorschlag: Mitte der Zelle, die der Modellmitte am nächsten liegt (erster Bereich)."""
    centres = np.asarray(ctx.regions[0].data.internal.cell_centers().points)
    i = int(np.argmin(np.linalg.norm(centres - ctx.bounds.mean(axis=1), axis=1)))
    return [float(x) for x in centres[i]]


def default_line(ctx: Context) -> tuple[list[float], list[float]]:
    """Vorschlag: durch :func:`default_point` quer durch das Modell, soweit dort Netz liegt. Richtung ist die mittlere
    Ausdehnung, denn sie liegt im Längsschnitt und ist dort zu sehen."""
    from cfd_studio.postprocessing.cht_results import sample_line

    b, a = ctx.bounds, default_point(ctx)
    ax = int(np.argsort(b[:, 1] - b[:, 0])[1])
    e = list(a)
    a[ax], e[ax] = float(b[ax, 0]), float(b[ax, 1])
    inside = np.flatnonzero(sample_line([r.data for r in ctx.regions], a, e)["region"] >= 0)
    if len(inside) > 1:
        t = np.linspace(a[ax], e[ax], 400)
        a[ax], e[ax] = float(t[inside[0]]), float(t[inside[-1]])
    return a, e


def marker(feature, ctx: Context | None):
    """(Netz, Darstellung) zum Einzeichnen in der Grafik oder ``None``."""
    p = feature.params
    if feature.kind == "point" and p.get("point") and ctx is not None and ctx.regions:
        return pv.Sphere(radius=0.008 * ctx.size, center=p["point"]), {"color": "#d6336c"}
    if feature.kind == "xy" and p.get("start") and p.get("end"):
        return pv.Line(p["start"], p["end"]), {"color": "#d6336c", "line_width": 4}
    if feature.kind == "area" and p.get("areas") and ctx is not None and ctx.surface is not None:
        faces = [f for a in ctx.areas if a.key in p["areas"] for f in a.faces]
        if faces:
            cells = ctx.surface.extract_cells(np.isin(np.asarray(ctx.surface.cell_data["face"]), faces))
            cells.clear_data()
            return cells, {"color": "#ffd400", "opacity": 0.55}
    return None


# ------------------------------------------------------------------------- Flächen der Baugruppe
def assembly_areas(names: list[str], geo, setup, zones: list[str]) -> list[Area]:
    """Flächen der zerlegten Baugruppe mit lesbarem Namen. ``names``: Patchnamen in der Reihenfolge von
    ``cell_data["face"]``, ``zones``: Bereiche des Laufs in Ladereihenfolge. Zwischen Fluid und Bauteil gilt die
    Fluidseite, zwischen zwei Bauteilen das erste."""
    openings = {o.patch: o.name for f in geo.fluids for o in f.openings}
    fluids = {f.key: f.name for f in setup.fluids}
    bodies = {b.key: b.name for b in geo.bodies}
    out = []
    for i, patch in enumerate(names):
        a, _sep, b = patch.partition("__")
        if a not in fluids and b in fluids:
            a, b = b, a
        sides = [zones.index(z) if (z := setup.zone_of(k)) in zones else None for k in (a, b)]
        if sides[0] is None and sides[1] is not None:          # diese Seite ist nicht geladen: Werte der anderen
            a, b, sides = b, a, sides[::-1]
        if sides[0] is None:
            continue
        own, other = fluids.get(a) or bodies.get(a, a), fluids.get(b) or bodies.get(b)
        if patch in openings:
            text = f"{own}: Öffnung {openings[patch]}"
        elif b == "aussen":
            text = f"{own}: Außenfläche"
        elif b == "symmetrie":
            text = f"{own}: Symmetrieebene"
        elif other:
            text = f"{own}: Wand zu {other}" if a in fluids else f"{own}: Kontakt zu {other}"
        else:
            text = f"{own}: {b}"
        out.append(Area(patch, text, sides[0], (i,), sides[1], patch in openings))
    return out


__all__ = ["Area", "Context", "Region", "Result", "assembly_areas", "compute", "default_line", "default_point", "export",
           "label", "marker", "plot", "report_rows"]
