"""Geometrie prüfen, Deckel erstellen und Leckage suchen in der Oberfläche; Einstellungen überstehen neues Zerlegen."""

import copy
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import numpy as np
import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")

from cfd_studio.core import cht_project as cp  # noqa: E402
from cfd_studio.core.setup_carry import carry_setup  # noqa: E402
from cfd_studio.geometry.test_models import write_cht_test_assembly  # noqa: E402
from cfd_studio.solver.cht_case import ChtContact, ChtLocalMesh, ChtWallCondition, default_setup  # noqa: E402
from cfd_studio.solver.goals import ChtGoal  # noqa: E402
from cfd_studio.tests.test_cad_preview import inner_face, tank, write  # noqa: E402
from cfd_studio.tests.test_simulations import _geo  # noqa: E402
from cfd_studio.ui.geometry_tools import ignore_words  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def panel(app):
    from cfd_studio.app.config import AppSettings
    from cfd_studio.ui.cht_panel import ChtPanel

    p = ChtPanel(AppSettings(), lambda s: None)
    yield p
    p.shutdown()
    p.close()


def until(app, done, limit=120):
    t0 = time.time()
    while not done() and time.time() - t0 < limit:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    assert done()


def rows(tree):
    out = {}

    def walk(it):
        out[it.text(0)] = it.text(1)
        for i in range(it.childCount()):
            walk(it.child(i))
    for i in range(tree.topLevelItemCount()):
        walk(tree.topLevelItem(i))
    return out


# ------------------------------------------------------------- ohne Oberfläche
def test_settings_survive_renumbering():
    old = _geo()
    s = default_setup(old)
    s.fluids[0].flow_value, s.fluids[1].fouling = 0.033, 1e-4
    s.solids[0].bodies, s.solids[1].bodies = ["body1"], ["body2"]
    old.patches = {"body1__aussen": 0.1, "body2__aussen": 0.1}
    s.walls = [ChtWallCondition("Außen", ["body2__aussen", "fluid:abgas"], htc=7.0), ChtWallCondition("Alu", ["body1__aussen"])]
    s.contacts = [ChtContact("body1", "body2", 1e-3)]
    s.heat_sources = {"body2": 5.0, "body1": 3.0}
    s.excluded_bodies = ["body2"]
    s.local_meshes = [ChtLocalMesh("L", ["body2"], surface_level=3)]
    s.goals = [ChtGoal("dp", "abgas", "dp_total")]

    new = copy.deepcopy(old)                          # Alu-Profil weggelassen: Rohr ist jetzt body1; Räume vertauscht
    new.bodies = [copy.deepcopy(old.bodies[1])]
    new.bodies[0].key = "body1"
    new.fluids = [copy.deepcopy(old.fluids[1]), copy.deepcopy(old.fluids[0])]
    new.fluids[0].key, new.fluids[1].key = "fluid1", "fluid2"
    new.fluids[1].openings[1].name = "DECKEL_NEU"
    new.patches = {"body1__aussen": 0.1}
    c, lost = carry_setup(s, old, new, default_setup(new, with_boundaries=False))
    gas = next(f for f in c.fluids if f.name == "abgas")
    assert (gas.key, gas.flow_value, gas.inlet, gas.outlet) == ("fluid2", 0.033, "Abgas_ein", "")
    assert next(f for f in c.fluids if f.name == "wasser").fouling == 1e-4
    assert [z.bodies for z in c.solids] == [["body1"]] and c.solids[0].material == s.solids[1].material
    assert [w.targets for w in c.walls] == [["body1__aussen", "fluid:abgas"]] and c.walls[0].htc == 7.0
    assert c.excluded_bodies == ["body1"]                      # wandert mit der neuen Nummer mit
    assert c.contacts == [] and c.heat_sources == {"body1": 5.0} and c.local_meshes[0].bodies == ["body1"]
    assert [g.name for g in c.goals] == ["dp"]
    text = " ".join(lost)
    assert "Abgas_aus" in text and "Wandbedingung „Alu“" in text and "Kontakt" in text and "Wärmequellen" in text

    back, _ = carry_setup(c, new, old, default_setup(old, with_boundaries=False))     # Teil wieder dazu
    assert sorted(b for z in back.solids for b in z.bodies) == ["body1", "body2"]
    s.solids = [s.solids[1]]                                                         # „nicht rechnen“ bleibt so
    same, _ = carry_setup(s, old, old, default_setup(old))
    assert [b for z in same.solids for b in z.bodies] == ["body2"]


