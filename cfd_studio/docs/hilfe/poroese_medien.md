# Poröses Medium

**Wozu:** Lochbleche, Siebe, Filter oder Kat-Waben nicht fein vernetzen,
sondern als Zone mit Strömungswiderstand rechnen.

## So geht's

1. Unter **Geometrie** im Feld **Poröse Teile** den Namen (oder Namensteil)
   eintragen und die Geometrie neu prüfen. Diese Teile werden nicht als
   Festkörper vernetzt.
2. **Einfügen → Bauteile und Medien → Poröses Medium** (oder im Analysebaum
   rechts auf *Eingabedaten*).
3. **Auswahl**: das Bauteil.
4. **Widerstand → Vorgabe**:
   - **Öffnungsverhältnis**: offener Flächenanteil eines Lochblechs, ζ nach
     Idelchik
   - **Messkurve Δp(v)**: je Zeile Anströmgeschwindigkeit in **m/s** und
     Druckverlust in **Pa** über das ganze Bauteil
   - **Beiwerte d und f** (Darcy-Forchheimer):
     Δp/Länge = μ·d·v + ½·ρ·f·v². Sie gelten über die Dicke des Bauteils.
     Wird die Zone fürs Netz verbreitert, rechnet das Programm sie um; der
     Druckverlust bleibt gleich.
5. **Richtung**: isotrop oder nur X, Y oder Z (quer dazu tausendfacher
   Widerstand).

✓ übernimmt, ✗ stellt den Stand von vorher her. **Löschen** im Baum führt zum
Öffnungsverhältnis ohne Richtung zurück.

## Tipps

- Die Dicke wird in der gewählten Richtung gemessen, ohne Richtung in der
  dünnsten Ausdehnung des Hüllquaders.
- Die Zone ist der Hüllquader des Bauteils. Schräg liegende Teile werden
  deshalb zu groß erfasst.

**Weiter:** [Innenlüfter](innenluefter.md)
