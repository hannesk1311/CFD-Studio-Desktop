---
name: cfd-simulation
description: Führt eine Wärmeübertrager-/Strömungssimulation (CHT) mit CFD Studio Schritt für Schritt im Chat durch – vom Hochladen der STEP-Datei über Deckel, Werkstoffe, Ein-/Auslass und Randbedingungen bis Netz, Rechnung, Ergebnis und optional Festigkeit (FEM). Verwende diesen Skill immer, wenn jemand eine STEP-/CAD-Baugruppe schickt und sie rechnen lassen will, nach „Simulation“, „CFD“, „durchrechnen“, „Temperaturen“, „Wärmeleistung“, „Druckverlust“, „vernetzen“ oder „Spannungsanalyse nach CFD“ fragt, oder eine Simulation „wie in SolidWorks Flow“ im Chat aufsetzen möchte – auch wenn das Wort Skill nicht fällt.
---

# Simulation im Chat (CFD Studio)

Du führst den Nutzer durch eine gekoppelte Strömungs-/Wärmerechnung (CHT) mit dem Programm in diesem
Repo. Der Nutzer ist Ingenieur, aber kein Programmierer: Antworte auf Deutsch, einfach, mit Zahlen und
Einheiten. Jeder Schritt endet mit einer kurzen Zusammenfassung dessen, was festgelegt ist, und einer
konkreten Frage zum nächsten Schritt. Frage nur, was du nicht selbst aus der Geometrie oder sinnvollen
Vorgaben ableiten kannst; schlage immer einen Wert vor („Vorschlag: 60 °C – passt das?“).

Alle Befehle laufen über das Hilfsskript (aus dem Repo-Ordner, `PYTHONPATH=<repo>`):

```
S=".claude/skills/cfd-simulation/scripts/sim.py"
PYTHONPATH=. python $S <befehl> …
```

Projekte gehören **nicht** ins Repo (Netze und Läufe sind mehrere GB). Lege sie unter
`~/cfd_projekte/<name>` an. Lange Schritte (Zerlegen, Netz, Rechnen, Festigkeit) startest du im
Hintergrund mit Logdatei und wartest auf das Ende (Bash `run_in_background` bzw. Monitor auf die Logzeilen
`ZERLEGT`, `NETZ`, `GERECHNET`, `FESTIGKEIT`, `Traceback`). Starte nie zwei rechenintensive Schritte
gleichzeitig: Der Rechner hat ~15 GB, ein Netz mit 4 Mio. Zellen braucht davon ~7 GB.

## Ablauf

### 1. STEP-Datei entgegennehmen
- Bitte um die Baugruppe als STEP (aus SolidWorks: „Speichern unter → STEP AP214“, Baugruppe, nicht als
  ein Körper). Hochgeladene Dateien stehen im Nachrichtentext mit Pfad; sonst nach dem Pfad fragen.
- Kopiere sie nicht selbst irgendwohin – `neu` übernimmt sie ins Projekt.
- `python $S teile <datei.step>` listet die Bauteilnamen (Sekunden). Zeige sie dem Nutzer.

### 2. Deckel festlegen (Öffnungen)
Strömungsräume entstehen als Hohlraum zwischen den Bauteilen. Jeder Ein- und Auslass muss im CAD mit
einem **Deckel** verschlossen sein – ein dünner Körper, dessen Name „Deckel“ oder „lid“ enthält
(markiert mit „← Deckel“). Der Deckel wird später zur Öffnung (Einlass/Auslass).
- Prüfe: Hat jeder Anschluss einen Deckel? Fehlt einer, gibt es zwei Wege: im CAD ergänzen (bevorzugt),
  oder ein vorhandenes Teil per `--deckel NAMENSTEIL` als Deckel verwenden (z. B. Blindscheibe im Flansch).
- Teile, die nicht mitgerechnet werden sollen (Schrauben, Typenschild): `--ignorieren NAMENSTEIL`.

### 3. Symmetrie und Zerlegen
- Immer das ganze Modell rechnen (`none`, Vorgabe). Ein Halbmodell nur, wenn der Nutzer es ausdrücklich verlangt
  und die Baugruppe spiegelsymmetrisch ist (auch die Anschlüsse!): `--symmetrie x-` (Ebene x = 0, Seite x < 0; ebenso `x+ y- y+ z- z+`).
- Start (Hintergrund, 1–20 min je nach Größe):
  `python $S neu ~/cfd_projekte/<name> <datei.step> > ~/cfd_projekte/<name>.log 2>&1`
