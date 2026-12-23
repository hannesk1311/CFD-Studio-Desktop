"""Darstellungen wie in Flow: Konturen, Isolinien, Vektoren und Netz frei kombinierbar."""

import numpy as np
import pytest

pv = pytest.importorskip("pyvista")

from cfd_studio.core import units  # noqa: E402
from cfd_studio.postprocessing import features as ft  # noqa: E402
from cfd_studio.postprocessing import visualization as vis  # noqa: E402
from cfd_studio.postprocessing.features import ResultFeature, layers, render_features, set_layers  # noqa: E402
from cfd_studio.tests.test_result_parameters import box  # noqa: E402


def fluid(x0=0.0, x1=1.0, speed=2.0):
    """Quader mit T = 100·x und Geschwindigkeit (speed·y, 0, 0)."""
    d = box(x0, x1)
    for data, pts in ((d.internal.point_data, np.asarray(d.internal.points)),
                      (d.internal.cell_data, np.asarray(d.internal.cell_centers().points))):
        data["U"] = np.column_stack([speed * pts[:, 1], 0 * pts[:, 1], 0 * pts[:, 1]])
        data["U_mag"] = speed * pts[:, 1]
    return d


def cut(name="S", **params):
    return ResultFeature("cut", name, params={"orientation": "z", "field": "T", **params})


def scene(data, *feats, **kw):
    p = pv.Plotter(off_screen=True)
    notes = render_features(p, data, list(feats), show_outline=False, **kw)
    out = {}
    for n, a in p.actors.items():
        if "|" in n:
            a.GetMapper().Update()
            out[n] = pv.wrap(a.GetMapper().GetInput()).copy()
    p.close()
    return out, notes


def names(out):
    return {n.split("|")[1] for n in out}


@pytest.fixture(autouse=True)
def _units():
    yield
    units.set_current(units.UnitSystem())


# ------------------------------------------------------------------- Auswahl der Ebenen
def test_old_projects_keep_their_display():
    assert layers({"display": "contours"}) == ("contours",)
    assert layers({"display": "vectors"}) == ("vectors",)
    assert layers({"display": "both"}) == ("contours", "vectors")
    assert layers({}) == ("contours",)
    old = {"kind": "cut", "name": "Alt", "params": {"orientation": "x", "position": 0.3, "field": "T",
                                                    "display": "both"}}
    assert layers(ResultFeature.from_dict(old).params) == ("contours", "vectors")


def test_new_projects_open_in_older_versions():
    """Ältere Programmstände kennen nur contours/vectors/both und lesen ``display`` ohne Rückfall."""
    for chosen, display in ((["isolines"], "contours"), (["contours", "mesh"], "contours"),
                            (["vectors", "mesh"], "vectors"), (["vectors", "isolines", "contours"], "both"),
                            ([], "contours")):
        f = cut()
        set_layers(f.params, chosen)
        assert f.params["display"] == display and f.params["display"] in ft.CUT_DISPLAYS
        assert set(layers(f.params)) == set(chosen)
    f = cut(orientation="long")
    set_layers(f.params, ["mesh", "contours", "isolines"])
    assert f.describe() == "Längsschnitt (Mittelebene), Konturen, Isolinien und Vernetzung, Temperatur"


# ------------------------------------------------------------------- Zeichnen
def test_layers_are_drawn_together():
    f = cut()
    set_layers(f.params, ["contours", "isolines", "vectors", "mesh"])
    out, notes = scene(fluid(), f)
    assert notes == [] and names(out) == {"contours", "isolines", "vectors", "mesh"}
    set_layers(f.params, ["isolines"])                            # ohne Konturen: blasse Ebene als Hintergrund
    assert names(scene(fluid(), f)[0]) == {"plane", "isolines"}
    set_layers(f.params, [])
    assert names(scene(fluid(), f)[0]) == {"plane"}


