"""Zusätzliche OpenFOAM-Optionen: Turbulenzmodell, Strahlung, dünne Schichten, Function Objects."""

import re
from pathlib import Path

import pytest

from cfd_studio.solver import cht_case as cc


def _setup(**kw):
    f = cc.ChtFluidSetup("fluid1", "abgas", "gas", "a", "b", "mass_flow", 0.002, 300.0)
    w = cc.ChtFluidSetup("fluid2", "wasser", "liquid", "c", "d", "volume_flow", 1e-4, 60.0)
    return cc.ChtSetup([f, w], [cc.ChtSolidSetup("fest_steel", "steel", ["body1", "body2"])], 0.004, **kw)


def _fake_mesh(case: Path, setup: cc.ChtSetup) -> None:
    """Minimale polyMesh/boundary je Fluid: Einlass, Auslass, Wand, gekoppelte Wand."""
    for f in setup.fluids:
        d = case / "constant" / f.name / "polyMesh"
        d.mkdir(parents=True)
        names = [cc._opening_patch(f, f.inlet), cc._opening_patch(f, f.outlet), f"{f.name}_to_fest_steel", "wand"]
        types = ["patch", "patch", "mappedWall", "wall"]
        body = "".join(f"\n    {n}\n    {{\n        type {t};\n    }}\n" for n, t in zip(names, types))
        (d / "boundary").write_text(f"FoamFile\n{{\n}}\n\n{len(names)}\n(\n{body})\n", encoding="utf-8")


@pytest.mark.parametrize("model,fields,absent", [
    ("kOmegaSST", {"k", "omega"}, {"epsilon"}),
    ("kEpsilon", {"k", "epsilon"}, {"omega"}),
    ("realizableKE", {"k", "epsilon"}, {"omega"}),
    ("kOmega", {"k", "omega"}, {"epsilon", "nuTilda"}),
    ("SpalartAllmaras", {"nuTilda", "nut"}, {"k", "omega", "epsilon"}),
    ("LaunderSharmaKE", {"k", "epsilon"}, {"omega", "v2"}),
    ("v2f", {"k", "epsilon", "v2", "f"}, {"omega", "nuTilda"}),
    ("kOmegaSSTLM", {"k", "omega", "ReThetat", "gammaInt"}, {"epsilon", "v2"}),
    ("laminar", set(), {"k", "omega", "epsilon", "nut", "alphat", "nuTilda"}),
])
def test_turbulence_model_files(tmp_path, model, fields, absent):
    setup = _setup(turbulence_model=model)
    _fake_mesh(tmp_path, setup)
    cc.fluid_files(tmp_path, setup.fluids[0], setup)
    zero = tmp_path / "0" / "abgas"
    for name in fields:
        assert (zero / name).exists(), name
    for name in absent:
        assert not (zero / name).exists(), name
    props = (tmp_path / "constant" / "abgas" / "turbulenceProperties").read_text(encoding="utf-8")
    if model == "laminar":
        assert "simulationType laminar" in props
    else:
        assert f"model {model};" in props and "simulationType RAS" in props
    sysd = (tmp_path / "system" / "abgas" / "fvSolution").read_text(encoding="utf-8")
    assert "epsilon" in sysd                         # Lösereinstellungen gelten für alle Modelle


def test_unknown_turbulence_model_is_rejected():
    with pytest.raises(ValueError, match="Turbulenzmodell"):
        cc.turbulence_properties("nichtDa")
    assert cc.ChtSetup.from_dict(_setup().to_dict()).turbulence_model == "kOmegaSST"
    old = _setup().to_dict()
    old.pop("turbulence_model")                       # altes Projekt ohne das Feld
    assert cc.ChtSetup.from_dict(old).turbulence_model == "kOmegaSST"


def test_control_dict_has_total_pressure_and_minmax():
    text = cc._control_dict(_setup())
    assert text.count("type pressure;") == 2 and "result total(p);" in text      # je Fluid
    assert "fields (T p total(p));" in text
    assert "type fieldMinMax;" in text and "fields (U);" in text and "fields (T);" in text


