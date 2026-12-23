"""Einheitensystem, Werkstoff-/Fluiddatenbank, Abgas-Taupunkt, Verschmutzung."""

import pytest

from cfd_studio.core import material_db as mdb
from cfd_studio.core import units as un


def test_convert_text_units():
    u = un.UnitSystem("mbar", "K", "kg/s", "l/min", "kW")
    assert un.convert_text("Δp 924 Pa", u) == "Δp 9.24 mbar"
    assert un.convert_text("300.0 / 162.4 °C", u) == "573.15 / 435.55 K"
    assert un.convert_text("97.5 kg/h", u) == "0.0271 kg/s"
    assert un.convert_text("0.36 m³/h", u) == "6.00 l/min"
    assert un.convert_text("+6375.8 W", u) == "+6.3758 kW"
    # abgeleitete Einheiten und Temperaturdifferenzen bleiben
    for keep in ("1.76 W/K", "9.08 kW/m²", "56.2 W/(m²·K)", "3.2 Pa/m", "ΔT 161.3 K"):
        assert un.convert_text(keep, u) == keep
    assert un.convert_text("568 W", un.UnitSystem()) == "568 W"         # Standard: unverändert
    auto = un.UnitSystem("mbar", "°C", "kg/h", "m³/h", "auto")
    assert un.convert_text("12500 W", auto) == "12.500 kW" and un.convert_text("950 W", auto) == "950 W"
    assert un.UnitSystem.from_dict({"pressure": "xx", "heat": "kW"}).pressure == "Pa"


def test_material_database_roundtrip(tmp_path):
    from cfd_studio.solver.cht_case import MAX_SERVICE_TEMPERATURE, SOLID_MATERIALS, ChtSolidSetup

    db = mdb.MaterialDatabase()
    key = mdb.user_key("Dichtung XY", db.solids)
    db.solids[key] = mdb.SolidMaterial("Dichtung XY", 0.4, 1600.0, 900.0, 280.0, "Datenblatt")
    fk = mdb.user_key("Sole", db.fluids)
    db.fluids[fk] = mdb.FluidMaterial("Sole", "liquid", 1100.0, 3e-3, 3500.0, 0.5)
    path = mdb.save_db(db, tmp_path / "werkstoffe.json")
    try:
        loaded = mdb.load_and_apply(path)
        assert key == "user:dichtung_xy" and key in SOLID_MATERIALS
        assert SOLID_MATERIALS[key][1] == 0.4 and MAX_SERVICE_TEMPERATURE[key][0] == 280.0
        assert "Sole" in [m.name for m in mdb.all_fluids(loaded, "liquid").values()]
        assert "glycol30" in mdb.all_fluids(loaded, "liquid") and "glycol30" not in mdb.all_fluids(loaded, "gas")
        # Projektwerte bleiben, auch wenn der Stoff später gelöscht wird
        s = ChtSolidSetup("fest", key, ["body1"], 0.4, 1600.0, 900.0)
        mdb.apply(mdb.MaterialDatabase())
        assert key not in SOLID_MATERIALS and s.props() == (0.4, 1600.0, 900.0)
    finally:
        mdb.apply(mdb.MaterialDatabase())


def test_flue_gas_dew_point():
    from cfd_studio.physics.combustion import flue_gas

    ng = flue_gas("natural_gas", 1.0)
    assert 55.0 < ng.dew_point < 61.0 and 0.17 < ng.x_h2o < 0.21          # Literatur ≈ 57–59 °C
    oil = flue_gas("heating_oil", 1.2)
    assert 45.0 < oil.dew_point < 51.0 and oil.acid_dew_point_note
    assert flue_gas("diesel", 2.0).dew_point < flue_gas("diesel", 1.0).dew_point   # mehr Luft: trockener
    c = flue_gas("custom", water_fraction=0.10)
    assert c.dew_point == pytest.approx(46.2, abs=0.6)


def test_fouling_openfoam_layers():
    from cfd_studio.solver.cht_case import FOULING_PRESETS, ChtFluidSetup, ChtSetup

    assert dict((n, v) for n, v in FOULING_PRESETS)["sauber (neu)"] == 0.0
    f = ChtFluidSetup("fluid1", "abgas", "gas", "a", "b", fouling=2.5e-3, fuel="diesel")
    s = ChtSetup.from_dict(ChtSetup([f], [], 0.004).to_dict())
    assert s.fluids[0].fouling == 2.5e-3 and s.fluids[0].fuel == "diesel"


def test_material_db_dialog(tmp_path):
    from PySide6.QtWidgets import QApplication

    from cfd_studio.solver.cht_case import SOLID_MATERIALS
    from cfd_studio.ui.material_db_dialog import MaterialDbDialog

    QApplication.instance() or QApplication([])
    path = tmp_path / "werkstoffe.json"
    dlg = MaterialDbDialog(path=path)
    try:
        n_builtin = dlg.solid_table.rowCount()
        key = dlg.add("solid")
        assert dlg.solid_table.rowCount() == n_builtin + 1
        row = dlg.solid_table.currentRow()
        dlg.solid_table.item(row, 1).setText("0,35")              # Dezimalkomma erlaubt
        assert dlg.db.solids[key].conductivity == pytest.approx(0.35)
        dlg.fluid_table.setCurrentCell(0, 0)                      # eingebautes Fluid kopieren
        fk = dlg.copy("fluid")
        assert dlg.db.fluids[fk].name.endswith("(Kopie)")
        dlg.accept()
        assert key in SOLID_MATERIALS and path.exists()
        assert mdb.load_db(path).fluids[fk].kind == "liquid"
    finally:
        mdb.apply(mdb.MaterialDatabase())


def test_builtin_fluids_are_plausible():
    from cfd_studio.core import material_db as mdb

    assert len(mdb.BUILTIN_FLUIDS) >= 30
    for key, f in mdb.BUILTIN_FLUIDS.items():
        assert f.kind in ("liquid", "gas"), key
        assert f.name and 1e-6 < f.viscosity < 10 and 500 < f.cp < 15000 and 0.01 < f.conductivity < 1, key
        if f.kind == "liquid":
            assert 500 < f.density < 2000, key
        else:
            assert 1.5 < f.molar_mass < 150, key
    # Gase: Prandtl-Zahl im üblichen Bereich 0,6 … 1,1
    for key, f in mdb.BUILTIN_FLUIDS.items():
        if f.kind == "gas":
            assert 0.5 < f.viscosity * f.cp / f.conductivity < 1.2, key
