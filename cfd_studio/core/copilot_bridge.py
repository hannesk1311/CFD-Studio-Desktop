"""Textbrücke zu Chat-Assistenten ohne Dateizugriff (z. B. Microsoft Copilot im Browser).

Ablauf: CFD Studio liest die STEP-Datei und erzeugt mit :func:`describe` eine kurze Textbeschreibung der
Baugruppe samt Antwortformat. Der Nutzer kopiert sie in den Chat, nennt dort die Betriebsdaten und kopiert die
Antwort zurück. :func:`apply_reply` zieht das JSON aus der Antwort, prüft es mit denselben Regeln wie das
Kommando ``setup`` und übernimmt es. Die Geometrie bleibt auf dem Rechner; der Chat sieht nur die Beschreibung.
"""
from __future__ import annotations

import json
import re

from cfd_studio.solver.cht_case import (FLOW_KINDS, OPENING_KINDS, RADIATION_MODELS, SOLID_MATERIALS,
                                        TURBULENCE_MODELS, ChtSetup, material_label)

FUEL_NAMES = ("natural_gas", "propane", "heating_oil", "diesel", "petrol", "wood", "pellets")
#: Richtgröße: Chat-Eingaben bis etwa dieser Länge nehmen die gängigen Copilot-Chats an
DEFAULT_MAX_CHARS = 14000


class BridgeError(ValueError):
    """Antwort nicht verwertbar; die Meldung sagt dem Nutzer, was er im Chat korrigieren lassen soll."""


# ------------------------------------------------------------------ Beschreibung

def _mm(v: float) -> str:
    return f"{v * 1000:.0f}"


def _body_lines(geo, detail: int) -> list[str]:
    """Bauteilzeilen. detail 2: je Bauteil mit Maßen; 1: je Bauteil kurz; 0: gleichnamige Teile zusammengefasst."""
    lines: list[str] = []
    if detail >= 1:
        for b in geo.bodies:
            if detail >= 2:
                size = " × ".join(_mm(b.bounds[i + 3] - b.bounds[i]) for i in range(3))
                lines.append(f"{b.key} | {b.name[:40]} | {size} mm | {b.volume * 1e6:.1f} cm³")
            else:
                lines.append(f"{b.key} | {b.name[:40]} | {b.volume * 1e6:.1f} cm³")
        return lines
    groups: dict[str, list] = {}
    for b in geo.bodies:
        groups.setdefault(b.name, []).append(b)
    for name, bs in groups.items():
        keys = bs[0].key if len(bs) == 1 else f"{bs[0].key} … {bs[-1].key} ({len(bs)} Stück)"
        lines.append(f"{keys} | {name[:40]} | je {sum(b.volume for b in bs) / len(bs) * 1e6:.1f} cm³")
    return lines


def _current_setup(p, geo) -> list[str]:
    if not p.setup:
        return ["(noch kein Setup)"]
    s = ChtSetup.from_dict(p.setup)
    half = p.symmetry != "none"
    out = []
    for f in s.fluids:
        unit = "kg/h" if f.flow_kind == "mass_flow" else "l/min"
        val = f.flow_value * (3600 if f.flow_kind == "mass_flow" else 60000) * (2 if half else 1)
        out.append(f"{f.key} „{f.name}“ ({'Gas' if f.kind == 'gas' else 'Flüssigkeit'}): Eintritt {f.inlet}, Austritt "
                   f"{f.outlet}, {val:.4g} {unit} (ganzes Gerät), {f.t_inlet:g} °C, {f.p_outlet / 1e5:.3f} bar"
                   + (f", Brennstoff {f.fuel}, λ {f.air_ratio}" if f.fuel else ""))
        if f.openings is not None:       # eigene Randbedingungen je Öffnung (halbes Modell: Ströme je Hälfte)
            out.append("  Randbedingungen: " + "; ".join(
                f"{o.name}: {OPENING_KINDS.get(o.kind, o.kind)} {o.value:.6g}"
                + (f" ({'Einlass' if o.direction == 'in' else 'Auslass'})" if o.kind in FLOW_KINDS or o.kind == "fan"
                   else "") + f", {o.temperature:g} °C" for o in f.openings))
    for so in s.solids:
        out.append(f"Festkörper „{so.name}“ = {material_label(so.material)}: {', '.join(so.bodies)}")
    covered = {k for so in s.solids for k in so.bodies}
    free = sorted((b.key for b in geo.bodies if b.point and b.key not in covered),
                  key=lambda k: int(re.sub(r"\D", "", k) or 0))
    if free:
        out.append(f"Noch ohne Werkstoff ({len(free)}): {', '.join(free)}")
    out.append(f"Netz: Grundzelle {s.cell_size * 1000:.1f} mm, Löser {s.solver}, {s.iterations} Iterationen")
    return out


