# Wandbedingungen

**Wozu:** Was passiert an den Wänden? Ohne Angabe sind die Außenflächen
**adiabat** (wärmedicht) und alle benetzten Flächen glatte Haftwände.

## So geht's (wie „Wall“ in SolidWorks Flow)

1. Im Analysebaum unter *Randbedingungen* → Rechtsklick **Randbedingung
   einfügen** → **Strömungsöffnung …**, dann unter **Typ** den Knopf **Wand**
   drücken. Vorhandene Wandbedingungen öffnet ein Klick auf ihren Eintrag
   im Baum.
2. **Auswahl:** eine Fläche in der Grafik doppelklicken (ein zweiter
   Doppelklick nimmt sie wieder heraus) oder über **Bauteil hinzufügen** die
   ganze Außenfläche eines Bauteils bzw. alle Wände eines Fluids wählen.
   Erst mit der ersten Fläche entsteht die Bedingung.
3. **Typ** und Werte wählen, **✓** übernimmt, **✗** verwirft.

| Wandart | Einstellungen |
|---|---|
| Reale Wand (Haftwand) | Wandtemperatur **Tw** oder Wärmeübergang **α** mit Umgebungstemperatur (keins von beiden: adiabat), Rauheit Rz, Wandbewegung |
| Ideale Wand | reibungsfrei und adiabat, keine weiteren Angaben |
| Außenwand | **Tw** oder **α** mit Umgebungstemperatur, für die Außenflächen der Bauteile |

- α kann ein fester Wert sein oder wird für **natürliche Konvektion** in Luft
  berechnet. Der eigene Löser führt α mit der Oberflächentemperatur nach.
  OpenFOAM kennt das nicht und rechnet mit einem festen α, geschätzt aus der
  Temperatur am Einlass. Ist die Wand deutlich kälter als das Medium (typisch
  bei Gas innen), ist der Wärmeverlust dadurch zu hoch – dann den eigenen Löser
  nehmen oder α selbst eintragen.
- Die Wandart steht nicht in der Datei, sondern folgt aus den Angaben. Eine
  reale Wand, die nur α an Außenflächen hat, erscheint deshalb beim nächsten
  Öffnen als Außenwand – gerechnet wird dasselbe.

## Alle Angaben (Seite „Wandbedingungen“)

Der Knopf **„Alle Angaben (Seite Wandbedingungen) …“** und der Menüpunkt
**Wandbedingung …** zeigen dieselben Bedingungen mit allem, was die Rechnung
kennt:

- **Feste Temperatur**, **Wärmestromdichte** (W/m²) oder **Wärmestrom gesamt**
  (W), z. B. ein Heizband
- **Wärmeübergang an die Umgebung** mit Strahlung (Emissionsgrad ε), Dämmung
  (Dicke, λ) und Übergangswiderstand
- Vorlagen: ruhende Luft blank oder lackiert, Wind, 30 mm Mineralwolle

Eine neue Bedingung hat dort zunächst alle freien Außenflächen angehakt. Wer
**„Fläche in der Grafik wählen“** einschaltet und eine Fläche doppelklickt,
bekommt stattdessen nur diese Fläche; jeder weitere Doppelklick nimmt eine
Fläche dazu oder wieder heraus.

### Dämmung an Rohren

Ohne weitere Angabe ist die Dämmung eine ebene Schicht. Bei Rohren ist die
Außenfläche der Dämmung größer als die Rohroberfläche, der Wärmeverlust also
höher. Dafür den **Rohr-Außendurchmesser** (unter der Dämmung) eintragen und nur
die Mantelflächen anhaken. Bei natürlicher Konvektion ist die charakteristische
Länge eines liegenden Rohrs der Außendurchmesser der Dämmung.

Beispiel: Rohr 100 mm, 50 mm Dämmung (λ = 0,06), h = 8 W/(m²·K), 100 K zur
Umgebung: 156 W je m² Rohroberfläche, eben gerechnet wären es nur 104 W.

λ der Dämmung ist ein fester Wert: den Wert bei der mittleren Temperatur der
Dämmschicht eintragen.

## Einzelne Flächen und Vorrang

- Eine einzelne Fläche gilt **vor** der Bedingung ihres Bauteils oder Fluids,
  und zwar ganz (Wärme und Strömung). Sonst gilt bei derselben Fläche die
  Bedingung, die im Baum weiter unten steht.
- **Temperatur und Wärme gelten nur auf Außenflächen.** Auf Flächen zwischen
  zwei Bereichen (benetzt oder Kontakt) sind nur die Strömungseigenschaften
  möglich. Die Seite meldet das sofort, und die Rechnung startet damit nicht.
- Auf Außenflächen der Bauteile strömt nichts: reibungsfrei, Rauheit und
  Bewegung wirken dort nicht.
- Für die Auswahl ist kein neues Netz nötig. Die Grenze folgt den
  Netzflächen und ist deshalb nur auf Zellgröße genau.
- Ältere Projekte kennen keine einzelnen Flächen: einmal **Geometrie neu
  prüfen**.

## Tipps

- **Rauheit Rz** wird als Sandrauheit angesetzt (Näherung). Nur mit k-ω SST
  oder k-ε.
- Beim Halbmodell gilt ein vorgegebener Wärmestrom nur für die Hälfte.
- Die Ergebnisse zeigen je Bedingung den Wärmeverlust und den Anteil an der
  übertragenen Wärme.
- Einzelne Flächen und Wandarten rechnet nur der Löser „OpenFOAM“.
