"""Umschaltleiste über der Ergebnisgrafik."""

from PySide6.QtWidgets import QApplication

from cfd_studio.ui.field_bar import FieldBar


def test_bar_offers_only_present_fields():
    app = QApplication.instance() or QApplication([])
    bar, got = FieldBar(), []
    bar.chosen.connect(got.append)
    bar.sync({"U_mag", "p_pa"}, "U_mag", "Live – Iteration 50")
    assert not bar.buttons["T"].isEnabled() and bar.buttons["U_mag"].isChecked()
    bar.buttons["p_pa"].click()
    assert got == ["p_pa"] and "50" in bar.state.text()
    bar.sync(set(), "T")
    assert bar.isHidden()
    bar.deleteLater()
    app.processEvents()
