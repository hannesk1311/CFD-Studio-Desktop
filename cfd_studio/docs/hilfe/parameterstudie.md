# Parameterstudie und Betriebspunkt

**Wozu:** Wie ändern sich Wärmestrom, Temperaturen und Druckverluste, wenn
sich der Durchsatz, die Eintrittstemperatur, der Belag oder die Luftzahl
ändert?

## So geht's

1. Rechtsklick auf **Ergebnisse** → **Parameterstudie …**.
2. Fluid und Größe wählen, dazu die Werte, z. B. Wasser 0,5 / 1 / 1,5 /
   2 m³/h.
3. Reiter **Parameterstudie**: Kennlinien und Tabelle, als CSV
   exportierbar.

## Betriebspunkt mit Pumpe oder Gebläse

1. Eine Parameterstudie über den Durchsatz rechnen.
2. Im Reiter **Pumpen-/Gebläsekennlinie …** die Datenblattwerte eingeben.
   Bei Wasser die Förderhöhe in m, bei Gas den Druck in Pa.
3. CFD Studio schneidet die Kennlinie mit der Anlagenkennlinie und zeigt den
   **Betriebspunkt** mit Wärmestrom und Austrittstemperaturen.

## Tipps

Ändert sich nur die Wärmeübertragung, z. B. der Belag, wird die Strömung
übernommen. Dann dauert jede Variante Sekunden.

## Fallstudie: mehrere Parameter und Optimierung

Die **Fallstudie** ändert pro Rechnung mehrere Randbedingungen gleichzeitig:
Durchsatz, Eintrittstemperatur, Austrittsdruck, Belag und Luftzahl je Fluid,
den Werkstoff je Festkörper, den Kontaktwiderstand je Kontakt sowie
Turbulenzmodell, Strahlung und Löser.

1. Rechtsklick auf **Ergebnisse** → **Fallstudie (mehrere Parameter, Optimierung) …**.
2. Betriebsart wählen:
   - **Kreuzprodukt**: alle Kombinationen der Werte je Parameter.
   - **Liste**: einzelne Fälle mit frei gewählten Werten je Parameter.
   - **Optimierung**: ein Parameter in einem Bereich, die Zielgröße wird
     minimiert oder maximiert (Goldener Schnitt, Ein-Parameter-Suche).
3. Zielgröße und Grenzen eintragen, z. B. `Δp <= 40`. Fälle, die eine Grenze
   verletzen, werden in der Rangliste markiert und nie als bester Fall genannt.
4. Ergebnis im Reiter **Fallstudie**: Tabelle, Diagramm, CSV-Export.

Hinweise: Jeder Fall ist ein eigener Lauf. Mit dem eigenen Löser dauert er
Minuten, mit OpenFOAM länger. Das Ergebnis ist nur so gut wie die Rechnung
je Fall; der Optimierer findet bei mehreren Minima nur ein lokales.
Auf der Kommandozeile: `fallstudie`, `optimieren`.