def test_isoline_values_are_common_to_all_regions():
    f = cut(iso_count=4)
    set_layers(f.params, ["isolines"])
    out, notes = scene([fluid(0, 1), fluid(1, 5)], f)             # T 0…100 und 100…500
    lines = [m for n, m in out.items() if "isolines" in n]
    found = sorted({round(float(v), 1) for m in lines for v in np.asarray(m.point_data["T"])})
    lo, hi = ft.field_ranges([fluid(0, 1), fluid(1, 5)], [f])["T"]
    assert notes == [] and found == pytest.approx([lo + (hi - lo) * k / 5 for k in range(1, 5)], abs=0.2)


def test_region_without_isoline_is_no_problem():
    f = cut(iso_count=2, clim=[200.0, 500.0])                     # erster Bereich bleibt unter allen Linien
    set_layers(f.params, ["isolines"])
    out, notes = scene([fluid(0, 1), fluid(1, 5)], f)
    assert notes == [] and len([n for n in out if "isolines" in n]) == 1


def test_isolines_in_display_units():
    units.set_current(units.UnitSystem(temperature="K"))
    f = cut(iso_count=1, clim=[0.0, 100.0])
    set_layers(f.params, ["isolines"])
    m = next(m for n, m in scene(fluid(), f)[0].items() if "isolines" in n)
    assert np.allclose(m.point_data["T"], 50 + 273.15, atol=0.01)
    assert np.allclose(np.asarray(m.points)[:, 0], 0.5, atol=1e-3)


def test_vectors_only_in_fluids():
    f = cut()
    set_layers(f.params, ["vectors", "mesh"])
    out, notes = scene([fluid(), box(1.0, 1.5, solid=True)], f)
    assert notes == [] and len([n for n in out if "vectors" in n]) == 1 and len([n for n in out if "mesh" in n]) == 2


# ------------------------------------------------------------------- Vektoren
def split_arrows(glyphs):
    """Lage (x0, x1, y0, y1) je Pfeil; alle Pfeile haben gleich viele Punkte."""
    one = pv.Arrow(tip_length=0.35, tip_radius=0.2, shaft_radius=0.07).n_points
    pts = np.asarray(glyphs.points).reshape(-1, one, 3)
    return [(a[:, 0].min(), a[:, 0].max(), a[:, 1].min(), a[:, 1].max()) for a in pts]


def arrows(**kw):
    d = fluid()
    sec = d.internal.slice(normal=(0, 0, 1), origin=(0.5, 0.5, 0.5))
    g = vis.vector_glyphs(d.internal, sec, np.array([0, 0, 1.0]), **kw)
    return split_arrows(g)


def lengths(bounds):
    return sorted(b[1] - b[0] for b in bounds)


def test_vector_spacing():
    pts = arrows(spacing=0.2)
    assert len(pts) == 25
    ys = sorted({round((b[2] + b[3]) / 2, 3) for b in pts})
    assert np.diff(ys) == pytest.approx([0.2] * 4, abs=1e-3)


def test_vector_length_limits():
    """Wie in Flow: Pfeile über „Max“ sind so lang wie bei Max, unter „Min“ so lang wie bei Min."""
    free = lengths(arrows(spacing=0.2))                           # U = 0,2 … 1,8 m/s
    assert free[-1] / free[0] == pytest.approx(9.0, rel=0.02) and free[-1] == pytest.approx(0.3, rel=0.02)
    top = lengths(arrows(spacing=0.2, vmax=1.0))
    assert top[-1] == pytest.approx(top[-15], rel=1e-3) and top[-1] == pytest.approx(0.3, rel=0.02)
    low = lengths(arrows(spacing=0.2, vmin=1.0, vmax=1.8))
    assert low[0] == pytest.approx(0.3 * 1.0 / 1.8, rel=0.02) and low[0] == pytest.approx(low[14], rel=1e-3)


def test_tiny_spacing_is_limited():
    d = fluid()
    sec = d.internal.slice(normal=(0, 0, 1), origin=(0.5, 0.5, 0.5))
    n = vis.vector_glyphs(d.internal, sec, np.array([0, 0, 1.0]), spacing=1e-5).n_points
    assert n <= vis.MAX_VECTORS * 200


