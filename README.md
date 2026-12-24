# CFD Studio

Windows-Oberfläche für Strömungs- und Wärmesimulationen mit OpenFOAM: STEP-Datei importieren, Randbedingungen
setzen, vernetzen, rechnen, auswerten – ohne Linux-Terminal.

*English: CFD Studio is a German-language desktop GUI for flow and conjugate heat transfer simulations with
OpenFOAM (via WSL2 or natively on Windows), including STEP import, meshing, post-processing and PDF reports.*

![CFD Studio mit dem Beispiel Rohrbogen](docs/bilder/cfd_studio.png)

> **Stand: 0.1.0, in Entwicklung.** Die Ergebnisse sind eine Entwicklungshilfe und kein Nachweis nach Norm. Prüfe sie
> immer mit Handrechnung, Netzstudie oder Messung, bevor du dich darauf verlässt.

## Was es kann

- **Einzelne Fluide:** Rohre, Bögen, Verteiler; Druckverlust, Volumenströme, Kennlinie, Netzstudie mit GCI
- **Wärmetauscher und Baugruppen:** Fluide und Festkörper gekoppelt (CHT), eigener Löser oder OpenFOAM
  `chtMultiRegionSimpleFoam`, temperaturabhängige Stoffwerte, Kondensation
- **Festigkeit nach CFD:** Wärmespannungen mit CalculiX aus den berechneten Temperaturen
- **Auswertung:** Schnitte, Stromlinien, Isoflächen, Berichte als PDF und Word, Export nach Excel
- **KI-Assistent (optional):** lokal mit Ollama oder über einen eigenen API-Zugang

## Beispiel: Doppelrohr-Wärmeübertrager

Heißes Abgas (300 °C) strömt durch das Innenrohr, Wasser (60 °C) im Gleichstrom durch den Ringspalt. Das Abgas kühlt
dabei auf 165 °C ab. Die Bilder zeigen das mitgelieferte Beispiel als Halbmodell mit einem feineren Netz (rund 621.000
Zellen), gerechnet mit OpenFOAM (`chtMultiRegionSimpleFoam`) und dargestellt mit PyVista.

![Temperaturfeld im aufgeschnittenen Doppelrohr-Wärmeübertrager](docs/bilder/doppelrohr_temperatur.png)

*Temperatur in Abgas, Stahl und Wasser, Blick auf die Schnittebene. Länge auf 30 % gestaucht.*

![Strömungsbahnen von Wasser und Abgas](docs/bilder/doppelrohr_stroemungsbahnen.png)

*Strömungsbahnen: Das Wasser wirbelt nach dem Eintritt (rechts) um das Innenrohr und beruhigt sich dann. Abgas
einfarbig violett. Länge auf 30 % gestaucht; über 1,6 m/s bleibt die Farbe rot.*

![Geschwindigkeit am Wassereintritt](docs/bilder/doppelrohr_wassereintritt.png)

*Detail am Wassereintritt, unverzerrt: Geschwindigkeit des Wassers im Schnitt, Stahl grau, Abgas violett.*

## Installation

> **Der erste Release ist in Vorbereitung.** Bis dahin gibt es noch keine Setup-Datei zum Herunterladen, und CFD
> Studio lässt sich nur aus dem Quellcode starten.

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

## Wie genau ist es?

Auszug aus der [Validierung](cfd_studio/docs/validierung.md):

| Fall | CFD Studio | Referenz | Abweichung |
|---|---|---|---|
| Rohr laminar, Re ≈ 1000, Δp/L | 32,55 Pa/m | Hagen-Poiseuille 32,06 Pa/m | +1,5 % |
| Rohr turbulent, Re ≈ 50 000, Δp/L | 213,4 Pa/m | Colebrook 208,7 Pa/m | +2,2 % |
| 90°-Bogen DN50, Verlustbeiwert | 0,234 | Rennels & Hudson 0,250 / Idelchik 0,221 | −6,4 % / +5,9 % |
| Doppelrohr-Wärmetauscher, Wärmestrom | 568 W | ε-NTU mit Rippenwirkung 548 W | +3,6 % |

## Bekannte Grenzen

- Der eigene Löser rechnet die Strömung mit konstanter Dichte. Für den Druckverlust stark abkühlender Gase ist der
  OpenFOAM-Löser maßgeblich.
- OpenFOAM verträgt keine Leerzeichen in Pfaden.
- Oberfläche und Dokumentation gibt es nur auf Deutsch.
- API-Schlüssel für den KI-Assistenten stehen im Klartext in den Benutzereinstellungen.
- `cfd_studio_api.py` ist eine lokale Schnittstelle ohne Anmeldung. Nicht ins Netz stellen.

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
