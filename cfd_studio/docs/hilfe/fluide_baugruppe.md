# Fluide und Randbedingungen (Baugruppe)

**Wozu:** Je Fluidraum festlegen, was hindurchströmt.

## So geht's

1. Im Analysebaum **Fluid-Teilgebiete** (Stoff) bzw. **Randbedingungen**
   (Ein- und Auslässe) wählen. Die Tabelle hat eine Spalte je Fluid.
2. Je Fluid:
   - **Name** (z. B. abgas, wasser) und **Gas** oder **Flüssigkeit**
   - **Einlass** und **Auslass**: die Deckel
   - **Massenstrom** (kg/h) oder **Volumenstrom** (m³/h), beim Halbmodell
     für die Hälfte
   - **Eintrittstemperatur** und **Druck am Auslass** (letzte Zeile der Tabelle, bar absolut (absolut, z. B.
     3 bar für Heizungswasser)
   - **Stoff**: Wasser bzw. Luft/Abgas (temperaturabhängig) oder ein Stoff
     aus der [Datenbank](datenbank.md), z. B. Wasser-Glykol
   - **Brennstoff und Luftzahl λ** beim Abgas: Daraus folgen
     Zusammensetzung, c_p, λ, μ und Taupunkt. Mit installiertem
     **Cantera** rechnet das Programm c_p, Wärmeleitfähigkeit und Viskosität
     der Gasmischung (CO₂, H₂O, O₂, N₂) von −50 bis **1000 °C**. Ohne Cantera
     gilt die Näherung: c_p aus der Zusammensetzung bis 627 °C, λ und μ wie Luft,
     Temperatur bei 400 °C begrenzt (Hinweis: bei Abgas über 400 °C Cantera
     installieren, `pip install cantera`). Schwefeldioxid bleibt unberücksichtigt.
     Der OpenFOAM-Löser nutzt dieselben Werte als Polynome in T (250 bis 1273 K,
     Abweichung unter 1 %; das braucht OpenFOAM ESI ab v2506, polynomial/hPolynomial
     mit perfectGas, ältere Versionen brechen beim Start mit unbekanntem Thermo-Typ ab); nur für Abgas aus Brennstoff und Luftzahl, Gase aus
     der Datenbank und Luft ohne Brennstoff behalten die bisherigen Werte. Ohne
     Cantera rechnet er mit konstantem c_p bei der mittleren Temperatur und den
     Sutherland-Werten von Luft, ohne Fehler und ohne Warnung.
   - **Verschmutzung**: Belag auf allen Wänden dieses Fluids, z. B.
     „Abgas Erdgas/Flüssiggas“ oder Kalk

## Fluidteilraum: Anfangswerte

Ein Fluid unter **Fluid-Teilgebiete** anklicken. Über der Tabelle stehen wie
in Flow Simulation:

- **Fluidtyp** und **Fluid**
- **Eigene Anfangsgeschwindigkeit** Vx, Vy, Vz (m/s)
- **Eigene Anfangstemperatur** T (°C)

Ohne Haken kommen die Startwerte wie bisher aus dem Vorlauf, dem letzten Lauf
oder den Vorgaben. Mit Haken ersetzen sie diese im ganzen Teilraum. Am
Ergebnis einer stationären Rechnung ändern Anfangswerte nichts, sie
beeinflussen nur den Weg dorthin.

Der Löser **CFD Studio** nutzt die Anfangsgeschwindigkeit; die
Anfangstemperatur **ignoriert** er, weil er die Temperatur stationär in einem
Schritt löst. Die Einstellung **Eigene Starttemperaturen** unter
*Rechensteuerung* gilt für alle Fluide ohne eigene Angabe (nur OpenFOAM).

## Tipps

- Bei der Luftzahl λ ist 1,0 die stöchiometrische Verbrennung,
  Brennwertgeräte arbeiten meist mit 1,2 bis 1,4.
- Eine Zeile pro Öffnung im Baum unter *Randbedingungen* zeigt
  Einlässe und Auslässe zur Kontrolle. Weitere Öffnungen, Drücke und andere
  Vorgaben: [Randbedingungen an Öffnungen](oeffnungen.md).

**Weiter:** [Festkörper](festkoerper.md)
