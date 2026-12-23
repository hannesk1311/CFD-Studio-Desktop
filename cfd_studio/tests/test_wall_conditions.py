"""Wand-Randbedingungen an Außenflächen (Baugruppe mit Fluiden und Festkörpern)."""

import numpy as np
import pytest

from cfd_studio.solver.cht_case import SIGMA, ChtSetup, ChtWallCondition, external_wall_bc
from cfd_studio.solver.cht_energy import _outer_surface_temperature, _wall_coefficients


def test_outer_htc_and_layers():
    w = ChtWallCondition("w", ["body1__aussen"], "convection", htc=10.0, ambient=20.0, emissivity=0.9)
    a, b = 80 + 273.15, 20 + 273.15
    assert float(w.outer_htc(80.0)) == pytest.approx(10.0 + 0.9 * SIGMA * (a * a + b * b) * (a + b))
    nat = ChtWallCondition("n", [], "convection", natural=True, length=0.5)
    h = float(nat.outer_htc(70.0))
    assert 3.0 < h < 6.0                     # freie Konvektion Luft, 50 K: einige W/(m²·K)
    assert nat.iterative and not ChtWallCondition("x", []).iterative
    ins = ChtWallCondition("d", [], "convection", ins_thickness=0.03, ins_conductivity=0.04, contact_resistance=0.01)
    assert ins.series_resistance() == pytest.approx(0.76)


def test_wall_coefficients_series_and_flux():
    area = np.array([0.01, 0.02])
    r_in = np.array([0.001, 0.001])
    w = ChtWallCondition("w", [], "convection", htc=10.0, ambient=20.0, ins_thickness=0.02, ins_conductivity=0.04)
    h_out = w.outer_htc(np.full(2, 30.0))
    g, t_ref = _wall_coefficients(w, area, r_in, h_out)
    assert g == pytest.approx(area / (0.001 + 0.5 + 0.1))
    assert np.all(t_ref == 20.0)
    # äußere Oberfläche zwischen Körper und Umgebung
    ts = _outer_surface_temperature(w, np.full(2, 80.0), area, r_in, h_out, g)
    assert np.all((ts > 20.0) & (ts < 80.0))
    g, q = _wall_coefficients(ChtWallCondition("q", [], "heat_flow", heat_flow=30.0), area, r_in, None)
    assert g is None and q.sum() == pytest.approx(30.0) and q[1] == pytest.approx(20.0)
    g, q = _wall_coefficients(ChtWallCondition("f", [], "heat_flux", heat_flux=1000.0), area, r_in, None)
    assert g is None and q == pytest.approx([10.0, 20.0])
    g, t = _wall_coefficients(ChtWallCondition("t", [], "temperature", temperature=50.0), area, r_in, None)
    assert g == pytest.approx(area / 0.001) and np.all(t == 50.0)
    g, _ = _wall_coefficients(ChtWallCondition("a", [], "adiabatic"), area, r_in, None)
    assert np.all(g == 0.0)


def test_setup_roundtrip_and_openfoam_bc():
    w1 = ChtWallCondition("Mantel", ["body2__aussen"], "convection", htc=8.0, emissivity=0.8, ins_thickness=0.02)
    w2 = ChtWallCondition("Flansch", ["body2__aussen", "body3__aussen"], "temperature", temperature=40.0)
    s = ChtSetup([], [], 0.004, walls=[w1, w2])
    s2 = ChtSetup.from_dict(s.to_dict())
    assert [w.name for w in s2.walls] == ["Mantel", "Flansch"]
    assert s2.wall_for("body2__aussen").name == "Flansch"            # spätere Zuweisung gilt
    assert s2.wall_for("body9__aussen") is None
    assert ChtSetup.from_dict({k: v for k, v in s.to_dict().items() if k != "walls"}).walls == []
    bc = external_wall_bc(w1, 350.0, "solidThermo", 80.0)
    assert "externalWallHeatFluxTemperature" in bc and "mode coefficient" in bc
    assert "emissivity 0.8" in bc and "thicknessLayers (0.02)" in bc and "Ta constant 293.15" in bc
    assert "fixedValue" in external_wall_bc(w2, 350.0, "solidThermo", 80.0)
    assert "mode power" in external_wall_bc(ChtWallCondition("q", [], "heat_flow", heat_flow=5.0), 350.0,
                                            "solidThermo", 80.0)


