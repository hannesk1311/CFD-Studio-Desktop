"""Linke Spalte wie in SolidWorks Flow Simulation: Analysebaum oder Eigenschaften über die volle Höhe.

* ``FlowSidebar``: oben die Symbolreiter „Analysebaum | Eigenschaften“, darunter immer nur eines von beiden.
  Ein Mausklick auf einen Eintrag öffnet seine Eigenschaften mit ✓ (übernehmen) und ✗ (verwerfen). Pfeiltasten
  und Seitenwechsel aus dem Code lassen den Baum stehen.
* ``CollapsibleGroup``: Gruppe mit grauem Kopf und Pfeil; ``group_page`` und ``split_form`` teilen eine
  fertige Seite in solche Gruppen, ohne ihre Felder neu anzulegen.
* ``WidgetState``: Stand der Eingabefelder einer Seite, damit ✗ ihn wiederherstellen kann.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractSlider, QButtonGroup, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSizePolicy, QSpinBox, QStackedWidget, QTableWidget, QToolButton,
    QVBoxLayout, QWidget,
)

from cfd_studio.ui import theme
from cfd_studio.ui.icons import icon

TREE, PROPERTIES = 0, 1


# ---------------------------------------------------------------------- Gruppen
class CollapsibleGroup(QWidget):
    """Gruppe im PropertyManager: grauer Kopf mit Pfeil, Klick klappt den Inhalt ein."""

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 4)
        lay.setSpacing(0)
        self.header = QToolButton()
        self.header.setObjectName("pmGroup")
        self.header.setText(title)
        self.header.setCheckable(True)
        self.header.setChecked(True)
        self.header.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.header.setArrowType(Qt.DownArrow)
        self.header.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.header.setToolTip("Gruppe ein- oder ausklappen")
        self.header.toggled.connect(self.set_expanded)
        self.body = QWidget()
        self.content = QVBoxLayout(self.body)
        self.content.setContentsMargins(6, 6, 2, 4)
        lay.addWidget(self.header)
        lay.addWidget(self.body)

    def title(self) -> str:
        return self.header.text()

    def expanded(self) -> bool:
        return self.header.isChecked()

    def set_expanded(self, on: bool) -> None:
        self.header.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
        self.body.setVisible(on)
        if self.header.isChecked() != on:
            self.header.setChecked(on)


def _move(item, layout) -> None:
    """Feld oder Unterlayout in ein anderes Layout verschieben."""
    if isinstance(item, QWidget):
        layout.addWidget(item)
    elif item.layout() is not None:
        sub = item.layout()
        sub.setParent(None)
        layout.addLayout(sub)


def group_page(page: QWidget, first: str = "") -> list[CollapsibleGroup]:
    """Seite nach ihren Zwischenüberschriften (``widgets.heading``) und Rahmen (QGroupBox) in einklappbare
    Gruppen teilen. ``first`` ist der Titel der Gruppe vor der ersten Zwischenüberschrift (leer: ohne Gruppe)."""
    layout = page.layout()
    items = []
    while layout.count():
        # removeWidget löscht auch den Layout-Eintrag (takeAt nicht): Solange der alte lebt, meldet Qt dem neuen
        # keine Größenänderungen, und ein länger gewordener Text überlappt das Feld darunter.
        w = layout.itemAt(0).widget()
        if w is not None:
            layout.removeWidget(w)
            items.append(w)
        else:
            items.append(layout.takeAt(0))
    groups: list[CollapsibleGroup] = []
    current = None

    def new_group(title: str) -> CollapsibleGroup:
        g = CollapsibleGroup(title)
        layout.addWidget(g)
        groups.append(g)
        return g

    for it in items:
        w = it if isinstance(it, QWidget) else None
        if w is not None and w.property("pageHeading"):
            layout.addWidget(w)
            if first:
                current = new_group(first)
        elif w is not None and w.property("sectionHeading"):
            current = new_group(w.property("sectionHeading"))
            w.hide()
            w.setParent(None)
            w.deleteLater()
        elif isinstance(w, QGroupBox) and w.title():
            g = new_group(w.title())
            w.setTitle("")
            w.setObjectName("pmPlainBox")
            g.content.setContentsMargins(0, 0, 0, 0)
            g.content.addWidget(w)
            current = None
        elif isinstance(w, CollapsibleGroup):
            layout.addWidget(w)
            groups.append(w)
            current = None
        elif w is None and it.layout() is None:
            continue                                   # Abstandhalter: unten kommt ein neuer
        else:
            _move(it, current.content if current is not None else layout)
    layout.addStretch()
    return groups


def split_form(form: QFormLayout, sections: list[tuple[str, list]]) -> tuple[list[CollapsibleGroup], dict]:
    """Zeilen eines Formulars auf Gruppen verteilen. ``sections``: (Titel, [Felder]). Liefert die Gruppen und
    zu jedem Feld sein neues Formular (für ``setRowVisible``)."""
    groups, where = [], {}
    for title, fields in sections:
        g = CollapsibleGroup(title)
        target = QFormLayout()
        target.setRowWrapPolicy(form.rowWrapPolicy())
        target.setFieldGrowthPolicy(form.fieldGrowthPolicy())
        for field in fields:
            row = form.takeRow(form.getWidgetPosition(field)[0])
            label = row.labelItem.widget() if row.labelItem is not None else None
            if label is not None:
                target.addRow(label, field)
            else:
                target.addRow("", field)
            where[field] = target
        g.content.addLayout(target)
        groups.append(g)
    return groups, where


# ------------------------------------------------------------------- Stand merken
class WidgetState:
    """Werte aller Eingabefelder unter ``root`` (auch in Tabellen) merken und zurückschreiben.

    Geschrieben wird über die normalen Signale, abhängige Felder rechnen also mit. Weil ein Feld dabei ein
    anderes verändern kann, wird wiederholt, bis alles wieder stimmt."""

    PASSES = 4

    def __init__(self, root: QWidget):
        self.root = root
        self.values = self._read()

    @staticmethod
    def _get(w):
        if isinstance(w, QComboBox):
            data = w.currentData()
            return ("combo", data if isinstance(data, (str, int, float)) else None, w.currentText())
        if isinstance(w, (QSpinBox, QDoubleSpinBox)):
            return ("value", w.value())
        if isinstance(w, QAbstractSlider):
            return ("value", w.value())
        if isinstance(w, QLineEdit):
            return ("text", w.text())
        if isinstance(w, QAbstractButton) and w.isCheckable():
            return ("check", w.isChecked())
        if isinstance(w, QAbstractButton) and "settings" in {bytes(n).decode() for n in w.dynamicPropertyNames()}:
            return ("settings", w.property("settings"), w.text())     # Knopf mit eigenem Dialog (Partikel)
        return None

    @staticmethod
    def _set(w, state) -> None:
        kind = state[0]
        if kind == "combo":
            i = w.findData(state[1]) if state[1] is not None else w.findText(state[2])
            if i >= 0:
                w.setCurrentIndex(i)
            if w.isEditable() and w.currentText() != state[2]:
                w.setEditText(state[2])
                w.lineEdit().editingFinished.emit()
        elif kind == "value":
            w.setValue(state[1])
        elif kind == "text":
            w.setText(state[1])
            w.editingFinished.emit()
        elif kind == "check":
            w.setChecked(state[1])
        elif kind == "settings":
            w.setProperty("settings", state[1])
            w.setText(state[2])

    def _fields(self):
        """(Schlüssel, Feld) – Tabellenfelder über Zeile und Spalte, weil Tabellen neu gefüllt werden."""
        tables = self.root.findChildren(QTableWidget)
        in_table = set()
        for t in tables:
            in_table.update(id(w) for w in t.findChildren(QWidget))
        for w in self.root.findChildren(QWidget):
            if id(w) in in_table or w.objectName() in ("pmGroup", "helpButton"):
                continue
            if isinstance(w.parentWidget(), (QComboBox, QSpinBox, QDoubleSpinBox)):
                continue                               # Textfeld im Innern eines Feldes
            yield ("w", id(w)), w
        for t in tables:
            for r in range(t.rowCount()):
                for c in range(t.columnCount()):
                    w = t.cellWidget(r, c)
                    if w is not None:
                        yield ("t", id(t), r, c), w

    def _read(self) -> dict:
        out = {}
        for key, w in self._fields():
            state = self._get(w)
            if state is not None:
                out[key] = state
        for t in self.root.findChildren(QTableWidget):
            for r in range(t.rowCount()):
                for c in range(t.columnCount()):
                    it = t.item(r, c)
                    if it is not None and it.flags() & Qt.ItemIsEditable:
                        out[("i", id(t), r, c)] = ("item", it.text())
        return out

    def changed(self) -> bool:
        return self._read() != self.values

    def restore(self) -> bool:
        """Gemerkte Werte zurückschreiben. Liefert, ob danach alles übereinstimmt."""
        for _ in range(self.PASSES):
            now = self._read()
            if now == self.values:
                return True
            for key, w in list(self._fields()):
                want = self.values.get(key)
                if want is not None and self._get(w) != want:
                    self._set(w, want)
            for t in self.root.findChildren(QTableWidget):
                for r in range(t.rowCount()):
                    for c in range(t.columnCount()):
                        want = self.values.get(("i", id(t), r, c))
                        it = t.item(r, c)
                        if want is not None and it is not None and it.text() != want[1]:
                            it.setText(want[1])
        return self._read() == self.values


# --------------------------------------------------------------------- Seitenleiste
class _PropertiesArea(QWidget):
    """Eigenschaften samt Kopf. Eingabe- und Esc-Taste kommen hier an, wenn kein Feld sie selbst braucht."""

    accept_key = Signal()
    cancel_key = Signal()

    def keyPressEvent(self, event) -> None:  # noqa: N802 – Qt
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.accept_key.emit()
        elif event.key() == Qt.Key_Escape:
            self.cancel_key.emit()
        else:
            super().keyPressEvent(event)
            return
        event.accept()


class FlowSidebar(QFrame):
    """Analysebaum und Eigenschaften in einer Spalte.

    ``item_opened(item)`` meldet den Mausklick auf einen Baumeintrag; die Ansicht entscheidet, ob er
    Eigenschaften hat, und ruft dann :meth:`open_properties`. ``page_opened`` meldet, dass die Eigenschaften
    ohne Klick auf einen Eintrag sichtbar wurden (Reiter gewählt oder Seite gewechselt)."""

    item_opened = Signal(object)
    closed = Signal(bool)              # Eigenschaften geschlossen; True = mit ✓ bestätigt
    page_opened = Signal()

    def __init__(self, tree: QWidget, pages: QStackedWidget, width: int = 380):
        super().__init__()
        self.setMinimumWidth(270)          # schmaler würde die breiteste Eigenschaftenseite abgeschnitten
        self.setMaximumWidth(700)
        self._width = width
        self.resize(width, 600)
        self.tree, self.pages = tree, pages
        self._restore: Callable[[], None] | None = None
        self._session_page: int | None = None      # Seite, für die ✗ gilt; None = nichts offen
        self._press: tuple | None = None
        self._closing = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        bar = QWidget()
        bar.setObjectName("pmTabs")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(4, 3, 4, 0)
        bl.setSpacing(2)
        self.tabs = QButtonGroup(self)
        self.tabs.setExclusive(True)
        for i, (name, text, tip) in enumerate((("tree", "Analysebaum", "Analysebaum: Eingabedaten und Ergebnisse"),
                                               ("properties", "Eigenschaften",
                                                "Eigenschaften des gewählten Eintrags"))):
            b = QToolButton()
            b.setObjectName("pmTab")
            b.setIcon(icon(name))
            b.setIconSize(QSize(20, 20))
            b.setText(text)
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.TabFocus)
            b.setToolTip(tip)
            self.tabs.addButton(b, i)
            bl.addWidget(b)
        bl.addStretch()
        self.tabs.button(TREE).setChecked(True)
        self.tabs.idClicked.connect(self._on_tab)
        lay.addWidget(bar)

        self.stack = QStackedWidget()
        self.stack.addWidget(tree)
        area = self._area = _PropertiesArea()
        area.setFocusPolicy(Qt.StrongFocus)
        al = QVBoxLayout(area)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(0)
        al.addWidget(self._build_header())
        al.addWidget(pages, 1)
        area.accept_key.connect(self.accept)
        area.cancel_key.connect(self.reject)
        self.stack.addWidget(area)
        lay.addWidget(self.stack, 1)
        for i in range(pages.count()):                 # Überschrift und ? stehen jetzt im Kopf
            head = self._page_heading(i)
            if head is not None:
                head.hide()

        tree.viewport().installEventFilter(self)
        tree.itemClicked.connect(self._on_item_clicked)
        pages.currentChanged.connect(self._on_page_changed)

    def _build_header(self) -> QWidget:
        head = QWidget()
        head.setObjectName("pmHead")
        head.setAttribute(Qt.WA_StyledBackground, True)
        hl = QVBoxLayout(head)
        hl.setContentsMargins(8, 5, 6, 5)
        hl.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.symbol = QLabel()
        self.title = QLabel()
        self.title.setObjectName("pmTitle")
        self.title.setWordWrap(True)
        top.addWidget(self.symbol, 0, Qt.AlignTop)
        top.addWidget(self.title, 1)
        self.ok_btn = self._head_button("ok", "Übernehmen und zurück zum Analysebaum (Eingabetaste)", self.accept)
        self.cancel_btn = self._head_button("fail", "Änderungen seit dem Öffnen verwerfen (Esc)", self.reject)
        self.help_btn = self._head_button("", "Anleitung zu dieser Funktion öffnen", self._open_help)
        self.help_btn.setText("?")
        for b in (self.ok_btn, self.cancel_btn, self.help_btn):
            top.addWidget(b, 0, Qt.AlignTop)
        hl.addLayout(top)
        return head

    @staticmethod
    def _head_button(icon_name: str, tip: str, slot) -> QToolButton:
        b = QToolButton()
        b.setObjectName("pmHeadBtn")
        if icon_name:
            b.setIcon(icon(icon_name))
        b.setIconSize(QSize(18, 18))
        b.setFixedSize(26, 26)
        b.setToolTip(tip)
        b.setAccessibleName(tip)
        b.clicked.connect(lambda _=False: slot())
        return b

    # -------------------------------------------------------------- Zustand
    def properties_visible(self) -> bool:
        return self.stack.currentIndex() == PROPERTIES

    def is_open(self) -> bool:
        """Eigenschaften eines Eintrags sind geöffnet (✓/✗ steht noch aus)."""
        return self._session_page is not None

    def open_properties(self, title: str = "", symbol: QIcon | None = None,
                        restore: Callable[[], None] | None = None) -> None:
        """Eigenschaften der aktuellen Seite zeigen. ``restore`` stellt für ✗ den Stand beim Öffnen wieder her."""
        self._session_page = self.pages.currentIndex()
        self._restore = restore
        head = self._page_heading(self._session_page)
        self.title.setText(title or (_plain(head.label.text()) if head is not None else "Eigenschaften"))
        self.symbol.setPixmap((icon("properties") if symbol is None or symbol.isNull() else symbol).pixmap(20, 20))
        self.help_btn.setVisible(head is not None)
        self._show(PROPERTIES)
        if self.pages.focusWidget() is None or not self.pages.focusWidget().hasFocus():
            self._area.setFocus()                      # Eingabetaste und Esc wirken sofort

    def forget_changes(self) -> None:
        """Der gemerkte Stand passt nicht mehr (z. B. neue Geometrie importiert): ✗ schließt nur noch."""
        self._restore = None

    def show_tree(self) -> None:
        """Zurück zum Analysebaum; ein offener Eintrag gilt als übernommen."""
        was_open, self._session_page, self._restore = self._session_page is not None, None, None
        self._show(TREE)
        if was_open and not self._closing:
            self.closed.emit(False)

    def accept(self) -> None:
        focus = self.pages.focusWidget()
        if focus is not None:
            focus.clearFocus()                         # noch nicht abgeschlossene Eingabe übernehmen
        self._closing = True
        self.show_tree()
        self._closing = False
        self.tree.setFocus()
        self.closed.emit(True)

    def reject(self) -> None:
        focus = self.pages.focusWidget()
        if focus is not None:
            focus.clearFocus()
        restore = self._restore
        self._closing = True
        self.show_tree()
        self._closing = False
        if restore is not None:
            restore()
        self.tree.setFocus()
        self.closed.emit(False)

    # ------------------------------------------------------------ Ereignisse
    def _show(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        self.tabs.button(index).setChecked(True)

    def _on_tab(self, index: int) -> None:
        self._show(index)                              # Blättern zum Baum lässt den offenen Eintrag offen
        if index == PROPERTIES and not self.is_open():
            self.page_opened.emit()

    def _on_page_changed(self, index: int) -> None:
        if self.properties_visible() and self._session_page != index:
            self.page_opened.emit()
        elif self._session_page is not None and self._session_page != index:
            self._session_page, self._restore = None, None
            self.closed.emit(False)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 – Qt
        """Häkchen vor dem Klick merken: Ein- und Ausblenden soll keine Eigenschaften öffnen."""
        if event.type() == QEvent.MouseButtonPress and obj is self.tree.viewport():
            item = self.tree.itemAt(event.position().toPoint())
            self._press = (event.button(), item.checkState(0) if item is not None else None)
        return super().eventFilter(obj, event)

    def _on_item_clicked(self, item, _col: int = 0) -> None:
        press, self._press = self._press, None
        if press is not None and (press[0] != Qt.LeftButton or press[1] != item.checkState(0)):
            return
        self.item_opened.emit(item)

    def _page_heading(self, index: int):
        """Überschrift (mit ``label`` und ``help_button``) der Seite, siehe ``tree_help.help_heading``."""
        page = self.pages.widget(index)
        if isinstance(page, QScrollArea):
            page = page.widget()
        if page is None:
            return None
        return next((w for w in page.findChildren(QWidget) if w.property("pageHeading")), None)

    def _open_help(self) -> None:
        head = self._page_heading(self.pages.currentIndex())
        if head is not None:
            head.help_button.click()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._width, 600)


def _plain(text: str) -> str:
    return text.replace("<b>", "").replace("</b>", "")


def stylesheet() -> str:
    """Regeln für die Seitenleiste; ``theme.stylesheet`` hängt sie an."""
    return f"""
