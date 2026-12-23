"""Größere Systemschrift (Windows, hohe Skalierung): Eigenschaftenseiten passen sich der Spalte an."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

FONT_PT = 17.0          # PhysicsPanel war so ≈ 566 px breit wie mit den Windows-Schriften


@pytest.fixture()
def big_font():
    app = QApplication.instance() or QApplication([])
    old = app.font()
    font = app.font()
    font.setPointSizeF(FONT_PT)
    app.setFont(font)
    try:
        yield app
    finally:
        app.setFont(old)


def _too_wide(pages, app, names) -> list[str]:
    out = []
    for name, i in names:
        pages.setCurrentIndex(i)
        app.processEvents()
        area = pages.widget(i)
        if area.widget().width() > area.viewport().width() + 1:
            worst = sorted(area.widget().findChildren(QWidget), key=lambda w: -w.minimumSizeHint().width())
            what = [f"{type(w).__name__} {w.minimumSizeHint().width()}" for w in worst[:6]]
            out.append(f"{name}: {area.widget().width()} > {area.viewport().width()} ({', '.join(what)})")
    return out


def test_single_fluid_pages_fit_with_large_font(big_font):
    from cfd_studio.app.config import AppSettings
    from cfd_studio.ui.main_window import MainWindow

    window = MainWindow(AppSettings(view3d="static"))
    window.resize(1000, 700)
    window.show()
    window.sidebar.open_properties()
    pages = window.pages
    bad = _too_wide(pages, big_font, [(type(pages.widget(i).widget()).__name__, i) for i in range(pages.count())])
    window.modified = False
    window.close()
    assert not bad, "\n".join(bad)


def test_assembly_pages_fit_with_large_font(big_font):
    from cfd_studio.app.config import AppSettings
    from cfd_studio.ui.cht_panel import ChtPanel

    p = ChtPanel(AppSettings(), lambda s: None)
    p.resize(1300, 800)
    p.show()
    for _ in range(5):
        big_font.processEvents()
    p.sidebar.open_properties()
    bad = _too_wide(p.pages, big_font, list(p.page_index.items()))
    p.close()
    assert not bad, "\n".join(bad)
