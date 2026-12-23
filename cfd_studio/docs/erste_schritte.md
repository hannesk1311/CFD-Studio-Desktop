# Erste Schritte mit CFD Studio

## 1. Ausprobieren in fünf Minuten

1. **Hilfe → Beispielprojekt öffnen (90°-Rohrbogen)**. Das Programm legt ein
   Projekt im Ordner `CFD_Studio_Projekte` an und lädt den Bogen.
2. **Netz erzeugen** (F6, Befehlsleiste → *Berechnung*). Für den ersten Versuch reicht
   Netzstufe 2. Das dauert je nach PC etwa eine halbe bis zwei Minuten.
3. **Berechnung starten** (F5) und im Fenster **Ausführen** den Knopf
   **Ausführen**. Im Rechenmonitor rechts, Reiter *Residuen*, siehst du, wie
   die Rechnung konvergiert.
4. Reiter **Ergebnisse**: Oben stehen die wichtigsten Zahlen, darunter alle
   Prüfungen. Ein grünes ✔ heißt bestanden.
5. Reiter **3D-Ansicht**: Ansicht und Größe wählen, z. B. *Stromlinien* oder
   *Vektoren im Längsschnitt*.

## 1b. Ergebnisse darstellen (wie in SolidWorks Flow)

Links im Analysebaum unter **Ergebnisse**:

- Rechtsklick auf *Schnittdarstellungen* (oder *Oberflächendarstellungen*,
  *Isoflächen*, *Stromlinien*) → „… einfügen“.
- Unten links die Eigenschaften einstellen: Größe, Ebene, Lage, Konturen
  oder Vektoren. Die Grafik ändert sich sofort.
- Das Häkchen am Eintrag blendet ihn ein oder aus. Mehrere Darstellungen
  erscheinen gleichzeitig.
- Unten rechts in der Grafik: Iso, Vorne, Oben, Rechts.
- Zahlen statt Bilder: *Punkt-*, *Flächen-* und *Volumenparameter* und
  *XY-Darstellungen*, siehe [Ergebnisparameter](hilfe/ergebnisparameter.md).

## 1c. Wärmetauscher ausprobieren

**Hilfe → Beispiel Wärmetauscher öffnen** legt einen
Doppelrohr-Wärmetauscher an:

- innen warmes Wasser 60 °C
- außen kaltes Wasser 20 °C im Gegenstrom

Dann „Berechnung starten“ (einige Minuten). Unter *Kennwerte und Diagramme*
stehen übertragene Wärme, Wirkungsgrad und die Temperaturen beider Seiten.
Für einen eigenen Wärmetauscher unter **Fluid-Teilgebiete** für jede Seite ein
Fluidvolumen (STEP) hinzufügen.

## 1d. Wärmetauscher aus einer Baugruppe (mit Festkörpern)

Für echte Wärmetauscher mit Wänden, Rippen und mehreren Werkstoffen, so wie
in SolidWorks Flow Simulation mit „Wärmeleitung in Festkörpern“:

Alles läuft im normalen Hauptfenster, mit derselben Befehlsleiste wie bei
einem einzelnen Fluid – es gibt nur mehr Einstellungen (Fluidteilräume,
Werkstoffe der Festkörper).

1. **Neues Projekt** mit dem Assistenten in einem Ordner **ohne
   Leerzeichen**, z. B. `C:\Users\<Name>\CFD_Studio_Projekte` – genau wie bei
   einer einfachen Rohrströmung. Eine eigene Baugruppen-Funktion gibt es nicht.
2. Im Assistenten das **STEP-Modell** wählen (oder später **STEP importieren**):
   die STEP-Baugruppe, am besten mit **Deckeln an allen
   Öffnungen** (wie für SolidWorks). Die Deckel heißen „Deckel…“/„Lid…“ oder
   nach ihrer Funktion, z. B. „Abgaseintritt“, „Wasseraustritt“. CFD Studio
   erkennt die Baugruppe am Import **selbst** und stellt ohne Rückfrage auf
   „Fluide und Festkörper“ um. Bei einer mehrteiligen Datei ohne Deckel
   fragt es nur: „Baugruppe“ (empfohlen, offene Rohrenden werden zu Ein- und
   Auslässen) oder „Ein Körper“ (alles vereinigen, nur Strömung).
   - *Modell* (Analysebaum → Baugruppe): ganz oder als Halbmodell mit
     Symmetrieebene (dann gelten die Volumenströme für die Hälfte, wie in
     SolidWorks). Nach einer Änderung „Baugruppe zerlegen“ drücken.
   - *Teile weglassen*: z. B. „Lochblech“ – deren Raum wird Fluid.
   - Die Zerlegung dauert bei großen Baugruppen einige Minuten und läuft nur
     einmal. Der **Ladebalken** unten rechts zeigt den Fortschritt und die
     geschätzte Restzeit.