QWidget#pmTabs {{ background: {theme.BG_1}; border-bottom: 1px solid {theme.LINE}; }}
QToolButton#pmTab {{ border: 1px solid transparent; border-bottom: 0; border-radius: 0;
    border-top-left-radius: 3px; border-top-right-radius: 3px; padding: 4px 8px; color: {theme.TEXT_2}; }}
QToolButton#pmTab:hover:!checked {{ background: {theme.BG_2}; }}
QToolButton#pmTab:checked {{ background: {theme.BG_0}; border-color: {theme.LINE}; color: {theme.TEXT}; }}
QToolButton#pmTab:focus {{ border-color: {theme.FOCUS}; }}
QWidget#pmHead {{ background: {theme.SEL}; border-bottom: 1px solid {theme.LINE}; }}
QLabel#pmTitle {{ font-weight: 600; padding-top: 3px; }}
QToolButton#pmHeadBtn {{ font-weight: 600; background: transparent; }}
QToolButton#pmHeadBtn:hover {{ background: {theme.BG_0}; border-color: {theme.LINE}; }}
QToolButton#pmHeadBtn:focus {{ border-color: {theme.FOCUS}; }}
QToolButton#pmGroup {{ background: {theme.BG_2}; border: 1px solid {theme.LINE}; border-radius: 0;
    padding: 4px 6px; font-weight: 600; text-align: left; }}
QToolButton#pmGroup:hover {{ background: {theme.LINE}; }}
QToolButton#pmGroup:checked {{ background: {theme.BG_2}; border-color: {theme.LINE}; }}
QToolButton#pmGroup:focus {{ border-color: {theme.FOCUS}; }}
QGroupBox#pmPlainBox {{ border: 0; margin-top: 0; padding-top: 0; }}
"""
