"""Baugruppe (Fluide und Festkörper) in der Geometrieansicht – genauso wie ein einzelnes Fluid.

Alle Flächen der Zerlegung werden zu einer Oberfläche im Format der Einzelfluid-Ansicht
zusammengesetzt (``cell_data["face"]`` = Flächennummer, ``cell_data["role"]`` = Wand / Einlass /
Auslass / Wandbedingung). Gezeichnet wird mit derselben Funktion wie beim Einzelfluid
(:func:`cfd_studio.postprocessing.visualization.build_geometry_scene`): gleiche Farben, CAD-Kanten,
gelbe Auswahl, Schnitt und Doppelklick-Auswahl.

:func:`patch_info` beschreibt eine Fläche für die Auswahl: Art, Bauteil, Fluid, Öffnung, Ziel einer
Wandbedingung, Fläche.

Patchnamen der Zerlegung: ``fluidN__<Deckel>`` (Öffnung), ``fluidN__aussen`` (Fluidwand ohne
Festkörper), ``bodyN__aussen`` (Außenfläche eines Bauteils), ``bodyN__fluidM`` (benetzte Wand),
``bodyA__bodyB`` (Kontakt), ``…__symmetrie`` (Symmetrieebene).
"""

from __future__ import annotations

import numpy as np

FLUID_RGB = ((58, 134, 255), (255, 159, 67), (46, 196, 120))       # Strömungsräume in „Fluidvolumen anzeigen“
SYMMETRY = "symmetrie"
ROLE_WALL, ROLE_INLET, ROLE_OUTLET, ROLE_MARKED = 0, 1, 2, 3


def patch_info(name: str, geo, setup) -> dict:
    """Was ist diese Fläche? Liefert kind (opening, outer, fluid_outer, wetted, contact, symmetry,
    other), body/bodies (Schlüssel), fluid (Name im Setup), opening (Deckelname), target
    (Wandbedingungs-Ziel oder None), area (m²), label (Text für die Anzeige)."""
    parts = name.split("__")
    fl_by_key = {f.key: f for f in getattr(setup, "fluids", [])}
    bodies = {b.key: b for b in getattr(geo, "bodies", [])}
    openings = {o.patch: (f.key, o.name) for f in getattr(geo, "fluids", []) for o in f.openings}
    area = float((getattr(geo, "patches", {}) or {}).get(name, 0.0))
    info = {"name": name, "kind": "other", "body": None, "bodies": [], "fluid": None, "opening": None,
            "target": None, "area": area, "label": name}

    def bname(k):
        return bodies[k].name if k in bodies else k

    def fname(k):
        return fl_by_key[k].name if k in fl_by_key else k
    if name in openings:
        key, op = openings[name]
        info.update(kind="opening", fluid=fname(key), opening=op, label=f"Öffnung „{op}“ ({fname(key)})")
    elif len(parts) == 2 and parts[1] == SYMMETRY:
        p = parts[0]
        info.update(kind="symmetry", body=p if p in bodies else None, fluid=fname(p) if p.startswith("fluid") else None,
                    label=f"Symmetrieebene: {bname(p) if p in bodies else fname(p)}")
    elif len(parts) == 2 and parts[1] == "aussen" and parts[0].startswith("fluid"):
        info.update(kind="fluid_outer", fluid=fname(parts[0]), target=f"fluid:{fname(parts[0])}",
                    label=f"{fname(parts[0])}: Fluidwand ohne Festkörper")
    elif len(parts) == 2 and parts[1] == "aussen" and parts[0] in bodies:
        info.update(kind="outer", body=parts[0], bodies=[parts[0]], target=name,
                    label=f"{bname(parts[0])} – Außenfläche")
    elif len(parts) == 2 and all(p in bodies for p in parts):
        info.update(kind="contact", body=parts[0], bodies=list(parts),
                    label=f"Kontakt {bname(parts[0])} ↔ {bname(parts[1])}")
    elif len(parts) == 2 and any(p in bodies for p in parts) and any(p.startswith("fluid") for p in parts):
        b = next(p for p in parts if p in bodies)
        f = next(p for p in parts if p.startswith("fluid"))
        info.update(kind="wetted", body=b, bodies=[b], fluid=fname(f), label=f"{bname(b)} – benetzt von {fname(f)}")
    if area:
        info["label"] += f", {area * 1e4:.1f} cm²"
    return info


