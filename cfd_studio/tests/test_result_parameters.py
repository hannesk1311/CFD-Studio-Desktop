"""Ergebnisparameter (Punkt, Fläche, Volumen, XY-Diagramm) an Feldern mit bekanntem Mittelwert und Integral."""

import numpy as np
import pytest

pv = pytest.importorskip("pyvista")

from cfd_studio.core import units  # noqa: E402
from cfd_studio.postprocessing import parameters as par  # noqa: E402
from cfd_studio.postprocessing.features import PARAMETER_KINDS, ResultFeature, new_feature  # noqa: E402
from cfd_studio.postprocessing.visualization import ResultData  # noqa: E402

N = 20


def box(x0=0.0, x1=1.0, n=N, solid=False, stretch=False, wall_flux=None):
    """Quader x0…x1 × 1 × 1 m mit T = 100·x, U_mag = y (nur Fluid)."""
    x = np.linspace(x0, x1, n + 1)
    if stretch:                                       # ungleich große Zellen: Mittelwert muss nach Volumen wichten
        x = x0 + (x1 - x0) * np.linspace(0, 1, n + 1) ** 2
    g = np.linspace(0, 1, n + 1)
    grid = pv.RectilinearGrid(x, g, g).cast_to_unstructured_grid()

    def fill(m):
        for data, pts in ((m.point_data, np.asarray(m.points)), (m.cell_data, np.asarray(m.cell_centers().points))):
            data["T"] = 100.0 * pts[:, 0]
            if not solid:
                data["U_mag"] = pts[:, 1].copy()
        return m

    fill(grid)
    wall = fill(grid.extract_surface(algorithm="dataset_surface"))         # Randwerte in der Flächenmitte wie OpenFOAM
    if wall_flux is not None:
        wall.cell_data["wallHeatFlux"] = np.full(wall.n_cells, float(wall_flux))
        wall.point_data["wallHeatFlux"] = np.full(wall.n_points, float(wall_flux))
    return ResultData(grid, wall, None, 1.0, solid=solid)


def cad_box(x0=0.0, x1=1.0):
    """Grobe CAD-Oberfläche: Fläche 0 = x0, 1 = x1, 2 = übrige Seiten."""
    s = pv.Box((x0, x1, 0, 1, 0, 1)).triangulate()
    c = np.asarray(s.cell_centers().points)[:, 0]
    s.cell_data["face"] = np.where(np.isclose(c, x0), 0, np.where(np.isclose(c, x1), 1, 2))
    return s


@pytest.fixture
def context():
    regions = [par.Region("abgas", box(wall_flux=50.0)), par.Region("rohr", box(1.0, 1.5, solid=True))]
    return par.Context(regions, [par.Area("ein", "Öffnung ein", 0, (0,)), par.Area("aus", "Wand x = 1", 0, (1,)),
                                 par.Area("rest", "Seiten", 0, (2,))], cad_box())


def row(result, start):
    return next(r for r in result.rows if r[0].startswith(start))


def feature(kind, **params):
    return ResultFeature(kind, "P", params=params)


def test_kinds_are_features():
    assert set(PARAMETER_KINDS) == {"xy", "point", "area", "volume"}
    f = new_feature("point", [])
    assert f.name == "Punktparameter 1" and ResultFeature.from_dict(f.to_dict()) == f and "field" not in f.params
    for kind in PARAMETER_KINDS:
        assert new_feature(kind, []).describe()


def test_point_in_the_right_region(context):
    r = par.compute(feature("point", point=[0.25, 0.5, 0.5]), context)
    assert r.columns == ["Größe", "Wert"] and row(r, "Temperatur")[1] == pytest.approx(25.0, abs=1e-6)
    assert row(r, "Geschwindigkeit")[1] == pytest.approx(0.5, abs=1e-6) and "abgas" in r.note
    r = par.compute(feature("point", point=[1.25, 0.5, 0.5]), context)
    assert row(r, "Temperatur")[1] == pytest.approx(125.0, abs=1e-6) and len(r.rows) == 1 and "rohr" in r.note


def test_point_beside_the_mesh(context):
    r = par.compute(feature("point", point=[0.5, 0.5, 1.0005]), context)       # auf der Wand angeklickt, knapp daneben
    assert row(r, "Temperatur")[1] == pytest.approx(50.0, abs=1e-6) and "nächst" in r.note
    r = par.compute(feature("point", point=[0.5, 0.5, 3.0]), context)
    assert r.rows == [] and "außerhalb" in r.note


