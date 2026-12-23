"""Befehlsleiste wie der CommandManager in SolidWorks Flow Simulation.

Ein Reiter „Flow Simulation“ unter der Leiste, darüber Gruppen aus Spalten: bis zu drei kleine Knöpfe
übereinander (Symbol neben Text) oder ein großer Knopf (Symbol über Text), mit Pfeil für die Auswahl.
Die Befehle sind ``QAction``s; bedienbar und sichtbar gelten damit für Leiste und Menü gemeinsam.

Passt die Leiste nicht ins Fenster, werden erst die Abstände klein, dann lange Beschriftungen zweizeilig,
und zuletzt wandern die hintersten Spalten in den Knopf „Weitere“. Abgeschnitten wird nichts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QEvent, QPointF, QRect, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPolygonF
from PySide6.QtWidgets import (
    QFrame, QMenu, QSizePolicy, QStyle, QStyleOptionToolButton, QStylePainter, QTabBar, QToolBar, QToolButton,
    QVBoxLayout, QWidget,
)

from cfd_studio.ui import theme
from cfd_studio.ui.icons import icon

ICON_BIG, ICON_SMALL = 24, 16
MARGIN, SEPARATOR = 4, 7
ARROW_ZONE = 16           # Höhe (groß) bzw. Breite (klein) der Fläche, die bei geteilten Knöpfen das Menü öffnet


@dataclass
class Item:
    """Ein Befehl der Leiste. Nur ``action``: Klick führt aus. Nur ``menu``: Klick öffnet die Auswahl.
    Beides: der Knopf führt aus, der Pfeil öffnet die Auswahl."""

    key: str
    action: QAction | None = None
    menu: QMenu | None = None
    label: str = ""                                # leer: ``iconText`` der Aktion
    compact: str = ""                              # schmalere (zweizeilige) Beschriftung für enge Fenster
    icon: str = ""                                 # Symbolname für Menüknöpfe ohne Aktion
    tip: str = ""
    when: Callable[[], bool] | None = None         # zusätzlich zur Sichtbarkeit der Aktion


def empty_menu(menu: QMenu) -> None:
    """Wie ``menu.clear()``, aber gemeinsam genutzte Aktionen bleiben heil: PySide6 macht bei ``clear()`` die
    Python-Objekte aller Einträge ungültig, auch die der Aktionen des Hauptfensters."""
    for sub in menu.findChildren(QMenu, "", Qt.FindDirectChildrenOnly):
        sub.deleteLater()
    for action in menu.actions():
        menu.removeAction(action)
        if action.parent() == menu:              # eigener Eintrag oder Trennstrich
            action.deleteLater()


class RibbonButton(QToolButton):
    state_changed = Signal()                       # sichtbar/unsichtbar: die Leiste ordnet neu

    def __init__(self, item: Item, big: bool, parent: QWidget | None = None):
        super().__init__(parent)
        self.item, self.big, self.level = item, big, 0
        self.setAutoRaise(True)
        self.setFocusPolicy(Qt.TabFocus)
        if item.action is None:                    # reiner Menüknopf: eigene Aktion trägt Zustand und Symbol
            self.command = QAction(item.label.replace("\n", " "), self)
            self.command.setIcon(icon(item.icon))
            self.command.setToolTip(item.tip or item.label.replace("\n", " "))
        else:
            self.command = item.action
            self.clicked.connect(lambda _checked=False: self.command.trigger())
        if item.menu is not None:
            self.setMenu(item.menu)
            self.setPopupMode(QToolButton.InstantPopup if item.action is None else QToolButton.DelayedPopup)
        self._wanted: bool | None = None
        self.command.changed.connect(self.sync)
        self.sync()

    # ---- Zustand
    def wanted(self) -> bool:
        return self.command.isVisible() and (self.item.when is None or bool(self.item.when()))

    def sync(self) -> None:
        self.setEnabled(self.command.isEnabled())
        self.setToolTip(self.item.tip or self.command.toolTip())
        self.setAccessibleName(self.label())
        self.update()
        if self.wanted() != self._wanted:
            self._wanted = self.wanted()
            self.state_changed.emit()

    def label(self) -> str:
        """Beschriftung in einer Zeile (auch für „Weitere“ und Vorlesehilfen)."""
        return (self.item.label or self.command.iconText()).replace("\n", " ")

    def lines(self, level: int) -> list[str]:
        if not self.big:
            return [self.label()]
        text = (self.item.compact if level > 1 else "") or self.item.label or self.command.iconText()
        return text.split("\n")

    # ---- Maße
    def hint(self, level: int) -> int:
        """Nötige Breite in Stufe 0 (normal), 1 (kleine Abstände) oder 2 (auch zweizeilig)."""
        fm = self.fontMetrics()
        text = max(fm.horizontalAdvance(s) for s in self.lines(level))
        if self.big:
            return max(text, ICON_BIG) + (6 if level else 12)
        pad = 3 if level else 6
        return pad + ICON_SMALL + 4 + text + pad + (12 if self.item.menu is not None else 0)

    def sizeHint(self) -> QSize:  # noqa: N802 – Qt
        return QSize(self.hint(self.level), self.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802 – Qt
        return self.sizeHint()

    # ---- Bedienung
    def arrow_rect(self) -> QRect:
        if self.big:
            return QRect(0, self.height() - ARROW_ZONE, self.width(), ARROW_ZONE)
        return QRect(self.width() - ARROW_ZONE, 0, ARROW_ZONE, self.height())

    def mousePressEvent(self, event) -> None:  # noqa: N802 – Qt
        split = self.item.menu is not None and self.item.action is not None
        if split and event.button() == Qt.LeftButton and self.arrow_rect().contains(event.position().toPoint()):
            self.showMenu()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 – Qt
        enter = event.key() in (Qt.Key_Return, Qt.Key_Enter)
        if self.item.menu is not None and (event.key() == Qt.Key_Down or (enter and self.item.action is None)):
            self.showMenu()
        elif enter:
            self.click()
        else:
            super().keyPressEvent(event)

    # ---- Zeichnen
    def paintEvent(self, _event) -> None:  # noqa: N802 – Qt
        p = QStylePainter(self)
        opt = QStyleOptionToolButton()
        self.initStyleOption(opt)
        opt.text = ""
        opt.icon = QIcon()
        opt.arrowType = Qt.NoArrow
        opt.features = QStyleOptionToolButton.ToolButtonFeature(0)      # Hintergrund ohne Qt-Menüpfeil
        opt.subControls = QStyle.SC_ToolButton
        p.drawComplexControl(QStyle.CC_ToolButton, opt)
        enabled = self.isEnabled()
        color = QColor(theme.TEXT if enabled else theme.TEXT_3)
        p.setPen(color)
        mode = QIcon.Mode.Normal if enabled else QIcon.Mode.Disabled
        w, h, fm = self.width(), self.height(), self.fontMetrics()
        lines = self.lines(self.level)
        arrow = None
        if self.big:
            self.command.icon().paint(p, QRect((w - ICON_BIG) // 2, 4, ICON_BIG, ICON_BIG), Qt.AlignCenter, mode)
            y = 4 + ICON_BIG + 2
            for line in lines:
                p.drawText(QRect(0, y, w, fm.height()), Qt.AlignHCenter | Qt.AlignVCenter, line)
                y += fm.height()
            if self.item.menu is not None:
                arrow = QPointF(w / 2, h - 7)
        else:
            pad = 3 if self.level else 6
            self.command.icon().paint(p, QRect(pad, (h - ICON_SMALL) // 2, ICON_SMALL, ICON_SMALL),
                                      Qt.AlignCenter, mode)
            x = pad + ICON_SMALL + 4
            p.drawText(QRect(x, 0, w - x, h), Qt.AlignLeft | Qt.AlignVCenter, lines[0])
            if self.item.menu is not None:
                arrow = QPointF(w - pad - 3, h / 2)
        if arrow is not None:
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawPolygon(QPolygonF([arrow + QPointF(-3.5, -2), arrow + QPointF(3.5, -2), arrow + QPointF(0, 2)]))


class Ribbon(QWidget):
    """``groups``: Liste von Gruppen (durch Striche getrennt), jede eine Liste von Spalten. Eine Spalte ist ein
    ``Item`` (großer Knopf) oder eine Liste von bis zu drei ``Item``s (kleine Knöpfe übereinander)."""

    def __init__(self, groups: list, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("ribbon")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._busy = True                                    # erst nach dem Aufbau anordnen
        self.buttons: dict[str, RibbonButton] = {}
        self.columns: list[tuple[int, list[RibbonButton]]] = []
        for g, group in enumerate(groups):
            for column in group:
                items = column if isinstance(column, list) else [column]
                col = [RibbonButton(item, not isinstance(column, list), self) for item in items]
                self.buttons.update({b.item.key: b for b in col})
                self.columns.append((g, col))
        self.more_menu = QMenu(self)
        self.more_menu.aboutToShow.connect(self.fill_more)
        self.more = RibbonButton(Item("more", menu=self.more_menu, label="Weitere", icon="more",
                                      tip="Befehle, für die das Fenster zu schmal ist"), True, self)
        self.separators = [QFrame(self) for _ in range(len(groups) + 1)]
        for line in self.separators:
            line.setObjectName("ribbonSeparator")
        self.placed: list[RibbonButton] = []
        self.overflowed: list[RibbonButton] = []
        self.full_width = 0
        for b in self.buttons.values():
            b.state_changed.connect(self.relayout)
        self._busy = False
        self.relayout()

    # ---- Maße
    def _height(self) -> int:
        fm = self.fontMetrics()
        return 3 * max(22, fm.height() + 5, (ICON_BIG + 2 * fm.height() + 18) // 3)

    def _measure(self, level: int):
        cols = [(g, [b for b in col if b.wanted()]) for g, col in self.columns]
        cols = [(g, col, max(b.hint(level) for b in col)) for g, col in cols if col]
        gaps = max(len({g for g, _col, _w in cols}) - 1, 0)
        return cols, 2 * MARGIN + gaps * SEPARATOR + sum(w for _g, _col, w in cols)

    def sizeHint(self) -> QSize:  # noqa: N802 – Qt
        return QSize(self.full_width, self._height() + 4)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 – Qt
        return QSize(80, self._height() + 4)                 # sonst lässt sich das Fenster nicht verkleinern

    # ---- Anordnen
    def relayout(self) -> None:
        if self._busy:
            return
        self._busy = True
        try:
            self._relayout()
        finally:
            self._busy = False

    def _relayout(self) -> None:
        height, width = self._height(), self.width()
        if self.height() != height + 4:
            self.setFixedHeight(height + 4)
        level = 0
        cols, total = self._measure(level)
        if total != self.full_width:
            self.full_width = total
            self.updateGeometry()
        while total > width and level < 2:
            level += 1
            cols, total = self._measure(level)
        rest: list = []
        if total > width:                                    # „Weitere“: von hinten wegnehmen
            used, keep, last = 2 * MARGIN + SEPARATOR + self.more.hint(level), 0, None
            for g, _col, w in cols:
                need = w + (SEPARATOR if last is not None and g != last else 0)
                if used + need > width:
                    break
                used, last, keep = used + need, g, keep + 1
            cols, rest = cols[:keep], cols[keep:]
        x, last, line = MARGIN, None, 0
        self.placed = []
        for g, col, w in cols:
            if last is not None and g != last:
                x, line = self._separator(line, x, height), line + 1
            y = 2
            for b in col:
                h = height if b.big else height // 3
                b.level = level
                b.setGeometry(x, y, w, h)
                b.setVisible(True)
                b.update()
                y += h
                self.placed.append(b)
            x, last = x + w, g
        self.overflowed = [b for _g, col, _w in rest for b in col]
        if rest:
            if cols:
                x, line = self._separator(line, x, height), line + 1
            self.more.level = level
            self.more.setGeometry(x, 2, self.more.hint(level), height)
        self.more.setVisible(bool(rest))
        for frame in self.separators[line:]:
            frame.hide()
        for b in self.buttons.values():
            if b not in self.placed:
                b.setVisible(False)

    def _separator(self, index: int, x: int, height: int) -> int:
        self.separators[index].setGeometry(x + SEPARATOR // 2, 5, 1, height - 6)
        self.separators[index].show()
        return x + SEPARATOR

    def fill_more(self) -> None:
        """Alle Befehle, die nicht in die Leiste passen, mit ihren Auswahlmenüs."""
        empty_menu(self.more_menu)
        for b in self.overflowed:
            menu = b.item.menu
            if menu is None:
                self.more_menu.addAction(b.command)
                continue
            menu.setTitle(b.label())                 # geteilte Knöpfe: der Befehl selbst steht in der Auswahl
            menu.setIcon(b.command.icon())
            menu.menuAction().setEnabled(b.command.isEnabled())
            self.more_menu.addAction(menu.menuAction())

    def resizeEvent(self, event) -> None:  # noqa: N802 – Qt
        super().resizeEvent(event)
        self.relayout()

    def showEvent(self, event) -> None:  # noqa: N802 – Qt
        super().showEvent(event)
        self.relayout()                                      # erst jetzt stehen Schrift und Stil fest

    def changeEvent(self, event) -> None:  # noqa: N802 – Qt
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange) and self.isVisible():   # nicht beim Abbau
            self.relayout()


class CommandManager(QToolBar):
    """Die Leiste im Hauptfenster: Befehle oben, darunter der Reiter wie in SolidWorks."""

    TAB = "Flow Simulation"

    def __init__(self, groups: list, parent: QWidget | None = None):
        super().__init__("Befehlsleiste", parent)
        self.setObjectName("commandManager")
        self.setMovable(False)
        self.setFloatable(False)
        self.toggleViewAction().setVisible(False)
        box = QWidget()
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.ribbon = Ribbon(groups)
        self.tab_bar = QTabBar()
        self.tab_bar.setObjectName("commandTabs")
        self.tab_bar.setShape(QTabBar.RoundedSouth)
        self.tab_bar.setDrawBase(False)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setFocusPolicy(Qt.NoFocus)
        self.tab_bar.addTab(self.TAB)
        lay.addWidget(self.ribbon)
        lay.addWidget(self.tab_bar)
        self.addWidget(box)

    def button(self, key: str) -> RibbonButton:
        return self.ribbon.buttons[key]


def stylesheet() -> str:
    return f"""
QToolBar#commandManager {{ background: {theme.BG_1}; border: 0; border-bottom: 1px solid {theme.LINE};
    padding: 0; spacing: 0; }}
QWidget#ribbon {{ background: {theme.BG_0}; border-bottom: 1px solid {theme.LINE}; }}
QWidget#ribbon QToolButton {{ padding: 0; }}
QFrame#ribbonSeparator {{ background: {theme.LINE}; border: 0; }}
QMenu::icon:checked {{ background: {theme.SEL}; border: 1px solid {theme.ACCENT}; border-radius: 2px; }}
QTabBar#commandTabs::tab {{ background: {theme.BG_1}; color: {theme.TEXT_2}; padding: 3px 14px; border: 0;
    border-right: 1px solid {theme.LINE}; border-top: 2px solid transparent; }}
QTabBar#commandTabs::tab:selected {{ background: {theme.BG_0}; color: {theme.TEXT};
    border-top-color: {theme.ACCENT}; }}
"""
