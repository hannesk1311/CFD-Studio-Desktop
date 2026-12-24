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

## Beispiel: Rohrbündel-Wärmeübertrager

Heißes Abgas (300 °C, 144 kg/h) strömt durch 19 Stahlrohre, Wasser (60 °C, 12 l/min) umspült sie im Mantel. Sechs
Umlenkbleche lenken das Wasser quer über die Rohre, insgesamt fließen beide im Gegenstrom. Das Abgas kühlt auf rund
155 °C ab, das Wasser erwärmt sich um etwa 7 K. Übertragen werden rund 6 kW.

Gerechnet als Halbmodell mit rund 1,39 Mio. Zellen in OpenFOAM (`chtMultiRegionSimpleFoam`), dargestellt mit PyVista.
Die Rechnung wurde für diese Bilder vorzeitig beendet und ist nicht vollständig konvergiert (Energiebilanz auf rund 6 %
geschlossen, die Strömung im mittleren Rohr noch nicht eingeschwungen). Die Zahlen sind deshalb Richtwerte.

![Rohrbündel-Wärmeübertrager im Schnitt: Abgas in den Rohren, Strömungsbahnen des Wassers im Mantel](docs/bilder/rohrbuendel_stroemung.png)

*Abgastemperatur in den Rohren und Strömungsbahnen des Wassers. Das Abgas tritt links ein, das Wasser unten rechts ein
und oben links aus. Über 0,3 m/s bleibt die Farbe des Wassers gleich.*

![Temperaturfeld im aufgeschnittenen Rohrbündel-Wärmeübertrager](docs/bilder/rohrbuendel_temperatur.png)

*Temperatur in Abgas, Stahl und Wasser.*

![Temperatur des Wassers in den Kammern zwischen den Umlenkblechen](docs/bilder/rohrbuendel_wassertemperatur.png)

*Das Wasser erwärmt sich von Kammer zu Kammer (eigene Farbskala; über 70 °C bleibt die Farbe gleich).*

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
