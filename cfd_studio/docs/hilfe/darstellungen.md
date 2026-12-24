# Darstellungen: Schnitte, Oberflächen, Stromlinien

**Wozu:** Ergebnisse in 3D sichtbar machen, wie in SolidWorks Flow.

## So geht's

1. Im Analysebaum unter **Ergebnisse** einen Eintrag rechtsklicken:
   *Schnittdarstellungen*, *Oberflächendarstellungen*, *Isoflächen* oder
   *Stromlinien* → „… einfügen“. Das geht auch über die
   Befehlsleiste, Knopf **Einfügen**.
2. In den **Eigenschaften** einstellen, was gezeigt wird. Die Grafik ändert
   sich sofort. **✓** behält die Änderungen, **✗** nimmt sie zurück.
3. Das Häkchen am Eintrag blendet die Darstellung ein oder aus. Mehrere
   Darstellungen erscheinen gleichzeitig.
4. **Doppelklick** in die Grafik zeigt die Werte an diesem Punkt. Die
   durchscheinende Modellhülle stört dabei nicht, es gilt die Stelle auf dem
   Schnitt oder der Oberfläche dahinter.

Solange ein Ergebnis zu sehen ist, steht oben links in der Grafik
**Iteration = …**: bei welcher Iteration der Rechnung die gezeigten Werte
entstanden sind. Rechnen mehrere Fluide verschieden lang, zählt die größte
Zahl; die Werte je Fluid zeigt der Tooltip.

## Aufbau der Seite

Die Gruppen heißen und stehen wie in SolidWorks Flow. Jede Gruppe lässt sich
mit ihrer Titelzeile auf- und zuklappen; **Optionen** und
**Bereichsausschnitt** sind zunächst zu.

| Darstellung | Gruppen |
|---|---|
| Schnitt | Auswahl, Anzeige, Konturen, Isolinien, Vektoren, Stromlinien, Optionen, Bereichsausschnitt |
| Oberfläche | Auswahl, Anzeige, Konturen, Isolinien, Vektoren, Stromlinien, Optionen, Bereichsausschnitt |
| Stromlinien | Startpunkte, Erscheinungsbild, Zwangsbedingungen, Bereichsausschnitt |
| Isofläche | Auswahl, Darstellung |

**Isolinien**, **Vektoren** und **Stromlinien** erscheinen, sobald sie unter
**Anzeige** eingeschaltet sind.

## Anzeige: Konturen, Isolinien, Vektoren, Stromlinien, Vernetzung

Alles lässt sich frei kombinieren:

| Knopf | Zeigt |
|---|---|
| **Konturen** | farbige Flächen |
| **Isolinien** | Linien gleichen Werts; über Konturen schwarz, sonst farbig |
| **Vektoren** | Pfeile der Geschwindigkeit in der Schnittebene oder an der Oberfläche (nur in Fluiden) |
| **Stromlinien** | Linien der Strömung in der Schnittebene oder an der Oberfläche (nur in Fluiden) |
| **Vernetzung** | die Zellen des Rechennetzes in dieser Fläche |

- **Isolinien → Anzahl:** Die Linien verteilen sich gleichmäßig über die
  Farbskala und gelten für alle Bereiche.
- **Vektoren → Abstand:** Abstand der Pfeile in mm. Bei sehr kleinen Werten
  begrenzt das Programm die Zahl der Pfeile.
- **Vektoren → Länge ab / bis:** Pfeile über „bis“ sind so lang wie bei „bis“,
  Pfeile unter „ab“ so lang wie bei „ab“. Mit einem kleinen „bis“ werden
  langsame Zonen sichtbar.
- **Stromlinien → Anzahl:** ungefähre Zahl der Linien auf der Ebene oder den
  Flächen.
