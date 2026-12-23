"""Kurzfassung eines CHT-Laufs für Menschen und den KI-Assistenten.

Die ausführliche Ergebnistabelle (``result_rows``) hat 50–80 Zeilen. Kleine lokale Sprachmodelle fassen das
unzuverlässig zusammen (falsche Zeile, Halbmodell vergessen, Warnung übersehen). Diese Kurzfassung ordnet
deshalb im Programm: Bewertung, Kernaussage, wenige Kennzahlen (Halbmodell schon aufs ganze Modell
umgerechnet), Handrechnung Q = ṁ·c_p·ΔT, Hinweise nach Schwere, Änderung zum vorigen Lauf und ein
Vorschlag für den nächsten Schritt. Das Modell muss die Zahlen nur noch wiedergeben, nicht suchen.
"""

from __future__ import annotations

from pathlib import Path

from cfd_studio.postprocessing.cht_results import _ok, evaluate, key_quantities, quality_checks

LEVEL_MARK = {"ok": "✓", "warn": "!", "bad": "✗"}
VERDICT = {"ok": "belastbar", "warn": "mit Vorbehalt", "bad": "nicht belastbar"}


def _f(v: float, digits: int = 1) -> str:
    return f"{v:.{digits}f}"


def _power(w: float) -> str:
    return f"{w / 1000:.2f} kW" if abs(w) >= 1000 else f"{w:.1f} W"


def _pressure_drop(f: dict) -> list[str]:
    """Druckverlust mit Angabe, welcher es ist (Totaldruck, bzw. beim Gas mit ρ(T) korrigiert)."""
    vd = f.get("variable_density") or {}
    tot, stat = f.get("pressure_drop_total"), f.get("pressure_drop_static")
    if _ok(vd.get("pressure_drop_static")):
        extra = f"; ohne Korrektur Totaldruck {tot:.4g} Pa" if _ok(tot) else ""
        return [f"Δp {vd['pressure_drop_static']:.4g} Pa (statisch, mit ρ(T) korrigiert{extra})"]
    if _ok(tot):
        return [f"Δp {tot:.4g} Pa (Totaldruck)"]
    if _ok(stat):
        return [f"Δp {stat:.4g} Pa (statisch)"]
    return []


def verdict(checks: list[tuple[str, str, str]]) -> str:
    """Gesamtstufe aus den Einzelprüfungen: schlechteste Stufe gewinnt."""
    levels = {c[1] for c in checks}
    return "bad" if "bad" in levels else "warn" if "warn" in levels else "ok"


def next_step(summary: dict, checks: list[tuple[str, str, str]], derived: dict) -> str:
    """Ein konkreter Vorschlag, abgeleitet aus der schwersten Auffälligkeit."""
    names = " ".join(c[0] + " " + c[2] for c in checks if c[1] != "ok")
    if summary.get("diverged") or "divergiert" in names:
        return "Netz feiner oder Durchfluss prüfen und neu rechnen – das Ergebnis nicht verwenden."
    if "Netz:" in names and any(c[1] == "bad" and c[0].startswith("Netz:") for c in checks):
        return "Dünne Wände feiner vernetzen (local_meshes) und neu vernetzen."
    q = summary.get("heat_flow")
    coupling = [c for c in checks if c[0].startswith("Kopplung") and c[1] != "ok"]
    if coupling and (not _ok(q) or abs(q) < 1e-3 or any(c[1] == "bad" for c in checks)):
        return ("Netz prüfen: Teile der Wand haben keinen Festkörper (meist hat ein dünnes Bauteil keine Zellen "
                "bekommen) – dünne Teile über local_meshes feiner vernetzen, neu vernetzen und rechnen.")
    if "Iterationsgrenze" in names:
        return "„Berechnung fortsetzen“ (mehr Iterationen), bis die Zielgrößen stabil sind."
    if "Energiebilanz" in names:
        return "Netz feiner (Energiebilanz über 2 %), dann neu rechnen."
    if any(c[0].startswith("Druckverlust") and c[1] != "ok" for c in checks):
        return ("Für einen verbindlichen Gas-Druckverlust mit OpenFOAM gegenrechnen (rechnen mit openfoam=true); "
                "Wärmestrom und Temperaturen sind davon kaum betroffen.")
    if any(dd.get("area_below", 0) > 0 for dd in (derived.get("dew") or {}).values()) \
            and not summary.get("condensation"):
        return "Kondensation einschalten und neu rechnen – Leistung ist sonst zu klein."
    return "Bericht erstellen oder eine Variante rechnen (eine Größe ändern) und mit „vergleich“ gegenüberstellen."


