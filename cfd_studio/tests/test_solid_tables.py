"""Festkörper mit temperaturabhängiger Wärmeleitfähigkeit λ(T)."""

import numpy as np
import pytest

from cfd_studio.physics import solid_table as st
from cfd_studio.solver import cht_case as cc

BAR = """FoamFile { version 2.0; format ascii; class dictionary; object blockMeshDict; }
convertToMeters 1;
vertices ( (0 0 0) (8 0 0) (8 1 0) (0 1 0) (0 0 1) (8 0 1) (8 1 1) (0 1 1) );
blocks ( hex (0 1 2 3 4 5 6 7) (8 1 1) simpleGrading (1 1 1) );
edges ();
boundary ();
"""


def _bar(tmp_path):
    from cfd_studio.core.cht_workflow import _plain_control_dict
    from cfd_studio.solver.openfoam_manager import CaseRunner, detect_local_backend

    if detect_local_backend() is None:
        pytest.skip("OpenFOAM nicht installiert")
    case = tmp_path / "bar"
    (case / "system").mkdir(parents=True)
    (case / "system" / "blockMeshDict").write_text(BAR)
    (case / "system" / "controlDict").write_text(_plain_control_dict("blockMesh"))
    CaseRunner(detect_local_backend()).run_step(case, ["blockMesh"], "blockMesh")
    return case


def test_builtin_solid_tables_are_sane():
    assert {"stainless", "copper", "steel"} <= set(cc.SOLID_TABLES)
    for key, tab in cc.SOLID_TABLES.items():
        rows = st.clean(tab)
        assert cc.SOLID_TABLE_SOURCES[key], key                       # Herkunft ist angegeben
        lo, hi = st.t_range(rows)
        low_limit = key == "plastic" or key.startswith("gasket_fz_")                  # PA, Elastomer, PTFE
        assert lo <= 30.0 and hi >= (200.0 if low_limit else 500.0), key
    # Edelstahl 304: Incropera 300 K → 14,9 und 1000 K → 25,4 W/(m·K)
    assert st.conductivity(cc.SOLID_TABLES["stainless"], 26.85) == pytest.approx(14.9)
    assert st.conductivity(cc.SOLID_TABLES["stainless"], 726.85) == pytest.approx(25.4)
    assert st.conductivity(cc.SOLID_TABLES["stainless"], 1000.0) == pytest.approx(25.4)     # Randwert
    # unlegierter Stahl nach EN 1993-1-2: 54 − 0,0333·θ
    assert st.conductivity(cc.SOLID_TABLES["steel"], 400.0) == pytest.approx(54 - 0.0333 * 400, rel=1e-3)
    assert st.conductivity(cc.SOLID_TABLES["steel"], 20.0) == pytest.approx(53.33, abs=0.01)


def test_clean_rejects_bad_solid_tables():
    with pytest.raises(ValueError):
        st.clean([[20, 15, 500]])
    with pytest.raises(ValueError):
        st.clean([[20, 15, 500], [20, 16, 500]])
    with pytest.raises(ValueError):
        st.clean([[20, 15, 500], [30, 0, 500]])
    with pytest.raises(ValueError):
        st.clean([[20, 15], [30, 16, 500]])


def test_solid_setup_picks_table_unless_overridden():
    s = cc.ChtSolidSetup("fest_edelstahl", "stainless", ["body1"])
    assert s.thermal_table() is not None
    assert s.conductivity_at(600.0) > 1.4 * s.conductivity_at(20.0)
    assert s.conductivity_at(600.0, use_table=False) == pytest.approx(15.0)       # fester Wert der Datenbank
    s.conductivity = 12.0                                                          # von Hand überschrieben
    assert s.thermal_table() is None and s.conductivity_at(600.0) == pytest.approx(12.0)
    own = cc.ChtSolidSetup("fest_alu", "aluminium", ["body2"])                      # auch Aluminium hat eine Tabelle
    assert own.conductivity_at(20.0) == pytest.approx(209.0) and own.conductivity_at(327.0) == pytest.approx(217.0)


def test_variable_lambda_matches_constant_and_harmonic_mean(tmp_path):
    from cfd_studio.solver.cht_energy import SolidInput, _assemble_solid

    case = _bar(tmp_path)
    const = _assemble_solid(SolidInput("bar", case, 20.0))
    same = _assemble_solid(SolidInput("bar", case, 20.0, props=lambda t: np.full_like(t, 20.0)),
                           np.full(const.n_cells, 100.0))
    assert np.allclose(const.a.toarray(), same.a.toarray())                        # konstantes λ(T) = altes Verhalten
    assert np.allclose(same.lam_b, 20.0)
    # λ = 10 + 0,1·T: Zelle 0 bei 0 °C (10), Zelle 1 bei 100 °C (20) → Leitwert harmonisch: 2·10·20/(10+20)
    t = np.zeros(const.n_cells)
    t[1:] = 100.0
    var = _assemble_solid(SolidInput("bar", case, 20.0, props=lambda x: 10.0 + 0.1 * x), t)
    a = var.a.toarray()
    # Zellen 0 und 1: Fläche 1, Zellabstand 1 → G = A/(0,5/λ0 + 0,5/λ1) = 1/(0,05 + 0,025)
    assert -a[0, 1] == pytest.approx(1.0 / (0.5 / 10.0 + 0.5 / 20.0), rel=1e-9)
    assert -a[1, 2] == pytest.approx(20.0)                                         # beide Zellen 20 W/(m·K)


def test_variable_lambda_changes_solution(tmp_path):
    """1D-Stab, T links 0 °C, rechts 100 °C: mit λ(T) = 10 + 0,1·T ist das Profil nicht linear."""
    import scipy.sparse.linalg as spla

    from cfd_studio.solver.cht_energy import SolidInput, _assemble_solid

    case = _bar(tmp_path)
    n = 8
    t = np.linspace(0.0, 100.0, n)
    for _ in range(40):                                                             # Picard
        s = _assemble_solid(SolidInput("bar", case, 20.0, props=lambda x: 10.0 + 0.1 * x), t)
        a = s.a.tolil()
        b = np.zeros(n)
        for i in (0, n - 1):                                                        # Dirichlet 0 °C / 100 °C
            a.rows[i], a.data[i] = [i], [1.0]
            b[i] = 0.0 if i == 0 else 100.0
        t_new = spla.spsolve(a.tocsr(), b)
        if np.max(np.abs(t_new - t)) < 1e-10:
            break
        t = t_new
    # Kirchhoff: Φ(T) = ∫λ dT = 10 T + 0,05 T² ist linear im Ort (Zellmitte i/(n−1)), T daraus durch Umkehrung
    x = np.arange(n) / (n - 1)
    phi = (10 * 100 + 0.05 * 100 ** 2) * x
    t_exact = (-10 + np.sqrt(100 + 4 * 0.05 * phi)) / (2 * 0.05)
    lin = np.linspace(0.0, 100.0, n)
    assert np.max(np.abs(t - t_exact)) < 0.6                                        # harmonische Mittelung: gut
    assert np.max(np.abs(t_exact - lin)) > 5.0                                      # und das Profil ist klar nichtlinear
    assert np.all(np.diff(t) > 0)
