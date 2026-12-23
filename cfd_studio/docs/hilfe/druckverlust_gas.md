# Gas-Druckverlust mit veränderlicher Dichte

**Wozu:** Kühlt ein Gas stark ab, etwa Abgas von 320 auf 90 °C, steigt seine
Dichte um den Faktor 1,6. Der CFD-Studio-Löser rechnet die Strömung mit
fester Dichte. Deshalb wird der Druckverlust nachträglich korrigiert.

## Wo steht der Wert?

In der Ergebnistabelle beim Gas in der Zeile **„Druckverlust mit ρ(T)“**.
Für Referenzwerte, Netzstudie und Variantenvergleich gilt bei Gasen dieser
statische Wert.

## Was wird korrigiert?

- **Reibung**: Jede Zelle wird mit ihrer Dichte bewertet. Das heiße Gas
  strömt schneller und hat mehr Reibung.
- **Druckrückgewinn**: Das abkühlende Gas wird langsamer, der statische
  Druck steigt dadurch wieder an.

## Genauigkeit

Die Korrektur ist eine Näherung. Bei stark abkühlendem Gas lag sie in einem
Vergleich etwa 10 % unter OpenFOAM mit veränderlicher Dichte. Für einen verbindlichen Wert bei
großen Dichteänderungen den **OpenFOAM-Löser** wählen, siehe
[Rechensteuerung](rechensteuerung_baugruppe.md).
