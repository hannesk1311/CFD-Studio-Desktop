"""Dreiecke je CAD-Fläche: Grundlage für Randbedingungen auf einzeln angeklickten Flächen."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from cfd_studio.geometry.cht_geometry import (ChtGeometry, analyze_assembly, load_face_triangles, read_surface)
from cfd_studio.geometry.test_models import write_cht_test_assembly


def area(tri: np.ndarray) -> float:
    return float(0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1).sum())


def check(geo: ChtGeometry, out: Path) -> dict:
    tris = load_face_triangles(out)
    ids = [f["id"] for f in geo.cad_faces]
    assert ids and len(set(ids)) == len(ids) and set(tris) == set(ids)
    assert all(i[0] == "f" and i[1:].isdigit() for i in ids)
    assert {f["patch"] for f in geo.cad_faces} == set(geo.patches)
    stl = read_surface(out / geo.surface)
    for patch, total in geo.patches.items():
        mine = [f for f in geo.cad_faces if f["patch"] == patch]
        assert sum(f["area"] for f in mine) == pytest.approx(total, rel=1e-6)
        assert sum(area(tris[f["id"]]) for f in mine) == pytest.approx(area(stl[patch]), rel=0.02)
    for f in geo.cad_faces:
        t = tris[f["id"]]
        assert t.shape[1:] == (3, 3) and area(t) == pytest.approx(f["area"], rel=0.02)
        assert np.linalg.norm(f["normal"]) <= 1.0 + 1e-9
        assert (t.reshape(-1, 3).min(0) - 1e-6 <= f["center"]).all()      # Meter, gleiche Lage wie die Dreiecke
        assert (t.reshape(-1, 3).max(0) + 1e-6 >= f["center"]).all()
    assert ChtGeometry.load(out).cad_faces == geo.cad_faces
    return tris


def test_opening_faces_are_planar_and_in_place(tmp_path):
    step = write_cht_test_assembly(tmp_path / "rohr.step")
    geo = analyze_assembly(step, tmp_path / "g")
    end = next(f for f in geo.cad_faces if f["patch"] == "fluid2__DECKEL_ABGAS_EIN")
    assert np.abs(end["normal"]) == pytest.approx([0.0, 0.0, 1.0], abs=1e-6)     # ebene Fläche: Einheitsnormale
    assert end["center"] == pytest.approx([0.0, 0.0, 0.0], abs=1e-6)


def test_assembly_faces(tmp_path):
    step = write_cht_test_assembly(tmp_path / "rohr.step")
    geo = analyze_assembly(step, tmp_path / "g")
    check(geo, tmp_path / "g")
    # Bereiche aus mehreren CAD-Flächen lassen sich nach Flächen trennen
    patches = [f["patch"] for f in geo.cad_faces]
    assert any(patches.count(p) > 1 for p in set(patches))


def test_old_geometry_has_no_faces(tmp_path):
    step = write_cht_test_assembly(tmp_path / "rohr.step")
    geo = analyze_assembly(step, tmp_path / "g")
    d = geo.to_dict()
    del d["cad_faces"]
    assert ChtGeometry.from_dict(d).cad_faces == []
    assert load_face_triangles(tmp_path / "leer") == {}
