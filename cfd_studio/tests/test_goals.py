"""Zielgrößen (Goals): Function Objects, Verläufe lesen, Konvergenz."""

import numpy as np

from cfd_studio.solver import goals as gl


def _write(folder, start, header, rows):
    d = folder / str(start)
    d.mkdir(parents=True, exist_ok=True)
    lines = ["# Region type : patch inlet", "# Time " + "\t".join(header)]
    lines += ["\t".join(f"{x:g}" for x in r) for r in rows]
    (d / "surfaceFieldValue.dat").write_text("\n".join(lines) + "\n")


def test_function_objects_text():
    cd = "FoamFile {}\napplication simpleFoam;\nendTime 100;\n"
    out = gl.add_to_control_dict(cd)
    assert out.count("functions") == 1 and "goal_inlet_flow" in out and "volAverage" in out
    assert gl.add_to_control_dict(out).count("\nfunctions") == 1        # zweimal anhängen: ersetzt


def test_histories_and_convergence(tmp_path):
    pp = tmp_path / "postProcessing"
    its = np.arange(1, 401)
    p_in = 300 + 50 * np.exp(-its / 40.0)            # klingt ab → konvergiert
    _write(pp / "goal_inlet", 0, ["areaAverage(p)", "areaAverage(total(p))"],
           np.column_stack([its, p_in, p_in + 20]))
    _write(pp / "goal_outlet", 0, ["areaAverage(p)", "areaAverage(total(p))"],
           np.column_stack([its, np.zeros_like(p_in), np.full_like(p_in, 5.0)]))
    _write(pp / "goal_outlet_flow", 0, ["sum(phi)"], np.column_stack([its, np.full_like(p_in, 1e-3)]))
    # Fortsetzen: zweiter Ordner ab 400 überschreibt/verlängert
    _write(pp / "goal_volume", 0, ["volAverage(mag(U))", "volAverage(k)"],
           np.column_stack([its[:200], 5 + np.sin(its[:200]), np.ones(200)]))
    _write(pp / "goal_volume", 200, ["volAverage(mag(U))", "volAverage(k)"],
           np.column_stack([its[200:], np.full(200, 5.0), np.ones(200)]))
    h = gl.histories(tmp_path, density=0.7, inlet_area=None, outlet_area=1e-4)
    assert abs(h["dp_total"][1][-1] - 0.7 * (p_in[-1] + 20 - 5)) < 1e-2
    assert h["v_out"][1][-1] == 10.0 and h["flow_out"][1][-1] == 3.6
    assert len(h["v_mean"][0]) == 400 and h["v_mean"][1][-1] == 5.0
    goals = [gl.ChtGoal("dp", "abgas", "dp_total", tolerance=0.01), gl.ChtGoal("v", "abgas", "v_mean"),
             gl.ChtGoal("T", "abgas", "t_out")]
    ok, state = gl.evaluate(goals, h)
    assert ok and state["dp"]["converged"] and "T" not in state
    # stark schwankende Größe verhindert die Konvergenz
    h["v_mean"] = (its.astype(float), 5 + np.sin(its))
    ok, state = gl.evaluate(goals, h)
    assert not ok and not state["v"]["converged"]
    # nur beobachtete Größen bestimmen die Konvergenz nicht
    goals[1].convergence = False
    assert gl.evaluate(goals, h)[0]


def test_total_pressure_mass_weighted(tmp_path):
    """Neue Läufe: Δp_t massenstromgewichtet wie die Ergebnistabelle; alte nur flächengemittelt."""
    pp = tmp_path / "postProcessing"
    its = np.arange(1, 11)
    _write(pp / "goal_inlet", 0, ["areaAverage(p)", "areaAverage(total(p))"],
           np.column_stack([its, np.full(10, 70.0), np.full(10, 160.0)]))
    _write(pp / "goal_outlet", 0, ["areaAverage(p)", "areaAverage(total(p))"],
           np.column_stack([its, np.zeros(10), np.full(10, 96.0)]))
    assert abs(gl.histories(tmp_path, density=1.0)["dp_total"][1][-1] - 64.0) < 1e-9
    _write(pp / "goal_inlet_pt", 0, ["weightedAverage(total(p))"], np.column_stack([its, np.full(10, 160.5)]))
    _write(pp / "goal_outlet_pt", 0, ["weightedAverage(total(p))"], np.column_stack([its, np.full(10, 107.0)]))
    h = gl.histories(tmp_path, density=0.5)
    assert abs(h["dp_total"][1][-1] - 0.5 * 53.5) < 1e-9
    assert abs(h["p_total_in"][1][-1] - 0.5 * 160.5) < 1e-9
    assert abs(h["dp_static"][1][-1] - 35.0) < 1e-9                 # statisch bleibt flächengemittelt
    assert "weightField     phi" in gl.function_objects()


def test_setup_goals_roundtrip():
    from cfd_studio.solver.cht_case import ChtFluidSetup, ChtSetup

    f = ChtFluidSetup("fluid1", "abgas", "gas", "a", "b")
    s = ChtSetup([f], [], 0.004, solver="own")      # CFD-Studio-Löser: ohne Wärmestrom-Ziel
    assert [g.quantity for g in s.active_goals()] == ["dp_total", "v_mean"]
    s.goals = [gl.ChtGoal("Vmax", "abgas", "v_max", tolerance=0.02)]
    s2 = ChtSetup.from_dict(s.to_dict())
    assert s2.active_goals()[0].name == "Vmax" and s2.goals[0].tolerance == 0.02


def test_mean_criterion_oscillation_vs_drift():
    """Schwingung um festen Mittelwert gilt als konvergiert, Drift und starke Schwingung nicht."""
    its = np.arange(1, 401, dtype=float)
    rng = np.random.default_rng(0)
    goal = [gl.ChtGoal("dp", "f", "dp_total", tolerance=0.01)]
    # ±1,5 % Rauschen um 465 Pa (wie Wasser im Rohr-in-Rohr-Lauf): Spannweite > 1 %, Mittel stabil
    osc = 465 * (1 + 0.015 * np.sin(its * 0.9) + 0.003 * rng.standard_normal(len(its)))
    ok, st = gl.evaluate(goal, {"dp_total": (its, osc)})
    assert st["dp"]["variation"] > 0.01 and st["dp"]["mean_variation"] < 0.01
    assert ok and st["dp"]["criterion"] == "Mittelwert"
    # gleiche Schwingung mit Drift 3 % im Fenster: nicht konvergiert
    drift = osc * (1 + 0.0004 * (its - its[0]))
    assert not gl.evaluate(goal, {"dp_total": (its, drift)})[0]
    # starke Schwingung ±5 % (Spannweite > 5 × Toleranz): nicht konvergiert, obwohl Mittel stabil
    wild = 465 * (1 + 0.05 * np.sin(its * 0.9))
    assert not gl.evaluate(goal, {"dp_total": (its, wild)})[0]
    # ruhiger Verlauf: klassisches Kriterium
    calm = 465 * (1 + 0.001 * np.sin(its))
    ok, st = gl.evaluate(goal, {"dp_total": (its, calm)})
    assert ok and st["dp"]["criterion"] == "Schwankung"
    # summarize gibt die neuen Felder weiter
    row = gl.summarize(goal, {"dp_total": (its, osc)})[0]
    assert row["criterion"] == "Mittelwert" and row["mean_variation"] is not None
