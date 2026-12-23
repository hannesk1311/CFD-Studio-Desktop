# Leitfaden: saubere CFD-Ergebnisse

Eine CFD-Rechnung liefert immer Zahlen. Ob sie stimmen, zeigen erst die
folgenden Prüfungen. Sie sind nach dem Ablauf einer Rechnung geordnet. Zu
jedem Punkt steht, wo CFD Studio dabei hilft.

Kurz gesagt: **Konvergenz, Energiebilanz, Netzunabhängigkeit und y⁺
prüfen**, dann die Ergebnisse mit einer Handrechnung oder einer Messung
vergleichen.

## 1 Geometrie

- [ ] Gleiche Bauart wie ein früheres Projekt? **Vorlage anwenden**
  (Rechtsklick auf *Geometrie*) spart das Eingeben und vermeidet Fehler,
  z. B. den nicht halbierten Durchsatz beim Halbmodell.
- [ ] An jeder Öffnung sitzt ein **Deckel** (Bauteilname „Deckel…“ oder z. B.
  „Abgaseintritt“). Ohne Deckel ist der Strömungsraum nicht geschlossen.
- [ ] Nach dem Zerlegen die **Bereiche prüfen**: Sind alle Fluidräume
  erkannt? Hat jeder Fluidraum zwei Öffnungen? Sind die richtigen Teile
  Festkörper?
- [ ] **Halbmodell** nur bei echter Symmetrie, also gleicher Geometrie,
  gleicher Anströmung und ohne Schwerkraft quer zur Ebene. Volumen- und
  Massenströme gelten dann für die Hälfte.
- [ ] **Kleine Teile** (Schrauben, Sicherungsringe) weglassen, wenn sie für
  Strömung und Wärme unwichtig sind. Sie kosten viele Zellen.
- [ ] Lochbleche als **poröses Teil** rechnen, statt jedes Loch zu vernetzen.

## 2 Netz

- [ ] In jedem **Spalt mindestens 3 Zellen**, besser 5. Die Zellgröße an den
  Flächen ist Grundzelle / 2^Verfeinerung.
- [ ] **Netzqualität prüfen** (Seite Netz): Nichtorthogonalität möglichst
  unter 65°, Schiefe unter 4. Die Tabelle bewertet beides.
- [ ] **Netz anzeigen** (Längs- und Querschnitt): Sind dünne Wände und
  Rippen aufgelöst? Gibt es Löcher in Bauteilen?
- [ ] **Grenzschichtzellen** (z. B. 3) für einen genauen Wärmeübergang. Ob
  sie reichen, zeigt y⁺ (Abschnitt 5).
- [ ] **Speicher:** CFD Studio schätzt vor dem Vernetzen den
  Speicherbedarf, grob 1,5 GB je Million Zellen. Unter Windows sieht WSL2
  standardmäßig nur die Hälfte des Arbeitsspeichers. In
  `%UserProfile%\.wslconfig` lässt sich das mit `memory=24GB` anheben.

## 3 Randbedingungen und Physik

- [ ] Massen- oder Volumenstrom **für das Halbmodell** halbiert?
- [ ] Stoff richtig gewählt? Beim Abgas Brennstoff und Luftzahl angeben,
  das bestimmt Taupunkt und c_p.
- [ ] **Außenwände:** adiabat nur, wenn sie gedämmt sind, sonst eine
  Wand-Randbedingung (Konvektion und Strahlung an die Umgebung).
- [ ] **Kontakte** zwischen verschraubten oder gedichteten Teilen eintragen.
- [ ] **Löser:**
  - Der CFD-Studio-Löser ist schnell und für Wärmeströme und Temperaturen
    gut geeignet.
  - Kühlt ein Gas stark ab (Dichte ändert sich um mehr als den Faktor
    1,25), gilt für den Druckverlust die Zeile **„Druckverlust mit
    ρ(T)“**. Sie ist mit dem Temperaturfeld korrigiert. Verbindlich ist nur der OpenFOAM-Löser.
- [ ] Bei Kondensation (Wand unter dem Taupunkt) **Kondensation rechnen**
  einschalten, sonst fehlt die Kondensationswärme.

## 4 Konvergenz

- [ ] **Zielgrößen** (Druckverlust, Geschwindigkeit, Temperaturen) haben
  sich eingependelt. Die Ergebnistabelle zeigt oben unter
  **„Ergebnisqualität“**, ob alle Strömungen konvergiert sind.
- [ ] „Iterationsgrenze erreicht“ heißt: mit **„Berechnung fortsetzen“**
  weiterrechnen. Bleibt eine Schwankung (z. B. ±4 % durch
  Wirbel), ist die Strömung instationär. Dann den **Mittelwert** im
  Reiter „Zielgrößen“ verwenden und die Schwankung als Unsicherheit
  angeben.
- [ ] **Energiebilanz** unter 2 % (Ergebnisqualität). Darüber: feineres
  Netz oder mehr Iterationen.

## 5 Wandauflösung (y⁺)

- [ ] Reiter **„Wand y⁺“**:
  - y⁺ unter 5: Grenzschicht aufgelöst (am besten).
  - y⁺ 30 bis 300: Wandfunktion, gut geeignet.
  - y⁺ 5 bis 30 ist der Übergangsbereich. Er ist zulässig, aber am
    ungenauesten. Abhilfe: Grenzschichtzellen.

## 6 Netzunabhängigkeit

- [ ] **Netzstudie (3 Netze)** (F7 oder Rechtsklick auf „Netz“). Die
  wichtigen Größen sollten **netzunabhängig** sein: GCI unter 5 %.
  Die feineren Netze starten aus dem gröberen (Startwerte übertragen),
  das spart Zeit.
- [ ] Ist eine Größe netzabhängig, das feinste Netz verwenden und den
  **extrapolierten Wert** mit seiner Unsicherheit angeben.

## 7 Plausibilität und Validierung

- [ ] **Handrechnung:** Wärmestrom = ṁ·c_p·ΔT auf beiden Seiten. Druckverlust
  grob nach Datenblatt bzw. VDI-Wärmeatlas.
- [ ] **Vergleich mit Messung** oder einer anderen Software.
- [ ] **Hotspots** (Maximaltemperaturen) gegen die zulässigen
  Werkstofftemperaturen prüfen. Bei Abweichungen zwischen den Lösern den
  ungünstigeren Wert ansetzen.

## 8 Dokumentation

- [ ] **Bericht** (PDF) erzeugen. Er enthält Eingaben, Ergebnisse,
  Ergebnisqualität, y⁺, Netzbild und gegebenenfalls die Netzstudie.
- [ ] Wichtige Ansichten mit **„Für Bericht festhalten“** hinzufügen.