def test_heat_flow_is_default_convergence_goal_for_openfoam_only():
    own = _setup(solver="own").active_goals()
    assert not [g for g in own if g.quantity == "heat_flow"]
    of = _setup(solver="openfoam").active_goals()
    hf = [g for g in of if g.quantity == "heat_flow"]
    assert [g.fluid for g in hf] == ["abgas", "wasser"] and all(g.convergence and g.tolerance == 0.005 for g in hf)
    assert not [g for g in _setup(solver="openfoam", heat_flow_tol=0.0).active_goals() if g.quantity == "heat_flow"]
    mine = [__import__("cfd_studio.solver.goals", fromlist=["x"]).ChtGoal("x", "abgas", "dp_total")]
    assert _setup(solver="openfoam", goals=mine).active_goals() == mine           # eigene Ziele haben Vorrang


def test_openfoam_histories_use_total_pressure(tmp_path):
    from cfd_studio.core.cht_workflow import of_cht_histories

    setup = _setup()
    f = setup.fluids[0]

    def dat(name, header, rows, kind="surfaceFieldValue"):
        d = tmp_path / "postProcessing" / f.name / f"{f.name}_{name}" / "0"
        d.mkdir(parents=True)
        lines = ["# Time\t" + "\t".join(header)] + ["\t".join(str(x) for x in r) for r in rows]
        (d / f"{kind}.dat").write_text("\n".join(lines) + "\n", encoding="utf-8")

    cols = ["weightedAverage(T)", "weightedAverage(p)", "weightedAverage(total(p))"]
    dat("inlet", cols, [(10, 573, 101500, 101800), (20, 573, 101500, 101900)])
    dat("outlet", cols, [(10, 400, 101325, 101330), (20, 400, 101325, 101335)])
    dat("minmax", ["min(U)", "max(U)"], [(10, 0, 31.5), (20, 0, 32.0)], "fieldMinMax")
    h = of_cht_histories(tmp_path, setup)["abgas"]
    assert list(h["dp_static"][1]) == [175.0, 175.0]
    assert list(h["dp_total"][1]) == [470.0, 565.0]                  # Totaldruck, nicht statisch
    assert list(h["v_max"][1]) == [31.5, 32.0]
    assert "v_mean" not in h                                         # ältere Läufe ohne diese Auswertung
    dat("mean", ["volAverage(mag(U))", "volAverage(k)"], [(10, 11.5, 2.0), (20, 12.5, 2.5)], "volFieldValue")
    h = of_cht_histories(tmp_path, setup)["abgas"]
    assert list(h["v_mean"][1]) == [11.5, 12.5] and list(h["k_mean"][1]) == [2.0, 2.5]


def test_control_dict_writes_mean_velocity_goal():
    """„v_mittel“ ist ein Standardziel und blieb mit OpenFOAM ohne Wert."""
    text = cc._control_dict(_setup())
    assert text.count("fields (mag(U) k);") == 2 and text.count("type mag;") == 2
    assert "fields (mag(U));" in cc._control_dict(_setup(turbulence_model="laminar"))      # laminar: kein k


def test_contact_layers_give_series_resistance():
    c = cc.ChtContact("body1", "body2", layers=[{"material": "gasket_graphite", "thickness_mm": 2.0},
                                                  {"conductivity": 0.2, "thickness_mm": 0.1, "material": ""}])
    assert c.resistance == pytest.approx(0.002 / 5.0 + 0.0001 / 0.2)          # Σ Dicke/λ
    assert "2 mm" in c.label() and "λ 0.2" in c.label()
    s = _setup(contacts=[c])
    s2 = cc.ChtSetup.from_dict(s.to_dict())                                    # Speichern und Laden
    assert s2.contacts[0].layers == c.layers and s2.contacts[0].resistance == pytest.approx(c.resistance)
    assert cc.ChtContact("a", "b", 3e-3).layers == []                          # alte Projekte ohne Schichten
    # deutsche Namen und Fehlermeldungen
    assert cc.ChtContact("a", "b", layers=[{"werkstoff": "aluminium", "dicke_mm": 1}]).resistance == pytest.approx(
        0.001 / 209.0)
    for bad in ({"material": "gibtsnicht", "thickness_mm": 1}, {"material": "steel"}, {"material": "steel",
                "thickness_mm": 500}, {"thickness_mm": 1}):
        with pytest.raises(ValueError):
            cc.ChtContact("a", "b", layers=[bad])


