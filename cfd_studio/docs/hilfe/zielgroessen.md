# Zielgrößen (Goals)

**Wozu:** Festlegen, woran die Konvergenz gemessen wird, wie in SolidWorks
Flow.

## So geht's

1. Im Analysebaum Rechtsklick auf **Ziele**:
   - **Globale Ziele einfügen …** (je Fluid),
   - **Oberflächenziele einfügen** (Druck, Volumenstrom oder
     Temperatur an einem Ein- oder Auslass),
   - **Gleichungsziel einfügen …**,
   - **Standard-Ziele einfügen**,
   - **Alle löschen** (mit Rückfrage),
   - **Baumstrukturordnung** → **Chronologisch** oder **Alphabetisch**.

   Punkt- und Volumenziele wie in SolidWorks Flow gibt es nicht.
2. Je Zielgröße wählst du:
   - **Fluid**
   - **Größe**: Druckverlust (total, statisch), Drücke, Geschwindigkeiten,
     Volumenstrom, Austrittstemperatur, Wärmestrom, höchste
     Wandtemperatur …
   - Haken **Konvergenz**
   - **Toleranz** in %
3. Während der Rechnung wird jede Zielgröße je Iteration aufgezeichnet.
   Die Strömung endet von selbst, sobald jede Zielgröße mit Haken eine
   dieser zwei Bedingungen erfüllt:
   - **Schwankung:** Sie ändert sich im Analysefenster um weniger als ihre
     Toleranz.
   - **Mittelwert stabil:** Sie schwingt um einen festen Mittelwert, z. B.
     durch Wirbel. Das Analysefenster wird dafür in drei Drittel geteilt.
     Die Mittelwerte der Drittel weichen um weniger als die Toleranz
     voneinander ab. Die Schwingung selbst ist höchstens fünfmal so groß
     wie die Toleranz. Ein langsames Wegdriften gilt nicht als konvergiert.

## Ergebnis

- Abschnitt **Zielgrößen** in der Ergebnistabelle: Mittelwert, Schwankung,
  ✔ oder ✘. Bei „Mittelwert stabil“ steht dort zusätzlich die Abweichung
  der Drittel-Mittelwerte.
- Reiter **Zielgrößen**: Verläufe mit Toleranzband, als CSV exportierbar.

## Gleichungsziel

Rechnet aus vorhandenen Zielen einen eigenen Wert aus, zum Beispiel das
Verhältnis zweier Druckverluste.

1. Rechtsklick auf **Ziele** → **Gleichungsziel einfügen …**
2. Ein Ziel in der Liste anklicken. Es kommt in geschweiften Klammern in die
   Formel. Zahlen und Rechenzeichen gibst du ein oder tippst sie an.
3. Unter der Formel steht sofort, ob sie gültig ist, und der Wert mit dem
   gezeigten Lauf.
4. Name und Einheit eintragen, mit ✓ übernehmen.

Beispiel: `{Δp_t abgas} / {Δp_t wasser}`. Erlaubt sind + − * / ^, Klammern,
`sqrt`, `abs`, `min`, `max`, `sin`, `cos`, `tan`, `exp`, `ln`, `log` und `pi`.
Mehrere Werte trennt ein Semikolon: `max(1,5; 2)`.

- Gleichungsziele stehen im Rechenmonitor und in der Ergebnistabelle. Eine
  geänderte Formel gilt sofort auch für ältere Läufe.
- Über das Ende der Rechnung entscheiden sie nicht.
- Die Einheit ist nur Beschriftung, es wird nichts umgerechnet.
- ⚠ im Baum: Ein Ziel aus der Formel gibt es nicht mehr.

Ohne eigene Angabe gelten Totaldruckverlust und mittlere Geschwindigkeit je
Fluid. Schwankt eine Größe dauerhaft, z. B. ±4 % durch Wirbel, gilt der
**Mittelwert** des Analysefensters.
