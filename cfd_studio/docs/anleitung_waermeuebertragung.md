# Wärmeübertragung – kurze Anleitung

CFD Studio berechnet zuerst die Strömung (OpenFOAM) und danach die
Temperatur im Fluid. Die Temperatur wirkt dabei nicht auf die Strömung
zurück. Das passt für Rohrleitungen, Wärmetauscherrohre, Mischer und
ähnliche Bauteile mit **erzwungener** Strömung (Pumpe oder Gebläse).

## So geht's

1. STEP importieren, Flächen zuordnen, Netz erzeugen – wie immer.
2. Seite **Randbedingungen** → Abschnitt **Wärmeübertragung** →
   Haken bei „Wärmeübertragung berechnen“.
3. **Einlasstemperatur** eingeben. Bei mehreren Einlässen erscheint eine
   Tabelle mit einer Temperatur je Einlass (z. B. Warmwasser 60 °C und
   Kaltwasser 15 °C mischen).
4. **Wand** wählen:

   | Auswahl | Eingabe | Typischer Fall |
   |---|---|---|
   | Wandtemperatur | °C | Rohr in Dampf- oder Wasserbad, Wand hält konstante Temperatur |
   | Wärmestromdichte | W/m² (+ heizen, − kühlen) | elektrische Begleitheizung, Heizmanschette |
   | Wärmeübergang an Umgebung | Umgebungstemperatur, U-Wert | Leitung im Raum oder im Freien, gedämmt oder ungedämmt |
   | adiabat | – | gut gedämmt, reine Mischung |

   Anhaltswerte für den U-Wert (Wand, Dämmung und Außenseite zusammen):
   ruhende Luft 5–10, bewegte Luft 10–30, gedämmte Leitung 0,5–2,
   Wasserbad 300–1000 W/(m²·K).
5. Bei mehreren Wandflächen erscheint die Tabelle **Wandfläche /
   Bedingung**. Dort kann jede Fläche anders behandelt werden, z. B. nur der
   Bogen beheizt und der Rest adiabat. „wie oben“ übernimmt die Auswahl aus
   Schritt 4.
6. **Fluidtemperatur** oben (Stoffwerte) möglichst auf die mittlere
   Temperatur setzen. Das Programm warnt, wenn die Randtemperaturen mehr als
   30 K davon abweichen.
7. **Berechnung starten**. Die Energiegleichung wird nach der Strömung
   gelöst und braucht meist nur Sekunden.

## Ergebnisse

- Kacheln: Austrittstemperatur und Wärmestrom (bei Mischung: Mischtemperatur).
- Tabelle:
  - Austrittstemperatur, Temperaturänderung, Wärmestrom
  - Wandtemperatur mittel/max
  - h und Nusselt-Zahl
  - Energiebilanzfehler
  - Temperatur je Öffnung
- 3D-Ansicht: Größe „Temperatur“ (Längsschnitt, Querschnitte, Vektoren
  nach Temperatur gefärbt) und „Wandwärmestromdichte“ (auf der Wand).
- Querschnitt: Er zeigt die flächengemittelte und die massenstromgewichtete
  Temperatur an der gewählten Stelle.
- Die Prüfung **Energiebilanz** muss bestanden sein (Fehler < 1 %).
- Netzstudie (F7): Sie prüft zusätzlich, ob der Wärmestrom netzunabhängig
  ist.

## Was das Programm meldet und warum

| Meldung | Bedeutung |
|---|---|
| Sieden / Gefrieren (Fehler) | Wasser über 100 °C oder unter 0 °C an Einlass oder Wand – Phasenwechsel wird nicht berechnet, die Rechnung startet nicht. |
| Phasenwechsel möglich (Warnung) | Umgebung außerhalb 0…100 °C: die Innenwand könnte diese Temperatur erreichen – Wandtemperatur im Ergebnis prüfen. |
| Stoffwerte (Warnung) | Randtemperaturen weichen > 30 K von der Stoffwert-Temperatur ab. |
| Gas-Dichte (Warnung) | Bei Gasen ändert die Temperatur die Dichte (Luft 20 → 60 °C: −12 %); gerechnet wird mit konstanter Dichte. Über 10 % nur Näherung. |
| Auftrieb (Warnung) | Richardson-Zahl > 0,1: langsame Strömung bei großer Temperaturdifferenz, Naturkonvektion wäre spürbar, wird aber nicht berechnet. |

## Grenzen

Nicht berechnet werden:

- Auftrieb und Naturkonvektion
- temperaturabhängige Stoffwerte während der Rechnung
- Wärmeleitung in der Rohrwand (nur über den U-Wert zusammengefasst)
- Strahlung
- Sieden und Kondensation

## Geprüft (Validierung)

| Fall | CFD Studio | Referenz |
|---|---|---|
| laminares Rohr, Wand 60 °C | Nu → 3,80 | 3,66 (Theorie) |
| turbulentes Rohr, Wasser, Re 50 000 | Nu = 328 | Gnielinski 328 |
| turbulentes Rohr, Luft, Re 33 000 | Nu = 83,2 | Gnielinski mit Einlauf 83,1 |
| Wärmeübergang an Umgebung (U = 500) | T_aus = 59,155 °C | analytisch 59,158 °C |
| Mischung 20/60 °C im T-Stück | 33,079 °C | Mischungsregel 33,079 °C |

Einzelheiten stehen in [validierung.md](validierung.md).
