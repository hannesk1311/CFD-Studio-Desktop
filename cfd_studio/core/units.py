"""Einheitensystem für die Ergebnisanzeige (wie „Einheiten“ in SolidWorks Flow).

Gerechnet wird immer in SI-Einheiten. Für die Anzeige (Ergebnistabellen,
Kacheln, CSV, PDF) werden Zahlen mit Einheit im fertigen Text umgerechnet:
``convert_text("Δp = 924 Pa")`` → ``"Δp = 9,24 mbar"`` (bei Druck in mbar).
So bleibt jede Stelle, die einen Wert formatiert, unverändert und trotzdem
zeigen alle dieselben Einheiten.

Umgerechnet werden Werte mit diesen Einheiten:
- Druck: Pa, kPa, mbar, bar (nicht Pa/m)
- Temperatur: °C, K (nur absolute Temperaturen mit °C; Differenzen in K bleiben)
- Massenstrom: kg/s, kg/h, g/s
- Volumenstrom: m³/s, m³/h, l/min, l/s
- Wärmestrom: W, kW (nicht W/K, W/m², W/(m²·K))
"""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass

# Einheit → Faktor auf SI (Wert_SI = Wert · Faktor)
PRESSURE = {"Pa": 1.0, "kPa": 1e3, "mbar": 100.0, "bar": 1e5, "psi": 6894.757}
MASS_FLOW = {"kg/s": 1.0, "kg/h": 1 / 3600.0, "g/s": 1e-3, "kg/min": 1 / 60.0}
VOLUME_FLOW = {"m³/s": 1.0, "m³/h": 1 / 3600.0, "l/min": 1 / 60000.0, "l/s": 1e-3}
HEAT = {"W": 1.0, "kW": 1e3}
TEMPERATURE = ("°C", "K")


@dataclass
class UnitSystem:
    pressure: str = "Pa"
    temperature: str = "°C"
    mass_flow: str = "kg/h"
    volume_flow: str = "m³/h"
    heat: str = "auto"                 # auto: W, ab 10 kW in kW

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "UnitSystem":
        d = d or {}
        u = cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})
        if u.pressure not in PRESSURE:
            u.pressure = "Pa"
        if u.temperature not in TEMPERATURE:
            u.temperature = "°C"
        if u.mass_flow not in MASS_FLOW:
            u.mass_flow = "kg/h"
        if u.volume_flow not in VOLUME_FLOW:
            u.volume_flow = "m³/h"
        if u.heat not in (*HEAT, "auto"):
            u.heat = "auto"
        return u

    @property
    def is_default(self) -> bool:
        return self == UnitSystem()


PRESETS = {
    "SI (Pa, °C, kg/s, m³/s, W)": UnitSystem("Pa", "°C", "kg/s", "m³/s", "W"),
    "Technik (mbar, °C, kg/h, m³/h, kW)": UnitSystem("mbar", "°C", "kg/h", "m³/h", "kW"),
    "Standard CFD Studio (Pa, °C, kg/h, m³/h, W/kW)": UnitSystem(),
}

_current = UnitSystem()


def current() -> UnitSystem:
    return _current


def set_current(u: UnitSystem) -> None:
    global _current
    _current = u


# Zahl: optionales Vorzeichen, Dezimalpunkt oder -komma, Exponent
_NUM = r"[+\-−]?\d+(?:[.,]\d+)?(?:[eE][+\-]?\d+)?"
# Zahlengruppe wie „300.0 / 162.4“ oder „60 → 61“ vor der Einheit
_GROUP = rf"(?P<nums>{_NUM}(?:\s*(?:/|→|…)\s*{_NUM})*)"
_UNIT_RE = re.compile(
    _GROUP + r"\s?(?P<unit>m³/s|m³/h|l/min|l/s|kg/s|kg/h|kg/min|g/s|kPa|mbar|bar|Pa|°C|kW|W)"
    r"(?![\w/²³(·])")


def _parse(num: str) -> float:
    return float(num.replace("−", "-").replace(",", "."))


def _fmt(v: float, like: str) -> str:
    """Zahl mit ähnlicher Genauigkeit wie die Vorlage (signifikante Stellen)."""
    if not math.isfinite(v):
        return str(v)
    digits = len(re.sub(r"[^0-9]", "", like.split("e")[0].split("E")[0]).lstrip("0")) or 1
    digits = min(max(digits, 3), 6)
    if v == 0:
        return "0"
    mag = math.floor(math.log10(abs(v)))
    dec = max(0, digits - 1 - mag)
    text = f"{v:.{dec}f}"
    if "," in like and "." not in like:
        text = text.replace(".", ",")
    return text


def _convert(values: list[float], unit: str, u: UnitSystem) -> tuple[list[float], str] | None:
    if unit in PRESSURE:
        if unit == u.pressure:
            return None
        f = PRESSURE[unit] / PRESSURE[u.pressure]
        return [v * f for v in values], u.pressure
    if unit in MASS_FLOW:
        if unit == u.mass_flow:
            return None
        f = MASS_FLOW[unit] / MASS_FLOW[u.mass_flow]
        return [v * f for v in values], u.mass_flow
    if unit in VOLUME_FLOW:
        if unit == u.volume_flow:
            return None
        f = VOLUME_FLOW[unit] / VOLUME_FLOW[u.volume_flow]
        return [v * f for v in values], u.volume_flow
    if unit == "°C":
        if u.temperature == "°C":
            return None
        return [v + 273.15 for v in values], "K"
    if unit in HEAT:
        si = [v * HEAT[unit] for v in values]
        target = u.heat
        if target == "auto":
            target = "kW" if max(abs(v) for v in si) >= 10_000 else "W"
        if target == unit:
            return None
        return [v / HEAT[target] for v in si], target
    return None


def convert_text(text: str, u: UnitSystem | None = None) -> str:
    """Alle Werte mit bekannter Einheit in ``text`` in das Einheitensystem umrechnen."""
    u = u or _current
    if not text or u.is_default:
        return text

    def repl(m: re.Match) -> str:
        nums_text = m.group("nums")
        parts = re.split(r"(\s*(?:/|→|…)\s*)", nums_text)
        nums = parts[0::2]
        seps = parts[1::2]
        try:
            values = [_parse(n) for n in nums]
        except ValueError:
            return m.group(0)
        conv = _convert(values, m.group("unit"), u)
        if conv is None:
            return m.group(0)
        new_vals, new_unit = conv
        out = ""
        for i, (orig, v) in enumerate(zip(nums, new_vals)):
            if m.group("unit") == "°C":          # Temperaturen: gleiche Nachkommastellen, + 273,15 exakt
                dec = len(re.split(r"[.,]", orig)[1]) if re.search(r"[.,]", orig) else 0
                txt = f"{v:.{max(dec, 2)}f}"
                if "," in orig:
                    txt = txt.replace(".", ",")
            else:
                txt = _fmt(v, orig)
            if orig.startswith("+") and v >= 0:
                txt = "+" + txt
            out += txt
            if i < len(seps):
                out += seps[i]
        return f"{out} {new_unit}"

    return _UNIT_RE.sub(repl, text)


def convert_rows(rows, u: UnitSystem | None = None):
    """Tabellenzeilen (Folgen von Texten) umrechnen."""
    return [tuple(convert_text(c, u) if isinstance(c, str) else c for c in r) for r in rows]


__all__ = ["UnitSystem", "PRESETS", "PRESSURE", "MASS_FLOW", "VOLUME_FLOW", "HEAT", "TEMPERATURE", "current",
           "set_current", "convert_text", "convert_rows"]
