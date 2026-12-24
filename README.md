# CFD Studio

Windows-Oberfläche für Strömungs- und Wärmesimulationen mit OpenFOAM: STEP-Datei importieren, Randbedingungen
setzen, vernetzen, rechnen, auswerten – ohne Linux-Terminal.

*English: CFD Studio is a German-language desktop GUI for flow and conjugate heat transfer simulations with
OpenFOAM (via WSL2 or natively on Windows), including STEP import, meshing, post-processing and PDF reports.*

![CFD Studio mit dem Beispiel Rohrbündel-Wärmeübertrager: Temperatur im Längsschnitt, je Fluid eine Farbskala](docs/bilder/cfd_studio.png)

> **Stand: 0.1.0, in Entwicklung.** Die Ergebnisse sind eine Entwicklungshilfe und kein Nachweis nach Norm. Prüfe sie
> immer mit Handrechnung, Netzstudie oder Messung, bevor du dich darauf verlässt.

## Was es kann

- **Einzelne Fluide:** Rohre, Bögen, Verteiler; Druckverlust, Volumenströme, Kennlinie, Netzstudie mit GCI
- **Wärmetauscher und Baugruppen:** Fluide und Festkörper gekoppelt (CHT) mit OpenFOAM
  `chtMultiRegionSimpleFoam`, temperaturabhängige Stoffwerte, Kondensation
- **Festigkeit nach CFD:** Wärmespannungen mit CalculiX aus den berechneten Temperaturen
- **Auswertung:** Schnitte, Stromlinien, Isoflächen, Berichte als PDF und Word, Export nach Excel
- **KI-Assistent (optional):** lokal mit Ollama oder über einen eigenen API-Zugang
- **Von außen steuerbar:** über Claude Code, eigene Skripte oder andere Programme

## Beispiel: Rohrbündel-Wärmeübertrager

Heißes Abgas (300 °C, 144 kg/h) strömt durch 19 Stahlrohre, Wasser (60 °C, 12 l/min) umspült sie im Mantel. Sechs
Umlenkbleche lenken das Wasser quer über die Rohre, insgesamt fließen beide im Gegenstrom. Das Abgas kühlt auf rund
155 °C ab, das Wasser erwärmt sich um etwa 7 K. Übertragen werden rund 6 kW.

Gerechnet als Halbmodell mit rund 1,39 Mio. Zellen in OpenFOAM (`chtMultiRegionSimpleFoam`).
Das fertig gerechnete Beispiel liegt bei (**Hilfe → Beispiel Wärmetauscher öffnen**), seine Energiebilanz schließt auf
1 %. Alle Bilder zeigen dieses Ergebnis.

![Rohrbündel-Wärmeübertrager im Längsschnitt: Temperatur von Abgas und Stahl, Stromlinien des Wassers im Mantel](docs/bilder/rohrbuendel_stromlinien.png)

*Temperatur von Abgas und Stahl im Schnitt, dazu die Stromlinien des Wassers um die Umlenkbleche. Das Abgas tritt links
ein, das Wasser unten rechts ein und oben links aus. Über 70 °C bleibt die Farbe des Wassers gleich.*

![Vier Querschnitte durch das Rohrbündel mit der Temperatur von Abgas, Stahl und Wasser](docs/bilder/rohrbuendel_querschnitte.png)

*Temperatur in vier Querschnitten: Das Abgas kühlt von links nach rechts ab.*

![Druck von Abgas und Wasser im Längsschnitt](docs/bilder/rohrbuendel_druck.png)

*Druck im Längsschnitt, bezogen auf den kleinsten Wert je Fluid.*

## Installation

**Windows 10/11 (64 Bit):**

