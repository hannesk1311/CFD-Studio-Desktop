# Beispielprojekte

**Wozu:** Das Programm kennenlernen, ohne eigene Geometrie.

## So geht's

1. **Hilfe → Beispielprojekt öffnen (90°-Rohrbogen)**: eine Wasserströmung
   durch einen Rohrbogen. Danach **Netz erzeugen** (F6) und **Berechnung
   starten** (F5). Das Ergebnis steht nach wenigen Minuten bereit.
2. **Hilfe → Beispiel Wärmetauscher öffnen (Rohrbündel)**: ein
   Rohrbündel-Wärmeübertrager mit 19 Stahlrohren und sechs Umlenkblechen
   (Halbmodell). In den Rohren strömt Abgas mit 300 °C, im Mantel im
   Gegenstrom Wasser mit 60 °C.
   - Netz und Ergebnis sind schon dabei. Das Auspacken dauert einen Moment,
     dann lassen sich Schnitte, Stromlinien und Kennwerte sofort ansehen.
   - Ergebnis: Das Abgas kühlt auf 155 °C ab, das Wasser erwärmt sich auf
     67 °C, übertragen werden rund 6 kW (ganzer Wärmeübertrager). Die
     Energiebilanz schließt auf 1 %.
   - Die Druckverluste pendeln leicht (Abgas ±1 %, Wasser ±2 %), weil die
     Strömung hinter den Einläufen und Umlenkblechen nie ganz zur Ruhe
     kommt. Ihre Grenzen sind deshalb auf 3 % und 5 % gesetzt, die des
     Wärmestroms auf 2 %.
   - Wer etwas ändert, erzeugt das Netz bei Bedarf neu und startet die
     Berechnung selbst. Das dauert bei rund 1,4 Mio. Zellen etwa eine
     Stunde (6 Kerne).

## Tipps

- An den Beispielen lässt sich alles gefahrlos ausprobieren: Netz feiner
  machen, Darstellungen einfügen, einen Bericht erzeugen.
- Die Beispiele liegen im Ordner `CFD_Studio_Projekte`.
