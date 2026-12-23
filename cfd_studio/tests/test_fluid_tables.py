"""Temperaturabhängige Stoffwerte der Medien: Datenbank (CoolProp-Tabellen), eigene Tabellen, Rechnung."""

import re
from dataclasses import replace

import numpy as np
import pytest

from cfd_studio.core import material_db as mdb
from cfd_studio.core.cht_workflow import fluid_properties, property_function
from cfd_studio.physics import fluid_table as ft
from cfd_studio.solver import cht_case as cc


def _fluid(key, kind, **kw):
    m = mdb.BUILTIN_FLUIDS[key]
    return cc.ChtFluidSetup("fluid1", "x", kind, "a", "b", "mass_flow", 0.01, 40.0, medium=key,
                            medium_name=m.name, density=m.density, viscosity=m.viscosity, cp=m.cp,
                            conductivity=m.conductivity, molar_mass=m.molar_mass, table=m.table, **kw)


def test_builtin_tables_match_nist_reference_values():
    """Vergleich mit NIST-Webbook (1,01325 bar): Wasser 60 °C und Stickstoff 300 °C."""
    rho, cp, k, mu = ft.properties(mdb.BUILTIN_FLUIDS["water_hot"].table, 60.0)
    assert rho == pytest.approx(983.20, rel=2e-4) and cp == pytest.approx(4185.0, rel=2e-4)
    assert k == pytest.approx(0.65100, rel=2e-3) and mu == pytest.approx(4.6604e-4, rel=2e-3)
    rho, cp, k, mu = ft.properties(mdb.BUILTIN_FLUIDS["nitrogen"].table, 300.0)
    assert rho == pytest.approx(0.59538, rel=1e-3) and cp == pytest.approx(1069.6, rel=1e-3)
    assert k == pytest.approx(0.043321, rel=1e-2) and mu == pytest.approx(2.8662e-5, rel=1e-2)


def test_all_builtin_tables_are_sane():
    n = 0
    for key, m in mdb.BUILTIN_FLUIDS.items():
        if not m.table:
            continue
        n += 1
        rows = ft.clean(m.table)
        a = np.array(rows)
        assert len(rows) >= 10, key
        lo, hi = ft.t_range(rows)
        assert lo < m.ref_t < hi or lo <= m.ref_t <= hi, key
        if m.kind == "liquid":
            assert (np.diff(a[:, 0]) <= 5.0 + 1e-6).all(), key          # dicht genug für lineare Interpolation
            assert (a[:, 4][:-1] >= a[:, 4][1:]).all(), key              # Viskosität fällt mit T
        else:
            assert (a[:, 4][:-1] <= a[:, 4][1:]).all(), key              # Gasviskosität steigt mit T
            assert (a[:, 3][:-1] <= a[:, 3][1:]).all(), key
    assert n >= 24


def test_clean_rejects_bad_tables():
    with pytest.raises(ValueError):
        ft.clean([[20, 1000, 4180, 0.6, 1e-3]])
    with pytest.raises(ValueError):
        ft.clean([[20, 1000, 4180, 0.6, 1e-3], [20, 1000, 4180, 0.6, 1e-3]])
    with pytest.raises(ValueError):
        ft.clean([[20, 1000, 4180, 0.6, 1e-3], [30, 1000, 4180, -1, 1e-3]])
    with pytest.raises(ValueError):
        ft.clean([[20, 1000, 4180, 0.6], [30, 1000, 4180, 0.6, 1e-3]])
    rows = ft.clean([[30, 990, 4180, 0.6, 8e-4], [20, 1000, 4180, 0.6, 1e-3]])
    assert [r[0] for r in rows] == [20.0, 30.0]


def test_expansion_of_water_like_table():
    beta = ft.expansion(mdb.BUILTIN_FLUIDS["water_hot"].table, 60.0)
    assert beta == pytest.approx(5.2e-4, rel=0.08)                   # Wasser 60 °C ≈ 5,2·10⁻⁴ 1/K


