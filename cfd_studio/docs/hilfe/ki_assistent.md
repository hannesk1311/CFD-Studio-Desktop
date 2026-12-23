# KI-Assistent: Simulation im Chat

**Wozu:** Der Assistent führt im Chat durch die ganze Simulation. Er zerlegt die
STEP-Baugruppe, schlägt Werkstoffe und Randbedingungen vor, vernetzt, rechnet und
liest die Ergebnisse vor, auf Wunsch auch die Festigkeit (FEM). Er ruft dazu dieselben
Programmteile auf wie die Oberfläche.

## Einrichten (einmalig)

1. Ein Sprachmodell bereitstellen. In der Firma vorher mit der IT klären, was erlaubt ist.
   - **Ollama** (lokal, nichts verlässt den PC): installieren, dann z. B.
     `ollama pull qwen3:8b` (8 GB Grafikspeicher) oder `ollama pull gpt-oss:20b` (ab 16 GB).
   - **OpenAI-kompatibel**: Microsoft Foundry Local, LM Studio o. ä.
     Adresse z. B. `http://localhost:5273/v1`.
   - **Azure OpenAI**: Adresse `https://NAME.openai.azure.com/openai/v1`,
     Name der Bereitstellung als Modell, Schlüssel eintragen.
2. **Extras → KI-Assistent** (Strg+Umschalt+A) öffnet die Seitenleiste.
3. **Einstellungen …**: Art, Adresse und Modell eintragen.
4. **Verbindung testen**.
5. Modell auswählen: **Modelle laden** fragt beim Dienst ab, welche Modelle es gibt (Ollama: die
   installierten; Gemini, Groq, LM Studio …: die angebotenen). Oben in der Seitenleiste lässt sich
   das Modell jederzeit über die Auswahlliste wechseln, ↻ lädt die Liste neu.

## Benutzen

1. Im Hauptfenster die STEP-Baugruppe importieren oder ein Projekt öffnen (Deckel an allen
   Öffnungen). Der Assistent übernimmt sie automatisch; oben in der Seitenleiste steht, welche.
2. Betriebsdaten schreiben, z. B. „Abgas 10 kg/h mit 300 °C, Wasser 5 l/min mit 20 °C“.
3. Lange Schritte bestätigen: Zerlegen, Netz, Rechnung und Festigkeit starten erst
   nach **Ausführen**. **Ablehnen** führt nichts aus.
   **Netz, Rechnung und Festigkeit laufen in der Oberfläche selbst – genau wie mit dem Knopf**
   (Netz erzeugen F6, Berechnung starten F5, Festigkeit): mit Fortschrittsleiste und Restzeit,
   Protokoll und Ansicht der Ergebnisse. Der Assistent wartet, bis die Oberfläche fertig ist, und
   bekommt dann die Kennzahlen. „Abbrechen“ im Assistenten bricht diese Rechnung ab. Nur das
   Zerlegen und die Festigkeit mit Schweißnaht laufen als eigener Prozess.
4. Die Oberfläche lädt das Projekt des Assistenten nach jedem ändernden Schritt (Anlegen,
   Randbedingungen, Netz, Rechnung, Festigkeit) **automatisch neu**. Hat die Oberfläche
   ungespeicherte Änderungen, wird sie nicht überschrieben, und der Assistent ändert das
   Projekt erst, wenn dort gespeichert oder verworfen ist. **Projekt in Oberfläche öffnen**
   lädt es jederzeit von Hand.
5. **Darstellungen:** Der Assistent stellt die 3D-Ansicht selbst ein, z. B. „Zeig mir den Längsschnitt
   mit der Geschwindigkeit“, „Stromlinien nach Druck“, „Netz“ oder „Geometrie“. Mit „Zeig mir
   alle Darstellungen“ stellt er nacheinander Temperatur-, Geschwindigkeits- und Druckschnitt,
   Stromlinien, Festkörperoberflächen und Wandwärmestrom ein und hält jede als Bild für den
   Bericht fest (unter **Bilder für den Bericht …** ordnen oder löschen). Das geht erst nach einer Rechnung;
   Netz und Geometrie auch davor.
   Auch **Diagramme und Tabellen** unter der Grafik zeigt er: „Zeig den Temperaturverlauf“, „Sind die
   Zielgrößen stabil?“ (Zielgrößen, Konvergenz), „Wo ist es am heißesten?“ (Maximaltemperaturen),
   „alle Zahlen“ (Ergebnistabelle), „Vergleiche die Varianten“ (Vergleich aller Läufe). Diagramme hält er
   auf Wunsch als Berichtsbild fest. Ältere Läufe zeigt er mit Namen, z. B. „Zeig den Längsschnitt von
   run-20261123-224232“.
