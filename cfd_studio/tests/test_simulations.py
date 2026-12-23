"""Mehrere Simulationen je Projekt; neue Projekte ohne vorgewählte Randbedingungen."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from cfd_studio.core import cht_project as cp  # noqa: E402
from cfd_studio.geometry.cht_geometry import Body, ChtGeometry, FluidSpace, Opening  # noqa: E402
from cfd_studio.solver.cht_case import default_setup, setup_problems  # noqa: E402


def _geo():
    def space(key, a, b):
        return FluidSpace(key, 1e-3, (0, 0, 0, 1, 1, 1), (0.5, 0.5, 0.5),
                          [Opening(a, f"{key}__{a}", 1e-3, (0, 0, 0)), Opening(b, f"{key}__{b}", 1e-3, (1, 0, 0))])
    bodies = [Body("body1", "Alu Profil", 1e-5, (0, 0, 0, 1, 1, 1), (0.5, 0.5, 0.5)),
              Body("body2", "Rohr", 1e-5, (0, 0, 0, 1, 1, 1), (0.5, 0.5, 0.5))]
    return ChtGeometry("x.step", [space("fluid1", "Abgas_ein", "Abgas_aus"), space("fluid2", "Wasser_ein", "Wasser_aus")],
                       bodies, [], [], 0.0, {}, (0, 0, 0, 0.1, 0.1, 0.1))


def test_default_setup_has_no_boundaries_when_asked():
    assigned = default_setup(_geo())
    assert all(f.inlet and f.outlet for f in assigned.fluids) and not setup_problems(assigned)
    empty = default_setup(_geo(), with_boundaries=False)
    assert all(f.inlet == "" and f.outlet == "" and f.inlet_area == 0.0 for f in empty.fluids)
    probs = setup_problems(empty)
    assert len(probs) == 4 and "abgas: Einlass nicht gewählt" in probs
    same = default_setup(_geo())
    same.fluids[0].outlet = same.fluids[0].inlet
    assert any("dieselbe Öffnung" in p for p in setup_problems(same))


def test_project_simulations_switch_and_runs(tmp_path):
    p = cp.create(tmp_path, "P")
    p.setup = {"a": 1}
    p.references = {"label": "x"}
    r1 = p.new_run_dir().name
    new = p.add_sim("Variante B", copy_active=True)
    p.switch_sim(new)
    assert p.setup == {"a": 1} and p.active_sim == "Variante B"
    p.setup = {"a": 2}
    r2 = p.new_run_dir().name
    assert p.runs_of() == [r2] and p.runs_of("Simulation 1") == [r1]
    empty = p.add_sim("Leer", copy_active=False)
    p.switch_sim(empty)
    assert p.setup is None and p.references == {} and p.runs_of() == []
    p.switch_sim("Simulation 1")
    assert p.setup == {"a": 1} and p.references == {"label": "x"}
    p.save()
    q = cp.load(p.path)
    assert q.sim_names() == ["Simulation 1", "Variante B", "Leer"] and q.active_sim == "Simulation 1"
    assert q.runs_of("Variante B") == [r2]
    q.switch_sim("Variante B")
    assert q.setup == {"a": 2}


def test_rename_delete_and_legacy_runs(tmp_path):
    p = cp.create(tmp_path, "P")
    p.runs = ["run-old"]                                   # alter Lauf ohne Eintrag: gehört zur ersten Simulation
    assert p.runs_of() == ["run-old"]
    b = p.add_sim("B")
    assert p.rename_sim("B", "Zweite") == "Zweite" and "Zweite" in p.sim_names()
    with pytest.raises(ValueError):
        p.rename_sim("Zweite", "Simulation 1")
    p.switch_sim("Zweite")
    r = p.new_run_dir().name
    p.delete_sim("Zweite")                                 # aktive löschen → erste wird aktiv
    assert p.active_sim == "Simulation 1" and r not in p.runs and p.runs == ["run-old"]
    with pytest.raises(ValueError):
        p.delete_sim("Simulation 1")
    assert b == "B"


def test_unique_names(tmp_path):
    p = cp.create(tmp_path, "P")
    assert p.add_sim("Simulation 1") == "Simulation 1 (2)"


def test_panel_new_project_has_no_boundaries_and_sims_in_tree(tmp_path):
    from PySide6.QtWidgets import QApplication

    from cfd_studio.app.config import AppSettings
    from cfd_studio.ui.cht_panel import NOT_CHOSEN, ChtPanel
    QApplication.instance() or QApplication([])
    settings = AppSettings(view3d="static", tree_folders={"sims": True})     # bei nur einer Simulation sonst nicht im Baum
    p = ChtPanel(settings, lambda s: None)
    p.project = cp.create(tmp_path, "T")
    p.geo = _geo()
    p._load_into_ui()
    assert p.fluid_table.cellWidget(2, 0).currentText() == NOT_CHOSEN
    assert p.fluid_table.cellWidget(3, 1).currentText() == NOT_CHOSEN
    assert len(p.boundary_problems()) == 4
    top = p.tree.topLevelItem(0)
    assert top.child(0).text(0) == "Simulationen"                  # ganz oben im Analysebaum
    assert top.child(0).childCount() == 1 and "(aktiv)" in top.child(0).child(0).text(0)
    # Einlass wählen → Problem verschwindet
    c = p.fluid_table.cellWidget(2, 0)
    c.setCurrentIndex(c.findText("Abgas_ein"))
    assert len(p.boundary_problems()) == 3
    # neue Simulation: leer, beide in der Liste
    new = p.add_simulation(False, name="Zweite")
    assert new == "Zweite" and p.project.active_sim == "Zweite"
    assert p.fluid_table.cellWidget(2, 0).currentText() == NOT_CHOSEN         # leer: keine Vorbelegung
    top = p.tree.topLevelItem(0)
    labels = [top.child(0).child(i).text(0) for i in range(top.child(0).childCount())]
    assert labels[0].startswith("Simulation 1") and "(aktiv)" in labels[1]
    # zurück: Einlass von Simulation 1 ist erhalten
    assert p.switch_simulation("Simulation 1")
    assert p.fluid_table.cellWidget(2, 0).currentText() == "Abgas_ein"
    # Kopie übernimmt die Einstellungen
    cp_name = p.add_simulation(True, name="Kopie")
    assert p.fluid_table.cellWidget(2, 0).currentText() == "Abgas_ein" and cp_name == "Kopie"
    # Start ohne Randbedingungen wird abgelehnt
    p.switch_simulation("Zweite")
    shown = []
    from PySide6.QtWidgets import QMessageBox
    orig = QMessageBox.warning
    QMessageBox.warning = staticmethod(lambda *a, **k: shown.append(a[2]) or QMessageBox.Ok)
    try:
        assert not p._boundaries_ok()
    finally:
        QMessageBox.warning = orig
    assert "Einlass nicht gewählt" in shown[0]
    p.close()
