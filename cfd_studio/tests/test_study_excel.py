"""Partikelstudie (Verweilzeit, Weglänge, Verbleib), Excel-Export und die Knoten im Ergebnisbaum."""
import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pv = pytest.importorskip("pyvista")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtWidgets import QApplication  # noqa: E402

from cfd_studio.postprocessing import excel, particle_study  # noqa: E402
from cfd_studio.postprocessing import features as ft  # noqa: E402
from cfd_studio.tests.test_trajectories_options import channel, traj  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_particles_reach_the_outlet():
    d = channel()
    rows, summary = particle_study.study([d], traj(direction="both"), None)
    assert len(rows) == 10 and summary["particles"] == 10
    assert {r["fate"] for r in rows} == {"Auslass"}                      # nur vorwärts gerechnet
    r = rows[0]
    assert r["length"] == pytest.approx(0.1, rel=0.06) and r["time"] == pytest.approx(r["length"] / 2.0, rel=0.05)
    assert summary["fates"] == {"Auslass": 10}
    assert summary["time"]["mean"] == pytest.approx(0.05, rel=0.1)


def test_particles_stopped_by_max_length():
    rows, summary = particle_study.study([channel()], traj(max_length=0.02), None)
    assert summary["fates"] == {"noch unterwegs": 10} and all(r["length"] < 0.03 for r in rows)
    assert particle_study.study([], traj(), None)[0] == []


def test_table_rows_for_export():
    header, rows = particle_study.table(particle_study.study([channel()], traj(), None)[0])
    assert header == ["Teilchen", "Fluid", "Weglänge [mm]", "Verweilzeit [s]", "Verbleib"]
    assert rows[0][0] == 1 and rows[0][4] == "Auslass" and rows[0][2] > 80


def test_statistics_per_fluid_count_only_particles_that_leave():
    from cfd_studio.postprocessing import parameters as par

    one, two = channel(), channel()
    context = par.Context([par.Region("Abgas", one), par.Region("Wasser", two)])
    rows, summary = particle_study.study([one, two], traj(), context)
    assert [r["fluid"] for r in rows] == ["Abgas"] * 10 + ["Wasser"] * 10
    assert [(f["fluid"], f["particles"], f["left"]) for f in summary["fluids"]] == [("Abgas", 10, 10),
                                                                                   ("Wasser", 10, 10)]
    # Bahnen, die nicht bis zum Auslass laufen, haben keine Verweilzeit
    _rows, stopped = particle_study.study([one], traj(max_length=0.02), context)
    assert stopped["fluids"][0]["left"] == 0 and stopped["fluids"][0]["time"] is None and stopped["time"] is None


