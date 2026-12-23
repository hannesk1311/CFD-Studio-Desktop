"""Ausgabefeld unten: standardmäßig klein, klappt bei neuen Warnungen/Fehlern aus Aktionen auf."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import pytest
from PySide6.QtCore import Qt

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")

from cfd_studio.app.config import AppSettings  # noqa: E402
from cfd_studio.core.resource_manager import Hardware  # noqa: E402
from cfd_studio.core.validation_manager import ValidationReport  # noqa: E402
from cfd_studio.physics.models import Issue, Severity  # noqa: E402
from cfd_studio.solver.openfoam_manager import detect_local_backend  # noqa: E402
from cfd_studio.ui.main_window import MainWindow  # noqa: E402

HW = Hardware("Test-CPU", physical_cores=4, logical_processors=4, memory_total_gb=16, memory_available_gb=12)


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(app, tmp_path):
    w = MainWindow(AppSettings(), settings_file=tmp_path / "settings.json",
                   backend_factory=lambda s: detect_local_backend(), hardware=HW)
    w.resize(1400, 900)
    w.show()
    app.processEvents()
    yield w
    w.modified = False
    w.close()
    w.deleteLater()
    app.processEvents()


def _report(*issues: Issue) -> ValidationReport:
    return ValidationReport(issues=list(issues), solver_status="converged", iterations=1,
                            final_residuals={}, results=None)


def _height(w: MainWindow) -> int:
    return w.output_split.sizes()[1]


def test_output_small_by_default_even_with_missing_input(window):
    """Fehlende Eingaben (keine Geometrie) sind kein Grund, das Feld aufzuklappen."""
    assert not window._output_open
    assert _height(window) < MainWindow.OUTPUT_OPEN_H - 40
    assert "1 Fehler" in window.bottom_tabs.tabText(0)          # Zähler steht trotzdem im Reiter


def test_new_warning_after_run_opens_output(window):
    window._show_run_issues(_report(Issue(Severity.WARNING, "demo_warn", "Energiebilanz weicht ab")), "run-1")
    assert window._output_open
    assert _height(window) >= MainWindow.OUTPUT_OPEN_H - 5
    assert window.bottom_tabs.currentWidget() is window.messages
    assert "Warnung" in window.bottom_tabs.tabText(0)
    assert window.messages.item(window.messages.count() - 1).text().startswith("run-1: ")


def test_info_only_report_keeps_output_closed(window):
    window._show_run_issues(_report(Issue(Severity.INFO, "demo_info", "alles gut")), "run-1")
    assert not window._output_open
    assert _height(window) < MainWindow.OUTPUT_OPEN_H - 40


def test_toggle_button_and_tab_click(window):
    window.output_toggle.click()
    assert window._output_open and _height(window) >= MainWindow.OUTPUT_OPEN_H - 5
    window.output_toggle.click()
    assert not window._output_open and _height(window) < MainWindow.OUTPUT_OPEN_H - 40
    window._on_output_tab_clicked(1)                               # Klick auf „Protokoll“ im zugeklappten Feld
    assert window._output_open


def test_manual_collapse_is_not_undone_by_revalidation(window):
    window.set_output_open(True)
    window.set_output_open(False)
    window._revalidate()
    assert not window._output_open


# ----------------------------------------------------------------- Reiter nach Aufgaben gruppiert
def test_result_tabs_are_grouped_by_task(app):
    from cfd_studio.ui.cht_panel import ChtPanel

    panel = ChtPanel(AppSettings(view3d="static"), lambda s: None)
    tabs = panel.center
    all_tabs = [tabs.tabText(i) for i in range(tabs.count())]
    grouped = [t for _n, labels in tabs.groups() for t in labels]
    assert sorted(all_tabs) == sorted(grouped)                     # jeder Reiter in genau einer Gruppe
    assert len(grouped) == len(set(grouped))

    def visible():
        return [tabs.tabText(i) for i in range(tabs.count()) if tabs.isTabVisible(i)]

    assert visible() == tabs.groups()[0][1]                        # Start: erste Gruppe
    tabs.select_group(2)                                           # „Studien“: erster Reiter öffnet sich
    assert visible() == ["Netzstudie", "Parameterstudie", "Fallstudie"]
    assert tabs.tabText(tabs.currentIndex()) == "Netzstudie"
    panel._select_center_tab("Festigkeit")                         # von außen gewählt: Gruppe wechselt mit
    assert tabs.current_group() == 3
    assert "Festigkeit" in visible() and "Netzstudie" not in visible()
    tabs.select_group(0)
    tabs.select_group(3)                                           # letzter Reiter der Gruppe bleibt erhalten
    assert tabs.tabText(tabs.currentIndex()) == "Festigkeit"
    assert [b.isChecked() for b in tabs._group_buttons] == [False, False, False, True]
    panel.deleteLater()


def test_result_tab_bar_can_be_hidden(app):
    """Reiterleiste unter der Grafik ausblenden (Knopf rechts), über den Griff wieder einblenden; wählt man eine
    Seite von außen (Analysebaum), erscheint die Leiste von selbst wieder."""
    from cfd_studio.ui.cht_panel import ChtPanel

    panel = ChtPanel(AppSettings(view3d="static"), lambda s: None)
    tabs = panel.center
    seen = []
    tabs.on_bar_toggled = seen.append
    panel.show()
    tabs.hide_btn.click()
    assert not tabs.bar_visible() and tabs.isHidden() and not tabs.show_handle.isHidden()
    tabs.show_handle.click()
    assert tabs.bar_visible() and not tabs.isHidden() and tabs.show_handle.isHidden()
    tabs.set_bar_visible(False)
    tabs.setCurrentWidget(panel.view3d)                            # „Grafik“: Leiste bleibt aus
    assert not tabs.bar_visible()
    panel._select_center_tab("Ergebnisse")                         # Seite gewählt: Leiste kommt wieder
    assert tabs.bar_visible() and tabs.tabText(tabs.currentIndex()) == "Ergebnisse"
    assert seen == [False, True, False, True]
    panel.close()
    panel.deleteLater()


def test_menu_entry_toggles_result_tab_bar(window):
    act = window.act_view_tabs
    assert act.isCheckable() and act.isChecked()
    panel = window._cht_panel()
    act.setEnabled(True)
    act.setChecked(False)
    assert not panel.center.bar_visible()
    panel.center.show_handle.click()                               # Griff hakt den Menüpunkt wieder an
    assert act.isChecked() and panel.center.bar_visible()


# ----------------------------------------------------------------- ?-Knöpfe und Statussymbole
def test_single_fluid_pages_and_feature_editor_have_help_button(window, monkeypatch):
    opened = []
    import cfd_studio.ui.help_window as hw

    monkeypatch.setattr(hw, "show_help", lambda topic, parent=None: opened.append(topic))
    pages = {"geometry_panel": "step_import", "physics_panel": "randbedingungen",
             "mesh_panel": "netz", "solver_panel": "rechensteuerung"}
    for attr, topic in pages.items():
        buttons = [b for b in getattr(window, attr).findChildren(QtWidgets.QToolButton)
                   if b.objectName() == "helpButton"]
        assert len(buttons) == 1, attr
        buttons[0].click()
        assert opened[-1] == topic
    btn = [b for b in window.feature_editor.findChildren(QtWidgets.QToolButton) if b.objectName() == "helpButton"]
    assert len(btn) == 1
    btn[0].click()
    assert opened[-1] == "darstellungen"
    assert window.feature_editor.title.text() == "<b></b>"             # Titel bleibt setzbar


def test_status_icons_are_drawn_and_distinct(app):
    from cfd_studio.ui import icons

    def pixels(name):
        img = icons.icon(name).pixmap(32, 32).toImage()
        return [img.pixelColor(x, y).name() for x in range(32) for y in range(32) if img.pixelColor(x, y).alpha() > 200]

    ok, fail, warn = pixels("ok"), pixels("fail"), pixels("warn")
    assert ok and fail and warn
    assert {ok[0], fail[0], warn[0]} == {icons.STATUS_OK, icons.STATUS_FAIL, icons.STATUS_WARN}
    assert 'src="data:image/png;base64,' in icons.inline_html("warn")


def test_results_table_uses_icons_not_glyphs(window):
    from cfd_studio.ui.results_panel import _status_item

    for ok in (True, False):
        item = _status_item(ok, "Kennlinie passt")
        assert item.text() == "Kennlinie passt"                        # kein ✔/✘ mehr im Text
        assert not item.icon().isNull()
        assert item.data(256) == ("ok" if ok else "fail")


@pytest.mark.parametrize("language, typed, shown", [("de_DE", "2.5", "2,5"), ("de_DE", "2,5", "2,5"),
                                                    ("en_US", "2,5", "2.5"), ("en_US", "2.5", "2.5")])
def test_point_and_comma_both_separate_decimals(app, language, typed, shown):
    """„2.5“ darf nicht als 25 gelesen werden. Getippt wird in das Feld mit dem Fokus, wie bei der Tastatur."""
    from PySide6.QtCore import QLocale
    from PySide6.QtTest import QTest

    from cfd_studio.ui.widgets import CompactDoubleSpinBox, DecimalPointFilter

    flt = DecimalPointFilter(app)
    app.installEventFilter(flt)
    w = CompactDoubleSpinBox()
    try:
        w.setLocale(QLocale(language))
        w.setRange(0, 1000)
        w.setDecimals(3)
        w.show()
        w.activateWindow()
        w.setFocus()
        app.processEvents()
        target = app.focusWidget()
        assert target is w                                  # nicht die Eingabezeile darin
        w.selectAll()
        QTest.keyClicks(target, typed)
        w.interpretText()
        assert w.value() == pytest.approx(2.5) and w.text() == shown
        app.clipboard().setText(typed)
        w.setValue(0)
        w.selectAll()
        QTest.keyClick(target, Qt.Key_V, Qt.ControlModifier)
        w.interpretText()
        assert w.value() == pytest.approx(2.5)
    finally:
        app.removeEventFilter(flt)
        w.close()
        w.deleteLater()


def test_cht_results_table_shows_decimal_comma_and_warning_icon(app):
    from cfd_studio.ui.cht_panel import ChtPanel, _decimal_comma

    assert _decimal_comma("377.0 W / 120.5 W") == "377,0 W / 120,5 W"
    assert _decimal_comma("run-1.step") == "run-1.step"               # kein Dezimalpunkt zwischen Ziffern
    assert _decimal_comma("") == ""
    panel = ChtPanel(AppSettings(view3d="static"), lambda s: None)
    panel._fill_result_table([
        ("Ergebnisqualität", "Gesamt", "prüfen", "Einzelheiten unten"),
        ("Ergebnisqualität", "Energiebilanz", "in Ordnung", "auf 0.32 % geschlossen (Grenze 2 %)"),
        ("Vergleich mit mess", "Wärmestrom [W]", "377.0 / 120", "Abweichung +214.1 % – weicht ab"),
        ("Hinweise", "⚠", "Insel im Netz: 2.5 mm Spalt", ""),
    ])
    t = panel.results
    cells = {t.item(r, 0).text(): (t.item(r, 1), t.item(r, 2)) for r in range(t.rowCount())}
    assert cells["Energiebilanz"][1].text() == "auf 0,32 % geschlossen (Grenze 2 %)"
    assert cells["Wärmestrom [W]"][0].text() == "377,0 / 120"
    assert cells["Wärmestrom [W]"][1].text() == "Abweichung +214,1 % – weicht ab"
    hint_row = next(r for r in range(t.rowCount()) if t.item(r, 0).text() == "Hinweis")
    assert not t.item(hint_row, 0).icon().isNull()                    # Warndreieck statt „⚠“ im Text
    assert t.item(hint_row, 1).text() == "Insel im Netz: 2,5 mm Spalt"
    panel.deleteLater()


@pytest.mark.parametrize("start_group, target", [
    (0, "Varianten"), (0, "Festigkeit"), (0, "Netzstudie"), (1, "Varianten"), (3, "Grafik"), (2, "Ergebnisse"),
])
def test_selecting_tab_from_another_group_keeps_that_tab(app, start_group, target):
    """Von außen gewählter Reiter (z. B. nach einer Berechnung) bleibt gewählt; nur die Gruppe wechselt mit."""
    from cfd_studio.ui.cht_panel import ChtPanel

    panel = ChtPanel(AppSettings(view3d="static"), lambda s: None)
    tabs = panel.center
    changes = []
    tabs.select_group(start_group)
    tabs.currentChanged.connect(lambda i: changes.append(tabs.tabText(i)))
    index = next(i for i in range(tabs.count()) if tabs.tabText(i) == target)
    tabs.setCurrentIndex(index)
    assert tabs.tabText(tabs.currentIndex()) == target
    assert changes == [target]                                  # kein Zwischenstopp auf einem Nachbarreiter
    group = next(k for k, (_n, labels) in enumerate(tabs.groups()) if target in labels)
    assert tabs.current_group() == group
    assert tabs.isTabVisible(index)
    assert [tabs.tabText(i) for i in range(tabs.count()) if tabs.isTabVisible(i)] == tabs.groups()[group][1]  # Reihenfolge wie in der Leiste
    panel.deleteLater()