def test_ignore_words_only_hit_unchecked_parts():
    names = ["Rohr", "Rohr2", "Schraube M6", "Schraube M8", "Blech"]
    assert ignore_words(["Schraube M6", "Schraube M8"], names, ["Schraube"]) == ["Schraube"]
    assert ignore_words(["Schraube M6"], names, ["Schraube"]) == ["Schraube M6"]
    assert ignore_words(["Rohr"], names, []) == ["=Rohr"]
    assert ignore_words([], names, ["Rohr", "Kabel"]) == ["Kabel"]


# ------------------------------------------------------------- mit Oberfläche
def test_check_page_keeps_settings(app, panel, tmp_path):
    p = panel
    p.project = cp.create(tmp_path, "Rohr")
    p.open_project(p.project.path)
    p.import_assembly(write_cht_test_assembly(tmp_path / "rohr.step"))
    until(app, lambda: p.preview is not None or not p._busy())
    until(app, lambda: not p._busy() and p.preview is not None)
    assert p.geo is not None and not p.showing_preview()
    assert "dicht" in p.geo_label.text() and "2 Strömungsräume" in p.geo_label.text()
    found = rows(p.check_tree)
    assert found["DECKEL_ABGAS_EIN"] == "Ø 20 mm" and "Festkörpervolumen (2 Teile)" in found and found["Deckel"] == "4"
    p.fluid_volume.setChecked(True)
    surf = p.view3d.surface
    faces = np.asarray(surf.cell_data["face"])
    fluid = np.array(["fluid" in n for n in p._asm_cache[2]])[faces]
    assert (np.asarray(surf.cell_data["transp"]) == ~fluid).all()
    p.fluid_volume.setChecked(False)

    p.fluid_table.item(0, 0).setText("rauchgas")
    p.solid_table.cellWidget(0, 1)
    assert not p.geometry_stale()
    items = [p.part_tree.topLevelItem(i) for i in range(p.part_tree.topLevelItemCount())]
    assert [i.text(0) for i in items] == ["DECKEL_ABGAS_AUS", "DECKEL_ABGAS_EIN", "DECKEL_WASSER_AUS",
                                          "DECKEL_WASSER_EIN", "Innenrohr", "Mantel"]
    items[0].setCheckState(0, QtWidgets.QTreeWidgetItem().checkState(0))
    assert p.ignore.text() == "DECKEL_ABGAS_AUS" and p.geometry_stale() and "geändert" in p.geo_label.text()
    p.start_analysis()
    until(app, lambda: not p._busy())
    assert "DECKEL_ABGAS_AUS" not in p.geo.lids and not p.geometry_stale()       # Rohrende schließt eine Kappe
    assert p.current_setup().fluids[0].name == "rauchgas"
    again = cp.load(p.project.path)
    assert again.ignore == ["DECKEL_ABGAS_AUS"]