3. Im **Analysebaum** links:
   - *Fluid-Teilgebiete* und *Randbedingungen*: je Fluid Gas oder Flüssigkeit,
     Einlass- und Auslassdeckel, Massen- oder Volumenstrom, Eintrittstemperatur.
   - *Festkörpermaterialien*: Werkstoff je Bauteil (Alu, Stahl, Edelstahl, Kupfer …)
     oder „nicht rechnen“.
   - Der **Analysebaum** ist genauso aufgebaut wie bei einem einzelnen
     Fluid: *Geometrie*, *Fluid-Teilgebiete*, *Festkörpermaterialien*,
     *Randbedingungen* (Einlässe, Auslässe, Wandbedingungen), *Ziele*,
     *Netz*, *Rechensteuerung*; unter *Ergebnisse* die *Läufe*, *Schnitt-* und
     *Oberflächendarstellungen*, *Stromlinien*, *Ergebnisparameter*,
     *Bericht* und *Kennwerte und Diagramme*.
   - *Netz*: Grundzelle und Verfeinerung. In engen Spalten mindestens drei
     Zellen; bei langen geraden Kanälen „Streckung längs“ 2–4.
     - **Grenzschichtzellen** (z. B. 3): dünne, wandparallele Zellschichten
       an allen Fluidwänden. Sie machen Wärmeübergang und Druckverlust
       genauer, kosten aber Zellen und Vernetzungszeit. Die Netztabelle zeigt,
       auf wie viel Prozent der Wand die Schichten entstanden sind.
     - **Speicherprüfung**: Vor dem Vernetzen schätzt CFD Studio aus dem
       vorhandenen Netz die neue Zellzahl und den Arbeitsspeicher (≈ 1,5 GB je
       Million Zellen) und warnt, wenn er nicht reicht.
     - **Netzstudie (3 Netze)** (Rechtsklick auf „Netz“ oder F7): drei
       Grundzellen, je Richtung 1,3-fach feiner. Jedes Netz wird erzeugt und
       gerechnet, die feineren starten aus dem Ergebnis des gröberen. Der
       Reiter „Netzstudie“ zeigt für Wärmestrom, Austrittstemperaturen,
       Druckverluste und die höchste Festkörpertemperatur, ob das Ergebnis
       netzunabhängig ist (GCI < 5 %), und einen extrapolierten Wert für ein
       unendlich feines Netz. Das ist der übliche Nachweis für saubere
       CFD-Ergebnisse.
     - **Netz anzeigen**: Längs- oder Querschnitt durch das Netz aller
       Bereiche mit Zellkanten (auch per Doppelklick auf „Netz“ im Baum).
   - *Rechensteuerung*: hier wählst du den **Löser**:
     - *CFD Studio* (Standard, schnell): OpenFOAM rechnet die Strömung
       aller Fluide gleichzeitig, CFD Studio die gekoppelte Wärmeleitung.
     - *OpenFOAM chtMultiRegionSimpleFoam*: alles in einem Löser mit
       temperaturabhängiger Dichte – genauer bei sehr großen
       Temperaturunterschieden, aber viel langsamer.
     Außerdem die Zahl der Prozesse (Kerne) und die Zielgrößen.
     - **Temperaturabhängige Stoffwerte je Zelle** (Standard: an): c_p,
       Wärmeleitfähigkeit und Viskosität von Abgas/Luft und Wasser werden in
       jeder Zelle aus ihrer Temperatur bestimmt statt bei der mittleren
       Temperatur. Genauer bei großen Temperaturunterschieden, die Rechnung
       läuft dafür 2–4 Durchläufe.
     - **Kondensation rechnen** (Standard: aus): An Wänden unter dem
       Taupunkt kondensiert Wasserdampf aus dem Abgas. CFD Studio berechnet
       die Kondensatmenge (kg/h) und die frei werdende Verdampfungswärme
       (Brennwertnutzen); sie steht unter „Kondensation“ in den Ergebnissen.
       Voraussetzung: beim Abgas einen Brennstoff wählen. Näherung: Wärme-
       und Stoffübergang nach Chilton-Colburn, der Dampfgehalt im Kern wird
       nicht abgereichert (eher etwas zu viel Kondensat).
     - **Schwerkraft** (nur OpenFOAM-Löser): Richtung „nach unten“ wählen,
       dann rechnet OpenFOAM Auftrieb mit – z. B. Wasserseite bei stehender
       Pumpe (Volumenstrom fast 0). Wasser wird dazu mit der
       Boussinesq-Näherung gerechnet (Dichte linear in der Temperatur).
     - **Startwerte vom vorherigen Netz übernehmen** (Standard: an): Die
       Rechnung startet aus den Ergebnissen des letzten Laufs statt aus der
       Ruhe – auch nach einer Neuvernetzung, z. B. mit feinerer Grundzelle
       oder Grenzschichtzellen. CFD Studio überträgt Geschwindigkeit, Druck,
       Turbulenz und Temperaturen mit OpenFOAM `mapFields` auf das neue Netz
       (Fluide: U, p, k, ω, ν_t, T; Festkörper: T). Das gilt für beide Löser;
       beim OpenFOAM-Löser werden die Einheiten umgerechnet (T in K, Druck
       absolut). Typischer Ablauf einer Netzstudie: grob rechnen, dann
       Grundzelle verkleinern oder Grenzschichten einschalten und erneut
       „Berechnung starten“ – das feine Netz braucht deutlich weniger
       Iterationen. Das alte Netz muss dafür nicht aufgehoben werden: jeder
       Lauf enthält sein Netz (`<Lauf>/<Bereich>/constant/polyMesh`).
       Passt der letzte Lauf nicht (andere Bereiche, z. B. nach neuer
       Zerlegung) oder schlägt die Übertragung fehl, startet die Rechnung
       normal; das Protokoll meldet das. Damit die übertragenen, schon guten
       Felder keine verfrühte „Konvergenz“ vortäuschen, prüft CFD Studio die
       Zielgrößen dann frühestens nach 200 Iterationen.
   - *Stoff, Verschmutzung, Taupunkt* (Seite „Fluide“):
     - Stoff: Wasser bzw. Luft/Abgas (temperaturabhängig) oder ein Stoff
       aus der Datenbank, z. B. Wasser-Glykol oder Thermalöl.
     - Verschmutzung: ein Belag auf allen Wänden dieses Fluids, z. B.
       „Dieselabgas, Rußbelag ca. 0,1 mm“ (R_f = 0,0025 m²K/W) oder Kalk.
     - Brennstoff und Luftzahl λ beim Abgas: Daraus werden
       Wasserdampfanteil und Taupunkt berechnet. Die Ergebnisse zeigen die
       Wandfläche unter dem Taupunkt (Kondensat), die Darstellung
       „Taupunkt“ markiert sie blau.
   - **Betriebspunkt mit Pumpe oder Gebläse**: eine Parameterstudie über
     den Massen- oder Volumenstrom rechnen (Rechtsklick auf „Ergebnisse“ →
     „Parameterstudie …“, z. B. 0,5 / 1 / 1,5 / 2 m³/h), dann im Reiter
     „Parameterstudie“ **Pumpen-/Gebläsekennlinie …** drücken und die
     Datenblattwerte eingeben (Wasser: Förderhöhe in m, Gas: Druck in Pa).
     CFD Studio schneidet die Kennlinie mit der Anlagenkennlinie und zeigt
     den Betriebspunkt mit Wärmestrom und Austrittstemperaturen.
   - **Störfall: Pumpe/Gebläse aus** (Rechtsklick auf einen Lauf): ab dem
     stationären Ergebnis steht ein Fluid, die anderen strömen weiter.
     CFD Studio rechnet die Temperaturen über der Zeit (Reiter
     „Zeitverlauf“) und meldet, wann eine Flüssigkeit die Siedetemperatur
     beim Auslassdruck erreicht – z. B. Wasserseite eines Abgaswärmetauschers bei
     Pumpenausfall, Abgas strömt weiter. Näherung: stehendes Fluid nur mit
     Wärmeleitung (Auftrieb wird nicht gerechnet), Sieden selbst nicht.
   - **Ergebnisqualität** (ganz oben in der Ergebnistabelle, auch im Bericht):
     Konvergenz jeder Strömung, Energiebilanz, ungekoppelte Wandflächen und
     Gas-Dichteänderung – grün „in Ordnung“, orange „prüfen“, rot „nicht
     belastbar“. Die Checkliste dazu: Hilfe → „Leitfaden saubere
     CFD-Ergebnisse“.
   - **Referenzwerte** (Ergebnisseite oder Rechtsklick auf einen Lauf):
     Vergleichswerte aus SolidWorks oder einer Messung eingeben (z. B. Wasser
     aus 64,1 °C, Abgas aus 85,7 °C). Jeder Lauf zeigt dann die Abweichung
     (Temperaturen in K, sonst in %), auch im Bericht. Beim Halbmodell lässt
     sich angeben, dass der Wärmestrom der Referenz für das ganze Bauteil
     gilt.
   - **Hinweis zum Gas-Druckverlust**: Kühlt ein Gas stark ab (Dichte
     ändert sich um mehr als den Faktor 1,25), rechnet der CFD-Studio-Löser
     den Druckverlust nur grob, weil er die Strömung mit konstanter Dichte
     rechnet. Die Ergebnisse weisen darauf hin; für den Druckverlust dann den
     OpenFOAM-Löser nehmen.
   - **Wand y⁺** (Ergebnisse, Reiter in der Mitte und Darstellung in 3D):
     y⁺ zeigt, wie fein das Netz an der Wand im Verhältnis zur Grenzschicht
     ist. y⁺ ≲ 5: Grenzschicht aufgelöst (am genauesten). y⁺ 30–300:
     Wandfunktion, gut geeignet. 5–30: Übergangsbereich, zulässig, aber am
     ungenauesten – dann Grenzschichtzellen einschalten oder feiner
     vernetzen.
   - *Kontakte* (Seite „Festkörper“, Tabelle unten): Die Tabelle listet
     alle sich berührenden Bauteilpaare. Ohne Angabe sind sie ideal
     verbunden. Für verschraubte oder gedichtete Verbindungen wählst du
     einen Kontaktwiderstand:
     - Wärmeleitpaste: 5·10⁻⁵ m²K/W
     - Metall/Metall verschraubt: 5·10⁻⁴ m²K/W
     - Metall/Dichtung verpresst: 10⁻³ m²K/W
     - Luftspalt: 3·10⁻³ m²K/W
     - thermisch getrennt
     - eigener Wert

     In der Spalte **„Belag R_f“** der Werkstofftabelle kannst du einen
     Belag nur auf einzelnen Bauteilen vorgeben, z. B. Ruß nur auf den
     Rippen. Er ersetzt dort die Verschmutzung des Fluids.
     Die Dichtung bekommt oben einen Dichtungswerkstoff (Graphit,
     Faserstoff, Glimmer). Bauteile mit Kontaktwiderstand werden eigene
     Bereiche, deshalb erzeugt die nächste Rechnung das Netz neu. In den
     Ergebnissen steht je Kontakt der Wärmestrom und der Temperatursprung.
   - *Wand-Randbedingungen* (Analysebaum → Eingabedaten, Rechtsklick
     „Wandbedingung hinzufügen“): Ohne Bedingung sind alle Außenflächen
     adiabat, also wärmedicht. Mögliche Arten:
     - feste Temperatur
     - Wärmestromdichte (W/m²)
     - Wärmestrom gesamt (W), z. B. ein Heizband
     - Wärmeübergang an die Umgebung: fester Wert h oder natürliche
       Konvektion in Luft (wird berechnet), dazu Strahlung (Emissionsgrad ε),
       eine Dämmschicht (Dicke, λ) und ein Übergangswiderstand

     Fertige Vorlagen gibt es für:
     - ruhende Luft, blank oder lackiert
     - Wind
     - 30 mm Mineralwolle

     Die Flächen hakst du je Bauteil an; „In 3D zeigen“ markiert sie rot.
     Bei einem Halbmodell gilt ein vorgegebener Wärmestrom nur für die
     Hälfte.
