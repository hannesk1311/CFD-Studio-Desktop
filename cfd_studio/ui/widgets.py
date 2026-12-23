"""Kleine gemeinsame Eingabeelemente."""

from __future__ import annotations

import re

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence
from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QDoubleSpinBox, QLabel, QLineEdit, QSpinBox, QToolTip


class DecimalPointFilter(QObject):
    """Punkt und Komma gelten in Zahlenfeldern beide als Dezimalzeichen.

    Sonst hält Qt das jeweils andere Zeichen für eine Tausendergruppe: Aus „2.5“ wird bei deutschem Windows
    stillschweigend 25 (und aus „2,5“ bei englischem ebenso). Wirkt beim Tippen und beim Einfügen (Strg+V und
    Kontextmenü). „1.500“ kann auch 1500 heißen: Dann zeigt ein Hinweis, welcher Wert übernommen wurde.
    Die Tasten kommen am Zahlenfeld selbst an, nicht an seiner Eingabezeile.
    """

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 – Qt
        if event.type() not in (QEvent.KeyPress, QEvent.ContextMenu):
            return False
        spin = obj.parent() if isinstance(obj, QLineEdit) else obj
        if not isinstance(spin, QDoubleSpinBox) or spin.isReadOnly():
            return False
        if event.type() == QEvent.ContextMenu:
            menu = self.context_menu(spin)
            menu.exec(event.globalPos())
            menu.deleteLater()
            return True
        point = spin.locale().decimalPoint()
        if event.text() == ("." if point == "," else ","):
            spin.findChild(QLineEdit).insert(point)
            return True
        return event.matches(QKeySequence.Paste) and self.paste(spin)

    @staticmethod
    def paste(spin: QDoubleSpinBox) -> bool:
        """Zahl aus der Zwischenablage mit fremdem Dezimalzeichen einfügen; False: Qt liest sie selbst richtig."""
        point = spin.locale().decimalPoint()
        other = "." if point == "," else ","
        text = QGuiApplication.clipboard().text().strip()
        if text.count(other) != 1 or point in text:            # „5.000,5“
            return False
        new = text.replace(other, point)
        spin.findChild(QLineEdit).insert(new)
        if re.fullmatch(r"[+-]?[1-9]\d{0,2}[.,]\d{3}", text):
            QToolTip.showText(spin.mapToGlobal(spin.rect().bottomLeft()),
                              f"Übernommen als {new} (Dezimalzahl), nicht als {text.replace(other, '')}.", spin)
        return True

    def context_menu(self, spin: QDoubleSpinBox):
        """Kontextmenü des Feldes, „Einfügen“ mit derselben Umrechnung wie Strg+V."""
        edit = spin.findChild(QLineEdit)
        menu = edit.createStandardContextMenu()
        old = next((a for a in menu.actions() if a.objectName() == "edit-paste"), None)
        if old is not None:
            new = QAction(old.icon(), old.text(), menu)
            new.setObjectName("edit-paste")
            new.setEnabled(old.isEnabled())
            new.triggered.connect(lambda: self.paste(spin) or edit.paste())
            menu.insertAction(old, new)
            menu.removeAction(old)
        return menu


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