def assembly_surface(regions: dict):
    """(Oberfläche, Flächennamen): alle Patches als eine PolyData mit ``face`` = Index in die Namensliste."""
    import pyvista as pv

    names, pts, tags = [], [], []
    for name, tri in regions.items():
        if not len(tri):
            continue
        tags.append(np.full(len(tri), len(names)))
        names.append(name)
        pts.append(np.asarray(tri, float).reshape(-1, 3))
    if not pts:
        return pv.PolyData(), names
    return _joined(np.concatenate(pts), np.concatenate(tags)), names


def _joined(pts: np.ndarray, tags: np.ndarray):
    """Dreiecke (Eckpunkte hintereinander) als Oberfläche mit ``face`` und ``role`` je Dreieck."""
    import pyvista as pv

    n = len(pts) // 3
    cells = np.hstack([np.full((n, 1), 3), np.arange(len(pts)).reshape(-1, 3)])
    surf = pv.PolyData(pts, cells)
    surf.cell_data["face"] = np.asarray(tags, dtype=int)
    surf.cell_data["role"] = np.zeros(n, dtype=int)
    # gemeinsame Eckpunkte zusammenführen: sonst wäre jede Dreieckskante ein offener Rand und würde
    # als CAD-Kante schwarz gezeichnet; danach bleiben nur die Kanten zwischen den Flächen
    size = float(np.max(np.ptp(pts, axis=0))) or 1.0
    return surf.clean(tolerance=1e-9 * size, absolute=True, lines_to_points=False, polys_to_lines=False,
                      strips_to_polys=False)


def preview_surface(preview):
    """Original-CAD (``geometry.cad_preview``) als Oberfläche; ``face`` = Flächennummer der Vorschau, dazu ``part``."""
    surf = _joined(np.asarray(preview.triangles, float).reshape(-1, 3), preview.face)
    part_of = np.asarray(preview.face_part, dtype=int)
    surf.cell_data["part"] = part_of[np.asarray(surf.cell_data["face"], dtype=int)]
    return surf


def color_preview(surf, preview, hidden=()) -> None:
    """Bauteilfarben wie nach der Zerlegung; ``hidden``: Nummern weggelassener Teile (durchscheinend)."""
    from types import SimpleNamespace as NS

    cols = body_colors(NS(bodies=[NS(key=i, color=p.get("color")) for i, p in enumerate(preview.parts)]))
    part = np.asarray(surf.cell_data["part"], dtype=int)
    surf.cell_data["rgb"] = np.array([cols[i] for i in range(len(preview.parts))], dtype=np.uint8)[part]
    surf.cell_data["transp"] = np.isin(part, list(hidden))


def fluid_faces(names: list[str]) -> np.ndarray:
    """Nummer des Strömungsraums je Fläche (0, 1, …), -1 = keine Fluidfläche."""
    import re

    out = np.full(len(names), -1, dtype=int)
    for i, n in enumerate(names):
        m = re.search(r"(?:^|__)fluid(\d+)(?:__|$)", n)
        if m:
            out[i] = int(m.group(1)) - 1
    return out


def patch_roles(names: list[str], geo, setup, marked=()) -> np.ndarray:
    """Rolle je Fläche: Einlass/Auslass der Fluide, rot markierte Wandbedingungsflächen, sonst Wand."""
    inlet, outlet = set(), set()
    for f in getattr(setup, "fluids", []):
        fs = next((x for x in geo.fluids if x.key == f.key), None)
        sides = {c.name: f.opening_side(c) for c in f.conditions() if c.name}       # alle Öffnungen
        for o in (fs.openings if fs else []):
            if o.name in sides:
                (inlet if sides[o.name] == "inlet" else outlet).add(o.patch)
    marked = set(marked or ())
    return np.array([ROLE_MARKED if n in marked else ROLE_INLET if n in inlet else ROLE_OUTLET if n in outlet
                     else ROLE_WALL for n in names], dtype=int)