4. **Berechnung starten**. Haben sich seit dem letzten Lauf nur Werkstoffe
   oder Wandbedingungen geändert, übernimmt CFD Studio die Strömung aus
   diesem Lauf und rechnet nur die Wärme neu. Das ist ein Vielfaches
   schneller. Löser:
   - *CFD Studio* (Voreinstellung): Strömung je Fluid, dann Wärme in Fluiden
     und Festkörpern gemeinsam. Schnell, Stoffwerte bei der mittleren
     Temperatur.
   - *OpenFOAM chtMultiRegionSimpleFoam*: Stoffwerte temperaturabhängig,
     deutlich langsamer.
5. **Ergebnisse** (Lauf im Analysebaum anklicken). Die Tabelle ist in
   Abschnitte gegliedert:
   - *Fluide*: Ein-/Austrittstemperatur, Wärmestrom, Druckverlust,
     Massenstrom, Wandtemperatur, Wärmeübergangskoeffizient α, bei Wasser
     die Siedetemperatur.
   - *Wärmeübertragung*: Wärmestrom (bei Halbmodellen auch für das ganze
     Bauteil), ε, NTU, Grädigkeiten.
   - *Wärmedurchgang*: ΔT_log, **kA** und **Wärmedurchgangskoeffizient k**
     (je auf die Fläche einer Fluidseite bezogen). Dazu die Aufteilung der
     Widerstände: Welche Seite bremst den Wärmeübergang am meisten
     („größter Hebel“)?
   - *Festkörper*: mittlere Temperatur, Hotspot mit Ort, Volumen und Masse.
   - *Grenzflächen*: Wärmestrom, Wärmestromdichte, Wandtemperatur und α je
     Paar Fluid/Festkörper.
   - *Wand-Randbedingungen*: Wärmeverlust bzw. -zufuhr je Bedingung,
     Temperatur der Bauteiloberfläche und der Außenseite der Dämmung, h
     außen, Anteil des Verlusts an der abgegebenen Wärme.
   - Reiter **Maximaltemperaturen**: Für jedes einzelne Bauteil siehst du
     die höchste und die mittlere Temperatur und den Ort des Maximums. Dazu
     kommen ein Richtwert für die zulässige Dauertemperatur des Werkstoffs
     und eine Bewertung: „in Ordnung“, „knapp“ ab 90 % des Richtwerts,
     „zu heiß“ darüber. Außerdem steht dort die höchste Temperatur je
     Fluid. „Hotspots in 3D zeigen“ färbt alle Bereiche über der
     eingestellten Grenze und beschriftet die heißesten Stellen.
   - Reiter **Flächen**: Oberflächenparameter je Bauteil und Nachbar (Fluid,
     anderes Bauteil, Umgebung, Öffnung):
     - Fläche
     - mittlere und höchste Wandtemperatur
     - Wärmestrom und Wärmestromdichte (+ = ins Fluid)

     Die Tabelle lässt sich sortieren und als CSV exportieren. Sie steht
     auch im PDF-Bericht.
   - Reiter **Temperaturverlauf**: Mischtemperatur der Fluide sowie mittlere
     und höchste Festkörpertemperatur entlang des Wärmetauschers. Der Verlauf
     lässt sich als CSV exportieren.
   - *Hinweise*: zum Beispiel Siedegefahr, schlechte Bilanz oder
     Konvergenzprobleme.

   Links unter „Darstellung“ wählst du:
   - Längsschnitt mit Fluiden und Festkörpern
   - Festkörperoberflächen
   - Wandwärmestromdichte

   Weitere Funktionen:
   - **Tabelle exportieren (CSV)** öffnet die Tabelle direkt in Excel.
   - **Läufe vergleichen** zeigt Varianten nebeneinander, mit Netz,
     Vorgaben und Werkstoffen.
   - **Bericht erstellen (PDF)** erzeugt einen Bericht mit Tabelle und
     Bildern.

