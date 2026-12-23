"""Seite „Stromlinien“ wie in Flow: Richtungsknöpfe, Startpunkte an Koordinaten oder entlang einer Linie,
Punktabstand, netzbasierte Punkte und Deckkraft."""
import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pv = pytest.importorskip("pyvista")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtWidgets import QApplication  # noqa: E402

from cfd_studio.postprocessing import features as ft  # noqa: E402
from cfd_studio.postprocessing import particle_study  # noqa: E402
from cfd_studio.postprocessing import visualization as vis  # noqa: E402
from cfd_studio.tests.test_trajectories_options import channel  # noqa: E402
from cfd_studio.ui.feature_editor import FeatureEditor  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def data():
    """Kanal 100 × 20 × 20 mm mit 2 m/s in x; auf den Wänden steht das Fluid."""
    d = channel()
    pts = np.asarray(d.internal.points)
    wall = (np.abs(pts[:, 1] - 0.01) > 0.0099) | (np.abs(pts[:, 2] - 0.01) > 0.0099)
    u = np.asarray(d.internal.point_data["U"]).copy()
    u[wall] = 0.0
    d.internal.point_data["U"] = u
    return d


def traj(**params) -> ft.ResultFeature:
    return ft.ResultFeature("trajectories", "B", params={"field": "T", "count": 10, **params})


def starts(lines) -> np.ndarray:
    """Erster Punkt jeder Bahn."""
    out, cells, i = [], np.asarray(lines.lines), 0
    while i < len(cells):
        out.append(lines.points[cells[i + 1]])
        i += cells[i] + 1
    return np.array(out)


def test_old_projects_trace_the_same_lines():
    old = ft.ResultFeature("trajectories", "alt", params={"field": "T", "count": 10})
    assert old.params["source"] == "faces" and old.params["direction"] == "both" and old.params["opacity"] == 1.0
    assert old.describe().startswith("10 Bahnen ab Einlass")
    d = data()
    assert np.allclose(ft.trajectory_lines(d, old).points, vis.streamlines(d, 10).points)


def test_start_points_at_coordinates():
    d = data()
    feature = traj(source="points", direction="forward",
                   points=[[0.03, 0.01, 0.01], [0.05, 0.005, 0.015], [0.5, 0.5, 0.5]])      # der dritte liegt außerhalb
    first = starts(ft.trajectory_lines(d, feature))
    assert len(first) == 2 and np.allclose(sorted(first[:, 0]), (0.03, 0.05), atol=1e-6)
    on_wall = starts(ft.trajectory_lines(d, traj(source="points", direction="forward", points=[[0.03, 0.0, 0.01]])))
    assert len(on_wall) == 1 and 0.0005 < on_wall[0, 1] < 0.003           # rückt von der Wand in die Zelle
    assert feature.describe().startswith("Bahnen ab 3 Punkten")


def test_start_points_along_a_line():
    d = data()
    line = [[0.02, 0.01, 0.002], [0.02, 0.01, 0.018]]
    first = starts(ft.trajectory_lines(d, traj(source="line", line=line, count=5, direction="forward")))
    assert np.allclose(first[:, 0], 0.02) and np.allclose(np.sort(first[:, 2]), np.linspace(0.002, 0.018, 5))
    spaced = starts(ft.trajectory_lines(d, traj(source="line", line=line, spacing=0.004, direction="forward")))
    assert np.allclose(np.sort(spaced[:, 2]), (0.002, 0.006, 0.010, 0.014, 0.018))
    both = ft.trajectory_lines(d, traj(source="line", line=line, count=5))
    assert both.points[:, 0].min() < 0.005 and both.points[:, 0].max() > 0.095        # vor und zurück


def test_missing_start_points_are_reported():
    p = pv.Plotter(off_screen=True)
    notes = ft.render_features(p, data(), [traj(source="points"), traj(source="line"),
                                           traj(source="points", points=[[1.0, 1.0, 1.0]])], show_outline=False)
    p.close()
    assert [n.split(": ", 1)[1] for n in notes] == [
        "noch keine Startpunkte", "noch keine Linie", "die Startpunkte liegen nicht im Fluid"]


