"""Oberflächenpflege: Zahlenanzeige ohne Nullen, lesbare Diagrammfarben."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from cfd_studio.ui import theme  # noqa: E402
from cfd_studio.ui.widgets import CompactDoubleSpinBox  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("value, decimals, expected", [
    (72.0, 6, "72.0"),
    (1.0, 6, "1.0"),
    (0.0001, 6, "0.0001"),
    (0.000125, 6, "0.000125"),
    (59.97, 6, "59.97"),
])
def test_compact_spin_hides_trailing_zeros(app, value, decimals, expected):
    w = CompactDoubleSpinBox()
    w.setRange(-1e12, 1e12)
    w.setDecimals(decimals)
    w.setValue(value)
    point = w.locale().decimalPoint()
    assert w.text() == expected.replace(".", point)
    assert w.value() == pytest.approx(value)             # Anzeige kürzen ändert den Wert nicht


def test_compact_spin_keeps_typed_precision(app):
    w = CompactDoubleSpinBox()
    w.setRange(0.0, 1.0)
    w.setDecimals(6)
    w.lineEdit().setText(w.locale().toString(0.000123, "f", 6))
    assert w.valueFromText(w.lineEdit().text()) == pytest.approx(0.000123)


def _luminance(hex_: str) -> float:
    h = hex_.lstrip("#")
    out = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def _contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


@pytest.mark.parametrize("name", sorted(theme.SERIES))
def test_chart_series_readable_on_white_plot_area(name):
    assert _contrast(theme.SERIES[name], theme.BG_0) >= 3.0, name
