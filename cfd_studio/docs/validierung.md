# Validierung

Vergleich von CFD Studio mit analytischen Lösungen, Korrelationen und OpenFOAM. Die Zahlen sind
Momentaufnahmen aus der Entwicklung (OpenFOAM v1912 bzw. v2506) und gelten für die genannten Netze und Fälle.
Sie ersetzen keine Prüfung des eigenen Falls.

## 1. Abnahmekriterien

| Kriterium | Toleranz |
|---|---|
| Konvergenz | Residuen-Zielwerte (p 1·10⁻⁵, U bzw. k/ω 1·10⁻⁶) vor Erreichen der maximalen Iterationen |
| Massenbilanz | \|Q_ein − Q_aus\| / Q_ein < 0,1 % |
| Δp/L laminar | ±3 % gegenüber Hagen-Poiseuille |
| Δp/L turbulent | ±10 % gegenüber Colebrook (glattes Rohr) |
| Netzunabhängigkeit | GCI des feinsten Netzes < 2 % (Celik et al. 2008, drei Netze) |
| Ausgebildete Strömung | Δp/L wird erst hinter der Einlauflänge (laminar 0,05·Re·D, turbulent 4,4·Re^(1/6)·D) bestimmt |

## 2. Ergebnisse

Gerechnet mit OpenFOAM v1912 (ESI, Ubuntu-24.04-Paket) in einer Linux-Umgebung,
also nicht auf der Zielhardware. Wasser bei 20 °C.

**Laminar:** D = 10 mm, L = 80 D, U = 0,1 m/s, Re ≈ 1000

Netzstudie mit drei systematisch verfeinerten O-Grids (Faktor 1,4 je Richtung):

| Netz | Zellen | Δp/L | Abweichung zu Hagen-Poiseuille (32,06 Pa/m) | U_max/U_mittel | Massenbilanz | Iterationen |
|---|---|---|---|---|---|---|
| grob | 51 200 | 32,70 Pa/m | +1,99 % | 1,991 | 8·10⁻⁹ | 156 |
| mittel | 135 520 | 32,62 Pa/m | +1,73 % | 2,002 | 8·10⁻⁹ | 142 |
| fein | 401 920 | 32,55 Pa/m | +1,52 % | 1,995 | 8·10⁻⁹ | 137 |
| extrapoliert (Richardson) | ∞ | 32,39 Pa/m | +1,00 % | – | – | – |

GCI des feinsten Netzes: **0,64 %** (Kriterium < 2 %). Die Konvergenz ist
monoton, der Asymptotiequotient beträgt 1,00 und die beobachtete Ordnung p = 0,93.

Offene Frage: Auch der extrapolierte Wert liegt noch 1 % über Hagen-Poiseuille.
Wahrscheinliche Ursache ist, dass der Auswertebereich (ab 51 D) noch einen Rest
der Einlaufströmung enthält. Die Korrelation 0,05·Re·D ist eine Näherung, in der
Literatur werden bis 0,06·Re·D genannt. Zu prüfen mit einem längeren Rohr oder
mit periodischen Rändern (`cyclic`). Die Ordnung unter 2 passt zur
Wandfacettierung des Polygons und zum begrenzten Gradientenschema.

Rechenzeit auf einem Kern der Testumgebung: 36 s, 156 s und etwa 26 min. Beim
feinen Netz braucht der Drucklöser ~320 innere Iterationen je Schritt (grob ~40),
deshalb wächst die Zeit deutlich stärker als die Zellzahl. Abhilfe: Parallelrechnung
(`decomposePar`/`mpirun`), siehe unten.

### Parallelrechnung

Zerlegung in axiale Scheiben (`method simple`, n = (1 1 N)), gleiche
Testumgebung (4 Kerne Xeon 2,1 GHz):

| Fall | Zellen | 1 Prozess | 4 Prozesse | Ergebnis |
|---|---|---|---|---|
| turbulent | 34 000 | 25 s | 10 s | Δp/L identisch (213,4 Pa/m) |
| laminar, feines Netz | 401 920 | ≈ 26 min | 192 s | Δp/L identisch (32,553 Pa/m) |

Beim feinen Netz ist der Gewinn größer als die Prozesszahl (Faktor ≈ 8 statt 4),
weil die kleineren Teilgebiete in den Prozessorcache passen. Der Vorschlag der
Prozesszahl verwendet die physischen Kerne gemäß Profil (Hintergrund ¼,
Ausgeglichen ¾, Maximal alle) und mindestens 10 000 Zellen je Prozess.

**Turbulent:** D = 50 mm, L = 40 D, U = 1 m/s, Re ≈ 50 000, k-ω SST, Spalding-Wandfunktion, y+ ≈ 43, 34 000 Zellen

| Größe | CFD | Referenz | Abweichung |
|---|---|---|---|
| Δp/L | 213,4 Pa/m | 208,7 Pa/m (Colebrook) | +2,2 % |
| Reibungsbeiwert f | 0,02138 | 0,02091 | +2,2 % |
| U_max/U_mittel | 1,19 | ≈ 1,2 (Potenzgesetz n ≈ 7) | – |
| Massenbilanz | 2·10⁻⁸ | < 10⁻³ | – |
| Konvergenz | 138 Iterationen, 25 s (1 Kern) | – | – |

### Erkenntnisse aus den Rechnungen

- **Kinematischer Druck:** Inkompressibles OpenFOAM liefert p/ρ. Die Auswertung
  rechnet konsequent in Pa um. Ohne diese Umrechnung wäre der Druckverlust bei
  Wasser um den Faktor 1000 falsch.
- **Konvergenz turbulent:** Mit linearen Gradienten und `limitedLinear` für k/ω
  stagnierten die Residuen in einem Grenzzyklus (Ux ≈ 10⁻²). Mit begrenzten
  Gradienten (`cellLimited`), Upwind für k/ω und Relaxation 0,7 konvergiert der
  Fall in 138 statt mehr als 2000 Iterationen. Δp/L ändert sich dabei um weniger
  als 1 %.
- **Residuen der Querkomponenten:** Bei Rohrströmungen bleiben die normierten
  Residuen von Ux/Uy auf Rauschniveau, weil ihr Mittelwert ≈ 0 ist.
  `residualControl` prüft in turbulenten Fällen deshalb p, k und ω. Für
  allgemeine Geometrien braucht die Konvergenzbewertung zusätzlich
  Zielgrößen-Monitore (Δp, Massenstrom), ähnlich den „Goals“ in SolidWorks Flow
  Simulation.
- **Facettierung der Wand:** Das O-Grid bildet den Kreis als Polygon ab. Bei
  32 Wandflächen je Umfang ist die Querschnittsfläche 0,6 % kleiner. Dieser
  Geometriefehler ist Teil des Diskretisierungsfehlers und wird von der
  Netzstudie erfasst.
- **Ubuntu-Paket v1912:** Function Objects und `postProcess` brechen mit einem
  Fehler („sha1“) ab. Das ist ein weiterer Grund, die Auswertung unabhängig von
  OpenFOAM-Hilfsprogrammen zu halten.

### Automatische Vernetzung: 90°-Rohrbogen (snappyHexMesh)

Testmodell: DN50, Krümmungsradius R_c = 1,5 D, Zulauf 5 D, Nachlauf 10 D,
Wasser 20 °C, Ū = 1 m/s (Re ≈ 50 000), k-ω SST mit Spalding-Wandfunktion.
Die Geometrie wird als geschlossene Oberfläche (STL) mit den Bereichen
`inlet`, `outlet` und `wall` erzeugt. snappyHexMesh bestimmt das Fluidgebiet
über `locationInMesh`, ohne boolesche Operationen. Das ist derselbe Weg, den
später STEP-Geometrien gehen.

Bewertet wird der Totaldruckverlust (massenstromgewichtet), abzüglich der
Rohrreibung von Zu- und Nachlauf (Colebrook):

