"""Fallstudie: mehrere Parameter je Fall, Kreuzprodukt/Liste, Rangfolge, Optimierer (ohne echte Rechnung)."""

import math

import pytest

from cfd_studio.core import cht_cases as cs
from cfd_studio.solver import cht_case as cc


def _setup():
    f = cc.ChtFluidSetup("fluid1", "abgas", "gas", "a", "b", "mass_flow", 0.002, 300.0)
    w = cc.ChtFluidSetup("fluid2", "wasser", "liquid", "c", "d", "volume_flow", 1e-4, 60.0)
    return cc.ChtSetup([f, w], [cc.ChtSolidSetup("fest_steel", "steel", ["body1", "body2"])], 0.004)


def test_overrides_change_several_parameters_without_touching_the_base():
    base = _setup()
    s = cs.apply_overrides(base, {"fluid:abgas:flow_value": 0.004, "fluid:wasser:t_inlet": 80,
                                  "solid:fest_steel:material": "aluminium", "global:turbulence_model": "kEpsilon",
                                  "contact:body1|body2:resistance": 2e-3})
    assert s.fluids[0].flow_value == 0.004 and s.fluids[1].t_inlet == 80
    assert s.solids[0].material == "aluminium" and s.turbulence_model == "kEpsilon"
    assert s.contacts[0].resistance == 2e-3
    assert base.fluids[0].flow_value == 0.002 and not base.contacts and base.turbulence_model == "kOmegaSST"


@pytest.mark.parametrize("case,msg", [
    ({"fluid:luft:t_inlet": 1}, "gibt es nicht"),
    ({"fluid:abgas:name": "x"}, "nicht erlaubt"),
    ({"fluid:abgas:t_inlet": "heiß"}, "keine Zahl"),
    ({"solid:fest_steel:material": "gold"}, "unbekannt"),
    ({"global:radiation": "viewFactor"}, "unbekannt"),
    ({"global:wall_emissivity": 2}, "zwischen"),
    ({"global:cell_size": 1}, "nicht änderbar"),
    ({"quatsch": 1}, "unbekannt"),
    ({"contact:body1|body2:resistance": -1}, "negativ"),
])
def test_invalid_overrides_are_rejected_with_a_reason(case, msg):
    with pytest.raises(cs.CaseError, match=msg):
        cs.apply_overrides(_setup(), case)


def test_grid_and_list_cases_and_validation():
    g = cs.grid_cases({"fluid:abgas:flow_value": [0.001, 0.002, 0.003], "fluid:wasser:t_inlet": [40, 60]})
    assert len(g) == 6 and g[0] == {"fluid:abgas:flow_value": 0.001, "fluid:wasser:t_inlet": 40}
    lst = cs.list_cases({"fluid:abgas:t_inlet": [200, 300], "global:radiation": ["off", "P1"]})
    assert lst == [{"fluid:abgas:t_inlet": 200, "global:radiation": "off"},
                   {"fluid:abgas:t_inlet": 300, "global:radiation": "P1"}]
    with pytest.raises(cs.CaseError):
        cs.list_cases({"a": [1, 2], "b": [1]})
    with pytest.raises(cs.CaseError, match="Fall 2"):
        cs.validate_cases(_setup(), [{"fluid:abgas:t_inlet": 1}, {"fluid:abgas:t_inlet": "x"}])


def _summary(q, dp, tmax=100.0):
    return {"heat_flow": q, "fluids": {"abgas": {"outlet_temperature": 150.0, "pressure_drop_total": dp}},
            "solids": {"s": {"temperature_max": tmax}}}


def test_rank_puts_constraint_violations_last():
    study = cs.CaseStudy([{"a": 1}, {"a": 2}, {"a": 3}])
    sums = [_summary(100, 10), _summary(300, 500), _summary(200, 40)]
    obj = cs.Objective("Wärmestrom [W]", "max", [["abgas: Δp [Pa]", "<=", 50]])
    order = cs.rank(study, sums, obj)
    assert [o[0] for o in order] == [3, 1, 2]                 # Fall 2 hat den höchsten Q, verletzt aber Δp ≤ 50
    assert order[0][2] == 0 and order[-1][2] > 0


def test_optimizer_finds_the_optimum_of_a_unimodal_target():
    calls = []

    def evaluate(x):
        calls.append(x)
        return {"Wärmestrom [W]": 1000 - (x - 0.37) ** 2 * 1e4}

    pts = cs.optimize("x", 0.0, 1.0, cs.Objective("Wärmestrom [W]", "max"), evaluate, n_eval=9)
    assert len(pts) == 9 == len(calls)
    best = max(pts, key=lambda p: p[1]["Wärmestrom [W]"])[0]
    assert abs(best - 0.37) < 0.03
    with pytest.raises(cs.CaseError):
        cs.optimize("x", 1.0, 0.0, cs.Objective(), evaluate)