Geprüft am Doppelrohr (Stahl, Luft/Wasser): Wärmestrom 3,6 % über der
Handrechnung nach ε-NTU mit Gnielinski (siehe validierung.md).

## 2. Eigenes Bauteil rechnen

1. **Datei → Neues Projekt** und einen Ordner **ohne Leerzeichen** wählen.
2. **STEP importieren**:
   - Ideal ist das *Fluidvolumen*, also der Raum, den die Flüssigkeit
     ausfüllt.
   - Ein Rohrbauteil mit offenen Enden geht auch. Dann bietet das Programm
     an, das Fluidvolumen selbst zu erzeugen.
   - Baugruppen aus mehreren Körpern werden auf Nachfrage vereinigt.
3. **Flächen zuordnen** (rechts): Prüfe, welche Öffnung *Einlass* und
   welche *Auslass* ist. Ein Klick auf eine Zeile markiert die Fläche gelb
   in 3D.
4. **Randbedingungen**:
   - Wasser oder Luft mit Temperatur wählen.
   - Einlass als Geschwindigkeit, Volumen- oder Massenstrom oder Druck
     vorgeben.
   - Optional die Wärmeübertragung einschalten (siehe
     [Anleitung](anleitung_waermeuebertragung.md)).
5. **Netz**:
   - Erst grob (Stufe 2) rechnen, dann feiner.
   - Wo viel passiert (Abzweig, Ventil, Querschnittssprung), lokal
     verfeinern: *Lokales Netz hinzufügen*.