def test_volume_mean_is_weighted(context):
    r = par.compute(feature("volume", region="abgas"), context)
    lo, mean, hi = row(r, "Temperatur")[1:]
    assert mean == pytest.approx(50.0) and lo == pytest.approx(2.5) and hi == pytest.approx(97.5)
    assert row(r, "Volumen")[2] == pytest.approx(1000.0) and "Liter" in row(r, "Volumen")[0]       # 1 m³
    stretched = par.Context([par.Region("a", box(stretch=True))], [], None)
    assert row(par.compute(feature("volume"), stretched), "Temperatur")[2] == pytest.approx(50.0)


def test_volume_over_all_regions(context):
    r = par.compute(feature("volume", region=""), context)
    assert row(r, "Temperatur")[2] == pytest.approx(75.0) and row(r, "Volumen")[2] == pytest.approx(1500.0)
    assert row(r, "Geschwindigkeit")[2] == pytest.approx(0.5)                  # nur Bereiche mit Geschwindigkeit


def test_area_mean_and_integral(context):
    r = par.compute(feature("area", areas=["aus"]), context)
    assert row(r, "Fläche")[2] == pytest.approx(1e4) and "cm²" in row(r, "Fläche")[0]
    assert row(r, "Temperatur")[2] == pytest.approx(100.0, abs=1e-3)
    assert row(r, "Wandwärmestromdichte")[2] == pytest.approx(50.0)
    assert row(r, "Wärmestrom")[2] == pytest.approx(50.0)                       # 50 W/m² · 1 m²
    r = par.compute(feature("area", areas=["ein", "aus"]), context)
    assert row(r, "Fläche")[2] == pytest.approx(2e4) and row(r, "Temperatur")[2] == pytest.approx(50.0, abs=1e-3)
    r = par.compute(feature("area", areas=["rest"]), context)
    assert row(r, "Fläche")[2] == pytest.approx(4e4) and row(r, "Temperatur")[2] == pytest.approx(50.0, abs=1e-3)


def test_area_needs_a_choice(context):
    assert "wählen" in par.compute(feature("area"), context).note
    r = par.compute(feature("area", areas=["gibt es nicht mehr"]), context)
    assert r.rows == [] and "nicht mehr" in r.note


def test_line_runs_through_all_regions(context):
    r = par.compute(feature("xy", start=[0, 0.5, 0.5], end=[2, 0.5, 0.5], quantity="T"), context)
    s, v = r.curve["s"], r.curve["values"]
    inside = s < 1.5 - 1e-9
    assert np.allclose(v[inside], 100 * s[inside], atol=1e-6) and np.isnan(v[s > 1.501]).all()
    assert r.curve["regions"][0] == 0 and r.curve["regions"][inside][-1] == 1
    lo, mean, hi = row(r, "Temperatur")[1:]
    assert lo == pytest.approx(0.0, abs=1e-6) and hi == pytest.approx(150, abs=1.0) and mean == pytest.approx(75, abs=1)
    r = par.compute(feature("xy", start=[0, 0, 0.5], end=[0, 1, 0.5], quantity="gibt es nicht"), context)
    assert r.curve is None and "nicht vorhanden" in r.note


def test_unit_system(context):
    old = units.current()
    try:
        units.set_current(units.UnitSystem(temperature="K"))
        r = par.compute(feature("volume", region="abgas"), context)
        assert "[K]" in row(r, "Temperatur")[0] and row(r, "Temperatur")[2] == pytest.approx(323.15)
    finally:
        units.set_current(old)


def test_export(context, tmp_path):
    f = feature("xy", start=[0, 0.5, 0.5], end=[1, 0.5, 0.5], quantity="T")
    p = par.export(tmp_path / "a.csv", f, par.compute(f, context))
    lines = p.read_text(encoding="utf-8-sig").splitlines()
    assert "Lauflänge" in lines[0] and "Temperatur" in lines[0] and len(lines) == 401
    f = feature("volume", region="abgas")
    p = par.export(tmp_path / "b.csv", f, par.compute(f, context))
    text = p.read_text(encoding="utf-8-sig")
    assert text.splitlines()[0].startswith("Größe;Min") and "50" in text


def test_default_places_are_inside(context):
    assert par.compute(feature("point", point=par.default_point(context)), context).rows
    a, b = par.default_line(context)
    assert par.compute(feature("xy", start=a, end=b, quantity="T"), context).curve is not None


def test_markers_are_drawn(context):
    from cfd_studio.postprocessing.features import render_features

    p = pv.Plotter(off_screen=True)
    feats = [ResultFeature("point", "A", params={"point": [0.5, 0.5, 0.5]}),
             ResultFeature("xy", "B", params={"start": [0, 0, 0], "end": [1, 0, 0]}),
             ResultFeature("area", "C", params={"areas": ["aus"]}), ResultFeature("volume", "D"),
             ResultFeature("point", "aus", visible=False, params={"point": [0.5, 0.5, 0.5]})]
    notes = render_features(p, [r.data for r in context.regions], feats, context=context)
    assert notes == [] and {n for n in p.actors if n.startswith("param_")} == {"param_0", "param_1", "param_2"}
    p.close()


