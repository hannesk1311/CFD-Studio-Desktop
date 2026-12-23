# CFD Studio – Aufbau und Entwicklung

Windows-Oberfläche für CFD-Simulationen. Berechnungskern: OpenFOAM unter WSL2
(Ubuntu 24.04), Netzgenerierung zunächst mit `blockMesh`, später
`snappyHexMesh`/Gmsh.

Die Validierungsergebnisse stehen in [`docs/validierung.md`](docs/validierung.md).

## Starten

**Windows:** Doppelklick auf `CFD_Studio_starten.bat` im Hauptordner. Die
Einrichtung Schritt für Schritt (Python, WSL2, OpenFOAM) steht in
[`docs/installation_windows.md`](docs/installation_windows.md).

**Linux / manuell:**

    pip install -r requirements.txt
    python -m cfd_studio.app.main            # aus dem Ordner oberhalb von cfd_studio/

Ob alles für eine Rechnung bereit ist, zeigt **Extras → Systemprüfung**
(oder `python -m cfd_studio.core.system_check`). Fehlt etwas, steht dort der
Befehl zur Behebung.

Unter Windows rechnet CFD Studio über WSL2. Voraussetzung: Ubuntu 24.04 in
WSL2 mit OpenFOAM ESI (Standardpfad `/usr/lib/openfoam/openfoam2506/etc/bashrc`,
änderbar unter Extras → Einstellungen). Projekte am besten in einem Ordner
**ohne Leerzeichen** anlegen, für volle Geschwindigkeit im WSL-Dateisystem
(`\\wsl.localhost\Ubuntu-24.04\home\…`).

## Arbeitsablauf in der Oberfläche

Aufbau wie in SolidWorks Flow:

- links der **Analysebaum** (Eingabedaten / Ergebnisse) mit den
  Eigenschaften darunter
- in der Mitte die **Grafik**
- Ergebnis-Darstellungen (Schnitte, Oberflächen, Isoflächen,
  Strömungsbahnen) per Rechtsklick → „Einfügen …“
- Mehrere **Fluidbereiche** (z. B. Rohr- und Mantelseite) ergeben einen
  **Wärmetauscher** mit gekoppelter Wärmeübertragung durch die Trennwand


1. **Projekt anlegen** (Datei → Neues Projekt), Ordner ohne Leerzeichen.
2. **STEP importieren**: Fluidvolumen *oder* Bauteil (Rohr, Bogen, T-Stück …).
   Bei einem Bauteil mit offenen Enden bietet CFD Studio an, das
   Fluidvolumen automatisch zu erzeugen. Die Öffnungen werden dazu mit
   Deckeln verschlossen.
3. **Flächen zuordnen**: Ebene Öffnungen werden vorgeschlagen (Einlass am
   Anfang der längsten Ausdehnung), alles andere ist Wand.
4. **Fluid und Einlass**: Wasser (0–100 °C), Luft (Temperatur, Absolutdruck),
   eigene Flüssigkeit oder eigenes Gas. Einlass als Geschwindigkeit,
   Volumenstrom, Massenstrom oder Totaldruck; Wandrauheit (glatt bis
   angerostet). Optional **Wärmeübertragung**
   (siehe [Anleitung](docs/anleitung_waermeuebertragung.md)):
   Einlasstemperatur (bei mehreren Einlässen je Einlass, z. B. Mischen),
   Wand mit Temperatur, Wärmestromdichte, Wärmeübergang an die Umgebung oder
   adiabat; abweichend je Wandfläche (z. B. nur der Bogen beheizt).
5. **Netz** wie in SolidWorks Flow: Netzstufe 1–7, Engstellen und lokale
   Netze an Flächen oder in Quader, Zylinder oder Kugel. Dann „Netz
   erzeugen“ und die Netzqualität prüfen (Schnitt nach Zelltyp oder
   Verfeinerungsstufe).
6. **Berechnung starten** (F5), Residuen live. Konvergiert ist die Rechnung,
   wenn die Residuen ihre Zielwerte erreichen oder der Druckverlust stabil ist.