- **Oberflächen:** Auf der Wand selbst steht das Fluid. Vektoren und
  Stromlinien zeigen deshalb die Strömung der Netzzellen direkt daneben, ohne
  den Anteil senkrecht zur Wand; an Ein- und Auslässen die volle
  Geschwindigkeit. Mit **Alle Flächen** verdecken die äußeren Flächen die
  inneren: Zum Ansehen die Fläche ankreuzen oder einen **Bereichsausschnitt**
  setzen.

## Konturen: Größe und Farbstufen

- **Größe:** Geschwindigkeit (Betrag oder Anteil in X, Y, Z), Wirbelstärke,
  Relativ-, Absolut- und Totaldruck, Temperatur und weitere Größen, soweit das
  Ergebnis sie enthält. Auf Oberflächen stehen nur Größen zur Wahl, die auf
  der Wand vorliegen; an der Wand ist die Geschwindigkeit null.
- **Farbstufen:** Zahl der Stufen, mit Feld oder Schieber. Neue Darstellungen
  beginnen mit 20; „stufenlos“ (0) gibt einen weichen Verlauf.
- **Eigene Farbskala je Fluid:** Jedes Fluid bekommt eine eigene Skala mit
  eigenem Farbverlauf. So wird auch die kleine Erwärmung des Wassers neben
  heißem Abgas sichtbar. Festkörper teilen sich die Skala mit dem Fluid, dessen
  Werte am weitesten auseinanderliegen. Bei neuen Darstellungen ist das an, in
  alten Projekten bleibt es aus.
- **Feste Farbskala:** kleinster und größter Wert von Hand, z. B. um zwei
  Läufe zu vergleichen. Mit eigenen Skalen gilt sie für alle Fluide der
  Darstellung; eine einzelne Skala stellst du per Rechtsklick auf sie ein.
- **Farbverläufe:** Temperatur „inferno“ (dunkel → gelb), Strömungsgrößen
  „turbo“ (blau → rot), weitere Fluide „viridis“. Andere, auch der bisherige
  Verlauf „solidworks“, per Rechtsklick auf die Farbskala.

## Schnitt: eigener Schnitt je Fluidbereich

Unter **Auswahl → Bereich** zeigt ein Schnitt nur ein Fluid oder einen
Festkörper statt aller Bereiche. Mit einem Schnitt je Bereich bekommt jedes
Fluid seine eigene Ebene, Größe und Farbskala, z. B. das Abgas mit der
Geschwindigkeit in der Mitte und das Wasser mit der Temperatur weiter außen.

## Schnitt: Lage der Ebene

Die beiden Symbole oben wählen, worauf der Schnitt liegt: auf einer **Ebene**
oder auf einer **Fläche** des Modells.

- **Ebene:** Längsschnitt, quer zur Strömung, **Ebene vorne** (XY), **Ebene
  oben** (XZ) oder **Ebene rechts** (YZ).
- **Versatz** und der Schieber darunter verschieben die Ebene, in mm in den
  Koordinaten des Modells. Beim Längsschnitt heißt das Feld **Koordinate**;
  **Quer zur Strömung** wird über die **Lage** in Prozent entlang des
  Strömungswegs verschoben.
- **Fläche:** eine ebene Fläche in der Grafik anklicken; der Schnitt liegt auf
  ihr, **Versatz** schiebt ihn von dort ins Gebiet. **Esc** bricht das
  Anklicken ab.
- **Ebene ziehen** (Symbolleiste der Grafik): An jedem Schnitt erscheint ein
  Pfeil, den man mit der Maus verschiebt.

## Schnitt: 3D-Profil

Unter **Konturen** wölbt **3D-Profil** die Ebene um die dargestellte Größe:
beim kleinsten Wert der Farbskala liegt sie in der Ebene, beim größten steht
sie um die **Höhe** senkrecht darüber („automatisch“ = 10 % der
Modellgröße). Das ist nur eine Darstellung: Die Sonde liest die Werte an der
Stelle der ebenen Fläche ab.

## Oberfläche: nur bestimmte Flächen