1. Unter [Releases](https://github.com/hannesk1311/cfd-studio-desktop/releases/latest) die
   `CFD_Studio_Setup_….exe` laden und starten. Python ist eingebaut, und das Setup lädt OpenFOAM für Windows gleich
   mit. Administratorrechte sind nicht nötig. Die Datei ist nicht signiert, Windows zeigt deshalb eine Warnung.
2. Nur für Festigkeitsrechnungen (CalculiX) zusätzlich WSL2 einrichten:
   [Schritt-für-Schritt-Anleitung](cfd_studio/docs/installation_windows.md). Dafür sind einmalig Administratorrechte
   nötig.
3. In CFD Studio unter **Extras → Systemprüfung** kontrollieren, ob alles da ist.

**Aus dem Quellcode (Windows oder Linux, Python 3.12 oder neuer):**

    git clone https://github.com/hannesk1311/cfd-studio-desktop.git
    cd cfd-studio-desktop
    python -m venv .venv
    .venv\Scripts\activate          # Linux: source .venv/bin/activate
    pip install -r cfd_studio/requirements.txt
    python -m cfd_studio.app.main

Zum Einstieg: **Hilfe → Beispielprojekt öffnen (90°-Rohrbogen)** und
[Erste Schritte](cfd_studio/docs/erste_schritte.md).

## Mit Claude Code und anderen Programmen nutzen

CFD Studio ist darauf ausgelegt, auch von außen bedient zu werden. Bei Wärmetauschern und Baugruppen läuft der
ganze Ablauf vom STEP-Import bis zum Bericht ohne Oberfläche, und jeder Schritt gibt seine Ergebnisse als lesbaren Text
aus. So kann ein KI-Agent oder ein eigenes Skript eine Simulation aufsetzen, rechnen und auswerten.

- **Claude Code:** Der Skill `cfd-simulation` liegt bei. Öffne den Programmordner in Claude Code und schreibe zum
  Beispiel: *„Rechne diese STEP-Datei: Abgas 300 °C, 144 kg/h, Wasser 60 °C, 12 l/min.“* Claude führt dich durch
  Werkstoffe, Randbedingungen, Netz und Rechnung und fragt nach, wenn Angaben fehlen.
- **Andere KI-Agenten:** [Anweisungen und Wissen](docs/copilot_agent) für einen eigenen Agenten, etwa in Microsoft
  Copilot, liegen ebenfalls bei.
- **Skripte und Kommandozeile:** Alle Schritte gibt es als Befehle, zum Beispiel für Fallstudien oder Rechnungen über
  Nacht:

      python -m cfd_studio.core.sim_cli neu projekt waermetauscher.step
      python -m cfd_studio.core.sim_cli setup projekt randbedingungen.json
      python -m cfd_studio.core.sim_cli netz projekt
      python -m cfd_studio.core.sim_cli rechnen projekt --openfoam
      python -m cfd_studio.core.sim_cli bericht projekt --pdf bericht.pdf

- **Eigene Programme:** `cfd_studio_api.py` stellt die wichtigsten Schritte als lokale Web-Schnittstelle bereit (STEP
  hochladen, einrichten, rechnen, Status abfragen). Dafür zusätzlich `pip install fastapi uvicorn python-multipart`.

Projekte, die so entstehen, lassen sich danach in der Oberfläche öffnen und weiterbearbeiten. Prüfe Randbedingungen und
Ergebnisse auch dann selbst, wenn ein KI-Agent sie eingetragen hat.

## Wie genau ist es?

Auszug aus der [Validierung](cfd_studio/docs/validierung.md):

| Fall | CFD Studio | Referenz | Abweichung |
|---|---|---|---|
| Rohr laminar, Re ≈ 1000, Δp/L | 32,55 Pa/m | Hagen-Poiseuille 32,06 Pa/m | +1,5 % |
| Rohr turbulent, Re ≈ 50 000, Δp/L | 213,4 Pa/m | Colebrook 208,7 Pa/m | +2,2 % |
| 90°-Bogen DN50, Verlustbeiwert | 0,234 | Rennels & Hudson 0,250 / Idelchik 0,221 | −6,4 % / +5,9 % |

## Bekannte Grenzen

- Kondensation rechnet ohne Wasserfilm und ohne Nebel im Gas. Störfall und Lastprofil gibt es mit OpenFOAM noch nicht.
- OpenFOAM verträgt keine Leerzeichen in Pfaden.
- Oberfläche und Dokumentation gibt es nur auf Deutsch.
- API-Schlüssel für den KI-Assistenten stehen im Klartext in den Benutzereinstellungen.
- Die lokale Web-Schnittstelle zum Fernsteuern (`cfd_studio_api.py`) hat keine Anmeldung. Nur lokal nutzen, nicht ins
  Netz stellen.

## Rückmeldung

Erfahrungen aus der Praxis helfen am meisten, besonders Vergleiche mit Messwerten oder anderen Programmen.

- **Fehler oder Vorschlag:** [neues Issue anlegen](https://github.com/hannesk1311/CFD-Studio-Desktop/issues/new/choose),
  gern auch auf Englisch.
- Issues sind öffentlich. Hänge Modelle nur an, wenn sie öffentlich sein dürfen.

## Entwicklung

    cd cfd_studio
    pytest

Tests, die OpenFOAM oder CalculiX brauchen, werden ohne diese Programme übersprungen. Den Aufbau des Codes beschreibt
[cfd_studio/README.md](cfd_studio/README.md).

## Lizenz

Copyright (C) 2026 hannesk1311

CFD Studio ist freie Software unter der [GNU General Public License](LICENSE), Version 3 oder (nach deiner Wahl) jeder
späteren Version. Sie wird **ohne jede Gewährleistung** bereitgestellt. Lizenzen der verwendeten Komponenten:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

OpenFOAM® ist eine Marke der OpenCFD Ltd. SolidWorks ist eine Marke der Dassault Systèmes. CFD Studio steht mit keinem
der beiden Unternehmen in Verbindung und wird von ihnen weder unterstützt noch vertrieben.
