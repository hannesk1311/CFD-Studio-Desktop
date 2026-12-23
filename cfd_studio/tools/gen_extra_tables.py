"""Ergänzt core/fluid_tables.json um Erdgas-Abgase (Cantera) und Mineralöle (Näherungsformeln) und schreibt
core/solid_tables.json fort. Aufruf im Ordner cfd_studio: ``python -m tools.gen_extra_tables`` (braucht Cantera und CoolProp)."""

from __future__ import annotations

import json
import math
from pathlib import Path

from cfd_studio.physics import flue_cantera
from cfd_studio.physics.combustion import EXHAUST_MEDIA, flue_gas

CORE = Path(__file__).resolve().parent.parent / "core"


def exhaust(lam: float) -> dict:
    g = flue_gas("natural_gas", lam)
    rows = []
    for t in [0, 25] + list(range(50, 1001, 25)):
        cp, k, mu, rho = flue_cantera.properties(g, t)
        rows.append([float(t), round(rho, 5), round(cp, 2), round(k, 6), round(mu, 9)])
    return {"name": f"Abgas Erdgas H (λ = {lam:.1f})".replace(".", ","), "kind": "gas",
            "molar_mass": round(g.molar_mass, 4), "ref_t": 200.0,
            "note": f"CO₂ {g.x_co2:.1%}, H₂O {g.x_h2o:.1%}, O₂ {g.x_o2:.1%}, Rest N₂; "
                    f"Wassertaupunkt {g.dew_point:.0f} °C",
            "source": "Cantera (gri30, mixture-averaged), 1,013 bar", "table": rows}


def oil(name: str, d15: float, p1: tuple, p2: tuple, t_lo: int, t_hi: int, ref: float) -> dict:
    """Mineralöl: ρ linear, c_p und λ nach Cragoe (NBS 1929), ν nach Walther (ASTM D341) durch die
    zwei Datenblattpunkte ``p1``/``p2`` = (°C, mm²/s)."""
    def walther(nu):
        return math.log10(math.log10(nu + 0.7))

    x1, x2 = math.log10(p1[0] + 273.15), math.log10(p2[0] + 273.15)
    b = (walther(p1[1]) - walther(p2[1])) / (x2 - x1)
    a = walther(p1[1]) + b * x1
    d = d15 / 1000.0
    rows = []
    for t in range(t_lo, t_hi + 1, 5):
        rho = d15 - 0.64 * (t - 15)
        nu = 10 ** (10 ** (a - b * math.log10(t + 273.15))) - 0.7          # mm²/s
        cp = (0.403 + 0.00081 * t) / math.sqrt(d) * 4186.8
        k = 0.117 / d * (1 - 0.00054 * t)
        rows.append([float(t), round(rho, 2), round(cp, 1), round(k, 5), round(nu * 1e-6 * rho, 8)])
    return {"name": name, "kind": "liquid", "molar_mass": 28.96, "ref_t": ref,
            "note": "Richtwerte, je nach Produkt", "table": rows,
            "source": "Näherung: c_p/λ nach Cragoe, Viskosität nach Walther (ASTM D341)"}


def extend_hot_oil(entry: dict, fluid: str, t_hi: float = 395.0) -> None:
    """Wärmeträgeröle bis kurz vor die Grenze der CoolProp-Daten (397 °C), unter Druck (20 bar)."""
    from CoolProp.CoolProp import PropsSI

    lo = entry["table"][0][0]
    n = int(round((t_hi - lo) / 5.0)) + 1
    entry["table"] = []
    for i in range(n):
        t = round(lo + (t_hi - lo) * i / (n - 1), 5)
        rho, cp, k, mu = (PropsSI(p, "T", t + 273.15, "P", 20e5, "INCOMP::" + fluid) for p in "DCLV")
        entry["table"].append([t, round(rho, 3), round(cp, 2), round(k, 6), float(f"{mu:.6g}")])


AUSTENITIC = "Formel für austenitischen Stahl nach EN 1993-1-2; bei 20 °C wie Datenblatt Swiss Steel (15 / 500)"


def austenitic() -> list[tuple]:
    return [(t, round(14.6 + 0.0127 * t, 2), round(450 + 0.280 * t - 2.91e-4 * t ** 2 + 1.34e-7 * t ** 3))
            for t in (20, 100, 200, 300, 400, 500, 600, 700, 800, 900, 1000)]


