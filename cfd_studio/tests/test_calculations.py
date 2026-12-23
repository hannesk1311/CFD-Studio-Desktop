import math

import pytest

from cfd_studio.postprocessing import calculations as calc


def test_colebrook_smooth_reference_value():
    # Moody-Diagramm, glattes Rohr, Re = 1e5: f ≈ 0,0180
    assert calc.friction_factor_colebrook(1e5) == pytest.approx(0.0180, rel=0.01)


@pytest.mark.parametrize("re", [5e3, 5e4, 1e6])
@pytest.mark.parametrize("eps", [0.0, 1e-4, 1e-2])
def test_haaland_close_to_colebrook(re, eps):
    assert calc.friction_factor_haaland(re, eps) == pytest.approx(
        calc.friction_factor_colebrook(re, eps), rel=0.03
    )


def test_hagen_poiseuille_equals_darcy_laminar():
    mu, rho, d, length, u = 1e-3, 1000.0, 0.01, 2.0, 0.1
    q = u * calc.pipe_area(d)
    re = calc.reynolds_number(u, d, mu / rho)
    hp = calc.pressure_drop_hagen_poiseuille(mu, length, q, d)
    dw = calc.pressure_drop_darcy(calc.friction_factor_laminar(re), length, d, rho, u)
    assert hp == pytest.approx(dw, rel=1e-12)


def test_flow_regime_limits():
    assert calc.flow_regime(2000) == "laminar"
    assert calc.flow_regime(3000) == "transitional"
    assert calc.flow_regime(10000) == "turbulent"


def test_yplus_roundtrip():
    f = calc.friction_factor_colebrook(5e4)
    h = calc.first_cell_height_for_yplus(30.0, 1.0, f, 1e-6)
    assert calc.yplus_of_first_cell(h, 1.0, f, 1e-6) == pytest.approx(30.0)


def test_gci_recovers_exact_second_order():
    # φ(h) = 1 + 0,5·h², Netzweiten h = 1, 1/1,5, 1/2,25
    h = [1.0, 1 / 1.5, 1 / 2.25]
    phi = [1 + 0.5 * x**2 for x in h]
    res = calc.grid_convergence_index(phi[2], phi[1], phi[0], 1.5, 1.5)
    assert res.observed_order == pytest.approx(2.0, rel=1e-6)
    assert res.extrapolated == pytest.approx(1.0, rel=1e-9)
    assert res.monotonic
    # GCI-Werte sind relativ zu φ_fein bzw. φ_mittel normiert, daher ist das
    # Verhältnis bei exakten Daten φ_fein/φ_mittel (≈ 1 bei kleinen Fehlern).
    assert res.asymptotic_ratio == pytest.approx(phi[2] / phi[1], rel=1e-6)


def test_gci_unequal_ratios():
    h = [1.0, 1 / 1.3, 1 / 1.95]
    phi = [2 - 0.3 * x**1.5 for x in h]
    res = calc.grid_convergence_index(phi[2], phi[1], phi[0], 1.95 / 1.3, 1.3)
    assert res.observed_order == pytest.approx(1.5, rel=1e-6)
    assert res.extrapolated == pytest.approx(2.0, rel=1e-9)


def test_gci_rejects_invalid_ratio():
    with pytest.raises(ValueError):
        calc.grid_convergence_index(1.0, 1.1, 1.2, 1.0, 1.5)


def test_entrance_length_laminar():
    assert calc.entrance_length(1000, 0.01) == pytest.approx(0.5)
    assert math.isfinite(calc.entrance_length(1e5, 0.01))


def test_goal_history_variation():
    from cfd_studio.postprocessing.case_results import GoalHistory

    stable = GoalHistory((1800, 1900, 2000), (100.0, 100.4, 100.2))
    assert stable.variation == pytest.approx(0.4 / 100.2, rel=1e-6) and stable.stable
    assert not GoalHistory((1800, 1900, 2000), (100.0, 103.0, 99.0)).stable
    assert GoalHistory((100,), (5.0,)).variation == float("inf")


def test_gnielinski():
    from cfd_studio.postprocessing.calculations import nusselt_gnielinski

    # Handrechnung: ξ = (1,8·lg 10⁴ − 1,5)⁻² = 0,03078; Nu = 26,93 / 0,8333 = 32,3
    assert nusselt_gnielinski(1e4, 0.7) == pytest.approx(32.3, rel=2e-3)
    assert nusselt_gnielinski(1e4, 0.7, 1 / 40) == pytest.approx(32.3 * (1 + (1 / 40) ** (2 / 3)), rel=2e-3)
    with pytest.raises(ValueError):
        nusselt_gnielinski(2000, 7.0)