def test_vector_settings_reach_the_scene():
    f = cut(vector_spacing=0.2, vector_max=1.0)
    set_layers(f.params, ["vectors"])
    m = next(m for n, m in scene(fluid(), f)[0].items() if "vectors" in n)
    assert len(split_arrows(m)) == 25


# ------------------------------------------------------------------- Oberfläche
def test_surface_layers():
    f = ResultFeature("surface", "O", params={"field": "T"})
    assert layers(f.params) == ("contours",)                      # wie bisher
    assert names(scene(fluid(), f)[0]) == {"contours"}
    set_layers(f.params, ["contours", "isolines", "mesh"])
    assert names(scene(fluid(), f)[0]) == {"contours", "isolines", "mesh"} and "display" not in f.params


# ------------------------------------------------------------------- Eigenschaftenseite
@pytest.fixture
def editor():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    widgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
    app = widgets.QApplication.instance() or widgets.QApplication([])
    from cfd_studio.ui.feature_editor import FeatureEditor

    e = FeatureEditor()
    e.set_fields([("T", "Temperatur"), ("U_mag", "Geschwindigkeit")], {"T": (0.0, 100.0), "U_mag": (0.0, 2.0)},
                 (0.0, 0.2, -0.05, 0.05, 0.0, 0.1))
    yield e
    e.deleteLater()
    app.processEvents()


def shown_groups(e):
    return [t for t, g in e.groups.items() if not g.isHidden()]


def test_layer_buttons(editor):
    f = cut()
    editor.set_feature(f)
    assert [k for k, b in editor.layer_buttons.items() if b.isChecked()] == ["contours"]
    plain = ["Auswahl", "Anzeige", "Konturen", "Optionen", "Bereichsausschnitt"]           # Reihenfolge wie in Flow
    assert shown_groups(editor) == plain
    changes = []
    editor.changed.connect(lambda: changes.append(1))
    editor.layer_buttons["vectors"].click()
    editor.layer_buttons["isolines"].click()
    assert layers(f.params) == ("contours", "isolines", "vectors") and len(changes) == 2
    assert shown_groups(editor) == plain[:3] + ["Isolinien", "Vektoren"] + plain[3:]
    editor.iso_count.setValue(15)
    editor.vector_spacing.setValue(4.0)                           # mm in der Anzeige, m im Projekt
    editor.vector_max.setValue(1.5)
    assert f.params["iso_count"] == 15 and f.params["vector_spacing"] == pytest.approx(0.004)
    assert f.params["vector_max"] == 1.5 and f.params["vector_min"] is None
    editor.vector_spacing.setValue(0.0)                           # 0 = automatisch
    assert f.params["vector_spacing"] is None
    editor.set_feature(f)                                         # nochmals öffnen: gleiche Werte
    assert editor.vector_max.value() == 1.5 and editor.iso_count.value() == 15


def test_layers_per_kind(editor):
    editor.set_feature(ResultFeature("surface", "O"))
    assert [k for k, b in editor.layer_buttons.items() if not b.isHidden()] == list(editor.layer_buttons)  # wie Flow
    for kind in ("iso", "trajectories"):
        editor.set_feature(ResultFeature(kind, "X"))
        assert editor.layer_row.isHidden() or not editor._form_of[editor.layer_row].isRowVisible(editor.layer_row)
        assert "Isolinien" not in shown_groups(editor) and "Vektoren" not in shown_groups(editor)
    editor.set_feature(cut())
    assert not editor.layer_buttons["vectors"].isHidden()


def test_exact_position(editor):
    f = cut(orientation="x", position=0.5)
    editor.set_feature(f)
    assert editor.place.value() == pytest.approx(100.0)           # x = 0 … 200 mm
    editor.place.setValue(33.3)
    assert f.params["position"] == pytest.approx(0.1665)
    editor.layer_buttons["mesh"].click()                          # andere Änderung rundet die Lage nicht
    editor.levels.setValue(12)
    assert f.params["position"] == pytest.approx(0.1665)
    editor.position.setValue(40)
    assert f.params["position"] == pytest.approx(0.4) and editor.place.value() == pytest.approx(80.0)
    editor.orientation.setCurrentIndex(editor.orientation.findData("y"))
    assert editor.place.value() == pytest.approx(-10.0)           # gleiche relative Lage, andere Achse
    editor.orientation.setCurrentIndex(editor.orientation.findData("flow"))
    assert not editor._form_of[editor.place].isRowVisible(editor.place)       # Lage entlang des Strömungswegs
    editor.orientation.setCurrentIndex(editor.orientation.findData("long"))
    assert editor.place.value() == pytest.approx(-10.0)           # kürzeste Abmessung: y