def main() -> None:
    path = CORE / "fluid_tables.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for key, (_fuel, lam) in EXHAUST_MEDIA.items():
        data["fluids"][key] = exhaust(lam)
    # HLP 46: ν 46 mm²/s bei 40 °C (ISO VG 46) und 6,8 bei 100 °C (Datenblattwert)
    data["fluids"]["hydraulic_oil"] = oil("Hydrauliköl HLP 46", 879.0, (40, 46.0), (100, 6.8), -10, 120, 50.0)
    data["fluids"]["diesel"] = oil("Dieselkraftstoff", 835.0, (20, 3.8), (40, 2.6), -10, 100, 20.0)
    data["fluids"]["heating_oil"] = oil("Heizöl EL", 845.0, (20, 5.5), (40, 3.5), 0, 100, 20.0)
    extend_hot_oil(data["fluids"]["thermal_oil"], "TVP1")
    extend_hot_oil(data["fluids"]["silicone_oil"], "S800")
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")

    path = CORE / "solid_tables.json"
    solids = json.loads(path.read_text(encoding="utf-8"))
    al_t, al_cp = (20, 127, 327, 527), (900, 949, 1033, 1146)
    est = "Schätzung, nicht belegt"
    for key, source, rows in (
        ("copper", "Incropera Tab. A.1 (reines Kupfer)",
         [(26.85, 401, 385), (126.85, 393, 397), (326.85, 379, 417), (526.85, 366, 433)]),
        ("aluminium", "Richtwerte 6063-T5 (λ); c_p-Verlauf nach Incropera Tab. A.1 (Al)",
         [(t, k, c) for t, k, c in zip(al_t, (209, 214, 217, 212), al_cp)]),
        ("aluminium_cast", "λ-Verlauf nach Incropera Tab. A.1 (Alloy 195, Guss) auf 150 skaliert, c_p wie Al; "
         "über 327 °C gehalten", [(20, 150, 883), (127, 155, 963), (327, 165, 1047), (527, 165, 1047)]),
        ("brass", "Incropera Tab. A.1 (Messing 70/30); über 327 °C gehalten",
         [(20, 110, 380), (127, 137, 395), (327, 149, 425), (527, 149, 425)]),
        ("cast_iron", "Richtwerte EN-GJL-200 (λ bis 200 °C und mittlere c_p von matmatch.com, darüber nicht belegt)",
         [(20, 50.5, 460), (100, 50, 460), (200, 49, 460), (300, 48, 490), (400, 47, 520), (527, 46, 540)]),
        ("plastic", "PA 6: λ und c_p bei 23 °C (BASF/Netzsch 0,22 … 0,33), Verlauf nicht belegt",
         [(-20, 0.25, 1400), (20, 0.25, 1700), (60, 0.24, 2000), (100, 0.23, 2400), (200, 0.23, 2400)]),
        ("gasket_graphite", "λ: SGL SIGRAFLEX senkrecht zur Fläche (20 °C, als konstant angesetzt); "
         "c_p: Incropera Tab. A.2 (Graphit)",
         [(26.85, 5.0, 709), (126.85, 5.0, 992), (326.85, 5.0, 1406), (526.85, 5.0, 1650)]),
        ("gasket_fiber", "λ und ρ: Datenblatt KLINGERSIL C-4400 (ein Wert); c_p geschätzt",
         [(20, 0.42, 1000), (200, 0.42, 1100), (500, 0.42, 1250)]),
        ("gasket_mica", est + " (zum Vergleich Thermiculite 715: 0,3 W/(m·K))",
         [(20, 0.5, 880), (400, 0.55, 1050), (800, 0.6, 1150)]),
        ("ceramic_fiber", "λ: Morgan Cerablanket 128 kg/m³ (200 … 1000 °C); 20 °C und c_p geschätzt",
         [(20, 0.04, 800), (200, 0.05, 1000), (400, 0.08, 1070), (600, 0.13, 1100), (800, 0.19, 1130),
          (1000, 0.27, 1150)]),
        ("stainless_4404", AUSTENITIC, austenitic()),
        ("stainless_4571", AUSTENITIC, austenitic()),
        ("heat_4828", "Datenblatt Swiss Steel 1.4828: λ bei 20 und 500 °C, darüber gehalten; c_p nur bei 20 °C",
         [(20, 15, 500), (500, 21, 500)]),
        ("heat_4841", "Datenblatt Swiss Steel 1.4841: λ bei 20 und 500 °C, darüber gehalten; c_p nur bei 20 °C",
         [(20, 15, 500), (500, 19, 500)]),
        ("steel_16mo3", "matmatch.com (EN 10222-2 16Mo3); Datenblatt thyssenkrupp 01.2026 nennt bei 20 °C nur 42,5",
         [(20, 52.1, 461), (100, 51.2, 479), (200, 48.7, 499), (300, 45.5, 517), (400, 42.3, 536), (500, 39.1, 558)]),
        ("titanium", "Incropera Tab. A.1 (reines Titan)",
         [(26.85, 21.9, 522), (126.85, 20.4, 551), (326.85, 19.4, 591), (526.85, 19.7, 633)]),
        ("alloy625", "Special Metals, Datenblatt INCONEL 625 (Wiedergabe bei Drittanbietern)",
         [(21, 9.8, 410), (93, 10.8, 427), (204, 12.5, 456), (316, 14.1, 481), (427, 15.7, 511), (538, 17.5, 536),
          (649, 19.0, 565), (760, 20.8, 590), (871, 22.8, 620), (982, 25.2, 645)]),
        ("gasket_mineral_wool", "λ: Datenblatt Rockwool ProRox WM 951 (80 kg/m³, EN 12667); c_p geschätzt",
         [(20, 0.036, 840), (50, 0.039, 840), (100, 0.045, 840), (150, 0.053, 840), (200, 0.062, 840),
          (250, 0.072, 840), (300, 0.084, 840), (350, 0.097, 840), (400, 0.112, 840), (500, 0.146, 840),
          (600, 0.192, 840), (640, 0.213, 840)]),
    ):
        solids[key] = {"source": source, "table": [list(r) for r in rows]}
    path.write_text(json.dumps(solids, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