| Netz | Zellen | Nichtorth. max. | Prismen­abdeckung | K_Bogen | Rennels & Hudson 0,250 | Idelchik 0,221 | Zeit (4 Kerne) |
|---|---|---|---|---|---|---|---|
| D/6 | 39 753 | 49° | 100 % | 0,233 | −7,1 % | +5,4 % | 19 s |
| D/8 | 79 623 | 47° | 100 % | 0,229 | −8,6 % | +3,6 % | 39 s |
| D/10 | 130 248 | 44° | 100 % | 0,234 | −6,4 % | +5,9 % | 77 s |

Der Bogenverlust ist netzunabhängig (±1 %) und liegt zwischen den beiden
Literaturkorrelationen. Diese streuen untereinander bereits um etwa 12 %.
Abnahmekriterium: ±30 % gegenüber Rennels & Hudson, Netz ohne Fehler,
Konvergenz, Massenbilanz < 0,1 %.

Physikalisch plausibel: Ablösung und Geschwindigkeitsdefizit an der
Bogeninnenseite, Unterdruck innen und Überdruck außen im Bogen,
nierenförmiges Geschwindigkeitsprofil durch Dean-Wirbel im Nachlauf.

Einschränkung: Der Zulauf ist mit 5 D kurz und wird mit gleichförmigem
Profil angeströmt. Das Einlaufprofil ist am Bogen deshalb noch nicht voll
ausgebildet.

### STEP-Arbeitsablauf und Vernetzung

**Grundsatz:** Geometrie kommt ausschließlich als STEP-Datei. Parametrische
Testgeometrien (gerades Rohr, Bogen) bleiben nur für die Validierung im Code;
in der Oberfläche gibt es keinen Geometrie-Baukasten (ggf. spätere
Zusatzfunktion).

**Vernetzungsart:** snappyHexMesh, hexaederdominant („cut-cell“-Verfahren mit
Oberflächenanpassung):

1. Kartesisches Hintergrundnetz aus Würfeln (Kantenlänge D/n, D = Einlassdurchmesser)
2. Verfeinerung an der Wand durch Teilen der Würfel (jede Stufe halbiert die Kantenlänge)
3. Zellen außerhalb des Fluidvolumens werden entfernt (`locationInMesh`)
4. Die Randknoten werden auf die Oberfläche gezogen (Snapping)
5. Grenzschichtlagen werden von der Wand nach innen extrudiert

**Zellgeometrie** (Beispiel 90°-Bogen, 39 769 Zellen):

| Zelltyp | Anteil | Wo |
|---|---|---|
| Hexaeder | 88 % | Kern und Grenzschichtlagen (aus Viereckflächen extrudiert) |
| Prismen | 8 % | Grenzschichtlagen über dreieckigen Wandflächen |
| Polyeder | 4 % | Übergänge zwischen Verfeinerungsstufen (Nachbarzellen mit geteilten Flächen) |

Keine Tetraeder: Für OpenFOAM ist das günstiger (geringere
Nichtorthogonalität, Netz am Bogen max. 50°, im geraden Rohr 30°).

**Fluidvolumen aus Bauteilen (erster Schritt der Phase 4):** Enthält die
STEP-Datei ein Rohrbauteil (Wand) mit offenen Enden, erkennt CFD Studio die
Stirnflächen mit Loch, verschließt die Innenöffnungen mit ebenen Deckeln,
sammelt die zusammenhängenden Innenwandflächen und vernäht beides zum
Fluidvolumen. Die Deckel werden Ein- und Auslässe. Geprüft:

| Bauteil | Fluidvolumen | erwartet |
|---|---|---|
| Rohr Ø48,6 × 1,8 mm, L = 100 mm (Beispielteil) | 159,043 cm³, 2 Öffnungen Ø45 mm | π/4·45²·100 mm³ = 159,043 cm³ |
| dickwandiger 90°-Bogen DN50 (Testteil) | auf 10⁻⁴ genau | analytisch |

Grenzen: Öffnungen müssen in ebenen Stirnflächen liegen; seitliche Bohrungen
in gekrümmten Wänden und Baugruppen mit mehreren Körpern werden noch nicht
unterstützt.

**Rohr Ø48,6 × 1,8 × 100 mm, Wasser 1 m/s:** Netz 10 665 Zellen
(2 s), konvergiert nach 129 Iterationen (5 s). Δp_Totaldruck = 33,5 Pa. Zum
Vergleich ergäbe voll ausgebildete Strömung (Colebrook) ≈ 24 Pa; die Differenz
ist der Einlaufverlust des sehr kurzen Rohrs (L/D = 2,2, gleichförmiges
Eintrittsprofil). Plausibel.

**Beobachtung:** Auf einem sehr groben Netz (D/5, 2 Grenzschichtlagen)
erreicht der 90°-Bogen die Residuenziele nicht in 2000 Iterationen. Die
Oberfläche meldet das korrekt als „nicht bestanden“. Ab D/6 konvergiert er
zuverlässig.

### Netzeinstellungen nach SolidWorks-Flow-Vorbild

| SolidWorks Flow Simulation | CFD Studio | snappyHexMesh |
|---|---|---|
| Global Mesh, Level of initial mesh 1 … 7 | Netzstufe 1 … 7 (Grundzelle D/5 … D/20, Wandverfeinerung, Grenzschichtlagen) | Hintergrundnetz, `refinementSurfaces`, `addLayers` |
| Narrow channels (Zellen über Kanal) | Engstellen: Zellen über Spaltweite, höchste Stufe | `gapLevel (n 0 max)`, `gapMode mixed` |
| Local Mesh auf Flächen | Lokales Netz „Flächen“: Stufe, Dicke der Zone in Zellen | eigene Teiloberfläche, `refinementRegions … mode distance` |
| Local Mesh in Bauteil/Bereich | Lokales Netz „Quader / Zylinder / Kugel“ mit Stufe | `searchableBox/Cylinder/Sphere`, `mode inside` |
| Mesh-Anzeige nach Zellgröße | Netzschnitt gefärbt nach Verfeinerungsstufe oder Zelltyp | – |

Jede Stufe halbiert die Zellkantenlänge. Am 90°-Bogen (Netzstufe 2):

| Variante | Zellen | Nichtorth. max. | Zeit |
|---|---|---|---|
| ohne lokales Netz | 39 769 | 50° | 10 s |
| Torusfläche (F3) Stufe 2 | 70 737 | 47° | 23 s |
| Zylinder im Nachlauf Stufe 2 | 106 378 | 49° | 25 s |
| beide + Engstellen | 128 113 | 47° | 31 s |

Die Zellzahlschätzung berücksichtigt lokale Netze. Den vom Fluid
ausgefüllten Teil eines Bereichs bestimmt sie über Stichprobenpunkte gegen
die geschlossene Oberfläche (Zylinder: Schätzung 125 000, tatsächlich 106 000).

### Fluide

Wasser 0 … 100 °C (Dichte nach Kell, Viskosität nach Vogel) und Luft
−50 … 400 °C bei wählbarem Absolutdruck (ideales Gas, Sutherland). Dazu
benutzerdefinierte Flüssigkeiten und Gase. Für Gase gibt es zwei Prüfungen:
Die Machzahl am Einlass führt ab 0,2 zu einer Warnung und ab 0,3 zu einem
Fehler. Nach der Rechnung muss der Druckverlust unter 5 % des Absolutdrucks
liegen, sonst ist die Annahme konstanter Dichte verletzt.

### Mehrere Öffnungen, Rückströmung, Konvergenz über Zielgrößen

**T-Stück (Bauteil, Ø54 × 3 mm, Abzweig 0,7 D):** Das Fluidvolumen wird mit
drei Öffnungen erkannt (629 cm³). Wasser strömt mit 1 m/s ein, beide
Auslässe liegen bei 0 Pa. Der Abzweig erhält dabei nur etwa 2,5 % des
Volumenstroms. Das ist physikalisch plausibel: Beim Abzweigen geht etwa ein
Staudruck verloren (ζ ≈ 1), und die treibende Druckdifferenz an der
Abzweigstelle beträgt nur wenige zehn Pascal.

