"""Erzeugt cfd_studio/core/fluid_tables.json: temperaturabhängige Stoffwerte der eingebauten Medien.

Quelle: CoolProp 8.1.0 (MIT-Lizenz, coolprop.org). Reinstoffe: Fundamentalzustandsgleichungen mit
Transportkorrelationen aus der Fachliteratur (Wasser: IAPWS-95/IAPWS-2008, Luft: Lemmon et al. 2000,
Kältemittel/Kohlenwasserstoffe: Lemmon, Span, Huber u. a.). Sole, Glykol-Wasser, Meerwasser und Wärmeträgeröle:
CoolProp „INCOMP“ (Melinder, Ind. Pract. Liquids; MIT-Meerwasser; Herstellerdaten Therminol/Syltherm).

Aufruf (einmalig, nicht zur Laufzeit des Programms): pip install coolprop && python tools/gen_fluid_tables.py
Flüssigkeiten: Druck = max(1,01325 bar, 1,02 · Sättigungsdruck) – also flüssig, kein Sieden.
Gase: 1,01325 bar (die Dichte rechnet das Programm später mit dem idealen Gas bei dem tatsächlichen Druck).
Tabelle je Zeile: Temperatur [°C], Dichte [kg/m³], c_p [J/(kg·K)], λ [W/(m·K)], μ [Pa·s].
"""
import json
import math
from pathlib import Path

import CoolProp
import CoolProp.CoolProp as CP

P_ATM = 101325.0
K = 273.15

# key: (Anzeigename, Art, CoolProp-Name, T_min °C, T_max °C, Schrittweite K, Bezugstemperatur °C, Hinweis)
LIQUIDS = {
    "water_hot": ("Wasser, flüssig (IAPWS-95)", "Water", 1.0, 180.0, 5.0, 60.0, "ab 100 °C unter Druck"),
    "ethanol": ("Ethanol", "Ethanol", -50.0, 150.0, 5.0, 20.0, "flüssig, Druck ≥ Sättigungsdruck"),
    "methanol": ("Methanol", "Methanol", -50.0, 130.0, 5.0, 20.0, "flüssig, Druck ≥ Sättigungsdruck"),
    "ammonia_liquid": ("Ammoniak, flüssig", "Ammonia", -60.0, 80.0, 5.0, 20.0, "unter Sättigungsdruck (bis ca. 40 bar)"),
    "r134a_liquid": ("Kältemittel R134a, flüssig", "R134a", -40.0, 90.0, 5.0, 20.0, "unter Sättigungsdruck (bis ca. 32 bar)"),
}
INCOMP = {
    "glycol30": ("Wasser-Ethylenglykol 30 %", "INCOMP::MEG-30%", -10.0, 100.0, "Massenanteil; Frostschutz bis ca. −15 °C"),
    "ethylenglycol40": ("Wasser-Ethylenglykol 40 %", "INCOMP::MEG-40%", -20.0, 100.0, "Massenanteil; Frostschutz bis ca. −24 °C"),
    "glycol50": ("Wasser-Ethylenglykol 50 %", "INCOMP::MEG-50%", -30.0, 100.0, "Massenanteil; Frostschutz bis ca. −35 °C"),
    "propylenglycol30": ("Wasser-Propylenglykol 30 %", "INCOMP::MPG-30%", -10.0, 100.0, "Massenanteil"),
    "sole_nacl20": ("Sole NaCl 20 %", "INCOMP::MNA-20%", -15.0, 40.0, "Massenanteil; Gefrierpunkt ca. −16 °C"),
    "seawater": ("Meerwasser 35 g/kg", "INCOMP::MITSW-3.5%", 1.0, 100.0, "Salzgehalt 3,5 % (MIT-Meerwasserkorrelation)"),
    "glycerin40": ("Wasser-Glycerin 40 %", "INCOMP::MGL-40%", -5.0, 40.0, "Massenanteil"),
    "thermal_oil": ("Wärmeträgeröl Therminol VP-1", "INCOMP::TVP1", 15.0, 350.0, "Diphenyl/Diphenyloxid, bis 400 °C"),
    "silicone_oil": ("Silikonöl Syltherm 800", "INCOMP::S800", -40.0, 300.0, "Polydimethylsiloxan, −40 … 400 °C"),
}
# key: (Name, CoolProp, Molmasse g/mol, T_min °C, T_max °C, Schritt, Bezugstemperatur, Hinweis)
GASES = {
    "air_1000": ("Luft bis 1000 °C", "Air", 28.9586, -50.0, 1000.0, 10.0, 20.0, "trocken, 1,01325 bar"),
    "hydrogen": ("Wasserstoff", "Hydrogen", 2.016, -100.0, 700.0, 10.0, 20.0, ""),
    "helium": ("Helium", "Helium", 4.0026, -100.0, 1000.0, 10.0, 20.0, ""),
    "oxygen": ("Sauerstoff", "Oxygen", 31.999, -100.0, 1000.0, 10.0, 20.0, ""),
    "argon": ("Argon", "Argon", 39.948, -100.0, 1000.0, 10.0, 20.0, ""),
    "nitrogen": ("Stickstoff", "Nitrogen", 28.0134, -100.0, 1000.0, 10.0, 20.0, ""),
    "co2": ("Kohlendioxid", "CarbonDioxide", 44.0095, -50.0, 1000.0, 10.0, 100.0, ""),
    "methane": ("Methan (Erdgas-Näherung)", "Methane", 16.043, -100.0, 350.0, 10.0, 20.0, "Erdgas je nach Zusammensetzung"),
    "propane": ("Propan", "Propane", 44.0956, -35.0, 370.0, 10.0, 20.0, ""),
    "ammonia_gas": ("Ammoniak, gasförmig", "Ammonia", 17.0305, -25.0, 450.0, 10.0, 20.0, ""),
    "steam150": ("Wasserdampf (überhitzt, 1 bar)", "Water", 18.0153, 101.0, 1000.0, 10.0, 150.0, "ohne Kondensation"),
    "r134a_gas": ("Kältemittel R134a, Dampf", "R134a", 102.032, -20.0, 180.0, 10.0, 20.0, ""),
}


