"""OpenFOAM ohne den eigenen Löser: Startwerte, schnellere Temperaturen, Energiebilanz vor dem Ende."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from cfd_studio.core import cht_study
from cfd_studio.core import cht_workflow as cw
from cfd_studio.solver import cht_case as cc
from cfd_studio.tests.test_simulations import _geo


@pytest.fixture
def setup():
    s = cc.default_setup(_geo())
    s.solver = "openfoam"
    return s


def test_start_temperatures_are_estimated_per_region(setup):
    gas, water = (next(f for f in setup.fluids if (f.kind == "gas") is g) for g in (True, False))
    gas.t_inlet, water.t_inlet = 300.0, 60.0
    t = cw.estimated_start_temperatures(setup)
    assert t[gas.name] == pytest.approx(228.0) and t[water.name] == 60.0
    assert all(t[s.name] == 60.0 for s in setup.solids)
    water.kind = "gas"                                     # Gas/Gas: jedes ein Stück zum anderen, Wand dazwischen
    t = cw.estimated_start_temperatures(setup)
    assert t[water.name] == pytest.approx(132.0) and t[setup.solids[0].name] == pytest.approx(180.0)


def test_prerun_solves_only_the_flow(setup, tmp_path, monkeypatch):
    seen = {}

    def run_cht(*_a, **k):
        seen.update(k)
        return {"fluids": {f.name: {"status": st, "density": 1.0} for f, st in zip(setup.fluids, status)}}

    monkeypatch.setattr(cw, "run_cht", run_cht)
    for f in setup.fluids:
        (tmp_path / "startwerte" / f.name).mkdir(parents=True)
    status = ["converged", "diverged"]
    start = cw.openfoam_start_values(None, None, setup, None, tmp_path, None, None, 1, None)
    assert seen["flows_only"] is True and start == tmp_path / "startwerte"
    assert (start / setup.fluids[0].name).exists() and not (start / setup.fluids[1].name).exists()
    status = ["diverged", "diverged"]
    assert cw.openfoam_start_values(None, None, setup, None, tmp_path, None, None, 1, None) is None
    setup.condensation, status = True, ["converged", "converged"]      # auch mit Kondensation nur die Strömung
    seen.clear()
    cw.openfoam_start_values(None, None, setup, None, tmp_path, None, None, 1, None)
    assert seen["flows_only"] is True


@pytest.mark.parametrize("gravity, value", [("", "0.95"), ("-z", "0.7")])
def test_only_the_energy_equation_gets_faster(setup, tmp_path, gravity, value):
    setup.gravity = gravity
    name = setup.fluids[0].name
    path = tmp_path / "system" / name / "fvSolution"
    path.parent.mkdir(parents=True)
    path.write_text(cc.fluid_numerics(name, "")["fvSolution"], encoding="utf-8")
    assert cc.speed_up_energy(tmp_path, setup) == [name]
    text = path.read_text(encoding="utf-8")
    assert f"        h {value};" in text and f"        e {value};" in text
    assert "        U 0.3;" in text and "h 1e-6;" in text              # Strömung und Abbruchgrenze unverändert


def test_balance_compares_wall_and_openings(setup, tmp_path):
    a, b = setup.fluids[0].name, setup.fluids[1].name

    def write(name, folder, values):
        d = tmp_path / "postProcessing" / name / f"{name}_whf" / folder
        d.mkdir(parents=True, exist_ok=True)
        (d / "wallHeatFlux.dat").write_text("# Time patch min max integral\n" + "".join(
            f"{it}\t{p}\t0\t1\t{q}\n" for it, p, q in values), encoding="utf-8")

    write(a, "0", [(10, "w1", -900.0)])
    write(a, "100", [(110, "w1", -500.0), (120, "w1", -200.0), (120, "w2", -80.0)])       # letzter Stand zählt
    write(b, "0", [(120, "w1", 280.0)])

    def hist(qa, qb):
        return {n: {"heat_flow": (np.array([120]), np.array([q]))} for n, q in ((a, qa), (b, qb))}

    assert cw.heat_balance_error(tmp_path, setup, hist(-281.0, 283.0)) == pytest.approx(3 / 283)
    assert cw.heat_balance_error(tmp_path, setup, hist(-296.0, 994.0)) > 0.7
    solid = setup.solids[0].name                           # Stahl nimmt noch 40 W auf: nicht fertig
    write(solid, "0", [(120, "innen", 290.0), (120, "aussen", -250.0)])
    assert cw.heat_balance_error(tmp_path, setup, hist(-281.0, 283.0)) == pytest.approx(40 / 283)
    assert cw.heat_balance_error(tmp_path, setup, hist(-999.0, 283.0), [a]) == pytest.approx(40 / 283)   # Gas kondensiert
    setup.radiation = "P1"
    assert cw.heat_balance_error(tmp_path, setup, hist(-296.0, 994.0)) is None


@pytest.mark.parametrize("solver", ["openfoam", "own"])
def test_parameter_study_uses_the_chosen_solver(setup, tmp_path, monkeypatch, solver):
    used = []
    monkeypatch.setattr(cht_study.time, "sleep", lambda _s: None)
    monkeypatch.setattr(cw, "openfoam_start_values", lambda *a: a[-1])
    monkeypatch.setattr(cw, "run_cht_openfoam", lambda *a, **k: used.append("openfoam") or {})
    monkeypatch.setattr(cw, "run_cht", lambda *a, **k: used.append("own") or {})
    setup.solver = solver
    project = SimpleNamespace(runs_dir=lambda: tmp_path, new_run_dir=lambda: tmp_path / f"run-{len(used)}")
    study = cht_study.ChtStudy(setup.fluids[0].name, next(iter(cht_study.PARAMETERS)), [1.0, 2.0])
    cht_study.run_study(study, setup, None, None, None, project, None)
    assert used == [solver] * 2
