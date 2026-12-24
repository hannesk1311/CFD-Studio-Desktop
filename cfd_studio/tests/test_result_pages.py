"""Eigenschaftenseiten der Darstellungen: Bedienung über die Felder der Seite, wie in SolidWorks Flow."""
import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pv = pytest.importorskip("pyvista")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtWidgets import QApplication  # noqa: E402

from cfd_studio.postprocessing import features as ft  # noqa: E402
from cfd_studio.postprocessing import parameters as par  # noqa: E402
from cfd_studio.postprocessing import crop, paths  # noqa: E402
from cfd_studio.tests.test_property_manager import panel, window  # noqa: E402, F401
from cfd_studio.tests.test_trajectories_options import channel  # noqa: E402
from cfd_studio.ui.feature_editor import FeatureEditor  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def real_wall():
    """Kanal, dessen Wand nur trägt, was OpenFOAM auf den Rand schreibt: U (Haftbedingung), p und T."""
    d = channel()
    for data in (d.wall.point_data, d.wall.cell_data):
        data["U"] = np.zeros_like(np.asarray(data["U"]))
        del data["U_mag"]
    return d


def drawn(feat, data):
    p = pv.Plotter(off_screen=True)
    notes = ft.render_features(p, data, [feat], show_outline=False)
    actors = dict(p.renderer.actors)
    p.close()
    return actors, notes


def editor_for(data, fields=("U_mag", "vx", "vorticity", "T")):
    e = FeatureEditor()
    e.parameter.context = lambda: par.Context([par.Region("Luft", data)])
    e.set_fields([(k, k) for k in fields], {k: (0.0, 1.0) for k in fields}, data.internal.bounds)
    return e


def keys(combo):
    return [combo.itemData(i) for i in range(combo.count())]


def test_cut_opacity_is_set_from_the_page(app):
    d = channel()
    e = editor_for(d)
    f = ft.ResultFeature("cut", "S", params={"field": "T"})
    e.set_feature(f)
    e.opacity.setValue(40)
    assert f.params["opacity"] == pytest.approx(0.4)
    actors, notes = drawn(f, d)
    assert notes == [] and actors["0_0|contours"].prop.opacity == pytest.approx(0.4)


def test_surface_offers_only_quantities_on_the_wall(app):
    e = editor_for(real_wall())
    e.set_feature(ft.ResultFeature("surface", "O", params={"field": "T"}))
    assert keys(e.field) == ["U_mag", "vx", "T"]                   # Wirbelstärke gibt es nur im Inneren
    e.set_feature(ft.ResultFeature("cut", "S", params={"field": "T"}))
    assert keys(e.field) == ["U_mag", "vx", "vorticity", "T"]


def test_surface_speed_on_a_real_wall(app):
    """Die Geschwindigkeit steht zur Wahl und muss dann auch gezeichnet werden (Haftbedingung: 0)."""
    d = real_wall()
    actors, notes = drawn(ft.ResultFeature("surface", "O", params={"field": "U_mag"}), d)
    assert notes == [] and "0_0|contours" in actors
    assert np.allclose(d.wall.point_data["U_mag"], 0.0)


def ask_for_face(view):
    f = view.insert_feature("cut")
    view.feature_editor.face_btn.click()
    assert view.view3d.cuts.waiting is f
    return f


@pytest.mark.parametrize("leave", ["ok", "cancel", "delete", "other"])
@pytest.mark.parametrize("which", ["window", "panel"])
def test_leaving_the_page_ends_the_face_request(request, which, leave):
    """Sonst legt der nächste Klick in der Grafik eine Ebene um, deren Seite längst zu ist."""
    view = request.getfixturevalue(which)
    ask_for_face(view)
    title = view.view3d.title.text()
    assert "anklicken" in title
    if leave == "ok":
        view.sidebar.ok_btn.click()
    elif leave == "cancel":
        view.sidebar.cancel_btn.click()
    elif leave == "delete":
        view.feature_editor.delete_btn.click()
    else:
        view.insert_feature("surface")
    assert view.view3d.cuts.waiting is None
    assert "anklicken" not in view.view3d.title.text()


