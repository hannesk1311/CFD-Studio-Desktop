"""Ergebnis-Darstellungen als einzelne, frei einfügbare Objekte (wie die
„Results“-Features in SolidWorks Flow Simulation).

Jedes Objekt hat einen Namen, eine Sichtbarkeit und eigene Einstellungen und
wird im Projekt gespeichert. Alle sichtbaren Objekte werden gemeinsam in
einer 3D-Szene gezeichnet; dieselbe Größe hat in allen Objekten dieselbe
Farbskala.

Arten:

* ``cut`` – Schnittdarstellung: Ebene (längs, quer zur Strömung oder
  senkrecht zu x/y/z) mit Konturen, Isolinien, Vektoren, Stromlinien und Vernetzung (``LAYERS``).
* ``surface`` – Oberflächendarstellung auf den Wänden, mit denselben Anzeigen (Strömung neben der Wand).
* ``iso`` – Isofläche einer Größe bei festem Wert.
* ``trajectories`` – Stromlinien ab dem Einlass, ab gewählten Flächen, Koordinaten oder entlang einer Linie.

Auswertungen (``PARAMETER_KINDS``) liegen in derselben Liste, zeichnen aber nur
eine Markierung; die Werte liefert ``parameters.py``:

* ``xy`` – Diagramm einer Größe entlang einer Linie.
* ``point``, ``area``, ``volume`` – Werte an einem Punkt, auf Flächen, in einem Bereich.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np

from cfd_studio.postprocessing import crop

KINDS = {
    "cut": "Schnittdarstellung",
    "surface": "Oberflächendarstellung",
    "iso": "Isofläche",
    "trajectories": "Stromlinien",
    "xy": "XY-Diagramm",
    "point": "Punktparameter",
    "area": "Oberflächenparameter",
    "volume": "Volumenparameter",
}
DEFAULT_LEVELS = 20           # Farbstufen einer neu eingefügten Darstellung
OUTLINE = "outline_"          # Namen der durchscheinenden Modellhülle in der Szene
PARAMETER_KINDS = ("xy", "point", "area", "volume")
GROUP_LABELS = {
    "cut": "Schnittdarstellungen",
    "surface": "Oberflächendarstellungen",
    "iso": "Isoflächen",
    "trajectories": "Stromlinien",
    "xy": "XY-Darstellungen",
    "point": "Punktparameter",
    "area": "Oberflächenparameter",
    "volume": "Volumenparameter",
}
CUT_ORIENTATIONS = {
    "long": "Längsschnitt (Mittelebene)",
    "flow": "Quer zur Strömung",
    "z": "Ebene vorne (XY, ⟂ z)",            # Bezugsebenen durch den Ursprung, Namen wie in SolidWorks
    "y": "Ebene oben (XZ, ⟂ y)",
    "x": "Ebene rechts (YZ, ⟂ x)",
    "face": "Auf Fläche (mit Versatz)",
}
CUT_DISPLAYS = {"contours": "Konturen", "vectors": "Vektoren", "both": "Konturen und Vektoren"}      # alte Projekte
LAYERS = {"contours": "Konturen", "isolines": "Isolinien", "vectors": "Vektoren", "streamlines": "Stromlinien",
          "mesh": "Vernetzung"}

DIRECTIONS = {"both": "Vor und zurück", "forward": "Vorwärts (stromab)", "backward": "Rückwärts (stromauf)"}
# Reihenfolge wie in Flow. „Linien mit Pfeilen“ wird als ``style="lines"`` mit ``arrows`` gespeichert.
PATH_STYLES = {"tubes": "Rohre", "lines": "Linien", "lines_arrows": "Linien mit Pfeilen", "bands": "Bänder",
               "spheres": "Kugeln", "arrows": "Pfeile", "flat_arrows": "Pfeile (flach)"}
MARKER_STYLES = ("spheres", "arrows", "flat_arrows")        # Zeichen entlang der Bahn statt der Bahn selbst


def layers(params: dict) -> tuple[str, ...]:
    """Gezeigte Ebenen einer Darstellung; Projekte ohne ``layers`` haben nur ``display``."""
    chosen = params.get("layers")
    if chosen is None:
        return {"vectors": ("vectors",), "both": ("contours", "vectors")}.get(params.get("display"), ("contours",))
    return tuple(k for k in LAYERS if k in chosen)


def set_layers(params: dict, chosen) -> None:
    """Ebenen setzen. ``display`` bleibt dabei gültig, damit ältere Programmstände das Projekt öffnen können."""
    params["layers"] = [k for k in LAYERS if k in chosen]
    if "display" in params:
        vectors = "vectors" in params["layers"]
        params["display"] = ("both" if "contours" in params["layers"] else "vectors") if vectors else "contours"


def _default_params(kind: str) -> dict:
    # Oberfläche: "areas" = Schlüssel der gewählten Flächen, None = alle Wände
    # Längen in m, Geschwindigkeiten in m/s; None bei „vector_…“ = automatisch
    # gemeinsam: "clim" = feste Farbskala [min, max] oder None, "levels" = Farbstufen (0 = stufenlos),
    # "crop" = Bereichsausschnitt (siehe ``crop.py``), "own_scales" = je Fluidbereich eine eigene Farbskala
    if kind == "cut":
        # "face": Ebene durch face_origin mit face_normal (ins Gebiet), um "offset" (m) verschoben
        return {"orientation": "long", "position": 0.5, "face_origin": None, "face_normal": None, "offset": 0.0,
                "field": "U_mag", "display": "contours", "layers": None, "iso_count": 10, "vector_spacing": None, "vector_min": None, "vector_max": None,
                "stream_count": None, "clim": None, "levels": 0, "crop": None,
                # "region": nur diesen Bereich schneiden ("" = alle)
                "region": "", "own_scales": False,
                # „3D-Profil“: die Ebene nach der Größe auslenken (nur Anzeige); Höhe in m, None = automatisch
                "profile": False, "profile_height": None}
    if kind == "surface":
        # Vektoren und Stromlinien zeigen die Strömung direkt neben der Fläche (siehe ``surface_flow.py``)
        return {"field": "p_pa", "opacity": 1.0, "areas": None, "layers": None, "iso_count": 10, "vector_spacing": None,
                "vector_min": None, "vector_max": None, "stream_count": None, "clim": None, "levels": 0, "crop": None,
                "own_scales": False}
    if kind == "iso":
        # "value2" = zweite Fläche, "color_field" = Farbe nach dieser Größe (None = einfarbig), "grid" = Gitterlinien
        return {"field": "U_mag", "value": None, "value2": None, "color_field": None, "grid": False, "opacity": 0.8}
    if kind == "trajectories":
        # "areas" = Startflächen (None = Einlass, dann immer stromab), "direction" nur für gewählte Flächen
        # "max_length" (m, None = automatisch), "max_time" (s, None = keine Grenze), "color": feste Farbe statt
        # nach der Größe, "width" (m, None = automatisch): Dicke der Rohre, Breite der Bänder und Zeichen
        # "source": Startpunkte auf Flächen ("faces", auch „Ab Einlass“), aus "points" [[x, y, z], …] oder entlang
        # "line" [Anfang, Ende]; "spacing" (m) statt "count", "mesh_based": einer je Netzfläche
        return {"field": "U_mag", "count": 60, "areas": None, "direction": "both", "style": "tubes",
                "arrows": False, "max_length": None, "max_time": None, "width": None, "color": None, "clim": None,
                "levels": 0, "crop": None, "source": "faces", "points": [], "line": None, "spacing": None,
                "mesh_based": False, "opacity": 1.0, "own_scales": False}
    # Auswertungen: Orte in m, None = noch nicht gewählt. Kein „field“, sonst bekäme die Größe eine Farbskala
    if kind == "xy":
        return {"quantity": "T", "start": None, "end": None}
    if kind == "point":
        return {"point": None}
    if kind == "area":
        return {"areas": []}
    if kind == "volume":
        return {"region": ""}                    # leer = alle Bereiche
    raise ValueError(f"Unbekannte Darstellungsart '{kind}'")


@dataclass
class ResultFeature:
    kind: str
    name: str
    visible: bool = True
    params: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"Unbekannte Darstellungsart '{self.kind}'")
        self.params = {**_default_params(self.kind), **(self.params or {})}

    def describe(self) -> str:
        from cfd_studio.postprocessing.visualization import FIELDS

        p = self.params

        def place(xyz) -> str:
            return "(" + "; ".join(f"{1000 * x:.1f}".replace(".", ",") for x in xyz) + ") mm" if xyz else "offen"

        if self.kind == "point":
            return f"Punkt {place(p['point'])}"
        if self.kind == "xy":
            return f"Linie {place(p['start'])} bis {place(p['end'])}"
        if self.kind == "area":
            return f"{len(p['areas'])} Flächen" if len(p["areas"]) != 1 else "1 Fläche"
        if self.kind == "volume":
            return p["region"] or "alle Bereiche"
        f = FIELDS.get(p.get("field", ""))
        label = f.label.replace(" |U|", "") if f else p.get("field", "")
        if self.kind == "cut":
            relief = ", 3D-Profil" if p.get("profile") else ""
            region = f", nur {p['region']}" if p.get("region") else ""
            return f"{CUT_ORIENTATIONS[p['orientation']]}, {_layer_text(p)}, {label}{relief}{region}"
        if self.kind == "iso":
            unit = f.unit if f else ""
            values = " und ".join(f"{v:.4g} {unit}" for v in (p.get("value"), p.get("value2")) if v is not None)
            color = FIELDS.get(p.get("color_field") or "")
            return (f"{label} = {values}" if values else label) + (f", Farbe {color.label.replace(' |U|', '')}"
                                                                   if color else "")
        if self.kind == "trajectories":
            return f"{_seed_text(p)}, Farbe {label}"
        if self.kind == "surface":
            what = _layer_text(p) if layers(p) != ("contours",) else ""
            return ", ".join(filter(None, [_area_text(p["areas"]), what, label]))
        return label

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ResultFeature":
        return cls(data["kind"], data["name"], bool(data.get("visible", True)), dict(data.get("params", {})))


def _layer_text(params: dict) -> str:
    shown = [LAYERS[k] for k in layers(params)]
    return " und ".join(filter(None, [", ".join(shown[:-1]), shown[-1]])) if shown else "nur Ebene"


def _area_text(areas: list | None) -> str:
    return "" if areas is None else "1 Fläche" if len(areas) == 1 else f"{len(areas)} Flächen"


def new_feature(kind: str, existing: list[ResultFeature]) -> ResultFeature:
    """Neues Objekt mit fortlaufendem Namen („Schnittdarstellung 2“)."""
    n = 1 + sum(1 for f in existing if f.kind == kind)
    names = {f.name for f in existing}
    while f"{KINDS[kind]} {n}" in names:
        n += 1
    feature = ResultFeature(kind, f"{KINDS[kind]} {n}")
    if "levels" in feature.params:
        feature.params["levels"] = DEFAULT_LEVELS              # wie Flow; alte Projekte bleiben stufenlos
    if "own_scales" in feature.params:
        feature.params["own_scales"] = True                    # alte Projekte behalten die gemeinsame Skala
    return feature


def default_features() -> list[ResultFeature]:
    """Startausstattung, wenn ein Projekt noch keine Darstellungen hat."""
    return [ResultFeature("cut", "Schnittdarstellung 1", params={"own_scales": True})]


def shown_field(feat: ResultFeature) -> str | None:
    """Größe, nach der eine Darstellung gefärbt ist; None, wenn sie keine Farbskala hat."""
    return feat.params.get("color_field" if feat.kind == "iso" else "field")


def change_shown_field(features: list[ResultFeature], old: str | None, new: str) -> None:
    """Farbskala von ``old`` auf ``new`` umstellen, bei allen sichtbaren Darstellungen, die ``old`` zeigen."""
    for f in features:
        if f.visible and old is not None and shown_field(f) == old:
            f.params["color_field" if f.kind == "iso" else "field"] = new
            if f.params.get("clim"):                   # die feste Skala galt für die alte Größe
                f.params["clim"] = None


# --------------------------------------------------------------------------
# Zeichnen
# --------------------------------------------------------------------------

def bar_title(key: str, region: str = "") -> str:
    """Titel der Farbskala: Größe, bei eigener Skala der Fluidbereich, und Einheit der Anzeige."""
    from cfd_studio.postprocessing.visualization import FIELDS

    conv = display_conversion(key)
    name = " ".join(filter(None, [FIELDS[key].label.replace(" |U|", ""), region]))
    return f"{name} [{conv[2] if conv else FIELDS[key].unit}]"


def field_ranges(data, features: list[ResultFeature]) -> dict[str, tuple[float, float]]:
    """Einheitliche Farbskala je Größe über alle Fluidbereiche (Zellwerte des
    Fluids, für Wandgrößen die Wand). ``data``: ein Ergebnis oder eine Liste."""
    from cfd_studio.postprocessing.visualization import FIELDS

    datasets = data if isinstance(data, (list, tuple)) else [data]
    out = {}
    for feat in features:      # feste Skalen haben Vorrang (erste Darstellung mit fester Skala je Größe)
        key, clim = feat.params.get("field"), feat.params.get("clim")
        if feat.visible and key and clim and key not in out and float(clim[1]) > float(clim[0]):
            out[key] = (float(clim[0]), float(clim[1]))
    wanted = [k for f in features if f.visible for k in (f.params.get("field"), f.params.get("color_field")) if k]
    for key in dict.fromkeys(wanted):
        if key in out:
            continue
        info = FIELDS.get(key)
        lo, hi = np.inf, -np.inf
        for d in datasets:
            getattr(d, "ensure", lambda _k: None)(key)          # abgeleitete Größe erst rechnen
            src = d.wall if (info is not None and info.wall_only and d.wall is not None) else d.internal
            arr = src.cell_data[key] if key in src.cell_data else src.point_data.get(key)
            if arr is None or len(arr) == 0:
                continue
            lo, hi = min(lo, float(np.min(arr))), max(hi, float(np.max(arr)))
        if np.isfinite(lo):
            out[key] = (lo, hi if hi > lo else lo + 1e-12)
    return out


OTHER_CMAPS = ("viridis", "cividis", "plasma")       # eigene Skala: weitere Fluide neben dem Hauptfluid


def region_names(datasets, context=None) -> list[str]:
    """Name je Bereich, eindeutig und nie leer."""
    names: list[str] = []
    for i, d in enumerate(datasets):
        known = next((r.name for r in getattr(context, "regions", None) or () if r.data is d), "")
        name = known or getattr(d, "region", "") or f"Bereich {i + 1}"
        names.append(name if name not in names else f"{name} ({i + 1})")
    return names


def own_scales(datasets, names: list[str], key: str, features: list[ResultFeature]) -> dict[int, tuple] | None:
    """Eigene Farbskala je Fluid: Nummer des Bereichs → (Fluid, Farbverlauf, Wertebereich). Das Fluid mit der
    größten Spanne behält den Farbverlauf der Größe und teilt seine Skala mit den Festkörpern. None: weniger als
    zwei Fluide haben die Größe, dann gibt es nur die gemeinsame Skala."""
    from cfd_studio.postprocessing.visualization import FIELDS

    plain = ResultFeature("cut", "", params={"field": key})
    spans = {}
    for i, d in enumerate(datasets):
        rng = field_ranges(d, [plain]).get(key)
        if rng is not None:
            spans[i] = rng
    fluids = [i for i in spans if not getattr(datasets[i], "solid", False)]
    if len(fluids) < 2:
        return None
    main = max(fluids, key=lambda i: spans[i][1] - spans[i][0])
    others = [i for i in fluids if i != main]
    out = {}
    for i in [main] + others:
        members = [i] + ([j for j in spans if j not in fluids] if i == main else [])
        fixed = next((f.params["clim"] for f in features
                      if f.params.get("own_scales") and f.params.get("field") == key and f.params.get("clim")
                      and f.params.get("region") in (None, "", names[i])
                      and float(f.params["clim"][1]) > float(f.params["clim"][0])), None)
        span = (tuple(float(v) for v in fixed) if fixed
                else (min(spans[j][0] for j in members), max(spans[j][1] for j in members)))
        cmap = FIELDS[key].cmap if i == main else OTHER_CMAPS[others.index(i) % len(OTHER_CMAPS)]
        out.update({j: (names[i], cmap, span) for j in members})
    return out


def common_bounds(datasets) -> tuple[float, ...]:
    """Gemeinsame Abmessungen aller Bereiche: (xmin, xmax, ymin, …) in m."""
    b = np.array([d.internal.bounds for d in datasets]).reshape(len(datasets), 3, 2)
    return tuple(float(x) for x in np.column_stack([b[:, :, 0].min(axis=0), b[:, :, 1].max(axis=0)]).ravel())


def cut_axis(orientation: str, bounds) -> tuple[int, float, float] | None:
    """Achse einer Schnittebene und ihr Bereich (m): 0 % … 100 % der Lage. None: Lage folgt dem Strömungsweg
    oder einer Fläche."""
    if orientation in ("flow", "face") or bounds is None:
        return None
    b = np.array(bounds, dtype=float).reshape(3, 2)
    axis = int(np.argmin(b[:, 1] - b[:, 0])) if orientation == "long" else "xyz".index(orientation)
    return axis, float(b[axis, 0]), float(b[axis, 1])


def _plane(data, orientation: str, position: float, bounds=None):
    """Ursprung und Normale der Schnittebene (``bounds``: gemeinsame Abmessungen aller Bereiche)."""
    from cfd_studio.postprocessing.visualization import section_frame

    b = np.array(bounds if bounds is not None else data.internal.bounds).reshape(3, 2)
    lo, hi = b[:, 0], b[:, 1]
    pos = float(np.clip(position, 0.0, 1.0))
    if orientation == "flow":
        frame = section_frame(data, float(np.clip(pos, 0.01, 0.99)))
        if frame is not None:
            return frame
        orientation = "long"
    if orientation == "long":
        small = cut_axis("long", b)[0]
        origin = (lo + hi) / 2
        origin[small] = lo[small] + np.clip(pos, 0.01, 0.99) * (hi[small] - lo[small])
        return origin, np.eye(3)[small]
    ax = "xyz".index(orientation)
    origin = (lo + hi) / 2
    origin[ax] = lo[ax] + np.clip(pos, 0.001, 0.999) * (hi[ax] - lo[ax])
    return origin, np.eye(3)[ax]


def _seed_text(p: dict) -> str:
    """„60 Bahnen ab Einlass“ usw. für den Baum."""
    source = p.get("source") or "faces"
    if source == "points":
        n = len(p.get("points") or [])
        return f"Bahnen ab {n} Punkt{'' if n == 1 else 'en'}"
    where = "Linie" if source == "line" else _area_text(p["areas"]) or "Einlass"
    if p.get("mesh_based") and source == "faces":
        return f"Bahnen je Netzfläche ab {where}"
    if p.get("spacing"):
        return f"Bahnen alle {1000 * p['spacing']:g} mm ab {where}".replace(".", ",")
    return f"{p['count']} Bahnen ab {where}"


def plane_of(data, params: dict, bounds=None):
    """Ursprung und Normale der Schnittebene eines Objekts, auch auf einer angeklickten Fläche."""
    if params.get("orientation") != "face":
        return _plane(data, params["orientation"], params["position"],
                      None if params["orientation"] == "flow" else bounds)
    if not params.get("face_origin") or not params.get("face_normal"):
        return _plane(data, "long", 0.5, bounds)
    b = np.array(bounds if bounds is not None else data.internal.bounds, dtype=float).reshape(3, 2)
    normal = np.asarray(params["face_normal"], dtype=float)
    normal = normal / (np.linalg.norm(normal) or 1.0)
    offset, nudge = float(params.get("offset") or 0.0), 1e-5 * float(np.linalg.norm(b[:, 1] - b[:, 0]))
    if abs(offset) < nudge:                    # genau auf der Fläche wäre der Schnitt leer
        offset = nudge
    return np.asarray(params["face_origin"], dtype=float) + offset * normal, normal


def face_plane(surface, point, bounds):
    """(Punkt, Normale ins Gebiet) der angeklickten Fläche von ``surface``; None, wenn dort keine ist. Trägt
    die Oberfläche Modellflächen (``cell_data["face"]``), zählt die ganze ebene Fläche."""
    if surface is None or not surface.n_cells:
        return None
    pt = np.asarray(point, dtype=float)
    b = np.array(bounds, dtype=float).reshape(3, 2)
    cell, at = surface.find_closest_cell(pt, return_closest_point=True)
    if np.linalg.norm(np.asarray(at) - pt) > 0.02 * np.linalg.norm(b[:, 1] - b[:, 0]):
        return None

    def normals(cells):
        part = surface.extract_cells(cells).extract_surface(algorithm="dataset_surface")
        n = part.compute_normals(cell_normals=True, point_normals=False, consistent_normals=False,
                                 auto_orient_normals=False, split_vertices=False)["Normals"]
        sizes = part.compute_cell_sizes(length=False, volume=False)["Area"]
        return np.asarray(n, dtype=float), np.abs(np.asarray(sizes, dtype=float))

    normal = normals([int(cell)])[0][0]
    if "face" in surface.cell_data:
        tags = np.asarray(surface.cell_data["face"])
        n, area = normals(np.flatnonzero(tags == tags[int(cell)]))
        mean = (n * area[:, None]).sum(axis=0)
        length = np.linalg.norm(mean)
        if length > 0 and np.min(np.abs(n @ (mean / length))) > 0.996:       # eben (bis etwa 5°)
            normal = mean / length
    origin = np.asarray(at, dtype=float)
    if np.dot(b.mean(axis=1) - origin, normal) < 0:
        normal = -normal
    return origin, normal / np.linalg.norm(normal)


def moved_plane(params: dict, distance: float, bounds) -> dict | None:
    """Neue Lage nach dem Verschieben um ``distance`` (m) längs der Normalen; None: nicht verschiebbar."""
    if params.get("orientation") == "face":
        return {"offset": float(params.get("offset") or 0.0) + distance}
    axis = cut_axis(params["orientation"], bounds)
    if axis is None or axis[2] <= axis[1]:
        return None
    return {"position": float(np.clip(params["position"] + distance / (axis[2] - axis[1]), 0.0, 1.0))}


def render_features(plotter, data, features: list[ResultFeature], show_outline: bool = True,
                    context=None, bar_ranges: dict | None = None, flows: list | None = None) -> list[str]:
    """Alle sichtbaren Objekte in ``plotter`` zeichnen (vorher geleert).

    ``data``: ein Ergebnis oder eine Liste (mehrere Fluidbereiche, gemeinsame
    Farbskalen und Schnittebenen). Liefert Hinweise zu Objekten, die nicht
    dargestellt werden konnten. ``context`` (``parameters.Context``): Flächen
    des Modells für die Markierung der Oberflächenparameter. ``bar_ranges``: an der
    Farbskala gewählte Bereiche je Größe in Anzeigeeinheiten, danach richtet
    sich die Lage der Isolinien. ``flows``: Liste, in die je Stromlinienobjekt
    ``(actor, bild(phase))`` für die Animation eingetragen wird. Bereiche eigener
    Farbskalen stehen in ``bar_ranges`` unter (Größe, Fluid).
    """
    from cfd_studio.postprocessing import visualization as vis

    datasets = list(data) if isinstance(data, (list, tuple)) else [data]
    plotter.clear()
    plotter.set_background("white")
    notes: list[str] = []
    visible = [f for f in features if f.visible]
    ranges = field_ranges(datasets, visible)
    bars: dict[str, int] = {}
    bounds = common_bounds(datasets)
    names = region_names(datasets, context)
    split = {key: own_scales(datasets, names, key, visible)
             for key in dict.fromkeys(f.params.get("field") for f in visible if f.params.get("own_scales"))
             if key in vis.FIELDS}
    line_ranges = dict(ranges)
    for key, (lo, hi) in (bar_ranges or {}).items():
        factor, offset, _unit = display_conversion(key[0] if isinstance(key, tuple) else key) or (1.0, 0.0, "")
        line_ranges[key] = ((lo - offset) / factor, (hi - offset) / factor)

    def style(key: str, levels: int = 0, own: tuple | None = None) -> dict:
        region, cmap, clim = own or ("", vis.FIELDS[key].cmap, ranges.get(key))
        title = bar_title(key, region)
        i = bars.setdefault(title, len(bars))
        conv = display_conversion(key)
        bar = {"title": title, "color": "black", "fmt": "%.4g",
               "vertical": True, "position_x": 0.90 - 0.11 * i, "position_y": 0.15, "width": 0.05,
               "height": 0.7, "title_font_size": 12, "label_font_size": 10}
        if conv and clim is not None:
            clim = (clim[0] * conv[0] + conv[1], clim[1] * conv[0] + conv[1])
        out = {"scalars": key, "cmap": cmap, "clim": clim, "scalar_bar_args": bar}
        if levels and levels > 1:
            out["n_colors"] = int(levels)
        return out

    if show_outline:
        for i, d in enumerate(datasets):
            if d.wall is not None:                    # nicht anklickbar: der Mausklick gilt dem Ergebnis dahinter
                plotter.add_mesh(d.wall, color="#9aa4ad", opacity=0.10, show_scalar_bar=False, pickable=False,
                                 name=f"{OUTLINE}{i}")
    for nr, feat in enumerate(visible):               # Namen in der Szene über die Nummer: eindeutig bei Namensgleichheit
        if feat.kind in PARAMETER_KINDS:
            from cfd_studio.postprocessing.parameters import marker

            found = marker(feat, context)
            if found is not None:
                actor = plotter.add_mesh(found[0], name=f"param_{nr}", show_scalar_bar=False, pickable=False,
                                         **found[1])
                _on_top(actor)
            continue
        p = feat.params
        key = p.get("field")
        if feat.kind in ("surface", "trajectories") and p["areas"] is not None and p.get("source", "faces") == "faces":
            from cfd_studio.postprocessing.parameters import area_problem

            why = area_problem(p["areas"], context, fluid=feat.kind == "trajectories")
            if why:
                notes.append(f"{feat.name}: {why}")
                continue
        drawn = False
        problems = []
        only = p.get("region") if feat.kind == "cut" else ""
        if only and only not in names:
            notes.append(f"{feat.name}: Den Bereich „{only}“ gibt es in diesem Ergebnis nicht")
            continue
        for i, d in enumerate(datasets):
            if only and names[i] != only:
                continue
            available = key in d.fields or (key in vis.FIELDS and vis.FIELDS[key].wall_only
                                            and d.wall is not None and key in d.wall.point_data)
            if not available:
                if getattr(d, "solid", False):     # Festkörper ohne diese Größe: grau mitzeichnen
                    _draw_solid_plain(plotter, d, feat, bounds, context)
                    continue
                problems.append(f"Größe „{key}“ ist in diesem Ergebnis nicht vorhanden")
                continue
            try:
                lv = int(feat.params.get("levels") or 0)
                if p.get("color_field") and hasattr(d, "ensure"):
                    d.ensure(p["color_field"])
                if hasattr(d, "ensure"):
                    d.ensure(key)
                own = (split.get(key) or {}).get(i) if p.get("own_scales") else None
                spans = line_ranges if feat.kind in ("cut", "surface") else ranges
                if own:
                    chosen = line_ranges.get((key, own[0])) if feat.kind in ("cut", "surface") else None
                    spans = {**spans, key: chosen or own[2]}
                drawn |= _draw(plotter, d, feat, key,
                               lambda k, _lv=lv, _own=own, _key=key: style(k, _lv, _own if k == _key else None),
                               spans, bounds, vis,
                               problems, f"{nr}_{i}", context, flows)
            except Exception as exc:  # noqa: BLE001 – ein fehlerhaftes Objekt soll die anderen nicht verhindern
                problems.append(str(exc))
        if not drawn and problems:
            notes.append(f"{feat.name}: {problems[0]}")
    if notes:
        plotter.add_text("\n".join(notes), position="upper_left", font_size=9, color="#b3261e")
    return notes


def display_conversion(key: str) -> tuple[float, float, str] | None:
    """(Faktor, Versatz, Einheit) für die Anzeige nach dem Einheitensystem; None = unverändert."""
    from cfd_studio.core import units

    u = units.current()
    if key == "T" and u.temperature == "K":
        return 1.0, 273.15, "K"
    if key in ("p_pa", "p_abs", "p_total") and u.pressure != "Pa":
        return 1.0 / units.PRESSURE[u.pressure], 0.0, u.pressure
    return None


def _on_top(actor, offset: float = -4.0) -> None:
    """Der Körper liegt sichtbar auf dem Ergebnis, auch wenn er in derselben Fläche liegt."""
    actor.mapper.SetResolveCoincidentTopologyToPolygonOffset()
    actor.mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(offset, offset)
    actor.mapper.SetRelativeCoincidentTopologyLineOffsetParameters(offset, offset)


def _conv(mesh, key: str):
    """Kopie von ``mesh`` mit ``key`` in Anzeigeeinheiten (nur wenn umgerechnet werden muss)."""
    c = display_conversion(key)
    if c is None or mesh is None:
        return mesh
    f, off = c[0], c[1]
    m = mesh.copy()
    for data in (m.point_data, m.cell_data):
        if key in data:
            data[key] = np.asarray(data[key], dtype=float) * f + off
    return m


def _surfaces(data, params: dict, context) -> list:
    """Oberflächen eines Bereichs: alle Wände oder nur die gewählten Flächen."""
    if params.get("areas") is None:
        return [data.wall] if data.wall is not None else []
    from cfd_studio.postprocessing.parameters import area_meshes

    return area_meshes(data, params["areas"], context)


def _draw_solid_plain(plotter, data, feat, bounds, context=None) -> None:
    """Festkörper ohne die dargestellte Größe (z. B. Geschwindigkeit) grau zeigen."""
    p = feat.params
    if feat.kind == "cut" and p.get("orientation") != "flow":
        origin, normal = plane_of(data, p, bounds)
        sec = crop.clip(data.internal.slice(normal=normal, origin=origin), p.get("crop"))
        if sec.n_points:
            plotter.add_mesh(sec, color="#b9bec4", show_scalar_bar=False, show_edges="mesh" in layers(p))
    elif feat.kind == "surface":
        for mesh in _surfaces(data, p, context):
            mesh = crop.clip(mesh, p.get("crop"))
            if mesh.n_points:
                plotter.add_mesh(mesh, color="#b9bec4", opacity=float(p.get("opacity", 1.0)), show_scalar_bar=False)


PROFILE_HEIGHT = 0.1          # automatische Höhe des 3D-Profils als Anteil der Modellgröße
FLAT = "cfd_ebene"            # Feldwert einer ausgelenkten Fläche: Ursprung und Normale ihrer Ebene


def _as_is(mesh):
    return mesh


def profile_lift(params: dict, key: str, ranges: dict, bounds, origin, normal):
    """„3D-Profil“ wie in Flow: Funktion, die Punkte einer Schnittebene um die dargestellte Größe entlang der
    Normalen verschiebt (kleinster Wert der Farbskala: in der Ebene, größter: volle Höhe). Nur Anzeige; das Netz
    merkt sich die Ebene, damit die Sonde die Werte an der richtigen Stelle abliest."""
    if not params.get("profile") or key not in ranges:
        return _as_is
    lo, hi = ranges[key]
    b = np.array(bounds, dtype=float).reshape(3, 2)
    height = float(params.get("profile_height") or PROFILE_HEIGHT * np.linalg.norm(b[:, 1] - b[:, 0]))
    origin = np.asarray(origin, dtype=float)
    n = np.asarray(normal, dtype=float) / np.linalg.norm(normal)

    def lift(mesh):
        if not mesh.n_points or key not in mesh.point_data:
            return mesh
        values = np.nan_to_num(np.asarray(mesh.point_data[key], dtype=float), nan=lo)
        share = np.clip((values - lo) / (hi - lo), 0.0, 1.0) if hi > lo else np.zeros_like(values)
        out = mesh.copy()
        out.points = np.asarray(mesh.points, dtype=float) + np.outer(share * height, n)
        out.field_data[FLAT] = np.concatenate([origin, n])
        return out

    return lift


def _draw_layers(plotter, mesh, key, shown, style, ranges, params, tag, lift=_as_is, flat=False) -> None:
    """Konturen, Isolinien und Netz einer Schnittfläche (oder Oberfläche) zeichnen. ``tag``: Anfang der Namen
    in der Szene. Isolinien liegen für alle Bereiche einer Farbskala bei denselben Werten. ``flat``: ebene
    Fläche ohne Schattierung, die Farben entsprechen dann genau der Skala."""
    opacity = float(params.get("opacity", 1.0))
    drawn = lift(mesh)
    if "contours" in shown:
        plotter.add_mesh(_conv(drawn, key), name=f"{tag}|contours", opacity=opacity,
                         **({"lighting": False} if flat else {}), **style(key))
    else:
        plotter.add_mesh(drawn, color="#eef0f2", show_scalar_bar=False, name=f"{tag}|plane", opacity=opacity)
    if "mesh" in shown:
        actor = plotter.add_mesh(drawn, style="wireframe", color="#39434d", line_width=1, lighting=False,
                                 show_scalar_bar=False, name=f"{tag}|mesh")
        _on_top(actor, -2.0)
    if "isolines" in shown and key in ranges:
        lo, hi = ranges[key]
        n = max(1, int(params.get("iso_count") or 10))
        src = mesh if key in mesh.point_data else mesh.cell_data_to_point_data()
        lines = src.contour(list(np.linspace(lo, hi, n + 2)[1:-1]), scalars=key, preference="point")
        if lines.n_points:                       # ein Bereich ohne diese Werte hat einfach keine Linie
            lines = lift(lines)
            plain = "contours" in shown
            actor = plotter.add_mesh(lines if plain else _conv(lines, key), line_width=2, lighting=False,
                                     name=f"{tag}|isolines",
                                     **({"color": "#1b1f23", "show_scalar_bar": False} if plain else style(key)))
            _on_top(actor)


def _draw(plotter, data, feat, key, style, ranges, bounds, vis, problems, tag, context=None,
          flows=None) -> bool:
    """Ein Objekt für einen Bereich zeichnen; True, wenn etwas dargestellt wurde."""
    p = feat.params
    if feat.kind == "cut":
        origin, normal = plane_of(data, p, bounds)
        sec = data.internal.slice(normal=normal, origin=origin)
        if p["orientation"] == "flow" and sec.n_points:
            sec = vis.closest_region(sec, origin)
        if sec.n_points == 0:
            problems.append("Die Ebene schneidet das Fluid nicht")
            return False
        box = p.get("crop")
        sec = crop.clip(sec, box)
        if sec.n_points == 0:
            problems.append("Im Bereichsausschnitt liegt nichts von der Ebene")
            return False
        shown = layers(p)
        lift = profile_lift(p, key, ranges, bounds, origin, normal)
        _draw_layers(plotter, sec, key, shown, style, ranges, p, tag, lift, flat=lift is _as_is)
        if "vectors" in shown and not getattr(data, "solid", False):
            glyphs = vis.vector_glyphs(data.internal, sec, normal, spacing=p.get("vector_spacing"),
                                       vmin=p.get("vector_min"), vmax=p.get("vector_max"),
                                       keep=(lambda x: crop.inside(x, box)) if crop.active(box) else None,
                                       place=None if lift is _as_is else lift)
            plain = "contours" in shown
            plotter.add_mesh(glyphs if plain else _conv(glyphs, key), name=f"{tag}|vectors",
                             **({"color": "black", "show_scalar_bar": False} if plain else style(key)))
        if "streamlines" in shown and not getattr(data, "solid", False):
            lines = vis.section_streamlines(sec, normal, n_seeds=int(p.get("stream_count") or 60))
            lines = lift(lines)
            plain = "contours" in shown
            if lines.n_lines:
                actor = plotter.add_mesh(lines if plain or key not in lines.point_data else _conv(lines, key),
                                         line_width=1.0, lighting=False, name=f"{tag}|streamlines",
                                         **({"color": "#1b1f23", "show_scalar_bar": False}
                                            if plain or key not in lines.point_data else style(key)))
                _on_top(actor)
        return True
    if feat.kind == "surface":
        meshes = _surfaces(data, p, context)
        with_values = [m for m in meshes if key in m.point_data]
        if not with_values and (meshes or p["areas"] is None):
            problems.append(f"„{key}“ liegt auf der Wand nicht vor")
        cropped = [c for m in with_values if (c := crop.clip(m, p.get("crop"))).n_points]
        if with_values and not cropped:
            problems.append("Im Bereichsausschnitt liegt keine der Flächen")
        for n, mesh in enumerate(cropped):                     # Wände und Öffnungen getrennt
            _draw_layers(plotter, mesh, key, layers(p), style, ranges, p, tag if n == 0 else f"{tag}_{n}")
        if cropped and not getattr(data, "solid", False):
            _draw_surface_flow(plotter, data, cropped, key, layers(p), style, p, tag)
        return bool(cropped)
    if feat.kind == "iso":
        value = p.get("value")
        if value is None:
            lo, hi = ranges.get(key, (0.0, 1.0))
            value = 0.5 * (lo + hi)
        values = [float(v) for v in (value, p.get("value2")) if v is not None]
        iso = data.internal.contour(values, scalars=key)
        if iso.n_points == 0:
            problems.append("keine Fläche bei " + " und ".join(f"{v:.4g}" for v in values))
            return False
        color_key = p.get("color_field")
        if color_key and color_key in iso.point_data:
            iso, look = _conv(iso, color_key), style(color_key)
        else:
            look = {"color": "#1f77b4" if key.startswith("U") else "#d84315" if key == "T" else "#6a1b9a",
                    "show_scalar_bar": False}
        if p.get("grid"):
            look.update(style="wireframe", line_width=1)
        plotter.add_mesh(iso, opacity=float(p.get("opacity", 0.8)), smooth_shading=not p.get("grid"),
                         name=f"{tag}|iso", **look)
        return True
    if feat.kind == "trajectories":
        style_name = p.get("style")
        lines = trajectory_lines(data, feat, context)
        source = p.get("source") or "faces"
        if lines is None:
            if source != "faces" and not getattr(data, "solid", False):
                missing = {"points": "noch keine Startpunkte", "line": "noch keine Linie"}[source]
                problems.append(missing if not p.get(source) else "die Startpunkte liegen nicht im Fluid")
            return False
        if lines.n_lines == 0:
            problems.append("keine Stromlinien erzeugt" if source != "faces" or p["areas"] is None else
                            "von den gewählten Flächen geht es in dieser Richtung nicht weiter")
            return False
        return _draw_paths(plotter, data, p, key, lines, style, bounds, problems, tag, flows)
    return False


def _draw_surface_flow(plotter, data, meshes, key, shown, style, p, tag) -> None:
    """Vektoren und Stromlinien einer Oberflächendarstellung: schwarz über Konturen, sonst nach der Größe."""
    if not {"vectors", "streamlines"} & set(shown):
        return
    from cfd_studio.postprocessing import surface_flow

    def look(mesh) -> tuple:
        if "contours" in shown or key not in mesh.point_data:
            return mesh, {"color": "black", "show_scalar_bar": False}
        return _conv(mesh, key), style(key)

    if "vectors" in shown:
        for n, glyphs in enumerate(surface_flow.vectors(data, meshes, key, p.get("vector_spacing"),
                                                        p.get("vector_min"), p.get("vector_max"))):
            if glyphs.n_points:
                mesh, paint = look(glyphs)
                plotter.add_mesh(mesh, name=f"{tag}_{n}|vectors", **paint)
    if "streamlines" in shown:
        for n, lines in enumerate(surface_flow.streamlines(data, meshes, key,
                                                           int(p.get("stream_count") or surface_flow.N_LINES))):
            mesh, paint = look(lines)
            actor = plotter.add_mesh(mesh, line_width=1.0, lighting=False, name=f"{tag}_{n}|streamlines", **paint)
            _on_top(actor)


def _draw_paths(plotter, data, p, key, lines, style, bounds, problems, tag, flows=None) -> bool:
    """Stromlinien zeichnen: als Rohre, Linien oder Bänder, oder als Zeichen entlang der Bahn."""
    from cfd_studio.postprocessing import paths

    b = np.array(bounds if bounds is not None else data.internal.bounds, dtype=float).reshape(3, 2)
    size = float(np.linalg.norm(b[:, 1] - b[:, 0]))
    style_name, width, box = p.get("style"), float(p.get("width") or 0.0), p.get("crop")
    keep = (lambda x: crop.inside(x, box)) if crop.active(box) else None
    look = {}
    if style_name in MARKER_STYLES:
        body = paths.markers(lines, style_name, size, width, keep)
        if style_name == "flat_arrows":
            look = {"lighting": False}
    elif style_name == "lines":
        body, look = crop.clip(lines, box), {"line_width": 2, "lighting": False}
    elif style_name == "bands":
        body = crop.clip(lines.ribbon(width=width / 2 or 2.5 * line_radius(data)), box)  # ``width`` = halbe Breite
    else:
        body = crop.clip(lines.tube(radius=width / 2 or line_radius(data)), box)
    if not body.n_points:
        problems.append("Im Bereichsausschnitt liegen keine Stromlinien")
        return False
    fixed = p.get("color")
    paint = {"color": fixed, "show_scalar_bar": False} if fixed else None
    opacity = float(p.get("opacity", 1.0))
    main = plotter.add_mesh(body if fixed else _conv(body, key), name=f"{tag}|paths", opacity=opacity, **look,
                            **(paint or style(key)))
    heads_actor = None
    if p.get("arrows") and style_name not in MARKER_STYLES:
        heads = paths.arrows(lines, size, width, keep)
        if heads.n_points:
            heads_actor = plotter.add_mesh(heads if fixed else _conv(heads, key), name=f"{tag}|arrows",
                                           opacity=opacity, **(paint or style(key)))
    if flows is not None:
        with_heads = heads_actor is not None

        def frame(phase: float):
            mesh = paths.flow(lines, style_name, size, width, keep, phase, with_heads)
            if not fixed and key in mesh.point_data:
                mesh = _conv(mesh, key)
                mesh.set_active_scalars(key)
            return mesh

        if style_name in MARKER_STYLES:                  # die Zeichen selbst wandern
            actor = main
        elif heads_actor is not None:                    # Linie bleibt stehen, die Pfeile wandern
            actor = heads_actor
        else:                                            # Linie bleibt stehen, Kugeln kommen dazu
            first = frame(0.0)
            actor = None
            if first.n_points:
                actor = plotter.add_mesh(first, name=f"{tag}|flow", opacity=opacity,
                                         **(paint or {**style(key), "show_scalar_bar": False}))
                actor.SetVisibility(False)
        if actor is not None:
            flows.append((actor, frame))
    return True


def line_radius(data) -> float:
    """Voreingestellter Radius der Bahnen: passend zum Kanal, bei langen dünnen Modellen aber nicht so fein, dass
    die Linien in der Gesamtansicht verschwinden."""
    b = np.array(data.internal.bounds).reshape(3, 2)
    size = float(np.linalg.norm(b[:, 1] - b[:, 0]))
    return max(data.radius * 0.012, min(size * 0.001, data.radius * 0.15))


def trajectory_lines(data, feat, context=None):
    """Bahnen eines Objekts in einem Bereich; None: Der Bereich hat keine (Festkörper, keine Startfläche)."""
    from cfd_studio.postprocessing import paths
    from cfd_studio.postprocessing import visualization as vis

    p = feat.params
    if getattr(data, "solid", False):
        return None
    count, length = int(p.get("count", 60)), p.get("max_length")
    source, spacing, per_cell = p.get("source") or "faces", p.get("spacing"), bool(p.get("mesh_based"))
    if source != "faces":
        chosen = p.get(source)
        if not chosen:
            return None
        points = chosen if source == "points" else vis.line_points(chosen, count, spacing)
        lines = vis.streamlines_at(data, points, p["direction"], max_length=length)
        if lines is None:                           # keiner der Punkte liegt in diesem Fluid
            return None
    elif p.get("areas") is None and not (spacing or per_cell):
        lines = vis.streamlines(data, count, max_length=length)
    elif p.get("areas") is None:                    # ab Einlass, immer stromab
        if data.inlet is None or not data.inlet.n_cells:
            raise RuntimeError("Kein Einlass im Ergebnis gefunden")
        lines = vis.streamlines_from(data, [data.inlet], count, "forward", max_length=length, spacing=spacing,
                                     mesh_based=per_cell)
    else:
        starts = _surfaces(data, p, context)
        if not starts:                              # keine der Flächen gehört zu diesem Fluid
            return None
        lines = vis.streamlines_from(data, starts, count, p["direction"], max_length=length, spacing=spacing,
                                     mesh_based=per_cell)
    return paths.trim_time(lines, float(p["max_time"])) if p.get("max_time") else lines
