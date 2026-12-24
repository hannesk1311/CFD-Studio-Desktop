# Störfall: Pumpe oder Gebläse aus

**Wozu:** Was passiert, wenn ein Fluid stehen bleibt? Wird das Wasser zu
heiß, kocht es?

> **Derzeit nur für ältere Läufe:** Störfall und Lastprofil brauchen einen Lauf des CFD-Studio-Lösers. Neue Rechnungen
> laufen mit OpenFOAM, dafür gibt es beides noch nicht.

## So geht's

1. Einen stationären Lauf rechnen.
2. Rechtsklick auf den Lauf → **Störfall: Pumpe/Gebläse aus …**.
3. Das stehende Fluid, die Dauer und die Zahl der Zeitschritte wählen.
4. Reiter **Zeitverlauf**: Temperaturen über der Zeit. CFD Studio meldet,
   wann eine Flüssigkeit die Siedetemperatur beim Auslassdruck erreicht.

## Grenzen

Das stehende Fluid leitet nur Wärme. Auftrieb und Sieden selbst werden nicht
gerechnet. Die Siedezeit ist deshalb eher vorsichtig, also früher als in
Wirklichkeit.

## Lastprofil

Rechtsklick auf einen Lauf → **Lastprofil (Anfahren/Last/Abfahren) …**:
Stützpunkte `Zeit, Durchsatzfaktor, Eintrittstemperatur` je Fluid, dazwischen
wird linear verlaufen. Das Profil startet aus dem stationären Zustand eines
Laufs mit dem eigenen Löser. Als **kritischer Zustand** gilt der Zeitpunkt mit
der größten Temperaturspreizung im Festkörper (der Anfangszustand zählt
mit); die Festigkeitsrechnung verwendet diese Temperaturen.
