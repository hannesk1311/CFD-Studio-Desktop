"""Kurzfassung eines Laufs (für Nutzer und KI-Assistent): Bewertung, Umrechnung Halbmodell, Handrechnung,
Hinweise nach Schwere, Vergleich zum vorigen Lauf, nächster Schritt."""

from __future__ import annotations

from cfd_studio.postprocessing import digest as dg


def _summary(t_gas_out=160.0, t_w_out=60.8, q=285.0, status="converged", balance=0.003, **extra):
    s = {
        "heat_flow": q, "effectiveness": 0.57, "ntu": 0.86, "balance_error": balance,
        "fluids": {
            "abgas": {"kind": "gas", "status": status, "iterations": 400, "inlet_temperature": 300.0,
                      "outlet_temperature": t_gas_out, "heat_flow": -q, "pressure_drop_total": 210.0,
                      "mass_flow": 0.002, "max_velocity": 23.0},
            "wasser": {"kind": "liquid", "status": "converged", "iterations": 300, "inlet_temperature": 60.0,
                       "outlet_temperature": t_w_out, "heat_flow": q, "pressure_drop_total": 3400.0,
                       "mass_flow": 0.098},
        },
        "solids": {"rohr": {"temperature_max": 270.0, "temperature_mean": 70.0},
                   "mantel": {"temperature_max": 65.0, "temperature_mean": 61.0}},
    }
    s.update(extra)
    return s


def _derived(cap_gas=2.06, cap_w=380.0, factor=1.0, **x):
    return {"symmetry_factor": factor, "fluids": {"abgas": {"capacity_rate": cap_gas}, "wasser": {"capacity_rate": cap_w}},
            "solids": {"rohr": {"temperature_mean_volume": 71.0}}, "exchanger": {"kA": 1.8, **x}, "dew": {}}


def test_whole_model_values_and_structure(tmp_path):
    s = _summary(t_gas_out=300 - 285 / 2.06, t_w_out=60 + 285 / 380)
    s["fluids"]["abgas"]["kind"] = "liquid"           # ohne Dichteänderung: keine Druckverlust-Warnung
    text = dg.digest(tmp_path / "lauf1", s, derived=_derived())
    lines = text.splitlines()
    assert lines[0] == "KURZFASSUNG lauf1" and lines[1].startswith("Bewertung: belastbar")
    assert "abgas kühlt von 300.0 auf 161.7 °C ab" in text and "wasser erwärmt sich von 60.0 auf 60.8 °C" in text
    assert "Wärmestrom: 285.0 W" in text and "Δp 210 Pa (Totaldruck)" in text and "7.2 kg/h" in text
    assert "Heißestes Bauteil: rohr 270.0 °C (Mittel 71.0 °C)" in text
    assert "Bilanz: abgegeben 285.0 W, aufgenommen 285.0 W → Abweichung +0.0 % (in Ordnung)" in text
    assert "✓ Energiebilanz" in text and "Nächster Schritt (Vorschlag): Bericht erstellen" in text
    assert "Gegenüber" not in text                       # kein vorheriger Lauf
    s["fluids"]["abgas"]["kind"] = "gas"                # Gas, Dichte ×1,32: Vorbehalt und Vorschlag OpenFOAM
    text = dg.digest(tmp_path / "lauf1", s, derived=_derived())
    assert "Bewertung: mit Vorbehalt (1 Hinweis, siehe unten)" in text and "! Druckverlust abgas" in text
    assert "openfoam=true" in text.splitlines()[-1]


def test_half_model_is_doubled_once(tmp_path):
    s = _summary(t_gas_out=300 - 285 / 2.06, t_w_out=60 + 285 / 380)
    text = dg.digest(tmp_path / "lauf1", s, derived=_derived(factor=2.0, kA_full=3.6))
    assert "Halbmodell" in text.splitlines()[0]
    assert "Wärmestrom: 570.0 W" in text and "14.4 kg/h" in text and "kA 3.6 W/K" in text
    assert "übertragen werden 570.0 W" in text
    # Temperaturen und Druckverluste werden NICHT verdoppelt
    assert "Δp 210 Pa (Totaldruck)" in text and "300.0 → 161.7 °C" in text


def test_imbalance_and_unconverged_flow_are_flagged(tmp_path):
    s = _summary(t_gas_out=296.3, t_w_out=60.06, q=24.3, status="max_iterations", balance=0.68)
    text = dg.digest(tmp_path / "of", s, derived=_derived(cap_gas=2.09, cap_w=411.0))
    assert text.splitlines()[1].startswith("Bewertung: nicht belastbar")
    assert "zu groß – Konvergenz/Netz prüfen" in text
    i_bad, i_warn, i_ok = text.index("✗ Energiebilanz"), text.index("! Konvergenz abgas"), text.index("✓ Konvergenz wasser")
    assert i_bad < i_warn < i_ok                        # nach Schwere geordnet
    assert "„Berechnung fortsetzen“" in text.splitlines()[-1]


