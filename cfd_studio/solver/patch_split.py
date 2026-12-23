"""Wandbedingungen je angeklickter CAD-Fläche: die Ränder der Netzkopie eines Laufs flächenweise teilen.

Ziele der Form ``face:<Nummer>`` in ``ChtWallCondition.targets`` meinen eine CAD-Fläche. Jede Netzfläche eines
Wandrands, die auf einer solchen Fläche liegt, kommt in einen eigenen Teilrand; die Grenze folgt den Netzflächen
und ist damit auf Zellgröße genau. Die Teilnamen behalten das Muster der Zerlegung (``…__aussen``,
``…_to_<Nachbar>``), damit Auswertung und Kopplung unverändert arbeiten.
"""

from __future__ import annotations

import copy
import re
import shutil
from pathlib import Path

import numpy as np

from cfd_studio.solver import foam_io
from cfd_studio.solver.case_generator import _header

PREFIX = "face:"


def face_targets(setup) -> dict[int, list[str]]:
    """Nummer der Wandbedingung → ihre CAD-Flächen (nur Bedingungen mit solchen Zielen)."""
    out = {i: [t[len(PREFIX):] for t in w.targets if t.startswith(PREFIX)] for i, w in enumerate(setup.walls)}
    return {i: ids for i, ids in out.items() if ids}


def sub_name(patch: str, k: int) -> str:
    """Name des Teilrands der Bedingung ``k``."""
    if "_to_" in patch:
        a, b = patch.split("_to_", 1)
        return f"{a}__f{k}_to_{b}"
    if patch.endswith("__aussen"):
        return f"{patch[:-len('__aussen')]}__f{k}__aussen"
    return f"{patch}__f{k}"


def _surface(triangles: np.ndarray):
    import pyvista as pv

    pts = np.asarray(triangles, float).reshape(-1, 3)
    cells = np.column_stack([np.full(len(triangles), 3), np.arange(len(pts)).reshape(-1, 3)])
    return pv.PolyData(pts, cells.ravel())


def _distance(surface, triangles: np.ndarray, points: np.ndarray, normals: np.ndarray):
    """(Abstand, |cos| zwischen Netzflächen- und Dreiecksnormale) zum nächsten Dreieck."""
    cells, closest = surface.find_closest_cell(points, return_closest_point=True)
    t = np.asarray(triangles, float)[np.atleast_1d(cells)]
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-300)[:, None]
    return np.linalg.norm(points - np.atleast_2d(closest), axis=1), np.abs(np.sum(n * normals, axis=1))


def assign(centres: np.ndarray, area_vectors: np.ndarray, groups: dict[int, np.ndarray], rest: np.ndarray | None,
           tolerance: float) -> np.ndarray:
    """Je Netzfläche die Nummer der Bedingung (-1: keine). ``groups``: Nummer → Dreiecke (n,3,3) ihrer Flächen;
    ``rest``: Dreiecke aller übrigen CAD-Flächen. Bei Überschneidung gilt die höhere (spätere) Bedingung."""
    areas = np.linalg.norm(area_vectors, axis=1)
    normals = area_vectors / np.maximum(areas, 1e-300)[:, None]
    size = np.sqrt(np.maximum(areas, 0.0))
    out = np.full(len(centres), -1)
    if not len(centres):
        return out
    d_rest = np.full(len(centres), np.inf)
    if rest is not None and len(rest):
        d_rest = _distance(_surface(rest), rest, centres, normals)[0]
    for k in sorted(groups):
        tri = groups[k]
        if not len(tri):
            continue
        d, cos = _distance(_surface(tri), tri, centres, normals)
        out[(d < tolerance) & (d <= d_rest + 0.05 * size) & (cos > 0.5)] = k
    return out


def _patch_type(boundary_text: str, patch: str) -> str:
    m = re.search(rf"\n\s*{re.escape(patch)}\s*\n\s*\{{[^}}]*?\btype\s+(\w+);", boundary_text)
    return m.group(1) if m else ""


def _patch_info(boundary_text: str, patch: str) -> str:
    """Kopf des neuen Rands aus dem bisherigen (Wandtyp und bei Kopplung die Abtastung)."""
    block = re.search(rf"\n\s*{re.escape(patch)}\s*\n\s*\{{([^}}]*)\}}", boundary_text).group(1)

    def value(key: str) -> str:
        m = re.search(rf"\b{key}\s+([^;]+);", block)
        return m.group(1).strip() if m else ""

    typ = value("type")
    info = f"type {'wall' if typ == 'patch' else typ};"
    if typ == "mappedWall":
        info += (f" inGroups (wall); sampleMode {value('sampleMode')}; sampleRegion {value('sampleRegion')}; "
                 "samplePatch {partner}; offsetMode uniform; offset (0 0 0);")
    return info


