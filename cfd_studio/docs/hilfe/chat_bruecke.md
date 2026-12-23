# Chat-Brücke (Copilot ohne Dateizugriff)

**Wozu:** Ein Chat wie Microsoft Copilot im Browser kann keine STEP-Dateien lesen. CFD Studio liest die
Datei selbst und gibt dem Chat nur eine kurze Textbeschreibung. Der Chat schlägt damit Werkstoffe und
Betriebsdaten vor, du kopierst die Antwort zurück ins Programm.

**Menü:** Extras → *Chat-Brücke (Copilot ohne Dateizugriff) …* – nur mit zerlegter Baugruppe.

## Ablauf

1. **Beschreibung kopieren.** Der Dialog zeigt den Text (Bauteile, Strömungsräume mit Öffnungen, aktuelles
   Setup, erlaubte Werte, Antwortformat). *In die Zwischenablage kopieren* und in den Chat einfügen.
2. **Im Chat antworten.** Nenne die Betriebsdaten (Medien, Durchfluss, Temperaturen, Druck, Gegen- oder
   Gleichstrom). Der Chat soll am Ende einen JSON-Block im genannten Format liefern.
3. **Antwort einfügen.** Die ganze Chat-Antwort in das untere Feld kopieren (Text drumherum stört nicht) und
   *Prüfen und übernehmen* drücken. Das Programm prüft wie beim Kommando `setup`: Öffnungsnamen,
   Werkstoffe, doppelte Bauteile, unbekannte Felder.
4. **Fehler.** Wird etwas abgelehnt, bleibt das Projekt unverändert. Die rote Meldung nennt die Stelle –
   kopiere sie in den Chat und lass das JSON korrigieren.

## Auf der Kommandozeile

```
python -m cfd_studio.core.sim_cli beschreibung <Projektordner> [datei.txt]
python -m cfd_studio.core.sim_cli antwort <Projektordner> <antwort.txt>     # "-" = Standardeingabe
```

## Grenzen

- Der Chat sieht keine Geometrie, nur Namen, Maße, Volumen und Öffnungen. Zuordnungen nach Bauteilnamen sind
  Vorschläge – prüfe sie im Analysebaum.
- Die Beschreibung ist auf etwa 14 000 Zeichen begrenzt; bei sehr vielen Bauteilen fasst das Programm
  gleichnamige Teile zusammen. Lehnt der Chat den Text trotzdem ab, in zwei Nachrichten senden.
- Im Chat landen Bauteilnamen und Maße. Vertrauliche Modelle nur in einen Chat, den eure IT dafür freigegeben hat.
- Netz, Rechnung und Auswertung laufen weiter im Programm; der Chat ändert nur das Setup.
