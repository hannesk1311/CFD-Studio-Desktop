# Innenlüfter

**Wozu:** Ein Lüfter oder eine Pumpe **im** Strömungsraum: eine Scheibe quer
zur Achse, die den Druck nach einer Kennlinie erhöht. Lüfter an einer
Öffnung stehen unter [Randbedingungen an Öffnungen](oeffnungen.md).

## So geht's

1. **Einfügen → Bauteile und Medien → Innenlüfter**.
2. **Auswahl**: der Fluidteilraum.
3. **Lage**: Achse X, Y oder Z, **Position** auf dieser Achse in **m**
   (Koordinaten der Baugruppe) und **Förderrichtung** +1 (in Achsrichtung)
   oder −1.
4. **Lüfterkennlinie**: je Zeile Volumenstrom in **m³/h** und
   Druckerhöhung in **Pa**, Volumenstrom steigend. Die Vorlagen sind keine
   Herstellerdaten.
5. **Querschnitt** (bei Bedarf): Dicke der Scheibe und Begrenzung quer zur
   Achse. Ohne Begrenzung wirkt der Lüfter auf den ganzen Querschnitt des
   Fluids an dieser Stelle.

## Tipps

- Innenlüfter rechnet nur der Löser **OpenFOAM** (Rechensteuerung).
- Beim Halbmodell den Volumenstrom der Kennlinie halbieren.
- Findet das Netz an der Position keine Zellen, bricht die Rechnung mit
  einem Hinweis ab: Position und Querschnitt prüfen.

**Weiter:** [Festkörper](festkoerper.md)
