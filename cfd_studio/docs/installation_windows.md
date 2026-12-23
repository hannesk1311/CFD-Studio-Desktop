# CFD Studio unter Windows einrichten

Diese Anleitung setzt keine Programmiererfahrung voraus. **Mit der Setup.exe
genügt Teil A**, sie richtet OpenFOAM gleich mit ein. Teil B (WSL2) ist nur für
die Festigkeitsrechnung nötig oder wenn du lieber unter Linux rechnest.

## A – Oberfläche installieren

### Empfohlen: Setup.exe (etwa 10 Minuten)

1. Auf GitHub die [neueste Version](https://github.com/hannesk1311/cfd-studio-desktop/releases/latest)
   öffnen und unter **Assets** die `CFD_Studio_Setup_….exe` laden.
2. Die Setup.exe starten. Administratorrechte sind nicht nötig. Windows
   kann vor einem „unbekannten Herausgeber“ warnen: *Weitere
   Informationen → Trotzdem ausführen*.
3. Das Häkchen bei **„OpenFOAM für Windows mit einrichten“** stehen lassen. Das
   Setup lädt den Rechenkern dann von openfoam.com (rund 200 MB) und richtet ihn
   samt Microsoft MPI ein, ebenfalls ohne Administratorrechte. Mit der Auswahl
   gelten auch die Lizenzbedingungen von Microsoft für MPI. Hat das nicht
   geklappt: Startmenü → „CFD Studio – OpenFOAM für Windows einrichten“.
4. Fertig: CFD Studio steht im Startmenü und auf Wunsch auf dem Desktop.
   Python ist eingebaut, eine eigene Python-Installation ist nicht nötig.
   Projektdateien lassen sich per Doppelklick öffnen.

**Updates:** *Hilfe → Nach Updates suchen …* führt zur neuesten Setup.exe.
Sie installiert über die alte Version, Projekte bleiben erhalten.
Deinstallieren geht wie bei jedem Programm unter *Einstellungen → Apps*.

### Alternativ: ZIP und Batch-Datei (etwa 15 Minuten)

1. **Python installieren:** Auf python.org „Python 3.12“ für Windows laden
   und installieren. Im ersten Fenster des Installers unbedingt
   **„Add python.exe to PATH“** ankreuzen.
2. **CFD Studio herunterladen:** Auf GitHub das Repository öffnen, dann
   **Code → Download ZIP**. Die ZIP-Datei in einen
   Ordner **ohne Leerzeichen** entpacken, z. B. `C:\CFD`.
3. **Starten:** Im entpackten Ordner doppelt auf **`CFD_Studio_starten.bat`**
   klicken. Beim ersten Mal werden die benötigten Programmteile geladen,
   das dauert einige Minuten. Danach öffnet sich CFD Studio. Ab dann reicht
   der Doppelklick.

Die Oberfläche funktioniert jetzt: STEP importieren, Flächen zuordnen,
Einstellungen vornehmen. Zum Vernetzen und Rechnen fehlt noch Teil C (ohne
WSL2) oder Teil B (mit WSL2).

## B – Bei Bedarf: WSL2 und OpenFOAM (etwa 30 Minuten)

OpenFOAM läuft unter Linux. Windows bringt dafür ein eingebautes Linux mit
(WSL2). Es geht auch ohne WSL2, siehe Teil C.

1. **Ubuntu installieren:** Startmenü → „PowerShell“ → Rechtsklick → **Als
   Administrator ausführen**, dann eingeben:

       wsl --install -d Ubuntu-24.04

   PC neu starten. Danach öffnet sich Ubuntu und fragt nach Benutzername und
   Passwort (frei wählbar, merken).
2. **OpenFOAM installieren:** Im Ubuntu-Fenster eingeben (eine Zeile):

       bash /mnt/c/CFD/<Ordnername>/cfd_studio/tools/openfoam_in_wsl_installieren.sh

   `<Ordnername>` ist der entpackte Ordner aus Teil A. Das Skript fragt
   einmal nach dem Ubuntu-Passwort und prüft am Ende, ob alles da ist.
   Das Skript installiert auch CalculiX (`ccx`) für die Festigkeitsrechnung
   nach CFD. Wer OpenFOAM schon hat, installiert CalculiX nachträglich im
   Ubuntu-Fenster mit:

       sudo apt-get update && sudo apt-get install -y calculix-ccx

3. **Prüfen:** In CFD Studio **Extras → Systemprüfung** öffnen. Alle Zeilen
   sollten grün sein. Fehlt etwas, steht in der Spalte „Behebung“ der Befehl;
   Doppelklick kopiert ihn.

## C – OpenFOAM direkt unter Windows, ohne Setup.exe

Die Setup.exe erledigt das von selbst. Bei der ZIP-Variante oder aus dem
Quellcode im Programmordner eingeben:

    python -m cfd_studio.tools.openfoam_windows

Das lädt das Windows-Paket (v2606) von openfoam.com, prüft es und legt es nach
`%LOCALAPPDATA%\CFD-Studio-OpenFOAM` bzw. `C:\CFD-Studio-OpenFOAM`, wenn der
Benutzername ein Leerzeichen oder Umlaute enthält. Danach *Extras →
Systemprüfung* öffnen.

Umschalten zwischen beiden Wegen: *Extras → Einstellungen →
Berechnungssystem*. Die Einstellung „Automatisch“ nimmt WSL2, wenn dort ein Linux eingerichtet
ist, sonst OpenFOAM direkt unter Windows. Projekte sind zwischen beiden
Wegen austauschbar.

**Einschränkung:** Festigkeitsrechnungen (CalculiX) brauchen weiterhin WSL2.

## Tipps

* **Ordner ohne Leerzeichen:** OpenFOAM verarbeitet keine Leerzeichen in
  Pfaden. `C:\Users\Max Mustermann\…` funktioniert deshalb nicht,
  `C:\CFD\Projekte` schon.
* **Schneller rechnen:** Projekte im Linux-Dateisystem anlegen. Im
  Speichern-Dialog in der Adresszeile `\\wsl.localhost\Ubuntu-24.04\home\<Name>`
  eingeben. Unter `C:\` funktioniert es auch, ist bei großen Netzen aber
  deutlich langsamer.
* **Mehr Arbeitsspeicher:** WSL2 nutzt standardmäßig die Hälfte des RAM. Für
  große Netze in `C:\Users\<Name>\.wslconfig` eintragen:

      [wsl2]
      memory=40GB

  und in der PowerShell `wsl --shutdown` ausführen.
* **3D-Ansicht bleibt leer:** Extras → Einstellungen → 3D-Ansicht: „Bild“.

## Aktualisieren

Bei der Setup-Installation: siehe oben. Bei der ZIP-Variante holt
**`CFD_Studio_aktualisieren.bat`** im Programmordner neue Versionen
(Doppelklick), oder im Programm *Hilfe → Nach Updates suchen …*. Einmalig vorher **Git for Windows** von git-scm.com
installieren (alle Voreinstellungen übernehmen).

Projekte liegen getrennt vom Programm in `C:\Users\<Name>\CFD_Studio_Projekte`
und bleiben beim Aktualisieren unverändert. Änderungen an Programmdateien
werden dabei überschrieben.

## Hinweise zu Windows 10

* `wsl --install -d Ubuntu-24.04` meldet „Ungültiger Verteilungsname“, wenn
  das eingebaute WSL veraltet ist. Dann `wsl --install -d Ubuntu --web-download`
  verwenden. CFD Studio findet die Distribution „Ubuntu“ selbst.
* Fehler `HCS_E_HYPERV_NOT_INSTALLED`: Virtualisierung im BIOS einschalten
  (AMD: „SVM Mode“, bei Gigabyte unter Tweaker → Advanced CPU Settings;
  Intel: „VT-x“ / „Intel Virtualization Technology“).
* Ubuntu 26.04: openfoam.com bietet Pakete an (getestet: v2506).
* Für Wärmetauscher aus Baugruppen installiert das Aktualisieren-Skript zusätzlich
  `cadquery-ocp` (OpenCASCADE, ca. 70 MB) für die schnelle Triangulierung.