Für Verteiler zeigt die Ergebnistabelle Volumenstrom, Anteil, Geschwindigkeit
und Totaldruck **je Öffnung**. Jede Randfläche des Netzes wird dafür der
nächstgelegenen STEP-Öffnung zugeordnet.

Gefundene Probleme und Lösungen:

1. **Rückströmung am Auslass:** Am kurzen Abzweig strömten 1,8 l/min durch
   den Auslass zurück. Ursache war die Randbedingung `zeroGradient` für die
   Geschwindigkeit. Lösung: `inletOutlet` am Auslass, das Ausströmen bleibt
   frei und Rückströmung wird unterbunden.
2. **Residuen stagnieren bei schwacher Rezirkulation** (≈ 10⁻³), obwohl sich
   das Ergebnis nicht mehr ändert. Lösung nach dem Vorbild der „Goals“ in
   SolidWorks Flow: Alle 100 Iterationen wird ein Zwischenstand geschrieben,
   die letzten drei bleiben erhalten. Ist der Totaldruckverlust über diese
   200 Iterationen auf 1 % stabil und die Massenbilanz in Ordnung, gilt die
   Rechnung als konvergiert („Zielgröße stabil“). Die Meldung nennt den Stand
   der Residuen.

**Luft:** Bogen DN50, 20 °C, 10 m/s: Re = 33 000, Ma = 0,03,
Δp = 36,8 Pa (0,04 % des Absolutdrucks), ζ = 0,61, konvergiert.

### Technischer Bericht (PDF)

Über Ergebnisse → „Bericht als PDF …“ bzw. Datei → Bericht erstellen. Der
Bericht enthält Ergebnis auf einen Blick, Geometrie mit Flächenzuordnung,
Fluid und Randbedingungen, Netz (Einstellungen, lokale Netze, Qualität),
Konvergenz mit Residuenverlauf, Ergebnisse gesamt und je Öffnung,
Prüfungen und Strömungsbilder (Mittelschnitt, Wanddruck, Stromlinien).
Alle Angaben stammen aus dem Laufordner, der Bericht lässt sich also aus
jedem gespeicherten Lauf neu erzeugen. Schrift: DejaVu (über Matplotlib
immer vorhanden, mit griechischen Zeichen).

### Netzstudie in der Oberfläche (MVP-Kriterium 8)

Berechnung → Netzstudie (F7): drei Netze mit je Richtung 1,3-fach feinerer
Grundzelle, lokale Netze werden mitskaliert. Bewertung des Druckverlusts:

* **monotone Konvergenz:** GCI nach Celik et al. (2008) mit Richardson-
  Extrapolation; bestanden bei GCI < 5 %.
* **oszillierende Konvergenz:** Unsicherheit = halbe Spannweite (Stern et al.
  2001), keine Extrapolation; bestanden bei < 2,5 %.

Messung am 90°-Bogen (Netzstufe 2, Faktoren 1 / 1,3 / 1,69, 171 s gesamt):

| Netz | Zellen | Δp_t | ζ |
|---|---|---|---|
| 1 | 39 769 | 275,6 Pa | 0,552 |
| 2 | 73 917 | 270,8 Pa | 0,543 |
| 3 | 130 308 | 275,6 Pa | 0,552 |

Die Werte schwanken ohne Trend um ±0,9 %. snappyHexMesh erzeugt keine
geometrisch ähnlichen Netze, weil sich Schnittzellen und Grenzschichtdicke
sprunghaft ändern. Die klassische GCI-Formel lieferte hier einen sinnlosen
Extrapolationswert (943 Pa), deshalb die Ersatzbewertung über die halbe
Spannweite. Ergebnis: netzunabhängig im Rahmen ±0,9 %.

### Frühzeitiges Beenden bei stagnierenden Residuen

Verbessert sich keine Residuenkurve über 300 Iterationen um mehr als 20 %,
beendet CFD Studio den Solver sauber (`stopAt writeNow`). Danach bewertet die
Zielgrößenprüfung den Druckverlust. T-Stück: 651 statt 2000 Iterationen,
16 statt 38 s, gleicher Druckverlust (95,78 Pa).

### Einlassvorgaben

| Vorgabe | Randbedingung | Prüfung am Bogen (Netz 1) |
|---|---|---|
| Geschwindigkeit | `surfaceNormalFixedValue` (senkrecht zur Fläche) | 1 m/s → Δp_t 275,6 Pa |
| Volumenstrom | `flowRateInletVelocity` (exakt auf der vernetzten Fläche) | – |
| Massenstrom | wie Volumenstrom, Q = ṁ/ρ | 1,945 kg/s vorgegeben → 1,945 kg/s, Δp_t 276,5 Pa |
| Druck (Totaldruck über Auslass) | `totalPressure` + `pressureInletOutletVelocity` | 771 Pa → 114,9 l/min (u = 0,983 m/s), Δp_t 269,4 Pa |

Bei der Druckvorgabe werden Reynolds-Zahl und Modellwahl vorab über
Δp ≈ ρ·u² geschätzt. Die Ergebnisse geben die tatsächliche Reynolds-Zahl an.

### Vergleich der Läufe und Divergenz bei Druckvorgabe

Im Projektbaum „Ergebnisse“ steht eine Übersicht aller Läufe: Fluid,
Einlassvorgabe, Zellen, Volumenstrom, Δp, ζ und Prüfstatus.

Der Vergleich deckte einen Fehler auf. Die Druckvorgabe am Einlass divergierte
auf dem feinen Netz mit lokalen Verfeinerungen (128 000 Zellen): Der
Kontinuitätsfehler stieg auf 7,5·10⁶, während die normierten Residuen bei
10⁻² unauffällig blieben. Maßnahmen:

* Bei Druckvorgabe wird mit klassischem SIMPLE und Unterrelaxation gerechnet
  (Druck 0,3, Geschwindigkeit 0,7) statt SIMPLEC. Ergebnis: konvergiert,
  115,1 l/min (grobes Netz: 114,9 l/min).
* **Divergenzerkennung:** Steigt der Kontinuitätsfehler über 1, wird die
  Rechnung sofort beendet und als „divergiert“ gemeldet, mit Hinweisen zur
  Abhilfe.

### Baugruppen und Flansche

STEP-Dateien mit mehreren Körpern, etwa Rohrsegmente und Flansche, werden
nach Rückfrage zu einem Körper vereinigt. Die Erkennung offener Enden
unterscheidet jetzt echte Öffnungen von äußeren Ringflächen wie
Flanschrückseiten. Dazu werden die Wandflächen in zusammenhängende Gruppen
eingeteilt: Die Gruppe an den Außenrändern der Ringflächen ist die
Außenhaut. Eine Ringfläche ist nur dann eine Öffnung, wenn ihr Innenrand an
eine andere Gruppe grenzt, also an die Bohrung.

Test: zwei Rohrsegmente Ø60,3 × 3,15 mm (je 200 mm) und ein Flansch Ø140 mm
als drei Körper. Ergebnis: ein Körper, zwei Öffnungen Ø54 mm, Fluidvolumen
916,09 cm³ (exakt π/4 · 54² · 400 mm³).

### Turbulenzmodell k-ε (realizable)

Zusätzlich zu k-ω SST wählbar, ebenfalls mit Spalding-Wandfunktion. Am
90°-Bogen (Netz 2 der Studie, 73 917 Zellen): Δp_t = 260,3 Pa gegenüber
270,8 Pa mit k-ω SST (−3,9 %), Bogenverlustbeiwert K ≈ 0,208 gegenüber
0,229 (Literatur 0,221 bis 0,250). k-ε unterschätzt Ablösungen
erfahrungsgemäß etwas. k-ω SST bleibt die Voreinstellung bei automatischer
Modellwahl.