6. **Berechnung starten** und die Prüfungen ansehen.
7. **Netzstudie** (F7):
   - Das Programm rechnet drei immer feinere Netze und prüft, ob sich das
     Ergebnis noch ändert.
   - Erst wenn hier *netzunabhängig* steht, ist der Druckverlust
     belastbar.
8. **Kennlinie** (F8): Für die Pumpenauslegung rechnet das Programm z. B.
   50 % … 150 % des Volumenstroms und liefert Δp = a·Q^b als Diagramm. Der
   Schnittpunkt mit der Pumpenkennlinie ist der Betriebspunkt. Unter
   „Pumpenkennlinie …“ die Datenblattwerte (m³/h und Förderhöhe in m)
   eingeben, dann markiert das Programm den Betriebspunkt.
9. **Bericht als PDF** (Strg+P) für die Dokumentation.

## 3. Was die Meldungen bedeuten

- **Rot (Fehler):** Die Rechnung startet nicht, weil die Eingabe physikalisch
  nicht passt oder etwas fehlt, z. B. kein Auslass oder Wasser über 100 °C.
- **Gelb (Warnung):** Die Rechnung ist möglich, das Ergebnis aber nur
  eingeschränkt gültig. Beispiele: Machzahl zu hoch, Stoffwerte bei falscher
  Temperatur, Netz veraltet.