def test_lids_and_leak_on_an_open_model(app, panel, tmp_path):
    p = panel
    step = write(tmp_path / "behaelter.step", lambda occ: tank(occ, leak_radius=2.0))
    p.project = cp.create(tmp_path, "Behaelter")
    p.open_project(p.project.path)
    p.import_assembly(step)
    until(app, lambda: not p._busy() and p.preview is not None)
    # Prüfung scheitert: Modell bleibt sichtbar, der Grund steht auf der Seite
    assert p.geo is None and p.showing_preview() and p.sidebar.properties_visible()
    assert "Error" not in p.geo_label.text() and "Kein Strömungsraum" in p.geo_label.text()
    p.resize(1300, 900)
    p.show()
    for _ in range(10):
        app.processEvents()
        time.sleep(0.01)
    lab = p.geo_label                                                    # Grund ganz lesbar, nichts überlappt
    assert lab.height() >= lab.heightForWidth(lab.width()) > 2.5 * lab.fontMetrics().height()   # mehrzeilig
    assert p.lids_btn.y() >= lab.y() + lab.height()
    assert "nicht bestanden" in p.geo_label.text() and p.pages.currentIndex() == p.page_index["geometry"]

    assert p.open_lids()
    face = p.preview.loops_of
    outside = [lp for lp in p.preview.loops if lp.normal[2] > 0.9 and lp.center[2] > 0.059]
    plain = next(f for f in range(len(p.preview.face_part)) if not face(f))
    p.view3d.face_picked.emit(plain)
    assert not p.project.discs and "kein Loch" in p.lid_note.text()
    p.view3d.face_picked.emit(outside[0].face)
    assert [d["name"] for d in p.project.discs] == ["DECKEL_1", "DECKEL_2"] and len(p.view3d.overlays) == 2
    sizes = {p.lid_table.item(r, 1).text() for r in range(2)}
    assert sizes == {"Ø 16 mm", "20 × 24 mm"}
    p.sidebar.reject()                                                             # ✗ verwirft
    assert p.project.discs == [] and not p._busy()
    p.open_lids()
    p.view3d.face_picked.emit(outside[0].face)
    p.lid_table.item(0, 0).setText("Zulauf A")
    p.lid_table.item(1, 0).setText("Zulauf A")
    assert "vergeben" in p.lid_note.text() and p.lid_table.item(1, 0).text() == "DECKEL_2"
    p.lid_auto.setChecked(False)
    p.lid_thickness.setValue(3.0)
    assert {d["thickness"] for d in p.project.discs} == {0.003}
    p._tool = ""                                                                   # ohne Prüfung weiter zur Leckage
    p.sidebar.show_tree()

    assert p.open_leak()
    p.search_leak()
    assert "zuerst" in p.leak_note.text()
    p.leak_quality.setCurrentIndex(p.leak_quality.findData("grob"))
    p.view3d.face_picked.emit(inner_face(p.preview))
    p.search_leak()
    until(app, lambda: p.leak_start.isEnabled())
    assert "Leck gefunden" in p.leak_note.text() and p._leak_result.found and p.view3d.ghost
    p.sidebar.accept()
    assert not p._busy() and p.view3d.ghost is False


def test_lids_make_the_model_tight(app, panel, tmp_path):
    p = panel
    p.project = cp.create(tmp_path, "Behaelter")
    p.open_project(p.project.path)
    p.import_assembly(write(tmp_path / "behaelter.step", tank))
    until(app, lambda: not p._busy() and p.preview is not None)
    p.open_lids()
    p.suggest_lids()
    assert "Keine offenen Rohrenden" in p.lid_note.text()
    p.view3d.face_picked.emit(next(lp for lp in p.preview.loops if lp.normal[2] > 0.9 and lp.center[2] > 0.059).face)
    p.lid_table.item(0, 0).setText("Zulauf A")
    p.sidebar.accept()                                                             # ✓ prüft neu
    assert p._busy()
    until(app, lambda: not p._busy())
    assert p.geo is not None and {o.name for o in p.geo.fluids[0].openings} == {"Zulauf A", "DECKEL_2"}
    assert "dicht" in p.geo_label.text() and not p.showing_preview()
    p.open_project(p.project.path)
    assert [d["name"] for d in p.project.discs] == ["Zulauf A", "DECKEL_2"] and not p.geometry_stale()
    # neues Modell: die Deckel des alten passen nicht mehr
    p.import_assembly(write_cht_test_assembly(tmp_path / "rohr.step"))
    until(app, lambda: not p._busy())
    assert p.project.discs == [] and len(p.geo.fluids) == 2


def test_geometry_check_and_system_check_are_two_commands(app, tmp_path):
    """Knopf „Geometrie prüfen“ darf nicht die Systemprüfung öffnen (und umgekehrt)."""
    from cfd_studio.app.config import AppSettings
    from cfd_studio.core.resource_manager import Hardware
    from cfd_studio.ui.main_window import MainWindow

    w = MainWindow(AppSettings(), settings_file=tmp_path / "s.json", backend_factory=lambda s: None,
                   hardware=Hardware("CPU", 4, 4, 16, 12))
    try:
        check = w.commands.button("check")                                # Befehlsleiste
        assert check.command is w.act_geo_check and check.label() == "Geometrie prüfen"
        texts = [a.text() for m in w.menuBar().actions() if m.text() == "E&xtras" or "Extras" in m.text().replace("&", "")
                 for a in m.menu().actions() if a.isVisible()]
        assert "&Systemprüfung …" in texts and "&Geometrie prüfen …" not in texts
    finally:
        w.modified = False
        w.close()
        w.deleteLater()
        app.processEvents()