### Wärmeübertragung

Geplant war `buoyantSimpleFoam`. In OpenFOAM v1912 (Debian-Paket im
Testsystem) divergierte er in jeder Variante: Wasser und Luft, mit und ohne
Schwerkraft, Tutorial-Schemata, blockMesh-Rohr, Nichtorthogonal-Korrektoren.
Schon in der ersten Iteration traten an Wandzellen Geschwindigkeiten von
800 m/s auf. Ein Programm, das so etwas nicht zuverlässig rechnet, darf es
nicht anbieten.

Stattdessen löst CFD Studio die stationäre Energiegleichung selbst. Sie
läuft mit der Finite-Volumen-Methode auf dem fertigen Strömungsfeld (`phi`,
`nut`) aus simpleFoam:

- Konvektion: Upwind.
- Diffusion: λ + ρ·c_p·ν_t/Pr_t mit Pr_t = 0,85.
- Wand turbulent: thermische Wandfunktion nach Jayatilleke; laminar: λ/y.
- Randbedingungen: Wandtemperatur, Wärmestromdichte (positiv = Heizen,
  negativ = Kühlen) oder adiabat.
- Das lineare Gleichungssystem wird direkt gelöst (scipy) und braucht
  wenige Sekunden.

Gültig ist das für erzwungene Konvektion mit konstanten Stoffwerten
(Einwegkopplung). Das Programm prüft und meldet:

- Sieden und Gefrieren von Wasser (Fehler, Rechnung wird nicht gestartet).
- Randtemperaturen, die mehr als 30 K von der Stoffwert-Temperatur
  abweichen (Warnung mit Vorschlag für die mittlere Temperatur).
- Auftrieb über die Richardson-Zahl Gr/Re² > 0,1 (Warnung).
- Energiebilanz Wand ↔ ṁ·c_p·ΔT als Abnahmeprüfung (< 1 %).

Validierung:

| Fall | Ergebnis | Referenz |
|---|---|---|
| Laminar, Wasser, D = 10 mm, Re ≈ 100, Wand 60 °C | lokales Nu → 3,80 | 3,66 (Graetz, ausgebildet), +3,7 % |
| Turbulent, Wasser, D = 50 mm, Re ≈ 50 000, Pr = 7 | mittleres Nu = 328 | Gnielinski 328 (ausgebildet), 356 mit Einlaufkorrektur L/D = 40 |
| Turbulent, Wärmestromdichte 20 kW/m² | Nu = 328 | wie oben |
| Turbulent, Luft 20 °C, D = 50 mm, 10 m/s (Re ≈ 33 000, Pr = 0,71), Wand 60 °C | Nu = 83,2 | Gnielinski 76,6 (ausgebildet), 83,1 mit Einlaufkorrektur L/D = 40, Dittus-Boelter 83,0 |
| dasselbe mit 500 W/m² | Nu = 84,7 | wie oben |
| Synthetischer Kanal (Tests) | Energiebilanz exakt (< 10⁻⁹), T_aus exakt bei Wärmestromvorgabe | analytisch |

Die laminare Abweichung von +3,7 % kommt von der Wandableitung erster
Ordnung auf dem groben Netz (8 Zellen über den Radius, ohne Wandschichten).

Beispiel im Programm: 90°-Bogen DN50, Wasser 1 m/s, Wand 60 °C, Einlass
20 °C. Ergebnis: T_aus = 22,85 °C, Q = 23,2 kW, h = 4 419 W/(m²·K),
Nu = 370, Bilanzfehler 6·10⁻⁵. Die Wärmestromdichte ist an der
Bogeninnenseite niedriger und an der Außenseite höher, am Einlass
(Einlaufeffekt) am höchsten.

**Reproduzierbare Referenzfälle:** Die beiden Rohrfälle lassen sich jetzt
jederzeit neu rechnen:

```
python -m cfd_studio.core.validation_manager heat_laminar
python -m cfd_studio.core.validation_manager heat_turbulent
```

| Fall | Ergebnis | Referenz | Grenze | Status |
|---|---|---|---|---|
| heat_laminar, Re 100 | lokales Nu 3,800 / 3,796 | 3,657 | ±5 % | bestanden (+3,9 %) |
| heat_turbulent, Re 49 825, Pr 7 | mittleres Nu 328,4 | Gnielinski (VDI) mit Einlauf 360,2 | ±10 % | bestanden (−8,8 %) |

Die turbulente Abweichung liegt nahe an der Grenze. Ursache ist
vermutlich die thermische Wandfunktion bei hoher Prandtl-Zahl (Wasser,
Pr = 7) mit y+ ≈ 40. Bei Luft (Pr = 0,71) beträgt die Abweichung nur −1 %
(83,2 gegen 83,8).

**Wärmeübergang an die Umgebung:** Diese Wandbedingung braucht eine
Umgebungstemperatur und einen äußeren Wärmedurchgangskoeffizienten U. U
fasst Rohrwand, Dämmung und äußeren Wärmeübergang zusammen und wird mit dem
inneren Wärmeübergang in Reihe geschaltet. Geprüft am turbulenten Rohr
(Wasser 60 °C, Umgebung 10 °C) gegen
T_aus = T_U + (T_ein − T_U)·exp(−k·A/(ṁ·c_p)) mit 1/k = 1/h_i + 1/U:

| U | T_aus CFD | analytisch |
|---|---|---|
| 50 W/(m²·K) | 59,905 °C | 59,906 °C |
| 500 W/(m²·K) | 59,155 °C | 59,158 °C |
| 5000 W/(m²·K) | 55,947 °C | 55,965 °C |

Liegt die Umgebung außerhalb 0 … 100 °C, warnt das Programm bei Wasser vor
möglichem Phasenwechsel an der Innenwand. Das ist kein Fehler, denn die
Innenwand bleibt kälter bzw. wärmer als die Umgebung.

**Bedingung je Wandfläche:** Bei mehreren Wandflächen erscheint eine
Tabelle. Je STEP-Fläche lässt sich die Wandbedingung überschreiben (feste
Temperatur, Wärmestromdichte, adiabat), z. B. „nur der Bogen beheizt“.

Die Netz-Wandflächen werden der nächstgelegenen STEP-Fläche zugeordnet,
über die Schwerpunkte einer Triangulierung mit Kantenlänge D/40 und einen
k-d-Baum. Die Kennwerte h und Nu beziehen sich nur auf Flächen mit
Wärmeübergang.

Test am 90°-Bogen DN50: Nur der Bogen F3 hat 60 °C, die geraden Rohre sind
adiabat. Erkannte beheizte Fläche: 184,8 cm². Das entspricht der
Torusfläche π·D·(π/2)·R = 185 cm². Q = 3,06 kW, Bilanzfehler 6·10⁻¹³.

**Mischen (mehrere Einlässe):** Bei mehr als einem Einlass erscheint
eine Tabelle mit einer Temperatur je Einlassfläche. Die Auswertung je
Öffnung enthält die massenstromgewichtete Temperatur. Test im T-Stück als
Mischer:

- F3 mit 20 °C und 107,7 l/min, F5 mit 60 °C und 52,3 l/min, Wand adiabat.
- Austritt F4: 33,079 °C.
- Massenstromgewichtete Mischtemperatur der Einlässe: 33,079 °C.
- Bilanzfehler 6·10⁻¹⁵.

Bei adiabater Wand bezieht sich die Bilanzprüfung auf den
Enthalpieaustausch zwischen den Einlassströmen.

Nicht berücksichtigt: Auftrieb, temperaturabhängige Stoffwerte, Wärmeleitung
in der Rohrwand (konjugierte Wärmeübertragung) und Strahlung.

### Ergebnisdarstellung

- Kennzahl-Kacheln über der Tabelle: Druckverlust, Volumenstrom, ζ, mit
  Wärmeübertragung zusätzlich Austrittstemperatur und Wärmestrom.
