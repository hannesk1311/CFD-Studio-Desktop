# Netz (Strömung eines Fluids)

**Wozu:** Der Raum wird in kleine Zellen geteilt, in denen OpenFOAM rechnet.
Feiner heißt genauer, aber langsamer.

## So geht's

1. Im Analysebaum **Netz** wählen.
2. **Globales Netz → Netzstufe**: für den ersten Versuch 2, für belastbare
   Ergebnisse 3–4. Die **Grundzellgröße** ergibt sich daraus und steht
   daneben.
3. **Grenzschichtlagen** (z. B. 3) mit **Wachstumsfaktor** 1,2: dünne
   Zellen an der Wand, wichtig für Druckverlust und Wärmeübergang.
4. **Engstellen automatisch auflösen**: Enge Kanäle und Spalte bekommen
   mindestens so viele Zellen wie unter **Zellen über Spaltweite** steht
   (3 bis 5).
5. **Lokale Netze**: Rechtsklick auf *Netz* → lokales Netz einfügen. Auf der
   Eigenschaftenseite **Flächen**, **Quader**, **Zylinder** oder **Kugel**
   wählen und die **Verfeinerungsstufe** (1 bis 6) am Regler einstellen, z. B.
   an einem Ventil oder Abzweig. Flächen lassen sich in der Grafik doppelt
   anklicken. Den Quader kannst du in der Grafik mit der Maus ziehen, siehe
   unten. **✓** übernimmt, **✗** nimmt zurück.
6. **Basisnetz anzeigen** (Menü *Ansicht*) zeigt vorab das Hintergrundgitter
   in Grundzellgröße.
7. **Netz erzeugen** (F6). Unten rechts laufen Fortschrittsbalken und
   Restzeit mit. Zellzahl und Netzqualität stehen danach im Protokoll.

## Quader mit der Maus ziehen

Ist die Eigenschaftenseite eines Quaders offen, hat er in der Grafik Griffe,
wie in SolidWorks:

| Griff | Wirkung |
|---|---|
| Orange Pfeile an den sechs Flächen | Größe: nur diese Fläche wandert |
| Kugel in der Mitte | ganzen Quader frei in der Bildebene verschieben |
| Rot, grün, blau in der Mitte | ganzen Quader entlang x, y oder z verschieben |

- Mit der **linken** Maustaste ziehen. Der Griff unter dem Zeiger wird gelb.
- Die Zahlenfelder laufen mit. Umgekehrt springt der Quader nach, wenn du
  Werte eintippst. Beide rechnen in mm.
- Je näher herangezoomt, desto feiner die Schritte.
- **Esc** beim Ziehen setzt den Quader zurück an die alte Stelle.
- Der Quader kann nicht umstülpen: Eine Fläche bleibt vor der
  gegenüberliegenden stehen.
- Neben den Griffen dreht und zoomt die Maus wie immer. Pfeile, die genau
  zum Betrachter zeigen, sind ausgeblendet: Ansicht etwas drehen. Fehlen die
  Achspfeile in der Mitte, ist der Quader im Bild zu klein: heranzoomen.
- Solange die Seite offen ist, sind die Fahnen am Modell ausgeblendet, damit
  sie die Griffe nicht verdecken.

Steht die 3D-Ansicht auf „Bild“, gibt es keine Griffe, nur die Zahlenfelder.

## Tipps

- Erst grob rechnen, dann feiner. Ob das Netz fein genug ist, zeigt die
  [Netzstudie](netzstudie.md).
- Bei Änderungen am Netz erscheint „Netz veraltet“. Dann vor der Rechnung
  neu vernetzen.
