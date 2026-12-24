# Randbedingungen an Öffnungen (Baugruppe)

**Wozu:** Je Öffnung (Deckel) festlegen, was dort passiert.
Ein Strömungsraum darf beliebig
viele Öffnungen haben.

## So geht's

1. Im Analysebaum unter *Randbedingungen* → Rechtsklick **Randbedingung
   einfügen** (oder in der Befehlsleiste **Bedingungen**) und
   **Strömungsöffnung** oder **Drucköffnung** wählen.
2. Die Öffnung in der Liste wählen oder ihre Fläche in der Grafik
   anklicken. Erst damit entsteht die Bedingung.
3. Unter **Typ** mit den drei Knöpfen die Gruppe wählen und in der Liste
   darunter die Art. Werte eintragen, **✓** übernimmt, **✗** verwirft.

| Typ | Einträge der Liste |
|---|---|
| Strömungsöffnung | Massenstrom, Volumenstrom, Geschwindigkeit, Machzahl (nur Gase), jeweils Einlass oder Auslass |
| Drucköffnung | Umgebungsdruck, statischer Druck, Totaldruck (bar absolut), Lüfter (Einlass oder Auslass) |
| Wand | an einer gewählten Öffnung: dort steht keine Bedingung mehr. Ohne Öffnung: [Wandbedingung](wandbedingungen.md) an Flächen |

- **Strömungsparameter:** Größe und Wert, Profil und Drall. Die Größe
  (Massenstrom, Volumenstrom, Geschwindigkeit, Machzahl) lässt sich hier
  oder in der Typliste umschalten. Der Durchfluss bleibt dabei gleich: Der
  Wert wird mit der Fläche der Öffnung und der Dichte umgerechnet, bei Gasen
  mit der Temperatur der Öffnung (Auslass: Eintrittstemperatur) und dem
  Austrittsdruck.
- **Thermodynamische Parameter:** bei Drucköffnungen der Druck P, dazu die
  Temperatur dessen, was durch die Öffnung einströmt.
- **Turbulenzparameter:** Intensität (Vorgabe 5 %) und Mischungsweg
  (automatisch 0,07·D).
- **Ziele:** angehakte Größen werden an dieser Öffnung als Ziel verfolgt.
  *Für Konvergenz* nimmt das Ziel ins Abbruchkriterium auf. Die Temperatur
  ist nur ein Endwert und zählt dort nicht.
- **Profil** (nur Einlass): leer = gleichmäßig, sonst eine Formel in
  `x, y, z, r, R`, z. B. `2*(1-(r/R)**2)`, oder eine Tabelle
  `r/R:Faktor; …`, z. B. `0:1.5; 0.5:1.2; 1:0.6`.
- **Drall** (nur Einlass): Drehung der Zuströmung in rad/s.

## Tipps

- Jeder Strömungsraum braucht mindestens eine Druckbedingung und etwas, das
  die Strömung treibt: einen Durchfluss oder zwei verschiedene Drücke.
- Der eigene Löser rechnet nur einen Massen- oder Volumenstrom-Einlass mit
  einem statischen Druck. Für alles andere den Löser **OpenFOAM** wählen.
- Ergibt sich der Durchfluss aus Drücken, lassen sich Parameter- und
  Fallstudien nicht über den Massen- oder Volumenstrom laufen.
- Die Pfeile in der Grafik zeigen, wo etwas hinein- (blau) und hinausströmt
  (rot).

**Weiter:** [Festkörper](festkoerper.md)

## Lüfter

Unter „Drucköffnung“ in der Liste **Lüfter (Einlass)** oder **Lüfter (Auslass)** wählen. Der Druckwert ist der Druck jenseits des Lüfters, meist der
Umgebungsdruck. Einlass drückt hinein, Auslass saugt ab. Die **Kennlinie** ist eine Liste aus
Volumenstrom (m³/h) und Druckerhöhung (Pa), je Zeile ein Punkt mit steigendem Volumenstrom. Die Beispiele in der
Liste sind typische Verläufe zum Ausprobieren, keine Herstellerdaten.

## Lochplatte

An einem statischen Druck steht unter „Lochplatte an der Öffnung“ der Widerstandsbeiwert **ζ**. Der zusätzliche
Druckverlust ist ζ·ρ·v²/2 mit der mittleren Geschwindigkeit über die ganze Öffnung. 0 bedeutet keine Platte.

Lüfter und Lochplatte rechnet nur der Löser „OpenFOAM“.