- **Blau (Info):** Hinweise, z. B. Reynolds-Zahl und gewähltes
  Turbulenzmodell.

## 4. Typische Fragen

**Die Rechnung dauert lange.** Nimm ein gröberes Netz (Stufe 1–2) und wähle
unter *Solver* mehr Prozessorkerne. Die Rechnung endet von selbst, sobald
sich der Druckverlust nicht mehr ändert.

**„Rechnung divergiert“.** Meist liegt es an einem zu groben oder schlechten
Netz an engen Stellen, oder am Druck-Einlass. Abhilfe:

- Netz verfeinern oder lokal verfeinern.
- Statt Druck die Geschwindigkeit oder den Volumenstrom vorgeben.

**Welcher Wert ist „der“ Druckverlust?** Der *Druckverlust (Totaldruck)*.
Das ist die Energie, die die Pumpe aufbringen muss. Die statische
Druckdifferenz kann davon abweichen, wenn Ein- und Auslass unterschiedlich
groß sind.

**Wie genau ist das?** Die Referenzfälle stehen in
[validierung.md](validierung.md):

- gerades Rohr: ±1–2 %
- 90°-Bogen: innerhalb der Literaturwerte
- Wärmeübergang: 1–9 %

## Lochbleche als poröses Medium

Perforierte Bleche, Siebe oder Katalysator-Waben müssen nicht Loch für Loch
vernetzt werden:

1. Auf der Seite „Baugruppe“ unter **„Poröse Teile“** Namensteile
   eintragen, z. B. `Lochblech`. Dann **„Baugruppe neu zerlegen“**. Die
   Teile werden aus den Festkörpern genommen, ihr Bauraum wird Fluid.
2. In der Tabelle darunter das **Öffnungsverhältnis** je Teil eingeben,
   z. B. 40 %. Daneben steht der Widerstandsbeiwert ζ nach Idelchik
   (dünne, scharfkantige Lochplatte).
3. Bei der Rechnung wird im Fluidnetz eine Zone im Bauraum des Teils
   angelegt. Diese ist auf mindestens 2,5 Zellen verbreitert, damit das
   Netz sie sicher auflöst. OpenFOAM bringt dort den Druckverlust
   ζ·½ρv² auf (Darcy-Forchheimer, `explicitPorositySource`).
4. Ergebnis: Der Druckverlust des Fluids enthält die Lochbleche. In der
   Tabelle stehen ζ, das Öffnungsverhältnis und die Zellzahl der Zone.

Wärmeleitung im Blech selbst wird dabei nicht gerechnet. Das ist bei
dünnen Blechen in der Gasströmung meist vernachlässigbar.

## Zielgrößen (Goals) wie in SolidWorks Flow

1. **Festlegen:** im Analysebaum unter Eingabedaten → **Zielgrößen**.
   Rechtsklick „Zielgröße hinzufügen“ oder „Standard“. Je Zielgröße wählst
   du:
   - Fluid und Größe: Totaldruckverlust, statischer Druckverlust,
     Ein- und Austrittsdruck, mittlere Geschwindigkeit an Ein- und
     Auslass, Volumenstrom, maximale und mittlere Geschwindigkeit,
     mittlere turbulente Energie, dazu Austrittstemperatur, Wärmestrom
     und höchste Wandtemperatur
   - Haken **„Konvergenz“**
   - **Toleranz** in %