def test_spacing_and_mesh_based_points_on_the_inlet():
    d = data()
    spaced = ft.trajectory_lines(d, traj(spacing=0.005))
    assert 12 <= spaced.n_lines <= 30                              # 20 × 20 mm im Abstand 5 mm
    first = starts(spaced)
    gaps = np.linalg.norm(first[:, None] - first[None], axis=2)
    assert gaps[gaps > 0].min() > 0.001
    assert ft.trajectory_lines(d, traj(spacing=0.0025)).n_lines > 2 * spaced.n_lines
    meshed = starts(ft.trajectory_lines(d, traj(mesh_based=True, count=5)))
    assert len(meshed) > 30 and meshed[:, 0].max() < 0.003        # eine je Netzfläche des Einlasses (64)
    assert traj(mesh_based=True).describe().startswith("Bahnen je Netzfläche ab Einlass")
    assert traj(spacing=0.0025).describe().startswith("Bahnen alle 2,5 mm ab Einlass")


def test_particle_study_keeps_its_own_count():
    rows, _summary = particle_study.study([data()], traj(mesh_based=True, spacing=0.005, count=7))
    assert len(rows) == 7


def test_opacity_of_the_paths():
    p = pv.Plotter(off_screen=True)
    assert ft.render_features(p, data(), [traj(opacity=0.4)], show_outline=False) == []
    assert p.renderer.actors["0_0|paths"].prop.opacity == pytest.approx(0.4)
    p.close()


def editor(feature) -> FeatureEditor:
    ed = FeatureEditor()
    ed.set_fields([("T", "Temperatur [°C]")], {"T": (20.0, 30.0)}, data().internal.bounds)
    ed.set_feature(feature)
    return ed


def visible(ed, widget) -> bool:
    return ed._form_of[widget].isRowVisible(widget)


def test_direction_buttons(app):
    feature = traj(areas=["x"])
    ed = editor(feature)
    changes = []
    ed.changed.connect(lambda: changes.append(feature.params["direction"]))
    assert list(ed.direction_buttons) == ["both", "forward", "backward"] and visible(ed, ed.direction)
    assert all(not b.icon().isNull() for b in ed.direction_buttons.values())
    assert [k for k, b in ed.direction_buttons.items() if b.isChecked()] == ["both"]
    ed.direction_buttons["backward"].click()
    assert changes == ["backward"] and [k for k, b in ed.direction_buttons.items() if b.isChecked()] == ["backward"]
    ed.direction_buttons["backward"].click()                              # bleibt gewählt
    assert ed.direction_buttons["backward"].isChecked()
    ed.all_faces.setChecked(True)                       # ab Einlass nur stromab: keine Richtungswahl
    assert not visible(ed, ed.direction)


def test_start_point_controls(app):
    feature = traj()
    ed = editor(feature)
    assert [k for k, b in ed.seed_buttons.items() if b.isChecked()] == ["faces"]
    assert visible(ed, ed.count) and visible(ed, ed.spacing) and visible(ed, ed.mesh_based)
    assert not visible(ed, ed.points_box) and not visible(ed, ed.line_box) and not visible(ed, ed.direction)
    ed.spacing.setValue(4)
    assert feature.params["spacing"] == pytest.approx(0.004) and not ed.count.isEnabled()
    ed.mesh_based.setChecked(True)
    assert feature.params["mesh_based"] and not ed.spacing.isEnabled()
    ed.seed_buttons["points"].click()
    assert feature.params["source"] == "points" and visible(ed, ed.points_box) and visible(ed, ed.direction)
    assert not visible(ed, ed.count) and not visible(ed, ed.all_faces) and not ed.wants_face()
    assert ed.take_point((0.03, 0.01, 0.01))                              # Doppelklick in der Grafik
    for w, mm in zip(ed.point_fields, (50, 5, 15)):
        w.setValue(mm)
    ed.point_add.click()
    assert feature.params["points"] == [[0.03, 0.01, 0.01], [0.05, 0.005, 0.015]] and ed.points_list.count() == 2
    ed.points_list.setCurrentRow(0)
    ed.point_remove.click()
    assert feature.params["points"] == [[0.05, 0.005, 0.015]]
    ed.seed_buttons["line"].click()                                       # Vorschlag längs durch die Mitte
    assert np.allclose(feature.params["line"], [[0.005, 0.01, 0.01], [0.095, 0.01, 0.01]])
    assert visible(ed, ed.line_box) and visible(ed, ed.count) and ed.count.isEnabled() is False
    assert ed.take_point((0.02, 0.004, 0.004)) and ed.take_point((0.02, 0.016, 0.016))
    assert np.allclose(feature.params["line"], [[0.02, 0.004, 0.004], [0.02, 0.016, 0.016]])
    ed.seed_buttons["faces"].click()
    assert visible(ed, ed.all_faces) and ed.wants_face() and not visible(ed, ed.points_box)
