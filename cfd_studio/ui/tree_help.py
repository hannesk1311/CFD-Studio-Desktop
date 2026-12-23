"""„?“-Knopf in der Überschrift jeder Funktionsseite: öffnet die passende Stelle der Hilfe."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QWidget

BTN = 20          # Durchmesser des Knopfes

# Überschriften und Eintragsarten → Hilfethema (Reihenfolge: erste passende Regel gilt)
_BY_PREFIX = [
    ("Simulationen", "simulationen"), ("Eingabedaten", "ueberblick"), ("Dateneingabe", "ueberblick"), ("Rechengebiet", "rechengebiet"),
    ("Berechnungsraum", "rechengebiet"), ("Fluidteilräume", "flaechen_baugruppe"),
    ("Vernetzung", "netz_baugruppe"), ("Globales Netz", "netz_baugruppe"), ("ISO-Fl", "darstellung_baugruppe"),
    ("Oberflächenparameter", "ergebnisparameter"), ("XY-Darstellung", "ergebnisparameter"),
    ("Zieldarstellungen", "zielgroessen"),
    ("Gleichungsziel", "zielgroessen"), ("Poröse Medien", "poroese_medien"),
    ("Innenlüfter", "innenluefter"), ("Feste Temperaturen", "festkoerper"),
    ("Geometrie", "baugruppe_import"), ("Baugruppe:", "baugruppe_import"),
    ("Deckel", "geometrie_pruefen"), ("Geometrie prüfen", "geometrie_pruefen"),
    ("Fluid-Teilgebiete", "flaechen_baugruppe"), ("Randbedingungen", "fluide_baugruppe"),
    ("Fluidbereiche", "flaechen_baugruppe"), ("Fluid und Randbedingungen", "fluide_baugruppe"),
    ("Einlass", "fluide_baugruppe"), ("Auslass", "fluide_baugruppe"),
    ("Wand", "wandbedingungen"), ("Kontaktwiderst", "festkoerper"), ("Festkörper", "festkoerper"),
    ("Netz", "netz_baugruppe"), ("Global:", "netz_baugruppe"), ("Lokales Netz", "netz_baugruppe"),
    ("(aus) Lokales", "netz_baugruppe"), ("Grenzschicht", "netz_baugruppe"),
    ("Rechensteuerung", "rechensteuerung_baugruppe"), ("Löser:", "rechensteuerung_baugruppe"),
    ("Physik:", "rechensteuerung_baugruppe"), ("Startwerte", "rechensteuerung_baugruppe"),
    ("Wärmequelle", "festkoerper"), ("Zielgr", "zielgroessen"), ("Ziele", "zielgroessen"),
    ("Läufe vergleichen", "varianten"), ("Läufe", "ergebnisse_baugruppe"),
    ("Parameterstudie", "parameterstudie"), ("Fallstudie", "parameterstudie"),
    ("Netzstudie", "netzstudie_baugruppe"), ("Festigkeit", "festigkeit"),
    ("Taupunkt", "kondensation"), ("Wandwärmestrom", "darstellung_baugruppe"),
    ("Schnitt", "darstellung_baugruppe"), ("Längsschnitt", "darstellung_baugruppe"),
    ("Oberflächen", "darstellung_baugruppe"), ("Festkörperoberfl", "darstellung_baugruppe"),
    ("Wand y", "darstellung_baugruppe"), ("Isofl", "darstellung_baugruppe"),
    ("Stromlinien", "darstellung_baugruppe"), ("Kennwerte", "ergebnisse_baugruppe"),
    ("XY-Diagramm", "ergebnisparameter"), ("Punktparameter", "ergebnisparameter"),
    ("Oberflächenparameter", "ergebnisparameter"), ("Volumenparameter", "ergebnisparameter"),
    ("Zieldiagramme", "zielgroessen"), ("Bericht", "bericht"), ("Animationen", "darstellung_baugruppe"),
    ("Querschnitt durchfahren", "darstellung_baugruppe"), ("Rundumsicht", "darstellung_baugruppe"),
    ("Ergebnisse", "ergebnisse_baugruppe"),
]
_BY_DATA = {"simfolder": "simulationen", "sim": "simulationen", "simcompare": "simulationen",
            "fem": "festigkeit", "study": "parameterstudie", "casestudy": "parameterstudie",
            "meshstudy": "netzstudie_baugruppe", "view": "darstellung_baugruppe",
            "opening": "oeffnungen", "missing": "oeffnungen",
            "porous": "poroese_medien", "fan": "innenluefter", "fixedT": "festkoerper"}


def help_topic_for(text: str, page: str | None, data) -> str:
    """Hilfethema zu einem Baumeintrag (Text, Seitenschlüssel, Daten)."""
    from cfd_studio.ui.help_window import context_topic

    if isinstance(data, (list, tuple)) and data and data[0] in _BY_DATA:
        return _BY_DATA[data[0]]
    for prefix, topic in sorted(_BY_PREFIX, key=lambda r: -len(r[0])):   # längster Präfix zuerst
        if text.startswith(prefix):
            return topic
    if page == "feature":
        return "darstellung_baugruppe"
    return context_topic(page, True)


def help_heading(text: str, on_help) -> QWidget:
    """Überschrift einer Funktionsseite mit rundem „?“-Knopf rechts; ``on_help()`` öffnet die Anleitung."""
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lbl = QLabel(f"<b>{text}</b>")
    lbl.setWordWrap(True)
    lay.addWidget(lbl, 1)
    btn = QToolButton()
    btn.setObjectName("helpButton")
    btn.setText("?")
    btn.setFixedSize(BTN, BTN)
    btn.setCursor(Qt.PointingHandCursor)
    btn.setToolTip("Anleitung zu dieser Funktion öffnen")
    btn.setStyleSheet(f"QToolButton#helpButton {{ border: 1px solid palette(mid); border-radius: {BTN // 2}px; "
                      "font-weight: 600; background: palette(base); }"
                      "QToolButton#helpButton:hover { background: #4682c8; color: white; }")
    btn.clicked.connect(lambda _=False: on_help())
    lay.addWidget(btn, 0, Qt.AlignTop)
    box.setProperty("pageHeading", True)          # der Kopf der Eigenschaften zeigt Titel und ? (FlowSidebar)
    box.help_button = btn
    box.label = lbl
    return box


def page_heading(text: str, page: str, assembly: bool = False) -> QWidget:
    """Überschrift einer Seite der Einzelfluid-Ansicht mit „?“; öffnet das Thema, das zur Seite gehört."""
    def open_help() -> None:
        from cfd_studio.ui.help_window import context_topic, show_help

        show_help(context_topic(page, assembly), box.window())

    box = help_heading(text, open_help)
    return box