def wall_target_patches(targets, setup) -> set[str]:
    """Patchnamen zu Wandbedingungs-Zielen (``bodyN__aussen`` bzw. ``fluid:<Name>``)."""
    out = set()
    for t in targets or ():
        if t.startswith("fluid:"):
            key = next((f.key for f in setup.fluids if f.name == t[6:]), None)
            if key:
                out.add(f"{key}__aussen")
        else:
            out.add(t)
    return out


WALL_RGB = (201, 206, 212)      # wie die Wände beim Einzelfluid
ROLE_RGB = {ROLE_INLET: (31, 111, 209), ROLE_OUTLET: (209, 54, 31), ROLE_MARKED: (224, 79, 143)}


VIVID_PALETTE = ((230, 57, 70), (42, 157, 244), (46, 196, 120), (247, 181, 41), (155, 93, 229),
                 (255, 127, 80), (0, 180, 216), (140, 198, 63), (214, 77, 163), (96, 125, 139))
TRANSPARENT_OPACITY = 0.25       # Deckkraft transparent gestellter Bauteile


def vivid(rgb) -> tuple[int, int, int]:
    """Kräftigere Farbe: Sättigung anheben, nicht zu dunkel (matte CAD-Farben wirken sonst blass)."""
    import colorsys

    h, s, v = colorsys.rgb_to_hsv(*(float(c) / 255.0 for c in rgb[:3]))
    s = min(1.0, s * 1.35 + 0.12)
    v = min(1.0, max(v * 1.05, 0.62))
    return tuple(int(round(c * 255)) for c in colorsys.hsv_to_rgb(h, s, v))


def body_colors(geo) -> dict[str, tuple[int, int, int]]:
    """Farbe je Bauteil: CAD-Farbe (kräftiger gemacht); graue oder fehlende CAD-Farbe → eigene Farbe aus der Palette,
    damit Bauteile in der Grafik gut unterscheidbar sind."""
    import colorsys

    out = {}
    for i, b in enumerate(getattr(geo, "bodies", [])):
        c = tuple(b.color) if getattr(b, "color", None) else None
        grey = c is None or colorsys.rgb_to_hsv(*(float(x) / 255.0 for x in c[:3]))[1] < 0.12
        out[b.key] = VIVID_PALETTE[i % len(VIVID_PALETTE)] if grey else vivid(c)
    return out


def patch_colors(names: list[str], geo, roles) -> np.ndarray:
    """Farbe je Fläche (n, 3) uint8: Einlass/Auslass/Wandbedingung wie beim Einzelfluid, Bauteilflächen in
    kräftigen Farben (CAD-Farbe, sonst Palette je Bauteil)."""
    cols = body_colors(geo)
    out = np.empty((len(names), 3), dtype=np.uint8)
    for i, (n, r) in enumerate(zip(names, roles)):
        if int(r) in ROLE_RGB:
            out[i] = ROLE_RGB[int(r)]
            continue
        body = next((p for p in n.split("__") if p in cols), None)
        out[i] = cols[body] if body else WALL_RGB
    return out


def transparent_faces(names: list[str], geo, transparent) -> np.ndarray:
    """Je Fläche True, wenn sie nur zu transparent gestellten Bauteilen gehört (Kontakt: beide müssen es sein)."""
    keys = {b.key for b in getattr(geo, "bodies", [])}
    transparent = set(transparent or ())
    out = np.zeros(len(names), dtype=bool)
    for i, n in enumerate(names):
        mine = [p for p in n.split("__") if p in keys]
        out[i] = bool(mine) and all(p in transparent for p in mine)
    return out


__all__ = ["preview_surface", "color_preview", "fluid_faces", "FLUID_RGB", "patch_colors", "body_colors", "vivid", "transparent_faces", "TRANSPARENT_OPACITY", "patch_info", "assembly_surface", "patch_roles", "wall_target_patches"]
