"""Abgeleitete Ergebnisgrößen (auch für alte Läufe): Geschwindigkeit X/Y/Z, Wirbelstärke, Total- und
Absolutdruck. Ohne OpenFOAM: ein kleines Gitter mit starrer Drehung."""
import json

import numpy as np
import pytest

pv = pytest.importorskip("pyvista")

from cfd_studio.postprocessing import features as ft  # noqa: E402
from cfd_studio.postprocessing import visualization as vis  # noqa: E402

OMEGA, RHO, P_REF = 3.0, 1000.0, 2.0e5


def rotation(p_ref: float | None = P_REF, rho: float | None = RHO) -> vis.ResultData:
    """Starre Drehung um z mit Wirbelstärke 2·ω; Druck 100 Pa."""
    grid = pv.ImageData(dimensions=(11, 11, 3), spacing=(0.01, 0.01, 0.01), origin=(-0.05, -0.05, 0.0))
    grid = grid.cast_to_unstructured_grid()
    for points, data in ((np.asarray(grid.points), grid.point_data),
                         (np.asarray(grid.cell_centers().points), grid.cell_data)):
        u = np.column_stack([-OMEGA * points[:, 1], OMEGA * points[:, 0], np.full(len(points), 0.5)])
        data["U"] = u
        data["U_mag"] = np.linalg.norm(u, axis=1)
        data["p_pa"] = np.full(len(points), 100.0)
    return vis.ResultData(grid, None, None, 1.0, rho=rho, p_ref=p_ref)


def test_fields_offer_derived_quantities():
    data = rotation()
    assert {"vx", "vy", "vz", "vorticity", "p_total", "p_abs"} <= set(data.fields)
    for key in ("vx", "vy", "vz", "vorticity", "p_total", "p_abs"):
        assert key in vis.FIELDS and vis.FIELDS[key].unit
    assert "vorticity" not in data.internal.point_data            # erst bei Bedarf gerechnet
    assert {"p_abs", "p_total"}.isdisjoint(rotation(p_ref=None, rho=None).fields)


def test_components_pressures_and_vorticity():
    data = rotation()
    for key in ("vx", "vy", "vz", "vorticity", "p_total", "p_abs"):
        assert data.ensure(key), key
        assert key in data.internal.point_data and key in data.internal.cell_data, key
    u = np.asarray(data.internal.cell_data["U"])
    assert np.allclose(data.internal.cell_data["vx"], u[:, 0])
    assert np.allclose(data.internal.cell_data["vz"], 0.5)
    assert np.allclose(data.internal.cell_data["p_abs"], 100.0 + P_REF)
    assert np.allclose(data.internal.cell_data["p_total"], 100.0 + 0.5 * RHO * np.sum(u ** 2, axis=1))
    assert np.median(data.internal.cell_data["vorticity"]) == pytest.approx(2 * OMEGA, rel=1e-3)
    assert not data.ensure("T")                                   # nicht vorhanden und nicht ableitbar


def test_wall_gets_pressures():
    data = rotation()
    data.wall = data.internal.extract_surface(algorithm="dataset_surface")
    data.wall.cell_data.pop("U")
    data.wall.point_data.pop("U")
    assert data.ensure("p_total") and np.allclose(data.wall.cell_data["p_total"], 100.0)    # Wand: U = 0
    assert data.ensure("p_abs") and np.allclose(data.wall.cell_data["p_abs"], 100.0 + P_REF)


def test_ranges_and_cut_use_derived_fields():
    data = rotation()
    cut = ft.ResultFeature("cut", "S", params={"field": "vorticity", "orientation": "z"})
    lo, hi = ft.field_ranges(data, [cut])["vorticity"]
    assert lo <= 2 * OMEGA <= hi + 1e-9
    plotter = pv.Plotter(off_screen=True)
    try:
        notes = ft.render_features(plotter, data, [ft.ResultFeature("cut", "A", params={"field": "vx"}),
                                                   ft.ResultFeature("iso", "B", params={"field": "p_total"})])
    finally:
        plotter.close()
    assert notes == []


def test_reference_pressure_from_run_summary(tmp_path):
    run = tmp_path / "Lauf1"
    (run / "abgas").mkdir(parents=True)
    (run / "cht_ergebnis.json").write_text(json.dumps(
        {"setup": {"fluids": [{"name": "abgas", "p_outlet": 101325.0}, {"name": "wasser", "p_outlet": 3e5}]}}),
        encoding="utf-8")
    assert vis.reference_pressure(run / "abgas") == 101325.0
    assert vis.reference_pressure(tmp_path / "irgendwo") is None