6. **Ergebnis zusammenfassen:** Nach jeder Rechnung und auf „Was ist herausgekommen?“ holt der Assistent
   eine **Kurzfassung**, die das Programm selbst ordnet. Darin stehen:
   - die Bewertung *belastbar*, *mit Vorbehalt* oder *nicht belastbar*;
   - die Kernaussage;
   - die Kennzahlen, beim Halbmodell schon fürs ganze Gerät umgerechnet;
   - eine Handrechnung ṁ·c_p·ΔT mit Bilanz „abgegeben = aufgenommen“;
   - die Prüfungen, nach Schwere sortiert;
   - die Änderung gegenüber dem vorigen Lauf;
   - einen Vorschlag für den nächsten Schritt.

   Der Assistent gibt die Kurzfassung immer gleich gegliedert wieder: Bewertung, Ergebnis, Wichtige
   Zahlen, Kontrolle, Hinweise, Vorschlag. Die Zahlen stammen aus dem Programm, nicht vom Sprachmodell.
   Für Detailfragen liest er die vollständige Ergebnistabelle.
7. **CAD-Daten und Bericht:** Der Assistent liest Maße, Volumen, Masse (mit Werkstoff), Wandstärke dünner
   Teile und Öffnungen der Baugruppe und kann Läufe vergleichen. „Erstelle einen ausführlichen Bericht“
   legt ein PDF im Projektordner ab: Eingaben, Ergebnisse, Hotspots, 3D-Bilder, Anhang A (Bauteile und
   Geometrie) und Anhang B mit der Bewertung des Assistenten. Anhang B ist Text des Sprachmodells und muss fachlich
   geprüft werden. Die Geometrie ändert der Assistent nicht; Vorschläge für das CAD setzt du selbst um.

Die Projekte des Assistenten liegen unter `CFD_Studio_Projekte/KI_Assistent` im
Benutzerordner. Solange die Oberfläche rechnet, startet der Assistent keinen langen
Schritt, und umgekehrt.

## Genauer machen und Beispiele sammeln

- **Temperatur** (Einstellungen): niedrig (Standard 0,2) heißt, das Modell hält sich genauer an
  Feldnamen und Beispiele. Bei Azure OpenAI gilt immer der Standard des Modells.
- **Denken (Ollama)**: Modelle wie Qwen3 oder gpt-oss überlegen sonst vor jeder Antwort und jedem
  Werkzeugaufruf, unsichtbar. Das kostet viel Zeit, weil der Assistent pro Nachricht oft mehrere Runden
  braucht. **Aus** (Standard) ist meist deutlich schneller. Schreibt das Modell Werkzeugaufrufe nur als Text
  (z. B. „teile() → Ergebnis: …“), statt sie auszuführen, **Niedrig** oder **An** wählen. Das passiert vor
  allem bei sehr kleinen Modellen. gpt-oss lässt sich nicht ganz abschalten, dort **Niedrig** wählen.
  Kennt ein Modell die Einstellung nicht, lässt der Assistent sie von selbst weg.
  Schnell umschalten geht oben in der Seitenleiste mit dem Haken **Denken**. Eingeschaltet gilt die Stufe
  aus den Einstellungen.
- **Antwort laufend anzeigen (Streaming)**: Der Text erscheint Wort für Wort, während das Modell schreibt.
  Das Modell wird dadurch nicht schneller, man sieht aber sofort, dass es arbeitet. **Abbrechen** beendet
  auch eine laufende Antwort; der bis dahin geschriebene Text bleibt stehen. Macht ein Dienst damit
  Probleme, den Haken in den Einstellungen herausnehmen.
- **Modell geladen halten (Ollama)**: So lange bleibt das Modell nach einer Frage im Grafikspeicher
  (Standard 30 Minuten). Ollama selbst entlädt nach 5 Minuten, dann dauert die nächste Frage länger.
  Wer den Grafikspeicher für anderes braucht, stellt 5 Minuten ein.
- **Als gutes Beispiel speichern**: Ist ein Gespräch gut gelaufen, mit dieser Schaltfläche sichern.
  Die Gespräche sammeln sich in `CFD_Studio_Projekte/KI_Assistent/Beispiele/gute_gespraeche.jsonl`
  (nur Chat und Programmausgaben, keine Geometrie; bleibt auf dem PC). Mit einigen hundert
  Beispielen lässt sich später ein eigenes Modell nachtrainieren.

## Grenzen

- Das Sprachmodell kann sich irren: Werte und Randbedingungen vor der Rechnung prüfen.
- Kleine Modelle (8B) brauchen oft mehrere Anläufe. Größere Modelle arbeiten zuverlässiger.
- Kein Normnachweis. Ergebnisse gelten wie die der Oberfläche.
- Ein eingetragener Schlüssel (Azure) steht unverschlüsselt in der Einstellungsdatei von
  CFD Studio im Benutzerordner. Nur auf dem eigenen Firmen-PC verwenden.

Siehe auch [KI-Hilfe](ki_hilfe.md).
