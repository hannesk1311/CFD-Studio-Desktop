"""Hilfefenster wie in SolidWorks: Inhaltsverzeichnis, Suche, kurze Anleitung je Funktion.

Die Anleitungen liegen als Markdown in ``docs/hilfe/<thema>.md`` (erste Zeile ``# Titel``),
die ausführlichen Leitfäden in ``docs/*.md``. Verweise zwischen Themen sind normale
Markdown-Links auf die Datei, z. B. ``[Netz](netz_baugruppe.md)``.

F1 im Hauptfenster öffnet das Thema zur gerade gewählten Seite im Analysebaum
(:data:`CONTEXT`).
"""

from __future__ import annotations

import re
from pathlib import Path

from shiboken6 import isValid
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut, QTextDocument
from PySide6.QtWidgets import (
    QHBoxLayout, QLineEdit, QMainWindow, QSplitter, QTextBrowser, QToolButton, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

DOCS = Path(__file__).resolve().parents[1] / "docs"
TOPICS = DOCS / "hilfe"

# Inhaltsverzeichnis: (Kapitel, [Thema …]); Thema = Dateiname ohne .md in docs/hilfe,
# „../name“ = Leitfaden in docs/
CONTENTS: list[tuple[str, list[str]]] = [
    ("Einstieg", ["ueberblick", "projekt", "beispiele", "maus_3d"]),
    ("Strömung eines Fluids", ["step_import", "flaechen", "randbedingungen", "netz", "rechensteuerung",
                               "berechnung", "ergebnisse", "darstellungen", "netzstudie", "kennlinie", "stapel"]),
    ("Wärmetauscher und Baugruppen", ["baugruppe_import", "geometrie_pruefen", "rechengebiet", "vorlagen",
                                      "flaechen_baugruppe", "fluide_baugruppe", "oeffnungen",
                                      "festkoerper", "poroese_medien", "innenluefter",
                                      "wandbedingungen", "netz_baugruppe", "rechensteuerung_baugruppe",
                                      "berechnungsoptionen",
                                      "zielgroessen", "berechnung_baugruppe", "ergebnisse_baugruppe",
                                      "darstellung_baugruppe", "ergebnisparameter", "referenzwerte", "netzstudie_baugruppe",
                                      "parameterstudie", "simulationen", "stoerfall", "varianten", "druckverlust_gas",
                                      "kondensation", "festigkeit", "chat_bruecke"]),
    ("Bericht und Export", ["bericht"]),
    ("Extras", ["einstellungen", "datenbank", "systempruefung", "aktualisieren"]),
    ("Wissen", ["glossar", "fehler", "ki_assistent", "ki_hilfe"]),
    ("Leitfäden (ausführlich)", ["../erste_schritte", "../anleitung_waermeuebertragung",
                                 "../leitfaden_ergebnisqualitaet", "../installation_windows"]),
]

# Seite im Analysebaum → Hilfethema (F1). Schlüssel mit „cht:“ gelten für Baugruppen.
CONTEXT: dict[str, str] = {
    "geometry": "step_import", "regions": "flaechen", "physics": "randbedingungen", "mesh": "netz",
    "solver": "rechensteuerung", "results": "ergebnisse", "values": "ergebnisse",
    "cht:geometry": "baugruppe_import", "cht:lids": "geometrie_pruefen", "cht:leak": "geometrie_pruefen",
    "domain": "rechengebiet", "cht:domain": "rechengebiet", "cht:equation": "zielgroessen",
    "cht:fluids": "fluide_baugruppe", "cht:boundary": "oeffnungen", "cht:solids": "festkoerper",
    "cht:porous": "poroese_medien", "cht:fan": "innenluefter", "cht:fixedT": "festkoerper",
    "cht:mesh": "netz_baugruppe", "cht:local": "netz_baugruppe", "local": "netz", "cht:results": "ergebnisse_baugruppe", "cht:walls": "wandbedingungen",
    "cht:goals": "zielgroessen", "cht:solver": "rechensteuerung_baugruppe",
}


def topic_path(name: str) -> Path:
    return (DOCS / f"{name[3:]}.md") if name.startswith("../") else TOPICS / f"{name}.md"


def topic_text(name: str) -> str:
    try:
        return topic_path(name).read_text(encoding="utf-8")
    except OSError:
        return f"# {name}\n\nDiese Anleitung fehlt."


def topic_title(name: str) -> str:
    for line in topic_text(name).splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return name


def all_topics() -> list[str]:
    return [t for _, ts in CONTENTS for t in ts]


def search(query: str) -> list[tuple[str, int]]:
    """Themen, die alle Suchwörter enthalten, nach Trefferzahl (Titeltreffer zählen zehnfach)."""
    words = [w.lower() for w in re.findall(r"\w+", query) if len(w) > 1]
    if not words:
        return []
    out = []
    for t in all_topics():
        text = topic_text(t).lower()
        title = topic_title(t).lower()
        if all(w in text for w in words):
            out.append((t, sum(text.count(w) + 10 * title.count(w) for w in words)))
    return sorted(out, key=lambda x: -x[1])


class HelpWindow(QMainWindow):
    """Eigenes Hilfefenster (bleibt neben dem Programm offen)."""

    ROLE = Qt.UserRole + 7

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("CFD Studio – Hilfe")
        self.resize(1100, 760)
        self.history: list[str] = []
        self.pos = -1
        central = QWidget()
        lay = QVBoxLayout(central)
        bar = QHBoxLayout()
        self.back = QToolButton(text="◀ Zurück")
        self.forward = QToolButton(text="Vor ▶")
        self.home = QToolButton(text="Startseite")
        self.back.clicked.connect(lambda: self._step(-1))
        self.forward.clicked.connect(lambda: self._step(1))
        self.home.clicked.connect(lambda: self.show_topic("ueberblick"))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Suchen, z. B. „Halbmodell“, „y+“, „Kondensation“ …")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._fill_tree)
        for w in (self.back, self.forward, self.home):
            bar.addWidget(w)
        bar.addWidget(self.search_edit, 1)
        lay.addLayout(bar)
        split = QSplitter()
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemClicked.connect(self._on_item)
        self.tree.itemActivated.connect(self._on_item)
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(self._on_link)
        self.view.setStyleSheet("QTextBrowser { font-size: 11pt; padding: 8px; }")
        split.addWidget(self.tree)
        split.addWidget(self.view)
        split.setStretchFactor(1, 3)
        split.setSizes([300, 800])
        lay.addWidget(split, 1)
        self.setCentralWidget(central)
        QShortcut(QKeySequence("Ctrl+F"), self, self.search_edit.setFocus)
        QShortcut(QKeySequence("Alt+Left"), self, lambda: self._step(-1))
        QShortcut(QKeySequence("Alt+Right"), self, lambda: self._step(1))
        self._fill_tree("")
        self.current = ""
        self.show_topic("ueberblick")

    # ---------------------------------------------------------------- Inhalt
    def _fill_tree(self, query: str) -> None:
        self.tree.clear()
        query = query.strip()
        if query:
            hits = search(query)
            head = QTreeWidgetItem([f"Suchergebnisse ({len(hits)})"])
            self.tree.addTopLevelItem(head)
            for t, _n in hits:
                it = QTreeWidgetItem([topic_title(t)])
                it.setData(0, self.ROLE, t)
                head.addChild(it)
            if not hits:
                head.addChild(QTreeWidgetItem(["nichts gefunden – andere Wörter probieren"]))
            head.setExpanded(True)
            return
        for chapter, topics in CONTENTS:
            head = QTreeWidgetItem([chapter])
            f = head.font(0)
            f.setBold(True)
            head.setFont(0, f)
            self.tree.addTopLevelItem(head)
            for t in topics:
                it = QTreeWidgetItem([topic_title(t)])
                it.setData(0, self.ROLE, t)
                head.addChild(it)
            head.setExpanded(chapter != "Leitfäden (ausführlich)")

    def _on_item(self, item, _col=0) -> None:
        t = item.data(0, self.ROLE)
        if t:
            self.show_topic(t)

    def _select_in_tree(self, name: str) -> None:
        it = self._find_item(name)
        if it is not None:
            self.tree.blockSignals(True)
            self.tree.setCurrentItem(it)
            self.tree.blockSignals(False)

    def _find_item(self, name: str):
        for i in range(self.tree.topLevelItemCount()):
            head = self.tree.topLevelItem(i)
            for j in range(head.childCount()):
                if head.child(j).data(0, self.ROLE) == name:
                    return head.child(j)
        return None

    # ---------------------------------------------------------------- Anzeige
    def show_topic(self, name: str, record: bool = True) -> bool:
        if not topic_path(name).exists():
            return False
        base = topic_path(name).parent
        self.view.document().setBaseUrl(QUrl.fromLocalFile(str(base) + "/"))
        self.view.setMarkdown(topic_text(name))
        self.current = name
        if record:
            self.history = self.history[: self.pos + 1] + [name]
            self.pos = len(self.history) - 1
        self.back.setEnabled(self.pos > 0)
        self.forward.setEnabled(self.pos < len(self.history) - 1)
        self._select_in_tree(name)
        words = [w for w in re.findall(r"\w+", self.search_edit.text()) if len(w) > 1]
        if words:                                    # ersten Suchtreffer anspringen
            self.view.moveCursor(self.view.textCursor().MoveOperation.Start)
            self.view.find(words[0], QTextDocument.FindFlag(0))
        return True

    def _step(self, d: int) -> None:
        p = self.pos + d
        if 0 <= p < len(self.history):
            self.pos = p
            self.show_topic(self.history[p], record=False)

    def _on_link(self, url: QUrl) -> None:
        if url.scheme() in ("http", "https", "mailto"):
            QDesktopServices.openUrl(url)
            return
        path = Path(url.toLocalFile() or url.path())
        name = path.stem
        if path.parent.resolve() == DOCS.resolve() or (not (TOPICS / f"{name}.md").exists()
                                                         and (DOCS / f"{name}.md").exists()):
            name = f"../{name}"
        if not self.show_topic(name):
            QDesktopServices.openUrl(url)


_window: HelpWindow | None = None


def show_help(topic: str | None = None, parent=None) -> HelpWindow:
    """Hilfefenster öffnen (nur eines) und ggf. ein Thema zeigen."""
    global _window
    if _window is not None and not isValid(_window):
        _window = None                        # mit dem Dialog, aus dem sie geöffnet war, zerstört
    if _window is None:
        _window = HelpWindow(parent)
        _window.setAttribute(Qt.WA_DeleteOnClose, False)
    elif parent is not None and _window.parent() is not parent:
        # aus einem modalen Dialog geöffnet muss die Hilfe zu ihm gehören, sonst lässt sie sich nicht bedienen
        _window.setParent(parent, _window.windowFlags())
    if topic:
        _window.show_topic(topic)
    _window.show()
    _window.raise_()
    _window.activateWindow()
    return _window


def context_topic(page: str | None, assembly: bool) -> str:
    if not page:
        return "ueberblick"
    return CONTEXT.get(f"cht:{page}" if assembly else page) or CONTEXT.get(page) or "ueberblick"


__all__ = ["HelpWindow", "show_help", "context_topic", "search", "all_topics", "topic_title", "CONTENTS",
           "CONTEXT"]
