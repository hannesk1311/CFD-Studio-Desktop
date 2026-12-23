# Festkörper, Werkstoffe und Kontakte

**Wozu:** Jedem Bauteil einen Werkstoff geben und festlegen, wie gut die
Bauteile untereinander Wärme leiten.

## So geht's

1. Im Analysebaum **Festkörpermaterialien** wählen.
2. **Werkstofftabelle**: je Bauteil Aluminium, Stahl, Edelstahl, Kupfer …
   oder **„nicht rechnen“**. Ein Klick auf eine Zeile markiert das Bauteil in
   3D.
   - **Wärmequelle** (W): Leistung eines Bauteils, z. B. Heizpatrone,
     beim Halbmodell die Hälfte
   - **Belag R_f**: Belag nur auf diesem Bauteil, z. B. Ruß auf den Rippen
3. **Kontakte** (Tabelle darunter): alle sich berührenden Bauteilpaare.
   Ohne Angabe sind sie ideal verbunden, z. B. geschweißt. Für andere
   Verbindungen:

   | Verbindung | Widerstand |
   |---|---|
   | Wärmeleitpaste | 5·10⁻⁵ m²K/W |
   | Metall/Metall verschraubt | 5·10⁻⁴ m²K/W |
   | Metall/Dichtung verpresst | 10⁻³ m²K/W |
   | Luftspalt ca. 0,1 mm | 3·10⁻³ m²K/W |
   | thermisch getrennt | – |

## Feste Temperatur eines Bauteils

**Einfügen → Bauteile und Medien → Feste Temperatur**: Bauteil wählen und
Temperatur eingeben. Das ganze Bauteil hält diese Temperatur (z. B. Heizkörper
mit geregelter Temperatur). Es bildet einen eigenen Bereich, die nächste
Rechnung vernetzt deshalb neu. Eine Wärmequelle am selben Bauteil wirkt dann
nicht. Nur mit dem Löser **OpenFOAM**.

## Tipps

- Bauteile mit gleichem Werkstoff bilden einen Bereich. Ihre
  Berührflächen werden vor dem Vernetzen entfernt, die Teile sind also
  verbunden.
- Ein Kontaktwiderstand macht aus den Bauteilen eigene Bereiche. Die
  nächste Rechnung vernetzt deshalb neu.
