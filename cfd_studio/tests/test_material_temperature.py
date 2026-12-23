"""Alle eingebauten Stoffe sind temperaturabhängig; der Datenbankbaum zeigt sie mit Kurve."""

import pytest

from cfd_studio.core import material_db as mdb
from cfd_studio.physics import fluid_table as ft
from cfd_studio.physics.combustion import EXHAUST_MEDIA
from cfd_studio.physics.solid_table import properties
from cfd_studio.solver import cht_case as cc


def test_every_builtin_substance_has_a_table():
    assert all(m.table and len(m.table) >= 2 for m in mdb.BUILTIN_FLUIDS.values())
    assert set(cc.SOLID_MATERIALS) - set(cc.SOLID_TABLES) == set()
    assert "flue_gas" not in mdb.BUILTIN_FLUIDS and set(EXHAUST_MEDIA) <= set(mdb.BUILTIN_FLUIDS)
    for key in cc.SOLID_TABLES:                      # bei Raumtemperatur passt die Tabelle zum Richtwert
        if key not in ("steel", "stainless", "copper", "ceramic_fiber"):
            assert properties(cc.SOLID_TABLES[key], 20.0)[0] == pytest.approx(cc.SOLID_MATERIALS[key][1], rel=0.02)
    oil = mdb.BUILTIN_FLUIDS["hydraulic_oil"]
    for temp, nu in ((40.0, 46e-6), (100.0, 6.8e-6)):                            # HLP 46 laut Datenblatt
        rho, _cp, _k, mu = ft.properties(oil.table, temp)
        assert mu / rho == pytest.approx(nu, rel=0.01)
    for key in ("thermal_oil", "silicone_oil"):
        assert ft.t_range(mdb.BUILTIN_FLUIDS[key].table)[1] == pytest.approx(395.0)


def test_database_tree_selects_substance_and_draws_curve(tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from cfd_studio.ui.material_db_dialog import MaterialDbDialog

    app = QApplication.instance() or QApplication([])
    d = MaterialDbDialog(path=tmp_path / "w.json")
    solids = d.tree.topLevelItem(2).child(0)
    d.tree.setCurrentItem(solids.child(1))
    assert d._selected_key("solid") == solids.child(1).data(0, Qt.UserRole)[2]
    assert d.figure.axes[0].lines
    key = d.add("fluid")                                                  # neues Fluid: gleich mit Tabelle
    assert d.db.fluids[key].table and not d.fluid_table.item(d.fluid_table.currentRow(), 2).flags() & Qt.ItemIsEditable
    assert app


def test_choosing_exhaust_gas_sets_its_composition():
    from types import SimpleNamespace

    from cfd_studio.ui.cht_panel import ChtPanel

    f = cc.ChtFluidSetup("fluid1", "abgas", "gas", "a", "b")
    ChtPanel._apply_medium(SimpleNamespace(), f, "abgas_erdgas_150")
    assert (f.fuel, f.air_ratio) == ("natural_gas", 1.5) and f.table and f.medium_name.startswith("Abgas Erdgas H")
