"""Das Fenster passt auf einen Laptop-Bildschirm (1366 × 768), auch mit aufgeklappten Ergebnistabellen."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QMainWindow, QTableWidget, QWidget  # noqa: E402

from cfd_studio.ui.overlays import GraphicsTabs, graphics_stage  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def stage(app):
    view = QWidget()
    tabs = GraphicsTabs(view)
    tabs.addTab(view, "Grafik")
    for name in ("Ergebnisse", "Studien"):
        table = QTableWidget(30, 3)
        table.setMinimumHeight(260)                       # verlangt wie echte Seiten viel Höhe
        tabs.addTab(table, name)
    tabs.tall.add(tabs.widget(2))
    w = QMainWindow()
    w.setCentralWidget(graphics_stage(view, tabs))
    w.show()
    yield w, view, tabs
    w.close()


def settle(app):
    for _ in range(5):
        app.processEvents()


@pytest.mark.parametrize("page", [1, 2])
def test_open_table_does_not_enlarge_the_window(app, stage, page):
    w, view, tabs = stage
    w.resize(1000, 480)
    tabs.setCurrentIndex(page)
    settle(app)
    assert w.height() == 480
    assert view.height() >= 240 and tabs.height() >= 150 and view.height() + tabs.height() <= 480


def test_large_window_keeps_the_usual_heights(app, stage):
    w, view, tabs = stage
    w.resize(1000, 1000)
    for page, height in ((1, GraphicsTabs.EXPANDED), (2, GraphicsTabs.TALL)):
        tabs.setCurrentIndex(page)
        settle(app)
        assert tabs.height() == height and view.height() >= 1000 - height - 40
    tabs.setCurrentIndex(0)                               # „Grafik“: nur die Reiterzeile bleibt
    settle(app)
    assert tabs.height() < 60 and view.height() > 900
