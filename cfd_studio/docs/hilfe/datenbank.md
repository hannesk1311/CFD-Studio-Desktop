# Werkstoff- und Fluiddatenbank

**Extras → Werkstoff- und Fluiddatenbank …**

## Eigene Festkörper

Werte: Wärmeleitfähigkeit λ, Dichte ρ, Wärmekapazität c_p und die **höchste
Dauertemperatur**. Gegen sie bewertet der Reiter *Maximaltemperaturen*.

## Eigene Fluide

Flüssigkeit oder Gas mit festen Stoffwerten. Beim Gas wird die Dichte aus
der Molmasse berechnet.

### Temperaturabhängige Stoffwerte

Die meisten eingebauten Medien haben eine **Temperaturtabelle** (Spalte
„Temperaturtabelle“): Dichte, c_p, λ und μ bei vielen Temperaturen. Die
Rechnung nimmt c_p, λ und μ je Zelle aus der Tabelle (eigener Löser) bzw. bei
der mittleren Temperatur (OpenFOAM, dort konstant je Fluid). Dazwischen wird
linear interpoliert. **Außerhalb des Tabellenbereichs gilt der Randwert**;
die Auswertung warnt, wenn Ein-/Austritts- oder Wandtemperatur
herausfallen.

Herkunft der eingebauten Tabellen: CoolProp 8.1.0 (coolprop.org). Reinstoffe
aus Fundamentalzustandsgleichungen (Wasser IAPWS-95, Luft nach Lemmon u. a.),
Sole, Glykol-Wasser, Meerwasser und Wärmeträgeröle aus den
CoolProp-Korrelationen (Melinder, MIT-Meerwasser, Herstellerdaten). Flüssigkeiten
gelten bei 1,01325 bar bzw. dem Sättigungsdruck (flüssig); Gase bei 1,01325 bar,
ihre Dichte rechnet das Programm mit dem idealen Gas beim tatsächlichen Druck.
Stichprobe gegen NIST-Webbook: Wasser 60 °C und Stickstoff 300 °C stimmen auf
0,05 bis 1 % überein.

Eigene Tabelle: Fluid anlegen (oder ein eingebautes kopieren), **Temperaturtabelle …**
wählen, Zeilen eintragen oder aus Excel/CSV einfügen (Spalten T [°C],
ρ [kg/m³], c_p [J/(kg·K)], λ [W/(m·K)], μ [mPa·s]). Mindestens zwei Zeilen,
alle Werte positiv. Ohne Tabelle gelten die festen Werte.

Ohne Tabelle (konstante Richtwerte, je nach Produkt verschieden): Hydrauliköl,
Dieselkraftstoff, Heizöl EL, Abgas-Näherung.

## Temperaturabhängige Festkörper

Werkstoffe können eine Tabelle **T, λ, c_p** haben (Knopf **Temperaturtabelle …** im Reiter
*Festkörper*). Der eigene Löser rechnet dann λ je Zelle aus dem Temperaturfeld
(iterativ, an den Zellgrenzen harmonisch gemittelt). Unter *Rechensteuerung* lässt sich
das mit **Festkörper: Wärmeleitfähigkeit λ(T)** ein- und ausschalten.
OpenFOAM rechnet mit einem festen λ bei der mittleren Eintrittstemperatur der Fluide.
Die Dichte bleibt konstant; c_p wirkt in der stationären Rechnung nicht.

Eingebaut mit Tabelle sind **Edelstahl 1.4301** (AISI 304, Incropera Tab. A.1, 27 … 727 °C),
**Kupfer** (0 … 527 °C; c_p konstant) und **Stahl unlegiert** (EN 1993-1-2, 20 … 900 °C).
Die Herkunft steht im Dialog. Die λ-Formel für den unlegierten Stahl konnte ich online nicht
gegenlesen. Auch alle anderen eingebauten Werkstoffe haben eine Tabelle; bei einem Teil der Dichtungen
ist λ geschätzt (Herkunft im Dialog). Wurde im
Projekt ein fester λ-Wert von Hand eingetragen, gilt dieser.
Außerhalb des Tabellenbereichs gilt der Randwert.

## Tipps

- Eingebaute Stoffe (grau) kopieren und dann ändern.
- Projekte speichern die Stoffwerte mit. Eine Rechnung bleibt
  nachvollziehbar, auch wenn der Stoff später geändert wird.
- Datei: `werkstoffe.json` im Benutzerprofil.
