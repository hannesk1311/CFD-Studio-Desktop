# Mehrere Simulationen in einem Projekt

Ein Projekt kann mehrere **Simulationen** enthalten – wie die Studien in SolidWorks Flow Simulation.
Jede Simulation hat eigene Einstellungen (Fluide, Randbedingungen, Wände, Rechensteuerung) und eigene Läufe.
Geometrie, Bauteilzuordnung und Netz gehören zum Projekt.

## So geht's

1. Im Analysebaum steht **ganz oben** der Ordner **Simulationen**. Die aktive Simulation ist fett und mit „(aktiv)“ markiert.
2. **Doppelklick** auf eine Simulation macht sie aktiv; Einstellungen und Läufe wechseln mit.
3. **Rechtsklick** auf Simulationen oder eine Simulation:
   - **Neue Simulation (Kopie der aktiven) …** übernimmt alle Einstellungen, zum Beispiel für eine geänderte Randbedingung.
   - **Neue leere Simulation …** startet ohne gewählte Ein- und Auslässe.
   - **Umbenennen …**, **Löschen …** (die Rechenordner bleiben auf der Platte, nur die Zuordnung entfällt).
4. **Simulationen vergleichen …** (Rechtsklick oder Doppelklick auf den Eintrag) zeigt die Ergebnisse
   des jeweils **letzten Laufs** der gewählten Simulationen nebeneinander.

## Neues Projekt: keine Randbedingungen vorbelegt

Bei einem neuen Projekt und in einer leeren Simulation steht bei jedem Fluid **„– nicht gewählt –“**
für Einlass und Auslass. Vor dem Start der Rechnung oder einer Studie prüft das Programm das und nennt,
was fehlt. Der Einlass muss sich vom Auslass unterscheiden.

Schneller zur Kopie: **Projekt → Projekt klonen …** legt eine neue Simulation mit allen Eingaben an, auf Wunsch
mit den Ergebnissen. Im Assistenten geht dasselbe mit *Modell des offenen Projekts verwenden*.

## Hinweise

- Alle Simulationen eines Projekts teilen sich ein Netz. Ändert eine Simulation das Netz, wird beim Wechsel neu vernetzt.
- Die Liste der Läufe, FEM und Studien zeigen nur die aktive Simulation.
- Die einfache Parameterstudie fließt nicht in den Vergleich ein; Fallstudien dagegen schon über ihren eigenen Vergleich.