FORMAT_TEXT = """\
ANTWORTFORMAT (genau einen JSON-Block, englische Feldnamen genau so schreiben; Text darum ist erlaubt):
```json
{"solids": [
   {"name": "fest_alu", "material": "aluminium", "bodies": ["body1", "body2"]},
   {"name": "fest_stahl", "material": "steel", "bodies": ["body3"]}],
 "fluid_aenderung": {
   "fluid1": {"name": "abgas", "kind": "gas", "inlet": "DECKEL_A", "outlet": "DECKEL_B",
              "kg_h_gesamt": 100, "t_inlet": 300, "p_bar": 1.013, "fuel": "natural_gas", "air_ratio": 1.0},
   "fluid2": {"name": "wasser", "kind": "liquid", "inlet": "DECKEL_C", "outlet": "DECKEL_D",
              "l_min_gesamt": 20, "t_inlet": 60, "p_bar": 3.0}},
 "zelle_mm": 4}
```
Regeln:
- Jedes Bauteil (bodyN) steht in genau einem Festkörper. Teile ohne Zahl in der Liste nicht erfinden.
- inlet/outlet nur aus den Öffnungen des jeweiligen Strömungsraums (Liste oben), Schreibweise exakt.
- kg_h_gesamt bzw. l_min_gesamt gelten fürs ganze Gerät. kind ist "gas" oder "liquid". p_bar ist der Druck am Austritt.
- t_inlet in °C. Nichts ändern, was nicht verlangt ist; nicht genannte Felder weglassen.
"""