def test_contact_layers_in_openfoam_coupling_and_setup_check():
    from cfd_studio.core import sim_cli

    s = _setup(contacts=[cc.ChtContact("body1", "body2", layers=[{"material": "gasket_fiber", "thickness_mm": 1.5}])])
    s.solids = [cc.ChtSolidSetup("a", "steel", ["body1"]), cc.ChtSolidSetup("b", "steel", ["body2"])]
    assert s.contact_resistance("a", "b") == pytest.approx(0.0015 / 0.42)      # geht an beide Löser
    ok = sim_cli.check_setup_change({"contacts": [{"body_a": "body1", "body_b": "body2",
                                                   "layers": [{"material": "gasket_graphite", "thickness_mm": 2}]}]},
                                    {"fluids": []})
    assert ok["contacts"][0]["layers"][0]["thickness_mm"] == 2
    with pytest.raises(SystemExit, match="contacts"):
        sim_cli.check_setup_change({"contacts": [{"body_a": "body1", "body_b": "body2",
                                                  "layers": [{"material": "xx", "thickness_mm": 2}]}]},
                                   {"fluids": []})


@pytest.mark.parametrize("model,gfield", [("P1", "G"), ("fvDOM", "IDefault")])
def test_radiation_files(tmp_path, model, gfield):
    setup = _setup(radiation=model, wall_emissivity=0.6, gas_absorption=0.7)
    _fake_mesh(tmp_path, setup)
    for f in setup.fluids:
        cc.fluid_files(tmp_path, f, setup)
    gas = tmp_path / "constant" / "abgas" / "radiationProperties"
    assert gas.exists() and model in gas.read_text(encoding="utf-8")
    assert "0.7" in gas.read_text(encoding="utf-8")
    assert (tmp_path / "0" / "abgas" / gfield).exists() and (tmp_path / "0" / "abgas" / "qr").exists()
    assert "RadCoupledMixed" in (tmp_path / "0" / "abgas" / "T").read_text(encoding="utf-8")
    # Flüssigkeit strahlt nicht
    assert not (tmp_path / "constant" / "wasser" / "radiationProperties").exists() or \
        "none" in (tmp_path / "constant" / "wasser" / "radiationProperties").read_text(encoding="utf-8")


def test_radiation_off_changes_nothing_and_rejects_unknown(tmp_path):
    setup = _setup()
    _fake_mesh(tmp_path, setup)
    cc.fluid_files(tmp_path, setup.fluids[0], setup)
    assert not (tmp_path / "0" / "abgas" / "qr").exists()
    assert "RadCoupledMixed" not in (tmp_path / "0" / "abgas" / "T").read_text(encoding="utf-8")
    with pytest.raises(ValueError):
        cc.radiation_properties(_setup(radiation="viewFactor"), "abgas", True)
    old = _setup().to_dict()
    old.pop("radiation")
    assert cc.ChtSetup.from_dict(old).radiation == "off"


