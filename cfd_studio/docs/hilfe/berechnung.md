# Berechnung starten und überwachen

## So geht's

1. **Berechnung starten** (F5) öffnet das Fenster **Ausführen**, der Knopf **Ausführen** beginnt.
2. Rechts öffnet sich der **Rechenmonitor**. In der Statusleiste stehen
   Fortschritt und Restzeit.
3. **Abbrechen** (im Rechenmonitor oder Umschalt+F5) beendet die Rechnung. Der Zwischenstand
   bleibt als Lauf erhalten.
4. Jede Rechnung ist ein **Lauf** unter *Ergebnisse → Läufe*. Ein Klick
   zeigt seine Ergebnisse.

## Fenster „Ausführen“

| Bereich | Auswahl |
|---|---|
| **Start** | **Vernetzung** (ohne passendes Netz immer an), **Berechnung** mit **Neue Berechnung** oder **Berechnung fortsetzen** |
| **Kern-Auslastung** | Leistungsprofil, die daraus folgende Zahl der Kerne und der geschätzte Speicherbedarf |
| **Ergebnisverarbeitung nach Abschluss der Berechnung** | **Ergebnisse laden**, Rechenmonitor schließen, Bericht als PDF in den Projektordner legen |

Knöpfe: **Ausführen**, **Schließen**, **Hilfe**. Fortsetzen gibt es nur bei Baugruppen. Hier startet jede Rechnung neu.

Wann die Rechnung endet, steht unter [Berechnungsoptionen](berechnungsoptionen.md).

## Der Rechenmonitor

| Reiter | Inhalt |
|---|---|
| **Ziele** | je Zielgröße Wert, Mittel, Min und Max im Analysefenster und der Stand in % |
| **Verlauf** | eine Zielgröße über der Iteration. Doppelklick auf eine Zeile unter *Ziele* öffnet ihren Verlauf |
| **Residuen** | Restfehler je Gleichung. Die Kurven sollten fallen und flach werden. Bei Baugruppen gilt die Farbe für die Gleichung, die Strichart für das Fluid |
| **Info** | Lauf, Löser, Iteration, Laufzeit, Zellen und Kerne |

- **Ziele** gibt es bei Baugruppen. Ein einzelnes Fluid endet nach den
  Residuen, dem stabilen Druckverlust oder an der Iterationsgrenze.
- Der **Stand** vergleicht die Toleranz mit der jetzigen Schwankung.
  „–“ steht dort, wenn das Ziel kein Konvergenzkriterium ist oder das
  Analysefenster noch läuft. Er kann auch wieder sinken.
- Nach dem Ende bleibt der letzte Stand stehen. Geschlossen? **Ansicht →
  Rechenmonitor** oder in der Befehlsleiste **Lösen → Rechenmonitor** öffnet
  ihn wieder.

## Tipps

- **Divergiert** die Rechnung (Residuen steigen, Abbruch), liegt das meist am
  Netz an engen Stellen oder an einer Druckvorgabe am Einlass. Siehe
  [Typische Meldungen](fehler.md).
- Lange Rechnungen über Nacht: [Stapelverarbeitung](stapel.md).