def test_position_matches_the_drawn_plane(editor):
    f = cut(orientation="x")
    editor._bounds = tuple(fluid().internal.bounds)
    editor.set_feature(f)
    editor.place.setValue(250.0)
    m = next(m for n, m in scene(fluid(), f)[0].items() if "contours" in n)
    assert np.allclose(np.asarray(m.points)[:, 0], 0.25, atol=1e-6)


# ------------------------------------------------------------------- Oberfläche auf gewählten Flächen
from cfd_studio.tests.test_result_parameters import context  # noqa: E402, F401


def surface(areas, **params):
    return ResultFeature("surface", "O", params={"field": "T", "areas": areas, **params})


def test_surface_on_selected_faces(context):  # noqa: F811
    data = [r.data for r in context.regions]
    everything = scene(data, surface(None), context=context)[0]
    assert len(everything) == 2                                   # wie bisher: alle Wände beider Bereiche
    out, notes = scene(data, surface(["aus"]), context=context)
    assert notes == [] and list(out) == ["0_0|contours"]          # nur der Bereich, zu dem die Fläche gehört
    m = out["0_0|contours"]
    assert m.area == pytest.approx(1.0) and np.allclose(np.asarray(m.points)[:, 0], 1.0)
    both = scene(data, surface(["ein", "aus"]), context=context)[0]["0_0|contours"]
    assert both.area == pytest.approx(2.0)


def test_surface_on_opening_without_wall(context):  # noqa: F811
    """Ein- und Auslass gehören nicht zur Wand, lassen sich aber wie die Deckel in Flow darstellen."""
    d = context.regions[0].data
    x = np.asarray(d.wall.cell_centers().points)[:, 0]
    d.wall = d.wall.extract_cells(x > 1e-6).extract_surface(algorithm="dataset_surface")
    m = scene([d], surface(["ein"]), context=context)[0]["0_0|contours"]
    assert m.area == pytest.approx(1.0) and np.allclose(np.asarray(m.points)[:, 0], 0.0)
    out, notes = scene([d], surface(["ein", "aus"]), context=context)
    assert notes == [] and sum(m.area for m in out.values()) == pytest.approx(2.0)


def test_surface_selection_problems_are_explained(context):  # noqa: F811
    data = [r.data for r in context.regions]
    assert "keine Fläche gewählt" in scene(data, surface([]), context=context)[1][0]
    assert "gibt es in diesem Modell nicht" in scene(data, surface(["weg"]), context=context)[1][0]
    assert "gibt es in diesem Modell nicht" in scene(data, surface(["aus"]))[1][0]        # ohne Modellflächen


def test_selected_faces_do_not_grey_out_solids(context):  # noqa: F811
    """Festkörper ohne die Größe werden grau gezeichnet, bei gewählten Flächen aber nicht ganz."""
    data = [r.data for r in context.regions]
    p = pv.Plotter(off_screen=True)
    render_features(p, data, [surface(["aus"], field="U_mag")], show_outline=False, context=context)
    assert [n for n, a in p.actors.items() if isinstance(a, pv.Actor) and "|" not in n] == []
    p.close()


def test_area_under_a_point(context):  # noqa: F811
    assert context.area_at((1.001, 0.4, 0.4)).key == "aus"
    assert context.area_at((0.5, 1.0, 0.5)).key == "rest"