- Reiter „Verlauf entlang der Strömung“: Totaldruck, statischer Druck,
  Geschwindigkeit und Temperatur, gemittelt über 60 Stromlinien und
  aufgetragen über die Weglänge ab dem Einlass. Das funktioniert für jede
  Geometrie (Bogen, T-Stück) und zeigt, wo die Verluste entstehen. Beim
  T-Stück ist der Abfall am Abzweig deutlich sichtbar.
- 3D-Ansicht: neue Größen Temperatur und Wandwärmestromdichte. Die
  Wärmestromdichte wird automatisch auf der Wand dargestellt.
- Die Farbskala richtet sich nach den Zellwerten, damit Randwerte wie die
  Wandtemperatur sie nicht dominieren.
- Vergleichstabelle der Läufe: Spalten T-Austritt und Wärmestrom.
  Daneben ein Reiter „Diagramm“ mit Balken für Druckverlust und
  Austrittstemperatur je Lauf (grün: Prüfungen bestanden).
- „Tabelle als CSV …“: Die angezeigte Tabelle samt Prüfungen wird für
  Excel gespeichert (UTF-8, Semikolon).
- Stromlinien, Fehlerbehebung: Der Standard-Interpolator von VTK
  (punktbasiert) findet auf snappyHexMesh-Netzen mit hängenden Knoten
  falsche Zellen. Stromlinien liefen dadurch im Bogen geradeaus aus dem
  Gebiet. Jetzt wird zellbasiert interpoliert. Ergebnis am Bogen: Die
  Stromlinien erreichen den Auslass. Der Totaldruckverlust entlang der
  Stromlinien beträgt 271,8 Pa gegenüber 275,6 Pa massenstromgewichtet
  (vorher 54 Pa, weil die Linien abbrachen).
- Querschnitte bei STEP-Geometrien folgen dem Strömungsweg, das ist die
  längste von neun Stromlinien nahe der Einlassmitte, und stehen senkrecht
  zur Strömung. Vorher wurde stur senkrecht zur längsten Raumachse
  geschnitten, sodass im waagerechten Schenkel eines Bogens Längsschnitte
  entstanden.
- PDF-Bericht:
  - thermische Randbedingungen und Stoffwerte (c_p, λ)
  - Wärmeübertragungstabelle
  - Verlaufsdiagramm
  - Bilder von Temperatur und Wärmestromdichte

### Weitere Verbesserungen der 3D-Ansicht

- Feste Farbskala: Minimum und Maximum von Hand, vorbelegt mit dem
  Wertebereich der Größe. Damit lassen sich Bilder verschiedener Läufe
  vergleichen.
- Verschiebbarer Querschnitt:
  - Der Blick geht senkrecht auf den Schnitt (bei STEP-Geometrien entlang
    des Strömungswegs).
  - Angezeigt werden das Flächenmittel der Größe, bei der Temperatur
    zusätzlich das massenstromgewichtete Mittel, und der Volumenstrom durch
    den Schnitt.
  - Kontrolle am Bogen: 116,9 l/min, gleich dem Einlass.

### Geschwindigkeit und Speicherbedarf der Auswertung

Messung an einem Fall mit 400 000 Zellen und 1,2 Mio. Flächen:

| Schritt | vorher | jetzt |
|---|---|---|
| Netz einlesen | 6,2 s | 2,8–3,3 s (Flächen als flaches Array statt 1,2 Mio. Einzelarrays) |
| Feld U bzw. phi lesen | 2,4 s | 0,7 s (Listenende ohne Zeichen-für-Zeichen-Suche) |
| Flächen- und Zellgeometrie | 4,8 s, 1,3 GB | 1,9 s, 0,46 GB (blockweise, nur einmal berechnet) |
| Massenbilanz (erster Aufruf) | 14,4 s | 5,1 s |
| weitere Aufrufe | jeweils neu eingelesen | zuletzt gelesenes Netz zwischengespeichert |
| Energiegleichung, 130 000 Zellen | direkt 18 s, 1,5 GB | iterativ 6,8 s |

Das Ergebnis ist unverändert, z. B. Nu = 371,481 bzw. das Gesamtvolumen
identisch.

### Anlagenkennlinie (F8)

Für die Pumpenauslegung rechnet das Programm mehrere Einlassvorgaben auf
demselben Netz. Standard sind 50, 75, 100, 125 und 150 % der aktuellen
Vorgabe. Durch die konvergierten Punkte wird Δp = a·Q^b gelegt (kleinste
Quadrate in log-log). Nicht konvergierte Punkte werden ausgelassen und
gemeldet.

Für den Exponenten gilt: b ≈ 1 laminar, 1,75 … 2 turbulent. Liegt b
außerhalb 0,9 … 2,2, gilt das als unplausibel.

Beispiel 90°-Bogen DN50, Wasser, Netzstufe 2, Faktoren 0,5 / 1 / 1,5:

- Ergebnis: Δp ≈ 0,0754·Q^1,72 (Q in l/min, Δp in Pa).
- Größte Abweichung der Punkte: 0,6 %.
- Rechenzeit: 115 s einschließlich Vernetzung.
- Der Exponent passt zu turbulenter Rohrreibung (Blasius 1,75).

**Pumpe und Betriebspunkt:**

- Eingabe: Unter „Pumpenkennlinie …“ werden Datenblattwerte eingegeben
  (Q in m³/h, Förderhöhe H in m, Umrechnung Δp = ρ·g·H).
- Betriebspunkt: Schnittpunkt mit Δp = a·Q^b. Er erscheint als Kachel, im
  Diagramm und im PDF.
- Liegt er mehr als 5 % außerhalb der gerechneten Punkte, meldet das
  Programm „extrapoliert“.
- Beispiel: Pumpe 0,075 m bei 0 bis 0,02 m bei 15 m³/h → 9,9 m³/h bei
  495 Pa.

**PDF-Bericht für Kennlinie und Netzstudie:** Gespeicherte Netzstudien
werden beim Öffnen mit den aktuellen Kriterien neu bewertet. Eine vor der
GCI-Korrektur gespeicherte Studie zeigt damit nicht mehr fälschlich
„netzunabhängig“ an.

### Wandrauheit

- Eingabe: äquivalente Sandrauheit k_s, wählbar aus Richtwerten
  (Kunststoff, Edelstahl, Stahl neu/verzinkt/angerostet, Gusseisen) oder
  als eigener Wert.
- Wandfunktion: Bei Turbulenz `nutkRoughWallFunction` (Ks = k_s, Cs = 0,5).
- Referenz: Die Rohr-Validierung vergleicht mit Colebrook für k/D.

Validierung am turbulenten Referenzrohr (D = 50 mm, Re ≈ 50 000):

| k_s | k/D | k_s⁺ | f CFD | f Colebrook | Abweichung |
|---|---|---|---|---|---|
| 0,5 mm | 0,01 | ≈ 30 (voll rau) | 0,0393 | 0,0391 | +0,6 % |
| 0,1 mm | 0,002 | ≈ 5 (Übergang) | 0,0212 | 0,0265 | −20 % |

Im Übergangsbereich folgt die Wandfunktion Nikuradses Sandrauheit. Diese
bleibt bei k_s⁺ ≈ 5 nahezu glatt. Colebrook bildet dagegen den früheren
Übergang technischer Rohre ab.

Das Programm berechnet k_s⁺ vorab und warnt im Übergangsbereich
(2,25 < k_s⁺ < 25): Der Druckverlust ist dort eher eine Untergrenze. Weitere
Warnungen gibt es, wenn die wandnächste Zellschicht dünner als k_s ist oder
k/D über 0,05 liegt.

### Weitere Ergänzungen

- „Profil im Querschnitt“ (Ergebnis-Reiter): U, T und p entlang zweier
  Linien quer zur Strömung.
  - Im Bogen zeigt die Achse von innen (−) nach außen (+). Kontrolle in
    Bogenmitte: p innen −140 Pa, außen +418 Pa.
  - Laminar: u_max = 2·ū (Parabel).
