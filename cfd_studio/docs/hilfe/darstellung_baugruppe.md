# Darstellungen (Baugruppe)

## Eigene Darstellungen wie in SolidWorks

1. Im Analysebaum unter **Ergebnisse** Rechtsklick auf
   *Schnittdarstellungen*, *Oberflächendarstellungen*, *Isoflächen* oder
   *Stromlinien* → **„… einfügen“**.
2. Links öffnen sich die **Eigenschaften**, gegliedert wie in Flow
   (Auswahl, Anzeige, Konturen, Optionen, Bereichsausschnitt; bei
   Stromlinien Startpunkte, Erscheinungsbild, Zwangsbedingungen). Oben links
   in der Grafik steht, bei welcher **Iteration** die Werte entstanden sind.
   Alle Einstellungen beschreibt [Darstellungen](darstellungen.md).
   Die Grafik ändert sich sofort; **✓** behält, **✗** verwirft.
3. Das **Häkchen** am Eintrag blendet die Darstellung ein oder aus.
   Mehrere sichtbare Darstellungen erscheinen gemeinsam, z. B. Schnitt
   und Stromlinien.
4. Rechtsklick auf eine Darstellung: **Bearbeiten**, **Kopieren**,
   **Löschen**.

Die Darstellungen gehören zum Projekt und gelten für jeden Lauf. Beim
Wechsel des Laufs bleiben sie erhalten. Mit **„Für Bericht festhalten“**
kommen sie in den Bericht.

Zahlen statt Bilder, z. B. Mittelwerte auf einer Fläche oder ein Verlauf
entlang einer Linie, liefern die [Ergebnisparameter](ergebnisparameter.md).

## Schnellansichten

## So geht's

1. Einen Lauf anklicken.
2. Links unter **Darstellung** wählen:
   - Schnitt (Längs- oder Querschnitt) mit Fluiden und Festkörpern, Größe
     und Lage wählbar
   - Festkörperoberflächen und Wandwärmestromdichte
   - Stromlinien (alle Fluide)
   - **Hotspots** (heiße Stellen beschriftet)
   - **Taupunkt**: Wandflächen unter dem Taupunkt blau
   - Wand y⁺
3. Im Analysebaum unter *Schnitt-* und *Oberflächendarstellungen* lassen
   sich weitere einfügen (Rechtsklick).

## Netz, Partikelstudie, Export

Ebenfalls unter **Ergebnisse**: **Netz** zeigt das Rechennetz,
**Partikelstudie** verfolgt Teilchen durch die Fluide, unter **Export** liegen
Excel, CSV, Bild und ParaView. Die Excel-Datei enthält auch die
Ergebnisparameter und den Verlauf der Zielgrößen.

## Animation

- **Querschnitt entlang des Bauteils (GIF)**: Eine Schnittebene wandert über
  die Länge.
- **Rundumsicht**: Die gewählte Darstellung dreht sich einmal um das Modell.

Gespeichert wird als GIF oder als Video, wenn die Dateiendung `.mp4` ist.
Schneller Weg: Doppelklick auf einen Eintrag unter **Animationen** im
Analysebaum.

## Für den Bericht

**„Für Bericht festhalten“** in der Symbolleiste der Grafik speichert das aktuelle Bild
mit Bildunterschrift, siehe [Bericht](bericht.md).