def test_surface_page_selects_faces(editor, context):  # noqa: F811
    editor.parameter.context = lambda: context
    f = surface(None)
    editor.set_feature(f)
    assert editor.all_faces.isChecked() and editor.areas.isHidden()
    editor.all_faces.setChecked(False)
    assert not editor.areas.isHidden() and f.params["areas"] == []
    assert [editor.areas.item(i).text() for i in range(3)] == ["Öffnung ein", "Wand x = 1", "Seiten"]
    editor.areas.item(1).setCheckState(__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.Checked)
    assert f.params["areas"] == ["aus"] and f.describe().startswith("1 Fläche")
    assert editor.take_point((0.0, 0.5, 0.5)) and f.params["areas"] == ["ein", "aus"]      # Doppelklick wählt dazu
    assert editor.take_point((1.0, 0.5, 0.5)) and f.params["areas"] == ["ein"]             # und wieder ab
    editor.all_faces.setChecked(True)
    assert f.params["areas"] is None and editor.areas.isHidden()
    assert editor.take_point((1.0, 0.5, 0.5)) and f.params["areas"] == ["aus"]             # aus „alle“: nur diese
    assert not editor.all_faces.isChecked()
    editor.set_feature(cut())
    assert editor.areas.isHidden() and not editor.take_point((1.0, 0.5, 0.5))


def test_double_click_selects_area_for_parameter(editor, context):  # noqa: F811
    editor.parameter.context = lambda: context
    f = ResultFeature("area", "F")
    editor.set_feature(f)
    assert editor.take_point((1.0, 0.5, 0.5)) and f.params["areas"] == ["aus"]
    assert editor.parameter.result.rows


# ------------------------------------------------------------------- Isofläche
def iso(**params):
    return ResultFeature("iso", "I", params={"field": "T", **params})


def test_isosurface_second_value():
    m = scene(fluid(), iso(value=25.0))[0]["0_0|iso"]
    assert np.allclose(np.asarray(m.points)[:, 0], 0.25, atol=1e-3)
    m = scene(fluid(), iso(value=25.0, value2=75.0))[0]["0_0|iso"]
    assert {round(float(x), 2) for x in np.asarray(m.points)[:, 0]} == {0.25, 0.75}
    assert "25 °C und 75 °C" in iso(value=25.0, value2=75.0).describe()


def test_isosurface_coloured_by_another_quantity():
    """Wie in Flow: Fläche gleicher Temperatur, eingefärbt nach der Geschwindigkeit."""
    f = iso(value=50.0, color_field="U_mag")
    assert set(ft.field_ranges(fluid(), [f])) == {"T", "U_mag"}
    p = pv.Plotter(off_screen=True)
    assert render_features(p, fluid(), [f], show_outline=False) == []
    a = p.actors["0_0|iso"]
    assert a.mapper.scalar_visibility and a.mapper.array_name == "U_mag" and len(p.scalar_bars) == 1
    assert a.mapper.scalar_range == pytest.approx(ft.field_ranges(fluid(), [f])["U_mag"])
    p.close()
    assert ft.shown_field(f) == "U_mag" and ft.shown_field(iso()) is None and ft.shown_field(cut()) == "T"


def test_colour_missing_in_one_region():
    """Festkörper kennt keine Geschwindigkeit: dort einfarbig, ohne Hinweis."""
    out, notes = scene([fluid(), box(1.0, 1.5, solid=True)], iso(value=100.0, value2=120.0, color_field="U_mag"))
    assert notes == [] and set(out) >= {"0_1|iso"}


def test_isosurface_as_grid():
    p = pv.Plotter(off_screen=True)
    render_features(p, fluid(), [iso(value=50.0, grid=True)], show_outline=False)
    assert p.actors["0_0|iso"].prop.style.lower() == "wireframe"
    p.close()


def test_field_change_at_the_colour_bar():
    """Klick auf den Titel der Farbskala: bei der Isofläche wechselt die Farbe, nicht die Größe der Fläche."""
    f, c = iso(value=50.0, color_field="U_mag"), cut(field="U_mag")
    plain = iso(value=1.0, field="U_mag")
    ft.change_shown_field([f, c, plain], "U_mag", "p_pa")
    assert f.params["field"] == "T" and f.params["color_field"] == "p_pa" and c.params["field"] == "p_pa"
    assert plain.params["field"] == "U_mag"                       # hat keine Farbskala
    fixed = cut(field="T", clim=[20.0, 80.0])
    ft.change_shown_field([fixed], "T", "p_pa")
    assert fixed.params["clim"] is None                           # 20 … 80 °C sind kein Druckbereich


