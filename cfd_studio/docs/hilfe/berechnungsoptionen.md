# Berechnungsoptionen

**Wozu:** Festlegen, wann die Rechnung endet und wie oft sie speichert, wie in SolidWorks Flow.

## So geht's

1. **Berechnung → Berechnungsoptionen …** öffnet das Fenster. Bei Baugruppen geht das auch über den Knopf auf der
   Seite *Rechensteuerung* oder mit Rechtsklick auf *Rechensteuerung* im Analysebaum.
2. Werte ändern und mit **OK** übernehmen. **Abbrechen** ändert nichts.

Das Fenster zeigt nur, was bei der Betriebsart und beim gewählten Löser etwas bewirkt.

## Beenden

| Parameter | Bedeutung | Standard |
|---|---|---|
| Maximale Iterationen | Höchstzahl. Nur OpenFOAM und Strömung eines Fluids | 3000 (Baugruppe), 2000 (ein Fluid) |
| Bei konvergierten Zielen beenden | Aus: Die Rechnung läuft bis zur Höchstzahl (Baugruppe) | an |
| Analyseintervall (Iterationen) | So lange muss ein Ziel stabil sein. Automatisch: 20 % der bisherigen Iterationen, 50 bis 300 (Baugruppe) | automatisch |
| Ziele für die Konvergenz | Haken: Ziel zählt für das Ende. Wert: erlaubte Schwankung in Prozent (Baugruppe) | wie auf der Seite [Ziele](zielgroessen.md) |
| Residuenziele | Grenzen für den Restfehler. Geschwindigkeit nur bei laminarer, k und ω nur bei turbulenter Strömung (ein Fluid) | p 1e-5, U, k, ω 1e-6 |

- Ohne einen einzigen Haken läuft die Rechnung bis zur Höchstzahl.
- Beim CFD-Studio-Löser rechnet jede Strömung höchstens 2000 Iterationen. Er übernimmt unveränderte Strömungen aus dem
  letzten Lauf. Haken und Toleranzen der Ziele wirken erst, wenn eine Strömung neu gerechnet wird. Ein geändertes
  Analyseintervall oder ein entfernter Haken bei *Bei konvergierten Zielen beenden* rechnet die Strömungen neu.
- Ein einzelnes Fluid endet außerdem, wenn die Residuen nicht mehr sinken oder die Zielgrößen stabil sind.

## Netzverfeinerung

CFD Studio verfeinert das Netz **nicht** während der Rechnung. Das Netz entsteht vorher, siehe [Netz](netz_baugruppe.md)
und [Netzstudie](netzstudie_baugruppe.md). Der Reiter hat deshalb keine Einstellung.

## Lösen

| Parameter | Bedeutung |
|---|---|
| Löser | OpenFOAM oder CFD Studio (Baugruppe), siehe [Rechensteuerung](rechensteuerung_baugruppe.md) |
| Energie: Konvektion 2. Ordnung | nur CFD-Studio-Löser |
| Vorherige Ergebnisse heranziehen | Start aus den Feldern des letzten passenden Laufs |
| Eigene Starttemperaturen | nur OpenFOAM: Starttemperatur der Fluide und Festkörper |

## Speichern

| Parameter | Bedeutung | Standard |
|---|---|---|
| Speichern höchstens alle … Iterationen | OpenFOAM, Baugruppe. CFD Studio rundet so, dass die letzte Iteration möglichst gespeichert wird. Die letzten zwei Stände bleiben | 200 |
| Speichern alle … Iterationen | Strömung eines Fluids, mindestens 100. Die letzten drei Stände bleiben | 100 |

Von einem gespeicherten Stand rechnet **Berechnung fortsetzen** weiter. Kleinere Abstände verlieren bei einem Abbruch
weniger, schreiben aber öfter auf die Festplatte.

## Was es nicht gibt

Aus SolidWorks Flow fehlen, weil die Löser sie nicht kennen: Verfeinerung während der Rechnung, Zeitschritt-Skalierung,
Mittelwerte und Komfortparameter, Flow Freezing, Speichern vor der Verfeinerung und vollständige Ergebnisse in
Abständen.

**Siehe auch:** [Berechnung](berechnung_baugruppe.md)
