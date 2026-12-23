"""Startwerte von einem anderen Netz übernehmen (OpenFOAM ``mapFields``).

Nach einer Neuvernetzung (feineres Netz, Grenzschichtzellen) dienen die
Ergebnisse des letzten Laufs auf dem alten Netz als Startwerte. Ablauf je
Bereich:

1. Ein Hilfsfall mit dem **neuen** Netz und gleichförmigen Platzhalterfeldern
   wird angelegt (``work``).
2. ``mapFields <Quelle> -sourceTime <t> -mapMethod cellPointInterpolate`` (ersatzweise
   ``mapNearest``) mit einem
   ``mapFieldsDict`` ohne Patch-Zuordnung überträgt nur die Zellwerte (kein
   ``-consistent``: die Netze dürfen sich beliebig unterscheiden).
3. Die übertragenen Zellwerte werden gelesen und in die eigentlichen
   Startfelder als ``internalField`` eingesetzt; Randbedingungen bleiben.

Einheiten wandelt der Aufrufer um (T in °C/K, p kinematisch/absolut).
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Callable

import numpy as np

from cfd_studio.solver import foam_io
from cfd_studio.solver.case_generator import _header

VECTOR_FIELDS = {"U"}
MAP_METHODS = ("cellPointInterpolate", "mapNearest")      # OpenFOAM.com (ESI): ohne cellVolumeWeight
SENTINEL = -1.0e30        # Platzhalter: Zellen, die mapFields nicht erreicht (außerhalb des alten Netzes)
CONSTRAINT_TYPES = {"symmetry", "symmetryPlane", "empty", "wedge", "cyclic", "cyclicAMI", "processor"}
DIMENSIONS = {"U": "[0 1 -1 0 0 0 0]", "p": "[0 2 -2 0 0 0 0]", "k": "[0 2 -2 0 0 0 0]",
              "omega": "[0 0 -1 0 0 0 0]", "epsilon": "[0 2 -3 0 0 0 0]", "nut": "[0 2 -1 0 0 0 0]",
              "T": "[0 0 0 1 0 0 0]"}


class MappingError(RuntimeError):
    """Übertragung nicht möglich (fehlende Quelle, mapFields fehlgeschlagen)."""


def replace_internal(path: Path, values: np.ndarray) -> bool:
    """``internalField`` einer Felddatei durch ``values`` ersetzen (Skalar oder Vektor je Zelle).
    Nur gleichförmige Startfelder (``internalField uniform …``) werden ersetzt."""
    path = Path(path)
    text = path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"internalField\s+uniform\s+[^;]*;", text)
    if m is None:
        return False
    v = np.asarray(values, dtype=float)
    if v.ndim == 2:
        body = "\n".join(f"({a:.6g} {b:.6g} {c:.6g})" for a, b, c in v)
        entry = f"internalField   nonuniform List<vector> {len(v)}\n(\n{body}\n);"
    else:
        body = "\n".join(f"{x:.7g}" for x in v)
        entry = f"internalField   nonuniform List<scalar> {len(v)}\n(\n{body}\n);"
    path.write_text(text[:m.start()] + entry + text[m.end():], encoding="utf-8", newline="\n")
    return True


def n_cells(poly: Path) -> int | None:
    """Zellzahl aus dem Kopf der ``owner``-Datei."""
    try:
        head = (Path(poly) / "owner").read_text(encoding="utf-8", errors="replace")[:2000]
    except OSError:
        return None
    m = re.search(r"nCells:\s*(\d+)", head)
    return int(m.group(1)) if m else None


def same_mesh(poly_a: Path, poly_b: Path) -> bool:
    """Gleiches Netz (gleiche Zellzahl und gleiche Punkte, Dateikopf ignoriert)?"""
    if n_cells(poly_a) != n_cells(poly_b) or n_cells(poly_a) is None:
        return False
    try:
        def body(p: Path) -> bytes:
            data = (Path(p) / "points").read_bytes()
            i = data.find(b"\n(")
            return data[i:] if i >= 0 else data
        return body(poly_a) == body(poly_b)
    except OSError:
        return False


def latest_field_time(case: Path, fields: list[str]) -> Path | None:
    """Zeitordner mit den meisten der gesuchten Felder (bei Gleichstand der späteste)."""
    best, best_n = None, 0
    for _t, d in foam_io.time_directories(case):
        n = sum((d / f).exists() for f in fields)
        if n and n >= best_n:
            best, best_n = d, n
    return best


def _boundary_types(poly: Path) -> dict[str, str]:
    text = (Path(poly) / "boundary").read_text(encoding="utf-8", errors="replace")
    out = {}
    for m in re.finditer(r"\n\s*([\w.:-]+)\s*\n\s*\{(.*?)\n\s*\}", text, re.S):
        t = re.search(r"\btype\s+(\w+);", m.group(2))
        if t:
            out[m.group(1)] = t.group(1)
    return out


def _placeholder(name: str, patch_types: dict[str, str]) -> str:
    vec = name in VECTOR_FIELDS
    cls = "volVectorField" if vec else "volScalarField"
    zero = "uniform (0 0 0)" if vec else "uniform 0"
    mark = f"uniform ({SENTINEL:g} 0 0)" if vec else f"uniform {SENTINEL:g}"
    entries = []
    for patch, typ in patch_types.items():
        if typ in CONSTRAINT_TYPES:
            entries.append(f"    {patch} {{ type {typ}; }}\n")
        else:
            entries.append(f"    {patch} {{ type calculated; value {zero}; }}\n")
    return (_header(cls, name, "0") + f"dimensions      {DIMENSIONS.get(name, '[0 0 0 0 0 0 0]')};\n\n"
            f"internalField   {mark};\n\nboundaryField\n{{\n" + "".join(entries) + "}\n")


def _work_case(work: Path, target_poly: Path, fields: list[str]) -> None:
    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(target_poly, work / "constant" / "polyMesh")
    types = _boundary_types(target_poly)
    (work / "0").mkdir(parents=True)
    for f in fields:
        (work / "0" / f).write_text(_placeholder(f, types), encoding="utf-8", newline="\n")
    (work / "system").mkdir(parents=True)
    (work / "system" / "controlDict").write_text(
        _header("dictionary", "controlDict", "system")
        + "application mapFields;\nstartFrom startTime;\nstartTime 0;\nstopAt endTime;\nendTime 0;\n"
        + "deltaT 1;\nwriteControl timeStep;\nwriteInterval 1;\nwriteFormat ascii;\nwritePrecision 10;\n"
        + "timeFormat general;\nrunTimeModifiable false;\n", encoding="utf-8", newline="\n")
    (work / "system" / "fvSchemes").write_text(
        _header("dictionary", "fvSchemes", "system") + "ddtSchemes { default steadyState; }\n"
        "gradSchemes { default Gauss linear; }\ndivSchemes { default none; }\n"
        "laplacianSchemes { default Gauss linear corrected; }\ninterpolationSchemes { default linear; }\n"
        "snGradSchemes { default corrected; }\n", encoding="utf-8", newline="\n")
    (work / "system" / "fvSolution").write_text(_header("dictionary", "fvSolution", "system") + "\n",
                                                encoding="utf-8", newline="\n")
    # ohne Patch-Zuordnung: nur Zellwerte übertragen, Ränder bleiben wie im Zielfall
    (work / "system" / "mapFieldsDict").write_text(
        _header("dictionary", "mapFieldsDict", "system") + "patchMap ( );\n\ncuttingPatches ( );\n",
        encoding="utf-8", newline="\n")


def _prepare_source(src_case: Path, src_time: Path, fields: list[str], work_src: Path) -> list[str]:
    """Quelle als schlanken Fall (Netz + ein Zeitordner mit den gesuchten Feldern) bereitstellen.
    Felder, deren Randwerte nicht zum Netz passen würden, stört mapFields nicht: es liest die
    Quellfelder als Ganzes, daher werden die Originaldateien übernommen."""
    if work_src.exists():
        shutil.rmtree(work_src)
    shutil.copytree(Path(src_case) / "constant" / "polyMesh", work_src / "constant" / "polyMesh")
    tdir = work_src / src_time.name
    tdir.mkdir(parents=True)
    have = []
    types = _boundary_types(Path(src_case) / "constant" / "polyMesh")
    for f in fields:
        if (src_time / f).exists():
            _copy_internal_only(src_time / f, tdir / f, f, types)
            have.append(f)
    (work_src / "system").mkdir()
    for name in ("controlDict", "fvSchemes", "fvSolution"):
        shutil.copy2(work_src.parent / "ziel" / "system" / name, work_src / "system" / name)
    return have


def _copy_internal_only(src: Path, dst: Path, name: str, patch_types: dict[str, str]) -> None:
    """Quellfeld mit seinen Zellwerten, aber neutralen Rändern kopieren: Ergebnisfelder anderer Löser
    haben z. B. an Symmetrieebenen Randtypen, die mapFields beim Einlesen ablehnt („inconsistent patch
    and patchField types“). Übertragen werden ohnehin nur die Zellwerte."""
    text = Path(src).read_text(encoding="utf-8", errors="replace")
    i = text.find("boundaryField")
    if i < 0:
        shutil.copy2(src, dst)
        return
    vec = name in VECTOR_FIELDS or "volVectorField" in text[:2000]
    zero = "uniform (0 0 0)" if vec else "uniform 0"
    del zero                    # Rand = Wert der Nachbarzelle (die Interpolation nutzt Randwerte mit)
    entries = "".join(f"    {p} {{ type {t}; }}\n" if t in CONSTRAINT_TYPES else
                      f"    {p} {{ type zeroGradient; }}\n" for p, t in patch_types.items())
    Path(dst).write_text(text[:i] + "boundaryField\n{\n" + entries + "}\n", encoding="utf-8", newline="\n")


def map_fields(runner, src_case: Path, target_poly: Path, fields: list[str], work: Path,
               on_line: Callable[[str], None] | None = None) -> dict[str, np.ndarray]:
    """Zellwerte der Felder ``fields`` vom Fall ``src_case`` (letzter Zeitordner bzw. ``0`` bei
    Festkörpern) auf das Netz ``target_poly`` übertragen. Liefert {Feld: Werte je Zielzelle}.
    Fehler → :class:`MappingError`."""
    src_case, work = Path(src_case), Path(work)
    if not (src_case / "constant" / "polyMesh" / "owner").exists():
        raise MappingError(f"Quelle {src_case.name}: kein Netz")
    src_time = latest_field_time(src_case, fields)
    if src_time is None:
        raise MappingError(f"Quelle {src_case.name}: keine Felder {', '.join(fields)}")
    target = work / "ziel"
    _work_case(target, Path(target_poly), fields)
    have = _prepare_source(src_case, src_time, fields, work / "quelle")
    if not have:
        raise MappingError(f"Quelle {src_case.name}: keine Felder {', '.join(fields)}")
    rel = os.path.relpath(work / "quelle", target).replace(os.sep, "/")
    res = None
    for method in MAP_METHODS:          # Interpolation; bei Problemen nächster Nachbar
        res = runner.run_step(target, ["mapFields", rel, "-sourceTime", src_time.name, "-mapMethod", method],
                              "mapFields", None, check=False)        # Ausgabe nur in log.mapFields
        if getattr(res, "returncode", 0) in (0, None):
            break
    if getattr(res, "returncode", 0) not in (0, None):
        raise MappingError(f"mapFields fehlgeschlagen (Rückgabewert {res.returncode}, siehe {target / 'log.mapFields'})")
    n = n_cells(target / "constant" / "polyMesh")
    out, centres = {}, None
    for f in have:
        try:
            v = np.asarray(foam_io.read_field(target / "0" / f).internal, dtype=float)
        except (OSError, ValueError, IndexError):
            continue
        if v.ndim == 0 or len(v) != n:          # weiterhin gleichförmig: nicht übertragen
            continue
        miss = (v[:, 0] if v.ndim == 2 else v) <= 0.5 * SENTINEL
        if miss.all():
            continue
        if miss.any():                          # außerhalb des alten Netzes: Wert der nächsten Zelle
            from scipy.spatial import cKDTree

            if centres is None:
                mesh = foam_io.read_polymesh(target)
                centres, _ = foam_io.cell_geometry(mesh)
            _d, idx = cKDTree(centres[~miss]).query(centres[miss])
            v[miss] = v[~miss][idx]
            if on_line:
                on_line(f"mapFields: {f}: {int(miss.sum())} Zellen außerhalb des alten Netzes vom Nachbarn übernommen\n")
        out[f] = v
    if not out:
        raise MappingError("mapFields hat keine Felder übertragen (Netze überlappen nicht?)")
    return out


__all__ = ["MappingError", "map_fields", "replace_internal", "n_cells", "same_mesh", "latest_field_time"]