def test_cell_quality_field_is_read_and_attached(tmp_path):
    import pyvista as pv

    from cfd_studio.core.cht_workflow import read_cell_field
    from cfd_studio.postprocessing.visualization import attach_cell_field

    d = tmp_path / "constant" / "abgas"
    d.mkdir(parents=True)
    (d / "nonOrthoAngle").write_text("FoamFile\n{\n}\ninternalField   nonuniform List<scalar> \n3\n(\n10\n20.5\n3e1\n)\n;\n",
                                    encoding="utf-8")
    assert list(read_cell_field(d / "nonOrthoAngle")) == [10.0, 20.5, 30.0]
    assert read_cell_field(d / "fehlt") is None
    grid = pv.ImageData(dimensions=(3, 2, 2)).cast_to_unstructured_grid()      # 2 Zellen
    assert attach_cell_field({"abgas": grid}, tmp_path, "nonOrthoAngle") == {}  # Zellzahl passt nicht -> ignoriert
    grid3 = pv.ImageData(dimensions=(4, 2, 2)).cast_to_unstructured_grid()     # 3 Zellen
    got = attach_cell_field({"abgas": grid3}, tmp_path, "nonOrthoAngle")
    assert float(got["abgas"].cell_data["nonOrthoAngle"].max()) == 30.0


def test_wall_function_objects_in_control_dict():
    text = cc._control_dict(_setup())
    assert text.count("type wallHeatFlux;") == 3 and text.count("type yPlus;") == 2     # 2 Fluide + 1 Festkörper
    assert "type yPlus;" not in cc._control_dict(_setup(turbulence_model="laminar"))


def test_divergence_is_detected():
    import numpy as np

    from cfd_studio.core.cht_workflow import of_divergence

    ok = {"abgas": {"dp_total": (np.array([10, 20]), np.array([20.0, 21.0])), "t_out": (np.array([10]), np.array([150.0]))}}
    assert of_divergence(ok) is None
    bad = {"abgas": {"dp_total": (np.array([10, 20]), np.array([20.0, -3e29]))}}
    assert "abgas" in of_divergence(bad)
    assert of_divergence({"x": {"t_out": (np.array([1]), np.array([float("nan")]))}})


def test_quality_verdict_levels():
    from cfd_studio.core.cht_workflow import quality_verdict

    good = {"a": {"ok": True, "max_non_ortho": 40, "max_skewness": 1.0}}
    assert quality_verdict(good)[0] == "gut"
    mid = {"a": {"ok": True, "max_non_ortho": 70, "max_skewness": 1.0}}
    assert quality_verdict(mid)[0] == "brauchbar"
    bad = {"a": {"ok": False, "max_non_ortho": 40, "max_skewness": 1.0, "problems": ["negative Volumen"]}}
    word, lines = quality_verdict(bad)
    assert word == "schlecht" and "negative Volumen" in lines[0]
    assert quality_verdict(None)[0] == "ungeprüft"
    assert quality_verdict({**good, "b": {"ok": True, "max_non_ortho": 85, "max_skewness": 1}})[0] == "schlecht"


def test_low_re_models_resolve_the_wall(tmp_path):
    ls = _setup(turbulence_model="LaunderSharmaKE")
    d = tmp_path / "ls"
    d.mkdir()
    _fake_mesh(d, ls)
    cc.fluid_files(d, ls.fluids[0], ls)
    k = (d / "0" / "abgas" / "k").read_text(encoding="utf-8")
    nut = (d / "0" / "abgas" / "nut").read_text(encoding="utf-8")
    assert "fixedValue" in k and "kqRWallFunction" not in k
    assert "nutLowReWallFunction" in nut and "nutUSpaldingWallFunction" not in nut
    sa = _setup(turbulence_model="SpalartAllmaras")
    d = tmp_path / "sa"
    d.mkdir()
    _fake_mesh(d, sa)
    cc.fluid_files(d, sa.fluids[0], sa)
    assert "uniform 0;" in (d / "0" / "abgas" / "nuTilda").read_text(encoding="utf-8")
    sch = (d / "system" / "abgas" / "fvSchemes").read_text(encoding="utf-8")
    assert "div(phi,nuTilda)" in sch and "div(phi,v2)" in sch