Eine Oberflächendarstellung zeigt zuerst alle Wände. Ohne das Häkchen **Alle
Flächen verwenden** erscheint eine Liste, und nur die angekreuzten Flächen
werden gefärbt. Auch Ein- und Auslässe sind wählbar. Ein **Doppelklick in der
Grafik** wählt die Fläche unter dem Mauszeiger an oder ab. Das geht auch auf
der durchscheinenden Modellhülle und ebenso beim Oberflächenparameter.

## Stromlinien: Startpunkte, Aussehen, Grenzen

**Startpunkte**

Die drei Symbole wählen, wo die Linien beginnen:

- **Auf Flächen:** **Ab Einlass** startet am Einlass. Ohne das Häkchen wählst
  du die Startflächen in der Liste oder per Doppelklick in der Grafik.
- **An Koordinaten:** x, y, z in mm eingeben und **Hinzufügen**, oder per
  Doppelklick in der Grafik die angeklickte Stelle übernehmen. Ein Punkt auf
  einer Wand rückt in die Netzzelle daneben, ein Punkt außerhalb des Fluids
  entfällt.
- **Entlang einer Linie:** **Anfang** und **Ende** in mm, oder abwechselnd per
  Doppelklick in der Grafik.

Wie viele Punkte entstehen:

- **Anzahl:** Zahl der Startpunkte.
- **Abstand:** Punktabstand in mm statt der Anzahl; „nach Anzahl“ (0) schaltet
  zurück.
- **Netzbasierte Punkterstellung** (nur auf Flächen): eine Linie je Netzfläche
  der Startflächen, höchstens 2000.

**Erscheinungsbild**

- **Zeichnen als:** Rohre, Linien, Linien mit Pfeilen, Bänder, Kugeln, Pfeile
  oder flache Pfeile. Linien sind bei vielen Bahnen am übersichtlichsten.
- **Breite:** Dicke der Rohre und Kugeln, Breite der Bänder und Pfeile in mm;
  „automatisch“ (0) richtet sich nach der Größe des Modells.
- **Pfeile in Strömungsrichtung:** setzt Pfeilspitzen auf Rohre oder Bänder.
- **Farbe:** nach der Größe darunter oder einheitlich.
- **Deckkraft:** macht die Linien durchscheinend.

**Zwangsbedingungen**

- **Richtung** (Symbole: vor und zurück, vorwärts, rückwärts): „Rückwärts“ ab
  dem Auslass zeigt, woher die Strömung dort kommt. „Vor und zurück“ zeigt den
  ganzen Weg durch die Startpunkte. Ab Einlass folgen die Linien immer der
  Strömung; dann gibt es keine Wahl.
- **Höchstlänge:** jede Linie endet nach dieser Länge.
- **Höchstzeit:** jede Linie endet nach dieser Laufzeit ab ihrem Start.

**Bahnen als CSV exportieren …** speichert die Punkte aller Linien mit den
Werten dort.

## Bereichsausschnitt

Für Schnitte, Oberflächen und Stromlinien: **X max, X min, Y max, Y min,
Z max, Z min** in mm begrenzen, was von der Darstellung zu sehen ist. So
bleibt z. B. nur die hintere Hälfte oder die Umgebung eines Bogens stehen.
**Ausschnitt zurücksetzen** zeigt wieder alles. Der Ausschnitt ändert nur das
Bild; Ergebnisparameter, Partikelstudie und der CSV-Export rechnen weiter mit
dem ganzen Modell.

## Isofläche: zweiter Wert und Farbe

- **Zweiter Wert** zeichnet eine zweite Fläche, z. B. 60 °C und 90 °C.
- **Farbe nach** färbt die Fläche nach einer anderen Größe: Fläche gleicher
  Temperatur, gefärbt nach der Geschwindigkeit. Die Farbskala gehört dann zu
  dieser zweiten Größe.
- **Als Gitter zeichnen** lässt sehen, was dahinter liegt.

