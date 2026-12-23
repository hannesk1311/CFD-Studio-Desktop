# Rechensteuerung (Strömung eines Fluids)

**Wozu:** Einstellungen, wie lange und auf wie vielen Kernen gerechnet wird.

## So geht's

1. Im Analysebaum **Rechensteuerung** wählen.
2. **Prozessorkerne**: so viele, wie der PC hat, minus einen für die
   Bedienung.
3. **Iterationen**: die Obergrenze. Die Rechnung endet früher, wenn sich der
   Druckverlust nicht mehr ändert (Konvergenz).

## Tipps

- „Iterationsgrenze erreicht“ heißt nicht falsch, aber noch nicht fertig.
  Den Verlauf im Rechenmonitor, Reiter *Residuen*, ansehen und gegebenenfalls mit mehr
  Iterationen neu rechnen.

**Siehe auch:** [Berechnungsoptionen](berechnungsoptionen.md) (Residuenziele, Speicherabstand),
[Berechnung](berechnung.md)
