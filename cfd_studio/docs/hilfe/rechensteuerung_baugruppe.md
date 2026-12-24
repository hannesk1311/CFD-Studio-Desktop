# Rechensteuerung (Baugruppe)

**Wozu:** Löser und Physik wählen.

## Löser

| Löser | Eigenschaften |
|---|---|
| **OpenFOAM chtMultiRegionSimpleFoam** (Standard) | alles in einem Löser mit temperaturabhängiger Dichte. Abgas-c_p, -λ und -μ kommen temperaturabhängig aus Cantera. Langsamer, beim Gas-Druckverlust verbindlich |
| **CFD Studio** | OpenFOAM rechnet die Strömungen, CFD Studio die gekoppelte Wärme. Schnell. Für Wärmestrom und Temperaturen gut geeignet, z. B. für Vorstudien |

Neue Projekte rechnen mit OpenFOAM. Bestehende Projekte behalten den
gespeicherten Löser; umstellen unter *Rechensteuerung → Löser*.

Dazu kommen **Prozessorkerne** (höchstens die physischen Kerne, virtuelle bringen nichts) und **Iterationen** (Obergrenze, nur OpenFOAM). Wann die Rechnung endet und wie oft
sie speichert, steht gesammelt unter [Berechnungsoptionen](berechnungsoptionen.md).

## Schalter

| Schalter | Wirkung | Standard |
|---|---|---|
| Temperaturabhängige Stoffwerte je Zelle | c_p, λ, μ je Zelle aus ihrer Temperatur. Genauer bei großen Temperaturunterschieden | an |
| Energie: Konvektion 2. Ordnung (genauer) | weniger numerische Verschmierung, Ergebnis hängt weniger vom Netz ab | an |
| Kondensation rechnen | Kondensat und Verdampfungswärme an Wänden unter dem Taupunkt, siehe [Kondensation](kondensation.md) | aus |
| Abgetrennte Bauteilteile ankoppeln | Inseln über die CAD-Kontaktfläche wärmeleitend verbinden | an |
| Startwerte vom vorherigen Netz übernehmen | Start aus dem letzten Lauf, auch nach Neuvernetzung. Spart viele Iterationen | an |
| Schwerkraft | Auftrieb, nur mit dem OpenFOAM-Löser | aus |
| Strahlung | nur OpenFOAM: aus, P1 (schnell) oder fvDOM (genauer, langsam); Strahlung zwischen Gas und Wand | aus |
| Emissionsgrad Wand / Absorption Gas | Eingaben zur Strahlung; die Absorption ist ein Richtwert (0,5 1/m) und sollte für das Gas geprüft werden | 0,8 / 0,5 |
| Turbulenzmodell | nur OpenFOAM: k-ω SST (Standard), k-ε, Realizable k-ε, RNG k-ε, k-ω (Wilcox), Spalart-Allmaras, Launder-Sharma k-ε, v²-f, k-ω SST γ-Reθ oder laminar | k-ω SST |
| Wärmestrom konvergiert bei | nur OpenFOAM: Die Rechnung endet vorzeitig, wenn sich der Wärmestrom jedes Fluids im Analysefenster (20 % der Iterationen, 50 bis 300) um weniger als diesen Wert ändert. „aus“: nur Druckverlust und Geschwindigkeit | 0,5 % |

**Auswertung bei OpenFOAM:** Während der Rechnung schreibt OpenFOAM je Fluid Totaldruck (massenstromgemittelt) und
Statischdruck an Ein- und Austritt, die höchste Geschwindigkeit und die Temperaturextrema. Daraus kommen der
Totaldruckverlust (früher nur der statische), die maximale Geschwindigkeit und die Zielgrößen im Ergebnis.
Wandwärmestromdichte und y⁺ gibt es bei OpenFOAM-Läufen noch nicht, sie bleiben dem CFD-Studio-Löser vorbehalten.

**Strahlung:** Bei heißem Abgas (ab etwa 400 °C) kann Strahlung merklich zum Wärmeübergang beitragen. P1 ist
robust und schnell, fvDOM rechnet genauer, kostet aber ein Mehrfaches an Zeit. Nur Gas↔Wand wird erfasst; ein
Strahlungsaustausch zwischen Wänden (viewFactor) ist nicht eingebaut. Die Ergebnisse sind nicht gegen Messwerte
validiert.

**Neue Modelle (ungeprüft gegen eine echte OpenFOAM-Rechnung):** Spalart-Allmaras und k-ω (Wilcox) laufen mit
Wandfunktionen. Launder-Sharma k-ε, v²-f und k-ω SST γ-Reθ (Übergang laminar → turbulent) lösen die Wand
auf und brauchen y⁺ ≈ 1; mit den Standard-Grenzschichtzellen sind sie ungenau. Das Ergebnis immer mit k-ω SST
gegenprüfen.

**Turbulenzmodell wählen:** k-ω SST ist für Wandströmung und Wärmeübergang die sicherste Wahl. Zum Gegenprüfen
rechnest du denselben Fall mit Realizable k-ε und stellst beide Läufe unter „Läufe vergleichen“ gegenüber.
Weichen Wärmestrom oder Druckverlust stark ab (mehr als etwa 5 %), hängt das Ergebnis vom Modell ab und
man sollte vorsichtig sein. „laminar“ nur bei kleinen Reynoldszahlen (unter etwa 2000). Das Modell wirkt nur
mit dem OpenFOAM-Löser; der CFD-Studio-Löser rechnet mit seinem eigenen.

