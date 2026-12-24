"""Gerechnete Testfälle prüfen (liest nur Ergebnisdateien, startet nichts).

Aufruf:  python tools/kondensation_test/auswerten.py [--ziel ORDNER]

Abnahme:
    T0  |ΔT_aus| < 0,05 K, ΔQ < 0,1 %, kein Kondensat
    T1  Kondensat gegen 1D-Referenz: (a) h aus dem trockenen Lauf ±5 % (grob) bzw. ±8 % (fein),
        (b) Gnielinski ±25 %; grob gegen fein höchstens 15 %
    T2  Massen-, Wasser- und Energiebilanz und Wärme Gas→Wand gegen Wärme ins Wasser je <= 1 %
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(HERE.parents[1]))

import referenz_1d  # noqa: E402
from cfd_studio.solver import condensation  # noqa: E402

WATER_RHO, WATER_CP = 998.0, 4180.0         # wie im Fall (rhoConst, konstantes c_p)


def outlet_t(case: Path, region: str) -> float:
    """Massenstromgewichtete Austrittstemperatur (°C), letzter geschriebener Wert."""
    rows = []
    for f in sorted((case / "postProcessing" / region / f"{region}_outlet").glob("*/surfaceFieldValue.dat"),
                    key=lambda p: float(p.parent.name)):
        rows += [line.split() for line in f.read_text().splitlines() if line.strip() and not line.startswith("#")]
    return float(rows[-1][1]) - 273.15


def last(case: Path, key: str) -> float:
    balance = condensation.read_balance(case, "gas")
    if not balance:
        raise FileNotFoundError(f"{case.name}: keine Bilanzdatei – Fall noch nicht gerechnet?")
    return float(balance[key][-1])


def check(label: str, value: float, limit: float) -> bool:
    ok = abs(value) <= limit
    print(f"  {'ok  ' if ok else 'NEIN'} {label}: {value:.4g} (Grenze {limit:g})")
    return ok


def t0(root: Path) -> list[bool]:
    on, off = root / "t0_ein", root / "t0_aus"
    case = json.loads((on / "fall.json").read_text(encoding="utf-8"))
    d_on, d_off = case["t_gas"] - outlet_t(on, "gas"), case["t_gas"] - outlet_t(off, "gas")
    print("T0 trocken")
    return [check("ΔT_aus K", d_on - d_off, 0.05), check("ΔQ %", 100 * (d_on / d_off - 1), 0.1),
            check("Kondensat kg/s", last(on, "condensate"), 0.0)]


def t1(root: Path) -> list[bool]:
    out, values = [], {}
    for res, limit in (("w1", 5.0), ("w2", 8.0)):
        wet, dry = root / f"t1{res}_nass", root / f"t1{res}_trocken"
        case = json.loads((wet / "fall.json").read_text(encoding="utf-8"))
        m = last(wet, "condensate")
        values[res] = m
        a = referenz_1d.march(case, dry=referenz_1d.dry_wall(dry))
        b = referenz_1d.march(case)
        print(f"T1 {res}: Kondensat {m * 3600:.4g} kg/h, Referenz (a) {a['condensate_kg_s'] * 3600:.4g}, "
              f"(b) {b['condensate_kg_s'] * 3600:.4g} kg/h")
        out += [check("gegen (a) %", 100 * (m / a["condensate_kg_s"] - 1), limit),
                check("gegen (b) %", 100 * (m / b["condensate_kg_s"] - 1), 25.0),
                check("Wasserbilanz %", 100 * last(wet, "water_error"), 1.0),
                check("Massenbilanz %", 100 * last(wet, "mass_error"), 1.0)]
    out.append(check("grob gegen fein %", 100 * (values["w1"] / values["w2"] - 1), 15.0))
    return out


def t2(root: Path) -> list[bool]:
    out = []
    for name in ("t2a", "t2b", "t2r"):
        case_dir = root / name
        case = json.loads((case_dir / "fall.json").read_text(encoding="utf-8"))
        m_w = WATER_RHO * case["u_water"] * case["h_water"] * case["width"]
        q_water = m_w * WATER_CP * (outlet_t(case_dir, "water") - case["t_water"])
        q_gas = last(case_dir, "q_sens") + last(case_dir, "q_suction") + last(case_dir, "q_latent")
        print(f"{name}: Q Gas→Wand {q_gas:.4g} W, Q ins Wasser {q_water:.4g} W, "
              f"Kondensat {last(case_dir, 'condensate') * 3600:.4g} kg/h")
        out += [check("Q_Wand gegen Q_Wasser %", 100 * (q_gas / q_water - 1), 1.0),
                check("Wasserbilanz %", 100 * last(case_dir, "water_error"), 1.0),
                check("Massenbilanz %", 100 * last(case_dir, "mass_error"), 1.0),
                check("Energiebilanz Gas %", 100 * last(case_dir, "energy_error"), 1.0)]
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ziel", type=Path, default=HERE / "faelle")
    a = ap.parse_args()
    results = []
    for test in (t0, t1, t2):
        try:
            results += test(a.ziel)
        except (FileNotFoundError, ValueError, IndexError, StopIteration) as e:
            print(f"{test.__name__.upper()} nicht auswertbar: {e}")
            results.append(False)
    print(f"{sum(results)} von {len(results)} Prüfungen bestanden")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