def test_heat_sources_and_wall_conditions_enter_the_balance(tmp_path):
    s = _summary(t_gas_out=300 - 278.7 / 2.06, t_w_out=60 + 378.7 / 415, q=378.7,
                 walls=[{"name": "Heizung", "heat_flow": 100.0}])
    text = dg.digest(tmp_path / "h", s, derived=_derived(cap_w=415.0))
    assert "Wandbedingungen 100.0 W" in text and "Abweichung +0.0 % (in Ordnung)" in text
    s = _summary(t_gas_out=300 - 200 / 2.06, t_w_out=60 + 250 / 380, q=250, heat_sources={"rohr": 50.0})
    text = dg.digest(tmp_path / "q", s, derived=_derived())
    assert "+ Wärmequellen 50.0 W" in text and "(in Ordnung)" in text


def test_change_against_previous_run(tmp_path):
    old = _summary(q=285.0, t_gas_out=160.0)
    new = _summary(q=342.0, t_gas_out=150.0)
    text = dg.digest(tmp_path / "lauf2", new, prev=("lauf1", old), derived=_derived())
    line = next(x for x in text.splitlines() if x.startswith("Gegenüber lauf1:"))
    assert "Wärmestrom +20.0 %" in line and "abgas: T aus -10.0 K" in line
    same = dg.digest(tmp_path / "lauf2", old, prev=("lauf1", old), derived=_derived())
    assert "Gegenüber lauf1: keine nennenswerte Änderung" in same


def test_next_step_priorities():
    ok = [("Energiebilanz", "ok", "")]
    assert "Bericht" in dg.next_step({}, ok, {})
    assert "OpenFOAM" in dg.next_step({}, ok + [("Druckverlust abgas", "warn", "Dichte …")], {})
    assert "fortsetzen" in dg.next_step({}, [("Konvergenz a", "warn", "Iterationsgrenze erreicht")], {})
    assert "nicht verwenden" in dg.next_step({"diverged": "abgas"}, ok, {})
    assert "local_meshes" in dg.next_step({}, [("Netz: Kappe", "bad", "Zellen ohne Verbindung")], {})
    cpl = [("Energiebilanz", "bad", ""), ("Kopplung abgas", "warn", "50 % der Wand ohne Festkörper"),
           ("Konvergenz a", "warn", "Iterationsgrenze erreicht")]
    assert "local_meshes" in dg.next_step({"heat_flow": 0.0}, cpl, {})        # Netzfehler vor „fortsetzen“
    dew = {"dew": {"abgas": {"area_below": 0.01}}}
    assert "Kondensation einschalten" in dg.next_step({}, ok, dew)
    assert "Kondensation einschalten" not in dg.next_step({"condensation": {"abgas": {}}}, ok, dew)
    assert dg.verdict([]) == "ok" and dg.verdict([("a", "warn", ""), ("b", "bad", "")]) == "bad"


def test_pressure_drop_names_its_kind(tmp_path):
    f = {"pressure_drop_total": 35.2, "pressure_drop_static": 46.3,
         "variable_density": {"pressure_drop_static": 22.6}}
    assert dg._pressure_drop(f) == ["Δp 22.6 Pa (statisch, mit ρ(T) korrigiert; ohne Korrektur Totaldruck 35.2 Pa)"]
    assert dg._pressure_drop({"pressure_drop_static": 46.3}) == ["Δp 46.3 Pa (statisch)"]
    assert dg._pressure_drop({}) == []


def test_no_heat_transfer_is_said_plainly(tmp_path):
    s = _summary(t_gas_out=300.0, t_w_out=20.0, q=0.0, balance=1.0, unmatched_fluid_area={"abgas": 0.01})
    s["fluids"]["wasser"]["inlet_temperature"] = 20.0
    s.update(effectiveness=-1e-12, ntu=-1e-10)
    text = dg.digest(tmp_path / "leer", s, derived=_derived(kA=-3e-10) | {"fluids": {"abgas": {"area": 0.01}}})
    assert "abgas bleibt bei 300.0 °C" in text and "praktisch keine Wärme übertragen" in text
    assert "ε" not in text and "kA" not in text and "nicht belastbar" in text
    assert "local_meshes" in text.splitlines()[-1]


def test_missing_values_do_not_break(tmp_path):
    s = {"fluids": {"abgas": {"inlet_temperature": 300.0}}, "solids": {}}
    text = dg.digest(tmp_path / "leer", s, derived={"fluids": {}, "solids": {}})
    assert text.startswith("KURZFASSUNG leer") and "Handrechnung" not in text and "Nächster Schritt" in text
