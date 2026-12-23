"""Kleine gemeinsame Eingabeelemente."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QDoubleSpinBox, QLabel, QLineEdit, QSpinBox


class DecimalPointFilter(QObject):
    """Punkt statt Komma tippen: In Feldern mit Dezimalkomma wird der getippte Punkt zum Komma.

    Sonst liest Qt „2.5“ als Tausendergruppe, und im Feld steht stillschweigend 25 statt 2,5.
    Wirkt nur für Eingabefelder (QDoubleSpinBox) in einer Sprache mit Dezimalkomma.
    """

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 – Qt
        if event.type() == QEvent.KeyPress and event.text() == "." and isinstance(obj, QLineEdit):
            spin = obj.parent()
            if isinstance(spin, QAbstractSpinBox) and isinstance(spin, QDoubleSpinBox) \
                    and spin.locale().decimalPoint() == ",":
                obj.insert(",")
                return True
        return False


class CompactDoubleSpinBox(QDoubleSpinBox):
    """Zeigt Werte ohne überflüssige Nullen (72 statt 72.000000), mindestens eine Nachkommastelle.

    Eingabe und Genauigkeit bleiben unverändert (``decimals``); nur die Anzeige wird gekürzt.
    """

    def textFromValue(self, value: float) -> str:
        text = super().textFromValue(value)
        point = self.locale().decimalPoint()
        if point not in text:
            return text
        head, _, tail = text.partition(point)
        tail = tail.rstrip("0") or "0"
        return head + point + tail


def double_spin(minimum: float, maximum: float, value: float, decimals: int, suffix: str,
                step: float | None = None) -> QDoubleSpinBox:
    w = QDoubleSpinBox()
    w.setRange(minimum, maximum)
    w.setDecimals(decimals)
    w.setValue(value)
    w.setSuffix(f" {suffix}" if suffix else "")
    w.setKeyboardTracking(False)  # Änderung erst nach Eingabeende melden
    if step:
        w.setSingleStep(step)
    w.setMinimumWidth(140)
    return w


def int_spin(minimum: int, maximum: int, value: int, suffix: str = "") -> QSpinBox:
    w = QSpinBox()
    w.setRange(minimum, maximum)
    w.setValue(value)
    w.setSuffix(f" {suffix}" if suffix else "")
    w.setKeyboardTracking(False)
    w.setMinimumWidth(140)
    return w


def decade_combo(values: list[float], current: float) -> QComboBox:
    """Auswahl für Zehnerpotenzen (Residuenziele)."""
    w = QComboBox()
    for v in values:
        w.addItem(f"{v:.0e}", v)
    idx = min(range(len(values)), key=lambda i: abs(values[i] - current))
    w.setCurrentIndex(idx)
    return w


def info_label(text: str = "") -> QLabel:
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setStyleSheet("color: palette(mid);")
    return lbl


def heading(text: str) -> QLabel:
    """Zwischenüberschrift; ``property_manager.group_page`` macht daraus den Kopf einer einklappbaren Gruppe."""
    lbl = QLabel(f"<b>{text}</b>")
    lbl.setProperty("sectionHeading", text)
    return lbl


def fit_combos(root, max_width: int = 200, min_width: int = 120) -> None:
    """Breite Auswahlfelder unter ``root`` passen sich der verfügbaren Breite an (statt so breit wie
    ihr längster Eintrag zu sein, was die ganze Seite verbreitert); der volle Text steht in der
    aufgeklappten Liste."""
    from PySide6.QtWidgets import QComboBox, QFormLayout, QSizePolicy

    for form in root.findChildren(QFormLayout):      # bei wenig Platz Beschriftung über das Feld
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
    for cb in root.findChildren(QComboBox):
        if cb.minimumSizeHint().width() <= max_width:
            continue
        cb.setSizePolicy(QSizePolicy.Ignored, cb.sizePolicy().verticalPolicy())
        cb.setMinimumWidth(min_width)
        if cb.count():
            cb.view().setMinimumWidth(cb.view().sizeHintForColumn(0) + 30)
