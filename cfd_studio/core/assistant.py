"""Eingebauter KI-Assistent: Sprachmodell (lokal mit Ollama, oder OpenAI-kompatibel bzw. Azure OpenAI) bedient
die Simulationsschritte von :mod:`cfd_studio.core.sim_cli` über Werkzeuge („tool calling“).

Ohne Qt, damit die Logik testbar bleibt; die Oberfläche (``ui/assistant_panel.py``) ruft
:meth:`Assistant.send` / :meth:`Assistant.resume` in einem eigenen Thread auf.

Ablauf einer Runde: Modell fragen → Werkzeugaufrufe ausführen → Ergebnis ans Modell → … bis das Modell nur
noch Text antwortet. Lange Schritte (neu, netz, rechnen, festigkeit) führt das Programm erst nach Bestätigung
durch den Nutzer aus – das erzwingt der Code, nicht das Modell.

Die Schritte laufen als eigener Prozess (``python -m cfd_studio.core.sim_cli``): Abbrechen ist möglich, und ein
Absturz im Rechenkern reißt die Oberfläche nicht mit.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from cfd_studio.core.assistant_prompt import SYSTEM_PROMPT

ROOT = Path(__file__).resolve().parents[2]          # Ordner, der das Paket cfd_studio enthält
LONG_TOOLS = {"neu", "netz", "rechnen", "festigkeit"}
SYMMETRIES = ("none", "x-", "x+", "y-", "y+", "z-", "z+")
TOOL_OUTPUT_CHARS = 6000          # so viel Werkzeugausgabe sieht das Modell (Rest nur in der Oberfläche)
HISTORY_CHARS = 40000             # ältere Werkzeugausgaben werden darüber hinaus gekürzt
MAX_ROUNDS = 12                   # Modellaufrufe je Nutzernachricht (Schutz vor Endlosschleifen)

KINDS = {"ollama": "Ollama (lokal)", "openai": "OpenAI-kompatibel (Foundry Local, LM Studio …)",
         "azure": "Azure OpenAI"}


# Schritte, die das Projekt ändern – danach zeigt die Oberfläche den neuen Stand
CHANGING_TOOLS = {"neu", "setup", "netz", "rechnen", "festigkeit"}
# Schritte, die die Oberfläche selbst ausführt – genau wie der Knopf (F6 Netz, F5 Rechnen, Festigkeit)
GUI_TOOLS = {"netz", "rechnen", "festigkeit", "darstellung", "bericht"}
# Darstellungen, die das Werkzeug „darstellung“ in der Oberfläche einstellt (Schlüssel = Wert für ``ansicht``)
VIEWS = ("laengsschnitt", "strombahnen", "festkoerper", "wandwaermestrom", "taupunkt", "yplus", "netz", "netzqualitaet",
         "geometrie", "alle", "temperaturverlauf", "zielgroessen", "konvergenz", "maximaltemperaturen",
         "ergebnistabelle", "flaechen", "vergleich")
VIEW_FIELDS = ("temperatur", "geschwindigkeit", "druck")


class AssistantError(RuntimeError):
    pass


class _Cancelled(AssistantError):
    """Nutzer hat während einer gestreamten Antwort abgebrochen."""


class ModelHttpError(AssistantError):
    """Der Dienst hat mit einem HTTP-Fehler geantwortet (Code und Text für gezielte Ausweichversuche)."""

    def __init__(self, message: str, code: int, detail: str):
        super().__init__(message)
        self.code, self.detail = code, detail


# Denken (Ollama „think“): Qwen3 u. a. schreiben sonst vor jedem Werkzeugaufruf lange, unsichtbare Überlegungen.
THINK_LEVELS = {"aus": False, "niedrig": "low", "mittel": "medium", "hoch": "high", "an": True,
                "standard": None}            # None = nichts senden, das Modell entscheidet
THINK_LABELS = {"aus": "Aus (schnell, empfohlen)", "niedrig": "Niedrig", "mittel": "Mittel", "hoch": "Hoch",
                "an": "An", "standard": "Standard des Modells"}
THINK_DEFAULT = "aus"
# „Modell geladen halten“ (Ollama „keep_alive“): ohne Angabe entlädt Ollama nach 5 min, dann dauert die nächste
# Frage zum Neuladen. Leer = Ollama-Standard; Zahl = Sekunden (negativ = bis Ollama beendet wird).
KEEP_ALIVE_CHOICES = {"5m": "5 Minuten (Ollama-Standard)", "30m": "30 Minuten", "2h": "2 Stunden",
                      "-1": "Bis Ollama beendet wird"}
KEEP_ALIVE_DEFAULT = "30m"
_DURATION = re.compile(r"(\d+(\.\d+)?(ns|us|µs|ms|s|m|h))+")


def think_value(level: str):
    """Einstellung -> Wert für Ollamas „think“ (False/True/"low"/…; None = weglassen). Unbekannt = Standard."""
    key = (level or "").strip().lower()
    return THINK_LEVELS[key if key in THINK_LEVELS else THINK_DEFAULT]


def keep_alive_value(text: str):
    """Einstellung -> Wert für Ollamas „keep_alive“: Dauer wie „30m“/„1h30m“, ganze Zahl = Sekunden,
    leer = weglassen (Ollama-Standard). Was Ollama nicht versteht, wird zum Standard (30 min)."""
    t = (text or "").strip()
    if not t:
        return None
    if re.fullmatch(r"-?\d+", t):
        return int(t)
    return t if _DURATION.fullmatch(t) else KEEP_ALIVE_DEFAULT


# ------------------------------------------------------------------ Einstellungen

@dataclass
class AiConfig:
    kind: str = "ollama"                       # ollama | openai | azure
    base_url: str = "http://localhost:11434"   # Ollama; OpenAI-kompatibel z. B. http://localhost:5273/v1
    model: str = "qwen3:8b"
    api_key: str = ""                          # nur für Azure / gesicherte Dienste
    num_ctx: int = 16384                       # Ollama: Kontextlänge (Standard von Ollama ist zu klein)
    api_version: str = ""                      # Azure (klassische Endpunkte): z. B. 2024-10-21
    temperature: float = 0.2                   # niedrig = hält sich genauer an Feldnamen; < 0 = Modellstandard
    timeout_s: float = 600.0
    think: str = THINK_DEFAULT                 # Ollama: aus | niedrig | mittel | hoch | an | standard
    keep_alive: str = KEEP_ALIVE_DEFAULT       # Ollama: wie lange das Modell nach einer Anfrage geladen bleibt
    stream: bool = True                        # Antwort Stück für Stück anzeigen (wenn ein Empfänger da ist)

    @classmethod
    def from_settings(cls, s) -> "AiConfig":
        return cls(kind=getattr(s, "ai_kind", "ollama") or "ollama",
                   base_url=getattr(s, "ai_base_url", "") or cls.base_url,
                   model=getattr(s, "ai_model", "") or cls.model,
                   api_key=getattr(s, "ai_api_key", "") or "",
                   num_ctx=int(getattr(s, "ai_num_ctx", 0) or cls.num_ctx),
                   api_version=getattr(s, "ai_api_version", "") or "",
                   temperature=float(getattr(s, "ai_temperature", cls.temperature)),
                   think=getattr(s, "ai_think", THINK_DEFAULT) or THINK_DEFAULT,
                   keep_alive=str(getattr(s, "ai_keep_alive", KEEP_ALIVE_DEFAULT)),
                   stream=bool(getattr(s, "ai_stream", True)))


# ------------------------------------------------------------------ Werkzeuge (Beschreibung fürs Modell)

def _fn(name: str, desc: str, props: dict | None = None, required: list | None = None) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props or {}, "required": required or []}}}


TOOLS = [
    _fn("teile", "Bauteilnamen der gewählten STEP-Datei auflisten; Deckel sind markiert. Dauert Sekunden."),
    _fn("neu", "Baugruppe zerlegen: Bauteile, Strömungsräume, Öffnungen finden, neues Projekt anlegen. "
               "Dauert 1–20 min.", {
        "symmetrie": {"type": "string", "enum": list(SYMMETRIES),
                      "description": "Halbmodell an Symmetrieebene, sonst none"},
        "deckel": {"type": "array", "items": {"type": "string"},
                   "description": "Namensteile weiterer Bauteile, die als Deckel (Öffnung) gelten"},
        "ignorieren": {"type": "array", "items": {"type": "string"},
                       "description": "Namensteile von Bauteilen, die weggelassen werden"}}),
    _fn("zeige", "Aktuelles Projekt: Bauteile (body1 …), Strömungsräume, Öffnungen, Setup, geschätzte Zellen."),
    _fn("setup", "Setup ändern (Werkstoffe, Medien, Netz); prüft die Eingabe und zeigt danach das Setup.", {
        "aenderung": {"type": "object", "description": "JSON wie in der Anleitung: solids, fluid_aenderung, "
                                                       "zelle_mm, surface_level, axial_stretch, iterations, "
                                                       "n_processes, local_meshes"}}, ["aenderung"]),
    _fn("netz", "Rechennetz erzeugen (5–30 min)."),
    _fn("rechnen", "Simulation rechnen (Minuten bis über eine Stunde).", {
        "openfoam": {"type": "boolean", "description": "mit OpenFOAM rechnen (Standard, sofern im Setup nichts "
                                                       "anderes steht)"},
        "cfdstudio": {"type": "boolean", "description": "mit dem schnellen eigenen CFD-Studio-Löser statt OpenFOAM"},
        "iterationen": {"type": "integer", "description": "Iterationsgrenze, z. B. 1500"}}),
    _fn("ergebnis", "Alle Kennwerte eines Laufs (lange Tabelle, 50–80 Zeilen): Wärmeleistung, Temperaturen, "
                    "Druckverluste, Wärmedurchgang, Festkörper, Qualitätsprüfungen. Für Detailfragen.", {
        "lauf": {"type": "string", "description": "Name des Laufs (Standard: letzter)"}}),
    _fn("zusammenfassung", "Kurzfassung eines Laufs, vom Programm geordnet: Bewertung (belastbar / mit Vorbehalt "
                           "/ nicht belastbar), Kernaussage, Kennzahlen fürs ganze Modell, Handrechnung "
                           "ṁ·c_p·ΔT mit Bilanz, Prüfungen nach Schwere, Änderung zum vorigen Lauf, nächster "
                           "Schritt. Erste Wahl, wenn der Nutzer das Ergebnis wissen will.", {
        "lauf": {"type": "string", "description": "Name des Laufs (Standard: letzter)"}}),
    _fn("cad", "CAD-Daten der zerlegten Baugruppe: Gesamtmaße, je Bauteil Maße, Volumen, Masse (mit Werkstoff), "
               "Ø der größten Innenkugel (≈ Wandstärke dünner Teile), je Strömungsraum Volumen und Öffnungen "
               "mit Fläche und Durchmesser. Dauert Sekunden. Grundlage für Verbesserungsvorschläge."),
    _fn("vergleich", "Alle Läufe des Projekts nebeneinander: Netz, Vorgaben, Werkstoffe, Austrittstemperaturen, "
                     "Wärmestrom, Druckverlust, ε, kA, höchste Festkörpertemperatur. Für Varianten/Optimierung."),
    _fn("bericht", "Ausführlichen PDF-Bericht des letzten Laufs erstellen (Eingaben, Ergebnisse, Hotspots, "
                   "Bilder, Bauteile und Geometrie, Netz, y⁺, festgehaltene Bilder) und im Projektordner "
                   "ablegen. Dauert Sekunden bis wenige Minuten.", {
        "kommentar": {"type": "string",
                      "description": "Deine Bewertung für den Bericht als Anhang: Einordnung der Zahlen, "
                                     "Auffälligkeiten, Verbesserungsvorschläge. Nur Zahlen aus Werkzeugen nennen. "
                                     "Zeilen mit \\n trennen."}}),
    _fn("festigkeit", "Wärmespannungen (FEM, CalculiX) aus den Temperaturen des letzten Laufs (Minuten).", {
        "element_mm": {"type": "number", "description": "Elementgröße in mm (Standard 6)"},
        "ausschnitt": {"type": "array", "items": {"type": "string"},
                       "description": "nur Bereich rechnen: [Achse x|y|z, von_mm, bis_mm]"},
        "schweissen": {"type": "boolean", "description": "gleiche Metalle als Schweißnaht mit Wärmeeinflusszone"}}),
    _fn("darstellung", "Ergebnis in der Oberfläche zeigen: 3D-Ansicht (Schnitt, Strömungsbahnen, Oberflächen, "
                       "Netz, Geometrie) oder Diagramm/Tabelle unter der Grafik (Temperaturverlauf, Zielgrößen, "
                       "Konvergenz, Maximaltemperaturen, Ergebnistabelle, Flächen, Vergleich aller Läufe); auf "
                       "Wunsch als Berichtsbild festhalten. Dauert Sekunden. „alle“ stellt nacheinander "
                       "Längsschnitte (Temperatur, Geschwindigkeit, Druck), Strömungsbahnen, "
                       "Festkörperoberflächen und Wandwärmestrom ein und hält jede fest.", {
        "ansicht": {"type": "string", "enum": list(VIEWS),
                    "description": "3D: laengsschnitt (Schnitt durch alle Bereiche), strombahnen, festkoerper "
                                   "(Oberflächentemperatur), wandwaermestrom, taupunkt, yplus, netz, "
                                   "netzqualitaet, geometrie, alle. Diagramme/Tabellen: temperaturverlauf "
                                   "(Fluide und Wände entlang der Strömung), zielgroessen, konvergenz, "
                                   "maximaltemperaturen, ergebnistabelle, flaechen, vergleich (alle Läufe)"},
        "groesse": {"type": "string", "enum": list(VIEW_FIELDS),
                    "description": "Farbgröße bei laengsschnitt und strombahnen (Standard temperatur)"},
        "lage_prozent": {"type": "number", "description": "Lage des Längsschnitts 0–100 % (Standard 50)"},
        "bild": {"type": "boolean", "description": "Darstellung als Bild beim Lauf für den Bericht festhalten"},
        "lauf": {"type": "string", "description": "Name des Laufs (Standard: angezeigter bzw. letzter)"}},
        ["ansicht"]),
]
TOOL_NAMES = {t["function"]["name"] for t in TOOLS}
TOOL_LABEL = {"teile": "Bauteile lesen", "neu": "Baugruppe zerlegen", "zeige": "Projekt anzeigen",
              "setup": "Setup übernehmen", "netz": "Vernetzen", "rechnen": "Rechnen",
              "ergebnis": "Ergebnis auswerten", "zusammenfassung": "Ergebnis zusammenfassen",
              "festigkeit": "Festigkeit (FEM) rechnen",
              "darstellung": "Darstellung einstellen", "cad": "CAD-Daten lesen",
              "vergleich": "Läufe vergleichen", "bericht": "Bericht erstellen"}


# ------------------------------------------------------------------ Modellaufruf

RETRY_CODES = {429, 500, 502, 503, 504}      # überlastet / Limit / kurzzeitiger Serverfehler
RETRY_WAITS = (3.0, 10.0, 30.0)              # Sekunden zwischen den Versuchen


def _open(url: str, body: dict, headers: dict, timeout: float, retry: bool = True):
    """Anfrage senden; überlastete Dienste still wiederholen. Rückgabe: offene Antwort (zum Lesen)."""
    data = json.dumps(body).encode("utf-8")
    waits = list(RETRY_WAITS) if retry else []
    while True:
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers})
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")[:500]
            if e.code in RETRY_CODES and waits:
                wait = waits.pop(0)
                try:                             # Server nennt die Wartezeit selbst (Retry-After, Sekunden)
                    wait = min(max(float(e.headers.get("Retry-After") or wait), 0.0), 60.0)
                except ValueError:
                    pass
                time.sleep(wait)
                continue
            hint = ""
            if e.code in RETRY_CODES:
                hint = (" – Der Dienst ist gerade überlastet oder das Kontingent ist erschöpft. Später erneut "
                        "versuchen oder unter Einstellungen ein anderes Modell wählen.")
            raise ModelHttpError(f"Das Sprachmodell meldet Fehler {e.code}: {detail}{hint}", e.code, detail) from e
        except urllib.error.URLError as e:
            raise AssistantError(f"Keine Verbindung zum Sprachmodell unter {url} ({e.reason}). "
                                 "Läuft Ollama bzw. der Dienst? Adresse unter Einstellungen prüfen.") from e
        except (TimeoutError, OSError) as e:
            raise AssistantError(f"Das Sprachmodell antwortet nicht ({e}).") from e


def _http_json(url: str, body: dict, headers: dict, timeout: float, retry: bool = True) -> dict:
    r = _open(url, body, headers, timeout, retry)
    try:
        with r:
            return json.loads(r.read().decode("utf-8"))
    except (TimeoutError, OSError) as e:
        raise AssistantError(f"Das Sprachmodell antwortet nicht ({e}).") from e
    except ValueError as e:
        raise AssistantError("Das Sprachmodell hat keine gültige Antwort geliefert.") from e


# ------------------------------------------------------------------ Streaming (Antwort Stück für Stück)

class _ThinkFilter:
    """Blendet <think>…</think> in einem Textstrom aus, auch wenn eine Marke über zwei Stücke verteilt ankommt.
    Ein möglicher Markenanfang am Ende eines Stücks wird zurückgehalten, bis klar ist, was er ist."""
    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self):
        self.buf, self.inside = "", False

    def feed(self, piece: str) -> str:
        self.buf += piece
        out = []
        while True:
            tag = self.CLOSE if self.inside else self.OPEN
            i = self.buf.find(tag)
            if i >= 0:
                if not self.inside:
                    out.append(self.buf[:i])
                self.buf, self.inside = self.buf[i + len(tag):], not self.inside
                continue
            keep = next((k for k in range(min(len(tag) - 1, len(self.buf)), 0, -1)
                         if tag.startswith(self.buf[-k:])), 0)
            if not self.inside:
                out.append(self.buf[:len(self.buf) - keep])
            self.buf = self.buf[len(self.buf) - keep:]
            return "".join(out)

    def flush(self) -> str:
        rest, self.buf = ("" if self.inside else self.buf), ""
        return rest


def _stream_lines(r):
    """Nicht-leere Zeilen einer gestreamten Antwort; Verbindungsabbruch als AssistantError."""
    try:
        with r:
            for raw in r:
                line = raw.decode("utf-8", errors="replace").strip()
                if line:
                    yield line
    except (TimeoutError, OSError) as e:
        raise AssistantError(f"Die Verbindung zum Sprachmodell ist abgebrochen ({e}).") from e


def _loads(line: str) -> dict:
    try:
        d = json.loads(line)
    except ValueError as e:
        raise AssistantError(f"Unerwartete Antwort des Sprachmodells: {line[:300]}") from e
    if isinstance(d, dict) and d.get("error"):
        err = d["error"]
        raise AssistantError(f"Das Sprachmodell meldet einen Fehler: "
                             f"{err.get('message', err) if isinstance(err, dict) else err}")
    return d if isinstance(d, dict) else {}


def _read_ollama_stream(r, on_delta) -> dict:
    """Ollama: eine JSON-Zeile je Stück. Rückgabe wie die nicht gestreamte Antwort ({"message": …})."""
    flt, content, calls = _ThinkFilter(), [], []
    for line in _stream_lines(r):
        d = _loads(line)
        msg = d.get("message") or {}
        piece = msg.get("content") or ""
        content.append(piece)
        on_delta(flt.feed(piece))              # auch leer: Gelegenheit zum Abbrechen während des Nachdenkens
        calls.extend(msg.get("tool_calls") or [])
        if d.get("done"):
            break
    on_delta(flt.flush())
    return {"message": {"role": "assistant", "content": "".join(content), "tool_calls": calls}}


def _read_openai_stream(r, on_delta) -> dict:
    """OpenAI-kompatibel: Server-Sent Events („data: {…}“), Werkzeugargumente kommen in Teilen.
    Schickt der Dienst trotzdem eine gewöhnliche JSON-Antwort, wird diese gelesen.
    Rückgabe: die zusammengesetzte Nachricht (wie choices[0].message)."""
    flt, content, calls, plain = _ThinkFilter(), [], {}, []
    for line in _stream_lines(r):
        if line.startswith(":"):                 # Kommentar / Lebenszeichen
            continue
        if not line.startswith("data:"):
            plain.append(line)
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            break
        for ch in _loads(payload).get("choices") or []:
            delta = ch.get("delta") or ch.get("message") or {}
            piece = delta.get("content") or ""
            content.append(piece)
            on_delta(flt.feed(piece))
            for tc in delta.get("tool_calls") or []:
                cur = calls.setdefault(tc.get("index", len(calls)), {"id": None, "name": "", "arguments": ""})
                cur["id"] = tc.get("id") or cur["id"]
                fn = tc.get("function") or {}
                cur["name"] = cur["name"] or fn.get("name") or ""
                args = fn.get("arguments")
                cur["arguments"] += json.dumps(args) if isinstance(args, dict) else (args or "")
                if tc.get("extra_content"):
                    cur["extra_content"] = tc["extra_content"]
    if plain and not content and not calls:      # Dienst kennt „stream“ nicht: gewöhnliche Antwort
        try:
            msg = _loads("".join(plain))["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as e:
            raise AssistantError(f"Unerwartete Antwort des Sprachmodells: {''.join(plain)[:300]}") from e
        on_delta(flt.feed(msg.get("content") or ""))
        on_delta(flt.flush())
        return msg
    on_delta(flt.flush())
    out = []
    for i in sorted(calls):
        c = calls[i]
        tc = {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
        if c.get("extra_content"):
            tc["extra_content"] = c["extra_content"]
        out.append(tc)
    return {"role": "assistant", "content": "".join(content), "tool_calls": out}


def _openai_url(cfg: AiConfig) -> str:
    url = cfg.base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    if cfg.kind == "azure" and cfg.api_version and "api-version=" not in url:
        url += ("&" if "?" in url else "?") + "api-version=" + cfg.api_version
    return url


def _headers(cfg: AiConfig) -> dict:
    if not cfg.api_key:
        return {}
    return {"api-key": cfg.api_key} if cfg.kind == "azure" else {"Authorization": f"Bearer {cfg.api_key}"}


def _strip_think(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()


def _parse_args(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        val = json.loads(raw)
    except (TypeError, ValueError):
        return {"_ungueltig": str(raw)[:300]}
    return val if isinstance(val, dict) else {"_ungueltig": str(raw)[:300]}


def chat(cfg: AiConfig, messages: list[dict], tools: list[dict] | None = None, retry: bool = True,
         on_delta: Callable[[str], None] | None = None) -> dict:
    """Eine Modellantwort holen. Rückgabe einheitlich: {"content": str, "tool_calls": [{id, name, arguments}]}.
    Mit ``on_delta`` (und ``cfg.stream``) wird gestreamt: ``on_delta`` bekommt den sichtbaren Text Stück für Stück
    (ohne <think>), zwischendurch auch leere Stücke. Wirft ``on_delta`` eine Ausnahme, endet das Lesen sofort."""
    if not cfg.stream:
        on_delta = None
    if cfg.kind == "ollama":
        # eigener Ollama-Endpunkt: nur hier lässt sich die Kontextlänge (num_ctx) je Anfrage setzen
        body = {"model": cfg.model, "messages": _to_ollama(messages), "stream": False,
                "options": {"num_ctx": int(cfg.num_ctx)}}
        if cfg.temperature >= 0:
            body["options"]["temperature"] = float(cfg.temperature)
        if tools:
            body["tools"] = tools
        keep = keep_alive_value(cfg.keep_alive)
        if keep is not None:
            body["keep_alive"] = keep
        r = _ollama_chat(cfg, body, think_value(cfg.think), retry, on_delta)
        msg = r.get("message") or {}
        calls = [{"id": f"call_{i}", "name": (c.get("function") or {}).get("name", ""),
                  "arguments": _parse_args((c.get("function") or {}).get("arguments"))}
                 for i, c in enumerate(msg.get("tool_calls") or [])]
        return {"content": _strip_think(msg.get("content", "")), "tool_calls": calls}
    body = {"model": cfg.model, "messages": messages}
    # Azure: neuere Modelle (z. B. Reasoning-Modelle) lehnen eine eigene Temperatur ab -> dort Modellstandard
    if cfg.temperature >= 0 and cfg.kind != "azure":
        body["temperature"] = float(cfg.temperature)
    if tools:
        body["tools"] = tools
    if on_delta is not None:
        body["stream"] = True
        msg = _read_openai_stream(_open(_openai_url(cfg), body, _headers(cfg), cfg.timeout_s, retry), on_delta)
    else:
        r = _http_json(_openai_url(cfg), body, _headers(cfg), cfg.timeout_s, retry)
        try:
            msg = r["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as e:
            raise AssistantError(f"Unerwartete Antwort des Sprachmodells: {str(r)[:300]}") from e
    calls = []
    for i, c in enumerate(msg.get("tool_calls") or []):
        call = {"id": c.get("id") or f"call_{i}", "name": (c.get("function") or {}).get("name", ""),
                "arguments": _parse_args((c.get("function") or {}).get("arguments"))}
        # Gemini 3: „Gedanken-Signatur“ (extra_content.google.thought_signature) muss unverändert
        # zurückgeschickt werden, sonst lehnt Gemini die nächste Anfrage ab
        if c.get("extra_content"):
            call["extra_content"] = c["extra_content"]
        calls.append(call)
    return {"content": _strip_think(msg.get("content") or ""), "tool_calls": calls}


def _think_fallbacks(think) -> list:
    """Reihenfolge der Versuche, falls Ollama den „think“-Wert ablehnt (None = ohne „think“ senden):
    Stufe -> an -> ohne (Modell kennt keine Stufen bzw. keinen Denkmodus); an/aus -> ohne."""
    if think is None:
        return [None]
    if isinstance(think, str):
        return [think, True, None]
    return [think, None]


def _ollama_chat(cfg: AiConfig, body: dict, think, retry: bool, on_delta=None) -> dict:
    url = cfg.base_url.rstrip("/") + "/api/chat"
    body["stream"] = on_delta is not None
    tries = _think_fallbacks(think)
    for i, value in enumerate(tries):
        body.pop("think", None)
        if value is not None:
            body["think"] = value
        try:
            if on_delta is None:
                return _http_json(url, body, _headers(cfg), cfg.timeout_s, retry)
            # Fehler wie „kennt kein Denken“ kommen beim Öffnen, also bevor etwas angezeigt wurde
            return _read_ollama_stream(_open(url, body, _headers(cfg), cfg.timeout_s, retry), on_delta)
        except ModelHttpError as e:
            # nur wenn Ollama ausdrücklich den Denkmodus ablehnt; andere Fehler unverändert melden
            if e.code != 400 or "think" not in e.detail.lower() or i == len(tries) - 1:
                raise
    raise AssertionError("unerreichbar")


def _to_ollama(messages: list[dict]) -> list[dict]:
    """Verlauf (OpenAI-Format) für Ollamas /api/chat umschreiben (Argumente als Objekt, keine IDs)."""
    out = []
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            out.append({"role": "assistant", "content": m.get("content") or "",
                        "tool_calls": [{"function": {"name": c["function"]["name"],
                                                     "arguments": _parse_args(c["function"]["arguments"])}}
                                       for c in m["tool_calls"]]})
        elif m["role"] == "tool":
            out.append({"role": "tool", "content": m["content"], "tool_name": m.get("name", "")})
        else:
            out.append({"role": m["role"], "content": m.get("content") or ""})
    return out


def list_models(cfg: AiConfig, timeout: float = 15.0) -> list[str]:
    """Modelle, die der Dienst anbietet (für die Auswahlliste): Ollama /api/tags, sonst …/models
    (OpenAI-kompatibel: LM Studio, Foundry Local, Gemini, Groq …). Embedding-/Sprach-/Bildmodelle weggelassen."""
    if cfg.kind == "ollama":
        url = cfg.base_url.rstrip("/") + "/api/tags"
    else:
        url = _openai_url(cfg).rsplit("/chat/completions", 1)[0] + "/models"
        if cfg.kind == "azure" and cfg.api_version and "api-version" not in url:
            url += f"?api-version={cfg.api_version}"
    req = urllib.request.Request(url, headers=_headers(cfg))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:300]
        raise AssistantError(f"Modellliste nicht abrufbar (Fehler {e.code}): {detail}") from e
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise AssistantError(f"Modellliste nicht abrufbar unter {url} ({getattr(e, 'reason', e)}).") from e
    items = data.get("models") if cfg.kind == "ollama" else data.get("data", data.get("models"))
    names = []
    for it in items or []:
        n = (it.get("name") or it.get("model") or it.get("id") or "") if isinstance(it, dict) else str(it)
        n = n[len("models/"):] if n.startswith("models/") else n
        if n and not re.search(r"embed|whisper|tts|speech|audio|image|imagen|veo|guard|moderation|rerank", n, re.I):
            names.append(n)
    return sorted(set(names), key=str.lower)


def test_connection(cfg: AiConfig) -> str:
    """Kurze Probe: Modell antwortet? Liefert eine Meldung für die Oberfläche (oder wirft AssistantError)."""
    t = time.time()
    r = chat(cfg, [{"role": "user", "content": "Antworte nur mit: OK"}], retry=False)   # Test: sofort Bescheid
    return f"Verbindung in Ordnung ({time.time() - t:.1f} s): {r['content'][:60] or '(leere Antwort)'}"


# ------------------------------------------------------------------ Werkzeuge ausführen

def projects_root() -> Path:
    """Ordner für Projekte des Assistenten – ohne Leerzeichen (OpenFOAM)."""
    from cfd_studio.solver.openfoam_manager import openfoam_path_problem
    for base in (Path.home(), Path(Path.home().anchor or "/")):
        cand = base / "CFD_Studio_Projekte" / "KI_Assistent"
        if openfoam_path_problem(cand) is None:
            return cand
    raise AssistantError("Kein Projektordner ohne Leerzeichen gefunden (z. B. C:\\CFD_Studio_Projekte).")


def _trim(text: str, limit: int = TOOL_OUTPUT_CHARS) -> str:
    lines = [ln for ln in text.splitlines() if "@@" not in ln]
    text = "\n".join(lines)
    if len(text) <= limit:
        return text
    head = limit // 5
    return text[:head] + "\n[… gekürzt …]\n" + text[-(limit - head):]


@dataclass
class Assistant:
    config: AiConfig
    root: Path | None = None                           # Projektordner (Standard: projects_root())
    python: str = sys.executable
    on_output: Callable[[str], None] = lambda line: None   # jede Zeile der Programmausgabe (Oberfläche)
    busy_check: Callable[[], str | None] = lambda: None    # Meldung, wenn die Oberfläche gerade rechnet
    # (Werkzeug, Argumente, Projektordner) -> Text; führt den Schritt in der Oberfläche aus wie der Knopf und
    # wartet bis zum Ende; AssistantError bei Fehler/Abbruch. None: Schritt läuft als eigener Prozess.
    gui_runner: Callable[[str, dict, Path], str] | None = None
    on_cancel: Callable[[], None] = lambda: None            # laufenden Oberflächen-Schritt abbrechen
    on_stage: Callable[[str], None] = lambda line: None    # Stufenmeldung „@@…“ (Fortschritt, Restzeit)
    on_changed: Callable[[str], None] = lambda tool: None  # nach erfolgreichem ändernden Schritt (Oberfläche neu laden)
    # Text der Antwort Stück für Stück, solange das Modell schreibt (None: kein Streaming). Die fertige Antwort
    # kommt danach wie immer über ``emit``.
    on_delta: Callable[[str], None] | None = None
    step_path: Path | None = None
    project_dir: Path | None = None
    history: list[dict] = field(default_factory=list)
    pending: list[dict] = field(default_factory=list)       # Werkzeugaufrufe, die auf Bestätigung warten
    _proc: subprocess.Popen | None = None
    _cancelled: bool = False
    _streamed: list = field(default_factory=list)

    def __post_init__(self):
        if not self.history:
            self.reset()

    # ---- Gesprächsführung
    def reset(self):
        self.history = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.pending = []
        self.project_dir = None

    def examples_file(self) -> Path:
        """Sammeldatei gelungener Gespräche (JSONL, ein Gespräch je Zeile) – Grundlage für späteres Nachtrainieren."""
        return (self.root or projects_root()) / "Beispiele" / "gute_gespraeche.jsonl"

    def save_example(self) -> Path:
        """Aktuelles Gespräch als gelungenes Beispiel anhängen (OpenAI-Chatformat mit Werkzeugen).
        Enthält nur Chat und Werkzeugausgaben, keine Geometrie; die Datei bleibt auf diesem PC."""
        if not any(m["role"] == "user" for m in self.history) or not any(
                m["role"] == "assistant" for m in self.history):
            raise AssistantError("Noch kein Gespräch zum Speichern.")
        f = self.examples_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        rec = {"messages": self.history, "tools": TOOLS, "model": self.config.model,
               "saved": time.strftime("%Y-%m-%d %H:%M:%S")}
        with f.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return f

    def set_step(self, path: Path):
        self.step_path = Path(path)
        self.project_dir = None
        self.history.append({"role": "user", "content": f"[Programm] Im Hauptfenster ist jetzt die "
                                                        f"STEP-Datei „{self.step_path.name}“ geladen."})

    def send(self, text: str, emit: Callable[[str], None]) -> str:
        """Nutzernachricht verarbeiten. ``emit`` bekommt die Texte des Assistenten.
        Rückgabe: "done" oder "confirm" (dann :attr:`pending` bestätigen mit :meth:`resume`)."""
        self.history.append({"role": "user", "content": text})
        return self._loop(emit)

    def resume(self, confirmed: bool, emit: Callable[[str], None]) -> str:
        """Bestätigung für :attr:`pending` geben (oder ablehnen) und die Runde fortsetzen."""
        calls, self.pending = self.pending, []
        for call in calls:
            if confirmed and not self._cancelled:
                self._run_call(call)
            else:
                self._tool_result(call, "Vom Nutzer abgelehnt bzw. abgebrochen – nicht ausgeführt. "
                                        "Frage, was stattdessen geschehen soll.")
        return self._loop(emit)

    def cancel(self):
        """Laufenden Schritt abbrechen (Prozessbaum beenden)."""
        self._cancelled = True
        try:
            self.on_cancel()
        except Exception:  # noqa: BLE001 – Abbruch darf nie scheitern
            pass
        p = self._proc
        if p is None or p.poll() is not None:
            return
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                os.killpg(p.pid, signal.SIGTERM)
        except OSError:
            p.kill()

    def describe_pending(self) -> str:
        return ", ".join(TOOL_LABEL.get(c["name"], c["name"]) + _args_text(c["arguments"]) for c in self.pending)

    def _loop(self, emit) -> str:
        self._cancelled = False
        for _ in range(MAX_ROUNDS):
            self._compact()
            self._streamed = []
            try:
                ans = chat(self.config, self.history, TOOLS,
                           on_delta=self._on_piece if self.on_delta is not None else None)
            except _Cancelled:
                text = "".join(self._streamed).strip()
                text = (text + "\n\n" if text else "") + "(Abgebrochen.)"
                self.history.append({"role": "assistant", "content": text})
                emit(text)
                return "done"
            calls = [c for c in ans["tool_calls"] if c["name"]]
            msg = {"role": "assistant", "content": ans["content"]}
            if calls:
                msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                      "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])},
                                      **({"extra_content": c["extra_content"]} if c.get("extra_content") else {})}
                                     for c in calls]
            self.history.append(msg)
            if ans["content"]:
                emit(ans["content"])
            if not calls:
                return "done"
            for i, call in enumerate(calls):
                if call["name"] in LONG_TOOLS:
                    self.pending = calls[i:]
                    return "confirm"
                self._run_call(call)
                if self._cancelled:
                    for rest in calls[i + 1:]:
                        self._tool_result(rest, "Abgebrochen.")
                    emit("Abgebrochen.")
                    return "done"
        emit("(Zu viele Schritte hintereinander – ich halte hier an. Wie soll es weitergehen?)")
        return "done"

    def _on_piece(self, piece: str):
        """Stück der laufenden Antwort weitergeben; nach „Abbrechen“ das Lesen beenden."""
        if self._cancelled:
            raise _Cancelled()
        if piece:
            self._streamed.append(piece)
            self.on_delta(piece)

    def history_limit(self) -> int:
        """Zeichen, die der Verlauf haben darf. Bei Ollama passend zur Kontextlänge (num_ctx, in Token):
        Platz für Werkzeugbeschreibungen und Antwort (mit Nachdenken) abziehen, ~3 Zeichen je Token."""
        if self.config.kind != "ollama":
            return HISTORY_CHARS
        return max(8000, min(HISTORY_CHARS, int((self.config.num_ctx - 2500) * 3)))

    def _compact(self):
        """Lange Verläufe kürzen, damit nichts unbemerkt abgeschnitten wird (Systemprompt bleibt immer):
        1. ältere Werkzeugausgaben durch Hinweis ersetzen, 2. die letzten kürzen, 3. älteste Runden weglassen."""
        limit = self.history_limit()

        def total():
            return sum(len(m.get("content") or "") for m in self.history)

        tools = [m for m in self.history if m["role"] == "tool"]
        for m in tools[:-3]:
            if total() <= limit:
                return
            if len(m["content"]) > 40:
                m["content"] = "[ältere Ausgabe gekürzt]"
        for m in tools[-3:]:
            if total() <= limit:
                return
            m["content"] = _trim(m["content"], 2000)
        # älteste Nachrichten nach dem Systemprompt weglassen, aber nie die letzte Nutzernachricht
        last_user = max((i for i, m in enumerate(self.history) if m["role"] == "user"), default=0)
        while total() > limit and last_user > 1:
            del self.history[1]
            last_user -= 1
            while len(self.history) > 1 and self.history[1]["role"] == "tool":   # Antworten ohne Aufruf
                del self.history[1]
                last_user -= 1

    def _tool_result(self, call: dict, text: str):
        self.history.append({"role": "tool", "tool_call_id": call["id"], "name": call["name"], "content": text})

    def _run_call(self, call: dict):
        try:
            text = self.execute(call["name"], call["arguments"])
        except AssistantError as e:
            text = f"Fehler: {e}"
        self._tool_result(call, _trim(text))

    # ---- Werkzeuge
    def execute(self, name: str, args: dict) -> str:
        """Ein Werkzeug ausführen; liefert die (ungekürzte) Programmausgabe."""
        out = self._execute(name, args)
        if name in CHANGING_TOOLS and self.project_dir is not None and not self._ran_in_gui(name, args):
            self.on_changed(name)
        elif name in ("ergebnis", "zusammenfassung") and self.project_dir is not None:      # Kennwerte und Zielgrößen auch zeigen
            self.on_changed(name)
        return out

    def _ran_in_gui(self, name: str, args: dict) -> bool:
        """Läuft dieser Aufruf in der Oberfläche (wie der Knopf)? Festigkeit mit Schweißnaht noch nicht."""
        return self.gui_runner is not None and name in GUI_TOOLS and not (name == "festigkeit" and args.get("schweissen"))

    def _execute(self, name: str, args: dict) -> str:
        if name not in TOOL_NAMES:
            raise AssistantError(f"Unbekanntes Werkzeug „{name}“. Möglich: {', '.join(sorted(TOOL_NAMES))}.")
        if "_ungueltig" in args:
            raise AssistantError(f"Die Argumente sind kein gültiges JSON: {args['_ungueltig']}")
        if name in LONG_TOOLS or name == "setup":
            busy = self.busy_check()
            if busy:
                raise AssistantError(busy)
        if name == "teile":
            return self._sim("teile", [str(self._step())])
        if name == "neu":
            sym = args.get("symmetrie") or "none"
            if sym not in SYMMETRIES:
                raise AssistantError(f"symmetrie muss eines von {', '.join(SYMMETRIES)} sein")
            step = self._step()
            root = self.root or projects_root()
            folder = root / (re.sub(r"[^A-Za-z0-9_-]+", "_", step.stem)[:40] + time.strftime("_%Y%m%d_%H%M%S"))
            extra = ["--symmetrie", sym]
            for key, opt in (("deckel", "--deckel"), ("ignorieren", "--ignorieren")):
                names = [str(n) for n in (args.get(key) or []) if str(n).strip()]
                if names:
                    extra += [opt, *names]
            out = self._sim("neu", [str(folder), str(step), *extra])
            if folder.is_dir() and any(folder.glob("*.cfdcht")):
                self.project_dir = folder
            return out
        folder = self._project()
        if name == "zeige":
            return self._sim("zeige", [str(folder)])
        if name == "setup":
            change = args.get("aenderung")
            if isinstance(change, str):
                change = _parse_args(change)
            if not isinstance(change, dict) or not change or "_ungueltig" in change:
                raise AssistantError("setup braucht im Argument „aenderung“ ein JSON-Objekt (siehe Anleitung).")
            f = folder / f"assistent_setup_{time.strftime('%Y%m%d_%H%M%S')}.json"
            f.write_text(json.dumps(change, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
            return self._sim("setup", [str(folder), str(f)])
        if name == "darstellung" and self.gui_runner is None:
            raise AssistantError("Darstellungen stellt nur die Oberfläche von CFD Studio ein – hier nicht möglich.")
        if self._ran_in_gui(name, args):
            return self._gui_step(name, args, folder)
        if name == "netz":
            return self._sim("netz", [str(folder)])
        if name == "rechnen":
            extra = (["--cfdstudio"] if args.get("cfdstudio") else
                     ["--openfoam"] if args.get("openfoam") else [])
            if args.get("iterationen"):
                n = int(args["iterationen"])
                if not 1 <= n <= 100000:
                    raise AssistantError("iterationen zwischen 1 und 100000")
                extra += ["--iterationen", str(n)]
            return self._sim("rechnen", [str(folder), *extra])
        if name in ("ergebnis", "zusammenfassung"):
            return self._sim(name, [str(folder), *self._run_arg(args)])
        if name == "cad":
            return self._sim("cad", [str(folder)])
        if name == "vergleich":
            return self._sim("vergleich", [str(folder)])
        if name == "bericht":
            if not self._project_has_run():
                raise AssistantError("Es gibt noch keinen Lauf – zuerst rechnen aufrufen.")
            extra = []
            if str(args.get("kommentar") or "").strip():
                f = folder / f"assistent_kommentar_{time.strftime('%Y%m%d_%H%M%S')}.txt"
                f.write_text(str(args["kommentar"]), encoding="utf-8", newline="\n")
                extra = ["--kommentar", str(f)]
            return self._sim("bericht", [str(folder), *extra])
        if name == "festigkeit":
            extra = []
            if args.get("element_mm"):
                e = float(args["element_mm"])
                if not 0.5 < e <= 50:
                    raise AssistantError("element_mm zwischen 0,5 und 50")
                extra += ["--element", str(e)]
            if args.get("ausschnitt"):
                a = [str(x) for x in args["ausschnitt"]]
                if len(a) != 3 or a[0] not in ("x", "y", "z"):
                    raise AssistantError("ausschnitt: [Achse x|y|z, von_mm, bis_mm]")
                try:
                    lo, hi = float(a[1]), float(a[2])
                except ValueError:
                    raise AssistantError("ausschnitt: von_mm und bis_mm als Zahlen") from None
                extra += ["--ausschnitt", a[0], str(lo), str(hi)]
            if args.get("schweissen"):
                extra.append("--schweissen")
            return self._sim("festigkeit", [str(folder), *extra])
        raise AssistantError(name)           # pragma: no cover

    def _step(self) -> Path:
        if self.step_path is None:
            raise AssistantError("Im Hauptfenster ist keine Baugruppe geladen – bitte den Nutzer, dort eine "
                                 "STEP-Baugruppe zu importieren oder ein Projekt zu öffnen, und dann "
                                 "weiterzumachen.")
        if not self.step_path.is_file():
            raise AssistantError(f"Die STEP-Datei {self.step_path} gibt es nicht mehr.")
        return self.step_path

    def _gui_step(self, name: str, args: dict, folder: Path) -> str:
        """Netz, Rechnung, Festigkeit: die Oberfläche führt den Schritt aus (Fortschritt, Protokoll, Ansicht wie
        beim Knopfdruck). Danach liefert das Programm die Kennzahlen als Text für das Modell."""
        if name == "bericht":
            if not self._project_has_run():
                raise AssistantError("Es gibt noch keinen Lauf – zuerst rechnen aufrufen.")
            self.on_output("▶ Bericht erstellen (in der Oberfläche, mit 3D-Bildern)")
            return self.gui_runner(name, args, folder) or ""
        if name == "darstellung":
            self._check_view(args)
            self.on_output("▶ Darstellung einstellen (in der Oberfläche)")
            return self.gui_runner(name, args, folder) or ""
        if name == "rechnen" and args.get("iterationen"):
            n = int(args["iterationen"])
            if not 1 <= n <= 100000:
                raise AssistantError("iterationen zwischen 1 und 100000")
        if name == "festigkeit" and args.get("element_mm"):
            e = float(args["element_mm"])
            if not 0.5 < e <= 50:
                raise AssistantError("element_mm zwischen 0,5 und 50")
        self.on_output(f"▶ {TOOL_LABEL.get(name, name)} (in der Oberfläche, wie mit dem Knopf)")
        text = self.gui_runner(name, args, folder) or ""
        if self._cancelled:
            return text + "\nAbgebrochen durch den Nutzer."
        if name == "netz":
            return text + "\n" + self._sim("netz", [str(folder), "--nachbereitung"])
        if name == "rechnen":
            return text + "\n" + self._sim("zusammenfassung", [str(folder)])
        return text

    def _run_arg(self, args: dict) -> list[str]:
        """Optionaler Laufname: nur existierende Läufe (sonst Liste der Läufe in der Fehlermeldung)."""
        lauf = str(args.get("lauf") or "").strip()
        if not lauf:
            return []
        runs = self._project() / "laeufe"
        names = sorted(d.name for d in runs.iterdir() if (d / "cht_ergebnis.json").exists()) if runs.is_dir() else []
        if lauf not in names:
            raise AssistantError(f"Lauf „{lauf}“ gibt es nicht. Läufe: {', '.join(names) or 'keine'}")
        return [lauf]

    def _project_has_run(self) -> bool:
        runs = self._project() / "laeufe"
        return runs.is_dir() and any((d / "cht_ergebnis.json").exists() for d in runs.iterdir())

    @staticmethod
    def _check_view(args: dict) -> None:
        if args.get("ansicht") not in VIEWS:
            raise AssistantError(f"ansicht muss eines von {', '.join(VIEWS)} sein")
        if args.get("groesse") not in (None, "", *VIEW_FIELDS):
            raise AssistantError(f"groesse muss eines von {', '.join(VIEW_FIELDS)} sein")
        if args.get("lauf") is not None and not isinstance(args["lauf"], str):
            raise AssistantError("lauf ist der Name eines Laufs (Text)")
        if args.get("lage_prozent") is not None:
            try:
                ok = 0 <= float(args["lage_prozent"]) <= 100
            except (TypeError, ValueError):
                ok = False
            if not ok:
                raise AssistantError("lage_prozent zwischen 0 und 100")

    def _project(self) -> Path:
        if self.project_dir is None:
            raise AssistantError("Es gibt noch kein Projekt – zuerst „neu“ (Baugruppe zerlegen) aufrufen.")
        return self.project_dir

    def _sim(self, cmd: str, args: list[str]) -> str:
        """``python -m cfd_studio.core.sim_cli cmd args`` ausführen, Ausgabe zeilenweise melden."""
        from cfd_studio.solver.openfoam_manager import NO_WINDOW
        env = dict(os.environ, PYTHONPATH=str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
                   PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        extra = dict(NO_WINDOW) if sys.platform == "win32" else {"start_new_session": True}
        self.on_output(f"▶ {TOOL_LABEL.get(cmd, cmd)}")
        lines = []
        self._proc = subprocess.Popen([self.python, "-m", "cfd_studio.core.sim_cli", cmd, *args], cwd=str(ROOT),
                                      env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                      encoding="utf-8", errors="replace", **extra)
        try:
            for line in self._proc.stdout:
                line = line.rstrip("\n")
                if line.startswith("@@"):
                    self.on_stage(line)              # nur für die Fortschrittsleiste, nicht ans Modell
                    continue
                lines.append(line)
                if "@@" not in line:
                    self.on_output(line)
            rc = self._proc.wait()
        finally:
            self._proc = None
        out = "\n".join(lines)
        if self._cancelled:
            return out + "\nAbgebrochen durch den Nutzer."
        if rc != 0:
            return out + f"\nFehler: Schritt „{cmd}“ endete mit Code {rc}."
        return out


def _args_text(args: dict) -> str:
    shown = {k: v for k, v in (args or {}).items() if v not in (None, "", [], False)}
    return f" ({', '.join(f'{k}={v}' for k, v in shown.items())})" if shown else ""
