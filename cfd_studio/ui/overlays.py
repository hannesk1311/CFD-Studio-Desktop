"""Bausteine der Oberfläche im Stil von SolidWorks Flow Simulation.

* ``ColorbarOverlay``: Farbskala oben links in der Grafik mit Größe und Liste der gezeigten
  Ergebnis-Objekte.
* ``OverlayHost`` / ``StageSwitcher``: Die Grafik bleibt immer sichtbar; Startseite und Kennwerte
  liegen als Overlay bzw. Streifen darum herum.
* ``GraphicsTabs`` / ``graphics_stage``: dasselbe für den Baugruppen-Modus (Reiter unter der Grafik).
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QTabWidget, QToolButton, QVBoxLayout, QWidget

from cfd_studio.ui import theme


def _sample_cmap(name: str, n: int = 64) -> list[QColor]:
    """Farben einer Matplotlib-Colormap; unbekannte Namen fallen auf viridis zurück."""
    import matplotlib

    from cfd_studio.postprocessing.colormaps import register

    register()
    try:
        cmap = matplotlib.colormaps[name]
    except KeyError:
        cmap = matplotlib.colormaps["viridis"]
    colors = []
    for i in range(n):
        r, g, b, _a = cmap(i / (n - 1))
        colors.append(QColor.fromRgbF(r, g, b))
    return colors


class ColorbarOverlay(QWidget):
    """Farbskala wie in SolidWorks: Balken mit Zahlen daneben, darunter Größe [Einheit] und Notizen.

    Mit der Maus verschiebbar; Rechtsklick öffnet die Einstellungen (Farbverlauf, Wertebereich, Anzahl der
    Marken, Zahlenformat, Titel). Eine Änderung meldet ``changed``, die Grafik wird dann neu gezeichnet."""

    BAR_W = 16
    BAR_H = 200
    PAD = 32                      # waagerecht: Platz für die erste und letzte Zahl
    WIDTH = 230
    TOP = 10                      # Rand, damit die oberste Zahl nicht abgeschnitten wird
    CLICK_TOLERANCE = 4           # Pixel: weiter bewegt = verschieben
    COLORMAPS = ("solidworks", "viridis", "plasma", "inferno", "turbo", "jet", "coolwarm", "RdYlBu", "gray")
    FORMATS = (("Automatisch (4 Stellen)", "{:.4g}"), ("0 Dezimalstellen", "{:.0f}"), ("1 Dezimalstelle", "{:.1f}"),
               ("2 Dezimalstellen", "{:.2f}"), ("3 Dezimalstellen", "{:.3f}"), ("Wissenschaftlich", "{:.3e}"))

    from PySide6.QtCore import Signal as _Signal
    changed = _Signal()
    title_clicked = _Signal(object)      # Klick auf den Titel (Bildschirmposition): andere Größe wählen

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setCursor(Qt.OpenHandCursor)
        self.setMouseTracking(True)
        self.choices = False                 # andere Größen wählbar (▾ am Titel)
        self.setToolTip("Ziehen: verschieben · Klick auf den Titel: andere Größe · "
                        "Rechtsklick: Farbskala einstellen")
        self.title = ""
        self.field: str | None = None        # Schlüssel der gezeigten Größe, wenn bekannt
        self.cmap = "viridis"
        self.colors: list | None = None      # fertige Farben (aus der Szene); sonst nach Name
        self.lo = 0.0
        self.hi = 1.0
        self.notes: list[str] = []
        self.user_pos = None                 # QPoint relativ zum Elternfenster, wenn verschoben
        self.horizontal = False              # Lage der Skala; bleibt beim Wechsel der Größe
        self.reset_overrides()
        self._drag = None
        self._resize()
        self.hide()

    # ---- Einstellungen des Nutzers (gelten, bis eine andere Größe gezeigt wird)
    def reset_overrides(self) -> None:
        self.cmap_override: str | None = None
        self.reverse = False
        self.range_override: tuple[float, float] | None = None
        self.ticks = 9
        self.fmt = "{:.4g}"
        self.title_override: str | None = None
        self.log = False

    SETTINGS = ("cmap_override", "reverse", "range_override", "ticks", "fmt", "title_override", "log")
    LOG_DECADES = 4.0                # ohne positives Minimum: so viele Zehnerpotenzen unter dem Maximum

    def settings(self) -> dict:
        return {n: getattr(self, n) for n in self.SETTINGS}

    def needed_width(self) -> int:
        """Breite, die Zahlen und Titel wirklich brauchen (daneben steht die nächste Skala)."""
        if self.horizontal:
            return self.width()
        title = self.fontMetrics().horizontalAdvance((self.title_override or self.title) + " ▾")
        return min(self.WIDTH, max(self.BAR_W + 80, title + 14))

    def has_overrides(self) -> bool:
        return bool(self.cmap_override or self.reverse or self.range_override or self.log)

    def _resize(self) -> None:
        if self.horizontal:
            self.setFixedSize(type(self).BAR_H + 2 * self.PAD, self.TOP + self.BAR_W + 58 + 16 * len(self.notes))
        else:
            self.setFixedSize(self.WIDTH, self.TOP + self.BAR_H + 54 + 16 * len(self.notes))

    def fit(self, height: int) -> None:
        """Balken an die Höhe der Grafik anpassen: in niedriger Grafik kürzer und mit weniger Zahlen."""
        if self.horizontal:
            return
        bar = height - (self.TOP + 54 + 16 * len(self.notes))
        bar = max(60, min(type(self).BAR_H, bar))
        if bar != self.BAR_H:
            self.BAR_H = bar
            self._resize()
            self.update()

    def shown_ticks(self) -> int:
        return max(2, min(self.ticks, self.BAR_H // 16 + 1) if self.BAR_H < type(self).BAR_H else self.ticks)

    def set_scale(self, title: str, cmap: str, lo: float, hi: float, notes: list[str] | None = None,
                  colors: list | None = None) -> None:
        self.title, self.cmap, self.lo, self.hi, self.colors = title, cmap, lo, hi, colors
        self.notes = list(notes or [])
        self._resize()
        self.update()

    def _shown_colors(self) -> list:
        if self.cmap_override or self.reverse or self.colors is None:
            cols = _sample_cmap(self.cmap_override or self.cmap)
        else:
            cols = list(self.colors)
        return cols[::-1] if self.reverse else cols

    def shown_range(self) -> tuple[float, float]:
        lo, hi = self.range_override if self.range_override else (self.lo, self.hi)
        if self.log and hi > 0 and lo <= 0:            # logarithmisch braucht eine positive Untergrenze
            lo = hi * 10.0 ** -self.LOG_DECADES
        return lo, hi

    def log_active(self) -> bool:
        lo, hi = self.shown_range()
        return self.log and hi > lo > 0

    def tick_values(self) -> list[float]:
        lo, hi = self.shown_range()
        n = self.shown_ticks()
        if self.log_active():
            return [lo * (hi / lo) ** (i / (n - 1)) for i in range(n)]
        return [lo + (hi - lo) * i / (n - 1) for i in range(n)]

    def _text(self, v: float) -> str:
        try:
            return self.fmt.format(v)
        except (ValueError, IndexError):
            return f"{v:.4g}"

    def paintEvent(self, _event) -> None:  # noqa: N802 – Qt
        p = QPainter(self)
        self.paint(p, " ▾" if self.choices else "")
        p.end()

    def paint(self, p: QPainter, mark: str = "") -> None:
        """Skala zeichnen, im Fenster oder in ein gespeichertes Bild. ``mark``: Zeichen hinter dem Titel."""
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        small = QFont(self.font())
        small.setPointSizeF(max(8.5, self.font().pointSizeF() - 0.5))
        p.setFont(small)
        p.translate(0, self.TOP)
        if self.horizontal:
            self._paint_horizontal(p, mark)
            return

        grad = QLinearGradient(0, self.BAR_H, 0, 0)            # unten = Minimum
        colors = self._shown_colors()
        for i, c in enumerate(colors):
            grad.setColorAt(i / (len(colors) - 1), c)
        p.setPen(QColor(theme.LINE))
        p.setBrush(grad)
        p.drawRect(QRectF(0.5, 0.5, self.BAR_W, self.BAR_H - 1))

        values = self.tick_values()
        p.setPen(QColor(theme.TEXT))
        for i, v in enumerate(values):
            y = self.BAR_H - 1 - i * (self.BAR_H - 1) / (len(values) - 1)
            p.drawText(QRectF(self.BAR_W + 8, y - 8, 90, 16), Qt.AlignLeft | Qt.AlignVCenter, self._text(v))

        p.setPen(QColor(theme.TEXT))
        p.drawText(QRectF(0, self.BAR_H + 12, self.width(), 32), Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                   (self.title_override or self.title) + mark)
        p.setPen(QColor(theme.TEXT_2))
        y = self.BAR_H + 46
        for line in self.notes:
            p.drawText(QRectF(0, y, self.width(), 16), Qt.AlignLeft | Qt.AlignVCenter, line)
            y += 16

    def _paint_horizontal(self, p: QPainter, mark: str) -> None:
        length = type(self).BAR_H
        grad = QLinearGradient(self.PAD, 0, self.PAD + length, 0)          # links = Minimum
        colors = self._shown_colors()
        for i, c in enumerate(colors):
            grad.setColorAt(i / (len(colors) - 1), c)
        p.setPen(QColor(theme.LINE))
        p.setBrush(grad)
        p.drawRect(QRectF(self.PAD + 0.5, 0.5, length - 1, self.BAR_W))
        values = self.tick_values()
        n = max(2, min(len(values), length // 55 + 1))             # sonst überlappen die Zahlen
        if n != len(values):
            lo, hi = self.shown_range()
            values = [lo * (hi / lo) ** (i / (n - 1)) if self.log_active() else lo + (hi - lo) * i / (n - 1)
                      for i in range(n)]
        p.setPen(QColor(theme.TEXT))
        for i, v in enumerate(values):
            x = self.PAD + i * (length - 1) / (len(values) - 1)
            p.drawText(QRectF(x - 32, self.BAR_W + 4, 64, 16), Qt.AlignHCenter | Qt.AlignVCenter, self._text(v))
        p.drawText(QRectF(self.PAD, self.BAR_W + 22, length, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   (self.title_override or self.title) + mark)
        p.setPen(QColor(theme.TEXT_2))
        y = self.BAR_W + 42
        for line in self.notes:
            p.drawText(QRectF(self.PAD, y, length, 16), Qt.AlignLeft | Qt.AlignVCenter, line)
            y += 16

    def title_rect(self) -> QRectF:
        if self.horizontal:
            return QRectF(0, self.TOP + self.BAR_W + 20, self.width(), 24)
        return QRectF(0, self.TOP + self.BAR_H + 8, self.width(), 34)

    # ---- Verschieben
    def mousePressEvent(self, event) -> None:  # noqa: N802 – Qt
        if event.button() == Qt.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.pos()
            self._start = event.globalPosition().toPoint()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
        else:
            event.ignore()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 – Qt
        if self._drag is None:
            on_title = self.choices and self.title_rect().contains(event.position())
            self.setCursor(Qt.PointingHandCursor if on_title else Qt.OpenHandCursor)
            return
        if (event.globalPosition().toPoint() - self._start).manhattanLength() < self.CLICK_TOLERANCE:
            return                           # noch ein Klick, kein Ziehen
        pos = event.globalPosition().toPoint() - self._drag
        par = self.parentWidget()
        if par is not None:
            pos.setX(max(0, min(pos.x(), par.width() - 40)))
            pos.setY(max(0, min(pos.y(), par.height() - 40)))
        self.move(pos)
        self.user_pos = pos

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 – Qt
        clicked = self._drag is not None and event.button() == Qt.LeftButton and (
            event.globalPosition().toPoint() - self._start).manhattanLength() < self.CLICK_TOLERANCE
        self._drag = None
        self.setCursor(Qt.OpenHandCursor)
        if clicked and self.choices and self.title_rect().contains(event.position()):
            self.title_clicked.emit(event.globalPosition().toPoint())

    def reset_position(self) -> None:
        self.user_pos = None

    # ---- Rechtsklick
    def contextMenuEvent(self, event) -> None:  # noqa: N802 – Qt
        from PySide6.QtGui import QAction, QActionGroup
        from PySide6.QtWidgets import QInputDialog, QMenu

        menu = QMenu(self)
        cm = menu.addMenu("Farbverlauf")
        grp = QActionGroup(cm)
        cur = self.cmap_override or self.cmap
        for name in self.COLORMAPS:
            a = QAction(name, cm)
            a.setCheckable(True)
            a.setChecked(name == cur and not self.reverse)
            a.triggered.connect(lambda _c=False, n=name: self._set(cmap_override=n))
            grp.addAction(a)
            cm.addAction(a)
        rev = menu.addAction("Farbverlauf umkehren")
        rev.setCheckable(True)
        rev.setChecked(self.reverse)
        rev.triggered.connect(lambda on: self._set(reverse=on))
        log = menu.addAction("Logarithmisch")
        log.setCheckable(True)
        log.setChecked(self.log)
        log.setEnabled(self.log or self.shown_range()[1] > 0)
        log.triggered.connect(lambda on: self._set(log=on))
        flat = menu.addAction("Waagerecht")
        flat.setCheckable(True)
        flat.setChecked(self.horizontal)
        flat.triggered.connect(lambda on: self._set(horizontal=on))
        menu.addSeparator()
        rng = menu.addAction("Wertebereich festlegen …")
        rng.triggered.connect(self._ask_range)
        auto = menu.addAction("Wertebereich automatisch")
        auto.setEnabled(self.range_override is not None)
        auto.triggered.connect(lambda: self._set(range_override=None))
        tk = menu.addAction("Anzahl der Marken …")
        tk.triggered.connect(lambda: self._ask_int())
        fm = menu.addMenu("Zahlenformat")
        for label, f in self.FORMATS:
            a = QAction(label, fm)
            a.setCheckable(True)
            a.setChecked(f == self.fmt)
            a.triggered.connect(lambda _c=False, f=f: self._set(fmt=f))
            fm.addAction(a)
        tt = menu.addAction("Titel ändern …")

        def ask_title():
            text, ok = QInputDialog.getText(self, "Farbskala", "Titel:", text=self.title_override or self.title)
            if ok:
                self._set(title_override=text or None)
        tt.triggered.connect(ask_title)
        menu.addSeparator()
        rp = menu.addAction("Position zurücksetzen")
        rp.setEnabled(self.user_pos is not None)
        rp.triggered.connect(lambda: (self.reset_position(), self.changed.emit()))
        rs = menu.addAction("Alle Einstellungen zurücksetzen")
        rs.triggered.connect(lambda: (self.reset_overrides(), self.reset_position(), self.changed.emit()))
        hide = menu.addAction("Farbskala ausblenden")
        hide.triggered.connect(self.hide)
        menu.exec(event.globalPos())

    def set_range(self, lo: float | None, hi: float | None = None) -> None:
        """Wertebereich fest vorgeben (Anzeigeeinheiten); ``None`` = automatisch aus dem Ergebnis."""
        if lo is None or hi is None or not hi > lo:
            self._set(range_override=None)
        else:
            self._set(range_override=(float(lo), float(hi)))

    def _set(self, **kw) -> None:
        for k, v in kw.items():
            setattr(self, k, v)
        if "cmap_override" in kw:
            self.reverse = False
        if "horizontal" in kw:
            self.BAR_H = type(self).BAR_H
            self._resize()
        self.update()
        self.changed.emit()

    def _ask_range(self) -> None:
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout

        d = QDialog(self)
        d.setWindowTitle("Wertebereich der Farbskala")
        lo, hi = self.shown_range()
        from cfd_studio.ui.widgets import CompactDoubleSpinBox

        a, b = CompactDoubleSpinBox(), CompactDoubleSpinBox()
        for w, v in ((a, lo), (b, hi)):
            w.setDecimals(6)
            w.setRange(-1e12, 1e12)
            w.setValue(v)
        form = QFormLayout(d)
        form.addRow("Minimum", a)
        form.addRow("Maximum", b)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        form.addRow(bb)
        if d.exec() and b.value() > a.value():
            self._set(range_override=(a.value(), b.value()))

    def _ask_int(self) -> None:
        from PySide6.QtWidgets import QInputDialog

        n, ok = QInputDialog.getInt(self, "Farbskala", "Anzahl der Marken:", self.ticks, 2, 25)
        if ok:
            self._set(ticks=n)


class OverlayHost(QWidget):
    """Hält die Grafik; die Startseite liegt bei Bedarf als Overlay darüber."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.start_page: QWidget | None = None
        self._reserved_left = 0

    def set_reserved_left(self, width: int) -> None:
        """Reserviert links Platz für ein schwebendes Bedienfeld."""
        self._reserved_left = max(0, int(width))
        layout = self.layout()
        if layout is not None:
            layout.setContentsMargins(self._reserved_left, 0, 0, 0)
        self.relayout()

    def relayout(self) -> None:
        if self.start_page is not None:
            self.start_page.setGeometry(
                self._reserved_left, 0,
                max(0, self.width() - self._reserved_left), self.height(),
            )
            if self.start_page.isVisible():
                self.start_page.raise_()

    def resizeEvent(self, event) -> None:  # noqa: N802 – Qt
        super().resizeEvent(event)
        self.relayout()


