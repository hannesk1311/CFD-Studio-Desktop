"""A2: Varianten (Läufe aus verschiedenen Projekten) vergleichen."""

import json

import pytest

from cfd_studio.core import cht_project as cp
from cfd_studio.core import variants as va


def _project(tmp_path, name, q, t_gas, dp, t_solid, runs=1, half=False):
    p = cp.create(tmp_path, name)
    for i in range(runs):
        d = p.runs_dir() / f"run-{i}"
        d.mkdir(parents=True)
        s = {"heat_flow": q + i, "wall_time_s": 600.0,
             "fluids": {"abgas": {"kind": "gas", "outlet_temperature": t_gas, "pressure_drop_total": dp,
                                  "pressure_drop_static": dp}},
             "solids": {"alu": {"temperature_max": t_solid}}}
        (d / "cht_ergebnis.json").write_text(json.dumps(s))
        p.runs.append(d.name)
    if half:
        p.geometry_dir().mkdir(parents=True, exist_ok=True)
        (p.geometry_dir() / "cht_geometry.json").write_text(json.dumps(
            {"step": "x", "fluids": [], "bodies": [], "lids": [], "ignored": [], "excluded_volume": 0.0,
             "patches": {}, "bounds": [0, 0, 0, 1, 1, 1], "symmetry": ["x", -1]}))
    p.save()
    return p


def test_compare_two_geometries(tmp_path):
    a = _project(tmp_path, "WT_24_Rippen", 7200.0, 90.0, 270.0, 165.0)
    b = _project(tmp_path, "WT_30_Rippen", 7488.0, 85.0, 310.0, 160.0, runs=2)
    assert va.completed_runs(b.path) == ["run-1", "run-0"]           # neuester zuerst
    items = [va.load_variant(a.path), va.load_variant(b.path, "run-0")]
    rows = {r["name"]: r for r in va.compare(items)}
    q = rows["Wärmestrom [W]"]
    assert q["deltas"][0] == pytest.approx(4.0) and q["verdicts"][0] == "besser"
    t = rows["abgas: T aus [°C]"]
    assert t["unit"] == "K" and t["deltas"][0] == pytest.approx(-5.0)
    dp = rows["abgas: Δp [Pa]"]
    assert dp["deltas"][0] == pytest.approx(100 * 40 / 270) and dp["verdicts"][0] == "schlechter"
    assert rows["Festkörper T max [°C]"]["verdicts"][0] == "besser"
    header, table = va.table(items, va.compare(items))
    assert header[1].startswith("WT_24_Rippen") and "(+4.0 %, besser)" in table[0][2]
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.figure import Figure
    fig = Figure()
    va.plot(items, va.compare(items), fig)
    assert fig.axes


def test_half_and_full_model_normalized(tmp_path):
    half = _project(tmp_path, "halb", 3600.0, 90.0, 270.0, 165.0, half=True)
    full = _project(tmp_path, "voll", 7200.0, 90.0, 270.0, 165.0)
    items = [va.load_variant(half.path), va.load_variant(full.path)]
    assert items[0].half and not items[1].half
    rows = {r["name"]: r for r in va.compare(items)}
    assert rows["Wärmestrom [W]"]["values"][0] == pytest.approx(7200.0)
    assert rows["Wärmestrom [W]"]["deltas"][0] == pytest.approx(0.0)


def test_transient_runs_skipped(tmp_path):
    a = _project(tmp_path, "a", 1.0, 1.0, 1.0, 1.0, runs=2)
    (a.runs_dir() / "run-1" / "stoerfall.txt").write_text("x")
    assert va.load_variant(a.path).run == "run-0"
