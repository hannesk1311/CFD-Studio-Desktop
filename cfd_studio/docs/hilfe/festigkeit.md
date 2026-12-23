# Festigkeit nach CFD (Wärmespannungen, FEM)

**Wozu:** Heiße und kalte Bauteile dehnen sich unterschiedlich stark aus. Wo sie
verbunden sind, behindern sie sich gegenseitig, und es entstehen Spannungen.
Die Festigkeitsrechnung übernimmt die Temperaturen der Festkörper aus einem
CFD-Lauf und rechnet mit CalculiX, wie groß die Spannungen sind und ob das
Material hält. Das ist wie in SolidWorks Simulation mit „Temperaturen aus Flow
Simulation übernehmen“.

## Einmalig: CalculiX installieren

CalculiX (`ccx`) läuft im selben Linux wie OpenFOAM (WSL unter Windows).

1. Das Ubuntu-Fenster öffnen (Startmenü → **Ubuntu**).
2. Diese Zeile eingeben und mit Enter bestätigen (danach das Linux-Passwort eingeben):

   `sudo apt-get update && sudo apt-get install -y calculix-ccx`

3. In CFD Studio prüfen: **Extras → Systemprüfung**. Die Zeile „CalculiX (ccx)“
   muss grün sein.

## So geht's

1. Einen stationären Lauf des Wärmetauschers rechnen.
2. Rechtsklick auf den Lauf im Analysebaum → **Festigkeit rechnen (FEM) …**
   oder Menü **Berechnung → Festigkeit rechnen (FEM, nach CFD) …** (nimmt den
   angezeigten Lauf).
3. Im Fenster einstellen:
   - **Elementgröße**: Kantenlänge der Tetraeder. Kleiner wird genauer, braucht
     aber mehr Speicher und Zeit. Ein guter Start sind etwa 8 mm. Dünne Teile
     vernetzt das Programm automatisch feiner.
   - **Bereich**: Bei langen Bauteilen nur den interessanten Ausschnitt rechnen,
     z. B. das heiße Eintrittsende. Die Schnittflächen sind frei, deshalb die
     Spannungen direkt an der Schnittfläche nicht bewerten.
   - **Bezugstemperatur**: Bei dieser Temperatur ist die Baugruppe spannungsfrei
     (Montage, meist 20 °C).
   - **Örtlich feiner**: kleinere Elemente nur in einem Abschnitt (z. B. 40 mm
     um eine Schweißnaht oder Passung). Das gibt dort genauere Spitzen, ohne dass
     das ganze Netz und damit Speicher und Rechenzeit wachsen.
   - **Werkstoffe**: Sie werden aus der CFD-Rechnung vorgeschlagen und lassen sich
     ändern, z. B. Edelstahl statt Stahl.
   - **Verbindungen** zwischen berührenden Bauteilen:
     - *fest verbunden*: geklebt, gelötet oder fest eingepresst. Das gibt die
       höchsten Spannungen.
     - *geschweißt*: wie fest verbunden. Zusätzlich wird bei Aluminium (6063)
       je 20 mm neben der Naht die **Wärmeeinflusszone** bewertet: Dort geht
       durch die Schweißhitze die Aushärtung verloren, die Dehngrenze sinkt von
       etwa 170 auf etwa 65 MPa (Richtwert nach DIN 4113-2 / Eurocode 9). Bei
       Stahl und Edelstahl ändert sich nichts. Die 20 mm gelten für MIG-Nähte an
       Wänden bis 6 mm; bei dickeren Wänden oder WIG ist die Zone breiter.
     - *Kontakt mit Reibung*: gesteckt oder aufliegend; die Teile dürfen abheben
       und rutschen.
     - *Passung mit Spiel*: Spalt im kalten Zustand. Das Programm zeigt, ob er
       sich beim Erwärmen schließt und wie hoch dann die Pressung ist.
4. **Festigkeit rechnen**. Der Fortschritt steht unten. Mit festen Verbindungen
   dauert es Minuten, mit Kontakten deutlich länger. Bei Kontakten zeigt die
   Statuszeile, wie viel Prozent der Wärmelast schon aufgebracht sind, und
   schätzt daraus die Restzeit.
   Rechne nicht zwei Festigkeitsrechnungen gleichzeitig: Der Arbeitsspeicher
   reicht dann oft nicht, und CalculiX wird ohne Ergebnis beendet.
5. Das Ergebnis erscheint im Reiter **Festigkeit** und im Analysebaum unter dem
   Lauf („Festigkeit …“).

## Ergebnisse lesen

- **Spitze**: höchste Vergleichsspannung (von Mises) im Bauteil.
- **95 % unter**: So hoch ist die Spannung höchstens in 95 % des Bauteils. Das
  ist ein robuster Wert ohne einzelne Netzspitzen.
- **Sicherheit** = Dehngrenze Rp0,2 bei der Temperatur dort ÷ Spannung dort,
  der kleinste Wert im Bauteil. Das muss nicht die Stelle der Spannungsspitze
  sein: Eine wärmere Stelle oder die Wärmeeinflusszone einer Schweißnaht kann
  ungünstiger sein. Die Zeile über der Tabelle nennt, wo er liegt. Unter 1
  fließt das Material örtlich. Liegt die Spitze an einer scharfen Kante, ist sie
  oft nur rechnerisch. Dann mit feinerem Netz prüfen: Wächst sie immer weiter,
  ist es eine Kerbspitze.
- **Anzeige**: Spannung, Sicherheit, Verformung (überhöht) und Temperatur, wahlweise
  als **Schnitt**. **Ganzes Bauteil** spiegelt das Halbmodell.
- Die Bilder werden automatisch gespeichert im Ordner
  `laeufe/<Lauf>/festigkeit/<Rechnung>/bilder`. Die Schaltfläche **Bilder-Ordner
  öffnen** führt direkt dorthin.
- **Für ParaView speichern** schreibt das Ergebnis nach
  `laeufe/<Lauf>/festigkeit/<Rechnung>/paraview/festigkeit.vtm`. In ParaView
  **File > Open** wählen, dann **Apply**. Jedes Bauteil ist ein eigener Block. Die Felder
  sind Vergleichsspannung, Sicherheit, Temperatur, Verschiebung und der
  Verschiebungsvektor; mit **Filters > Warp By Vector** lässt sich die Verformung überhöht
  darstellen. Ein Halbmodell wird gespiegelt, gezeigt wird das ganze Bauteil. Die Datei
  `LIESMICH.txt` im selben Ordner erklärt die Felder.
- Für die CFD-Ergebnisse gibt es unter **Ergebnis** ebenfalls **Für ParaView speichern**,
  siehe [Ergebnisse (Baugruppe)](ergebnisse_baugruppe.md).

## Grenzen

- Last ist nur die Wärme: kein Innendruck, keine Schraubenkräfte, kein Gewicht.
- Das Material rechnet linear-elastisch. Über der Dehngrenze sind die Spannungen
  zu hoch angegeben; das Material würde sich dort plastisch verformen.
- Für häufiges Ein- und Ausschalten zählt die Dauerfestigkeit. Sie liegt deutlich
  unter Rp0,2, bei Schweißnähten in Aluminium (Wärmeeinflusszone) besonders tief.
- Die Abminderung der Wärmeeinflusszone mit der Temperatur ist ein grober
  Richtwert, kein Nachweis nach Norm.
  Dafür die Spannungsschwingbreite mit den Werten der Norm vergleichen
  (z. B. Eurocode 9 für Aluminium).
