# Berechnung starten (Baugruppe)

## So geht's

1. **Berechnung starten** (F5) öffnet das Fenster **Ausführen**, der Knopf **Ausführen** beginnt.
2. Ablauf beim CFD-Studio-Löser:
   - die Strömungen aller Fluide gleichzeitig (OpenFOAM)
   - dann die gekoppelte Wärme in Fluiden und Festkörpern, in mehreren
     Durchläufen
   - zuletzt der Druckverlust mit ρ(T)
3. Unten rechts zeigen ein **Fortschrittsbalken** und die **Restzeit**
   den Stand: erst die Strömungen, dann die Durchläufe der Energierechnung.
   Die Restzeit ist am Anfang geschätzt und wird genauer, je länger die
   Rechnung läuft.
4. Reiter **Konvergenz**: Residuen und Druckverlauf je Fluid.
5. Der Lauf erscheint unter *Ergebnisse → Läufe*.

## Fenster „Ausführen“

| Bereich | Auswahl |
|---|---|
| **Start** | **Vernetzung** (ohne passendes Netz immer an), **Berechnung** mit **Neue Berechnung** oder **Berechnung fortsetzen** |
| **Kern-Auslastung** | **Verwende**: Zahl der Kerne (Prozesse) und der geschätzte Speicherbedarf |
| **Ergebnisverarbeitung nach Abschluss der Berechnung** | **Ergebnisse laden**, Rechenmonitor schließen, Bericht als PDF in den Projektordner legen. Ist das Ergebnis nicht belastbar, etwa divergiert, bleibt der Monitor offen und die Ausgabemeldungen nennen den Grund |

Knöpfe: **Ausführen**, **Schließen**, **Hilfe**. Wann die Rechnung endet, steht unter
[Berechnungsoptionen](berechnungsoptionen.md).

- Ein fortgesetzter OpenFOAM-Lauf ist schon auf Kerne verteilt und rechnet mit derselben Zahl weiter. Das Feld ist
  dann gesperrt.

- Fehlt eine Angabe, etwa ein Einlass, steht sie rot im Dialog. Vernetzen
  geht trotzdem.
- **Vorherige Ergebnisse heranziehen** (Startwerte vom letzten Lauf) spart Iterationen, auch nach
  einer Netzänderung.
- **Berechnung fortsetzen** rechnet einen vorhandenen Lauf mit weiteren
  Iterationen weiter. Beim CFD-Studio-Löser muss das Netz noch passen.

## Zwischenstände während der Rechnung

Ist auf der Seite *Ergebnis* das Häkchen **Zwischenstände während der
Rechnung zeigen** gesetzt (Standard), zeigt CFD Studio alle 15 Sekunden den
neuesten gespeicherten Stand:

- **Strömungsbild**: Längsschnitt der Fluide mit der Größe aus „Größe im
  Schnitt“. Die Titelzeile nennt die Iteration. Die Strömung speichert
  alle 100 Iterationen einen Stand. Das gilt auch bei Parallelrechnung,
  ohne Zusammenführen.
- **Zielgrößen**: Der Reiter *Zielgrößen* zeigt die Verläufe bis zur
  aktuellen Iteration.
- **Rechenmonitor**: Das Fenster rechts zeigt Ziele, Verlauf und Residuen,
  siehe [Berechnung](berechnung.md). Es läuft auch ohne das Häkchen mit.
- **Kurzfassung**: Das Feld unter dem Laufnamen zeigt die Iteration,
  die Laufzeit und wie viele Zielgrößen schon konvergiert sind. Darunter
  steht je Zielgröße der Mittelwert mit ✔ oder ✘ und der Schwankung oder
  „Mittelwert stabil“.
- **Konvergenz**: Der Reiter *Konvergenz* zeigt die Residuen und den
  Totaldruckverlust je Fluid bis zur aktuellen Iteration.
- **Temperaturen**: Temperaturen gibt es erst mit der Energierechnung. Bis
  dahin zeigt der Schnitt die Geschwindigkeit. Mit temperaturabhängigen
  Stoffwerten, Kondensation oder höherer Genauigkeit rechnet die
  Energiegleichung in mehreren Durchgängen, und jeder Durchgang erscheint.
  Sonst wird sie in einem Schritt gelöst, dann gibt es keinen Zwischenstand.

Die Kamera wird beim ersten Bild gesetzt und neu, wenn sich die
Schnittrichtung ändert; sonst können Sie frei drehen. Ein Zeitschritt, der
gerade geschrieben wird, wird übersprungen.

Mit dem OpenFOAM-Löser (chtMultiRegion, Standard) zeigt der Schnitt Fluide
und Festkörper gemeinsam, mit Temperaturen von Anfang an. OpenFOAM
speichert höchstens alle 200 Iterationen einen Stand (änderbar), auch bei Parallelrechnung ohne
Zusammenführen. Residuen, Zielgrößen und Rechenmonitor laufen laufend mit.

## Weitere Befehle (Rechtsklick auf einen Lauf)

- **Berechnung fortsetzen …**: mit zusätzlichen Iterationen weiterrechnen.
  Das ergibt einen neuen Lauf. Auch dabei erscheinen die Zwischenstände.
- **Störfall: Pumpe/Gebläse aus …**: siehe [Störfall](stoerfall.md)
- **Referenzwerte …**: siehe [Referenzwerte](referenzwerte.md)

## Tipps

- Bricht die Energierechnung ab, z. B. wegen Speichermangel, übernimmt der
  nächste Start die fertigen Strömungen.
- Divergiert eine Strömung, rechnet CFD Studio sie automatisch mit
  stabileren Einstellungen neu und weist im Ergebnis darauf hin.