# ------------------------------------------------------------------- Aufbau wie in Flow

def shown_groups(editor):
    return [title for title, g in editor.groups.items() if g.isVisibleTo(editor)]


def shown_rows(editor, group):
    """Beschriftungen und Felder der sichtbaren Zeilen einer Gruppe in Seitenreihenfolge."""
    widgets = editor._rows.widgets
    names = {w: n for n, w in widgets.items()}
    form = editor._rows._forms[group]
    found = []
    for row in range(form.rowCount()):
        for role in (form.ItemRole.SpanningRole, form.ItemRole.FieldRole):
            item = form.itemAt(row, role)
            if item is not None and item.widget() in names and form.isRowVisible(row):
                found.append(names[item.widget()])
                break                                            # breite Zeilen melden sich in beiden Rollen
    return found


def page(kind, data=None, **params):
    e = editor_for(data or channel())
    f = ft.new_feature(kind, [])
    f.params.update(params)
    e.set_feature(f)
    return e, f


@pytest.mark.parametrize("kind, params, groups", [
    ("cut", {}, ["Auswahl", "Anzeige", "Konturen", "Optionen", "Bereichsausschnitt"]),
    ("cut", {"layers": ["contours", "isolines", "vectors", "streamlines", "mesh"]},
     ["Auswahl", "Anzeige", "Konturen", "Isolinien", "Vektoren", "Stromlinien", "Optionen", "Bereichsausschnitt"]),
    ("surface", {"layers": ["contours", "vectors", "streamlines"]},
     ["Auswahl", "Anzeige", "Konturen", "Vektoren", "Stromlinien", "Optionen", "Bereichsausschnitt"]),
    ("trajectories", {}, ["Startpunkte", "Erscheinungsbild", "Zwangsbedingungen", "Bereichsausschnitt"]),
    ("iso", {}, ["Auswahl", "Darstellung"]),
    ("point", {}, []),
])
def test_groups_like_flow(app, kind, params, groups):
    e, _f = page(kind, **params)
    assert shown_groups(e) == groups


def test_rows_move_with_the_kind(app):
    """Jedes Feld gibt es nur einmal; beim Wechsel der Art liegt es in der passenden Gruppe und Reihenfolge."""
    e, _f = page("cut")
    assert shown_rows(e, "Auswahl") == ["select_row", "orientation", "place", "pos_row"]
    assert shown_rows(e, "Konturen") == ["field", "levels_row", "own_scales", "fixed", "clim_row", "profile"]
    e.set_feature(ft.new_feature("trajectories", []))
    assert shown_rows(e, "Startpunkte") == ["source_row", "all_faces", "mesh_based", "count", "spacing"]
    assert shown_rows(e, "Erscheinungsbild") == ["path_style", "width", "arrows", "path_color", "field",
                                                 "levels_row", "own_scales", "fixed", "clim_row", "opacity"]
    assert shown_rows(e, "Zwangsbedingungen") == ["max_length", "max_time"]
    assert not e.groups["Konturen"].isVisibleTo(e)
    e.set_feature(ft.new_feature("iso", []))
    assert shown_rows(e, "Auswahl") == ["field"] and "value" in shown_rows(e, "Darstellung")
    e.set_feature(ft.new_feature("surface", []))
    assert shown_rows(e, "Auswahl") == ["all_faces"] and shown_rows(e, "Optionen") == ["opacity"]
    assert e.all_faces.text() == "Alle Flächen verwenden"
    assert not e.groups["Optionen"].expanded() and not e.groups["Bereichsausschnitt"].expanded()


def test_layer_toggles_are_named_like_flow(app):
    e, _f = page("cut")
    assert [b.text() for b in e.layer_buttons.values()] == ["Konturen", "Isolinien", "Vektoren", "Stromlinien",
                                                            "Vernetzung"]
    assert all(not b.icon().isNull() for b in e.layer_buttons.values())


def test_new_items_have_twenty_levels_old_ones_stay_smooth(app):
    assert [ft.new_feature(k, []).params["levels"] for k in ("cut", "surface", "trajectories")] == [20, 20, 20]
    assert ft.ResultFeature("cut", "alt", params={"field": "T"}).params["levels"] == 0
    e, f = page("cut")
    assert e.levels.value() == 20 == e.level_slider.value()
    e.level_slider.setValue(8)
    assert f.params["levels"] == 8 == e.levels.value()