def _enthalpy(f: dict, fd: dict) -> tuple[float, float, float] | None:
    """(ṁ·c_p, ΔT, ṁ·c_p·ΔT) eines Fluids aus Ein- und Austrittstemperatur."""
    c, ti, to = fd.get("capacity_rate"), f.get("inlet_temperature"), f.get("outlet_temperature")
    if not all(_ok(v) for v in (c, ti, to)):
        return None
    return c, to - ti, c * (to - ti)


def hand_check(summary: dict, derived: dict, factor: float = 1.0) -> list[str]:
    """Handrechnung Q = ṁ·c_p·ΔT je Fluid und Bilanz: abgegeben (warm) = aufgenommen (kalt) + Wärmequellen.
    Die Abweichung zeigt, ob die Energie erhalten ist (nicht auskonvergiert, Wärmeverlust nach außen …)."""
    fluids = summary.get("fluids") or {}
    lines, gave, took = [], 0.0, 0.0
    for n, f in fluids.items():
        e = _enthalpy(f, (derived.get("fluids") or {}).get(n, {}))
        if e is None:
            continue
        c, dt, q = e
        lines.append(f"{n}: ṁ·c_p·ΔT = {c * factor:.3g} W/K · {abs(dt):.1f} K = {_power(abs(q) * factor)} "
                     + ("abgegeben" if q < 0 else "aufgenommen"))
        if q < 0:
            gave -= q
        else:
            took += q
    src = sum(v for v in (summary.get("heat_sources") or {}).values() if _ok(v))
    walls = sum(w.get("heat_flow", 0.0) for w in summary.get("walls") or [] if _ok(w.get("heat_flow")))
    if gave > 0 and took > 0:
        ref = max(gave + src + max(walls, 0.0), took)          # Wandbedingung + = in das Gerät
        diff = (took - gave - src - walls) / ref * 100
        extra = (f" + Wärmequellen {_power(src * factor)}" if src else "") \
            + (f", Wandbedingungen {_power(walls * factor)}" if walls else "")
        lines.append(f"Bilanz: abgegeben {_power(gave * factor)}{extra}, aufgenommen {_power(took * factor)} → "
                     f"Abweichung {round(diff, 1) + 0.0:+.1f} %" + (" (in Ordnung)" if abs(diff) <= 2 else
                                                     " (zu groß – Konvergenz/Netz prüfen)"))
    return lines


def _changes(summary: dict, prev: dict, half: bool) -> list[str]:
    """Relative bzw. absolute Änderung der Kenngrößen gegenüber dem vorigen Lauf."""
    now, old = key_quantities(summary), key_quantities(prev)
    out = []
    for k, v in now.items():
        if k not in old:
            continue
        o = old[k]
        if "°C" in k:
            if abs(v - o) >= 0.05:
                out.append(f"{k.replace(' [°C]', '')} {v - o:+.1f} K")
        elif o:
            rel = (v - o) / abs(o) * 100
            if abs(rel) >= 0.1:
                out.append(f"{k.split(' [')[0]} {rel:+.1f} %")
    return out


