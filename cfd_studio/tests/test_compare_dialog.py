"""Fenster „Vergleichen“ und die Auswahl der verglichenen Daten."""

from PySide6.QtWidgets import QApplication

from cfd_studio.postprocessing import cht_results
from cfd_studio.ui.compare_dialog import CompareDialog


def test_dialog_needs_two_projects_with_results():
    app = QApplication.instance() or QApplication([])
    dlg = CompareDialog([("A", "lauf-1", True), ("B", None, False), ("C", "lauf-2", False)])
    assert dlg.names() == ["A", "C"] and dlg.parts() == set(cht_results.COMPARE_PARTS) and dlg.go.isEnabled()
    dlg.projects.topLevelItem(2).setCheckState(0, dlg.projects.topLevelItem(1).checkState(0))
    assert not dlg.go.isEnabled()
    dlg.deleteLater()
    app.processEvents()


def test_rows_follow_the_chosen_parts():
    run = {"fluids": {}, "goals": [{"name": "Widerstand", "fluid": "luft", "mean": 0.2, "unit": "N"}]}
    header, rows = cht_results.compare_rows([("A", run, {}), ("B", {"fluids": {}}, {})], {"goals"})
    assert header == ["Größe", "A", "B"] and rows == [["Zielgröße Widerstand", "0.2 N", "–"]]