2. **Während der Rechnung** zeichnet OpenFOAM alle Zielgrößen in jeder
   Iteration auf. Ändern sich alle Größen mit Haken „Konvergenz“ im
   Analysefenster um weniger als ihre Toleranz, endet die Strömungsrechnung
   automatisch. Das Analysefenster umfasst 20 % der Iterationen,
   mindestens 50 und höchstens 300. Im Protokoll steht dann
   „Zielgrößen … konvergiert“.
3. **Ergebnis:**
   - Die Tabelle hat einen Abschnitt „Zielgrößen“ mit Endwert, Schwankung
     und Kennzeichnung konvergiert ✔ oder ✘.
   - Im Reiter **„Zielgrößen“** wählst du links aus, welche Verläufe
     angezeigt werden. Das grüne bzw. rote Band zeigt die Toleranz um den
     Endwert.
   - Die Verläufe kannst du als CSV exportieren. Sie stehen auch im
     PDF-Bericht.

Temperaturgrößen entstehen erst in der Energierechnung nach der Strömung.
Sie erscheinen deshalb als Endwert ohne Verlauf. Ohne eigene Angabe gelten
Totaldruckverlust und mittlere Geschwindigkeit je Fluid als Zielgrößen.

## Weitere Auswertungen bei Baugruppen

- **Konvergenz** (Reiter): Residuen je Fluid und Totaldruckverlust als
  Zielgröße. Ein Fluid gilt als konvergiert, wenn die Residuen klein sind
  oder sich der Druckverlust um weniger als 1 % ändert. Divergiert eine
  Strömung, rechnet CFD Studio sie automatisch mit stabileren
  Einstellungen neu (1. Ordnung) und weist im Ergebnis darauf hin.
- **Berechnung fortsetzen** (Rechtsklick auf einen Lauf oder im Reiter
  Konvergenz): Die Strömungen rechnen ab dem letzten Zwischenstand mit
  zusätzlichen Iterationen weiter. Das Ergebnis ist ein neuer Lauf, der
  alte bleibt erhalten.
- **Parameterstudie** (Rechtsklick auf „Ergebnisse“): Massenstrom,
  Eintrittstemperatur, Verschmutzung oder Luftzahl eines Fluids über
  mehrere Werte. Das Ergebnis sind Kennlinien für Wärmestrom,
  Austrittstemperaturen und Druckverluste, als Tabelle und CSV. Ändert
  sich nur die Wärmeübertragung, z. B. bei der Verschmutzung, wird die
  Strömung übernommen. Das dauert dann Sekunden statt Minuten.
- **Wärmequelle** (Seite Festkörper, Spalte „Wärmequelle“): Leistung in W
  je Bauteil, z. B. für einen Katalysator oder eine Heizpatrone. Beim
  Halbmodell gibst du die Hälfte ein.
- **Eigene Linie** (Reiter Temperaturverlauf): Temperatur und
  Geschwindigkeit entlang einer frei gewählten Strecke durch Fluide und
  Festkörper.
- **Übergabe für FEM** (Reiter Maximaltemperaturen): Ordner mit Punktwolke
  je Festkörper (CSV, x/y/z in mm, T, Bauteil), VTU und `uebergabe.json`
  (Bauteile, Werkstoffe, Lage, Qualität der Rechnung) für Wärmespannungen.
  Divergierte oder sonst nicht belastbare Läufe werden nicht übergeben.
  Auf der Kommandozeile: `python -m cfd_studio.core.sim_cli fem-uebergabe <Projekt>`.
  Das FEM-Programm liest den Ordner mit `Projekt.importiere_cfd_uebergabe`.
- **Abgas mit Brennstoff**: Ist beim Gas ein Brennstoff gewählt, werden
  Dichte, Wärmekapazität, Wärmeleitfähigkeit und Viskosität aus der
  Abgaszusammensetzung berechnet, nicht aus Luft: mit Cantera bis 1000 °C,
  ohne Cantera nur bis 400 °C (λ und μ dann wie Luft).

## Maussteuerung in der 3D-Ansicht (wie SolidWorks)