def test_excel_workbook(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    out = excel.write_workbook(tmp_path / "e.xlsx", [
        ("Ergebnisse", ["Abschnitt", "Größe", "Wert", "Bemerkung"], [("Druck", "Verlust", "1234,5 Pa", ""),
                                                                    ("Druck", "Zahl", "2,5", None)]),
        ("Partikel / Bahnen", ["Teilchen", "Länge"], [[1, 98.5]]),
    ])
    wb = openpyxl.load_workbook(out)
    assert wb.sheetnames == ["Ergebnisse", "Partikel - Bahnen"]                  # / ist in Excel verboten
    ws = wb["Ergebnisse"]
    assert ws["A1"].value == "Abschnitt" and ws["A1"].font.bold
    assert ws["C2"].value == "1234,5 Pa" and ws["C3"].value == pytest.approx(2.5)   # reine Zahlen als Zahl
    assert wb["Partikel - Bahnen"]["B2"].value == pytest.approx(98.5)
    assert ws.freeze_panes == "A2" and ws.column_dimensions["B"].width >= 7


def test_dialog_shows_study(app, tmp_path):
    from cfd_studio.ui.particle_study_dialog import ParticleStudyDialog

    dlg = ParticleStudyDialog([channel()], None, [ft.ResultFeature("trajectories", "Ab Einlass",
                                                                   params={"field": "T", "count": 8})], [])
    assert dlg.table.rowCount() == 8 and dlg.table.item(0, 4).text() == "Auslass"
    assert "8 Teilchen" in dlg.summary.text() and "Auslass: 8" in dlg.summary.text()
    assert "bricht vor dem Auslass ab" not in dlg.summary.text()         # nur, wenn Bahnen an der Wand enden
    lost = {"fluid": "", "particles": 2, "fates": {"Wand": 2}, "left": 0, "time": None, "length": None}
    dlg._show([], {**lost, "fluids": [lost]}, "")
    assert "bricht vor dem Auslass ab" in dlg.summary.text() and "Verweilzeit bis" not in dlg.summary.text()
    dlg.count.setValue(15)
    assert dlg.table.rowCount() == 15
    assert dlg.export_csv(tmp_path / "p.csv").exists()
    pytest.importorskip("openpyxl")
    assert dlg.export_excel(tmp_path / "p.xlsx").exists()
    empty = ParticleStudyDialog([], None, [], [("abgas", {"classes": [{"diameter_um": 2.0, "fraction": 0.25,
                                                                       "mass_in": 1.0, "deposited": 0.25,
                                                                       "in_domain": 0.0}], "t_res": 0.4})])
    assert empty.table.rowCount() == 0 and empty.solver_table.rowCount() == 1
    assert empty.solver_table.item(0, 2).text() == "25 %"


from cfd_studio.tests.test_command_manager import assembly  # noqa: E402, F401
from cfd_studio.tests.test_property_manager import window  # noqa: E402, F401


def _nodes(tree):
    from PySide6.QtWidgets import QTreeWidgetItemIterator

    it = QTreeWidgetItemIterator(tree)
    out = {}
    while it.value():
        out[it.value().text(0)] = it.value()
        it += 1
    return out


def test_assembly_tree_has_study_and_export(assembly, tmp_path):  # noqa: F811
    cht = assembly.cht
    nodes = _nodes(cht.tree)
    export = nodes["Export"]
    assert "Partikelstudien" in nodes
    assert [export.child(i).text(0) for i in range(export.childCount())] == [
        "Ergebnisse als Excel …", "Ergebnisse als CSV …", "Bild der Ansicht …", "ParaView …"]
    for text in ("Partikelstudien", "Ergebnisse als Excel …", "Ergebnisse als CSV …"):
        assert cht._result_action(nodes[text].data(0, cht.ROLE)[1][1])[0]
    assert cht.particle_study_dialog() is None                       # noch kein Ergebnis geladen
    cht.current_run, cht.result_rows = "Lauf1", [("Druck", "Verlust", "12,5 Pa", "")]
    cht._run_goals = lambda: [{"name": "Wärme", "unit": "W", "history": [[1, 2], [10.0, 11.0]]}]
    openpyxl = pytest.importorskip("openpyxl")
    out = cht.export_excel(tmp_path / "bg.xlsx")
    wb = openpyxl.load_workbook(out)
    assert wb.sheetnames == ["Ergebnisse", "Zielgrößen"] and wb["Zielgrößen"]["B3"].value == pytest.approx(11.0)


def test_single_fluid_tree_has_study_and_export(window):  # noqa: F811
    nodes = _nodes(window.tree)
    assert {"Vernetzung", "Partikelstudien", "Bericht", "Export", "Ergebnisse als Excel …"} <= set(nodes)
    seen = []
    window.tree.action_requested.disconnect()
    window.tree.action_requested.connect(seen.append)
    window.tree.itemDoubleClicked.emit(nodes["Partikelstudien"], 0)
    assert seen == ["particles"]
    assert [a.text() for a in window.tree.build_menu(nodes["Ergebnisse als Excel …"]).actions()] == [
        "Als Excel speichern …"]


def test_assembly_view_saves_a_moved_cut(assembly):  # noqa: F811
    cht = assembly.cht
    cht.features().clear()
    cht.features().append(ft.ResultFeature("cut", "S"))
    cht.features()[0].params["position"] = 0.25
    cht.view3d.cuts.moved.emit(cht.features()[0])              # die Baugruppe hat ihr eigenes Grafikfenster
    assert cht.project.result_features[0]["params"]["position"] == 0.25