def test_line_count_of_the_cut(app):
    e, f = page("cut", layers=["streamlines"])
    assert e.stream_count.value() == 60
    e.stream_count.setValue(12)
    assert f.params["stream_count"] == 12


# ------------------------------------------------------------------- Bereichsausschnitt

def test_crop_limits_what_is_drawn(app):
    d = channel()                                                     # 100 × 20 × 20 mm
    e, f = page("cut", d, layers=["contours", "vectors", "streamlines", "mesh"], orientation="z")
    assert [e.crop[i].value() for i in range(6)] == pytest.approx([0, 100, 0, 20, 0, 20])
    e.crop[1].setValue(40)                                            # X max
    assert f.params["crop"] == [None, 0.04, None, None, None, None]
    actors, notes = drawn(f, d)
    assert notes == []
    for name, actor in actors.items():
        if name.startswith("0_"):
            slack = 0.002 if "vectors" in name else 1e-4     # Pfeile stehen im Ausschnitt, ihre Spitze ragt vor
            assert actor.bounds[1] <= 0.04 + slack, name
    e.crop_reset.click()
    assert f.params["crop"] is None and e.crop[1].value() == pytest.approx(100)
    assert drawn(f, d)[0]["0_0|contours"].bounds[1] == pytest.approx(0.1)


@pytest.mark.parametrize("kind", ["surface", "trajectories"])
def test_crop_of_surfaces_and_paths(app, kind):
    d = channel()
    f = ft.new_feature(kind, [])
    f.params.update(field="T", crop=[0.02, 0.05, None, None, None, None])
    if kind == "trajectories":
        f.params.update(arrows=True, count=10)
    actors, notes = drawn(f, d)
    own = {n: a for n, a in actors.items() if n.startswith("0_")}
    assert notes == [] and own
    for name, actor in own.items():
        slack = 0.004 if "arrows" in name else 1e-4                  # Pfeilspitzen ragen um ihre Länge über
        assert actor.bounds[0] >= 0.02 - slack and actor.bounds[1] <= 0.05 + slack, name


def test_crop_that_leaves_nothing_says_so(app):
    d = channel()
    for kind, words in (("cut", "Ebene"), ("surface", "Flächen"), ("trajectories", "Stromlinien")):
        f = ft.new_feature(kind, [])
        f.params.update(field="T", orientation="z", crop=[None, -1.0, None, None, None, None])
        actors, notes = drawn(f, d)
        assert any("Bereichsausschnitt" in n and words in n for n in notes), (kind, notes)
        assert not any(n.startswith("0_") for n in actors)


def test_crop_keeps_quads():
    """``clip_box`` würde alle Zellen zerlegen; die Vernetzung soll nach dem Ausschnitt aussehen wie vorher."""
    plane = pv.Plane(i_size=1, j_size=1, i_resolution=10, j_resolution=10)
    cut = crop.clip(plane, [-0.2, 0.2, None, None, None, None])
    assert cut.n_cells and {cut.get_cell(i).n_points for i in range(cut.n_cells)} <= {4}


@pytest.mark.parametrize("which", ["window", "panel"])
def test_cancel_takes_back_the_crop(request, which):
    view = request.getfixturevalue(which)
    f = view.insert_feature("cut")
    view.feature_editor.set_fields([("T", "T")], {"T": (0.0, 1.0)}, (0.0, 0.1, 0.0, 0.02, 0.0, 0.02))
    view.feature_editor.crop[1].setValue(40)
    assert f.params["crop"] == [None, 0.04, None, None, None, None]
    view.sidebar.cancel_btn.click()
    assert all(x.params.get("crop") is None for x in view_features(view))


def view_features(view):
    return view.project.result_features if hasattr(view.project, "result_features") else view.features()


# ------------------------------------------------------------------- Stromlinien: Darstellung