def test_patch_names_for_people():
    from cfd_studio.tests.test_simulations import _geo
    from cfd_studio.solver.cht_case import default_setup

    geo = _geo()
    setup = default_setup(geo)
    names = ["fluid1__Abgas_ein", "fluid1__body2", "body1__body2", "body2__aussen"]
    zones = [f.name for f in setup.fluids] + [s.name for s in setup.solids]
    areas = par.assembly_areas(names, geo, setup, zones)
    assert [a.key for a in areas] == names
    assert "Abgas_ein" in areas[0].label and areas[0].region == 0
    assert "Rohr" in areas[1].label and setup.fluids[0].name in areas[1].label and areas[1].region == 0
    assert "Alu Profil" in areas[2].label and "Rohr" in areas[2].label and areas[2].region >= 2
    assert "außen" in areas[3].label.lower()


def test_wall_values_and_openings_differ():
    """Auf der Wand gilt die Haftbedingung und der Wärmestrom, an der Öffnung die Strömung und kein Wärmestrom."""
    d = box()
    inner = d.internal
    inner.cell_data["wallHeatFlux"] = np.zeros(inner.n_cells)            # so liest VTK die OpenFOAM-Felder ein
    inner.point_data["wallHeatFlux"] = np.zeros(inner.n_points)
    x = np.asarray(d.wall.cell_centers().points)[:, 0]
    wall = d.wall.extract_cells(np.flatnonzero(~np.isclose(x, 0.0))).extract_surface(algorithm="dataset_surface")
    for data in (wall.cell_data, wall.point_data):
        del data["U_mag"]
    wall.cell_data["U"] = np.zeros((wall.n_cells, 3))
    wall.cell_data["wallHeatFlux"] = np.full(wall.n_cells, -20.0)
    ctx = par.Context([par.Region("a", ResultData(inner, wall, None, 1.0))],
                      [par.Area("ein", "ein", 0, (0,)), par.Area("w", "w", 0, (1, 2))], cad_box())
    r = par.compute(feature("area", areas=["w"]), ctx)
    assert row(r, "Geschwindigkeit")[1:] == [0.0, 0.0, 0.0] and row(r, "Wärmestrom [")[2] == pytest.approx(-100.0)
    r = par.compute(feature("area", areas=["ein"]), ctx)
    assert row(r, "Geschwindigkeit")[2] == pytest.approx(0.5) and not any("ärmestrom" in x[0] for x in r.rows)
    for kind, params in (("volume", {}), ("point", {"point": [0.5, 0.5, 0.5]})):
        assert not any("ärmestrom" in x[0] for x in par.compute(feature(kind, **params), ctx).rows)


def test_assembly_areas_have_readable_names():
    from types import SimpleNamespace as O

    geo = O(fluids=[O(openings=[O(patch="fluid1__EIN", name="EIN")])], bodies=[O(key="body1", name="Rohr"),
                                                                                 O(key="body2", name="Mantel")])
    zone = {"fluid1": "wasser", "body1": "fest_alu", "body2": "fest_stahl"}.get
    setup = O(fluids=[O(key="fluid1", name="wasser")], zone_of=zone)
    names = ["fluid1__EIN", "body1__fluid1", "body1__body2", "body2__aussen", "body9__aussen", "fluid1__symmetrie"]
    areas = par.assembly_areas(names, geo, setup, ["wasser", "fest_alu", "fest_stahl"])
    assert [(a.label, a.region) for a in areas] == [
        ("wasser: Öffnung EIN", 0), ("wasser: Wand zu Rohr", 0), ("Rohr: Kontakt zu Mantel", 1),
        ("Mantel: Außenfläche", 2), ("wasser: Symmetrieebene", 0)]
    assert [a.faces for a in areas] == [(0,), (1,), (2,), (3,), (5,)]
    assert [a.other for a in areas] == [None, 1, 2, None, None]                 # Rand für beide Seiten
    assert len(par.assembly_areas(names, geo, setup, ["wasser"])) == 3          # nur Fluid geladen


def two_blocks():
    """Fluid 0…1 m und Festkörper 1…1,5 m, Flächen wie nach der Zerlegung benannt."""
    from types import SimpleNamespace as O

    a, b = cad_box(), cad_box(1.0, 1.5)
    a.cell_data["face"] = np.where(a.cell_data["face"] == 1, 1, 0)                # 1 = gemeinsame Wand, 0 = Rest Fluid
    b = b.extract_cells(np.flatnonzero(b.cell_data["face"] != 0)).extract_surface(algorithm="dataset_surface")
    b.cell_data["face"] = np.full(b.n_cells, 2)                                   # 2 = Außenfläche des Festkörpers
    surf = a.merge(b, merge_points=False)
    geo = O(fluids=[O(openings=[])], bodies=[O(key="body1", name="Rohr")])
    setup = O(fluids=[O(key="fluid1", name="wasser")], zone_of={"fluid1": "wasser", "body1": "fest"}.get)
    regions = [par.Region("wasser", box()), par.Region("fest", box(1.0, 1.5, solid=True))]
    areas = par.assembly_areas(["fluid1__aussen", "body1__fluid1", "body1__aussen"], geo, setup, ["wasser", "fest"])
    return par.Context(regions, areas, surf)