def test_isosurface_page(editor):
    f = iso()
    editor.set_feature(f)
    assert not editor.second.isChecked() and not editor.value2.isEnabled()
    editor.value.setValue(30.0)
    editor.second.setChecked(True)
    assert f.params["value"] == 30.0 and f.params["value2"] == editor.value2.value() != 30.0
    editor.value2.setValue(70.0)
    editor.color_field.setCurrentIndex(editor.color_field.findData("U_mag"))
    editor.grid.setChecked(True)
    assert (f.params["value2"], f.params["color_field"], f.params["grid"]) == (70.0, "U_mag", True)
    editor.set_feature(f)
    assert editor.value2.value() == 70.0 and editor.color_field.currentData() == "U_mag" and editor.grid.isChecked()
    editor.field.setCurrentIndex(editor.field.findData("U_mag"))              # andere Größe: Werte neu vorschlagen
    assert f.params["value"] is None and f.params["value2"] is None and not editor.second.isChecked()
    editor.color_field.setCurrentIndex(0)
    assert f.params["color_field"] is None and editor.color_field.currentText() == "Einfarbig"


# ------------------------------------------------------------------- Strömungsbahnen
def paths(areas=None, **params):
    return ResultFeature("trajectories", "B", params={"field": "U_mag", "count": 20, "areas": areas, **params})


def channel():
    """Kanal 0…1 m, Strömung in +x mit 1 m/s; Einlass bei x = 0."""
    d = box(wall_flux=1.0)
    for data, n in ((d.internal.point_data, d.internal.n_points), (d.internal.cell_data, d.internal.n_cells)):
        data["U"] = np.tile([1.0, 0.0, 0.0], (n, 1))
        data["U_mag"] = np.ones(n)
    x = np.asarray(d.wall.cell_centers().points)[:, 0]
    d.inlet = d.wall.extract_cells(x < 1e-6).extract_surface(algorithm="dataset_surface")
    return d


@pytest.fixture
def flow_context(context):  # noqa: F811
    from cfd_studio.postprocessing import parameters as par

    context.regions[0] = par.Region("abgas", channel())
    return context


def drawn(ctx, f):
    out, notes = scene([r.data for r in ctx.regions], f, context=ctx)
    assert notes == [], notes
    return out["0_0|paths"]


def test_paths_from_the_inlet_as_before(flow_context):
    m = drawn(flow_context, paths())
    assert m.bounds[0] < 0.1 and m.bounds[1] > 0.95


def test_paths_start_at_selected_faces(flow_context):
    """Vom Auslass aus rückwärts: Woher kommt die Strömung? Vorwärts geht es dort nicht weiter."""
    for direction in ("backward", "both"):
        m = drawn(flow_context, paths(["aus"], direction=direction))
        assert m.bounds[0] < 0.05 and m.bounds[1] > 0.9, direction
    notes = scene([r.data for r in flow_context.regions], paths(["aus"], direction="forward"), context=flow_context)[1]
    assert len(notes) == 1 and "in dieser Richtung" in notes[0]
    side = drawn(flow_context, paths(["rest"], direction="both"))           # Wände: Start knapp davor im Fluid
    assert side.bounds[0] < 0.05 and side.bounds[1] > 0.95


def test_path_count(flow_context):
    d = flow_context.regions[0].data
    lines = vis.streamlines_from(d, [flow_context.surface.extract_cells(range(2)).extract_surface()], 30, "both")
    starts = {tuple(np.round(p[1:], 4)) for p in np.asarray(lines.points)}
    assert len(starts) == 30                                      # auch auf groben Flächen mit zwei Dreiecken


