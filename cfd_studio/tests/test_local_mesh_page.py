"""Lokales Netz als Eigenschaftenseite mit Stufenreglern (wie in SolidWorks Flow)."""

from __future__ import annotations

import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")

from cfd_studio.ui import local_mesh_page  # noqa: E402
from cfd_studio.solver.cht_case import ChtLocalMesh, ChtSetup  # noqa: E402
from cfd_studio.tests.test_property_manager import app, click, find, panel, window  # noqa: E402,F401


@pytest.fixture(autouse=True)
def no_dialog(monkeypatch):
    """Die Seite ersetzt die Fenster: keines darf mehr aufgehen."""
    from cfd_studio.ui.local_mesh_dialog import LocalMeshDialog
    from cfd_studio.ui.refinement_dialog import RefinementDialog

    def fail(self):
        raise AssertionError("Fenster statt Eigenschaftenseite")

    monkeypatch.setattr(LocalMeshDialog, "exec", fail)
    monkeypatch.setattr(RefinementDialog, "exec", fail)


def _check(page, key, on=True):
    from PySide6.QtCore import Qt

    for i in range(page.bodies.count()):
        item = page.bodies.item(i)
        if item.data(Qt.UserRole) == key:
            item.setCheckState(Qt.Checked if on else Qt.Unchecked)


# ------------------------------------------------------------------ Baugruppe
def test_insert_opens_page_with_sliders_0_to_9(panel, app):
    assert panel.add_local_mesh()
    app.processEvents()
    page = panel.local_page
    assert panel.sidebar.is_open() and panel.pages.currentIndex() == panel.page_index["local"]
    for slider in (page.fluid_level, page.solid_level, page.surface_level):
        assert (slider.slider.minimum(), slider.slider.maximum()) == (0, 9)
    assert len(panel.local_meshes) == 1 and page.mesh is panel.local_meshes[0]
    assert page.surface_level.value() == panel.level.value() + 2
    # nur Formen, die der Vernetzer der Baugruppe kann
    texts = [b.text() for b in page.findChildren(QtWidgets.QRadioButton)]
    assert texts == ["Bauteile", "Quader"]
    assert "Zylinder" in page.shape_note.text() and "Kugel" in page.shape_note.text()


def test_page_changes_mesh_and_ok_keeps_it(panel, app):
    panel.add_local_mesh()
    page = panel.local_page
    _check(page, "body2")
    page.name.setText("Rohr fein")
    page.name.editingFinished.emit()
    page.fluid_level.slider.setValue(3)
    page.fluid_distance.setValue(2.5)
    page.solid_level.slider.setValue(9)
    page.gap_cells.setValue(4)
    page.gap_max.slider.setValue(5)
    panel.sidebar.accept()
    m = panel.local_meshes[0]
    assert (m.name, m.bodies, m.box) == ("Rohr fein", ["body2"], None)
    assert (m.fluid_level, m.solid_level, m.gap_cells, m.gap_max_level) == (3, 9, 4, 5)
    assert m.fluid_distance == pytest.approx(0.0025)
    assert "Rohr fein" in panel.local_list.item(0).text()
    st = panel.current_setup()
    assert ChtSetup.from_dict(st.to_dict()).local_meshes[0].solid_level == 9
    # Stufe 9 überlebt auch das alte Fenster (kein stilles Kappen)
    from cfd_studio.ui.local_mesh_dialog import LocalMeshDialog

    assert LocalMeshDialog(panel.geo, m).result_mesh().solid_level == 9


def test_cancel_removes_new_entry_and_restores_edited_one(panel, app):
    panel.add_local_mesh(["body1"])
    panel.sidebar.reject()
    assert panel.local_meshes == [] and panel.local_list.count() == 0
    panel.add_local_mesh(mesh=ChtLocalMesh("A", ["body1"], surface_level=3))
    before = copy.deepcopy(panel.local_meshes)
    panel.local_list.setCurrentRow(0)
    assert panel.edit_local_mesh()
    panel.local_page.surface_level.slider.setValue(5)
    assert panel.local_meshes[0].surface_level == 5
    panel.sidebar.reject()
    assert panel.local_meshes == before


