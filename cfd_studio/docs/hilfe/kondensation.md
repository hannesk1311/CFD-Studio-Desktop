# Taupunkt und Kondensation

**Wozu:** Abgas enthält Wasserdampf. An Wänden unter dem **Taupunkt**
kondensiert er. Das gibt zusätzliche Wärme (Brennwertnutzen), aber auch
Kondensat, das abgeführt werden muss.

## So geht's

1. Beim Abgas einen **Brennstoff** und die **Luftzahl λ** angeben, siehe
   [Fluide](fluide_baugruppe.md). Daraus folgt der Taupunkt, bei Erdgas mit
   λ = 1,0 etwa 59 °C.
2. Ohne weitere Einstellung zeigen die Ergebnisse die **Wandfläche unter dem
   Taupunkt**. Die Darstellung **Taupunkt** färbt sie blau.
3. Mit **Rechensteuerung → Kondensation rechnen** berechnet CFD Studio
   zusätzlich:
   - die Kondensatmenge (kg/h)
   - die frei werdende Verdampfungswärme

   Beides steht im Abschnitt *Kondensation*.

## CFD-Studio-Löser

Wärme- und Stoffübergang werden nach Chilton-Colburn gerechnet. Der
Dampfgehalt im Gas wird nicht abgereichert, das Kondensat fällt eher etwas
zu hoch aus.

## Kondensation mit OpenFOAM

OpenFOAM `chtMultiRegionSimpleFoam` kennt von sich aus keine Wandkondensation. CFD Studio bringt dafür eine
eigene kleine Bibliothek mit. Sie rechnet im selben Lauf:

- den Transport des Wasserdampfs im Gas, der Dampfgehalt nimmt also entlang des Wegs ab,
- an jeder Gaswand mit Festkörper dahinter den Kondensatstrom aus dem örtlichen Wärmeübergang
  (Lewis-Analogie) und der Sättigung bei der Wandtemperatur,
- den entsprechenden Entzug von Dampfmasse an der Wand,
- die Verdampfungswärme, die in den Festkörper geht (nicht ins Gas).

Der CFD-Studio-Löser rechnet dabei nicht mit. Startwerte kommen aus einem früheren OpenFOAM-Lauf oder aus einem
kurzen Vorlauf, in dem OpenFOAM nur die Strömung rechnet. Sobald die Strömung steht, folgen die Temperaturen schneller.
Der Lauf endet erst, wenn auch die Wärmebilanz von Kühlseite und Bauteilen aufgeht.

### Voraussetzungen

- **OpenFOAM direkt unter Windows** (v2606): Die Bibliothek liegt fertig bei, es ist nichts weiter nötig.
  Stand der Prüfung: In zwei von fünf Vergleichsfällen stimmen die Ergebnisse mit denen aus WSL2 überein, die
  übrigen drei sind noch nicht zu Ende gerechnet. Wichtige Ergebnisse deshalb mit WSL2 gegenrechnen.
- **OpenFOAM in WSL2 oder Linux** (openfoam.com) mit Compiler: `wmake`, `g++`, `make`. Die Bibliothek wird beim ersten
  Lauf übersetzt und danach wiederverwendet. Fehlt etwas, nennt die Meldung den Befehl zum Nachinstallieren;
  auch **Extras → Systemprüfung** zeigt es an.
- Ein Gas mit Wasserdampf (Brennstoff oder Wasserdampfanteil), Durchfluss-Einlass und Druck-Auslass.
- Keine reibungsfreien oder bewegten Gaswände, keine periodischen Ränder im Gas.

### Einstellungen

Kondensation ist in neuen Projekten, Vorlagen und Beispielen **ausgeschaltet** und wird nur gerechnet, wenn du sie
einschaltest. Gespeicherte Projekte behalten ihre Einstellung.

| Feld | Bedeutung | Standard |
|---|---|---|
| Kondensation ab Iteration | bis hierher wird trocken eingeschwungen | 500 |
| Rampe (Iterationen) | über so viele Iterationen wird die Kondensation eingeblendet | 200 |

Die **Iterationen** müssen mindestens Beginn + Rampe + 300 betragen.

### Ergebnis

Im Abschnitt *Kondensation* stehen Kondensatmenge, Kondensationswärme, Wasserdampf am Austritt, Fehler der
Wasser- und Energiebilanz und ob die Werte **eingeschwungen** sind. Steht dort NEIN, mehr Iterationen rechnen.
Wird eine Temperatur unphysikalisch, bricht die Rechnung von selbst ab.

### Grenzen

Nicht abgebildet sind **Filmdicke** und Filmwiderstand, **Abtropfen** und **Ablauf** des Kondensats,
Wiederverdampfung, Nebel im Gasraum und Eis. An Gaswänden ohne Festkörper wird nicht kondensiert. Die größte
Unsicherheit ist der örtliche Wärmeübergang auf Netzen ohne Grenzschichtzellen (Wandfunktionen): Er bestimmt
die Kondensatmenge fast direkt. Das Modell ist noch nicht gegen Messwerte geprüft.

**Reines Wasser/Dampf** (Dampfkondensator, Verdampfer) mit einem echten Zweiphasen-Löser ist nicht
eingebaut.