def digest(run_dir: Path, summary: dict, symmetry: bool = False, prev: tuple[str, dict] | None = None,
           derived: dict | None = None) -> str:
    """Kurzfassung als Text (deutsch, ca. 15–30 Zeilen). ``prev``: (Name, Zusammenfassung) des vorigen Laufs."""
    run_dir = Path(run_dir)
    d = derived if derived is not None else evaluate(run_dir, summary, symmetry=symmetry)
    factor = d.get("symmetry_factor", 2.0 if symmetry else 1.0)
    checks = quality_checks(summary, d)
    level = verdict(checks)
    fluids = summary.get("fluids") or {}
    x = d.get("exchanger") or {}
    lines = [f"KURZFASSUNG {run_dir.name}" + (" (Halbmodell – Leistungen und Massenströme hier schon fürs ganze "
                                               "Modell)" if factor != 1 else "")]
    n_bad = sum(c[1] != "ok" for c in checks)
    lines.append(f"Bewertung: {VERDICT[level]}" + (f" ({n_bad} Hinweis{'e' if n_bad != 1 else ''}, siehe unten)"
                                                   if n_bad else " (alle Prüfungen in Ordnung)"))

    # Kernaussage in einem Satz
    parts = []
    for n, f in fluids.items():
        ti, to = f.get("inlet_temperature"), f.get("outlet_temperature")
        if _ok(ti) and _ok(to):
            if abs(to - ti) < 0.05:
                parts.append(f"{n} bleibt bei {_f(ti)} °C")
            else:
                parts.append(f"{n} kühlt von {_f(ti)} auf {_f(to)} °C ab" if to < ti
                             else f"{n} erwärmt sich von {_f(ti)} auf {_f(to)} °C")
    q = summary.get("heat_flow")
    core = "; ".join(parts)
    if _ok(q):
        core += (f"; übertragen werden {_power(abs(q) * factor)}" if abs(q) >= 1e-3
                 else "; es wird praktisch keine Wärme übertragen")
    if core:
        lines.append("Kernaussage: " + core + ".")

    lines.append("Kennzahlen:")
    if _ok(q):
        lines.append(f"  Wärmestrom: {_power(abs(q) * factor)}")
    for n, f in fluids.items():
        bits = []
        if _ok(f.get("inlet_temperature")) and _ok(f.get("outlet_temperature")):
            bits.append(f"{_f(f['inlet_temperature'])} → {_f(f['outlet_temperature'])} °C")
        bits += _pressure_drop(f)
        if _ok(f.get("mass_flow")):
            bits.append(f"{f['mass_flow'] * 3600 * factor:.4g} kg/h")
        if _ok(f.get("max_velocity")):
            bits.append(f"v max {f['max_velocity']:.3g} m/s")
        if bits:
            lines.append(f"  {n}: " + ", ".join(bits))
    ex = []
    for key, label, fmt in (("effectiveness", "ε", "{:.3f}"), ("ntu", "NTU", "{:.3g}")):
        v = x.get(key, summary.get(key))
        if _ok(v) and v > 1e-6:
            ex.append(f"{label} {fmt.format(v)}")
    ka = x.get("kA_full", x.get("kA"))
    if _ok(ka) and ka > 1e-9:
        ex.append(f"kA {ka:.3g} W/K")
    if ex:
        lines.append("  Wärmeübertragung: " + ", ".join(ex))
    solids = summary.get("solids") or {}
    hot = max(((n, s) for n, s in solids.items() if _ok(s.get("temperature_max"))),
              key=lambda t: t[1]["temperature_max"], default=None)
    if hot:
        sd = (d.get("solids") or {}).get(hot[0], {})
        mean = sd.get("temperature_mean_volume", hot[1].get("temperature_mean"))
        lines.append(f"  Heißestes Bauteil: {hot[0]} {_f(hot[1]['temperature_max'])} °C"
                     + (f" (Mittel {_f(mean)} °C)" if _ok(mean) else ""))
    res = x.get("resistances") or {}
    if _ok(res.get("total")) and res["total"] > 0:
        share = {"warme Seite": res.get("hot", 0), "kalte Seite": res.get("cold", 0), "Wand": res.get("wall", 0)}
        side, r = max(share.items(), key=lambda t: t[1])
        lines.append(f"  Größter Wärmewiderstand: {side} ({r / res['total'] * 100:.0f} %)"
                     + (" – hier lohnt Verbesserung am meisten" if r / res["total"] > 0.5 else ""))
    for n, c in (summary.get("condensation") or {}).items():
        lines.append(f"  Kondensat {n}: {c['condensate_kg_h'] * factor:.3g} kg/h, "
                     f"Kondensationswärme {_power(c['latent_heat'] * factor)}")

    checks_hand = hand_check(summary, d, factor)
    if checks_hand:
        lines.append("Handrechnung (Plausibilität):")
        lines += ["  " + h for h in checks_hand]

    lines.append("Prüfungen:")
    order = {"bad": 0, "warn": 1, "ok": 2}
    for name, lv, note in sorted(checks, key=lambda c: order.get(c[1], 3)):
        lines.append(f"  {LEVEL_MARK.get(lv, '?')} {name}: {note}")
    for name, dd in (d.get("dew") or {}).items():
        if dd.get("area_below", 0) > 0:
            lines.append(f"  ! Taupunkt {name}: {dd['fraction_below'] * 100:.0f} % der Wand unter "
                         f"{dd['dew_point']:.0f} °C – Kondensat")

    if prev is not None:
        ch = _changes(summary, prev[1], factor != 1)
        lines.append(f"Gegenüber {prev[0]}: " + (", ".join(ch) if ch else "keine nennenswerte Änderung"))

    lines.append("Nächster Schritt (Vorschlag): " + next_step(summary, checks, d))
    return "\n".join(lines)


__all__ = ["digest", "verdict", "next_step", "hand_check", "VERDICT"]
