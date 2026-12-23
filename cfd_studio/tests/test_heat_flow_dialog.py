"""Wärmeflussdiagramm: Kanten aus beiden Lösern und die Auswahl im Fenster."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from cfd_studio.postprocessing.heat_links import columns, heat_links
from cfd_studio.ui.heat_flow_dialog import HeatFlowDialog

OWN = {"interfaces": [{"region_a": "abgas", "region_b": "stahl", "heat_flow": -200.0},
                      {"region_a": "wasser", "region_b": "stahl", "heat_flow": 190.0}],
       "walls": [{"name": "Außen", "heat_flow": -10.0}]}
FOAM = {"wall_heat_flows": {"abgas": {"abgas_to_stahl": -200.0},
                            "stahl": {"stahl_to_abgas": 200.0, "stahl_to_wasser": -190.0, "body1__aussen": -10.0}}}


def test_links_run_from_hot_to_cold():
    assert set(heat_links(OWN)) == {("abgas", "stahl", 200.0), ("stahl", "wasser", 190.0),
                                    ("Außen", "Umgebung", 10.0)}
    assert set(heat_links(FOAM)) == {("abgas", "stahl", 200.0), ("stahl", "wasser", 190.0),
                                     ("stahl", "Umgebung", 10.0)}
    col = columns(heat_links(FOAM))
    assert col["abgas"] < col["stahl"] < col["wasser"]


def test_dialog_filters_by_region():
    app = QApplication.instance() or QApplication([])
    dlg = HeatFlowDialog(FOAM, "run-1")
    assert len(dlg.shown_links()) == 3
    dlg.all.setChecked(False)
    for i in range(dlg.list.count()):
        item = dlg.list.item(i)
        item.setCheckState(Qt.Checked if item.text() == "wasser" else Qt.Unchecked)
    assert dlg.shown_links() == [("stahl", "wasser", 190.0)]
    dlg.grab()
    dlg.deleteLater()
    app.processEvents()
