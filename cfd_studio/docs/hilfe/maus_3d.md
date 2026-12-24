# 3D-Ansicht und Maus

Die Maus funktioniert wie in SolidWorks.

## Drehen, verschieben, zoomen

| Aktion | Maus |
|---|---|
| Drehen | Mausradtaste gedrückt halten und ziehen |
| Um eine Stelle drehen | Mit der Mausradtaste auf das Modell **klicken** (magenta), dann ziehen |
| Verschieben | Strg + Mausradtaste ziehen |
| Zoomen (ziehen) | Umschalt + Mausradtaste ziehen |
| Rollen (um die Blickachse) | Alt + Mausradtaste ziehen |
| Heranzoomen | Mausrad zu dir hin: die Stelle unter dem Zeiger rückt zur Bildmitte |
| Herauszoomen | Mausrad von dir weg: um die Bildmitte |
| Ganzes Modell zeigen | Doppelklick Mausradtaste |
| Fläche wählen | Linksklick (die linke Taste dreht nicht) |
| Quader eines lokalen Netzes ändern | Griff mit der linken Taste ziehen, siehe [Netz](netz.md) |
| Werte am Punkt (Ergebnisse) | Doppelklick links |
| Menü | Rechtsklick |

**Worum gedreht wird:** Ist das ganze Modell im Bild, um die Modellmitte. Ragt
es über den Rand (nah herangezoomt), um die sichtbare Stelle unter dem Zeiger.
Sie ist beim Drehen magenta markiert. So fliegt das Modell nie aus dem Bild.

## Mausgesten

Rechte Maustaste gedrückt halten und ziehen: Um den Zeiger erscheint ein Ring.
Wer in eine Richtung über den Ring hinauszieht, wählt **Oben**, **Rechts**,
**Unten** oder **Links**. Loslassen vorher bricht ab.

## Tastatur

Die Tasten wirken, wenn die Grafik zuletzt angeklickt wurde.

| Taste | Wirkung |
|---|---|
| Pfeiltasten | um 15° drehen |
| Umschalt + Pfeile | um 90° drehen |
| Alt + Pfeil links/rechts | rollen |
| Strg + Pfeile | verschieben |
| F | ganzes Modell zeigen |
| Z / Umschalt + Z | heraus- / heranzoomen |
| Strg + 1 … 7 | Vorne, Hinten, Links, Rechts, Oben, Unten, Isometrisch |
| Strg + 8 | Normal auf die gewählte Fläche |
| Strg + Umschalt + Z | vorherige Ansicht |
| Leertaste | Menü mit allen Ansichten |

## Das Achsenkreuz unten links

Ein Klick auf einen Pfeil blickt entlang dieser Achse, ein zweiter Klick von der
anderen Seite. **Umschalt** + Klick dreht 90° um die Achse, **Alt** + Klick 15°,
mit **Strg** zusätzlich andersherum.

## Die Symbolleiste in der Grafik

Oben in der Grafik, von links nach rechts:

| Symbol | Wirkung |
|---|---|
| **Einpassen** | ganzes Modell zeigen, Blickrichtung bleibt |
| **Ausschnitt vergrößern** | mit der linken Taste ein Rechteck aufziehen (Esc bricht ab) |
| **Vorherige Ansicht** | letztes Drehen oder Zoomen zurücknehmen |
| **Iso, Vorne, Oben, Rechts** | Standardansichten |
| **Schnittansicht** | Modell aufschneiden, siehe unten |
| **Modellkanten** | ein- oder ausblenden |
| **Fahnen** | Werte der Randbedingungen am Modell. Die im Baum gewählte ist gelb |
| **Modell** | Umriss des Modells im Ergebnis ein- oder ausblenden |
| **Darstellung einstellen** | Regler für Lage, Größe und Färbung auf- und zuklappen |
| **Bild speichern** | aktuelle Ansicht als PNG |
| **Für Bericht festhalten** | aktuelle Ansicht mit in den [Bericht](bericht.md) nehmen |

Je nach Ansicht sind nur die passenden Symbole sichtbar.

## Tipps

- Wie in SolidWorks ist **Y oben**. Modelle, die mit Z nach oben konstruiert
  sind, stehen mit **Extras → Maussteuerung ausprobieren → Im Bild oben: Z**
  aufrecht. Dort lässt sich auch die Perspektive einschalten.
- **Extras → Einstellungen → Maussteuerung** stellt auf die
  VTK-Standardsteuerung um.
- Bleibt die 3D-Ansicht leer (ältere Grafikkarten, Remote-Desktop):
  **Extras → Einstellungen → 3D-Ansicht: „Bild“**.
- **„Für Bericht festhalten“** in der Symbolleiste speichert genau das, was du
  gerade siehst, als Bild für den [Bericht](bericht.md).

## Schnitt und Flächenwahl

In der Geometrieansicht öffnet das Symbol **Schnittansicht** die Leiste mit
den Reglern. Sie gilt für ein einzelnes Fluid genauso wie für Baugruppen.

1. **Schnittansicht** einschalten, die Ebene wählen (⟂ x, y oder z) und mit **Lage**
   verschieben. **Seite wechseln** zeigt die andere Hälfte.
2. Innere Flächen wie Rippen, Kanalwände oder Kontakte werden sichtbar.
3. **Klick** auf eine Fläche markiert sie gelb und zeigt, was sie ist,
   bei Baugruppen mit den passenden Befehlen, siehe
   [Flächen wählen](flaechen_baugruppe.md).
