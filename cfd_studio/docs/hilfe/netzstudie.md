# Netzstudie (F7)

**Wozu:** Nachweisen, dass das Ergebnis nicht mehr vom Netz abhängt. Das ist
der wichtigste Schritt für belastbare CFD-Ergebnisse.

## So geht's

1. **Berechnung → Netzstudie (3 Netze) …** (F7).
2. CFD Studio rechnet drei immer feinere Netze und vergleicht die
   Zielgrößen mit dem **GCI-Verfahren** (Grid Convergence Index).
3. Ergebnis im Lauf „Netzstudie“:
   - **netzunabhängig**: Der Unterschied liegt unter 5 %. Das feinste Netz
     reicht.
   - **netzabhängig**: Feiner vernetzen oder den extrapolierten Wert mit
     seiner Unsicherheit angeben.

## Tipps

- Dauert dreimal so lange wie eine Rechnung, gut für über Nacht.
- Für Baugruppen siehe [Netzstudie bei Baugruppen](netzstudie_baugruppe.md).
