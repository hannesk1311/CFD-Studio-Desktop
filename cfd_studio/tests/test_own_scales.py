"""Eigene Farbskala und eigener Schnitt je Fluidbereich."""
import numpy as np
import pytest

pv = pytest.importorskip("pyvista")

from cfd_studio.postprocessing import features as ft  # noqa: E402
from cfd_studio.postprocessing.visualization import ResultData  # noqa: E402


def block(name, x0, lo, hi, solid=False):
    g = pv.ImageData(dimensions=(9, 9, 9), spacing=(0.01,) * 3, origin=(x0, 0, 0)).cast_to_unstructured_grid()
    g.point_data["T"] = np.interp(g.points[:, 0], (x0, x0 + 0.08), (lo, hi))
    if not solid:
        g.point_data["U_mag"] = g.point_data["T"] / 10
    return ResultData(g, g.extract_surface(algorithm="dataset_surface"), None, 1.0, solid=solid, region=name)


def data():
    return [block("wasser", 0.0, 60, 70), block("abgas", 0.1, 150, 300), block("stahl", 0.2, 62, 250, solid=True)]


def draw(*feats, **kw):
    p = pv.Plotter(off_screen=True)
    notes = ft.render_features(p, data(), list(feats), show_outline=False, **kw)
    bars = {t: tuple(round(v, 3) for v in a.GetLookupTable().GetTableRange()) for t, a in p.scalar_bars.items()}
    names = list(p.actors)
    p.close()
    return notes, bars, names


def cut(**params):
    return ft.ResultFeature("cut", "S", params={"field": "T", "orientation": "z", **params})


def test_shared_scale_stays_for_old_projects():
    assert draw(cut())[1] == {"Temperatur [°C]": (60, 300)}
    assert ft.new_feature("cut", []).params["own_scales"] and not cut().params["own_scales"]


def test_each_fluid_has_its_own_scale_and_solids_join_the_widest():
    notes, bars, _ = draw(cut(own_scales=True))
    assert not notes and bars == {"Temperatur wasser [°C]": (60, 70), "Temperatur abgas [°C]": (62, 300)}
    own = ft.own_scales(data(), ["wasser", "abgas", "stahl"], "T", [])
    assert [own[i][:2] for i in range(3)] == [("wasser", "viridis"), ("abgas", "inferno"), ("abgas", "inferno")]
    assert ft.own_scales(data()[1:], ["abgas", "stahl"], "T", []) is None       # nur ein Fluid: gemeinsame Skala


def test_one_cut_per_region_with_own_plane_and_quantity():
    notes, bars, names = draw(cut(region="wasser", own_scales=True, position=0.2),
                              cut(region="abgas", own_scales=True, field="U_mag", position=0.7))
    assert not notes and bars == {"Temperatur wasser [°C]": (60, 70), "Geschwindigkeit abgas [m/s]": (15, 30)}
    assert [n for n in names if "contours" in n] == ["feat_0_0|contours", "feat_1_1|contours"] or \
        len([n for n in names if "contours" in n]) == 2
    assert "nicht" in draw(cut(region="öl"))[0][0]


def test_fixed_scale_of_one_region_leaves_the_other():
    bars = draw(cut(region="wasser", own_scales=True, clim=[50, 80]), cut(region="abgas", own_scales=True))[1]
    assert bars == {"Temperatur wasser [°C]": (50, 80), "Temperatur abgas [°C]": (62, 300)}


def test_isolines_follow_the_scale_of_their_fluid():
    feat = cut(own_scales=True, layers=["contours", "isolines"], iso_count=1)
    names = draw(feat, bar_ranges={("T", "wasser"): (60, 64)})[2]
    assert len([n for n in names if n.endswith("isolines")]) == 3            # bei 65 °C bzw. 62 °C, je Bereich


def test_override_changes_only_the_scale_of_its_fluid():
    from PySide6.QtWidgets import QApplication

    from cfd_studio.ui.view3d_panel import View3DPanel

    app = QApplication.instance() or QApplication([])
    v = View3DPanel(static=True)
    v.features = [cut(own_scales=True, clim=[0, 100])]                        # beide Skalen mit gleichem Bereich
    d = data()
    v.show_result(d[0], d[1:])
    shown = [ov for ov in v.colorbars if not ov.isHidden()]
    assert [(ov.title, ov.field) for ov in shown] == [("Temperatur wasser [°C]", "T"), ("Temperatur abgas [°C]", "T")]
    shown[0].set_range(60, 70)
    assert v._bar_ranges() == {("T", "wasser"): (60.0, 70.0)}
    p = pv.Plotter(off_screen=True)
    v._scene()(p)
    v._adopt_scalar_bars(p)
    ranges = sorted(tuple(a.GetMapper().GetScalarRange()) for n, a in p.actors.items() if "contours" in n)
    p.close()
    assert ranges == [(0.0, 100.0), (0.0, 100.0), (60.0, 70.0)]
    v.close()
    app.processEvents()


def test_editor_sets_region_and_scale():
    from PySide6.QtWidgets import QApplication

    from cfd_studio.postprocessing import parameters as par
    from cfd_studio.ui.feature_editor import FeatureEditor

    app = QApplication.instance() or QApplication([])
    e = FeatureEditor()
    ctx = par.Context([par.Region(d.region, d) for d in data()])
    e.parameter.context = lambda: ctx
    f = cut()
    e.set_feature(f)
    assert [e.region.itemText(i) for i in range(e.region.count())] == ["Alle Bereiche", "wasser", "abgas", "stahl"]
    e.region.setCurrentIndex(1)
    e.own_scales.setChecked(True)
    assert f.params["region"] == "wasser" and f.params["own_scales"] and "nur wasser" in f.describe()
    e.set_feature(ft.ResultFeature.from_dict(f.to_dict()))
    assert e.region.currentData() == "wasser" and e.own_scales.isChecked()
    app.processEvents()


def test_inflow_finds_the_inlet_among_named_openings():
    """OpenFOAM-CHT-Bereiche nennen ihre Öffnungen beliebig: Einlass ist, wo das Fluid eintritt."""
    from cfd_studio.postprocessing import visualization as vis

    def patch(x, direction, u):
        s = pv.Plane(center=(x, 0, 0), direction=(direction, 0, 0), i_resolution=3, j_resolution=3)
        s.cell_data["U"] = np.tile(np.array(u, dtype=float), (s.n_cells, 1))
        return s

    ein, aus = patch(0, -1, (2, 0, 0)), patch(5, 1, (2, 0, 0))
    symmetrie = pv.Plane(center=(2, 0, -1), direction=(0, 0, -1))
    symmetrie.cell_data["U"] = np.tile([2.0, 0.0, 0.0], (symmetrie.n_cells, 1))
    assert vis._inflow([aus, symmetrie, ein]).bounds[0] == pytest.approx(0, abs=1e-6)
    assert vis._inflow([aus, symmetrie]) is None


def test_openfoam_region_is_no_straight_pipe(tmp_path):
    from cfd_studio.postprocessing import visualization as vis

    bounds = (0, 1, 0, 1, 0, 5)
    assert vis._read_centerline(tmp_path, bounds) is not None
    (tmp_path / "wandpatches.txt").write_text("a__aussen\n", encoding="utf-8")
    assert vis._read_centerline(tmp_path, bounds) is None