def test_path_styles(flow_context):
    tubes = drawn(flow_context, paths())
    lines = drawn(flow_context, paths(style="lines"))
    bands = drawn(flow_context, paths(style="bands"))
    assert lines.n_lines > 0 and tubes.n_lines == bands.n_lines == 0
    assert 0 < bands.n_points < tubes.n_points


def test_path_problems_are_explained(flow_context):
    data = [r.data for r in flow_context.regions]
    assert "keine Fläche gewählt" in scene(data, paths([]), context=flow_context)[1][0]
    solid_only = [a for a in flow_context.areas]
    from cfd_studio.postprocessing import parameters as par

    flow_context.areas = solid_only + [par.Area("stahl", "Stahl außen", 1, (1,))]
    assert "kein Fluid" in scene(data, paths(["stahl"]), context=flow_context)[1][0]


def test_paths_page(editor, flow_context):
    from cfd_studio.postprocessing import parameters as par

    flow_context.areas.append(par.Area("stahl", "Stahl außen", 1, (1,)))
    editor.parameter.context = lambda: flow_context
    f = paths()
    editor.set_feature(f)
    assert editor.all_faces.text() == "Ab Einlass" and editor.all_faces.isChecked()
    assert not editor._form_of[editor.direction].isRowVisible(editor.direction)
    assert "20 Bahnen ab Einlass" in f.describe()
    editor.all_faces.setChecked(False)
    assert [editor.areas.item(i).text() for i in range(editor.areas.count())] == ["Öffnung ein", "Wand x = 1", "Seiten"]
    assert editor._form_of[editor.direction].isRowVisible(editor.direction)
    assert editor.wants_face() and editor.take_point((1.0, 0.5, 0.5)) and f.params["areas"] == ["aus"]
    editor.direction_buttons["backward"].click()
    editor.path_style.setCurrentIndex(editor.path_style.findData("bands"))
    assert f.params["direction"] == "backward" and f.params["style"] == "bands"
    assert "20 Bahnen ab 1 Fläche" in f.describe()
    editor.set_feature(ResultFeature("surface", "O"))
    assert editor.all_faces.text() == "Alle Flächen verwenden"
    assert not editor._form_of[editor.path_style].isRowVisible(editor.path_style)


# ------------------------------------------------------------------- Randfälle
def test_position_row_of_saved_flow_cut(editor):
    """„Quer zur Strömung“ hat keine Koordinate, auch nicht beim erneuten Öffnen oder Größenwechsel."""
    f = cut(orientation="flow")
    editor.set_feature(f)
    row = lambda: editor._form_of[editor.place].isRowVisible(editor.place)  # noqa: E731
    assert not row()
    editor.field.setCurrentIndex(editor.field.findData("U_mag"))
    assert f.params["field"] == "U_mag" and not row()
    editor.set_feature(cut(orientation="x"))
    assert row()


def test_plots_with_the_same_name_are_both_drawn():
    p = pv.Plotter(off_screen=True)
    same = [cut("Temperatur"), cut("Temperatur", orientation="x"),
            ResultFeature("point", "P", params={"point": [0.2, 0.5, 0.5]}),
            ResultFeature("point", "P", params={"point": [0.8, 0.5, 0.5]})]
    from cfd_studio.postprocessing import parameters as par

    d = fluid()
    render_features(p, d, same, show_outline=False, context=par.Context([par.Region("a", d)]))
    assert len([n for n in p.actors if n.endswith("|contours")]) == 2
    assert len([n for n in p.actors if n.startswith("param_")]) == 2
    p.close()


def test_isolines_follow_the_colour_bar():
    """Min/Max an der Farbskala (Anzeigeeinheiten) gilt auch für die Lage der Isolinien."""
    units.set_current(units.UnitSystem(temperature="K"))
    f = cut(iso_count=1)
    set_layers(f.params, ["isolines"])
    out, _ = scene(fluid(), f, bar_ranges={"T": (273.15 + 20, 273.15 + 40)})
    m = next(m for n, m in out.items() if "isolines" in n)
    assert np.allclose(np.asarray(m.points)[:, 0], 0.30, atol=1e-3)
