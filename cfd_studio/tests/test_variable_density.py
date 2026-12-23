"""E3: Druckverlust eines Gases mit ρ(T) aus der inkompressiblen Lösung."""

import numpy as np
import pytest

from cfd_studio.postprocessing.variable_density import correction, corrected_pressure_drop, momentum_term


def _gas(t0=190.0, r0=0.7255):
    return lambda t: r0 * (t0 + 273.15) / (np.asarray(t, dtype=float) + 273.15)


def test_cooled_pipe_matches_1d_momentum_balance():
    """Rohr, Gas kühlt linear von 320 auf 90 °C, konstante Reibungszahl und Viskosität:
    dp/dx = λ/D·G²/(2ρ) + G²·d(1/ρ)/dx exakt integriert."""
    dens = _gas()
    n, length, d, lam, m = 2000, 1.0, 0.04, 0.03, 0.027
    a = np.pi * d * d / 4
    g = m / a
    x = (np.arange(n) + 0.5) / n * length
    t = 320.0 - 230.0 * x / length
    rho0 = float(dens(190.0))
    dp0 = lam * length / d * g * g / (2 * rho0)                     # inkompressibel mit ρ₀
    corr = correction(t, np.full(n, 1.0), 190.0, dens, lambda tt: np.full(np.shape(tt), 2.5e-5) if np.ndim(tt)
                      else 2.5e-5, turbulent=True)
    out = corrected_pressure_drop(dp0, dp0, m, a, a, 320.0, 90.0, 190.0, dens, corr)   # gleiche Öffnungen
    # exakt: 1/ρ linear in T → Mittelwert über die Länge
    inv_rho_mean = np.mean(1.0 / dens(t))
    friction = lam * length / d * g * g / 2 * inv_rho_mean
    accel = g * g * (1 / float(dens(90.0)) - 1 / float(dens(320.0)))
    assert out["pressure_drop_total"] == pytest.approx(friction, rel=1e-9)
    assert out["pressure_drop_static"] == pytest.approx(friction + accel, rel=1e-9)
    assert accel < 0                                                 # Abkühlen: Druckrückgewinn


def test_momentum_term_limits():
    dens = _gas()
    rho0 = float(dens(190.0))
    m, a1, a2 = 0.02, 0.002, 0.001
    # konstante Dichte: keine Korrektur (die inkompressible Lösung enthält Bernoulli schon)
    assert momentum_term(m, a1, a2, rho0, rho0, rho0) == pytest.approx(0.0, abs=1e-9)
    # gleicher Querschnitt: Impulssatz G²(1/ρ2 − 1/ρ1)
    assert momentum_term(m, a1, a1, 0.6, 0.9, rho0) == pytest.approx((m / a1) ** 2 * (1 / 0.9 - 1 / 0.6))


def test_static_keeps_profile_effects_of_incompressible_solution():
    """Statisch − total der inkompressiblen Lösung (Geschwindigkeitsprofile) bleibt erhalten."""
    dens = _gas()
    corr = {"factor": 1.0}
    out = corrected_pressure_drop(1000.0, 1200.0, 0.02, 1e-3, 1e-3, 190.0, 190.0, 190.0, dens, corr)
    assert out["pressure_drop_static"] == pytest.approx(1200.0)


def test_dissipation_weighting_and_viscosity():
    dens = _gas()
    t = np.array([320.0, 90.0])
    # fast alle Verluste im heißen Teil (k·ω groß): Faktor ≈ ρ₀/ρ(320 °C) > 1
    c = correction(t, np.ones(2), 190.0, dens, lambda tt: np.full(np.shape(tt), 1.0) if np.ndim(tt) else 1.0,
                   k=np.array([1.0, 1e-6]), omega=np.array([1.0, 1.0]))
    assert c["factor"] == pytest.approx(float(dens(190.0)) / float(dens(320.0)), rel=1e-4)
    # Viskosität steigt mit T: turbulent mit Exponent 0,25
    c2 = correction(np.array([320.0]), np.ones(1), 190.0, dens, lambda tt: 2.0 if np.ndim(tt) == 0 else np.array([4.0]))
    assert c2["viscosity_factor"] == pytest.approx(2.0 ** 0.25)


def test_result_rows_and_key_quantity_use_correction():
    from cfd_studio.postprocessing.cht_results import key_quantities, quality_checks, result_rows

    f = {"kind": "gas", "inlet_temperature": 320.0, "outlet_temperature": 90.0, "heat_flow": -7000.0,
         "pressure_drop_total": 574.6, "pressure_drop_static": 536.7, "mass_flow": 0.027, "status": "converged",
         "variable_density": {"factor": 1.0933, "momentum": -349.7, "pressure_drop_total": 628.2,
                              "pressure_drop_static": 240.6}}
    summary = {"heat_flow": 7000.0, "fluids": {"abgas": f}, "solids": {}, "solver": "own"}
    assert key_quantities(summary)["abgas: Δp [Pa]"] == pytest.approx(240.6)
    rows = [r for r in result_rows(summary, {}) if "ρ(T)" in r[1]]
    assert rows and rows[0][2].startswith("240.6")
    checks = {c[0]: c[1:] for c in quality_checks(summary, {})}
    assert "korrigiert" in checks["Druckverlust abgas"][1]
