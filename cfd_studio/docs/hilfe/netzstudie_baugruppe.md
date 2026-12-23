# Netzstudie bei Baugruppen

**Wozu:** Prüfen, ob Wärmestrom, Temperaturen und Druckverluste vom Netz
unabhängig sind.

## So geht's

1. Rechtsklick auf **Netz** → **Netzstudie (3 Netze) …** (oder F7).
2. CFD Studio erzeugt drei Netze, je Richtung um den Faktor 1,3 feiner, und
   rechnet jedes. Die feineren starten aus dem Ergebnis des gröberen.
3. Reiter **Netzstudie**: Je Größe stehen die drei Werte, der
   extrapolierte Wert und die Unsicherheit.
   - **GCI unter 5 %**: netzunabhängig
   - **netzabhängig**: feineres Netz verwenden oder den extrapolierten Wert
     mit Unsicherheit angeben

## Tipps

- Die feinen Netze brauchen viel Speicher, etwa 1,5 GB je Million Zellen.
  Über Nacht und nur mit genug Arbeitsspeicher rechnen (ab 32 GB).
- Temperaturen werden als Erwärmung bzw. Abkühlung gegenüber dem Eintritt
  bewertet.
