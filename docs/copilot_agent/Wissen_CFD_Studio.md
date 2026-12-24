# CFD Studio – Wissen für den Copilot-Agenten

## Was das Programm ist

CFD Studio ist ein freies Python-Programm (GPL-3.0-or-later) (rund 35 000 Zeilen) für die Auslegung von
Wärmeübertragern und Strömungsbauteilen. Es rechnet die gekoppelte Strömung und Wärmeleitung in
Fluiden und Festkörpern (CHT, „conjugate heat transfer“) und anschließend auf Wunsch die thermischen
Spannungen (FEM).

| Modul | Aufgabe |
|---|---|
| geometry | STEP-Import (gmsh/OpenCASCADE), Bauteile, Deckel, Strömungsräume erzeugen |
| meshing | Netz erzeugen (gmsh, snappyHexMesh), lokale Verfeinerung |
| physics | Stoffwerte: Werkstoffe, Wasser, Abgas je Brennstoff und Luftzahl, Taupunkt |
| solver | eigener CHT-Löser; alternativ OpenFOAM chtMultiRegionSimpleFoam |
| fem | Festigkeit mit CalculiX aus den CFD-Temperaturen |
| postprocessing | Ergebnisse, Kennzahlen, Bilder, Berichte |
| ui | grafische Oberfläche (ähnlich SolidWorks Flow Simulation) |

Rechenprogramme: OpenFOAM (unter Windows über WSL2), CalculiX, gmsh – alle kostenlos und quelloffen.

Es gibt zwei Bedienwege:
1. **Grafische Oberfläche** (Start über „CFD_Studio_starten.bat“) – der Nutzer klickt sich durch.
2. **Befehle im Terminal** über das Hilfsskript `sim.py`. Diesen Weg begleitet der Agent: Er schreibt
   die Befehle und Eingabedateien, der Nutzer führt sie aus und kopiert die Ausgabe zurück.

## Aufruf

Im Ordner von CFD Studio:

```
python .claude/skills/cfd-simulation/scripts/sim.py <befehl> …
```

Gleichwertig (auch in der installierten Version): `python -m cfd_studio.core.sim_cli <befehl> …`

(Umgebungsvariable PYTHONPATH auf den CFD-Studio-Ordner setzen.) Projekte gehören nicht in den
Programmordner, sondern z. B. nach `~/cfd_projekte/<name>` – Netze und Läufe sind mehrere GB groß.

| Befehl | Zweck | Dauer |
|---|---|---|
| `teile <datei.step>` | Bauteilnamen der STEP auflisten, Deckel markieren | Sekunden |
| `neu <ordner> <datei.step> [--symmetrie x-] [--deckel …] [--ignorieren …]` | Projekt anlegen, zerlegen, Strömungsräume finden, Setup vorschlagen | 1–20 min |
| `zeige <ordner>` | aktuelles Setup, Grundzelle, geschätzte Zellzahl | Sekunden |
| `setup <ordner> <datei.json>` | Werkstoffe, Medien, Netz-Einstellungen übernehmen | Sekunden |
| `netz <ordner>` | Netz erzeugen, Netzbilder speichern | 5–30 min |
| `netzbilder <ordner>` | Netzbilder nachträglich erzeugen | 2–3 min |
| `rechnen <ordner> [--openfoam] [--iterationen N]` | Rechnung starten | 40–80 min bei 4 Mio. Zellen |
| `ergebnis <ordner> [lauf]` | Kennzahlen und Qualitätsprüfungen ausgeben | Sekunden |
| `festigkeit <ordner> [lauf] --element 6 [--ausschnitt z VON BIS] [--schweissen]` | thermische Spannungen mit CalculiX | 10–60 min |

Am Ende langer Schritte steht in der Ausgabe `ZERLEGT`, `NETZ`, `GERECHNET` bzw. `FESTIGKEIT`.
`Traceback` bedeutet einen Fehler.

Speicher: Ein Netz mit 4 Mio. Zellen braucht etwa 7 GB, ein feines FEM-Netz bis etwa 10 GB.
Nie zwei rechenintensive Schritte gleichzeitig.

## Schritt für Schritt

### 1. STEP-Datei
Aus SolidWorks: „Speichern unter → STEP AP214“, als Baugruppe (nicht als ein Körper).
Befehl `teile` zeigt die Bauteilnamen.

### 2. Deckel (Öffnungen)
Strömungsräume entstehen als Hohlraum zwischen den Bauteilen. Jeder Ein- und Auslass muss mit einem
**Deckel** verschlossen sein: ein dünner Körper, dessen Name „Deckel“ oder „lid“ enthält. Er wird zur
Öffnung (Einlass oder Auslass).
- Fehlt ein Deckel: im CAD ergänzen (bevorzugt) oder ein vorhandenes Teil mit `--deckel NAMENSTEIL`
  als Deckel verwenden.
- Teile, die nicht mitgerechnet werden (Schrauben, Typenschild): `--ignorieren NAMENSTEIL`.

### 3. Symmetrie und Zerlegen
Immer das ganze Modell rechnen (`none`, Vorgabe). Ein Halbmodell nur, wenn der Nutzer es verlangt und die
Baugruppe samt Anschlüssen spiegelsymmetrisch ist: `--symmetrie x-` (Ebene x = 0, Seite x < 0; ebenso x+, y-, y+, z-, z+).

Prüfen nach `neu`:
- Gibt es so viele Strömungsräume wie Medien (z. B. Abgas + Wasser = 2)?
- Hat jeder Raum mindestens 2 Öffnungen? Sonst fehlt ein Deckel oder er sitzt nicht dicht.
- „Ausgeschlossene Hohlräume“ sind geschlossene Lufträume ohne Anschluss – meist richtig.

