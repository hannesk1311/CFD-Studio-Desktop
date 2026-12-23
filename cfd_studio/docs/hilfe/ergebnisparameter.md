# Ergebnisparameter und XY-Darstellungen

**Wozu:** Zahlen aus dem Ergebnis ablesen, wie in SolidWorks Flow. Die
Einträge stehen im Analysebaum unter **Ergebnisse** und gelten für jeden Lauf
des Projekts.

| Eintrag | Zeigt |
|---|---|
| **Punktparameter** | alle Größen an einer Stelle |
| **Oberflächenparameter** | Min, Mittel, Max auf gewählten Flächen, dazu Fläche, Wärmestrom oder Volumenstrom |
| **Volumenparameter** | Min, Mittel, Max in einem Fluid, einem Festkörper oder allen Bereichen |
| **XY-Diagramm** | Verlauf einer Größe entlang einer geraden Linie |

## So geht's

1. Rechtsklick auf den Ordner → **„… einfügen“**. Das geht auch über die
   Befehlsleiste, Knopf **Einfügen**.
2. Stelle, Flächen oder Bereich wählen:
   - **Punkt:** Koordinaten eintragen oder in die Grafik doppelklicken.
   - **XY-Diagramm:** **Anfang** oder **Ende** wählen, dann doppelklicken.
     Danach ist der andere Endpunkt an der Reihe.
   - **Flächen:** in der Liste ankreuzen. Mehrere Flächen zählen zusammen.
3. Die Werte stehen sofort darunter. **Als CSV speichern …** öffnet sich in
   Excel, **Vergrößern …** zeigt das Diagramm in einem eigenen Fenster.
4. **✓** behält den Eintrag, **✗** verwirft ihn.

Das Häkchen am Eintrag blendet die Markierung in der Grafik ein oder aus. Im
[Bericht](bericht.md) stehen alle Ergebnisparameter als Tabelle.

## Gut zu wissen

- Mittelwerte sind nach Fläche bzw. Volumen gewichtet. An Ein- und Auslässen
  stehen zusätzlich **Volumenstrom** und **Mischtemperatur**. Die
  Mischtemperatur ist nach dem Durchfluss gewichtet und gehört in die
  Wärmebilanz. Sie stammt aus den Zellen direkt an der Öffnung und kann
  deshalb leicht von der Ergebnistabelle abweichen.
- **Wärmestrom:** plus heißt, das Fluid nimmt Wärme auf. Er erscheint nur auf
  Wänden und nur, wenn der Löser die Wandwärmestromdichte schreibt.
- **Halbmodell:** Mit **Symmetrie → Summen für das ganze Modell** (Vorgabe)
  werden Fläche, Volumen, Volumenstrom und Wärmestrom verdoppelt. Mittelwerte,
  Kleinst- und Größtwerte ändern sich dadurch nicht.
- Zwischen Fluid und Bauteil gelten die Werte der Fluidseite.
- Liegt ein Punkt knapp neben dem Netz, gilt der nächste Netzpunkt. Das steht
  dann unter der Tabelle.
