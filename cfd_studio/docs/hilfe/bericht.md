# Bericht und Export

## Wo alles liegt

Berichte, Bilder und Animationen werden ohne Nachfrage im Projektordner
gespeichert und gleich geöffnet:

```
Projektordner/
  Berichte/             Bericht_<Projekt>_<Lauf>_<Datum>_<Uhrzeit>.pdf
  Bilder/<Lauf>/        <Titel>_<Datum>_<Uhrzeit>.png
  Animationen/<Lauf>/   Querschnitt_… .gif, Rundumsicht_… .mp4
```

Vorhandene Dateien werden nie überschrieben. Einen anderen Ort oder Word
wählst du mit **Datei → Bericht speichern unter …**.

## PDF-Bericht

1. Einen Lauf anzeigen.
2. **Datei → Bericht erstellen (PDF) …** (Strg+P).
3. Der Bericht enthält:
   - Eingaben, Netz und Ergebnisqualität
   - Ergebnistabelle und Referenzvergleich
   - deine [Ergebnisparameter](ergebnisparameter.md)
   - y⁺ und Netzbilder
   - Diagramme, gegebenenfalls die Netzstudie
   - eigene Bilder

## Eigene Bilder im Bericht

1. Die Darstellung einstellen, dann drehen und zoomen.
2. **„Für Bericht festhalten“** in der Symbolleiste der Grafik, mit Bildunterschrift.
3. **„Bilder für den Bericht …“**: Bilder ordnen, umbenennen oder löschen.

Die Bilder gehören zum Lauf (Ordner `berichtsbilder/`).

## Weitere Exporte

- **Tabelle exportieren (CSV)**: Ergebnistabelle für Excel
- Reiter *Flächen*, *Temperaturverlauf*, *Zielgrößen*, *Parameterstudie*:
  jeweils CSV
- **Übergabe für FEM** (Reiter Maximaltemperaturen): Punktwolke (CSV) und VTU
  je Festkörper plus `uebergabe.json` mit Bauteilen, Werkstoffen und der
  Qualität der Rechnung für Wärmespannungen. Nicht belastbare Läufe
  (divergiert) werden nicht übergeben, schwache (nicht konvergiert,
  Energiebilanz) mit Hinweis
- **Animation** als GIF oder MP4, siehe
  [Darstellungen](darstellung_baugruppe.md)

## Berichtsvorlage und Word

**Datei → Berichtsvorlage (Logo, Kapitel) …** legt Firmenname, Logo,
Titel, Bearbeiter, Vertraulichkeitsvermerk, Fußzeile, Überschriftenfarbe und
die Kapitel fest. Nicht gewählte Kapitel fehlen im Bericht, die übrigen
werden neu nummeriert. Die Vorlage gilt für alle Berichte auf diesem Rechner.

Unter **Bericht speichern unter …** kann statt PDF auch **Word (.docx)**
gewählt werden. Der
Word-Bericht hat denselben Aufbau, die Tabellen sind aber vereinfacht.