def split_walls(case_dir: Path, setup, triangles: dict, runner, on_line=None):
    """Ränder der Netzkopie ``case_dir`` nach den ``face:``-Zielen teilen. Gibt eine Kopie des Setups zurück, in der
    diese Ziele durch die neuen Randnamen ersetzt sind (``face:`` steht danach nirgends mehr)."""
    wanted = face_targets(setup)
    if not wanted:
        return setup
    case_dir = Path(case_dir)
    missing = sorted({f for ids in wanted.values() for f in ids} - set(triangles))
    if missing:
        raise ValueError("Die Geometrie kennt die gewählten Flächen nicht (Geometrie neu prüfen): "
                         + ", ".join(missing[:5]))
    groups = {k: np.concatenate([triangles[f] for f in ids]) for k, ids in wanted.items()}
    chosen = {f for ids in wanted.values() for f in ids}
    rest_list = [t for f, t in triangles.items() if f not in chosen and len(t)]
    rest = np.concatenate(rest_list) if rest_list else None

    regions = {}                                      # Bereich → (Netz, Text der boundary-Datei)
    for r in setup.region_names:
        poly = case_dir / "constant" / r / "polyMesh"
        if (poly / "boundary").exists():
            regions[r] = (foam_io._read_polymesh(poly), (poly / "boundary").read_text(encoding="utf-8",
                                                                                      errors="replace"))
    twice = sorted({f for k, ids in wanted.items() for f in ids
                    if any(f in other for j, other in wanted.items() if j != k)})
    if twice and on_line:
        on_line(f"Warnung: Flächen in mehreren Wandbedingungen ({', '.join(twice[:5])}) – es gilt die letzte.\n")
    # eine Toleranz für alle Bereiche, sonst könnten die beiden Seiten einer Kopplung verschieden geteilt werden
    sizes = [np.sqrt(np.linalg.norm(foam_io.face_geometry(m)[1][len(m.neighbour):], axis=1))
             for m, _t in regions.values()]
    h = float(np.median(np.concatenate(sizes)))
    plan = {}                                         # (Bereich, Rand) → {Bedingung: Flächennummern}
    done = {}                                         # (Bereich, Rand) → (Mittelpunkte, Bedingung je Fläche)
    for r, (mesh, text) in regions.items():
        fc, fa = foam_io.face_geometry(mesh)
        for patch, (start, n) in mesh.patches.items():
            if n == 0 or "symmetr" in patch.lower() or _patch_type(text, patch) not in ("wall", "mappedWall"):
                continue                              # Öffnungen und Symmetrie bleiben ganz
            centres = fc[start:start + n]
            other = None
            if "_to_" in patch:                       # Gegenseite schon zugeordnet: deren Wahl spiegeln
                neighbour = patch.split("_to_", 1)[1]
                other = done.get((neighbour, f"{neighbour}_to_{r}"))
            if other is not None:
                from scipy.spatial import cKDTree
                got = other[1][cKDTree(other[0]).query(centres)[1]]
            else:
                got = assign(centres, fa[start:start + n], groups, rest, h)
            done[(r, patch)] = (centres, got)
            for k in np.unique(got[got >= 0]):
                plan.setdefault((r, patch), {})[int(k)] = start + np.flatnonzero(got == k)
    coupled = sorted({k for (r, patch), parts in plan.items() if "_to_" in patch for k in parts
                      if setup.walls[k].kind != "adiabatic"})
    if coupled:
        raise ValueError("Wand „" + "“, „".join(setup.walls[k].name for k in coupled) + "“: die gewählte Fläche liegt "
                         "zwischen zwei Bereichen. Temperatur und Wärme gelten nur auf Außenflächen; dort ist nur "
                         "die Strömungseigenschaft (reibungsfrei, rau, bewegt) möglich.")

    names: dict[int, list[str]] = {k: [] for k in wanted}
    by_region: dict[str, list[str]] = {}
    for (r, patch), parts in plan.items():
        _mesh, text = regions[r]
        for k, ids in sorted(parts.items()):
            partner = None
            if "_to_" in patch:                       # beide Seiten gleich teilen, sonst findet die Kopplung nichts
                neighbour = patch.split("_to_", 1)[1]
                other = f"{neighbour}_to_{r}"
                if k not in plan.get((neighbour, other), {}):
                    continue
                partner = sub_name(other, k)
            new = sub_name(patch, k)
            info = _patch_info(text, patch).replace("{partner}", partner or "")
            by_region.setdefault(r, []).append((new, info, ids))
            names[k].append(new)

    empty = [setup.walls[k].name for k, v in names.items() if not v]
    if empty:
        raise ValueError("Auf den gewählten Flächen liegen keine Netzflächen (Netz feiner wählen oder andere Fläche): "
                         + ", ".join(empty))
    for r, parts in by_region.items():
        sysd = case_dir / "system" / r
        sysd.mkdir(parents=True, exist_ok=True)
        for f in ("fvSchemes", "fvSolution"):
            if not (sysd / f).exists() and (case_dir / "system" / f).exists():
                shutil.copy2(case_dir / "system" / f, sysd / f)
        actions = "".join(f"    {{ name {new}; type faceSet; action new; source labelToFace; value ("
                          + " ".join(map(str, ids.tolist())) + "); }\n" for new, _info, ids in parts)
        (sysd / "topoSetDict").write_text(_header("dictionary", "topoSetDict", f"system/{r}")
                                          + f"actions\n(\n{actions});\n", encoding="utf-8", newline="\n")
        patches = "".join(f"    {{\n        name {new};\n        patchInfo {{ {info} }}\n        constructFrom set;\n"
                          f"        set {new};\n    }}\n" for new, info, _ids in parts)
        (sysd / "createPatchDict").write_text(_header("dictionary", "createPatchDict", f"system/{r}")
                                              + f"pointSync false;\npatches\n(\n{patches});\n",
                                              encoding="utf-8", newline="\n")
        runner.run_step(case_dir, ["topoSet", "-region", r], f"topoSet_faces_{r}", on_line)
        runner.run_step(case_dir, ["createPatch", "-region", r, "-overwrite"], f"createPatch_{r}", on_line)

    out = copy.deepcopy(setup)
    for k, w in enumerate(out.walls):
        if k in wanted:
            w.targets = [t for t in w.targets if not t.startswith(PREFIX)] + names[k]
    if on_line:
        on_line("CFD Studio: Ränder für Flächenbedingungen geteilt: "
                + "; ".join(f"{setup.walls[k].name} ({len(v)})" for k, v in names.items()) + ".\n")
    return out


