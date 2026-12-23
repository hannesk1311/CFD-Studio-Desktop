# Referenzwerte (SolidWorks, Messung)

**Wozu:** Rechnung mit einer anderen Software oder einer Messung vergleichen.

## So geht's

1. Einen Lauf anzeigen. Dann Rechtsklick auf den Lauf → **Referenzwerte
   (SolidWorks, Messung) …**.
2. **Quelle** eintragen, z. B. „SolidWorks Flow“.
3. Je Größe den Vergleichswert eintragen, leer heißt keiner. Zur Wahl
   stehen Wärmestrom, Austrittstemperaturen, Druckverluste und die höchste
   Festkörpertemperatur.
4. Beim Halbmodell: Haken setzen, wenn der Wärmestrom der Referenz für das
   **ganze Bauteil** gilt.

## Ergebnis

Jeder Lauf zeigt den Abschnitt **„Vergleich mit …“**: Temperaturen als
Differenz in K, sonst in %. Die Werte stehen auch im Bericht.
Referenzwerte gehören zum Projekt und gelten für alle Läufe.

## Messwerte aus CSV

**Messwerte importieren (CSV) …** liest eine Datei mit den Spalten
`Größe;Wert;Unsicherheit` (Unsicherheit darf fehlen). Die Größen werden den
Kennwerten des Laufs zugeordnet (z. B. Wärmestrom, T aus, Δp). Nicht
zuordenbare Zeilen werden genannt. Die Toleranz ist die Messunsicherheit,
ohne Angabe 5 K bzw. 10 %. Im Bericht steht je Größe „passt“ oder „weicht ab“.
