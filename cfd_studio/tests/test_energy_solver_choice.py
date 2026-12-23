"""Energiegleichung: ab DIRECT_LIMIT löst AMG, und zwar mit demselben Ergebnis wie der direkte Löser."""

from __future__ import annotations

import numpy as np
import pytest
import scipy.sparse as sp
import scipy.sparse.linalg as spla

pytest.importorskip("pyamg")

from cfd_studio.solver import energy  # noqa: E402


def _conduction_matrix(n: int) -> tuple[sp.csr_matrix, np.ndarray]:
    """3D-Leitung mit zwei Werkstoffen (Leitwertsprung 1:200) und etwas Konvektion – wie ein Festkörper-Fluid-Paar."""
    idx = np.arange(n ** 3).reshape(n, n, n)
    k = np.ones((n, n, n))
    k[:, :, n // 2:] = 200.0
    rows, cols, vals = [], [], []
    diag = np.zeros(n ** 3)
    for ax in range(3):
        a = np.take(idx, range(n - 1), axis=ax).ravel()
        b = np.take(idx, range(1, n), axis=ax).ravel()
        g = 2 * k.ravel()[a] * k.ravel()[b] / (k.ravel()[a] + k.ravel()[b])
        up = 0.2 * g * (ax == 2)                      # Aufwind in z: unsymmetrisch
        rows += [a, b]
        cols += [b, a]
        vals += [-g, -g - up]
        np.add.at(diag, a, g)
        np.add.at(diag, b, g + up)
    diag[idx[:, :, 0].ravel()] += 50.0                # Randbedingung (Wärmequelle über Wand): macht die Matrix regulär
    a = sp.coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(n ** 3,) * 2)
    a = (a + sp.diags(diag)).tocsr()
    rhs = np.zeros(n ** 3)
    rhs[idx[:, :, 0].ravel()] = 50.0 * 300.0
    return a, rhs


def test_direct_limit_is_small_enough_for_the_measured_case():
    # 54 000 Zellen: direkt 11,5 s je Lösung, AMG 0,8 s – deshalb muss diese Größe schon iterativ gelöst werden
    assert energy.DIRECT_LIMIT < 54_000


def test_amg_gives_the_same_temperatures_as_the_direct_solver():
    a, rhs = _conduction_matrix(30)                  # 27 000 Zellen > DIRECT_LIMIT
    assert a.shape[0] > energy.DIRECT_LIMIT
    x_amg = energy._solve_linear(a.copy(), rhs.copy(), 20.0, bounds=(0.0, 300.0))
    x_ref = spla.spsolve(a.tocsc(), rhs)
    assert np.abs(x_amg - x_ref).max() < 1e-4        # K