def test_outer_face_of_a_body_excludes_its_wetted_wall():
    ctx = two_blocks()
    r = par.compute(feature("area", areas=["body1__aussen"]), ctx)
    assert row(r, "Fläche")[2] == pytest.approx(3e4)                              # 1 m² Stirn + 4 · 0,5 m² Seiten
    r = par.compute(feature("area", areas=["body1__fluid1"]), ctx)
    assert row(r, "Fläche")[2] == pytest.approx(1e4) and row(r, "Temperatur")[2] == pytest.approx(100.0)
    r = par.compute(feature("area", areas=["fluid1__aussen"]), ctx)
    assert row(r, "Fläche")[2] == pytest.approx(5e4)


def test_face_inside_a_region_has_no_mesh():
    """Kontakt zweier Bauteile aus einem Werkstoff: Dort hat der gemeinsame Bereich keinen Rand."""
    ctx = two_blocks()
    inside = pv.Plane(center=(1.25, 0.5, 0.5), direction=(1, 0, 0)).triangulate()
    inside.cell_data["face"] = np.full(inside.n_cells, 3)
    ctx.surface = ctx.surface.merge(inside, merge_points=False)
    ctx.areas.append(par.Area("kontakt", "Kontakt", 1, (3,)))
    r = par.compute(feature("area", areas=["kontakt"]), ctx)
    assert r.rows == [] and "kein Netz" in r.note


def duct(backflow=False):
    """Kanal 1 × 1 × 1 m, Einlass x = 0, Auslass x = 1: Geschwindigkeit (y, 0, 0), T = 100·y; Wände nur seitlich."""
    d = box()
    for data, pts in ((d.internal.cell_data, np.asarray(d.internal.cell_centers().points)),
                      (d.internal.point_data, np.asarray(d.internal.points))):
        y = pts[:, 1] - (0.25 if backflow else 0.0)
        data["U"] = np.column_stack([y, 0 * y, 0 * y])
        data["T"] = 100.0 * pts[:, 1]
    c = np.asarray(d.wall.cell_centers().points)[:, 0]
    d.wall = d.wall.extract_cells(np.flatnonzero((c > 1e-9) & (c < 1 - 1e-9))).extract_surface(algorithm="dataset_surface")
    areas = [par.Area("ein", "Öffnung ein", 0, (0,), opening=True), par.Area("aus", "Öffnung aus", 0, (1,), opening=True),
             par.Area("rest", "Seiten", 0, (2,))]
    return par.Context([par.Region("wasser", d)], areas, cad_box())


def test_opening_has_flow_rate_and_mixing_temperature():
    y = (np.arange(N) + 0.5) / N
    for key in ("ein", "aus"):                                                    # beide positiv angegeben
        r = par.compute(feature("area", areas=[key]), duct())
        assert row(r, "Temperatur")[2] == pytest.approx(50.0)                     # nach Fläche
        assert row(r, "Mischtemperatur [°C]")[2] == pytest.approx(100 * (y * y).sum() / y.sum())
        assert row(r, "Volumenstrom [m³/h]")[2] == pytest.approx(0.5 * 3600)
    y0 = y - 0.25                                                                 # Rückströmung zählt negativ
    r = par.compute(feature("area", areas=["aus"]), duct(backflow=True))
    assert row(r, "Volumenstrom")[2] == pytest.approx(y0.mean() * 3600)
    assert row(r, "Mischtemperatur")[2] == pytest.approx(100 * (y * y0).sum() / y0.sum())


def test_mixing_temperature_only_where_it_means_something():
    names = [r[0].split(" [")[0] for r in par.compute(feature("area", areas=["rest"]), duct()).rows]
    assert "Volumenstrom" not in names and "Mischtemperatur" not in names         # Wand
    names = [r[0].split(" [")[0] for r in par.compute(feature("area", areas=["aus", "rest"]), duct()).rows]
    assert "Mischtemperatur" not in names                                         # Öffnung und Wand gemischt
    r = par.compute(feature("area", areas=["ein", "aus"]), duct())                # Summe 0: keine Mischtemperatur
    assert row(r, "Volumenstrom")[2] == pytest.approx(0.0, abs=1e-6)
    assert not any(x[0].startswith("Mischtemperatur") for x in r.rows)
