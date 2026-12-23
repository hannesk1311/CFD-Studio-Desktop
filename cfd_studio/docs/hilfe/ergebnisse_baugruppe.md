# Ergebnisse (Baugruppe)

## Die Ergebnistabelle

Ganz oben steht die **Ergebnisqualität**, zuerst prüfen:

| Farbe | Bedeutung |
|---|---|
| grün | in Ordnung |
| orange | prüfen, z. B. Iterationsgrenze, Inseln angekoppelt, Dichteänderung |
| rot | nicht belastbar |

Darunter folgen:

- *Vergleich mit …*: Abweichung von den [Referenzwerten](referenzwerte.md)
- *Fluide*: Ein- und Austritt, Wärmestrom, Druckverlust (bei Gasen auch
  [mit ρ(T)](druckverlust_gas.md)), Massenstrom, α, Wandtemperaturen
- *Wärmeübertragung*: Wärmestrom (beim Halbmodell auch ganzes Bauteil), ε,
  NTU
- *Wärmedurchgang*: kA, k, Aufteilung der Widerstände („größter Hebel“)
- *Festkörper*, *Grenzflächen*, *Kontakte*, *Wandbedingungen*,
  *Kondensation*, *Zielgrößen*, *Hinweise*

## Reiter in der Mitte

Die Reiter unter der Grafik sind nach Aufgaben in vier Gruppen geordnet. Links neben der
Reiterzeile wählst du die Gruppe, die Zeile zeigt nur deren Reiter:

| Gruppe | Reiter |
|---|---|
| Ergebnisse | Grafik, Ergebnisse, Maximaltemperaturen, Flächen, Temperaturverlauf, Zeitverlauf |
| Qualität | Zielgrößen, Wand y⁺, Konvergenz |
| Studien | Netzstudie, Parameterstudie, Fallstudie |
| Vergleich / FEM | Vergleich, Varianten, Festigkeit |

Springt das Programm von selbst zu einem Reiter (z. B. nach einer Studie), wechselt die Gruppe mit.
Beim Wechsel der Gruppe öffnet sich der zuletzt benutzte Reiter dieser Gruppe.

| Reiter | Inhalt |
|---|---|
| Maximaltemperaturen | je Bauteil Maximum, Ort und Bewertung gegen die zulässige Werkstofftemperatur. **Hotspots in 3D zeigen** |
| Flächen | Fläche, Wandtemperatur, Wärmestrom je Bauteil und Nachbar |
| Temperaturverlauf | Fluid- und Bauteiltemperaturen entlang des Wärmetauschers, eigene Linie |
| Zielgrößen, Konvergenz | Verläufe der Rechnung |
| Wand y⁺ | Wandauflösung je Fluid, siehe [Begriffe](glossar.md) |
| Zeitverlauf, Netzstudie, Parameterstudie, Vergleich, Varianten | Ergebnisse der jeweiligen Studien |

**Tabelle exportieren (CSV)** öffnet die Tabelle in Excel.

**Farbskala Min / Max** (links unter Ergebnis): feste Grenzen der Farbskala, z. B.
20 … 100 °C, siehe [Darstellungen](darstellungen.md).

## Mit ParaView auswerten

**Für ParaView speichern** (links unter Ergebnis) schreibt den angezeigten Lauf nach
`laeufe/<Lauf>/paraview/<Lauf>.vtm` und öffnet den Ordner. In ParaView **File > Open**,
die `.vtm`-Datei wählen, dann **Apply**.

- Je Fluid, Fluidwände und Festkörper ein eigener Block (Pipeline-Browser).
- Felder mit Einheit im Namen: Temperatur [°C], Geschwindigkeit [m/s],
  Geschwindigkeitsvektor [m/s], Druck statisch, relativ [Pa], k, ν_t; auf den Wänden
  Temperatur, Druck und Wandwärmestromdichte [W/m²] (+ = Wärme ins Fluid).
- Nützliche Filter: Slice (Schnitt), Stream Tracer (Stromlinien), Glyph (Pfeile),
  Contour (Isoflächen), Plot Over Line (Verlauf entlang einer Linie).
- Halbmodell: ganzes Bauteil mit dem Filter **Reflect** an der Symmetrieebene.
- `LIESMICH.txt` im selben Ordner erklärt alles noch einmal.

Ohne Export geht es auch: Im Ordner des Laufs hat jeder Bereich einen Unterordner mit
`case.foam`. Diese Datei lässt sich direkt in ParaView öffnen – dann aber je Bereich
einzeln, Temperatur in Kelvin, Druck kinematisch (m²/s²) und Festkörper unter Zeit 0.

ParaView ist kostenlos (paraview.org). Für den Firmenrechner ggf. die IT fragen.

**Siehe auch:** [Leitfaden saubere Ergebnisse](../leitfaden_ergebnisqualitaet.md)
