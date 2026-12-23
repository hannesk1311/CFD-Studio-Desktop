# Projekte anlegen, öffnen und speichern

**Wozu:** Ein Projekt fasst Geometrie, Einstellungen, Netz und alle Läufe in
einem Ordner zusammen.

## So geht's

1. **Datei → Neues Projekt …** öffnet den **Assistenten** (siehe unten).
   Schneller geht es mit **Neu aus Vorlage …**: Name, Ordner, Modell und
   eine [Vorlage](vorlagen.md) wählen, fertig.
2. Den Speicherort **ohne Leerzeichen** wählen, z. B.
   `C:\Users\<Name>\CFD_Studio_Projekte`. OpenFOAM kommt mit Leerzeichen im
   Pfad nicht zurecht.
3. **Datei → Speichern** (Strg+S) sichert die Eingaben. Ergebnisse werden
   beim Rechnen automatisch gespeichert.
4. **Datei → Projekt öffnen …** bzw. **Zuletzt geöffnet** lädt ein
   Projekt wieder. Ein Doppelklick auf die Projektdatei geht auch, wenn CFD
   Studio mit der Setup.exe installiert ist.

## Der Assistent

Links steht ein Bild zur Seite, rechts der **Navigator** mit allen Seiten.
Seiten kannst du dort direkt anklicken. **Fertigstellen** geht jederzeit;
für nicht besuchte Seiten gelten die Standardwerte. Ein ⚠ zeigt, wo noch
etwas fehlt.

| Seite | Was du festlegst |
|---|---|
| Projektkonfiguration | Name, Ordner, STEP-Modell, Kommentar; oder eine neue Simulation im offenen Projekt |
| Einheitensystem | Einheiten der Ergebnisanzeige |
| Analysetyp | Wärmeleitung in Festkörpern, Strahlung, Schwerkraft |
| Fluide | Projektfluide, laminar oder turbulent, Kondensation |
| Standard-Werkstoff | Werkstoff der Festkörper (nur mit Wärmeleitung) |
| Wandbedingungen | was an den Außenwänden gilt, Rauheit |
| Anfangsbedingungen | Druck und Temperaturen beim Start |
| Ergebnis- und Geometrieauflösung | Netzstufe 1 bis 7, kleinste Spaltweite |

Ein- und Auslässe setzt du danach im Analysebaum, wie in SolidWorks Flow.
Ausgegraute Punkte kann der Rechenkern noch nicht; der Grund steht daneben.

## Einstellungen später ändern

**Projekt → Allgemeine Einstellungen …** (auch per Rechtsklick auf den
Projektnamen) zeigt dieselben Seiten für das offene Projekt. Geschrieben wird
nur, was du dort änderst. Einzelne Werte aus dem Baum bleiben erhalten.

## Rechtsklick auf den Projektnamen

| Eintrag | Wirkung |
|---|---|
| Ausführen … | „Berechnung starten“ (F5) |
| Projekt klonen … / Vorlage erstellen … | siehe unten und [Vorlagen](vorlagen.md) |
| Projekt löschen … | löscht das Projekt **endgültig** (nicht in den Papierkorb), nach Rückfrage |
| Projektverzeichnis öffnen | Ordner im Explorer |
| Basisnetz anzeigen | Hintergrundgitter in der Grafik |

**Projekt löschen** (auch im Menü *Projekt*) nennt vorher alles, was
verschwindet: Projektdatei und die Ordner für Modell, Netz und Läufe.
Berichte und eigene Dateien bleiben liegen. Liegt im Ordner noch ein weiteres
Projekt, oder enthält er Fremdes und heißt nicht wie das Projekt, wird nur die
Projektdatei gelöscht.

## Projekt klonen

**Projekt → Projekt klonen …** legt eine Kopie mit allen Eingaben an, auf
Wunsch mit Ergebnissen. Bei einer Baugruppe entsteht eine weitere
[Simulation](simulationen.md) im selben Projekt, beim einzelnen Fluid ein
eigener Projektordner.

## Tipps

- **Speichern unter …** kopiert den ganzen Projektordner mit Modell, Netz und
  Läufen, z. B. für eine Variante mit geänderter Geometrie. Danach arbeitest
  du in der Kopie; das Original bleibt so, wie es zuletzt gespeichert war.
  Vergleichen lassen sich die Varianten dann unter
  [Varianten vergleichen](varianten.md).
- **Modell neu importieren:** Fluide, Werkstoffe und Randbedingungen gehen mit.
  Was es im neuen Modell nicht mehr gibt, steht danach im Protokoll.
- Jeder Lauf liegt im Projektordner unter `laeufe/`. Alte Läufe kannst du
  dort löschen, wenn der Platz knapp wird.
- Projekte sind vom Programm getrennt. Updates verändern sie nicht.