def distribute_heat_flow(case_dir: Path, setup):
    """„Wärmestrom (gesamt)“ auf mehreren Rändern: OpenFOAM setzt ``Q`` je Rand an, die Leistung käme also
    mehrfach an. Solche Bedingungen werden in einen Wärmestrom je Fläche (Q / Gesamtfläche) umgerechnet."""
    if not any(w.kind == "heat_flow" and w.targets for w in setup.walls):
        return setup
    fluids = {f.name for f in setup.fluids}
    area: dict[int, float] = {}
    count: dict[int, int] = {}
    for r in setup.region_names:
        poly = Path(case_dir) / "constant" / r / "polyMesh"
        if not (poly / "boundary").exists():
            continue
        mesh = foam_io._read_polymesh(poly)
        text = (poly / "boundary").read_text(encoding="utf-8", errors="replace")
        fa = foam_io.face_geometry(mesh)[1]
        for patch, (start, n) in mesh.patches.items():
            if n == 0 or "_to_" in patch or _patch_type(text, patch) not in ("wall", "mappedWall"):
                continue
            w = setup.wall_for(patch)
            if w is None and r in fluids and patch.endswith("__aussen"):
                w = setup.wall_for(f"fluid:{r}")
            if w is None or w.kind != "heat_flow":
                continue
            k = next(i for i, x in enumerate(setup.walls) if x is w)
            area[k] = area.get(k, 0.0) + float(np.linalg.norm(fa[start:start + n], axis=1).sum())
            count[k] = count.get(k, 0) + 1
    multi = [k for k, c in count.items() if c > 1]
    if not multi:
        return setup
    out = copy.deepcopy(setup)
    for k in multi:
        w = out.walls[k]
        w.kind, w.heat_flux = "heat_flux", w.heat_flow / area[k]
    return out