def test_fluid_properties_follow_temperature():
    f = _fluid("glycol30", "liquid")
    cold, hot = fluid_properties(f, 10.0), fluid_properties(f, 80.0)
    assert cold.dynamic_viscosity > 2 * hot.dynamic_viscosity and cold.density > hot.density
    gas = _fluid("helium", "gas", )
    gas = replace(gas, p_outlet=2e5)
    g1, g2 = fluid_properties(gas, 20.0), fluid_properties(gas, 400.0)
    assert g1.density == pytest.approx(2e5 / (8314.46 / 4.0026 * 293.15), rel=1e-4)      # ideales Gas bei 2 bar
    assert g2.dynamic_viscosity > g1.dynamic_viscosity and g2.density < g1.density


def test_property_function_uses_table_for_energy_solver():
    f = _fluid("thermal_oil", "liquid")
    props = property_function(f)
    cp, lam, mu = props(np.array([20.0, 150.0, 300.0]))
    assert mu[0] > 5 * mu[1] and cp[2] > cp[0]
    assert props(10.0)[2] == pytest.approx(props(15.0)[2])            # unter dem Bereich: Randwert
    assert property_function(replace(f, table=None)) is None          # konstantes Medium: keine Funktion


def test_custom_fluid_table_roundtrip(tmp_path):
    tab = [[10, 1000, 4190, 0.58, 1.3e-3], [50, 988, 4180, 0.64, 5.5e-4], [90, 965, 4205, 0.67, 3.1e-4]]
    db = mdb.MaterialDatabase()
    db.fluids["user:x"] = mdb.FluidMaterial("Mein Medium", "liquid", 1000, 1e-3, 4190, 0.6, table=tab, ref_t=10.0)
    path = tmp_path / "w.json"
    mdb.save_db(db, path)
    back = mdb.load_db(path).fluids["user:x"]
    assert back.table == [list(map(float, r)) for r in tab]
    assert ft.properties(back.table, 70.0)[3] == pytest.approx(4.3e-4)       # linear zwischen 50 und 90 °C


def test_openfoam_thermo_uses_table_values_at_mean_temperature(tmp_path):
    from cfd_studio.tests.test_openfoam_options import _fake_mesh, _setup

    setup = _setup()
    f = setup.fluids[1]
    m = mdb.BUILTIN_FLUIDS["glycol50"]
    setup.fluids[1] = f = replace(f, medium="glycol50", table=m.table, t_mean=70.0, density=m.density,
                                  viscosity=m.viscosity, cp=m.cp, conductivity=m.conductivity)
    setup.gravity = "-z"
    _fake_mesh(tmp_path, setup)
    cc.fluid_files(tmp_path, f, setup)
    txt = (tmp_path / "constant" / f.name / "thermophysicalProperties").read_text(encoding="utf-8")
    rho, cp, k, mu = ft.properties(m.table, 70.0)
    assert float(re.search(r"mu\s+([\d.e+-]+);", txt).group(1)) == pytest.approx(mu, rel=1e-4)
    assert float(re.search(r"Cp\s+([\d.e+-]+);", txt).group(1)) == pytest.approx(cp, rel=1e-4)
    assert float(re.search(r"rho0\s+([\d.e+-]+);", txt).group(1)) == pytest.approx(rho, rel=1e-4)
    assert float(re.search(r"beta\s+([\d.e+-]+);", txt).group(1)) == pytest.approx(ft.expansion(m.table, 70.0), rel=1e-3)


def test_fluid_table_dialog_import_and_edit(monkeypatch):
    from PySide6.QtWidgets import QApplication

    from cfd_studio.ui.material_db_dialog import FluidTableDialog

    from PySide6.QtWidgets import QMessageBox

    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[-1]))
    QApplication.instance() or QApplication([])
    dlg = FluidTableDialog(None, mdb.FluidMaterial("Test", "liquid"), editable=True)
    dlg._import_text("T\trho\tcp\tlam\tmu\n20\t1000\t4190\t0,60\t1,0\n80\t972\t4195\t0,67\t0,35\n")
    assert dlg.table.rowCount() == 2
    dlg._accept()
    m = dlg.result_material()
    assert m.table == [[20.0, 1000.0, 4190.0, 0.6, 1e-3], [80.0, 972.0, 4195.0, 0.67, 3.5e-4]]
    assert m.density == pytest.approx(1000.0) and m.viscosity == pytest.approx(1e-3)
    dlg.table.item(0, 3).setText("-1")
    dlg._accept()
    assert warned and dlg._table == m.table                                       # ungültig: Warnung, alte Tabelle bleibt