## Tipps

- Mit allen Schaltern auf Standard sind die Ergebnisse am genauesten.
- Haben sich nur Werkstoffe oder Wandbedingungen geändert, übernimmt CFD
  Studio die Strömung und rechnet nur die Wärme neu. Das geht viel
  schneller.

## Abgebrochene OpenFOAM-Rechnung fortsetzen

OpenFOAM speichert höchstens alle 200 Iterationen (änderbar unter
[Berechnungsoptionen](berechnungsoptionen.md), Reiter *Speichern*). Nach einem Absturz, `wsl --shutdown` oder Abbruch rechnet
**„Abgebrochene OpenFOAM-Rechnung fortsetzen …“** (Knopf auf dieser Seite oder Rechtsklick auf den
Lauf) ab dem letzten gespeicherten Stand weiter – mit derselben Prozesszahl wie beim Start.

## Startwerte für OpenFOAM

Gibt es keinen früheren Lauf, rechnet OpenFOAM zuerst nur die Strömung jedes Fluids. Die Starttemperaturen schätzt
CFD Studio aus den Eintrittstemperaturen. Danach rechnet OpenFOAM Strömung und Wärme gekoppelt. Ohne diese Startwerte
konnte die Rechnung bei großem Gasdurchsatz instabil werden. Einzugeben ist dafür nichts.

Steht die Strömung, folgen die Temperaturen ab einer festen Iteration schneller. Sind alle Ziele konvergiert, endet die
Rechnung erst, wenn auch die Wärmebilanz jedes Fluids und jedes Festkörpers auf 3 % aufgeht (nicht geprüft bei Strahlung
und Kondensation).

## Periodisches Interface (cyclic / cyclicAMI)

Zwei Öffnungen eines Fluids lassen sich als periodisches Paar koppeln (Setup-Felder `periodic_pair`, `periodic_kind`, `periodic_axis`). Statt Ein- und Auslass entstehen zwei gekoppelte Patches; die Strömung treibt `meanVelocityForce` mit der mittleren Geschwindigkeit aus Durchsatz und Eintrittsfläche.

- `cyclic`: beide Seiten haben deckungsgleiche Netze.
- `cyclicAMI`: Netze dürfen verschieden sein (Interpolation über die Flächen).

Nicht gegen eine echte OpenFOAM-Rechnung geprüft: Fallaufbau und createPatch-Eintrag sind getestet, ein Lauf steht aus. Eine Oberflächen-Auswahl gibt es noch nicht (nur Setup-Datei und KI-Assistent).

## Partikel (Lagrange)

Für Fluide mit Ruß oder Staub lässt sich die Abscheidung an der Wand berechnen: in der Fluidtabelle in der Zeile „Partikel (Lagrange)“ auf den Knopf klicken, „Partikel mitrechnen“ einschalten und Durchmesser (µm, mehrere Größenklassen mit Komma), Dichte, Beladung (mg/m³) und das Wandverhalten (haftet / prallt ab) angeben.

Nach der Strömung eines Fluids verfolgt OpenFOAM (`icoUncoupledKinematicParcelFoam`) die Partikel im fertigen Geschwindigkeitsfeld. Sie werden am Einlass eingebracht, vom Gas mitgerissen (Kugelwiderstand) und an der Wand abgeschieden oder am Auslass hinausgetragen. In turbulenten Strömungen kommt die turbulente Dispersion nach k dazu. Die Ergebnisse stehen im Reiter „Ergebnisse“ unter dem Fluid:

- Abscheidegrad (Massenanteil) insgesamt und je Größenklasse
- Abscheiderate in g/h (ganzes Bauteil) und mittlere Rate je Wandfläche in g/(m²·h)
- Bereich der Strömungsachse mit der meisten Ablagerung
- Orte der Ablagerung als Tabelle `partikel/ablagerung.csv` im Fluidordner des Laufs (x, y, z, Durchmesser, Masse), in ParaView über „Tabelle zu Punkten“ darstellbar

**Grenzen**
- Einwegkopplung: Die Partikel ändern Gas, Druckverlust und Wärmeübergang nicht, und die Ablagerung wächst nicht als Schicht (kein Fouling-Widerstand aus dem Ergebnis). Der Verschmutzungswiderstand R_f bleibt eine Eingabe.
- Haftung: Jedes Partikel, das die Wand erreicht, haftet bzw. prallt mit der Stoßzahl ab. Eine Haftwahrscheinlichkeit (Temperatur, Feuchte, Rußart) gibt es nicht.
- Partikel ohne Trägheit und ohne Dispersion erreichen eine Haftwand nicht, weil die Normalgeschwindigkeit dort gegen null geht. Bei kleinen Partikeln in turbulenter Strömung entscheidet daher die Dispersion; sie ist ein Standardmodell und wurde hier nicht an Messungen geprüft. Die Zahlen sind eine Größenordnung für den Vergleich von Varianten, kein Messwert.
- Der Fluidfall braucht einen Einlass; für periodische Gebiete wird nichts gerechnet. Nur beim eigenen Löser (Strömung je Fluid), nicht bei `chtMultiRegionSimpleFoam`.
- Die Gasdichte ist die der Strömungsrechnung (mittlere Temperatur); Gas mit stark veränderlicher Dichte siehe Ergebnisqualität.
- Bleiben Pakete im Gebiet (Rückströmzonen), meldet die Ergebnisqualität den Rest.
