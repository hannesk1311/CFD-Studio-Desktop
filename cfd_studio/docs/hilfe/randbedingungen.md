# Randbedingungen

**Wozu:** Welches Fluid strömt wie viel und wie warm? Dazu kommen die
Bedingungen an den Wänden.

## So geht's

1. Im Analysebaum **Randbedingungen** wählen.
2. **Fluid / Stoff**: Wasser, Luft oder ein Stoff aus der
   [Datenbank](datenbank.md). Mit **Temperatur** und **Druck** werden die
   Stoffwerte (Dichte ρ, Viskosität μ) bestimmt. Sie stehen zur Kontrolle
   darunter.
3. **Einlass → Einlassvorgabe**: mittlere Geschwindigkeit, Volumenstrom
   (gesamt), Massenstrom (gesamt) oder Totaldruck über Auslass.
   **Turbulenzgrad** ohne besonderen Grund auf dem Vorschlag lassen.
4. **Wand**: **Wandrauheit k_s**, z. B. 0,0015 mm für gezogenes Rohr oder
   0,05 mm für Stahlrohr.
5. **Strömungsmodell**: CFD Studio wählt laminar oder turbulent (k-ω-SST)
   nach der Reynolds-Zahl. Die Begründung steht als blaue Meldung darunter.
6. Optional **Wärmeübertragung berechnen (Temperaturfeld)**: Die Wand hat
   dann eine feste Temperatur, eine Wärmestromdichte oder einen
   Wärmedurchgang nach außen. Mehr dazu im Leitfaden
   [Wärmeübertragung](../anleitung_waermeuebertragung.md).

## Tipps

- **Rot** markierte Meldungen verhindern den Start, z. B. Wasser über
  100 °C bei 1 bar. Gelbe sind Warnungen.
- Für Druckverluste den **Volumenstrom** vorgeben, nicht den Druck. Das
  rechnet stabiler.