7. **Ergebnisse**: Kennzahl-Kacheln, Druckverlust, Volumenströme je Öffnung
   (Verteiler), Massenbilanz, Verlauf von Druck, Geschwindigkeit und
   Temperatur entlang der Strömung, 3D-Schnitte (verschiebbar, mit
   Mittelwerten und Volumenstrom), Vektoren, Isoflächen, Profil quer zur
   Strömung, Wanddruck, Temperatur,
   Wandwärmestromdichte und Stromlinien; feste Farbskala für Vergleiche,
   Tabelle als CSV. Mit Wärmeübertragung zusätzlich: Austrittstemperatur
   (je Öffnung), Wärmestrom, h, Nusselt-Zahl und Energiebilanz.
   Vergleich aller Läufe als Tabelle und Diagramm. Läufe lassen sich per
   Rechtsklick kommentieren (Notiz) oder löschen.
8. **Netzstudie** (F7): drei Netze, GCI und extrapolierter Druckverlust,
   mit Wärmeübertragung auch für den Wärmestrom.
9. **Kennlinie** (F8): Druckverlust über dem Volumenstrom aus mehreren
   Rechnungen auf demselben Netz, angepasst als Δp = a·Q^b – zum
   Schnitt mit der Pumpenkennlinie.
10. **Bericht als PDF** (Strg+P).

Neu hier? → [Erste Schritte](docs/erste_schritte.md).
Zum Ausprobieren: **Hilfe → Beispielprojekt öffnen (90°-Rohrbogen)** legt
ein fertiges Projekt in `CFD_Studio_Projekte` im Benutzerordner an – danach
nur noch „Netz erzeugen“ und „Berechnung starten“.

Beispielgeometrie: `examples/bogen_90grad_DN50.step` (Fluidvolumen eines
90°-Bogens DN50).

## Stand

Umgesetzt sind Meilenstein M3 (Rohrströmung, validiert) und eine erste
Oberfläche (Phase 1/2) mit 3D-Ergebnisansicht (Phase 7, Grundumfang):

| Oberfläche | Inhalt |
|---|---|
| `ui/main_window.py` | Hauptfenster: Projektbaum, Residuen/Ergebnisse, Eigenschaften, Meldungen und Protokoll |
| `ui/*_panel.py` | Eingaben Geometrie, Fluid/Randbedingungen, Netz, Solver/Rechenleistung |
| `ui/run_worker.py` | Berechnung im Hintergrundthread mit Live-Residuen und Abbruch |
| `ui/view3d_panel.py` | 3D-Ansicht: Geometrie (Flächenzuordnung), Netzschnitt (Zelltypen), Ergebnisse; interaktiv oder als Bild |
| `core/project_manager.py` | Projektdatei `.cfdproj` (JSON), unabhängig von der Oberfläche |
| `core/resource_manager.py` | CPU/RAM-Erkennung (lokal und in WSL), Profile, Prozessvorschlag |
| `app/config.py` | Einstellungen, Wahl des Berechnungssystems (lokal/WSL2) |

| Berechnungskern | Inhalt |
|---|---|
| `physics/materials.py` | Fluide (Wasser, Luft temperaturabhängig, benutzerdefiniert), inkl. c_p und λ |
| `physics/thermal.py` | Thermische Randbedingungen, Prüfungen (Sieden, Stoffwerte, Richardson-Zahl) |
| `solver/energy.py` | Energiegleichung auf dem Strömungsfeld (FV, Jayatilleke-Wandfunktion), Felder `T` und `wallHeatFlux` |
| `physics/models.py` | Fallbeschreibung `PipeSetup`, Plausibilitätsprüfung (Re-Bereich, Modellwahl, Einlauflänge, y+, Machzahl) |
| `solver/case_generator.py` | OpenFOAM-Fall mit O-Grid (`blockMesh`), Randbedingungen, Solvereinstellungen; ESI- und Foundation-Syntax |
| `solver/openfoam_manager.py` | Prozesssteuerung lokal und über WSL2, Live-Protokoll, Abbruch |
| `solver/log_parser.py` | Residuen, Konvergenz, Fehlererkennung |
| `solver/foam_io.py` | Lesen von Feldern und Netz, Zellgeometrie ohne OpenFOAM-Hilfsprogramme |
| `postprocessing/calculations.py` | Hagen-Poiseuille, Darcy-Weisbach, Colebrook, Haaland, Einlauflänge, y+, GCI |
| `postprocessing/pipe_results.py` | Druckverlust, Massenbilanz, Geschwindigkeiten, Vergleich mit Referenz |
| `postprocessing/visualization.py` | 3D-Szenen mit PyVista (Rohrachse waagerecht, gestaucht darstellbar), Bildexport |
| `geometry/cad_import.py` | STEP-Import (Gmsh/OpenCASCADE), Flächenanalyse, Zuordnungsvorschlag, Fluidvolumen aus Rohrbauteilen |
| `core/step_workflow.py` | Ablauf Netz → Rechnung → Auswertung für STEP-Geometrien, Netzstand über Prüfsumme |
| `postprocessing/case_results.py` | Geometrieunabhängige Auswertung: Totaldruckverlust, Massenbilanz, Volumenströme |
| `postprocessing/report.py` | Technischer Bericht als PDF (ReportLab) |
| `geometry/test_models.py` | Parametrischer Rohrbogen als geschlossene STL-Oberfläche (inlet/outlet/wall) |
| `meshing/snappy.py`, `mesh_settings.py` | Automatische Vernetzung mit snappyHexMesh: Hintergrundnetz, Wandverfeinerung, Prismenschichten |
| `meshing/mesh_quality.py` | Netzqualität aus checkMesh/snappyHexMesh: Nichtorthogonalität, Schiefe, Prismenabdeckung |
| `postprocessing/bend_results.py` | Totaldruckverlust und Bogenverlustbeiwert, Vergleich mit Rennels & Hudson und Idelchik |
| `core/validation_manager.py` | Abnahmekriterien, Referenzfälle, Netzstudie |