- Wärmestrom und mittlere Wandtemperatur je STEP-Wandfläche.
- Nachprüfung mit den berechneten Temperaturen:
  - Stoffwert-Temperatur gegen die mittlere Fluidtemperatur (Warnung ab
    15 K)
  - Auftrieb mit tatsächlichem ΔT
  - bei Gasen: Dichteänderung durch Temperatur über 10 %
- Hydraulische Verlustleistung P = Q·Δp_t; Druckverlust zusätzlich in mbar.
- Hilfe-Menü: „Erste Schritte“, Anleitung Wärmeübertragung und ein
  Beispielprojekt mit einem Klick.

### Netzstudie: Wärmestrom und Fehler in der GCI-Bewertung

Mit eingeschalteter Wärmeübertragung bewertet die Netzstudie zusätzlich den
Wärmestrom. Die Studie gilt nur als bestanden, wenn Druckverlust *und*
Wärmestrom netzunabhängig sind.

Fehler gefunden: Die GCI-Formel nach Celik verwendet Beträge. Ändert sich
die Lösung bei Verfeinerung *zunehmend* (monoton divergent), lieferte sie
eine scheinbar hohe Ordnung und einen winzigen GCI. Beispiel am Bogen,
Stufe 1, 23 000 / 42 000 / 74 000 Zellen:

| Größe | Netz 1 | Netz 2 | Netz 3 | Bewertung |
|---|---|---|---|---|
| Δp_t | 268,2 Pa | 267,7 Pa | 252,5 Pa | vorher: GCI 0,2 % („netzunabhängig“); jetzt: netzabhängig, letzte Änderung 6 % |
| Wärmestrom | 13 035 W | 13 124 W | 13 071 W | ±0,3 % (oszillierend), netzunabhängig |

Dieser Fall wird jetzt erkannt (`GCIResult.divergent`) und als netzabhängig
gemeldet. Das gilt auch für die Netzstudie der Rohr-Validierung.

Der Druckverlust auf dem groben Netz (Stufe 1) ist also noch netzabhängig.
Die frühere Studie ab Stufe 2 (±0,9 %) bleibt davon unberührt.

### Geschwindigkeitsvektoren

Die neue Ansicht „Vektoren im Längsschnitt“ zeigt Pfeile auf einem
gleichmäßigen Raster in der Schnittebene. Die Geschwindigkeit wird dort
interpoliert, der Anteil senkrecht zur Ebene entfernt. Pfeillänge und Farbe
entsprechen dem Betrag. Damit sind Ablösungen sichtbar, beim T-Stück z. B.
das Totwassergebiet hinter dem Abzweig. Die Ansicht ist auch im PDF-Bericht
enthalten.

### Oberfläche nach SolidWorks-Flow-Vorbild

Aufteilung des Fensters:

- **Links oben:** Analysebaum.
  - *Eingabedaten:* Geometrie, Fluidbereiche, Fluid und Randbedingungen
    (je Einlass und Auslass ein Eintrag), Netz (Globales Netz, lokale
    Netze), Rechensteuerung.
  - *Ergebnisse:* Läufe, Schnittdarstellungen, Oberflächendarstellungen,
    Isoflächen, Strömungsbahnen, Kennwerte und Diagramme.
- **Links unten:** Eigenschaften des gewählten Eintrags.
- **Mitte:** große Grafik mit Standardansichten (Iso, Vorne, Oben, Rechts).

Ergebnis-Darstellungen sind einzelne Objekte. Man fügt sie per Rechtsklick
auf die Gruppe → „… einfügen“ ein; jedes Objekt lässt sich bearbeiten,
kopieren, löschen und über das Häkchen ein- oder ausblenden. Mehrere Objekte
erscheinen gemeinsam, und jede Größe hat eine einheitliche Farbskala. Die
Objekte werden im Projekt gespeichert und gelten für den jeweils angezeigten
Lauf.

- Schnittdarstellung: längs (Mittelebene), quer zur Strömung oder senkrecht
  zu x/y/z, mit Konturen, Vektoren oder beidem.
- Oberflächendarstellung: Wände, Deckkraft einstellbar.
- Isofläche: Wert frei wählbar.
- Strömungsbahnen: ab dem Einlass, Anzahl einstellbar.

### Fluidbereiche und Wärmetauscher

Mehrere Fluidvolumen (je eine STEP-Datei) mit eigenem Fluid, Einlass und
Einlasstemperatur. Rechenablauf:

1. Jeder Bereich wird getrennt vernetzt und mit simpleFoam gerechnet; die
   Strömungen beeinflussen sich nicht.
2. Danach werden die Energiegleichungen aller Bereiche in einem
   Gleichungssystem gelöst.

Die Trennwand ergibt sich so:

- **Erkennung:** Wandflächen zweier Bereiche, die sich gegenüberliegen
  (Abstand ≤ „max. Wandabstand“, Normalen entgegengesetzt), bilden die
  Trennwand.
- **Wanddicke:** aus dem Abstand der Flächen.
- **Wärmestrom je Netzfläche:** Q_f = G_f·(T_B − T_A) mit
  1/G_f = 1/(h_A·A) + t/(λ·A_m) + 1/(h_B·A·r).
  - h aus Wandfunktion bzw. λ/y
  - r = Flächenverhältnis der Trennwand (Rohr innen/außen)
- **Zuordnung:** Sie geht von der feiner vernetzten Seite aus. Andernfalls
  bekommen nur einzelne wandnahe Zellen der feinen Seite Wärme und der
  Übergang wird unterschätzt; im Test waren das −23 % statt −11 %.
- **Energieerhaltung:** exakt.

Weitere Anpassungen:

- Bezugsdurchmesser ist jetzt der hydraulische Durchmesser 4A/U. Ein
  Ringspalt hat damit 18 mm statt 33 mm; Kreisrohre bleiben unverändert.
- Der Startpunkt der Vernetzung wird auch bei ringförmigem Einlass gefunden.

Validierung am Doppelrohr-Wärmetauscher:

- Geometrie: Innenrohr D = 20 mm, Wand 1 mm Stahl, Mantel D = 40 mm,
  L = 0,5 m, Gegenstrom.
- Betrieb: Wasser 60 °C mit 0,5 m/s innen, 20 °C mit 0,3 m/s im Ringspalt.

| Größe | CFD Studio | Referenz |
|---|---|---|
| übertragene Wärme | 1450 W | ε-NTU mit Gnielinski: 1635 W; mit Ringspaltfaktor (VDI) ≈ 1580 W |
| Abweichung | −8 … −11 % | Einzelseiten gegen Gnielinski: innen −8,6 %, Ringspalt −7 % (Wandfunktion) |
| Energiebilanz | 10⁻⁹ | – |
| erkannte Wanddicke | 1,25 mm | 1,0 mm (Facettierung) |
| Rechenzeit über die Oberfläche | 187 s inkl. Vernetzung (57 000 + 246 000 Zellen) | – |

Grenzen:

- Die Trennwand ist nicht vernetzt: Sie wirkt nur als Widerstand t/λ, ohne
  Wärmeleitung entlang der Wand.
- Äußere Wände der weiteren Bereiche sind adiabat.
- Die Stoffwerte sind konstant.

## 3. Wärmetauscher aus Baugruppe (Fluide und Festkörper gekoppelt)

Analyseart „Baugruppe mit Fluiden und Festkörpern“ im Hauptfenster (`ui/cht_panel.py`,
`Project.analysis = "assembly"`, Einstellungen in `baugruppe.cfdcht` im Projektordner). Beim
STEP-Import erkennt CFD Studio Deckel (`assembly_ports`) und fragt nach der Analyseart; Werkzeugleiste
(Netz, Berechnung, Abbrechen), Protokoll und Statusleiste sind dieselben wie beim Einzelfluid.
Die Zerlegung meldet Stufen mit geschätzter Dauer (`stage_plan`, kalibriert ≈ 0,11 s je CAD-Fläche
für die Fragmentierung); daraus zeigt die Statusleiste Ladebalken und Restzeit. Netzaufteilung mit
`splitMeshRegions -cellZonesOnly`, damit ein Festkörper aus mehreren getrennten Teilen ein Bereich bleibt.

