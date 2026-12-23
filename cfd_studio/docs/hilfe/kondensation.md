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

## Grenzen

Wärme- und Stoffübergang werden nach Chilton-Colburn gerechnet. Der
Dampfgehalt im Gas wird nicht abgereichert, das Kondensat fällt eher etwas
zu hoch aus.

## Kondensation mit OpenFOAM

OpenFOAM `chtMultiRegionSimpleFoam` kennt keine Wandkondensation. Ist **Kondensation rechnen** an und
als Löser **OpenFOAM** gewählt, geht CFD Studio so vor:

1. Ein Vorlauf mit dem **CFD-Studio-Löser** rechnet Kondensatmenge und Verdampfungswärme je Wandfläche.
2. OpenFOAM bekommt diese Wärme als **Wärmequellen** in den an die Gasseite grenzenden Festkörperzellen
   (gebündelt zu höchstens 40 Zonen je Festkörper), dazu die Startwerte aus dem Vorlauf.
3. In der Zusammenfassung gibt das Gas die Verdampfungswärme zusätzlich ab, die Energiebilanz schließt
   damit wie beim eigenen Löser. Kondensatmenge und Fläche stammen aus dem Vorlauf.

Die Verdampfungswärme ist dabei fest vorgegeben, sie reagiert nicht auf die Wandtemperatur, die OpenFOAM
selbst ausrechnet. Für Kondensatmenge und Wärmeleistung ist der Fehler klein, solange beide Löser
ähnliche Wandtemperaturen liefern.

**Reines Wasser/Dampf** (Dampfkondensator, Verdampfer) mit einem echten Zweiphasen-Löser ist noch nicht
eingebaut. Der OpenFOAM-Löser `chtMultiRegionTwoPhaseEulerFoam` kennt nur Gase als reinen Stoff und
passt für Abgas mit CO₂/N₂ nicht.
