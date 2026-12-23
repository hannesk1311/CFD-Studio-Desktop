# Typische Meldungen und Abhilfe

## Wo stehen die Meldungen?

Unten im Fenster liegt das Feld **Ausgabemeldungen** (mit dem Reiter **Protokoll** daneben). Es ist
zunächst klein: Reiterzeile plus eine Zeile. Im Reiter steht, wie viele Fehler und Warnungen anliegen.
Nach einem Netz oder einer Rechnung mit neuer Warnung oder neuem Fehler klappt das Feld von selbst
auf. Fehlende Eingaben (z. B. noch keine Geometrie) klappen es nicht auf. Von Hand geht es mit dem
Pfeil rechts oben im Feld oder mit einem Klick auf einen Reiter; Ansicht → Ausgabemeldungen blendet es
ganz aus.

Die Symbole in den Tabellen bedeuten: grüner Haken = bestanden, rotes Kreuz = nicht bestanden,
gelbes Dreieck = Hinweis.

| Meldung | Ursache | Abhilfe |
|---|---|---|
| **Rechnung divergiert** | grobes oder schlechtes Netz an engen Stellen, Druckvorgabe am Einlass | Netz verfeinern (Engstellen auflösen, lokales Netz), Volumenstrom statt Druck vorgeben. Baugruppen rechnen automatisch stabiler neu |
| **Iterationsgrenze erreicht** | noch nicht ganz konvergiert | Berechnung fortsetzen. Schwankt der Wert dauerhaft, den Mittelwert verwenden |
| **Energiebilanz über 2 %** | Strömung nicht konvergiert oder zu grobes Netz | mehr Iterationen, feineres Netz |
| **Insel im Netz** | dünne Wand im Netz weggefallen | feiner vernetzen. Ankopplung (Rechensteuerung) bleibt eingeschaltet |
| **Speicher reicht nicht** | zu viele Zellen | gröberes Netz, Halbmodell, WSL-Speicher anheben (siehe [Systemprüfung](systempruefung.md)) |
| **OpenFOAM nicht gefunden** | WSL oder OpenFOAM fehlt | [Systemprüfung](systempruefung.md) |
| **Leerzeichen im Pfad** | Projektordner mit Leerzeichen | Ordner wie `C:\CFD\Projekte` verwenden |
| **3D-Ansicht bleibt leer** | Grafiktreiber, Remote-Desktop | Einstellungen → 3D-Ansicht „Bild“ |
| **Dichte ändert sich um Faktor …** | stark abkühlendes Gas | „Druckverlust mit ρ(T)“ verwenden, verbindlich mit OpenFOAM |

## Fehler melden

Bitte mitschicken:

- ein Bild der Meldung
- den Text aus dem Reiter **Protokoll**
- den Namen des Laufs

Das Startmenü-Symbol **„CFD Studio (mit Meldungsfenster)“** zeigt
zusätzlich technische Fehlermeldungen.