def _periodic_mesh(case: Path, setup: cc.ChtSetup, kind: str) -> None:
    for f in setup.fluids[:1]:
        d = case / "constant" / f.name / "polyMesh"
        d.mkdir(parents=True)
        a, b = (cc._opening_patch(f, n) for n in f.periodic_pair)
        names = [a, b, f"{f.name}_to_fest_steel", "wand"]
        types = [kind, kind, "mappedWall", "wall"]
        body = "".join(f"\n    {n}\n    {{\n        type {t};\n    }}\n" for n, t in zip(names, types))
        (d / "boundary").write_text(f"FoamFile\n{{\n}}\n\n{len(names)}\n(\n{body})\n", encoding="utf-8")


@pytest.mark.parametrize("kind", ["cyclic", "cyclicAMI"])
def test_periodic_interface_fields_and_drive(tmp_path, kind):
    setup = _setup()
    f = setup.fluids[0]
    f.periodic_pair = (f.inlet, f.outlet)
    f.periodic_kind, f.periodic_axis = kind, "y"
    _periodic_mesh(tmp_path, setup, kind)
    cc.fluid_files(tmp_path, f, setup)
    a = cc._opening_patch(f, f.inlet)
    for name in ("U", "p", "p_rgh", "T", "k", "omega", "nut"):
        txt = (tmp_path / "0" / f.name / name).read_text(encoding="utf-8")
        assert re.search(rf"{a}\s*\{{\s*type\s+{kind};", txt), name
        assert "flowRateInletVelocity" not in txt
    fvo = (tmp_path / "constant" / f.name / "fvOptions").read_text(encoding="utf-8")
    assert "meanVelocityForce" in fvo and re.search(r"Ubar\s+\(0 \S+ 0\)", fvo)


def test_periodic_createpatch_entries():
    from cfd_studio.core.cht_workflow import _periodic_entries

    txt = _periodic_entries("a", "b", "cyclicAMI")
    assert "neighbourPatch b;" in txt and "neighbourPatch a;" in txt and "faceAreaWeightAMI" in txt
    with pytest.raises(ValueError):
        _periodic_entries("a", "b", "x")


def _abgas_thermo(tmp_path, fuel):
    setup = _setup()
    f = setup.fluids[0]
    f.fuel, f.air_ratio = fuel, 1.0
    _fake_mesh(tmp_path, setup)
    cc.fluid_files(tmp_path, f, setup)
    return (tmp_path / "constant" / "abgas" / "thermophysicalProperties").read_text(encoding="utf-8")


def test_flue_gas_thermo_uses_cantera_polynomials(tmp_path):
    fc = pytest.importorskip("cfd_studio.physics.flue_cantera")
    if not fc.available():
        pytest.skip("Cantera nicht installiert")
    from cfd_studio.physics.combustion import flue_gas

    txt = _abgas_thermo(tmp_path, "natural_gas")
    for part in ("transport polynomial;", "thermo hPolynomial;", "equationOfState perfectGas;",
                 "CpCoeffs<8>", "muCoeffs<8>", "kappaCoeffs<8>", "// Abgas-Stoffwerte: Cantera"):
        assert part in txt, part
    m = re.search(r"CpCoeffs<8>\s*\(([^)]*)\)", txt)
    coeffs = [float(x) for x in m.group(1).split()]
    assert len(coeffs) == 8
    cp_poly = sum(a * 600.0 ** i for i, a in enumerate(coeffs))
    cp_ref = fc.properties(flue_gas("natural_gas", 1.0, cc.P_ATM), 600.0 - 273.15)[0]
    assert cp_poly == pytest.approx(cp_ref, rel=0.01)


def test_gas_without_fuel_keeps_sutherland(tmp_path):
    txt = _abgas_thermo(tmp_path, "")
    assert "transport sutherland;" in txt and "thermo hConst;" in txt
    assert "Coeffs<8>" not in txt


def test_flue_gas_without_cantera_falls_back_to_sutherland(tmp_path, monkeypatch):
    from cfd_studio.physics import flue_cantera as fc

    monkeypatch.setattr(fc, "available", lambda: False)
    txt = _abgas_thermo(tmp_path, "natural_gas")
    assert "transport sutherland;" in txt and "thermo hConst;" in txt