def test_path_styles_of_flow(app):
    e, f = page("trajectories")
    assert [e.path_style.itemText(i) for i in range(e.path_style.count())] == [
        "Rohre", "Linien", "Linien mit Pfeilen", "Bänder", "Kugeln", "Pfeile", "Pfeile (flach)"]
    width_row = lambda: e._form_of[e.path_width].isRowVisible(e.path_width)
    arrow_row = lambda: e._form_of[e.arrows].isRowVisible(e.arrows)
    assert width_row() and arrow_row()

    e.path_style.setCurrentIndex(e.path_style.findData("lines_arrows"))
    assert (f.params["style"], f.params["arrows"]) == ("lines", True)
    assert not width_row() and not arrow_row()
    e.path_style.setCurrentIndex(e.path_style.findData("lines"))
    assert (f.params["style"], f.params["arrows"]) == ("lines", False)
    e.path_style.setCurrentIndex(e.path_style.findData("bands"))
    assert (f.params["style"], f.params["arrows"]) == ("bands", False)
    assert width_row() and arrow_row()
    e.arrows.setChecked(True)
    e.path_style.setCurrentIndex(e.path_style.findData("spheres"))
    assert f.params["style"] == "spheres" and width_row() and not arrow_row()
    e.set_feature(ft.ResultFeature("trajectories", "alt", params={"style": "lines", "arrows": True}))
    assert e.path_style.currentData() == "lines_arrows"


@pytest.mark.parametrize("style", list(ft.PATH_STYLES))
def test_every_path_style_draws(app, style):
    d = channel()
    f = ft.new_feature("trajectories", [])
    f.params.update(field="T", count=10, style="lines" if style == "lines_arrows" else style,
                    arrows=style == "lines_arrows")
    actors, notes = drawn(f, d)
    assert notes == [] and "0_0|paths" in actors
    assert ("0_0|arrows" in actors) == (style == "lines_arrows")


def test_width_of_tubes_and_markers(app):
    d = channel()
    lines = ft.trajectory_lines(d, ft.new_feature("trajectories", []), None)
    for style in ft.MARKER_STYLES:
        small = paths.markers(lines, style, 0.1, width=0.001)
        big = paths.markers(lines, style, 0.1, width=0.004)
        assert small.n_points and big.bounds[3] - big.bounds[2] > small.bounds[3] - small.bounds[2]
    e, f = page("trajectories", d)
    e.path_width.setValue(3)
    assert f.params["width"] == pytest.approx(0.003)
    wide = drawn(f, d)[0]["0_0|paths"].bounds
    e.path_width.setValue(0)
    assert f.params["width"] is None
    thin = drawn(f, d)[0]["0_0|paths"].bounds
    assert wide[3] - wide[2] > thin[3] - thin[2]


def test_longest_time_ends_the_paths_exactly_there(app):
    d = channel()                                                     # 2 m/s: 0,01 s sind 20 mm
    f = ft.new_feature("trajectories", [])
    f.params.update(field="T", count=10)
    full = ft.trajectory_lines(d, f, None)
    f.params["max_time"] = 0.01
    short = ft.trajectory_lines(d, f, None)
    assert short.n_lines == full.n_lines and short.n_points < full.n_points
    for ids in paths._lines(short):
        time = np.abs(np.asarray(short.point_data["IntegrationTime"])[ids])
        x = np.asarray(short.points)[ids, 0]
        assert time.max() - time.min() == pytest.approx(0.01, rel=1e-4)
        assert x.max() - x.min() == pytest.approx(0.02, rel=1e-3)
    assert set(np.asarray(short.cell_data["ReasonForTermination"])) == {paths.OUT_OF_TIME}
    e, g = page("trajectories", d)
    e.max_time.setValue(0.5)
    assert g.params["max_time"] == pytest.approx(0.5)


def test_particle_study_ignores_the_drawn_time_limit(app):
    d = channel()
    f = ft.new_feature("trajectories", [])
    f.params.update(count=10, max_time=0.001)
    from cfd_studio.ui.particle_study_dialog import ParticleStudyDialog

    dialog = ParticleStudyDialog([d], None, [f], [])
    dialog.source.setCurrentIndex(dialog.source.count() - 1)
    assert dialog._feature().params["max_time"] is None