def test_other_model_is_computed_as_a_whole(app, panel, tmp_path):
    """Ein Halbmodell gilt nur für das Modell, für das es eingestellt wurde. Durchsätze wachsen mit."""
    p = panel
    p.project = cp.create(tmp_path, "Rohr")
    p.open_project(p.project.path)
    assert p.symmetry.currentData() == "none"
    p.symmetry.setCurrentIndex(p.symmetry.findData("x-"))                 # ausdrücklich eingestellt: bleibt
    p.import_assembly(write_cht_test_assembly(tmp_path / "rohr.step"))
    until(app, lambda: not p._busy())
    assert p.geo.symmetry is not None
    setup = p.current_setup()
    gas = next(f for f in setup.fluids if any("ABGAS" in o.name for x in p.geo.fluids if x.key == f.key for o in x.openings))
    gas.openings = None
    gas.inlet, gas.outlet, gas.flow_kind, gas.flow_value = "DECKEL_ABGAS_EIN", "DECKEL_ABGAS_AUS", "mass_flow", 0.002
    p._fill_tables(setup)
    p.import_assembly(write_cht_test_assembly(tmp_path / "rohr_neu.step"))
    until(app, lambda: not p._busy())
    assert p.geo.symmetry is None and p.symmetry.currentData() == p.project.symmetry == "none"
    f = next(x for x in p.current_setup().fluids if x.key == gas.key)
    flow = [o.value for o in f.openings if o.kind == "mass_flow"] if f.openings is not None else [f.flow_value]
    assert flow == pytest.approx([0.004]) and "verdoppelt" in p.log.toPlainText()


def test_excluded_parts_come_back_in_the_same_window(app, panel, tmp_path, monkeypatch):
    """Ausgeschlossene Teile stehen im Fenster angehakt oben; Haken weg holt sie zurück, auch wenn das Modell ohne
    sie nicht mehr zu zerlegen ist."""
    from PySide6 import QtCore

    from cfd_studio.ui.exclude_dialog import ExcludePartsDialog

    p = panel
    p.project = cp.create(tmp_path, "Rohr")
    p.open_project(p.project.path)
    p.import_assembly(write_cht_test_assembly(tmp_path / "rohr.step"))
    until(app, lambda: not p._busy() and p.preview is not None)
    check = {"on": True}
    shown = []

    def execute(dlg):
        row = next(r for r, g in enumerate(dlg.groups) if g["name"] == "Mantel")
        shown.append((row, dlg.table.item(row, 0).checkState() == QtCore.Qt.Checked, dlg.table.item(row, 3).text()))
        dlg.table.item(row, 0).setCheckState(QtCore.Qt.Checked if check["on"] else QtCore.Qt.Unchecked)
        return True

    monkeypatch.setattr(ExcludePartsDialog, "exec", execute)
    assert p.exclude_from_simulation(reanalyze=True)
    until(app, lambda: not p._busy())
    assert p.project.ignore == ["Mantel"]
    assert p.geo is None or "Mantel" not in [b.name for b in p.geo.bodies]
    p.preview = None if p.geo is not None else p.preview            # wie nach dem Öffnen eines Projekts
    check["on"] = False
    assert p.exclude_from_simulation(reanalyze=True)
    until(app, lambda: not p._busy())
    assert shown[1] == (0, True, "ausgeschlossen")
    assert p.project.ignore == [] and "Mantel" in [b.name for b in p.geo.bodies]
    assert "zurückgeholt: Mantel" in p.log.toPlainText()
    assert any(p.geo.body(b).name == "Mantel" for s in p.current_setup().solids for b in s.bodies)   # hat Werkstoff