@pytest.mark.parametrize("mesh", [
    ChtLocalMesh("A", ["body1"], fluid_level=1, fluid_distance=0.0012345, solid_level=2, surface_level=3,
                 gap_cells=2, gap_max_level=6, enabled=False),
    ChtLocalMesh("Q", [], box=[0.00012345, 0.0, 0.0, 0.05, 0.06, 0.07], fluid_level=2, solid_level=1,
                 surface_level=4),
])
def test_opening_and_ok_changes_nothing(panel, app, mesh):
    panel.add_local_mesh(mesh=copy.deepcopy(mesh))
    panel.local_list.setCurrentRow(0)
    panel.edit_local_mesh()
    app.processEvents()
    panel.sidebar.accept()
    assert panel.local_meshes == [mesh]


def test_box_has_one_level_and_no_gap_settings(panel, app):
    panel.add_local_mesh(["body1"])
    page = panel.local_page
    page.by_box.setChecked(True)
    m = panel.local_meshes[0]
    assert m.bodies == [] and len(m.box) == 6 and m.box[3] == pytest.approx(1.0)
    assert not page.gap_cells.isEnabled()
    assert not page.solid_level.isVisibleTo(page) and not page.surface_level.isVisibleTo(page)
    page.fluid_level.slider.setValue(6)
    assert (m.fluid_level, m.solid_level, m.surface_level) == (6, 0, 0)
    page.box_spins[3].setValue(50.0)
    assert m.box[3] == pytest.approx(0.05)
    page.by_bodies.setChecked(True)
    assert m.box is None and m.bodies == ["body1"] and page.gap_cells.isEnabled()


def test_tree_click_opens_the_page(panel, app):
    panel.add_local_mesh(mesh=ChtLocalMesh("Kappe", ["body1"], surface_level=3))
    panel._refresh_tree()
    click(panel.tree, find(panel.tree, "Kappe"))
    app.processEvents()
    assert panel.pages.currentIndex() == panel.page_index["local"] and panel.local_page.name.text() == "Kappe"
    assert panel.sidebar.title.text().startswith("Lokales Netz")


def test_duplicate_opens_the_copy(panel, app):
    panel.add_local_mesh(mesh=ChtLocalMesh("Kappe", ["body1"], surface_level=3))
    panel._refresh_tree()
    panel.duplicate_entry(find(panel.tree, "Kappe"))
    assert panel.pages.currentIndex() == panel.page_index["local"]
    assert panel.local_page.name.text() == "Kappe (2)"
    panel.sidebar.reject()
    assert [m.name for m in panel.local_meshes] == ["Kappe"]


def test_delete_while_open_does_not_write_into_another_entry(panel, app):
    panel.add_local_mesh(mesh=ChtLocalMesh("A", ["body1"], surface_level=3))
    panel.add_local_mesh(mesh=ChtLocalMesh("B", ["body2"], surface_level=4))
    panel.local_list.setCurrentRow(0)
    panel.edit_local_mesh()
    panel.local_list.setCurrentRow(0)
    panel.remove_local_mesh()
    assert panel.local_page.name.text() == "B" and panel.local_page.mesh is panel.local_meshes[0]


# ------------------------------------------------------------------ Einzelfluid
def test_single_fluid_cylinder_sphere_box_on_the_page(window, app):
    page = window.local_page
    for kind in ("cylinder", "sphere", "box"):
        window._edit_refinement(kind, None)
        app.processEvents()
        assert window.sidebar.is_open() and window.pages.currentWidget().widget() is page
        assert page.kind() == kind
        window.sidebar.accept()
    assert [r.kind for r in window.mesh_panel.refinements] == ["cylinder", "sphere", "box"]
    assert (page.level.slider.minimum(), page.level.slider.maximum()) == (1, 6)     # Grenze des Vernetzers
    window._edit_refinement("cylinder", 0)
    page.level.slider.setValue(4)
    assert window.mesh_panel.refinements[0].level == 4
    window.sidebar.reject()
    assert window.mesh_panel.refinements[0].level == 2 and len(window.mesh_panel.refinements) == 3


def test_single_fluid_faces_need_a_face_and_cancel_removes(window, app):
    from PySide6.QtCore import Qt

    window._edit_refinement("faces", None)
    page = window.local_page
    assert window.mesh_panel.refinements == () and "Fläche" in page.problem.text()
    page.faces.item(0).setCheckState(Qt.Checked)
    assert len(window.mesh_panel.refinements) == 1 and page.problem.text() == ""
    window.sidebar.reject()
    assert window.mesh_panel.refinements == ()


