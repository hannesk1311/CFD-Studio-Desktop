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