1. **Zerlegung** (`geometry/cht_geometry.py`): alle Körper der STEP-Baugruppe werden in einem
   Hüllquader fragmentiert (OpenCASCADE, parallel). Hohlräume ohne Kontakt zum Quaderrand sind
   innen; Öffnungen sind Flächen zu einem **Deckel** (Name „Deckel“/„Lid“ oder z. B.
   „Abgaseintritt“ bei einfachen Körpern). Hohlräume mit weniger als zwei Öffnungen und
   Splitter (< 0,1 % des größten Hohlraums) werden ausgeschlossen. Optional Halbmodell mit
   Symmetrieebene. Triangulierung mit OpenCASCADE (`cadquery-ocp`), kleine Löcher in den
   Bereichsoberflächen werden geschlossen.
2. **Netz** (`solver/cht_case.py`): ein snappyHexMesh-Lauf mit `locationsInMesh` für alle
   Bereiche, `splitMeshRegions`. Die Punkte liegen in der Mitte einer Netzzelle, die ganz im
   Bereich liegt (sonst landen sie in dünnen Wänden im Nachbarbereich). Optional gestreckte
   Zellen entlang der längsten Achse.
3. **Strömung** je Fluid mit simpleFoam (konstante Stoffwerte bei der mittleren Temperatur;
   Gas wird nachgerechnet, wenn die tatsächliche Mitteltemperatur > 15 K abweicht).
4. **Energie** (`solver/cht_energy.py`): alle Fluide und Festkörper in einem Gleichungssystem;
   Fluid–Festkörper: G = A/(1/h_Wandfunktion + d/λ), Festkörper–Festkörper: G = A/(d₁/λ₁ + d₂/λ₂).
   Konvektion in der „bounded“-Form (Maximumprinzip auch bei kleinen Kontinuitätsfehlern).

Validierung Doppelrohr (Stahlrohr 20/24 mm, Mantel 40 mm, wärmeübertragend 0,8 m, Rohrenden je
0,1 m überstehend; Luft 4 g/s 300 °C innen, Wasser 0,2 l/s 60 °C im Ringspalt, Gleichstrom;
Halbmodell, 1 × 1 × 4 mm an den Wänden, Rechenzeit 2 min):

| | CFD Studio | ε-NTU (Gnielinski beidseitig, VDI-Ringspaltfaktor) |
|---|---|---|
| Wärmestrom | 568 W | 517 W; mit Rippenwirkung der überstehenden Rohrenden 548 W |
| Abgas aus | 162 °C | 167 °C (mit Rippenwirkung) |
| Abweichung | +3,6 % | |
| Energiebilanz | 0,24 % | – |

OpenFOAM `chtMultiRegionSimpleFoam` (v2506, 3000 Iterationen, 2 Prozesse, 17 min) am selben
Doppelrohr: 545 W (ganzes Modell), Abgas aus 171 °C, ε = 0,55 – 4 % unter CFD Studio, 0,5 % unter
ε-NTU mit Rippenwirkung.

### Lochblech als poröses Medium (24.11.2026)

Das Testmodell ist das Doppelrohr mit einer 2-mm-Scheibe „Lochblech“ im
Innenrohr:

| Größe | Wert |
|---|---|
| Halbmodell, Netz | 2 mm, Stufe 1 |
| Abgas | 7,2 kg/h, 300 °C |
| Öffnungsverhältnis | 40 % |
| ζ nach Idelchik | 8,23 |

| Größe | Druckverlust |
|---|---|
| Δp_t ohne Lochblech | 66,0 Pa |
| Δp_t mit Lochblech | 1022 Pa |
| Anteil Lochblech, CFD | 956 Pa |
| Idelchik ζ·½ρv² | 1025 Pa |
| Abweichung | −6,7 % |

Die Zone wird aus ganzen Zellschichten gebildet. Der Beiwert f = ζ/t wird
deshalb mit der tatsächlichen Zonendicke gebildet (Spannweite der
Zellmittelpunkte plus Zellgröße). Mit der Dicke des Hüllquaders lag die
Rechnung bei +11,5 %.

### Grenzschichtzellen – Prüfung am Test-Wärmetauscher

Rohr-in-Rohr-Baugruppe, Grundzelle 1/20 der Breite, Stufe 2, Abgas 0,02 kg/s
bei 300 °C, Wasser 1 m³/h bei 60 °C:

| Größe | ohne Schichten | 3 Schichten |
|---|---|---|
| Zellen Abgas / Wasser | 136 k / 409 k | 163 k / 468 k |
| y⁺ Abgas (Mittel) | 40,6 | 4,9 |
| y⁺ Wasser (Mittel) | 26,2 | 6,8 |
| Wärmestrom | 826 W | 848 W (+2,6 %) |
| α Wasser | 4098 W/m²K | 5775 W/m²K |
| Bilanzfehler | 3,6 % | 2,6 % |

Die Schichten werden nach `splitMeshRegions` je Fluid-Teilnetz eingefügt
(snappyHexMesh nur `addLayers`). Wichtig ist `mergePatchFaces false`: ohne
diese Einstellung fasst snappyHexMesh Wandflächen zusammen (28 952 →
19 740), sie passen dann nicht mehr zu den Flächen der Festkörper, und die
Hälfte der Wand wird nicht gekoppelt (Wärmestrom fälschlich 431 W). Die
Flächenzahl der Wandpatches wird jetzt vor und nach dem Einfügen verglichen.

### Temperaturabhängige Stoffwerte und Kondensation

Beide sind unter *Rechensteuerung* schaltbar und gelten für den
CFD-Studio-Löser. Die Energiegleichung wird in Temperaturform gelöst
(ρ·c_p·u·∇T = ∇·(λ_eff ∇T)): c_p, λ und μ je Zelle aus dem letzten
Temperaturfeld (Picard-Iteration bis 0,2 % Änderung des Wärmestroms). Die
Strömung bleibt die der Strömungsrechnung. Die Bilanz rechnet mit dem
mittleren c_p zwischen Ein- und Austritt (Simpson).

Kondensation je Wandfläche: g = α/(c_p·Le^(2/3)), Le = 0,85;
ṁ'' = g·(Y_Kern − Y_sat(T_Wand)), Y_Kern = min(Y_ein, Y_sat(T_Zelle)).
Die Verdampfungswärme r(T_Wand) wird im angrenzenden Festkörper frei.
Insgesamt höchstens der zuströmende Dampf.

Test-Wärmetauscher, Erdgas-Abgas λ = 1,0, 0,004 kg/s bei 150 °C, Wasser
30 °C:

| Größe | ohne Kondensation | mit Kondensation |
|---|---|---|
| Wärmestrom ans Wasser | 125,0 W | 474,9 W |
| davon Kondensationswärme | – | 358,0 W |
| Kondensat | – | 0,54 kg/h (29 % des Dampfs) |
| Bilanzfehler | 0,25 % | 0,24 % |
| Durchläufe | 3 | 7 |

Gegenprobe: 0,54 kg/h · 2,40 MJ/kg = 357 W. Temperaturabhängige
Stoffwerte allein (Abgas 300 °C, 0,02 kg/s): 826,5 → 817,8 W (−1,1 %).

Für den OpenFOAM-Löser gibt es jetzt Startwerte aus dem letzten
CFD-Studio-Lauf (U, p absolut, k, ω, ν_t, T je Bereich).

### Störfall „Pumpe aus“ (instationär) und Schwerkraft