def test_single_fluid_open_and_ok_changes_nothing(window, app):
    from cfd_studio.meshing.mesh_settings import LocalRefinement

    r = LocalRefinement("box", 3, "Q", point1=(0.000012345, 0, 0), point2=(0.02, 0.03, 0.04))
    window.mesh_panel.put_refinement(r, None)
    window._edit_refinement("box", 0)
    app.processEvents()
    window.sidebar.accept()
    assert window.mesh_panel.refinements == (r,)


def test_large_font_local_pages_fit(app):
    from cfd_studio.app.config import AppSettings
    from cfd_studio.ui.cht_panel import ChtPanel

    old = app.font()
    font = app.font()
    font.setPointSizeF(17)
    app.setFont(font)
    try:
        p = ChtPanel(AppSettings(), lambda s: None)
        p.resize(1300, 800)
        p.show()
        for _ in range(5):
            app.processEvents()
        p.sidebar.open_properties()
        p.pages.setCurrentIndex(p.page_index["local"])
        app.processEvents()
        area = p.pages.currentWidget()
        assert area.widget().width() <= area.viewport().width() + 1
        p.close()
    finally:
        app.setFont(old)


def test_single_fluid_title_follows_the_shape(window):
    window._edit_refinement("cylinder", None)
    assert window.sidebar.title.text() == "Lokales Netz – Zylinder"
    window.local_page.kinds["sphere"].setChecked(True)
    assert window.sidebar.title.text() == "Lokales Netz – Kugel"


def box_overlays(panel):
    return [o for o in panel.view3d.overlays if o.get("width") == 3]


def with_picture(panel, app):
    """Die Geometrieansicht braucht eine Oberfläche, damit ``_show_geometry`` Überlagerungen setzt."""
    import pyvista as pv

    surface = pv.Sphere().triangulate()
    surface.cell_data["patch"] = [0] * surface.n_cells

    def show(keep=False):
        panel.view3d.overlays = local_mesh_page.overlays(panel)

    panel._show_geometry = show
    panel._asm_cache = (None, surface, ["body1__aussen"])
    panel.view3d.surface = surface
    panel.view3d.mode = "geometry"


@pytest.mark.parametrize("existing", [False, True])
def test_cancel_removes_the_box_from_the_view(panel, app, existing):
    with_picture(panel, app)
    if existing:
        panel.add_local_mesh(mesh=ChtLocalMesh("Alt", ["body1"]))
        panel.local_list.setCurrentRow(0)
        assert panel.edit_local_mesh()
    else:
        assert panel.add_local_mesh(["body1"])
    panel.local_page.by_box.setChecked(True)
    assert box_overlays(panel)
    panel.sidebar.cancel_btn.click()
    assert not box_overlays(panel)


def test_ok_removes_the_box_from_the_view(panel, app):
    with_picture(panel, app)
    panel.add_local_mesh(["body1"])
    panel.local_page.by_box.setChecked(True)
    panel.sidebar.ok_btn.click()
    assert not box_overlays(panel)


def test_double_click_toggles_the_body(panel, app):
    with_picture(panel, app)
    panel.add_local_mesh([])
    panel._on_face_picked(0)
    assert panel.local_meshes[0].bodies == ["body1"]
    panel._on_face_picked(0)
    assert panel.local_meshes[0].bodies == []


def test_double_click_toggles_the_face_single_fluid(window):
    window._edit_refinement("faces", None)
    tag = window.step_model.faces[0].tag
    window._on_face_picked(tag)
    assert window.mesh_panel.refinements[-1].faces == (tag,)


def test_page_without_geometry_does_not_fail(panel):
    panel.add_local_mesh(["body1"])
    panel.geo = None
    panel.local_page.sync()
    assert panel.local_page.mesh is None


def test_wheel_scrolls_the_page_instead_of_changing_levels(panel, app):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent

    panel.add_local_mesh(["body1"])
    page = panel.local_page
    for field, read in ((page.fluid_level.slider, page.fluid_level.value), (page.gap_cells, page.gap_cells.value)):
        before = read()
        field.clearFocus()
        event = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                            Qt.NoScrollPhase, False)
        QtWidgets.QApplication.sendEvent(field, event)
        assert read() == before and not field.hasFocus()
