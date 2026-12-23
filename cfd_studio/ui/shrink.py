"""Eigenschaftenseiten auch bei großer Systemschrift schmal halten (Windows, hohe Skalierung).

Qt macht eine Seite so breit wie ihr breitestes Feld, und Kontrollkästchen, Knöpfe und Auswahlfelder brechen
von selbst nicht um. ``fit_pages`` wird einmal nach dem Aufbau aufgerufen und ändert nur, was breiter als die
Spalte wäre: Texte umbrechen, Auswahlfelder schrumpfen lassen, nebeneinander stehende Felder untereinander."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import (
    QAbstractButton, QBoxLayout, QCheckBox, QGridLayout, QLabel, QLayout, QPushButton, QRadioButton, QScrollArea, QStackedWidget,
    QToolButton, QWidget,
)

from cfd_studio.ui.widgets import fit_combos

MAX_WIDTH = 300          # passt samt Gruppen- und Seitenrand in die schmale Spalte
PAGE_WIDTH = 366         # Bereich unter dem Baum bei 380 px breiter Spalte


def wrap_text(text: str, fits) -> str:
    """``text`` wortweise umbrechen; ``fits(zeile)`` sagt, ob eine Zeile noch passt."""
    lines: list[str] = []
    for word in text.split():
        if lines and fits(f"{lines[-1]} {word}"):
            lines[-1] = f"{lines[-1]} {word}"
        else:
            lines.append(word)
    return "\n".join(lines)


def wrap_button(button: QAbstractButton, max_width: int = MAX_WIDTH) -> None:
    """Text eines Knopfs oder Kontrollkästchens so umbrechen, dass er höchstens ``max_width`` breit ist."""
    button.ensurePolished()
    width = button.minimumSizeHint().width()
    if width <= max_width:
        return
    metrics = button.fontMetrics()
    extra = max(0, width - metrics.horizontalAdvance(button.text()))     # Kästchen, Symbol, Rand
    button.setText(wrap_text(button.text(), lambda line: metrics.horizontalAdvance(line) <= max_width - extra))


def _fit_grid(grid: QGridLayout, max_width: int) -> None:
    """Tabellenartige Anordnung: die erste Spalte bekommt, was die übrigen (umgebrochen) freilassen."""
    if grid.minimumSize().width() <= max_width:
        return
    cells = {(r, c): grid.itemAtPosition(r, c).widget() for r in range(grid.rowCount())
             for c in range(grid.columnCount()) if grid.itemAtPosition(r, c) is not None}
    for (_r, column), w in cells.items():
        if column and isinstance(w, QLabel):
            w.setWordWrap(True)
    rest = sum(max((w.minimumSizeHint().width() for (_r, c), w in cells.items() if c == column and w), default=0)
               for column in range(1, grid.columnCount()))
    for (_r, column), w in cells.items():
        if column == 0 and isinstance(w, QCheckBox):
            wrap_button(w, max(max_width - rest, max_width // 2))


class _FitWhenTooWide(QObject):
    """Erst wenn eine Seite wirklich breiter ist als die Spalte, wird sie (einmal) angepasst – bei normaler Schrift
    bleibt alles, wie es ist. Vor dem ersten Anzeigen sind die Breitenangaben von Qt zu groß, um das zu wissen."""

    def __init__(self, area: QScrollArea, max_width: int):
        super().__init__(area)
        self.area, self.page, self.max_width = area, area.widget(), max_width
        self.page.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 – Qt
        if obj is self.page and event.type() in (QEvent.Resize, QEvent.LayoutRequest) and self.page.isVisible():
            if self.page.minimumSizeHint().width() > max(self.area.viewport().width(), PAGE_WIDTH):
                self.page.removeEventFilter(self)
                fit_widgets(self.page, self.max_width)
                self._relayout()
        return False


    def _relayout(self) -> None:
        """Alle Layouts von innen nach außen neu rechnen, damit die Seite noch in diesem Durchlauf schmal wird."""
        for layout in reversed(self.page.findChildren(QLayout)):
            layout.invalidate()
            layout.activate()
        self.page.updateGeometry()
        width = max(self.area.viewport().width(), self.page.minimumSizeHint().width())
        self.page.resize(width, self.page.height())


def fit_pages(pages: QStackedWidget, max_width: int = MAX_WIDTH) -> None:
    """Jede Seite (in ihrem Bildlaufbereich) überwachen."""
    for i in range(pages.count()):
        area = pages.widget(i)
        if isinstance(area, QScrollArea):
            _FitWhenTooWide(area, max_width)


def fit_widgets(root: QWidget, max_width: int = MAX_WIDTH) -> None:
    fit_combos(root, max_width=max_width * 2 // 3)
    for button in root.findChildren(QAbstractButton):
        if isinstance(button, (QCheckBox, QRadioButton, QPushButton, QToolButton)) and " " in button.text():
            wrap_button(button, max_width)
    for label in root.findChildren(QLabel):
        label.ensurePolished()
        if not label.wordWrap() and label.minimumSizeHint().width() > max_width * 2 // 3:
            label.setWordWrap(True)
    for grid in root.findChildren(QGridLayout):
        _fit_grid(grid, max_width)
    # von innen nach außen: erst die innersten Zeilen untereinander stellen, dann ist die äußere oft schmal genug
    for row in reversed(root.findChildren(QBoxLayout)):
        if row.direction() == QBoxLayout.LeftToRight and row.count() > 1 and row.minimumSize().width() > max_width:
            row.setDirection(QBoxLayout.TopToBottom)


__all__ = ["MAX_WIDTH", "PAGE_WIDTH", "fit_pages", "fit_widgets", "wrap_button", "wrap_text"]
