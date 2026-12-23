"""Eingabefelder: Pfeile und Häkchen müssen sichtbar sein (das Stylesheet ersetzt die von Fusion)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from cfd_studio.tests.test_property_manager import app  # noqa: E402, F401
from cfd_studio.ui import theme  # noqa: E402


def dark(widget, x0, y0, x1, y1, light=False):
    img = widget.grab().toImage()
    vals = [img.pixelColor(x, y).lightness() for x in range(x0, x1) for y in range(y0, y1)]
    return sum(v > 200 if light else v < 140 for v in vals)


def test_arrows_and_check_mark_are_drawn(app):  # noqa: F811
    theme.apply(app)
    for w in (QtWidgets.QDoubleSpinBox(), QtWidgets.QComboBox()):
        w.resize(120, 26)
        w.show()
        app.processEvents()
        assert dark(w, 102, 3, 117, 23) >= 8, type(w).__name__
        if isinstance(w, QtWidgets.QDoubleSpinBox):           # oben und unten je ein Pfeil
            assert dark(w, 102, 3, 117, 12) >= 4 and dark(w, 102, 14, 117, 23) >= 4
    box = QtWidgets.QCheckBox("x")
    box.setChecked(True)
    box.resize(60, 24)
    box.show()
    app.processEvents()
    assert dark(box, 3, 7, 13, 17, light=True) >= 6
