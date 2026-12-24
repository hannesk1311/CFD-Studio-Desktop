# Netz (Baugruppe)

**Wozu:** Fluide und Festkörper werden gemeinsam vernetzt. Jede Zelle gehört
genau einem Bereich.

## So geht's

1. Im Analysebaum **Netz** wählen.
2. **Grundzelle** (mm): Größe der Zellen im freien Raum. Der Vorschlag
   ergibt etwa 40 Zellen über die Breite.
3. **Stufe**: Verfeinerung an allen Flächen. Die Zelle an der Wand ist
   Grundzelle / 2^Stufe.
4. **Streckung längs**: Bei langen geraden Kanälen 2 bis 4. Das spart Zellen.
5. **Grenzschichtzellen** (z. B. 3): dünne Zellen an den Fluidwänden für
   einen genaueren Wärmeübergang. Die Netztabelle zeigt, auf wie viel
   Prozent der Wand sie entstanden sind.
6. Unter den Einstellungen steht schon **vor dem Vernetzen** die
   **geschätzte Netzgröße**, also Zellzahl ±20 % und Arbeitsspeicher. Sie
   ändert sich sofort mit Grundzelle, Stufe, Streckung und
   Grenzschichtzellen. So lässt sich die Grundzelle passend wählen.
7. **Netz erzeugen** (F6). Reicht der Speicher nicht, warnt CFD Studio.
   Unten rechts zeigen ein **Fortschrittsbalken** und die **Restzeit** die
   Schritte: Hintergrundnetz, Verfeinern und Anpassen, Bereiche,
   Grenzschichtzellen.
8. Die **Netztabelle** zeigt je Bereich Zellzahl und Qualität
   (Nichtorthogonalität unter 65°, Schiefe unter 4).
9. **Netz anzeigen** (Rechtsklick oder Doppelklick auf *Netz*): Längs- oder
   Querschnitt mit Zellkanten.

**Basisnetz anzeigen** (Menü *Ansicht* oder Rechtsklick auf den Projektnamen)
zeigt schon **vor** dem Vernetzen das Hintergrundgitter aus Grundzelle und
Streckung: die Außenkanten und drei Schnittebenen. Bei sehr feinen Gittern
wird nur jede n-te Linie gezeichnet.

## Lokale Netze (wie in SolidWorks Flow)

Bestimmte Bauteile oder einen Raumbereich feiner vernetzen, ohne das ganze
Netz zu verfeinern, z. B. Kappe, dünne Hülsen oder Rippen:

1. **Rechtsklick auf ein Bauteil** im Baum → **Lokales Netz für dieses
   Bauteil …**, oder **Einfügen → Lokales Netz …**. Ist in der Grafik ein
   Bauteil gelb markiert, ist es schon ausgewählt. Links öffnet sich die
   Eigenschaftenseite **Lokales Netz**.
2. **Auswahl:** **Bauteile** anhaken oder in der Grafik doppelt anklicken,
   oder **Quader** wählen (Raumbereich in mm; **Hüllquader** setzt ihn um die
   Bauteile). Den Quader kannst du in der Grafik an seinen Griffen
   [mit der Maus ziehen und verschieben](netz.md). Zylinder und Kugel kann der Vernetzer der Baugruppe nicht.
3. **Zellenverfeinerung** mit Reglern von **Stufe 0 bis 9**. Jede Stufe
   halbiert die Zellgröße; sie steht unter dem Regler:

| Regler | Wirkung |
|---|---|
| Fluidzellen (+ Abstand) | Fluid um die Bauteile im angegebenen Abstand feiner |
| Festkörperzellen | Zellen im Inneren der Bauteile feiner (dünne Wände!) |
| Fluid-Festkörper-Grenze | Zellen an den Flächen der Bauteile feiner (Wärmeübergang) |

   Beim Quader gibt es einen Regler für alle Zellen darin.
4. **Kanäle (enge Spalte):** Mindestzahl Zellen über die Spaltweite (z. B. 4)
   und die höchste Stufe. Spalte zwischen Rippen werden so automatisch
   aufgelöst.
5. **✓** übernimmt, **✗** nimmt alle Änderungen zurück (auch ein neu
   eingefügtes Netz). Die **geschätzte Netzgröße** rechnet die lokalen Netze
   mit ein. Im Baum stehen sie unter *Netz*; ein Klick öffnet die Seite
   wieder. Hohe Stufen erzeugen sehr viele Zellen.

Bekommt ein sehr dünnes Bauteil gar keine Zellen, meldet CFD Studio das
und rechnet ohne es weiter. Ein lokales Netz mit Festkörperzellen-Stufe 3
bis 4 löst es dann auf.

## Inselprüfung

Ist eine Bauteilwand dünner als etwa 2 Zellen, kann sie im Netz
wegfallen. Ein Teil des Bauteils hängt dann frei im Fluid, eine **Insel**,
z. B. eine dünnwandige Kappe. Die Netztabelle meldet das. Abhilfe:
feiner vernetzen. Sonst koppelt CFD Studio die Insel über die
CAD-Kontaktfläche an, siehe [Rechensteuerung](rechensteuerung_baugruppe.md).

## Tipps

- In jedem Spalt mindestens 3, besser 5 Zellen.
- Ob das Netz fein genug ist: [Netzstudie](netzstudie_baugruppe.md).

## Parallel vernetzen

Mit mehr als einem Prozess (Rechensteuerung → „Prozesse (Kerne)“) vernetzt CFD Studio ab etwa
300 000 Zellen parallel. Das Netz ist dasselbe wie mit einem Prozess, bei großen Baugruppen aber gut doppelt so
schnell. Mehr Prozesse, als der Rechner physische Kerne hat, lässt das Programm nicht zu.

## Abgetrennte Bauteile

Meldet die Vernetzung „Zellen ohne Festkörperverbindung“, erscheint auf der Netz-Seite der Knopf
**„Vorschlag gegen abgetrennte Bauteile übernehmen“**. Er legt für diese Bauteile ein lokales Netz an
(Festkörperzellen und Flächen zwei Stufen feiner). Danach neu vernetzen. Meist verschwindet die
Insel damit.
