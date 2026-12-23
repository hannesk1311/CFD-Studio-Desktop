"""Abgas-Stoffwerte mit Cantera: Vergleich mit Luft, Bereich bis 1000 °C, Rückfall ohne Cantera."""
import pytest

pytest.importorskip("cantera")

from cfd_studio.core.cht_workflow import fluid_properties, property_function  # noqa: E402
from cfd_studio.physics import flue_cantera as fc  # noqa: E402
from cfd_studio.physics.combustion import FlueGas, flue_cp, flue_cp_table, flue_gas  # noqa: E402
from cfd_studio.physics.materials import air  # noqa: E402
from cfd_studio.solver.cht_case import ChtFluidSetup  # noqa: E402

DRY_AIR = FlueGas(x_h2o=0.0, x_co2=0.0, x_o2=0.2095, x_so2=0.0, molar_mass=28.96, dew_point=float("-inf"))


def _fluid(**kw) -> ChtFluidSetup:
    base = dict(key="fluid1", name="abgas", kind="gas", inlet="a", outlet="b", flow_kind="mass_flow",
                flow_value=0.05, t_inlet=320.0, p_outlet=101325.0, fuel="natural_gas", air_ratio=1.0)
    base.update(kw)
    return ChtFluidSetup(**base)


def test_trockene_luft_stimmt_mit_dem_luftmodell_ueberein():
    for t in (20.0, 150.0, 300.0):
        cp, lam, mu, rho = fc.properties(DRY_AIR, t)
        a = air(t)
        assert cp == pytest.approx(a.cp, rel=0.03), t
        assert lam == pytest.approx(a.conductivity, rel=0.04), t
        assert mu == pytest.approx(a.dynamic_viscosity, rel=0.04), t
        assert rho == pytest.approx(a.density, rel=0.02), t


def test_erdgas_abgas_bis_1000_grad():
    g = flue_gas("natural_gas", 1.0)
    prev = None
    for t in (-50, 20, 320, 627, 800, 1000):
        cp, lam, mu, rho = fc.properties(g, t)
        assert 1000 < cp < 1500 and 0.015 < lam < 0.11 and 1e-5 < mu < 5.5e-5 and 0.2 < rho < 1.6
        if prev:
            assert cp > prev[0] and lam > prev[1] and mu > prev[2]     # alles steigt mit der Temperatur
        prev = (cp, lam, mu)
    assert fc.properties(g, 1500.0) == fc.properties(g, 1000.0)       # darüber festgehalten
    # oberhalb der Tabelle (627 °C) ist c_p jetzt nicht mehr eingefroren: Tabelle 6 % zu niedrig bei 900 °C
    assert flue_cp(900.0, g) > 1.04 * flue_cp_table(900.0, g)


def test_feuchtes_abgas_hat_hoehere_waermekapazitaet_und_leitfaehigkeit():
    trocken = FlueGas(0.0, 0.0, 0.0, 0.0, 28.0, float("-inf"))
    nass = flue_gas("natural_gas", 1.0)
    c1, k1, m1, _ = fc.properties(trocken, 200.0)
    c2, k2, m2, _ = fc.properties(nass, 200.0)
    assert c2 > c1 and k2 > k1


def test_property_function_reicht_bis_1000_grad():
    props = property_function(_fluid())
    cp, lam, mu = props(900.0)
    g = flue_gas("natural_gas", 1.0)
    assert cp == pytest.approx(fc.cp(g, 900.0), rel=0.01) and 0.07 < lam < 0.1
    assert props(1500.0)[0] == pytest.approx(props(1000.0)[0])
    assert props(-100.0)[0] == pytest.approx(props(-50.0)[0])


def test_mittlere_stoffwerte_mit_eigener_leitfaehigkeit():
    f = fluid_properties(_fluid(), 600.0)
    a = air(400.0)                                      # alter Ansatz: Luft bei 400 °C (Obergrenze)
    assert f.conductivity > a.conductivity and f.dynamic_viscosity > a.dynamic_viscosity
    assert f.density == pytest.approx(101325.0 / (8314.46 / 27.57 * 873.15), rel=0.02)   # ideales Gas, M ≈ 27,6 g/mol


def test_rueckfall_ohne_cantera(monkeypatch):
    monkeypatch.setattr(fc, "available", lambda: False)
    props = property_function(_fluid())
    g = flue_gas("natural_gas", 1.0)
    a = air(400.0)
    cp, lam, mu = props(900.0)                          # auf 400 °C begrenzt, c_p aus der Tabelle, λ/μ wie Luft
    assert lam == pytest.approx(a.conductivity) and mu == pytest.approx(a.dynamic_viscosity)
    assert cp == pytest.approx(flue_cp_table(400.0, g))
    assert flue_cp(900.0, g) == pytest.approx(flue_cp_table(900.0, g))


def _poly(coef, t):
    return sum(c * t ** i for i, c in enumerate(coef))


def test_polynome_geben_die_cantera_werte_wieder():
    g = flue_gas("natural_gas", 1.0)
    p = fc.polynomials(g)
    assert p is not None and p["max_error"] < 0.01
    for key in ("cp", "mu", "kappa"):
        assert len(p[key]) == 8
    for t in (300.0, 600.0, 1200.0):
        cp, lam, mu, _ = fc.properties(g, t - 273.15)
        assert _poly(p["cp"], t) == pytest.approx(cp, rel=0.01), t
        assert _poly(p["kappa"], t) == pytest.approx(lam, rel=0.01), t
        assert _poly(p["mu"], t) == pytest.approx(mu, rel=0.01), t


def test_polynome_ohne_cantera_none(monkeypatch):
    monkeypatch.setattr(fc, "available", lambda: False)
    assert fc.polynomials(flue_gas("natural_gas", 1.0)) is None


def test_polynome_kopien_und_gradgrenze():
    g = flue_gas("natural_gas", 1.0)
    p1 = fc.polynomials(g)
    ref = list(p1["cp"])
    p1["cp"][0] = -1.0
    p1["mu"].clear()
    assert fc.polynomials(g)["cp"] == ref and len(fc.polynomials(g)["mu"]) == 8
    p9 = fc.polynomials(g, degree=9)                    # über 7 wird begrenzt, kein Absturz
    assert p9["degree"] == 7 and len(p9["cp"]) == 8