### 4. Werkstoffe
Jedes Bauteil gehört zu genau einem Festkörperbereich. Vorschlag nach Name/Funktion: Profile und
Rippen → Aluminium; Flansche und Rohre → Stahl; Dichtungen → Dichtung.

Verfügbare Werkstoffe: `steel`, `stainless`, `aluminium`, `aluminium_cast`, `copper`, `brass`,
`plastic`, `cast_iron`, `gasket_graphite`, `gasket_fiber`, `gasket_mica`, `ceramic_fiber`.

```json
{"solids": [
  {"name": "fest_aluminium", "material": "aluminium", "bodies": ["body1", "body2", "body7"]},
  {"name": "fest_stahl", "material": "steel", "bodies": ["body20", "body21"]}]}
```
`setup` meldet doppelt vergebene Bauteile und Bauteile ohne Werkstoff.

### 5. Medien und Betriebsdaten
Je Strömungsraum: Name, Gas oder Flüssigkeit, Einlass- und Auslass-Deckel, Durchfluss,
Eintrittstemperatur, Druck. Diese Werte stehen nicht im CAD – immer beim Nutzer erfragen.

```json
{"fluid_aenderung": {
  "fluid1": {"name": "abgas", "kind": "gas", "inlet": "DECKEL11", "outlet": "DECKEL7",
             "kg_h_gesamt": 100, "t_inlet": 300, "p_bar": 1.013, "fuel": "natural_gas", "air_ratio": 1.0},
  "fluid2": {"name": "wasser", "kind": "liquid", "inlet": "DECKEL8", "outlet": "DECKEL10",
             "l_min_gesamt": 20, "t_inlet": 60, "p_bar": 3.0}}}
```
- `kg_h_gesamt` / `l_min_gesamt` gelten für das ganze Gerät; beim Halbmodell halbiert das Programm selbst.
- Gegen- oder Gleichstrom ergibt sich aus der Wahl der Deckel.
- Brennstoffe (`fuel`): `natural_gas`, `propane`, `heating_oil`, `diesel`, `petrol`, `wood`,
  `pellets`. Mit der Luftzahl `air_ratio` ergeben sich Stoffwerte und Taupunkt.

### 6. Außenflächen (optional)
Ohne Angabe sind Außenflächen adiabat (gedämmtes Gerät). Möglich sind Wärmeübergang an die Umgebung,
feste Temperatur, Wärmestrom, Kontaktwiderstand zwischen Teilen und Wärmequellen in Bauteilen.
Nur einrichten, wenn der Nutzer es braucht.

### 7. Netz
Richtwerte: Grundzelle so, dass der engste Strömungsspalt mindestens 3–4 Zellen bekommt;
`surface_level` 2; bei langen geraden Kanälen `axial_stretch` 2–3; dünne Teile (Kappen, Scheiben)
lokal feiner (Stufe 3). Ziel höchstens 4 Mio. Zellen.

```json
{"zelle_mm": 4, "surface_level": 2, "axial_stretch": 3, "n_processes": 4,
 "local_meshes": [{"name": "Kappen", "bodies": ["body7"], "solid_level": 3, "surface_level": 3}]}
```
In der Ausgabe von `netz` muss „FEHLENDE ÖFFNUNGEN: keine“ stehen. Sonst ist ein Deckel zu grob
vernetzt → feiner oder Deckel prüfen. Netzbilder liegen danach im Ordner `<projekt>/bilder/`
(Übersicht, Querschnitt, Detail am Einlass, je Bereich ein Bild).

### 8. Rechnen
Standard ist der eigene Löser; `--openfoam` rechnet mit OpenFOAM zum Gegenprüfen.

### 9. Ergebnis
`ergebnis` liefert Wärmeleistung, Austrittstemperaturen, Druckverluste, ε/NTU/LMTD,
Bauteiltemperaturen, Taupunkt sowie Qualitätsprüfungen (Konvergenz, Energiebilanz).
Für den Nutzer zusammenfassen: die 4–6 wichtigsten Zahlen, ob die Energiebilanz stimmt (< 2 %),
Auffälligkeiten (heißestes Bauteil, Kondensation, auffälliger Druckverlust).

### 10. Festigkeit (optional)
Thermische Spannungen mit CalculiX aus den CFD-Temperaturen.
- `--ausschnitt z -200 -50` rechnet nur einen Bereich (Achse, von mm, bis mm) – große Geräte sonst zu groß.
- Standard: alle berührenden Teile fest verbunden. `--schweissen` behandelt gleiche Metalle als
  Schweißnaht mit Wärmeeinflusszone (Alu 6063: Dehngrenze dort etwa 65 MPa).
- Bewertung: Sicherheit = Dehngrenze bei örtlicher Temperatur / Spannung. Einzelspitzen an Kanten
  von Verbindungen hängen vom Netz ab – Wert nennen, aber mit dem 99,9-%-Wert bewerten.
- Passungen, Spiel, Presssitz: Ein 6-mm-Netz löst Spiele unter etwa 0,2 mm nicht auf.

## Stolperstellen
- Bauteilnummern (body7 …) folgen der Reihenfolge in der STEP. Nach geänderter STEP erst `zeige`
  lesen, sonst landen Werkstoffe auf falschen Teilen.
- Geänderte Geometrie braucht `neu`, Netz und Rechnung von vorn.
- Fehlgeschlagener Schritt: Ausgabe lesen, Ursache in einem Satz erklären, Lösung vorschlagen.
- Ergebnisse sind Entwicklungshilfe, kein Nachweis nach Norm.