## Werkzeuge in der Grafik

- **Sonde:** zeigt die Werte unter dem Mauszeiger. Ein Klick heftet sie an;
  **Angeheftete Werte löschen** entfernt sie wieder.
- **Min/Max:** markiert die Stellen mit dem kleinsten und größten Wert der
  gezeigten Größen.
- **Transparenz:** Schieber für die Durchsichtigkeit der Modellhülle.

## Netz, Partikelstudie, Export

Unter **Ergebnisse** im Analysebaum:

- **Netz:** zeigt das Rechennetz.
- **Partikelstudie:** verfolgt masselose Teilchen ab dem Einlass oder ab den
  Startpunkten einer Stromlinien-Darstellung (bei Startpunkten an Koordinaten
  je ein Teilchen pro Punkt). Die Tabelle nennt je Teilchen
  Weglänge, Verweilzeit und Verbleib und lässt sich als CSV oder Excel
  speichern. Hat die Rechnung Partikel mit Trägheit verfolgt, steht deren
  Ergebnis darunter.
- **Export:** *Ergebnisse als Excel* (Kennwerte, Prüfungen,
  Ergebnisparameter) und *Bild der Ansicht*. Für Excel braucht es das Paket
  `openpyxl`; die Aktualisierung installiert es mit.

## Zahlen statt Bilder

Zahlen, z. B. Mittelwerte auf einer Fläche oder ein Verlauf
entlang einer Linie, liefern die [Ergebnisparameter](ergebnisparameter.md).

## Tipps

- **Stromlinien** zeigen Wirbel und tote Ecken am besten.
- Gute Ansichten mit **„Für Bericht festhalten“** speichern, siehe
  [Bericht](bericht.md).

## Größe an der Farbskala wechseln

Ein Klick auf den **Titel der Farbskala** (mit ▾) öffnet die Liste der
Größen. Die Wahl gilt für alle sichtbaren Darstellungen, die bisher dieselbe
Größe zeigen.

Sind mehrere Größen zu sehen, z. B. ein Schnitt mit der Temperatur und
Stromlinien mit der Geschwindigkeit, hat jede ihre eigene Farbskala mit
eigenen Einstellungen. Gespeicherte Bilder und Bilder für den Bericht
enthalten die Farbskalen ebenfalls.

## Farbskala verschieben und einstellen

Die Farbskala lässt sich mit der linken Maustaste an eine andere Stelle in
der Grafik ziehen. Rechtsklick auf die Skala öffnet die Einstellungen:
Farbverlauf (auch umgekehrt), **Logarithmisch**, **Waagerecht**, Wertebereich
von/bis oder automatisch, Anzahl der Marken, Zahlenformat und Titel.
„Position zurücksetzen“ stellt den Ort wieder her. Die Einstellungen gelten
für die gezeigte Größe. Sie werden je Größe gemerkt: Wer von der Temperatur
zur Geschwindigkeit und zurück wechselt, hat wieder die eingestellte
Temperaturskala. Sie wirken auf die Darstellung und auf Bilder, die du für den
Bericht festhältst.

Bei Baugruppen stehen **Min** und **Max** der Farbskala auch direkt links unter
**Ergebnis** („Farbskala Temperatur“). Wert eingeben und mit Enter übernehmen;
**Automatisch** nimmt wieder den kleinsten und größten Wert des Ergebnisses.
Werte außerhalb des Bereichs erscheinen in der Farbe des jeweiligen Endes. Die
Felder gelten für die erste gezeigte Skala, weitere stellst du per Rechtsklick
auf sie ein. **Eigene Farbskala je Fluid** schaltet zwischen einer Skala je
Fluid und einer gemeinsamen um. Die
feste Skala bleibt beim Wechsel von Lauf und Darstellung (Schnitt,
Stromlinien, Festkörperoberflächen) erhalten – praktisch, um Läufe mit
derselben Skala zu vergleichen.
