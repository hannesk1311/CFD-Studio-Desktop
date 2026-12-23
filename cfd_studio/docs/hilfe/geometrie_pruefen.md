# Geometrie prüfen, Deckel erstellen, Leckage suchen

**Wozu:** Vor dem Rechnen muss das Modell dicht sein: Jede Öffnung braucht
einen Deckel. Hier siehst du, ob das so ist, ergänzt fehlende Deckel und
findest Löcher. **Geometrie prüfen** steht in der Befehlsleiste, **Deckel
erstellen** und **Leckage suchen** dort unter **Werkzeuge**. Alle drei stehen
auch im Menü **Projekt** und im Rechtsklick auf **Geometrie**.

## Geometrie prüfen

1. In der Liste **Bauteile** den Haken bei Teilen wegnehmen, die nicht
   mitgerechnet werden. Ihr Raum wird Fluid. In der Grafik erscheinen sie
   durchscheinend.
2. Bei Bedarf **Halbmodell** wählen.
3. **Prüfen** drücken. Das Ergebnis nennt Fluidvolumen, Öffnungen,
   Festkörpervolumen, ausgeschlossene Hohlräume und Deckel.
4. **Fluidvolumen anzeigen** färbt die Strömungsräume und macht die
   Bauteile durchscheinend.

Fluide, Werkstoffe, Randbedingungen und Ziele bleiben beim erneuten Prüfen
erhalten. Was es nicht mehr gibt, steht im Protokoll. Netz und Läufe gehören
zum alten Modell: Danach das Netz neu erzeugen.

Ist das Modell offen, steht der Grund auf der Seite und das Modell bleibt
sichtbar. Dann helfen die nächsten beiden Schritte.

## Deckel erstellen

1. **Öffnungen vorschlagen** findet die großen offenen Rohrenden. Oder die
   ebene Stirnfläche rund um eine Öffnung in der Grafik anklicken.
2. Namen per Doppelklick ändern, z. B. „Abgas ein“. So heißt später die
   Öffnung bei Einlass und Auslass.
3. Die **Dicke** ist automatisch 5 % des Durchmessers (1 bis 10 mm) oder
   selbst gewählt. Sie ändert die Rechnung nicht.
4. **✓** übernimmt die Deckel und prüft neu, **✗** verwirft sie.

Runde und eckige Öffnungen gehen. Die Fläche um die Öffnung muss eben sein.
Die Deckel stehen im Projekt, die CAD-Datei bleibt unverändert. Nach dem
Import einer anderen CAD-Datei sind sie weg.

## Leckage suchen

1. **Fläche innen**: eine Wand anklicken, die das Fluid berührt. Mit
   **Schnitt** über der Grafik kommst du an Innenflächen.
2. **Fläche außen** ist freiwillig. Ohne Angabe sucht CFD Studio den Weg bis
   zur Außenluft.
3. **Suchen**. Der rote Weg zeigt, wo das Fluid entweicht, die Kugel die
   engste Stelle.

Die Suche arbeitet mit Würfeln. Ihre Größe steht als **Prüfgenauigkeit** im
Ergebnis. Spalte unter etwa zwei Würfeln findet sie nicht. „Kein Weg
gefunden“ gilt also nur bis zu dieser Größe; **Fein** sucht genauer. Offene
Rohrenden und deine Deckel gelten als geschlossen.

**Weiter:** [Baugruppe importieren](baugruppe_import.md), [Fluide und Randbedingungen](fluide_baugruppe.md)