def test_optimizer_respects_constraints():
    # Q wächst mit x, Δp auch; Grenze Δp ≤ 50 → x ≤ 0.5
    def evaluate(x):
        return {"Wärmestrom [W]": 100 * x, "abgas: Δp [Pa]": 100 * x}

    obj = cs.Objective("Wärmestrom [W]", "max", [["abgas: Δp [Pa]", "<=", 50]])
    pts = cs.optimize("x", 0.0, 1.0, obj, evaluate, n_eval=12)
    ok = [p for p in pts if obj.violation(p[1]) == 0]
    best = max(ok, key=lambda p: p[1]["Wärmestrom [W]"])[0]
    assert 0.4 < best <= 0.5


def test_case_table_has_parameters_and_kpis():
    study = cs.CaseStudy([{"fluid:abgas:t_inlet": 200}, {"fluid:abgas:t_inlet": 300}])
    header, rows = cs.case_table(study, [_summary(100, 10), _summary(150, 12)])
    assert header[:2] == ["Fall", "abgas: t_inlet"] and "Wärmestrom [W]" in header
    assert rows[1][:2] == [2, 300] and math.isclose(rows[1][header.index("Wärmestrom [W]")], 150)


def test_run_cases_with_replaced_runner(tmp_path, monkeypatch):
    from types import SimpleNamespace

    runs = []

    def fake_run_case(base, case, geo, gdir, mdir, project, runner, on_line, n, reuse):
        s = cs.apply_overrides(base, case)
        d = tmp_path / f"run{len(runs)}"
        d.mkdir()
        runs.append(d)
        return d, _summary(s.fluids[0].t_inlet, 10)

    monkeypatch.setattr(cs, "run_case", fake_run_case)
    project = SimpleNamespace(runs_dir=lambda: tmp_path)
    study = cs.CaseStudy(cs.grid_cases({"fluid:abgas:t_inlet": [200, 300]}))
    out = cs.run_cases(study, _setup(), None, tmp_path, tmp_path, project, None)
    assert [out[i]["heat_flow"] for i in out] == [200, 300]
    saved = cs.CaseStudy.load(tmp_path / study.name / cs.CASES_FILE)
    assert saved.runs == ["run0", "run1"] and saved.cases == study.cases


def test_dialog_builds_grid_list_and_optimization_specs():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtWidgets import QApplication

    from cfd_studio.ui.case_study_dialog import CaseStudyDialog, parse_values

    app = QApplication.instance() or QApplication([])
    assert parse_values("1; 2,5 ;3", "zahl") == [1.0, 2.5, 3.0] and parse_values("a; b", "wahl") == ["a", "b"]
    d = CaseStudyDialog(_setup(), ["Wärmestrom [W]"])
    d.table.removeRow(0)
    d.add_row("fluid:abgas:t_inlet", "200; 300")
    d.add_row("global:turbulence_model", "kEpsilon; laminar")
    d.limits.setPlainText("abgas: Δp [Pa] <= 50")
    spec = d.result_spec()
    assert spec["mode"] == "grid" and len(spec["cases"]) == 4
    assert spec["objective"].constraints == [["abgas: Δp [Pa]", "<=", 50.0]]
    d.mode.setCurrentIndex(d.mode.findData("list"))
    assert len(d.result_spec()["cases"]) == 2
    d.mode.setCurrentIndex(d.mode.findData("opt"))
    opt = d.result_spec()
    assert (opt["mode"], opt["key"], opt["lo"], opt["hi"]) == ("opt", "fluid:abgas:t_inlet", 200.0, 300.0)
    d.table.removeRow(0)                                 # nun steht ein Auswahlparameter in der ersten Zeile
    with pytest.raises(ValueError, match="Optimierung"):
        d.result_spec()
    d.deleteLater()