| Aktion | Maus |
|---|---|
| Drehen | Mausradtaste gedrückt halten und ziehen (Klick damit auf das Modell: um diese Stelle) |
| Verschieben | Strg + Mausradtaste ziehen |
| Zoomen | Mausrad zu dir hin = heran (die Stelle unter dem Zeiger rückt zur Mitte), von dir weg = heraus; oder Umschalt + Mausradtaste ziehen |
| Standardansicht | rechte Taste ziehen (Mausgesten) oder Leertaste |
| Fläche wählen | Linksklick |
| Werte am Punkt | Doppelklick links |

Alle Tasten und Gesten: **Hilfe → 3D-Ansicht und Maus**.
Unter Extras → Einstellungen → Maussteuerung lässt sich auf den
VTK-Standard umstellen.

## Eigene Bilder im Bericht

1. Einen Lauf anzeigen und die Darstellung einstellen, z. B. Schnitt,
   Oberfläche, Hotspots oder Taupunkt. Dann drehen und zoomen, bis das
   Bild passt.
2. Unter der 3D-Ansicht **„Für Bericht festhalten“** klicken und eine
   Bildunterschrift eingeben. Das Standbild zeigt genau das, was gerade zu
   sehen ist.
3. Unter **„Bilder für den Bericht …“** kannst du die Bilder ordnen,
   umbenennen oder löschen. Den Knopf findest du bei Baugruppen auf der
   Ergebnisseite links, bei Einzelfluiden oben im Ergebnisbereich.
4. **Bericht erstellen (PDF)**: Die Bilder erscheinen am Ende im Abschnitt
   „Eigene Darstellungen“. Sie gehören zum jeweiligen Lauf und liegen im
   Laufordner unter `berichtsbilder/`.

## Stapelverarbeitung und Netzqualität

- **Berechnung → Stapelverarbeitung …**:
  - Projekte hinzufügen und ordnen, dann „Starten“. Die Projekte werden
    nacheinander mit ihren gespeicherten Einstellungen gerechnet, auf
    Wunsch mit PDF-Bericht im Projektordner. Ideal für Varianten über
    Nacht.
  - Das Protokoll steht in `stapel_protokoll.txt` neben dem ersten
    Projekt.
  - „Abbrechen“ beendet auch die Stapelverarbeitung.
- **Animation** (Baugruppe, Ergebnisseite links): „Animation: Querschnitt
  entlang des Bauteils (GIF)“ lässt eine Schnittebene über die Länge
  wandern. Die Größe wählst du unter „Größe im Schnitt“. Das GIF lässt
  sich direkt in PowerPoint oder E-Mails einfügen.
  - Speichern geht als GIF oder als Video, wenn du als Dateiendung
    `.mp4` wählst.
  - „Animation: Rundumsicht“ dreht die aktuell gewählte Darstellung
    einmal um das Modell, z. B. die neuen „Stromlinien (alle
    Fluide)“ oder die Hotspots.
- **Netz je Bereich** (Baugruppe, Seite „Netz und Rechnung“):
  - Für jedes Fluid und jeden Festkörper siehst du Zellzahl, maximale
    Nichtorthogonalität und Schiefe sowie eine Bewertung.
  - Die Prüfung läuft nach dem Vernetzen automatisch. Für ältere Netze
    gibt es den Knopf „Netzqualität prüfen“.

## Werkstoff- und Fluiddatenbank, Einheiten

- **Extras → Werkstoff- und Fluiddatenbank**:
  - Eigene Festkörper: λ, ρ, c_p und die höchste Dauertemperatur für die
    Bewertung bei den Maximaltemperaturen.
  - Eigene Fluide: Flüssigkeit oder Gas mit festen Stoffwerten; beim Gas
    wird die Dichte aus der Molmasse berechnet.
  - Eingebaute Stoffe (grau) kannst du kopieren und dann ändern.
  - Die Datei `werkstoffe.json` liegt neben den Einstellungen im
    Benutzerprofil.
  - Projekte speichern die Stoffwerte mit. Eine Rechnung bleibt deshalb
    nachvollziehbar, auch wenn du den Stoff später änderst oder löschst.
- **Extras → Einstellungen → Einheiten**:
  - Wählbar sind Druck (Pa, kPa, mbar, bar, psi), Temperatur (°C, K),
    Massenstrom, Volumenstrom und Wärmestrom (W, kW).
  - Es gibt Vorlagen „SI“ und „Technik“.
  - Die Einheiten gelten für Ergebnistabellen, CSV-Export und
    PDF-Bericht. Eingaben bleiben in den angezeigten Einheiten.