class StageSwitcher:
    """Ersetzt die frühere Reiterleiste: die Grafik bleibt immer sichtbar.

    * Startseite: Overlay über der leeren Grafik (nur ohne geladenes Projekt)
    * Kennwerte und Diagramme: Streifen unter der Grafik
    * Grafik: blendet beides aus
    """

    def __init__(self, host: OverlayHost, start_page: QWidget, results_side: QWidget,
                 view3d: QWidget, results: QWidget):
        self.host, self.start_page, self.results_side = host, start_page, results_side
        self.view3d, self.results = view3d, results
        self._current: QWidget = view3d
        self.on_change: Callable[[QWidget], None] | None = None

    def setCurrentWidget(self, widget: QWidget) -> None:  # noqa: N802 – Qt-Namensschema
        self._current = widget
        self.start_page.setVisible(widget is self.start_page)
        self.results_side.setVisible(widget is self.results)
        self.host.relayout()
        if self.on_change is not None:
            self.on_change(widget)

    def currentWidget(self) -> QWidget:  # noqa: N802
        return self._current


class GraphicsTabs(QTabWidget):
    """Reiterleiste unter der Grafik: die Grafik selbst liegt außerhalb und bleibt immer sichtbar.

    Der Reiter „Grafik“ bleibt als Platzhalter erhalten, damit Reiterindizes im bestehenden Code
    gültig bleiben. Ist er gewählt, schrumpft die Leiste auf die Reiterzeile; jeder andere Reiter
    klappt seine Seite unter der Grafik auf.
    """

    EXPANDED = 300
    TALL = 470                    # Reiter mit Diagramm und Tabelle (Studien) brauchen mehr Platz
    SMALLEST = 170                # so weit geben offene Seiten nach, wenn der Bildschirm klein ist

    def __init__(self, view3d: QWidget, parent=None):
        super().__init__(parent)
        self._view3d = view3d
        self.tall: set = set()
        self._placeholder = QWidget()
        self._groups: list[tuple[str, list[str]]] = []
        self._group_buttons: list = []
        self._group = 0
        self._last_in_group: dict[int, int] = {}
        self._applying = False
        self.currentChanged.connect(lambda _i: self._sync_height())
        self.currentChanged.connect(self._follow_current)
        # Leiste ausblenden: Knopf rechts in der Reiterzeile; ausgeblendet bleibt nur ein schmaler Griff unter
        # der Grafik (``show_handle``, von ``graphics_stage`` eingefügt), mit dem man sie wieder einblendet.
        from PySide6.QtWidgets import QToolButton

        self._bar_on = True
        self.on_bar_toggled = None                # Rückruf (bool), z. B. für den Menüpunkt im Hauptfenster
        hide_btn = QToolButton()
        hide_btn.setObjectName("hideTabsBtn")
        hide_btn.setArrowType(Qt.DownArrow)
        hide_btn.setAutoRaise(True)
        hide_btn.setToolTip("Ergebnisleiste ausblenden – mehr Platz für die Grafik (Ansicht > Ergebnisleiste)")
        hide_btn.clicked.connect(lambda: self.set_bar_visible(False))
        self.hide_btn = hide_btn
        self.setCornerWidget(hide_btn, Qt.TopRightCorner)
        handle = QToolButton()
        handle.setObjectName("showTabsHandle")
        handle.setArrowType(Qt.UpArrow)
        handle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        handle.setText("Ergebnisleiste einblenden")
        handle.setAutoRaise(True)
        handle.setToolTip("Reiter unter der Grafik (Ergebnisse, Diagramme, Studien) wieder anzeigen")
        handle.clicked.connect(lambda: self.set_bar_visible(True))
        handle.setVisible(False)
        self.show_handle = handle

    # ---------------------------------------------------------------- Ein- und Ausblenden
    def bar_visible(self) -> bool:
        return self._bar_on

    def set_bar_visible(self, on: bool) -> None:
        """Reiterleiste samt Seite ein- oder ausblenden. Ausgeblendet bekommt die Grafik den Platz."""
        on = bool(on)
        if on == self._bar_on:
            return
        self._bar_on = on
        self.setVisible(on)
        self.show_handle.setVisible(not on)
        if self.on_bar_toggled is not None:
            self.on_bar_toggled(on)

    # ---------------------------------------------------------------- Gruppen nach Aufgaben
    def set_groups(self, groups: list[tuple[str, list[str]]]) -> None:
        """Reiter nach Aufgaben gruppieren: links neben den Reitern wählt man die Gruppe, die Reiterzeile zeigt
        nur deren Reiter. Reiterindizes und -namen bleiben unverändert; Reiter ohne Gruppe bleiben sichtbar."""
        from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QToolButton

        self._groups = [(name, list(labels)) for name, labels in groups]
        bar = QWidget()
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(4, 0, 8, 0)
        lay.setSpacing(2)
        exclusive = QButtonGroup(bar)
        exclusive.setExclusive(True)
        self._group_buttons = []
        for k, (name, _labels) in enumerate(self._groups):
            b = QToolButton()
            b.setObjectName("groupBtn")
            b.setText(name)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.TabFocus)
            b.setToolTip("Reiter dieser Aufgabe anzeigen")
            b.clicked.connect(lambda _checked=False, i=k: self.select_group(i))
            exclusive.addButton(b)
            lay.addWidget(b)
            self._group_buttons.append(b)
        self._group_bar = bar                    # Referenz halten
        self._group_exclusive = exclusive
        self.setCornerWidget(bar, Qt.TopLeftCorner)
        self._apply_group(self._group_of(self.currentIndex()), self.currentIndex())

    def groups(self) -> list[tuple[str, list[str]]]:
        return list(self._groups)

    def current_group(self) -> int:
        return self._group

    def _group_of(self, index: int) -> int:
        text = self.tabText(index) if index >= 0 else ""
        for k, (_name, labels) in enumerate(self._groups):
            if text in labels:
                return k
        return self._group

    def _apply_group(self, group: int, target: int | None = None) -> None:
        """Reiter der Gruppe einblenden, übrige ausblenden. ``target`` ist der Reiter, der danach gewählt
        sein soll: er wird gewählt, bevor andere ausgeblendet werden, sonst springt Qt beim Ausblenden
        des aktuellen Reiters von selbst auf einen Nachbarn (und löst dessen Aktion aus)."""
        if not self._groups:
            return
        self._group = group
        labels = set(self._groups[group][1])
        listed = {t for _n, ls in self._groups for t in ls}
        keep = [self.tabText(i) in labels or self.tabText(i) not in listed for i in range(self.count())]
        self._applying = True
        try:
            for i, show in enumerate(keep):
                if show:
                    self.setTabVisible(i, True)
            if target is not None:
                self._last_in_group[group] = target
                if target != self.currentIndex():
                    super().setCurrentIndex(target)
            for i, show in enumerate(keep):
                if not show:
                    self.setTabVisible(i, False)
        finally:
            self._applying = False
        for k, b in enumerate(self._group_buttons):
            b.setChecked(k == group)

    def select_group(self, group: int) -> None:
        """Gruppe wählen und dort den zuletzt benutzten Reiter (sonst den ersten) öffnen."""
        if not self._groups or not 0 <= group < len(self._groups):
            return
        labels = self._groups[group][1]
        index = self._last_in_group.get(group)
        if index is None or self.tabText(index) not in labels:
            index = next((i for i in range(self.count()) if self.tabText(i) in labels), self.currentIndex())
        self._apply_group(group, index)

    def _follow_current(self, index: int) -> None:
        """Wird ein Reiter von außen gewählt (z. B. nach einer Berechnung), wechselt die Gruppe mit."""
        if not self._groups or index < 0 or self._applying:
            return
        group = self._group_of(index)
        self._last_in_group[group] = index
        if group != self._group:
            self._apply_group(group, index)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        """Breite Reiterseiten (Tabellen) dürfen die Leiste nicht auf ihre Mindestbreite zwingen und damit
        den Analysebaum daneben zusammendrücken; sie bekommen bei Bedarf einen Rollbalken."""
        h = super().minimumSizeHint()
        return QSize(min(h.width(), 320), h.height())

    def addTab(self, widget, label):  # noqa: N802 – Qt
        return super().addTab(self._placeholder if widget is self._view3d else widget, label)

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        """Ein Reiter außerhalb der sichtbaren Gruppe wird gewählt: erst dessen Gruppe einblenden. Qt würde
        sonst beim Ausblenden des alten Reiters über Nachbarreiter springen und deren Aktionen auslösen."""
        if not self._bar_on and 0 <= index < self.count() and self.widget(index) is not self._placeholder:
            self.set_bar_visible(True)           # eine Seite wird gezeigt: ohne Leiste wäre sie unsichtbar
        if self._groups and 0 <= index < self.count() and not self.isTabVisible(index) and not self._applying:
            self._apply_group(self._group_of(index), index)
            return
        super().setCurrentIndex(index)

    def setCurrentWidget(self, widget) -> None:  # noqa: N802
        self.setCurrentIndex(self.indexOf(widget))

    def currentWidget(self):  # noqa: N802
        w = super().currentWidget()
        return self._view3d if w is self._placeholder else w

    def indexOf(self, widget) -> int:  # noqa: N802
        return super().indexOf(self._placeholder if widget is self._view3d else widget)

    def _sync_height(self) -> None:
        collapsed = super().currentWidget() is self._placeholder
        height = self.TALL if super().currentWidget() in self.tall else self.EXPANDED
        if collapsed:
            height = self.tabBar().sizeHint().height() + 4
        self.setMaximumHeight(height)
        self.setMinimumHeight(height if collapsed else self.SMALLEST)
        self.updateGeometry()

    def sizeHint(self) -> QSize:  # noqa: N802
        """Wunschhöhe ist die volle Höhe; auf kleinen Bildschirmen teilt sie sich den Platz mit der Grafik."""
        h = super().sizeHint()
        return QSize(h.width(), self.maximumHeight()) if self.maximumHeight() < 16777215 else h

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_height()


