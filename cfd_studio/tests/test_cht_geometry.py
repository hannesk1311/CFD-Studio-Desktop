"""Baugruppe → Fluidräume, Festkörper, Deckel (gekoppelte Wärmeübertragung)."""

from pathlib import Path

import pytest

pytest.importorskip("gmsh")

from cfd_studio.geometry.cht_geometry import ChtGeometry, analyze_assembly, is_lid  # noqa: E402
from cfd_studio.geometry.test_models import write_cht_test_assembly  # noqa: E402
from cfd_studio.solver.cht_case import default_setup  # noqa: E402


def test_lid_names():
    assert is_lid("DECKEL14") and is_lid("Lid3")
    assert is_lid("Abgaseintritt", 4) and not is_lid("Abgaseintritt Rohteil di =100", 101)


@pytest.mark.parametrize("symmetry", [None, ("x", -1)])
def test_analyze_test_exchanger(tmp_path, symmetry):
    step = write_cht_test_assembly(tmp_path / "wt.step")
    g = analyze_assembly(step, tmp_path / "geo", symmetry=symmetry)
    half = 0.5 if symmetry else 1.0
    vols = sorted(round(f.volume * 1e6 / half, 1) for f in g.fluids)
    assert vols == pytest.approx([94.2, 262.2], abs=0.5)            # Abgas im Rohr, Wasser im Mantel (+ Stutzen)
    names = {o.name for f in g.fluids for o in f.openings}
    assert names == {"DECKEL_ABGAS_EIN", "DECKEL_ABGAS_AUS", "DECKEL_WASSER_EIN", "DECKEL_WASSER_AUS"}
    assert {b.name for b in g.bodies} == {"Innenrohr", "Mantel"}
    assert all(b.point is not None for b in g.bodies)
    assert any("__body" in n or n.startswith("body") for n in g.patches)
    assert any(n.endswith("__symmetrie") for n in g.patches) == bool(symmetry)
    assert (tmp_path / "geo" / "regions.stl").stat().st_size > 1000
    again = ChtGeometry.load(tmp_path / "geo")
    assert again.symmetry == (tuple(symmetry) if symmetry else None)
    setup = default_setup(again)
    kinds = {f.name: f.kind for f in setup.fluids}
    assert kinds == {"abgas": "gas", "wasser": "liquid"}
    gas = next(f for f in setup.fluids if f.kind == "gas")
    assert gas.inlet == "DECKEL_ABGAS_EIN" and gas.outlet == "DECKEL_ABGAS_AUS"


def test_stage_plan_and_progress_estimate():
    from cfd_studio.geometry.cht_geometry import parse_stage, stage_message, stage_plan
    from cfd_studio.ui.cht_panel import StageProgress, format_remaining

    plan = stage_plan(3700, 20)
    assert plan["read"][0] == 0.0 and abs(plan["points"][1] - 1.0) < 1e-9
    assert plan["fragment"][2] > 300                       # Zerlegung dominiert
    st = parse_stage(stage_message(*plan["fragment"], "Zerlegung"))
    assert st is not None and st[3] == "Zerlegung"
    assert parse_stage("normale Zeile") is None
    pr = StageProgress()
    pr.start_stage(st, now=0.0)
    f_half, rest_half, _ = pr.state(now=st[2] / 2)
    assert st[0] < f_half < st[1]
    total = sum(v[2] for v in plan.values())
    assert abs(rest_half - (total - st[2] / 2)) < 0.05 * total
    # Stufe dauert länger als geschätzt: Anteil bleibt unter dem Stufenende, Restzeit > 0
    f_late, rest_late, _ = pr.state(now=st[2] * 3)
    assert f_late < st[1] and rest_late > 0
    assert format_remaining(5) == "gleich fertig" and "min" in format_remaining(600)


def test_assembly_ports(tmp_path):
    from cfd_studio.geometry.cht_geometry import assembly_ports
    from cfd_studio.geometry.test_models import write_cht_test_assembly

    step = write_cht_test_assembly(tmp_path / "wt.step")
    ports = assembly_ports(step)
    assert "DECKEL_ABGAS_EIN" in ports and "DECKEL_ABGAS_AUS" in ports
    example = Path(__file__).resolve().parents[1] / "examples" / "bogen_90grad_DN50.step"
    assert assembly_ports(example) == []
