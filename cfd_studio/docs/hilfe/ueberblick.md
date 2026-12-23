# Die Programmoberfläche

CFD Studio ist aufgebaut wie SolidWorks Flow Simulation. Diese Hilfe
erklärt jede Funktion in wenigen Schritten. Links im Inhalt wählst du ein
Thema. Oben suchst du nach einem Begriff, mit **Strg+F** springst du direkt
ins Suchfeld.

## Die Bereiche des Hauptfensters

| Bereich | Wozu |
|---|---|
| **Befehlsleiste** (oben) | Reiter *Flow Simulation* wie in SolidWorks, siehe unten |
| **Schnellzugriff** (rechts in der Menüleiste) | Neues Projekt, Öffnen, Speichern, STEP importieren, Bericht |
| **Analysebaum** (links) | alle Eingaben und Ergebnisse, von oben nach unten abzuarbeiten. Ein Warnzeichen markiert Einträge, denen noch etwas fehlt |
| **Eigenschaften** (links, statt des Baums) | öffnen sich beim Klick auf einen Eintrag und nehmen dann die ganze Spalte ein |
| **Grafik und Reiter** (Mitte) | 3D-Ansicht mit eigener Symbolleiste, Ergebnistabelle, Diagramme |
| **Rechenmonitor** (rechts) | Ziele, Verlauf, Residuen und Laufzeit während der Rechnung, siehe [Berechnung](berechnung.md) |
| **Protokoll** (unten) | Meldungen der Rechnung. Bei Fehlern diesen Text mitschicken |
| **Statusleiste** (ganz unten) | Fortschritt und Restzeit |

## Die Befehlsleiste

Ein kleiner Pfeil öffnet eine Auswahl. Ist das Fenster schmal, stehen die
hinteren Befehle unter **Weitere**. Alles steht auch im Menü **Extras →
Flow Simulation**.

| Knopf | Inhalt |
|---|---|
| **Assistent**, **Neu**, **Projekt klonen** | neues Projekt mit dem Assistenten, aus einer Vorlage oder als Kopie |
| **Allgemeine Einstellungen** | Analysetyp, Fluide, Werkstoff, Außenwand, Startwerte |
| **Komponentensteuerung** | Bauteile von der Simulation ausschließen. Zurückholen: *Geometrie prüfen* |
| **Berechnungsraum** | der Quader des Rechengebiets |
| **Projekt** ▾ | Einheiten, Modellneuaufbau, alle Beschreibungen anzeigen, Vorlage erstellen, Projekt löschen, Projektverzeichnis |
| **Bedingungen** ▾ | Strömungs- und Drucköffnung, Wandbedingung, Fluidteilraum, poröses Medium, Innenlüfter, Werkstoffe |
| **Quellen** ▾ | Oberflächenquelle (Wärmestrom), Volumenquelle (Wärme im Bauteil), feste Temperatur |
| **Ziele** ▾ | Ziel, Oberflächenziel an einer Öffnung, Gleichungsziel, Standard-Ziele |
| **Netzeinstellungen** ▾ | globales und lokales Netz, Basisnetz anzeigen |
| **Ausführen**, **Stapelausführung** | Berechnung starten; mehrere Projekte nacheinander rechnen |
| **Lösen** ▾ | Netz erzeugen, Abbrechen, Berechnungsoptionen, Rechenmonitor, Studien, Festigkeit, Fortsetzen, Lastprofil, Störfall |
| **Ergebnisse** ▾ | Läufe anzeigen, Tabellen und Diagramme, vergleichen, Messwerte |
| **Einfügen** ▾ | Schnitt, Oberfläche, Isofläche, Stromlinien, Parameter, XY-Diagramm, Bericht, Animation, Export |
| **Anzeige** ▾ | Modellgeometrie, Farblegende, Minimum und Maximum, Transparenz, Beschriftungen |
| **Messpunkte** ▾ | Sonde, angeheftete Werte löschen, Punktparameter |
| **Bild speichern** | die gezeigte Ansicht; unter dem Pfeil auch für den Bericht festhalten |
| **Geometrie prüfen**, **Technische Datenbank** | Modell prüfen; Werkstoffe und Fluide |
| **Werkzeuge** ▾ | Deckel erstellen, Leckage suchen, Übergabe für die Festigkeit, Optionen |

Komponentensteuerung, Quellen, Ziele und Geometrie prüfen gibt es nur bei
Baugruppen. **Abbrechen** erscheint neben *Ausführen*, solange gerechnet wird.

## Analysebaum und Eigenschaften

Beide teilen sich die linke Spalte, umgeschaltet wird mit den zwei Symbolen
ganz oben. Ein Klick auf einen Eintrag öffnet seine Eigenschaften:

| Knopf | Wirkung |
|---|---|
| **✓** (Enter) | Änderungen behalten, zurück zum Baum |
| **✗** (Esc) | Werte wieder wie beim Öffnen, zurück zum Baum |
| **?** | Anleitung zu dieser Seite |

Änderungen wirken sofort, auch in der Grafik. **✗** nimmt nur Eingaben
zurück, keine Aktionen wie Import, Netz erzeugen oder Löschen. Die grauen
Gruppenköpfe klappen einen Abschnitt auf und zu.

**Rechtsklick** im Baum zeigt je nach Eintrag *Definition bearbeiten*,
*Umbenennen* (F2), *Duplizieren*, *Löschen* (Entf) oder *… einfügen*.

**Baumstruktur anpassen:** Rechtsklick auf den Projektnamen → **Baumstruktur anpassen …**
legt fest, welche leeren Ordner zu sehen sind, zum Beispiel *Wärmequellen*
oder *Isoflächen*. Ordner mit Einträgen stehen immer im Baum.

## Der Ablauf einer Rechnung

1. [Projekt anlegen](projekt.md)
2. [STEP importieren](step_import.md), bei Wärmetauschern als
   [Baugruppe](baugruppe_import.md)
3. Fluid, Randbedingungen, bei Baugruppen auch die Werkstoffe
4. Netz erzeugen (F6)
5. Berechnung starten (F5)
6. Ergebnisse prüfen: zuerst die **Ergebnisqualität**, dann die Zahlen
7. [Bericht](bericht.md) erstellen

## Hilfe zur aktuellen Seite

**F1** öffnet die Anleitung zu der Seite, die im Analysebaum gerade gewählt
ist. Das Hilfefenster kann neben dem Programm offen bleiben.

**Siehe auch:** [Begriffe](glossar.md) · [Typische Meldungen](fehler.md)