def describe(p, geo, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """Beschreibung der zerlegten Baugruppe als Text fürs Chat-Fenster (Kurzfassung der Geometrie, Öffnungen,
    Setup, erlaubte Werte, Antwortformat). Wird zu lang, verdichtet sich die Bauteilliste stufenweise."""
    xs = [b.bounds for b in geo.bodies]
    lo = [min(b[i] for b in xs) for i in range(3)]
    hi = [max(b[i + 3] for b in xs) for i in range(3)]
    sym = {"none": "keine (ganzes Modell)"}.get(p.symmetry, f"Halbmodell {p.symmetry}")
    fluid_lines = []
    for f in geo.fluids:
        ops = "; ".join(f"{o.name} (Ø {o.diameter * 1000:.0f} mm, Mitte x {_mm(o.centroid[0])} y {_mm(o.centroid[1])} "
                        f"z {_mm(o.centroid[2])} mm)" for o in f.openings)
        fluid_lines.append(f"{f.key}: Volumen {f.volume * 1e6:.0f} cm³ | Öffnungen: {ops or 'KEINE'}")
    head = [
        "AUFGABE: Ich richte mit dem Programm CFD Studio eine Wärmeübertrager-Simulation (Strömung + Wärmeübertragung "
        "zwischen Fluiden und Bauteilen) ein. Das Programm hat die CAD-Datei gelesen; unten steht, was darin ist. "
        "Hilf mir, die Bauteile Werkstoffen zuzuordnen und die Medien (Eintritt, Austritt, Durchfluss, Temperatur, "
        "Druck) festzulegen. Frage mich nach allem, was du aus der Beschreibung nicht ableiten kannst "
        "(Betriebsdaten, Gegen-/Gleichstrom, Medien), statt zu raten. Wenn alles klar ist, antworte mit dem "
        "Antwortformat am Ende.",
        "",
        f"GERÄT: {_mm(hi[0] - lo[0])} × {_mm(hi[1] - lo[1])} × {_mm(hi[2] - lo[2])} mm, {len(geo.bodies)} Bauteile, "
        f"Symmetrie: {sym}",
        "",
        "STRÖMUNGSRÄUME (vom Programm erkannte Hohlräume):", *("  " + x for x in fluid_lines),
        "",
        "AKTUELLES SETUP:", *("  " + x for x in _current_setup(p, geo)),
        "",
        "ERLAUBTE WERTE:",
        "  material: " + ", ".join(SOLID_MATERIALS) + "  (" + "; ".join(
            f"{k} = {v[0]}" for k, v in SOLID_MATERIALS.items() if not k.startswith("gasket")) + ")",
        "  fuel (nur Gas, für Taupunkt): " + ", ".join(FUEL_NAMES) + "; air_ratio = Luftzahl λ",
        "  optional: turbulence_model (" + ", ".join(TURBULENCE_MODELS) + "), radiation ("
        + ", ".join(RADIATION_MODELS) + ")",
        "",
    ]
    tail = ["", FORMAT_TEXT]
    for detail in (2, 1, 0):
        body = ["BAUTEILE (Schlüssel | Name | Maße x·y·z | Volumen):", *("  " + x for x in _body_lines(geo, detail))]
        text = "\n".join(head + body + tail)
        if len(text) <= max_chars:
            return text
    return text + "\n(Hinweis: Beschreibung ist länger als empfohlen; falls der Chat sie ablehnt, gleichnamige Teile selbst " \
                  "zusammenfassen oder in zwei Nachrichten senden.)\n"


# ------------------------------------------------------------------ Antwort auswerten

_QUOTES = str.maketrans({"“": '"', "”": '"', "„": '"', "‟": '"', "‘": "'", "’": "'",
                         " ": " "})


def _candidates(text: str) -> list[str]:
    """JSON-Kandidaten: Codeblöcke zuerst, dann ausgeglichene {…}-Abschnitte im Text."""
    out = [m.group(1) for m in re.finditer(r"```(?:json|JSON)?\s*\n(.*?)```", text, re.S)]
    depth, start = 0, None
    in_str = esc = False
    for i, ch in enumerate(text):
        if in_str:
            esc = (ch == "\\") and not esc
            if ch == '"' and not esc:
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                out.append(text[start: i + 1])
    return out


def _loads_tolerant(s: str):
    s = s.translate(_QUOTES).strip()
    s = re.sub(r'(?m)(?<=[\s,\]\}\{])//[^"\n]*$', "", s)       # Zeilenkommentare (auch hinter Werten)
    s = re.sub(r",(\s*[}\]])", r"\1", s)                   # überzählige Kommas
    return json.loads(s)


def extract_json(text: str) -> dict:
    """Setup-JSON aus der Chat-Antwort ziehen. Nimmt den ersten lesbaren JSON-Block, der ein Objekt ist."""
    errors = []
    for cand in _candidates(text.translate(_QUOTES)):
        try:
            obj = _loads_tolerant(cand)
        except json.JSONDecodeError as exc:
            errors.append(str(exc))
            continue
        if isinstance(obj, dict) and obj:
            return obj
    if errors:
        raise BridgeError("Die Antwort enthält JSON, das sich nicht lesen lässt (" + errors[0] + "). Bitte den Chat "
                          "bitten: „Gib das JSON noch einmal vollständig und gültig in einem Codeblock aus.“")
    raise BridgeError("In der Antwort steht kein JSON-Block. Bitte den Chat bitten, im Antwortformat zu antworten "
                      "(ein ```json-Block).")


def apply_reply(p, geo, text: str) -> dict:
    """Chat-Antwort übernehmen. Gibt das angewendete Setup-JSON zurück; wirft :class:`BridgeError` mit einer
    Meldung, die der Nutzer an den Chat zurückgeben kann (Projekt bleibt dann unverändert)."""
    from cfd_studio.core.sim_cli import SetupRejected, apply_setup

    ch = extract_json(text)
    try:
        apply_setup(p, geo, ch)
    except SetupRejected as exc:
        raise BridgeError("Nicht übernommen:\n  " + str(exc) + "\nBitte diese Meldung in den Chat kopieren und "
                          "das JSON korrigieren lassen.") from exc
    except SystemExit as exc:                                  # Format-/Schlüsselfehler aus check_setup_change
        raise BridgeError(str(exc.code) + "\nBitte diese Meldung in den Chat kopieren und das JSON korrigieren "
                          "lassen.") from exc
    return ch
