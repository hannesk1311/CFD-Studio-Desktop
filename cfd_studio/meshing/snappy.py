"""Fallverzeichnis für snappyHexMesh erzeugen (Oberfläche → Volumennetz).

Ablauf:

1. ``surfaceFeatureExtract`` – Kanten der Oberfläche (Ein-/Auslassränder)
2. ``blockMesh`` – kartesisches Hintergrundnetz um die Geometrie
3. ``snappyHexMesh -overwrite`` – Zellen außerhalb entfernen (Fluidgebiet
   über ``locationInMesh``), an Oberfläche anpassen, Prismenschichten
4. ``checkMesh`` – Qualitätsprüfung

Die Patches heißen wie die Bereiche der STL-Datei (``inlet``, ``outlet``,
``wall``), damit Randbedingungen und Auswertung unverändert funktionieren.
Die Wörterbücher sind für ESI v1912 … v2506 geprüft.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from cfd_studio.meshing.mesh_settings import SnappySettings
from cfd_studio.solver.case_generator import _fmt, _header

SURFACE_NAME = "geometry"
BACKGROUND_PATCH = "background"
REGIONS = {"inlet": "patch", "outlet": "patch", "wall": "wall"}


def background_block_mesh_dict(lo: np.ndarray, hi: np.ndarray, cell: float) -> str:
    """Quader um die Geometrie mit nahezu würfelförmigen Zellen."""
    n = [max(1, math.ceil((hi[i] - lo[i]) / cell)) for i in range(3)]
    hi = lo + np.array(n) * cell  # exakt würfelförmig
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    verts = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
             (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    vtxt = "\n".join(f"    ({_fmt(x)} {_fmt(y)} {_fmt(z)})" for x, y, z in verts)
    faces = ["(0 3 2 1)", "(4 5 6 7)", "(0 1 5 4)", "(2 3 7 6)", "(0 4 7 3)", "(1 2 6 5)"]
    return (
        _header("dictionary", "blockMeshDict", "system")
        + "convertToMeters 1;\n\n"
        + f"vertices\n(\n{vtxt}\n);\n\n"
        + f"blocks\n(\n    hex (0 1 2 3 4 5 6 7) ({n[0]} {n[1]} {n[2]}) simpleGrading (1 1 1)\n);\n\n"
        + "edges\n(\n);\n\n"
        + f"boundary\n(\n    {BACKGROUND_PATCH}\n    {{\n        type patch;\n        faces\n        (\n"
        + "".join(f"            {f}\n" for f in faces)
        + "        );\n    }\n);\n"
    )


def surface_feature_extract_dict(stl_name: str) -> str:
    return (
        _header("dictionary", "surfaceFeatureExtractDict", "system")
        + f"{stl_name}\n{{\n"
        + "    extractionMethod    extractFromSurface;\n"
        + "    extractFromSurfaceCoeffs\n    {\n        includedAngle   150;\n    }\n"
        + "    subsetFeatures\n    {\n        nonManifoldEdges no;\n        openEdges yes;\n    }\n"
        + "    writeObj            no;\n}\n"
    )


def _vec(v) -> str:
    return "(" + " ".join(_fmt(float(x)) for x in v) + ")"


def local_refinement_entries(s: SnappySettings, diameter: float) -> tuple[str, str]:
    """Einträge für ``geometry`` und ``refinementRegions`` der lokalen Netze.

    Flächen werden als eigene Oberfläche ``local<i>.stl`` geschrieben (siehe
    :func:`write_mesh_files`) und im Abstandsmodus verfeinert; Bereiche als
    Suchkörper im Innenmodus.
    """
    geom, regions = [], []
    for i, r in enumerate(s.refinements):
        name = f"local{i}"
        if r.kind == "faces":
            geom.append(f"    {name}.stl\n    {{\n        type triSurfaceMesh;\n        name {name};\n    }}")
            dist = r.distance_cells * s.cell_size_at(diameter, r.level)
            regions.append(f"        {name}\n        {{\n            mode distance;\n"
                           f"            levels (({_fmt(dist)} {r.level}));\n        }}")
            continue
        if r.kind == "box":
            body = f"type searchableBox;\n        min {_vec(r.point1)};\n        max {_vec(r.point2)};"
        elif r.kind == "cylinder":
            body = (f"type searchableCylinder;\n        point1 {_vec(r.point1)};\n"
                    f"        point2 {_vec(r.point2)};\n        radius {_fmt(r.radius)};")
        else:
            body = f"type searchableSphere;\n        centre {_vec(r.point1)};\n        radius {_fmt(r.radius)};"
        geom.append(f"    {name}\n    {{\n        {body}\n    }}")
        regions.append(f"        {name}\n        {{\n            mode inside;\n"
                       f"            levels ((1e15 {r.level}));\n        }}")
    return "\n".join(geom), "\n".join(regions)


def snappy_dict(stl_name: str, location: np.ndarray, s: SnappySettings, diameter: float = 1.0) -> str:
    feature_file = Path(stl_name).with_suffix(".eMesh").name
    regions_geom = "".join(
        f"            {r} {{ name {r}; }}\n" for r in REGIONS
    )
    regions_ref = "".join(
        f"                {r}\n                {{\n"
        f"                    level ({s.surface_level} {s.surface_level});\n"
        f"                    patchInfo {{ type {t}; }}\n                }}\n"
        for r, t in REGIONS.items()
    )
    lx, ly, lz = location
    layers = s.n_layers > 0
    local_geom, local_regions = local_refinement_entries(s, diameter)
    gap = (f"            gapLevel ({s.gap_cells} 0 {s.gap_max_level});\n            gapMode mixed;\n"
           if s.gap_cells > 0 else "")
    # Bereiche zwischen Stufen brauchen etwas Platz, damit Übergänge sauber bleiben
    between = 3 if not s.refinements else 4
    return (
        _header("dictionary", "snappyHexMeshDict", "system")
        + "castellatedMesh true;\nsnap            true;\n"
        + f"addLayers       {'true' if layers else 'false'};\n\n"
        + "geometry\n{\n"
        + f"    {stl_name}\n    {{\n        type triSurfaceMesh;\n        name {SURFACE_NAME};\n"
        + f"        regions\n        {{\n{regions_geom}        }}\n    }}\n"
        + (local_geom + "\n" if local_geom else "")
        + "}\n\n"
        + "castellatedMeshControls\n{\n"
        + "    maxLocalCells       2000000;\n    maxGlobalCells      20000000;\n"
        + "    minRefinementCells  0;\n    maxLoadUnbalance    0.10;\n"
        + f"    nCellsBetweenLevels {between};\n\n"
        + f"    features\n    (\n        {{ file \"{feature_file}\"; level {s.feature_level}; }}\n    );\n\n"
        + "    refinementSurfaces\n    {\n"
        + f"        {SURFACE_NAME}\n        {{\n"
        + f"            level ({s.surface_level} {s.surface_level});\n"
        + gap
        + f"            regions\n            {{\n{regions_ref}            }}\n"
        + "        }\n    }\n\n"
        + "    resolveFeatureAngle 30;\n"
        + "    refinementRegions\n    {\n" + (local_regions + "\n" if local_regions else "") + "    }\n\n"
        + f"    locationInMesh ({_fmt(lx)} {_fmt(ly)} {_fmt(lz)});\n"
        + "    allowFreeStandingZoneFaces true;\n}\n\n"
        + "snapControls\n{\n"
        + "    nSmoothPatch    3;\n    tolerance       2.0;\n    nSolveIter      100;\n"
        + "    nRelaxIter      5;\n    nFeatureSnapIter 10;\n"
        + "    implicitFeatureSnap false;\n    explicitFeatureSnap true;\n"
        + "    multiRegionFeatureSnap false;\n}\n\n"
        + "addLayersControls\n{\n"
        + "    relativeSizes   true;\n"
        + f"    layers\n    {{\n        wall\n        {{\n            nSurfaceLayers {s.n_layers};\n        }}\n    }}\n"
        + f"    expansionRatio  {_fmt(s.expansion_ratio)};\n"
        + f"    finalLayerThickness {_fmt(s.final_layer_thickness)};\n"
        + f"    minThickness    {_fmt(s.min_thickness)};\n"
        + "    nGrow           0;\n    featureAngle    100;\n    slipFeatureAngle 30;\n"
        + "    nRelaxIter      5;\n    nSmoothSurfaceNormals 1;\n    nSmoothNormals  3;\n"
        + "    nSmoothThickness 10;\n    maxFaceThicknessRatio 0.5;\n"
        + "    maxThicknessToMedialRatio 0.3;\n    minMedialAxisAngle 90;\n"
        + "    nBufferCellsNoExtrude 0;\n    nLayerIter      50;\n}\n\n"
        + "meshQualityControls\n{\n"
        + f"    maxNonOrtho     {_fmt(s.max_non_ortho)};\n"
        + "    maxBoundarySkewness 20;\n    maxInternalSkewness 4;\n    maxConcave      80;\n"
        + "    minVol          1e-15;\n    minTetQuality   1e-15;\n    minArea         -1;\n"
        + "    minTwist        0.02;\n    minDeterminant  0.001;\n    minFaceWeight   0.05;\n"
        + "    minVolRatio     0.01;\n    minTriangleTwist -1;\n"
        + "    nSmoothScale    4;\n    errorReduction  0.75;\n"
        + "    relaxed\n    {\n        maxNonOrtho 75;\n    }\n}\n\n"
        + "mergeTolerance  1e-6;\n"
    )


def write_mesh_files(case_dir: Path, geometry, settings: SnappySettings) -> list[list[str]]:
    """Oberfläche und Wörterbücher schreiben; liefert die Vernetzungsschritte."""
    case_dir = Path(case_dir)
    stl_name = "geometry.stl"
    (case_dir / "constant" / "triSurface").mkdir(parents=True, exist_ok=True)
    (case_dir / "system").mkdir(parents=True, exist_ok=True)
    geometry.write_stl(case_dir / "constant" / "triSurface" / stl_name)
    cell = settings.base_cell_size(geometry.diameter)
    lo, hi = geometry.bounds(margin=1.5 * cell)
    (case_dir / "system" / "blockMeshDict").write_text(
        background_block_mesh_dict(lo, hi, cell), encoding="utf-8", newline="\n")
    (case_dir / "system" / "surfaceFeatureExtractDict").write_text(
        surface_feature_extract_dict(stl_name), encoding="utf-8", newline="\n")
    for i, r in enumerate(settings.refinements):
        if r.kind == "faces":
            if not hasattr(geometry, "face_triangles"):
                raise ValueError("Flächenbezogene lokale Netze sind nur für STEP-Geometrien möglich")
            from cfd_studio.geometry.test_models import write_regions_stl

            write_regions_stl(case_dir / "constant" / "triSurface" / f"local{i}.stl",
                              {f"local{i}": geometry.face_triangles(r.faces)})
    (case_dir / "system" / "snappyHexMeshDict").write_text(
        snappy_dict(stl_name, geometry.location_in_mesh(), settings, geometry.diameter), encoding="utf-8", newline="\n")
    return [["surfaceFeatureExtract"], ["blockMesh"], ["snappyHexMesh", "-overwrite"]]
