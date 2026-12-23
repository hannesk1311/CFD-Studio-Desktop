"""Gleichungsziele wie in SolidWorks Flow: Formel aus vorhandenen Zielen."""

import math

import numpy as np
import pytest

from cfd_studio.solver import equation_goals as eg
from cfd_studio.solver import goals as gl
from cfd_studio.solver.cht_case import ChtFluidSetup, ChtSetup, ChtSolidSetup


def goal(name, fluid, its, vals, unit="Pa"):
    return {"name": name, "fluid": fluid, "quantity": "dp_total", "label": "x", "unit": unit, "convergence": True,
            "tolerance": 0.01, "iterative": True, "value": float(vals[-1]), "mean": float(np.mean(vals[-3:])),
            "min": min(vals), "max": max(vals), "window": 50, "variation": 0.0, "converged": True,
            "history": [list(its), list(vals)]}


A = goal("Δp_t abgas", "abgas", [1, 2, 3, 4], [10.0, 20.0, 30.0, 40.0])
B = goal("Δp_t wasser", "wasser", [1, 2], [4.0, 5.0])                       # schon fertig: letzter Wert gilt weiter
T = {**A, "name": "T aus", "history": None, "iterative": False, "value": 60.0, "mean": None, "unit": "°C"}


@pytest.mark.parametrize("text, value", [
    ("{Δp_t abgas} - {Δp_t wasser}", 35.0),
    ("2 * ({Δp_t abgas} + 1,5)", 83.0),                                      # Dezimalkomma
    ("sqrt({Δp_t abgas} / 10) ^ 3", 8.0),
    ("max({Δp_t abgas}; {Δp_t wasser}; 100) + min(1; 2)", 101.0),
    ("-ln(e) + log(100) + abs(-3) + sin(pi / 2)", 5.0),
    ("{T aus} + 273,15", 333.15),
])
def test_values(text, value):
    out = eg.results([eg.EquationGoal("G", text, "Pa")], [A, B, T])[0]
    assert out["value"] == pytest.approx(value) and not out["error"]
    assert out["name"] == "G" and out["unit"] == "Pa" and out["convergence"] is False and out["fluid"] == ""


def test_history_follows_the_goals():
    out = eg.results([eg.EquationGoal("D", "{Δp_t abgas} - {Δp_t wasser}")], [A, B])[0]
    assert out["history"] == [[1, 2, 3, 4], [6.0, 15.0, 25.0, 35.0]] and out["iterative"]
    final = eg.results([eg.EquationGoal("D", "{Δp_t abgas} / {T aus}")], [A, T])[0]
    assert final["history"] is None and final["value"] == pytest.approx(40 / 60)       # Endwert ohne Verlauf


def test_equations_may_use_earlier_equations_only():
    a, b = eg.EquationGoal("A", "{Δp_t abgas} * 2"), eg.EquationGoal("B", "{A} + 1")
    assert [r["value"] for r in eg.results([a, b], [A])] == [80.0, 81.0]
    first = eg.results([b, a], [A])[0]
    assert first["value"] is None and "A" in first["error"]


@pytest.mark.parametrize("text, part", [
    ("", "Formel"), ("{gibt es nicht} + 1", "gibt es nicht"), ("{Δp_t abgas} +", "unvollständig"),
    ("__import__('os').system('x')", "nicht erlaubt"), ("(1).__class__", "nicht erlaubt"),
    ("[x for x in (1; 2)]", "nicht erlaubt"), ("{Δp_t abgas} if 1 else 2", "nicht erlaubt"),
    ("open(1)", "open"), ("'a' * 3", "nicht erlaubt"), ("sqrt(1; 2)", "sqrt"), ("9 ** 9 ** 9 ** 9", "zu groß"),
    ("{Δp_t abgas", "Klammer"), ("(" * 400 + "1" + ")" * 400, ""),
])
def test_errors_are_plain_text_and_nothing_runs(text, part):
    msg = eg.check(text, [A, B])
    assert msg and part in msg
    out = eg.results([eg.EquationGoal("G", text)], [A, B])[0]
    assert out["value"] is None and out["error"]


def test_division_by_zero_gives_no_value():
    z = goal("null", "abgas", [1, 2], [0.0, 0.0])
    out = eg.results([eg.EquationGoal("G", "1 / {null}")], [z])[0]
    assert out["value"] is None and "geteilt" in out["error"]
    part = goal("anlauf", "abgas", [1, 2, 3], [0.0, 2.0, 4.0])               # nur der Anfang ist null
    out = eg.results([eg.EquationGoal("G", "1 / {anlauf}")], [part])[0]
    assert out["value"] == 0.25 and out["history"] == [[2, 3], [0.5, 0.25]]


def test_rename_and_names():
    e = eg.EquationGoal("G", "{Δp_t abgas} / {Δp_t wasser}")
    assert eg.names(e.expression) == ["Δp_t abgas", "Δp_t wasser"]
    eg.rename([e], "Δp_t abgas", "Druck {neu}")
    assert e.expression == "{Druck (neu)} / {Δp_t wasser}"                    # geschweifte Klammern sind reserviert


def setup(**kw):
    f = ChtFluidSetup("abgas", "fluid1", "gas", "a", "b")
    return ChtSetup([f], [ChtSolidSetup("fest", ["body1"])], 0.005, **kw)


def test_saved_with_the_setup_and_absent_without():
    s = setup(equation_goals=[eg.EquationGoal("G", "{x} + 1", "W")])
    back = ChtSetup.from_dict(s.to_dict())
    assert back.equation_goals == s.equation_goals
    assert "equation_goals" not in setup().to_dict()                         # ältere Programmstände lesen die Datei


def test_with_equations_replaces_saved_ones():
    old = eg.results([eg.EquationGoal("G", "{Δp_t abgas} * 1")], [A])
    new = eg.with_equations([A] + old, [eg.EquationGoal("G", "{Δp_t abgas} * 3")])
    assert [g["name"] for g in new] == ["Δp_t abgas", "G"] and new[1]["value"] == 120.0
    assert eg.with_equations([A] + old, []) == [A]                           # gelöscht: auch im alten Lauf weg


def test_live_goals_contain_equations(tmp_path):
    from types import SimpleNamespace

    from cfd_studio.postprocessing import live as lv

    text = lv.monitor_text([A] + eg.results([eg.EquationGoal("G", "{Δp_t abgas} * 2")], [A]), None, 5)
    assert text.startswith("Iteration 4") and "G" not in text                # zählt nicht zur Konvergenz
    s = SimpleNamespace(fluids=[], active_goals=lambda: [], equation_goals=[])
    assert lv.live_goals(tmp_path, s) == []


def test_result_table_shows_equation(tmp_path):
    from cfd_studio.postprocessing.cht_results import goal_rows

    rows = goal_rows([A] + eg.results([eg.EquationGoal("G", "{Δp_t abgas} * 2", "Pa"),
                                       eg.EquationGoal("F", "{weg}")], [A]))
    assert rows[1][0] == "Zielgrößen" and rows[1][1] == "G" and rows[1][2] == "50 Pa" and "{Δp_t abgas} * 2" in rows[1][3]
    assert len(rows) == 3 and rows[2][2] == "–" and "weg" in rows[2][3]
    assert math.isfinite(A["value"]) and isinstance(gl.QUANTITIES, dict)
