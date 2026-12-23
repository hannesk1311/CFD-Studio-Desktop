# Projektvorlagen

**Wozu:** Einstellungen nicht jedes Mal neu eingeben. Es gibt zwei Arten:

| Art | Enthält | Speichern mit |
|---|---|---|
| **Projektvorlage** | Allgemeine Einstellungen: Analysetyp, Fluide, Werkstoff, Außenwand, Startwerte, Netzstufe | **Projekt → Vorlage erstellen …** |
| **Vollständige Vorlage** | zusätzlich Durchsätze, Drücke, Zielgrößen und Referenzwerte | Rechtsklick auf **Geometrie** → **Als Vorlage speichern …** |

## Neues Projekt aus einer Vorlage

1. **Datei → Neu aus Vorlage …** oder auf der Startseite **Neu aus Vorlage**.
2. Name, Ordner und STEP-Modell wählen.
3. Vorlage anklicken: **Standard**, eine eigene oder die eingebaute
   **Abgas-Wärmetauscher**.

## Vollständige Vorlage

Sie enthält:

- Fluide (Stoff, Brennstoff, Luftzahl, Durchsatz, Temperaturen, Druck,
  Belag)
- Werkstoffe der Bauteile
- Netz- und Löser-Einstellungen
- Zielgrößen
- Referenzwerte

### Auf ein vorhandenes Projekt anwenden

1. Baugruppe importieren und zerlegen.
2. Rechtsklick auf **Geometrie** oder **Fluid-Teilgebiete** → **Vorlage
   anwenden …**.
3. Eine Vorlage wählen, z. B. die eingebaute **„Abgas-Wärmetauscher (Erdgas,
   Wasser)“**, und bestätigen.
4. Die Werte prüfen. Vor allem: Welcher Fluidraum ist Gas, welcher Wasser?
   Stimmen die Ein- und Auslässe?

### Speichern

1. Ein fertig eingestelltes Projekt öffnen.
2. Rechtsklick auf **Geometrie** → **Als Vorlage speichern …** und einen
   Namen eingeben.

## Wichtig: Halbmodell

In eigenen Vorlagen stehen Durchsätze für das **ganze Bauteil**. Beim
Anwenden auf ein Halbmodell halbiert CFD Studio sie automatisch. Die
eingebaute Vorlage enthält Beispielwerte für das gerechnete Modell und wird
nicht halbiert.

Die Werkstoffe werden über die Bauteilnamen zugeordnet. Der letzte
Festkörperbereich nimmt alle übrigen Teile.