def _r(x: float) -> float:
    return float(f"{x:.6g}")


def _grid(lo: float, hi: float, step: float) -> list[float]:
    n = max(int(math.ceil((hi - lo) / step - 1e-9)), 1)
    return [lo + (hi - lo) * i / n for i in range(n + 1)]


def _row(t: float, fluid: str, p) -> list[float]:
    tk = t + K
    pp = p(tk) if callable(p) else p
    return [_r(t)] + [_r(CP.PropsSI(x, "T", tk, "P", pp, fluid)) for x in "DCLV"]


def build() -> dict:
    out: dict = {"_quelle": f"CoolProp {CoolProp.__version__} (coolprop.org, MIT-Lizenz)", "fluids": {}}
    for key, (name, fl, lo, hi, step, ref, note) in LIQUIDS.items():
        def p(tk, fl=fl):
            return max(P_ATM, 1.02 * CP.PropsSI("P", "T", tk, "Q", 0, fl)) if tk < CP.PropsSI("Tcrit", fl) - 5 else 1e7
        tab = [_row(t, fl, p) for t in _grid(lo, hi, step)]
        out["fluids"][key] = {"name": name, "kind": "liquid", "molar_mass": CP.PropsSI("molar_mass", fl) * 1e3,
                              "ref_t": ref, "note": note, "table": tab}
    for key, (name, fl, lo, hi, note) in INCOMP.items():
        tmin = CP.PropsSI("Tmin", "P", P_ATM, "T", 300.0, fl) - K
        tmax = CP.PropsSI("Tmax", "P", P_ATM, "T", 300.0, fl) - K
        lo, hi = max(lo, tmin + 0.01), min(hi, tmax - 0.01)
        tab = [_row(t, fl, 2.0e6) for t in _grid(lo, hi, 5.0)]   # Eigenschaften druckunabhängig; Druck nur ≥ Sättigung
        out["fluids"][key] = {"name": name, "kind": "liquid", "molar_mass": 28.96, "ref_t": min(max(60.0, lo), hi),
                              "note": note, "table": tab}
    for key, (name, fl, mm, lo, hi, step, ref, note) in GASES.items():
        lo = max(lo, CP.PropsSI("Tmin", fl) - K + 0.5)
        hi = min(hi, CP.PropsSI("Tmax", fl) - K - 0.5)
        tab = [_row(t, fl, P_ATM) for t in _grid(lo, hi, step)]
        out["fluids"][key] = {"name": name, "kind": "gas", "molar_mass": mm, "ref_t": min(max(ref, lo), hi),
                              "note": note, "table": tab}
    return out


if __name__ == "__main__":
    data = build()
    target = Path(__file__).resolve().parents[1] / "cfd_studio" / "core" / "fluid_tables.json"
    target.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(target, target.stat().st_size // 1024, "kB,", len(data["fluids"]), "Stoffe")