def graphics_stage(view3d: QWidget, tabs: QWidget, side: QWidget | None = None) -> QWidget:
    """Grafik oben (nimmt den Platz ein, nie kleiner als 260 px), Reiterleiste darunter.
    ``side`` (Analysebaum oder Eigenschaften) steht links davon; die Trennlinie ist verschiebbar."""
    view3d.setMinimumHeight(260)                 # mit Fenster, Befehlsleiste und offener Tabelle passt das auf 768 px
    host = QWidget()
    host.setMinimumHeight(260)
    hl = QVBoxLayout(host)
    hl.setContentsMargins(0, 0, 0, 0)
    hl.addWidget(view3d)
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)
    lay.addWidget(host, 1)
    lay.addWidget(tabs)
    handle = getattr(tabs, "show_handle", None)
    if handle is not None:                       # schmaler Griff zum Wiedereinblenden der Reiterleiste
        lay.addWidget(handle, 0, Qt.AlignLeft)
    if side is None:
        return box
    from PySide6.QtWidgets import QSplitter

    pref = side.sizeHint().width() if side.sizeHint().width() > 0 else 380

    class _StageSplit(QSplitter):
        """Linke Spalte bekommt ihre Wunschbreite (setSizes vor dem Anzeigen skaliert nur). Die Breite wird bei
        jeder Größenänderung nachgeführt, bis der Benutzer die Trennlinie selbst verschiebt."""

        def __init__(self, *a) -> None:
            super().__init__(*a)
            self._user = False
            self.splitterMoved.connect(lambda *_: setattr(self, "_user", True))

        def resizeEvent(self, ev) -> None:  # noqa: N802
            super().resizeEvent(ev)
            if not self._user and self.width() > 0:
                QTimer.singleShot(0, self._fit)      # direkt im Resize-Ereignis überschreibt Qt die Größen wieder

        def _fit(self) -> None:
            if self._user or self.width() <= 0:
                return
            side_w = min(pref, max(side.minimumWidth(), int(self.width() * 0.6)))
            if abs(side.width() - side_w) > 1:
                self.setSizes([side_w, max(1, self.width() - side_w)])

    split = _StageSplit(Qt.Horizontal)       # linke Spalte, Ansicht rechts
    split.setChildrenCollapsible(False)
    split.addWidget(side)
    split.addWidget(box)
    split.setStretchFactor(0, 0)
    split.setStretchFactor(1, 1)
    split.setSizes([pref, 1200])
    return split
