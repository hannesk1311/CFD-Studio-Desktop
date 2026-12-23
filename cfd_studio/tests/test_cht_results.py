"""Auswertung gekoppelter Wärmetauscher-Rechnungen (Kennwerte ohne Felddateien)."""

import math

import pytest

from cfd_studio.postprocessing import cht_results as cr


def _summary():
    # Gegenstrom: warm 300 → 160 °C, kalt 60 → 60,7 °C, Q = 284 W
    return {
        "fluids": {
            "abgas": {"kind": "gas", "inlet_temperature": 300.0, "outlet_temperature": 160.0, "heat_flow": -284.0,
                      "mass_flow": 0.002, "pressure_drop_total": 210.0, "pressure_drop_static": 220.0,
                      "wall_temperature_mean": 84.0, "wall_temperature_max": 299.0,
                      "heat_transfer_coefficient": 60.0, "nusselt": 30.0, "status": "converged"},
            "wasser": {"kind": "liquid", "inlet_temperature": 60.0, "outlet_temperature": 60.7, "heat_flow": 284.0,
                       "mass_flow": 0.098, "pressure_drop_total": 3380.0, "pressure_drop_static": 3690.0,
                       "wall_temperature_mean": 61.6, "wall_temperature_max": 140.0,
                       "heat_transfer_coefficient": 2700.0, "nusselt": 43.0, "status": "diverged"},
        },
        "solids": {"stahl": {"temperature_min": 60.0, "temperature_max": 273.0, "temperature_mean": 69.0,
                             "n_cells": 10}},
        "interfaces": [
            {"region_a": "abgas", "region_b": "stahl", "heat_flow": -284.0, "area": 0.0313,
             "temperature_mean": 84.0, "htc_fluid": 120.0},
            {"region_a": "wasser", "region_b": "stahl", "heat_flow": 284.0, "area": 0.0811},
        ],
        "heat_flow": 284.0, "hot": "abgas", "cold": "wasser", "balance_error": 0.03,
        "unmatched_fluid_area": {"abgas": 0.01, "wasser": 0.0}, "materials": {"stahl": "Stahl"},
        "wall_time_s": 90.0,
    }


def test_exchanger_metrics(tmp_path):
    s = _summary()
    d = cr.evaluate(tmp_path, s, symmetry=True)
    x = d["exchanger"]
    dtm = cr.lmtd(300.0, 160.0, 60.0, 60.7)
    assert x["lmtd"] == pytest.approx(dtm)
    assert x["kA"] == pytest.approx(284.0 / dtm)
    assert x["kA_full"] == pytest.approx(2 * 284.0 / dtm)
    assert x["k_hot"] == pytest.approx(x["kA"] / 0.0313)
    assert x["k_cold"] == pytest.approx(x["kA"] / 0.0811)
    assert x["heat_flow_full"] == pytest.approx(568.0)
    c_hot = 284.0 / 140.0
    assert x["c_min"] == pytest.approx(c_hot)
    assert x["effectiveness"] == pytest.approx(284.0 / (c_hot * 240.0))
    assert x["ntu"] == pytest.approx(x["kA"] / c_hot)
    r = x["resistances"]
    assert r["hot"] == pytest.approx(1 / (60.0 * 0.0313))
    assert r["hot"] + r["cold"] + r["wall"] == pytest.approx(r["total"])
    assert d["fluids"]["abgas"]["htc_wall_function"] == pytest.approx(120.0)
    notes = " ".join(d["notes"])
    assert "Sieden" in notes            # 140 °C Wand bei 1 bar
    assert "divergiert" in notes
    assert "ohne Festkörper" in notes   # 1 von 4 % der Abgaswand adiabat
    assert "Energiebilanz" in notes


def test_rows_compare_and_csv(tmp_path):
    s = _summary()
    d = cr.evaluate(tmp_path, s, symmetry=False)
    rows = cr.result_rows(s, d)
    sections = {r[0] for r in rows}
    assert {"Fluid abgas", "Wärmeübertragung", "Wärmedurchgang", "Festkörper stahl", "Grenzflächen",
            "Hinweise"} <= sections
    labels = [r[1] for r in rows]
    assert any(lb.startswith("Wärmedurchgangskoeffizient k") for lb in labels)
    assert "Max. Temperatur (Hotspot)" in labels
    header, crow = cr.compare_rows([("a", s, d), ("b", s, d)])
    assert header == ["Größe", "a", "b"]
    assert any(r[0] == "kA" and r[1] == r[2] != "–" for r in crow)
    out = cr.export_csv(tmp_path / "x.csv", rows)
    text = out.read_text(encoding="utf-8-sig")
    assert text.startswith("Abschnitt;Größe;Wert;Bemerkung")
    assert "Wärmedurchgangsvermögen kA" in text


def test_saturation_temperature():
    assert cr.saturation_temperature(101325.0) == pytest.approx(100.0, abs=0.3)
    assert cr.saturation_temperature(3e5) == pytest.approx(133.5, abs=1.0)
    assert cr.saturation_temperature(2e4) == pytest.approx(60.1, abs=0.5)
    assert cr.lmtd(100, 50, 20, 70) == pytest.approx(30.0)
    assert cr.lmtd(100, 50, 60, 70) is None or math.isfinite(cr.lmtd(100, 50, 60, 70))


def test_every_material_has_service_limit():
    from cfd_studio.solver.cht_case import MAX_SERVICE_TEMPERATURE, SOLID_MATERIALS
    from cfd_studio.ui.cht_panel import ChtPanel

    assert set(SOLID_MATERIALS) <= set(MAX_SERVICE_TEMPERATURE)
    assert ChtPanel._rating(100.0, 150.0)[0] == "in Ordnung"
    assert ChtPanel._rating(140.0, 150.0)[0] == "knapp"
    assert ChtPanel._rating(311.0, 150.0)[0].startswith("zu heiß (+161")
