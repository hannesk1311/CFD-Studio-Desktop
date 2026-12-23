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
   anklicken. **✓** übernimmt, **✗** nimmt zurück.
6. **Basisnetz anzeigen** (Menü *Ansicht*) zeigt vorab das Hintergrundgitter
   in Grundzellgröße.
7. **Netz erzeugen** (F6). Unten rechts laufen Fortschrittsbalken und
   Restzeit mit. Zellzahl und Netzqualität stehen danach im Protokoll.

## Tipps

- Erst grob rechnen, dann feiner. Ob das Netz fein genug ist, zeigt die
  [Netzstudie](netzstudie.md).
- Bei Änderungen am Netz erscheint „Netz veraltet“. Dann vor der Rechnung
  neu vernetzen.
