# Baugruppe importieren und zerlegen

**Wozu:** Wärmetauscher mit Wänden, Rippen und mehreren Werkstoffen rechnen,
wie in SolidWorks Flow mit „Wärmeleitung in Festkörpern“.

## Vorbereitung im CAD

- An **jede Öffnung einen Deckel** setzen (dünne Scheibe), wie für
  SolidWorks. Fehlende Deckel kannst du auch hier ergänzen:
  [Geometrie prüfen und Deckel erstellen](geometrie_pruefen.md). Deckel
  aus dem CAD heißen „Deckel…“, „Lid…“ oder nach ihrer Funktion, z. B. „Abgaseintritt“, „Wasseraustritt“. Daraus werden Ein- und
  Auslässe.
- Als STEP speichern (Baugruppe, nicht als ein Körper).

## So geht's

1. **Neues Projekt** anlegen und im [Assistenten](projekt.md) das
   STEP-Modell wählen. CFD Studio erkennt die Baugruppe und schaltet die
   Wärmeleitung in Festkörpern ein. **STEP importieren** in ein
   vorhandenes Projekt geht genauso.
2. Im Analysebaum **Geometrie** einstellen:
   - **Modell**: Vorgabe ist das ganze Bauteil. Ein **Halbmodell** mit
     Symmetrieebene rechnet CFD Studio nur, wenn du es hier einstellst.
     Halbmodelle rechnen etwa doppelt so schnell. Durchsätze gelten dann
     für die Hälfte.
     Beim Import einer anderen Datei gilt wieder das ganze Bauteil.
   - **Weglassen**: Namensteile, z. B. „Schraube“. Deren Raum wird
     Fluid.
   - **Poröse Teile**: z. B. „Lochblech“. Sie werden als Druckverlust
     gerechnet statt Loch für Loch vernetzt.
3. **Prüfen** (zerlegt die Baugruppe). CFD Studio findet die Fluidräume, die Öffnungen
   und die Festkörper. Die Statusleiste zeigt Fortschritt und Restzeit,
   bei großen Baugruppen dauert das einige Minuten. Das Modell ist schon
   vorher zu sehen.
4. **Bereiche anzeigen** (Rechtsklick auf *Geometrie*) prüfen: Sind alle
   Fluidräume erkannt, hat jeder zwei Öffnungen?

## Tipps

- Nach einer Änderung an Modell, Deckeln oder weggelassenen Teilen neu
  **prüfen**. Fluide, Werkstoffe und Randbedingungen bleiben erhalten.
- Flächen in der Grafik anklicken und Randbedingungen setzen: [Flächen wählen](flaechen_baugruppe.md)
- Gleiche Bauart wie ein früheres Projekt? → [Vorlage anwenden](vorlagen.md)

**Weiter:** [Fluide und Randbedingungen](fluide_baugruppe.md)

## Bauteile von der Simulation ausschließen

Schrauben, Muttern, Dichtungen und andere Kleinteile stören das Netz und verändern die Strömung kaum.
So nimmst du sie aus der Berechnung:

1. Auf der Seite **Geometrie prüfen** in der Bauteilliste den Haken wegnehmen. Für viele Kleinteile:
   **„Teile ausschließen oder zurückholen …“** (oder Rechtsklick auf „Geometrie“ → „Bauteile ausschließen oder zurückholen …“).
2. Im Fenster stehen alle Bauteile nach Namen gruppiert, mit Anzahl und Volumen je Teil. **„Schrauben und
   Kleinteile vorschlagen“** hakt Teile an, deren Name nach Schraube/Mutter/Scheibe klingt, und kleine Teile
   (höchstens 2 cm³), die mindestens 4-mal vorkommen. Prüfe die Auswahl und ändere sie bei Bedarf.
3. Nach **OK** zerlegt CFD Studio die Baugruppe neu. Deine Einstellungen bleiben erhalten.

**Zurückholen:** Dasselbe Fenster öffnen. Ausgeschlossene Teile stehen oben und sind angehakt. Haken weg,
**OK**, neu zerlegen. Prüfe danach den Werkstoff, CFD Studio schlägt ihn neu vor.

Die Namen landen im Feld **„Weglassen“**. Ausgeschlossene Teile fehlen im Modell, ihre Bohrungen bleiben leer.
Ein Name schließt alle Teile aus, deren Name ihn enthält; `=Name` trifft nur genau diesen Namen.