def test_contact_groups_and_resistance(tmp_path):
    from cfd_studio.geometry.cht_geometry import Body, ChtGeometry
    from cfd_studio.solver import cht_case as cc

    bodies = [Body(f"body{i}", n, 1e-5, (0, 0, 0, 1, 1, 1), (0.5, 0.5, 0.5))
              for i, n in ((1, "Flansch Eintritt"), (2, "Dichtung"), (3, "Rohr"), (4, "Mantel"))]
    geo = ChtGeometry("x.step", [], bodies, [], [], 0.0,
                      {"body1__body2": 2e-3, "body2__body3": 1e-3, "body3__body4": 5e-3, "body1__aussen": 0.1},
                      (0, 0, 0, 1, 1, 1))
    pairs = cc.contact_pairs(geo)
    assert [(a, b) for a, b, _ in pairs] == [("body3", "body4"), ("body1", "body2"), ("body2", "body3")]
    mats = {"body1": "steel", "body2": "gasket_fiber", "body3": "steel", "body4": "steel"}
    contacts = [cc.ChtContact("body1", "body2", 1e-3), cc.ChtContact("body3", "body4", 0.0)]
    solids = cc.solid_groups(geo, mats, contacts)
    by = {s.name: (s.material, s.bodies) for s in solids}
    # Flansch und Dichtung eigene Bereiche, Rohr und Mantel (R = 0) bleiben im Stahlbereich
    assert by["fest_steel"] == ("steel", ["body3", "body4"])
    assert by["fest_flansch_eintritt"] == ("steel", ["body1"])
    assert by["fest_dichtung"] == ("gasket_fiber", ["body2"])
    setup = cc.ChtSetup([], solids, 0.004, contacts=contacts)
    assert setup.contact_resistance("fest_flansch_eintritt", "fest_dichtung") == pytest.approx(1e-3)
    assert setup.contact_resistance("fest_dichtung", "fest_steel") == 0.0
    s2 = cc.ChtSetup.from_dict(setup.to_dict())
    assert s2.contacts == contacts
    assert cc.ChtContact("a", "b", 5e-4).label() == "Metall/Metall verschraubt, trocken"


def test_pipe_insulation_is_a_cylindrical_shell():
    kw = dict(htc=8.0, ins_thickness=0.05, ins_conductivity=0.06)
    flat = ChtWallCondition("f", [], "convection", **kw)
    pipe = ChtWallCondition("p", [], "convection", ins_diameter=0.1, **kw)
    assert flat.area_ratio() == 1.0 and pipe.area_ratio() == pytest.approx(2.0)
    # je m² Rohroberfläche: R = r1 ln(r2/r1)/λ + r1/(r2 h)
    exact = 0.05 * np.log(2.0) / 0.06 + 0.5 / 8.0
    area, r_in = np.array([0.02]), np.array([0.0])
    h_out = pipe.outer_htc(np.full(1, 30.0))
    g, _ = _wall_coefficients(pipe, area, r_in, h_out)
    assert g == pytest.approx(area / exact)
    ts = _outer_surface_temperature(pipe, np.full(1, 120.0), area, r_in, h_out, g)
    assert ts == pytest.approx(20.0 + 100.0 / exact / (2.0 * 8.0))
    assert pipe.outer_surface_temperature(120.0) == pytest.approx(float(ts[0]), abs=0.02)

    bc = external_wall_bc(pipe, 373.15, "solidThermo", 120.0)
    thickness = float(bc.split("thicknessLayers (")[1].split(")")[0])
    assert thickness == pytest.approx(0.05 * np.log(2.0)) and "h constant 16;" in bc
    # Strahlung steckt beim Rohr in h und wird OpenFOAM nicht noch einmal übergeben
    rad = ChtWallCondition("r", [], "convection", ins_diameter=0.1, emissivity=0.9, natural=True, **{
        k: v for k, v in kw.items() if k != "htc"})
    assert "emissivity" not in external_wall_bc(rad, 373.15, "solidThermo", 120.0)

    s = ChtSetup([], [], 0.004, walls=[flat, pipe])
    d = s.to_dict()
    assert "ins_diameter" not in d["walls"][0]
    assert [w.ins_diameter for w in ChtSetup.from_dict(d).walls] == [0.0, 0.1]
