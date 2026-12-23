# Systemprüfung

**Wozu:** Prüfen, ob alles zum Rechnen da ist: WSL2, Ubuntu, OpenFOAM,
Python-Pakete und Arbeitsspeicher.

## So geht's

1. **Extras → Systemprüfung …**
2. Alle Zeilen sollten **grün** sein. Fehlt etwas, steht in der Spalte
   **Behebung** der Befehl. Ein Doppelklick kopiert ihn.

## Häufige Punkte

- **OpenFOAM fehlt**: im Ubuntu-Fenster das Installationsskript ausführen,
  siehe [Installation](../installation_windows.md).
- **Wenig WSL-Speicher**: In `C:\Users\<Name>\.wslconfig` `[wsl2]` und
  `memory=24GB` eintragen (etwa 75 % des RAM), dann in der PowerShell
  `wsl --shutdown`.