def test_measurements_are_matched_and_judged():
    from cfd_studio.postprocessing.cht_results import (key_quantities, match_quantity, parse_measurements,
                                                      validation_rows)

    summ = _summary(100.0, 20.0, 80.0)
    names = list(key_quantities(summ))
    assert match_quantity("Q", names) == "Wärmestrom [W]"
    assert match_quantity("Wärmeleistung", names) == "Wärmestrom [W]"
    assert match_quantity("dp abgas", names) == "abgas: Δp [Pa]"
    assert match_quantity("Δp Abgas", names) == "abgas: Δp [Pa]"
    assert match_quantity("T aus abgas", names) == "abgas: T aus [°C]"
    assert match_quantity("T_max", names) == "Festkörper T max [°C]"
    assert match_quantity("Quatsch", names) is None
    text = "Größe;Wert;Unsicherheit\nWärmestrom;108,0;5\ndp abgas;30\nT aus abgas; 152 # Thermoelement\nfoo;1\n"
    values, tol, unknown = parse_measurements(text, names)
    assert values == {"Wärmestrom [W]": 108.0, "abgas: Δp [Pa]": 30.0, "abgas: T aus [°C]": 152.0}
    assert tol == {"Wärmestrom [W]": 5.0} and unknown == ["foo"]
    rows = {r["name"]: r for r in validation_rows(summ, {"values": values, "tolerances": tol})}
    assert rows["Wärmestrom [W]"]["verdict"] == "weicht ab"       # 100 gegen 108: -7,4 % > 5/108 (Messunsicherheit)
    assert rows["abgas: T aus [°C]"]["verdict"] == "passt"         # 150 gegen 152: 2 K ≤ 5 K
    assert rows["abgas: Δp [Pa]"]["verdict"] == "weicht ab"        # 20 gegen 30: -33 % > 10 %


def test_load_profile_function_interpolates_and_validates():
    from cfd_studio.core.cht_workflow import load_profile_function

    f = load_profile_function({"abgas": [[0, 0.2, 80], [60, 1.0, 300], [180, 1.0, 300]]}, _setup())
    assert f.duration == 180
    assert f(0)["abgas"] == (0.2, 80.0)
    assert f(30)["abgas"] == pytest.approx((0.6, 190.0))
    assert f(500)["abgas"] == (1.0, 300.0)                      # nach dem letzten Punkt konstant
    assert "wasser" not in f(30)                                # ohne Eintrag bleibt das Fluid unverändert
    for bad, msg in (({"luft": [[0, 1, 1], [1, 1, 1]]}, "gibt es nicht"),
                     ({"abgas": [[0, 1, 1]]}, "mindestens zwei"),
                     ({"abgas": [[0, 1, 1], [0, 1, 2]]}, "aufsteigen"),
                     ({"abgas": [[0, -1, 1], [5, 1, 2]]}, "negativ"),
                     ({"abgas": [[0, "x", 1], [5, 1, 2]]}, "Zeit s")):
        with pytest.raises(ValueError, match=msg):
            load_profile_function(bad, _setup())


def test_transient_solver_changes_boundary_conditions_over_time():
    """Profil wirkt: Flussfaktor und Eintrittstemperatur werden je Zeitschritt gesetzt, Cache wird verworfen."""
    import numpy as np

    from cfd_studio.solver import cht_energy as ce

    seen = []

    class R:                                            # Attrappe: nur das, was das Profil anfasst
        name = "abgas"
        flow_scale = 1.0
        settings = type("S", (), {})()

    import dataclasses

    @dataclasses.dataclass(frozen=True)
    class S:
        inlet_temperature: float = 100.0

    r = R()
    r.settings = S()

    def fake_once(fluids, solids, last, walls, mo, contacts, fouling, transient=None, **kw):
        cache = transient["cache"]
        seen.append((fluids[0].flow_scale, fluids[0].settings.inlet_temperature, "regs" in cache))
        cache["regs"] = 1
        return type("O", (), {"_offsets": [0, 2], "_temp_all": np.array([1.0, 2.0])})()

    old = ce._solve_cht_once
    ce._solve_cht_once = fake_once
    try:
        ce.solve_cht_transient([r], [], np.array([0.0, 0.0]), [10.0, 20.0, 30.0],
                               profile=lambda t: {"abgas": (0.5 if t < 25 else 1.0, 100.0 + t)})
    finally:
        ce._solve_cht_once = old
    assert seen == [(0.5, 110.0, False), (0.5, 120.0, False), (1.0, 130.0, False)]     # Cache nach jeder Änderung leer


def test_compare_table_and_plot_of_two_studies():
    from matplotlib.figure import Figure

    a = cs.CaseStudy([{"fluid:abgas:t_inlet": 200}, {"fluid:abgas:t_inlet": 300}])
    b = cs.CaseStudy([{"fluid:abgas:t_inlet": 250}])
    ea = ("A", a, [_summary(100, 10), _summary(150, 12)])
    eb = ("B", b, [_summary(120, 11)])
    header, rows = cs.compare_table([ea, eb])
    assert header[:3] == ["Studie", "Fall", "Parameter"] and len(rows) == 3
    assert [r[0] for r in rows] == ["A", "A", "B"] and "abgas.t_inlet=250" in rows[2][2]
    fig = Figure()
    cs.plot_compare([ea, eb], fig)
    assert len(fig.axes) >= 2 and len(fig.axes[0].lines) == 2     # je Studie eine Linie
