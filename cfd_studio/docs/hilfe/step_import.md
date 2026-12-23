# STEP importieren (Geometrie)

**Wozu:** Die Geometrie aus dem CAD laden. Gerechnet wird der Raum, den das
Fluid ausfüllt.

## So geht's

1. Im Analysebaum **Geometrie** wählen und **STEP-Datei importieren …**
   drücken (oder **Datei → STEP importieren …**).
2. Die Datei wählen. CFD Studio erkennt selbst, was sie enthält:
   - **Fluidvolumen** (am besten): der Innenraum als eigener Körper.
   - **Rohrbauteil mit offenen Enden**: Das Programm bietet an, das
     Fluidvolumen selbst zu erzeugen.
   - **Baugruppe mit Deckeln** (Wärmetauscher): Es stellt automatisch auf
     „Fluide und Festkörper“ um, siehe [Baugruppe](baugruppe_import.md).
   - **Mehrere Körper ohne Deckel**: Es fragt nach. *Baugruppe* oder *Ein
     Körper* (alles vereinigen, nur Strömung).
3. Die Geometrie erscheint in der 3D-Ansicht. Größe und Volumen stehen im
   Protokoll.

## Tipps

- Einheiten (mm, m) liest CFD Studio aus der STEP-Datei.
- Kleine Teile, die für die Strömung unwichtig sind (Schrauben, Fasen),
  im CAD weglassen. Sie kosten viele Zellen.

**Weiter:** [Flächen zuordnen](flaechen.md)