- Danach zeigt die Ausgabe Bauteile (`body1` …), Strömungsräume mit ihren Öffnungen und einen
  Setup-Vorschlag. Prüfe mit dem Nutzer:
  - Gibt es so viele Strömungsräume wie Medien (z. B. Abgas + Wasser = 2)? Ein Raum mit weniger als
    2 Öffnungen heißt: Deckel fehlt oder sitzt nicht dicht → zurück zu Schritt 2, `neu` erneut.
  - „Ausgeschlossene Hohlräume“ sind geschlossene Lufträume ohne Anschluss – meist richtig (z. B. Innenrohr).

### 4. Werkstoffe
Jedes Bauteil gehört zu genau einem Festkörper-Bereich mit einem Werkstoff. Vorschlag: nach Name/Funktion
gruppieren (Profile, Rippen → Aluminium; Flansche, Rohre → Stahl; Dichtungen → Dichtung). Werkstoffe:
`steel`, `stainless`, `aluminium`, `aluminium_cast`, `copper`, `brass`, `plastic`, `cast_iron`,
`gasket_graphite`, `gasket_fiber`, `gasket_mica`, `ceramic_fiber`.
Schreibe eine JSON-Datei und übernimm sie mit `python $S setup <ordner> <datei.json>`:
```json
{"solids": [
  {"name": "fest_aluminium", "material": "aluminium", "bodies": ["body1", "body2", "body7"]},
  {"name": "fest_stahl", "material": "steel", "bodies": ["body20", "body21"]}]}
```
`setup` prüft, dass jedes Bauteil nur einmal vorkommt, und meldet Bauteile ohne Werkstoff.

### 5. Medien, Einlass, Auslass, Betriebsdaten
Je Strömungsraum: Name, Gas oder Flüssigkeit, Einlass- und Auslass-Deckel, Durchfluss, Eintrittstemperatur,
Druck am Auslass. Frage nach diesen Betriebsdaten – sie lassen sich nicht aus dem CAD ableiten.
```json
{"fluid_aenderung": {
  "fluid1": {"name": "abgas", "kind": "gas", "inlet": "DECKEL11", "outlet": "DECKEL7",
             "kg_h_gesamt": 100, "t_inlet": 300, "p_bar": 1.013, "fuel": "natural_gas", "air_ratio": 1.0},
  "fluid2": {"name": "wasser", "kind": "liquid", "inlet": "DECKEL8", "outlet": "DECKEL10",
             "l_min_gesamt": 20, "t_inlet": 60, "p_bar": 3.0}}}
```
- `kg_h_gesamt` / `l_min_gesamt` gelten fürs **ganze** Gerät; beim Halbmodell halbiert das Skript selbst.
  (`kg_h` / `l_min` ohne „gesamt“ = Wert für das gerechnete Modell.)
- Gegenstrom/Gleichstrom ergibt sich aus der Wahl der Deckel – frag nach, wenn unklar.
- Abgas: `fuel` (`natural_gas`, `propane`, `heating_oil`, `diesel`, `petrol`, `wood`, `pellets`) und
  Luftzahl `air_ratio` liefern Stoffwerte und den Taupunkt (Kondensationswarnung).

### 6. Randbedingungen an Außenflächen (optional)
Ohne Angabe sind Außenflächen adiabat (keine Wärme nach außen) – für gedämmte Geräte passend. Sonst
`walls` (Wärmeübergang an Umgebung, feste Temperatur, Wärmestrom), `contacts` (Kontaktwiderstand zwischen
Teilen), `heat_sources` (Wärmeleistung in einem Bauteil, Halbmodell: Hälfte). Felder siehe
`ChtWallCondition`/`ChtContact` in `cfd_studio/solver/cht_case.py`; Patchnamen der Außenflächen sind
`body<n>__aussen`. Nur einrichten, wenn der Nutzer es braucht.

### 7. Netz
- Vorschlag ausgeben (`python $S zeige <ordner>` zeigt Grundzelle und geschätzte Zellzahl).
  Richtwerte: Grundzelle so, dass der engste Strömungsspalt ≥ 3–4 Zellen bekommt; `surface_level` 2;
  bei langen geraden Kanälen `axial_stretch` 2–3; dünne Teile (Kappen, Scheiben) über `local_meshes`
  feiner (Stufe 3). Ziel ≤ 4 Mio. Zellen.
  ```json
  {"zelle_mm": 4, "surface_level": 2, "axial_stretch": 3, "n_processes": 4,
   "local_meshes": [{"name": "Kappen", "bodies": ["body7"], "solid_level": 3, "surface_level": 3}]}
  ```