| Baugruppen (Fluide + Festkörper) | Inhalt |
|---|---|
| `geometry/cht_geometry.py` | Zerlegung der STEP-Baugruppe in Fluidräume, Festkörper und Öffnungen (Deckel) |
| `solver/cht_case.py` | Mehrbereichsnetz (snappyHexMesh, Grenzschichtzellen), OpenFOAM-CHT-Fall (chtMultiRegionSimpleFoam) |
| `core/cht_workflow.py` | Ablauf: Netz → Strömungen (parallel) → gekoppelte Energie; OpenFOAM-CHT; Störfall; Startwerte |
| `solver/cht_energy.py` | Gekoppelte Energie Fluide/Festkörper, Wand-Randbedingungen, Kontakte, Kondensation, instationär |
| `solver/field_map.py` | Startwerte vom vorherigen Netz (OpenFOAM `mapFields`) |
| `core/cht_mesh_study.py`, `core/cht_study.py` | Netzstudie (GCI) und Parameterstudie mit Betriebspunkt |
| `core/variants.py`, `core/updater.py` | Varianten vergleichen; Programm aktualisieren |
| `ui/help_window.py`, `docs/hilfe/` | Hilfefenster (F1) und Kurzanleitungen je Funktion |
| `installer/` | Setup.exe (Inno Setup, eingebettetes Python), Bau per GitHub Actions |
| `core/cht_templates.py` | Projektvorlagen (eingebaute Vorlage, eigene Vorlagen im Benutzerprofil) |
| `postprocessing/variable_density.py` | Gas-Druckverlust mit ρ(T) aus der inkompressiblen Lösung |
| `postprocessing/cht_results.py` | Kennwerte, Ergebnisqualität, Referenzvergleich, Maximaltemperaturen, y⁺, Taupunkt |
| `ui/cht_panel.py` | Oberfläche der Baugruppen-Analyse (Analysebaum wie beim Einzelfluid) |

Anleitungen: `docs/erste_schritte.md`, `docs/anleitung_waermeuebertragung.md`,
`docs/leitfaden_ergebnisqualitaet.md` (Checkliste für saubere Ergebnisse);
Validierung: `docs/validierung.md`.

## Entwicklung

    python -m venv .venv
    .venv\Scripts\activate          # Linux: source .venv/bin/activate
    pip install -r requirements.txt
    pytest

Der Ende-zu-Ende-Test wird übersprungen, wenn kein OpenFOAM gefunden wird.

## Referenzfälle rechnen (Linux/WSL mit OpenFOAM)

Aus dem Verzeichnis oberhalb von `cfd_studio/`:

    python -m cfd_studio.core.validation_manager laminar
    python -m cfd_studio.core.validation_manager turbulent
    python -m cfd_studio.core.validation_manager laminar --study   # Netzstudie (GCI)
    python -m cfd_studio.core.validation_manager bend --cells-per-d 6   # 90°-Bogen, snappyHexMesh
    python -m cfd_studio.core.validation_manager heat_laminar     # Wärmeübergang laminar (Nu → 3,66)
    python -m cfd_studio.core.validation_manager heat_turbulent   # Wärmeübergang turbulent (Gnielinski)

Ergebnisse und ein JSON-Bericht landen in `validation_runs/`.