def test_whole_flows_recognises_cut_openings():
    """Halbmodell → ganzes Modell: verdoppelt wird, was auf der Symmetrieebene liegt, auch bei anderem Durchmesser."""
    import math
    from types import SimpleNamespace as NS

    from cfd_studio.core.setup_carry import whole_flows

    def geo(symmetry, *openings):
        return NS(symmetry=symmetry, fluids=[NS(openings=[NS(name=n, area=a, centroid=c) for n, a, c in openings])])

    def flow(name, kind="mass_flow", value=0.5, curve=None):
        return NS(name=name, kind=kind, value=value, curve=curve)

    r, r2 = 0.05, 0.055
    half = geo(("x", -1), ("EIN", math.pi * r * r / 2, (-4 * r / 3 / math.pi, 0, 0)), ("SEITE", 1e-4, (-0.3, 0, 0)),
               ("GEBLAESE", math.pi * r * r / 2, (-4 * r / 3 / math.pi, 0, 1)))
    whole = geo(None, ("EIN", math.pi * r2 * r2, (0, 0, 0)), ("SEITE", 2e-4, (-0.3, 0, 0)),
                ("GEBLAESE", math.pi * r * r, (1e-6, 0, 1)))
    ops = [flow("EIN"), flow("SEITE"), flow("GEBLAESE", "fan", 101300.0, [[0.1, 200.0], [0.2, 50.0]]),
           flow("AUS", "pressure", 101300.0)]
    setup = NS(fluids=[NS(openings=ops, sync_main=lambda: None),
                       NS(openings=None, inlet="EIN", flow_kind="volume_flow", flow_value=1.0)])
    assert whole_flows(setup, half, whole) == (["EIN", "GEBLAESE", "EIN"], ["SEITE"])
    assert [o.value for o in ops] == [1.0, 0.5, 101300.0, 101300.0]
    assert ops[2].curve == [[0.2, 200.0], [0.4, 50.0]] and setup.fluids[1].flow_value == 2.0


def test_restore_window_opens_without_analysis(app, panel, tmp_path, monkeypatch):
    """Zerlegung gescheitert, nur die Vorschau ist da: Das Fenster zum Ausschließen geht trotzdem auf."""
    from cfd_studio.ui.exclude_dialog import ExcludePartsDialog

    p = panel
    p.project = cp.create(tmp_path, "Behaelter")
    p.open_project(p.project.path)
    p.import_assembly(write(tmp_path / "behaelter.step", lambda occ: tank(occ, leak_radius=2.0)))
    until(app, lambda: not p._busy() and p.preview is not None)
    assert p.geo is None
    seen = []
    monkeypatch.setattr(ExcludePartsDialog, "exec", lambda d: seen.append([g["name"] for g in d.groups]) or False)
    assert p.exclude_from_simulation() is False and seen and seen[0]


def test_opening_another_project_forgets_the_half_model(panel, tmp_path):
    p = panel
    p._whole_again = True
    p.project = cp.create(tmp_path, "Anderes")
    p.open_project(p.project.path)
    assert p._whole_again is False


def test_region_names_of_the_mesh_survive(panel, tmp_path):
    """Netz mit anderen Namen der Festkörperbereiche (Kommandozeile, KI-Assistent): gilt nicht als veraltet."""
    p = panel
    p.project = cp.create(tmp_path, "Namen")
    p.geo = _geo()
    setup = default_setup(p.geo)
    p._fill_tables(setup)                                     # noch kein Netz: übliche Namen
    assert {s.name for s in p.current_setup().solids} == {"fest_aluminium", "fest_steel"}
    for s, name in zip(setup.solids, ("alu", "stahl")):
        s.name = name
        (p.project.mesh_dir() / "constant" / name).mkdir(parents=True)
    p._fill_tables(setup)
    now = p.current_setup()
    assert {s.name for s in now.solids} == {"alu", "stahl"} and p._mesh_signature(now) == p._mesh_signature(setup)


def test_preview_and_analysis_do_not_share_a_file(tmp_path):
    """Zerlegen, während eine andere Zerlegung im selben Ordner ihre Zwischendatei offen hat."""
    from cfd_studio.geometry.cht_geometry import analyze_assembly

    step = write_cht_test_assembly(tmp_path / "b.step")
    work = tmp_path / "geometrie"
    work.mkdir()
    with open(work / "zerlegt.brep", "w") as other:
        other.write("andere Zerlegung")
        assert analyze_assembly(step, work).fluids
    assert [f.name for f in work.glob("*.brep")] == ["zerlegt.brep"]