- Netz erzeugen (Hintergrund, 5–30 min): `python $S netz <ordner> > <log> 2>&1`.
  „FEHLENDE ÖFFNUNGEN: keine“ muss erscheinen; sonst ist ein Deckel zu dünn vernetzt → feiner oder Deckel prüfen.
- **Netzbilder immer schicken.** `netz` erstellt sie am Ende selbst (Ordner `<projekt>/bilder/`; nachholen mit
  `python $S netzbilder <ordner>`, dauert bei 4 Mio. Zellen ~2–3 min und braucht ~5 GB – nie parallel zu einer
  Rechnung). Schicke dem Nutzer alle Bilder mit `SendUserFile` (display „render“), in dieser Reihenfolge, je mit
  einem Satz Bildunterschrift:
  1. `netz_uebersicht.png` – Längsschnitt durch alles (Fluide und Festkörper farbig, ganze Zellen)
  2. `netz_querschnitt.png` – Querschnitt in der Mitte: zeigt Wandverfeinerung und Zellgrößen
  3. `netz_detail_einlass.png` – Zoom am Einlass des ersten Fluids
  4. `netz_<bereich>.png` – je ein Bild pro Bereich (jedes Fluid, jeder Festkörper) einzeln
  Beurteile die Bilder kurz selbst (Wand mit ≥ 3 Zellen im Spalt? verzerrte Zellen an Anschlüssen? Löcher?) und
  nenne die Zellzahl je Bereich. Auffällige Stellen → Netz anpassen, bevor gerechnet wird.
  Schlägt die Bilderzeugung fehl, melde es in einem Satz und mache weiter – die Bilder sind Beiwerk.

### 8. Rechnen
`python $S rechnen <ordner> > <log> 2>&1` nimmt den Löser aus dem Setup (Standard: OpenFOAM,
chtMultiRegionSimpleFoam). `--cfdstudio` erzwingt den eigenen, schnelleren Löser. Zwischendurch nur
knapp berichten (Durchlauf, Wärmestrom).

### 9. Ergebnis
`python $S ergebnis <ordner>` liefert Wärmeleistung, Austrittstemperaturen, Druckverluste, ε/NTU/LMTD,
Bauteiltemperaturen, Taupunkt und Qualitätsprüfungen (Konvergenz, Energiebilanz). Fasse für den Nutzer
zusammen: die 4–6 wichtigsten Zahlen, ob die Bilanz stimmt (< 2 %), Auffälligkeiten (heißestes Bauteil,
Kondensation). Biete einen Bericht als Artifact an (Bilder: `cfd_studio.postprocessing`).

### 10. Festigkeit (optional, nach der CFD)
Thermische Spannungen mit CalculiX aus den CFD-Temperaturen:
`python $S festigkeit <ordner> [lauf] --element 6 [--ausschnitt z -200 -50] [--schweissen]`
- `--ausschnitt` rechnet nur einen Bereich (Achse, von mm, bis mm) – große Geräte sonst zu groß.
- Standard: alle berührenden Teile fest verbunden; `--schweissen` setzt gleiche Metalle als Schweißnaht
  mit Wärmeeinflusszone (Alu 6063: Dehngrenze dort ~65 MPa).
- Bewertung: Sicherheit = Dehngrenze bei örtlicher Temperatur / Spannung. Einzelspitzen an Kanten von
  Verbindungen hängen vom Netz ab – nenne den Wert, aber bewerte mit dem 99,9-%-Wert, wo möglich.
- Passungen, Spiel, Presssitz, Kontakt mit Reibung: siehe `cfd_studio/fem/study.py` (`FemJoint`
  `fit`/`contact`) – nur nach Rücksprache, weil ein 6-mm-Netz Spiele unter ~0,2 mm nicht auflöst.

## Stolperstellen
- Bauteilschlüssel (`body7`) folgen der Reihenfolge in der STEP. Nach einer geänderten STEP immer neu
  `zeige` lesen, bevor du alte Setups übernimmst – sonst landen Werkstoffe auf falschen Teilen.
- Ändert der Nutzer Geometrie, braucht es `neu` (neues Projekt oder alten Ordner löschen), Netz und Rechnung neu.
- Ein fehlgeschlagener Schritt: Log lesen, Ursache in einem Satz erklären, Lösung vorschlagen – nicht stumm wiederholen.