Störfall: implizites Euler-Verfahren für die gekoppelte Energie aller
Bereiche ab dem stationären Ergebnis. Die Strömungen sind eingefroren, das
stehende Fluid hat nur Wärmeleitung. Wärmekapazität: Fluide ρ·c_p, Festkörper
ρ·c_p des Werkstoffs. Die Zeitschritte wachsen geometrisch von 2 s bis zur
Dauer.

Test-Wärmetauscher, Abgas 300 °C strömt weiter, Wasser (60 °C, 3 bar)
steht:

| Zeit | Wasser max | Wasser Mittel |
|---|---|---|
| 0 s | 62,8 °C | 60,4 °C |
| 35 s | – | – |
| 600 s | 251 °C | 194 °C |

Die Siedetemperatur bei 3 bar (133,7 °C) wird an der heißesten Stelle nach
35 s erreicht. Sieden selbst ist nicht gerechnet, die Werte danach sind nur
ein Anhalt. Mit zwischengespeichertem Gleichungssystem sind die Ergebnisse
gleich (Kontrolllauf).

Mit dem OpenFOAM-Löser ist die Schwerkraft wählbar. Flüssigkeiten
werden dann mit Boussinesq gerechnet (β aus der Wasserdichte, 60 °C:
5,2·10⁻⁴ 1/K). Ein Kurztest mit stehendem Wasser läuft, die Dichte liegt
zwischen 929 und 983 kg/m³.

### Startwerte vom vorherigen Netz (mapFields)

Nach einer Neuvernetzung starten die Strömungen aus dem letzten stationären
Lauf statt aus der Ruhe. Je Bereich läuft OpenFOAM `mapFields` ohne
`-consistent`, mit leerem `patchMap` und leeren `cuttingPatches`. Übertragen
werden nur die Zellwerte, die Randbedingungen bleiben. Methode ist
`cellPointInterpolate`, ersatzweise `mapNearest`; OpenFOAM.com 2506 kennt
`cellVolumeWeight` nicht.

- **Quelle:** der jüngste Lauf mit allen Fluidbereichen, Netz und
  Strömungsfeld, ohne Störfälle. Das ist ein CFD-Studio-Lauf oder ein
  OpenFOAM-Lauf über seine Bereichsfälle aus `export_region_views`, die
  jetzt auch k, ω und ν_t enthalten.
- **Gleiches Netz:** Die Werte werden direkt gelesen.
- **OpenFOAM-Löser:** T wird von °C in K umgerechnet, p_abs = p_Auslass +
  ρ_Bezug·p_kin, für p und p_rgh.
- **Bei Übertragung** prüft CFD Studio die Zielgrößen frühestens nach 200
  statt 100 Iterationen.

Test-Wärmetauscher, grobes Netz (Grundzelle 1/20 der Breite, Lauf `run0`)
auf feines Netz (1/26; Abgas 134 k, Wasser 431 k, Stahl 352 k Zellen),
4 Kerne:

| Größe | feines Netz aus der Ruhe | feines Netz mit Übertragung |
|---|---|---|
| Abgas: Werte eingeschwungen nach | ≈ 110 Iterationen | ≈ 60 Iterationen |
| Abgas: beendet nach | 126 (Zielgrößen) | 226 (Mindestzahl 200) |
| Wasser: beendet nach | 651 (Grenze) | 651 (Grenze) |
| Rechenzeit gesamt | 727 s | 773 s |
| Wärmestrom | 826,4 W | 829,7 W (+0,4 %) |
| T aus Abgas / Wasser | 260,32 / 60,73 °C | 260,16 / 60,73 °C |
| Δp_t Abgas | 1040,1 Pa | 1038,8 Pa |
| Δp_t Wasser | 4711 Pa | 4769 Pa (Schwankung ±4 %) |

Die Ergebnisse sind gleich, die Abweichungen liegen in der Schwankung der
Wasserströmung.

Auf diesem kleinen Fall bringt die Übertragung keine Zeit:

- Das Abgas konvergiert schon aus der Ruhe schnell. Die Mindestzahl von 200
  Iterationen frisst den Gewinn auf (eingeschwungen nach etwa 60 statt
  110 Iterationen).
- Die Wasserströmung ist instationär (Wirbel im Mantel). Sie läuft in
  beiden Fällen bis zur Iterationsgrenze.

### Wärmeübergang in Staupunkten

**Ursache:** Die thermische Wandfunktion des CFD-Studio-Lösers bildete
ihr Geschwindigkeitsmaß aus der Wandschubspannung (u_τ). Im Staupunkt geht
die Wandschubspannung gegen null, damit auch der Wärmeübergang, obwohl er
dort physikalisch am größten ist. OpenFOAM
(`alphatJayatillekeWallFunction`) nutzt u* = C_μ^¼·√k. Das bleibt im
Staupunkt groß.

**Änderung:** Der CFD-Studio-Löser verwendet jetzt u* = max(u_τ,
C_μ^¼·√k). Die Validierung im geraden Rohr bleibt unverändert:

| Fall | u_τ (bisher) | nur C_μ^¼·√k | max (neu) | Gnielinski mit Einlauf |
|---|---|---|---|---|
| heat_turbulent, Re 49 825, Pr 7 | Nu 328,4 (−8,8 %) | Nu 321,4 (−10,8 %) | Nu 328,4 (−8,8 %) | 360,2 |

Der OpenFOAM-CHT-Fall rechnet die Fluidwände jetzt ebenfalls mit der
Spalding-Wandfunktion für ν_t, wie der CFD-Studio-Löser. Bisher lief er mit
`nutkWallFunction`; der Abgasbereich liegt mit y⁺ ≈ 11 genau im
Übergangsbereich.

### Konvektion der Energie 2. Ordnung

Bisher diskretisierte der CFD-Studio-Löser die Konvektion in der
Energiegleichung mit Aufwind 1. Ordnung. Das ist robust, verschmiert aber
Temperaturfronten (numerische Diffusion).

Neu ist ein begrenztes Verfahren 2. Ordnung als verzögerte Korrektur:

- Flächenwert T_f = T_U + δ mit δ = ∇T_U·(x_f − x_U), begrenzt zwischen
  T_U und T_D (keine neuen Extrema).
- Die Korrektur ṁ·c_p·δ ist konservativ: Die aufnehmende Zelle gewinnt,
  die stromaufliegende verliert. Die Energiebilanz bleibt dadurch
  geschlossen.
- Die Korrektur läuft in denselben Durchläufen wie die
  temperaturabhängigen Stoffwerte. Sie ist schaltbar unter
  *Rechensteuerung* (Standard: an).

**Rohrvalidierung:** unverändert. Im geraden Rohr spielt numerische
Diffusion kaum eine Rolle.

| Fall | Aufwind | 2. Ordnung | Referenz |
|---|---|---|---|
| heat_turbulent, Re 49 825 | Nu 328,4 (−8,8 %) | Nu 328,5 (−8,8 %) | Gnielinski mit Einlauf 360,2 |
| heat_laminar, Re 100 | Nu 3,800 (+3,9 %) | Nu 3,799 (+3,9 %) | Graetz 3,657 |

**Test-Wärmetauscher**, nur Energie, Strömungen übernommen, konstante
Stoffwerte:

| Netz | Q Aufwind | Q 2. Ordnung | T aus Abgas Aufwind / 2. Ordnung |
|---|---|---|---|
| grob (1/20) | 831,0 W | 814,5 W | 260,10 / 260,89 °C |
| fein (1/26) | 829,9 W | 813,0 W | 260,16 / 260,96 °C |

Die 2. Ordnung senkt den Wärmestrom um 2,0 %. Aufwind überschätzt ihn
also durch numerische Diffusion leicht. Die Änderung grob → fein ist bei
beiden Verfahren klein (−0,1 % bzw. −0,2 %). Der Bilanzfehler des groben
Netzes steigt von 3,6 % auf 4,6 %. Er kommt aus der Wasserströmung, deren
Massenbilanz nicht konvergiert ist, und fällt auf dem feinen Netz auf
2,2 %.
