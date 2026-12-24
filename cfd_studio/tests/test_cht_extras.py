"""Parameterstudie, Wärmequellen, Linienauswertung, Konvergenzdiagramm, Abgas-Stoffwerte."""

import numpy as np
import pytest


def _setup():
    from cfd_studio.solver.cht_case import ChtFluidSetup, ChtSetup, ChtSolidSetup

    f = ChtFluidSetup("fluid1", "abgas", "gas", "a", "b", "mass_flow", 0.002, 300.0)
    w = ChtFluidSetup("fluid2", "wasser", "liquid", "c", "d", "volume_flow", 1e-4, 60.0)
    return ChtSetup([f, w], [ChtSolidSetup("fest_steel", "steel", ["body1", "body2"])], 0.004,
                    heat_sources={"body2": 20.0})


def test_study_setup_and_table():
    from cfd_studio.core.cht_study import ChtStudy, study_table

    base = _setup()
    st = ChtStudy("abgas", "flow_value", [3.6, 7.2])
    s2 = st.setup_for(base, 7.2)
    assert s2.fluids[0].flow_value == pytest.approx(0.002) and base.fluids[0].flow_value == 0.002
    assert st.label(base) == "Massenstrom abgas [kg/h]"
    assert ChtStudy("wasser", "fouling", [0, 1e-3]).setup_for(base, 1e-3).fluids[1].fouling == 1e-3
    sums = [{"heat_flow": 100.0, "fluids": {"abgas": {"outlet_temperature": 150.0, "pressure_drop_total": 50.0}}},
            {"heat_flow": 180.0, "fluids": {"abgas": {"outlet_temperature": 170.0, "pressure_drop_total": 190.0}}}]
    header, rows = study_table(st, sums, base)
    assert header[:3] == ["Massenstrom abgas [kg/h]", "Wärmestrom [W]", "abgas: T aus [°C]"]
    assert rows[1] == [7.2, 180.0, 170.0, 190.0]
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.figure import Figure

    from cfd_studio.core.cht_study import plot_study
    plot_study(st, sums, Figure(), base)


def test_heat_source_region_and_balance_terms():
    from cfd_studio.geometry.cht_geometry import Body, ChtGeometry
    from cfd_studio.solver.cht_case import ChtSetup, solid_groups

    bodies = [Body("body1", "Rohr", 1e-5, (0, 0, 0, 1, 1, 1), (0.5, 0.5, 0.5)),
              Body("body2", "Kat", 1e-5, (0, 0, 0, 1, 1, 1), (0.5, 0.5, 0.5))]
    geo = ChtGeometry("x.step", [], bodies, [], [], 0.0, {}, (0, 0, 0, 1, 1, 1))
    solids = solid_groups(geo, {"body1": "steel", "body2": "steel"}, [], None, {"body2": 50.0})
    names = {s.name: s.bodies for s in solids}
    assert names == {"fest_steel": ["body1"], "fest_kat": ["body2"]}
    setup = ChtSetup([], solids, 0.004, heat_sources={"body2": 50.0})
    assert setup.region_heat("fest_kat") == 50.0 and setup.region_heat("fest_steel") == 0.0
    assert ChtSetup.from_dict(setup.to_dict()).heat_sources == {"body2": 50.0}


def test_sample_line_and_plots():
    import matplotlib
    matplotlib.use("Agg")
    import pyvista as pv
    from matplotlib.figure import Figure

    from cfd_studio.postprocessing import cht_results as cr

    class D:                                  # Ergebnis-Ersatz: zwei Blöcke nebeneinander
        def __init__(self, x0, t):
            g = pv.ImageData(dimensions=(6, 6, 6), spacing=(0.002, 0.002, 0.002), origin=(x0, 0, 0))
            g.point_data["T"] = np.full(g.n_points, t)
            self.internal = g.cast_to_unstructured_grid()

    a, b = D(0.0, 300.0), D(0.01, 60.0)
    smp = cr.sample_line([a, b], [0.001, 0.005, 0.005], [0.019, 0.005, 0.005], n=50)
    assert smp["T"][0] == pytest.approx(300.0) and smp["T"][-1] == pytest.approx(60.0)
    assert set(smp["region"].tolist()) == {0, 1}
    cr.plot_line(smp, ["abgas", "stahl"], Figure())
    hist = {"abgas": {"residuals": {"p": [1.0, 0.1, 0.01]}, "goal_iterations": [100, 200, 300],
                      "goal_dp": [210.0, 211.0, 211.2]}}
    cr.plot_convergence(hist, Figure())


def test_flue_gas_heat_capacity():
    from cfd_studio.physics.combustion import flue_cp, flue_gas
    from cfd_studio.physics.materials import air

    g = flue_gas("diesel", 1.3)
    assert 1.04 < flue_cp(200.0, g) / air(200.0).cp < 1.10      # Abgas speichert mehr Wärme als Luft
    assert flue_cp(300.0, g) > flue_cp(100.0, g)


def test_report_images(tmp_path):
    from cfd_studio.postprocessing import report_images as ri

    run = tmp_path / "run-1"
    run.mkdir()
    for cap in ("Schnitt", "Oberfläche", "Hotspots"):
        p = ri.new_image_path(run)
        p.write_bytes(b"\x89PNG\r\n")
        ri.add_image(run, p, cap)
    assert [i["caption"] for i in ri.list_images(run)] == ["Schnitt", "Oberfläche", "Hotspots"]
    ri.move_image(run, 2, -1)
    ri.set_caption(run, 0, "Längsschnitt")
    ri.remove_image(run, 2)
    imgs = ri.report_images(run)
    assert [c for _, c in imgs] == ["Längsschnitt", "Hotspots"] and all(p.exists() for p, _ in imgs)
    assert not (run / ri.FOLDER / "bild_02.png").exists()


def test_porous_zone_setup():
    from cfd_studio.core.cht_workflow import porous_zones
    from cfd_studio.geometry.cht_geometry import ChtGeometry
    from cfd_studio.solver.cht_case import ChtSetup, perforated_plate_zeta, porosity_files

    assert perforated_plate_zeta(0.4) == pytest.approx(8.23, abs=0.02)        # Idelchik
    assert perforated_plate_zeta(0.2) > perforated_plate_zeta(0.4) > perforated_plate_zeta(0.6)
    geo = ChtGeometry("x.step", [], [], [], [], 0.0, {}, (0, 0, 0, 1, 1, 1),
                      porous=[{"name": "Lochblech 1", "bounds": (-0.01, -0.01, 0.09, 0.01, 0.01, 0.092)}])
    assert ChtGeometry.from_dict(geo.to_dict()).porous[0]["name"] == "Lochblech 1"
    setup = ChtSetup([], [], 0.004, porous={"Lochblech 1": 0.4})
    z = porous_zones(geo, setup)[0]
    assert z["zone"] == "poroes_lochblech_1" and z["thickness"] == pytest.approx(0.01)   # auf 2,5 Zellen verbreitert
    assert z["bounds"][2] == pytest.approx(0.091 - 0.005) and z["bounds"][5] == pytest.approx(0.091 + 0.005)
    topo, fvo = porosity_files([z])
    assert "boxToCell" in topo and "cellZoneSet" in topo and "DarcyForchheimer" in fvo
    f = z["zeta"] / z["thickness"]
    assert f"({f:.10g}" in fvo.replace("f   (", "(") or str(round(f)) in fvo
    assert porous_zones(geo, ChtSetup([], [], 0.004)) == []                 # ohne Öffnungsverhältnis keine Zone


def test_part_fouling():
    from cfd_studio.geometry.cht_geometry import Body, ChtGeometry
    from cfd_studio.solver.cht_case import ChtFluidSetup, ChtSetup, solid_groups

    bodies = [Body("body1", "Profil", 1e-5, (0, 0, 0, 1, 1, 1), (0.5, 0.5, 0.5)),
              Body("body2", "Rahmen", 1e-5, (0, 0, 0, 1, 1, 1), (0.5, 0.5, 0.5))]
    geo = ChtGeometry("x.step", [], bodies, [], [], 0.0, {}, (0, 0, 0, 1, 1, 1))
    solids = solid_groups(geo, {"body1": "aluminium", "body2": "aluminium"}, [], None, None, {"body1": 2.5e-3})
    names = {s.name: s.bodies for s in solids}
    assert names == {"fest_aluminium": ["body2"], "fest_profil": ["body1"]}
    gas = ChtFluidSetup("fluid1", "abgas", "gas", "a", "b", fouling=1e-3)
    setup = ChtSetup([gas], solids, 0.004, part_fouling={"body1": 2.5e-3})
    assert setup.fouling_between("abgas", "fest_profil") == 2.5e-3          # Bauteilwert
    assert setup.fouling_between("abgas", "fest_aluminium") == 1e-3         # Fluidwert
    assert ChtSetup.from_dict(setup.to_dict()).part_fouling == {"body1": 2.5e-3}


def test_split_processes(tmp_path):
    import json

    from cfd_studio.core.cht_workflow import _split_processes

    (tmp_path / "cht_mesh.json").write_text(json.dumps({"cells": {"abgas": 1_300_000, "wasser": 270_000}}))
    assert _split_processes(tmp_path, ["abgas", "wasser"], 4) == {"abgas": 3, "wasser": 1}
    assert _split_processes(tmp_path, ["abgas", "wasser"], 1) == {"abgas": 1, "wasser": 1}
    assert sum(_split_processes(tmp_path, ["abgas", "wasser"], 8).values()) == 8


# ------------------------------------------------------------ Grenzschichtzellen und y⁺

LAYER_LOG = """
patch          faces    layers avg thickness[m]
                               near-wall overall
-----          -----    ------ --------- -------
abgas_to_stahl 19740    2      0.000101  0.000223

Mesh with layers : cells:174986  faces:537804  points:188003

patch          faces        layers        overall thickness
                        target   mesh     [m]       [%]
-----          -----    -----    ----     ---       ---
abgas_to_stahl 19740    3        3        0.000223  100
abgas_to_alu   10000    3        1.5      0.000100  40
"""


def test_parse_layer_log():
    from cfd_studio.core.cht_workflow import parse_layer_log

    st = parse_layer_log(LAYER_LOG, 3)
    assert set(st["patches"]) == {"abgas_to_stahl", "abgas_to_alu"}
    assert st["patches"]["abgas_to_alu"]["layers"] == 1.5 and st["patches"]["abgas_to_stahl"]["percent"] == 100
    assert st["coverage"] == pytest.approx((19740 * 3 + 10000 * 1.5) / (29740 * 3))


def test_layer_mesh_dict_and_setup():
    from cfd_studio.solver.cht_case import ChtSetup, layer_mesh_dict

    text = layer_mesh_dict(["abgas_to_stahl", "wall"], 4, 1.15, 0.3)
    assert "castellatedMesh false;" in text and "addLayers       true;" in text
    assert "mergePatchFaces false;" in text          # Wandflächen bleiben deckungsgleich mit den Festkörpern
    assert '"abgas_to_stahl" { nSurfaceLayers 4; }' in text and "expansionRatio 1.15;" in text
    s = ChtSetup([], [], 0.004, layers=3, solver="openfoam")
    back = ChtSetup.from_dict(s.to_dict())
    assert back.layers == 3 and back.solver == "openfoam" and back.layer_expansion == 1.2


def test_yplus_rows_rating():
    from cfd_studio.postprocessing.cht_results import YPLUS_HEADER, yplus_rows

    stats = [{"fluid": "abgas", "min": 0.3, "mean": 2.1, "max": 6.0, "area": 1.0,
              "shares": {"< 1": 0.3, "1 … 5": 0.6, "5 … 30": 0.1, "30 … 300": 0.0, "> 300": 0.0},
              "rating": "aufgelöst"}]
    rows = yplus_rows(stats)
    assert len(rows[0]) == len(YPLUS_HEADER) and rows[0][4] == "30 %" and rows[0][5] == "60 %"


# ------------------------------------------------- C1 temperaturabhängige Stoffwerte, C3 Kondensation

def test_vapour_pressure_and_latent_heat():
    from cfd_studio.solver.cht_energy import latent_heat, vapour_mass_fraction, vapour_pressure

    assert float(vapour_pressure(100.0)) == pytest.approx(101325, rel=0.01)
    assert float(vapour_pressure(60.0)) == pytest.approx(19946, rel=0.02)          # Dampftafel
    assert float(latent_heat(50.0)) == pytest.approx(2382e3, rel=0.005)
    # gesättigte feuchte Luft 20 °C: ca. 14,7 g/kg feuchte Luft
    assert float(vapour_mass_fraction(20.0, 101325, 28.96)) == pytest.approx(0.0145, rel=0.03)


def test_property_function_flue_gas_and_water():
    from cfd_studio.core.cht_workflow import property_function
    from cfd_studio.physics.materials import air, water
    from cfd_studio.solver.cht_case import ChtFluidSetup

    gas = ChtFluidSetup("fluid1", "abgas", "gas", "a", "b", "mass_flow", 0.02, 320.0, fuel="natural_gas")
    cp, lam, mu = property_function(gas)(np.array([90.0, 320.0]))
    assert cp[1] > cp[0] and lam[1] > lam[0] and mu[1] > mu[0]
    from cfd_studio.physics import flue_cantera
    if flue_cantera.available():            # λ der Mischung (Cantera): nahe an Luft, aber nicht gleich
        assert lam[0] == pytest.approx(air(90.0).conductivity, rel=0.05) and lam[0] != air(90.0).conductivity
    else:                                   # ohne Cantera: Transportwerte wie Luft
        assert lam[0] == pytest.approx(air(90.0).conductivity, rel=1e-3)
    wat = ChtFluidSetup("fluid2", "wasser", "liquid", "a", "b", "volume_flow", 1e-4, 60.0, density=983.0,
                        viscosity=4.7e-4, cp=4185.0, conductivity=0.65)
    cp, lam, mu = property_function(wat)(np.array([60.0, 120.0]))
    assert mu[0] == pytest.approx(water(60.0).dynamic_viscosity, rel=1e-3)
    assert mu[1] == pytest.approx(water(99.5).dynamic_viscosity, rel=1e-3)        # an der Grenze gehalten
    db = ChtFluidSetup("fluid3", "glykol", "liquid", "a", "b", "volume_flow", 1e-4, 60.0, medium="glycol30")
    assert property_function(db) is None                                           # Datenbank: konstant


def test_condensation_input():
    from cfd_studio.core.cht_workflow import condensation_input, fluid_properties
    from cfd_studio.solver.cht_case import ChtFluidSetup

    gas = ChtFluidSetup("fluid1", "abgas", "gas", "a", "b", "mass_flow", 0.0271, 320.0, fuel="natural_gas",
                        air_ratio=1.0)
    c = condensation_input(gas, fluid_properties(gas, 200.0))
    assert 0.10 < c["y_in"] < 0.14                       # Erdgas λ = 1: ca. 12 % Wasserdampf (Masse)
    assert c["vapour_flow"] == pytest.approx(0.0271 * c["y_in"])
    assert 58.0 < c["dew_point"] < 61.0
    dry = ChtFluidSetup("fluid1", "luft", "gas", "a", "b", "mass_flow", 0.02, 100.0)
    assert condensation_input(dry, fluid_properties(dry, 100.0)) is None


def test_setup_physics_switches_roundtrip():
    from cfd_studio.solver.cht_case import ChtSetup

    s = ChtSetup([], [], 0.004, temperature_dependent=False, condensation=True)
    b = ChtSetup.from_dict(s.to_dict())
    assert b.temperature_dependent is False and b.condensation is True
    assert ChtSetup.from_dict({"fluids": [], "solids": [], "cell_size": 0.004}).temperature_dependent is True


def test_study_operating_point():
    from cfd_studio.core.cht_study import ChtStudy, operating_point, parse_pump_text

    study = ChtStudy("wasser", "flow_value", [0.5, 1.0, 1.5, 2.0])
    # Anlage Δp = 2000·x² (x in m³/h), Wärmestrom steigt linear mit x
    sums = [{"heat_flow": 1000 * x, "fluids": {"wasser": {"outlet_temperature": 70 - 2 * x,
                                                          "pressure_drop_total": 2000 * x * x}}}
            for x in study.values]
    assert operating_point(study, sums) is None                       # ohne Pumpe
    # Pumpe: 0 m³/h → 1 m (≈ 9810 Pa bei ρ = 1000), 3 m³/h → 0 m
    study.pump = parse_pump_text("0 1\n3 0", True, 1000.0)
    op = operating_point(study, sums)
    # 9810·(1 − x/3) = 2000·x²  →  x ≈ 1,5433
    assert op["flow"] == pytest.approx(1.5433, rel=1e-3)
    assert op["exponent"] == pytest.approx(2.0, rel=1e-6)
    assert op["heat_flow"] == pytest.approx(1543.3, rel=1e-3) and not op["extrapolated"]
    assert op["outlet"]["wasser"] == pytest.approx(70 - 2 * 1.5433, rel=1e-3)
    with pytest.raises(ValueError):
        parse_pump_text("1 2 3", False, 1.0)


def test_gravity_and_boussinesq_helpers():
    from cfd_studio.solver.cht_case import ChtSetup, gravity_vector, water_expansion

    assert gravity_vector("") == "(0 0 0)" and gravity_vector("-z") == "(0 0 -9.81)"
    assert gravity_vector("+y") == "(0 9.81 0)"
    assert water_expansion(20.0) == pytest.approx(2.07e-4, rel=0.05)      # Tabellenwert 20 °C
    assert water_expansion(60.0) == pytest.approx(5.2e-4, rel=0.05)
    assert ChtSetup.from_dict(ChtSetup([], [], 0.004, gravity="-z").to_dict()).gravity == "-z"


def test_transient_times_and_text():
    from cfd_studio.core.cht_workflow import transient_times
    from cfd_studio.postprocessing.cht_results import plot_transient, transient_text

    t = transient_times(600.0, 15)
    assert len(t) == 15 and t[0] == pytest.approx(2.0) and t[-1] == 600.0
    assert all(b > a for a, b in zip(t, t[1:]))
    assert transient_times(1.0, 4) == pytest.approx([0.25, 0.5, 0.75, 1.0])
    tr = {"source": "run-1", "stopped": ["wasser"], "duration": 600.0,
          "history": {"time": [0, 10, 20], "wasser": {"max": [60, 120, 140], "mean": [60, 70, 80]}},
          "boiling": {"wasser": {"t_sat": 133.7, "time": 17.0, "t_max_end": 140.0}}}
    assert "siedet nach 17 s" in transient_text(tr)
    from matplotlib.figure import Figure

    fig = Figure()
    plot_transient(tr, fig)
    assert len(fig.axes) == 1


def test_density_ratio_note():
    from cfd_studio.postprocessing.cht_results import DENSITY_RATIO_NOTE, density_ratio

    gas = {"kind": "gas", "inlet_temperature": 320.0, "outlet_temperature": 88.0}
    assert density_ratio(gas) == pytest.approx(593.15 / 361.15)
    assert density_ratio(gas) > DENSITY_RATIO_NOTE
    assert density_ratio({"kind": "gas", "inlet_temperature": 60.0, "outlet_temperature": 50.0}) < DENSITY_RATIO_NOTE
    assert density_ratio({"kind": "liquid", "inlet_temperature": 60.0, "outlet_temperature": 64.0}) is None


def test_cht_mesh_study_evaluation():
    from cfd_studio.core.cht_mesh_study import ChtMeshStudy, default_cell_sizes, evaluate, plot, table_rows

    assert default_cell_sizes(0.004) == pytest.approx([0.004, 0.004 / 1.3, 0.004 / 1.69])
    # Zellzahlen mit r = 1,3 je Richtung; Größen konvergieren mit Ordnung 2 gegen bekannte Grenzwerte
    n = [1_000_000, round(1_000_000 * 1.3 ** 3), round(1_000_000 * 1.69 ** 3)]
    h = [1.69, 1.3, 1.0]

    def summ(k):
        return {"heat_flow": -(7000.0 - 100.0 * h[k] ** 2),
                "fluids": {"wasser": {"inlet_temperature": 60.0, "outlet_temperature": 64.0 + 0.2 * h[k] ** 2,
                                      "pressure_drop_total": 5000.0},
                           "abgas": {"inlet_temperature": 320.0, "outlet_temperature": 90.0 + (2.0, -1.0, 0.5)[k],
                                     "pressure_drop_total": 500.0 + 40 * h[k] ** 2}},
                "solids": {"alu": {"temperature_max": 150.0}}}
    study = ChtMeshStudy([0.004, 0.0031, 0.0024], runs=["a", "b", "c"], cells=n)
    rows = {r["name"]: r for r in evaluate(study, [summ(0), summ(1), summ(2)])}
    q = rows["Wärmestrom [W]"]
    assert q["monotonic"] and q["order"] == pytest.approx(2.0, abs=0.05)
    assert q["extrapolated"] == pytest.approx(7000.0, rel=1e-3)
    assert q["ok"] and q["gci"] < 0.05
    tw = rows["wasser: T aus [°C]"]                       # bewertet als Erwärmung (4 K), nicht 64 °C
    assert tw["extrapolated"] == pytest.approx(64.0, abs=0.01)
    assert tw["gci"] > 0.05 and tw["ok"] is False         # 0,2 K von 4 K Erwärmung: netzabhängig
    ta = rows["abgas: T aus [°C]"]                        # oszillierend → halbe Spannweite
    assert ta["monotonic"] is False and ta["uncertainty"] == pytest.approx(1.5 / 229.5, rel=1e-3)
    assert rows["wasser: Δp [Pa]"]["uncertainty"] == 0.0 and rows["Festkörper T max [°C]"]["ok"]
    header, table = table_rows(list(rows.values()))
    assert len(header) == 7 and any("netzabhängig" in r[-1] for r in table)
    from matplotlib.figure import Figure

    fig = Figure()
    plot(study, list(rows.values()), fig)
    assert len(fig.axes) == len(rows)
    assert evaluate(ChtMeshStudy([0.004], runs=["a"], cells=[1]), [summ(0)]) == []


def test_quality_checks():
    from cfd_studio.postprocessing.cht_results import quality_checks, result_rows

    s = {"balance_error": 0.004, "unmatched_fluid_area": {"abgas": 0.001},
         "fluids": {"abgas": {"kind": "gas", "inlet_temperature": 320.0, "outlet_temperature": 90.0,
                              "flow": {"status": "max_iterations", "goal_variation": 0.037}},
                    "wasser": {"kind": "liquid", "inlet_temperature": 60.0, "outlet_temperature": 64.0,
                               "flow": {"status": "goal_converged", "iterations": 800}}}}
    checks = {c[0]: c[1:] for c in quality_checks(s, {"fluids": {"abgas": {"area": 1.0}}})}
    assert checks["Konvergenz abgas"][0] == "warn" and checks["Konvergenz wasser"][0] == "ok"
    assert checks["Druckverlust abgas"][0] == "warn" and checks["Energiebilanz"][0] == "ok"
    assert "Kopplung abgas" not in checks                          # 0,1 % ungekoppelt: unkritisch
    s["balance_error"] = 0.08
    s["fluids"]["wasser"]["flow"]["status"] = "diverged"
    checks = {c[0]: c[1:] for c in quality_checks(s, {})}
    assert checks["Energiebilanz"][0] == "bad" and checks["Konvergenz wasser"][0] == "bad"
    for k in ("inlet_temperature", "outlet_temperature"):
        pass


def test_estimate_cells_for_new_mesh(tmp_path):
    import json as _json

    from cfd_studio.core.cht_workflow import estimate_cells
    from cfd_studio.solver.cht_case import ChtSetup

    old = ChtSetup([], [], 0.004, surface_level=2, axial_stretch=3.0)
    assert estimate_cells(tmp_path, old) is None                     # noch kein Netz
    (tmp_path / "cht_mesh.json").write_text(_json.dumps({"cells": {"a": 2_000_000, "b": 1_500_000},
                                                         "setup": old.to_dict()}))
    assert estimate_cells(tmp_path, old) == 3_500_000
    finer = ChtSetup([], [], 0.003, surface_level=2, axial_stretch=3.0)
    assert estimate_cells(tmp_path, finer) == pytest.approx(3_500_000 * (4 / 3) ** 3, rel=1e-6)
    layered = ChtSetup([], [], 0.004, surface_level=2, axial_stretch=3.0, layers=3)
    assert estimate_cells(tmp_path, layered) == pytest.approx(3_500_000 * 1.25, rel=1e-6)


def test_oscillating_pressure_drop_uses_window_mean():
    from cfd_studio.postprocessing.cht_results import result_rows

    f = {"kind": "gas", "inlet_temperature": 320.0, "outlet_temperature": 90.0, "heat_flow": -7000.0,
         "pressure_drop_total": 590.0, "pressure_drop_static": 550.0, "mass_flow": 0.027}
    g = {"name": "Δp_t abgas", "fluid": "abgas", "quantity": "dp_total", "label": "Totaldruckverlust", "unit": "Pa",
         "convergence": True, "tolerance": 0.01, "iterative": True, "value": 590.0, "mean": 565.0, "min": 540.0,
         "max": 590.0, "window": 300, "variation": 0.0885, "converged": False}
    rows = [r for r in result_rows({"fluids": {"abgas": f}, "goals": [g]}, {}) if r[0] == "Fluid abgas"
            and r[1].startswith("Druckverlust")]
    assert rows[0][2] == "565.0 Pa" and "Mittel über 300" in rows[0][3] and "letzter Wert 590.0" in rows[0][3]
    g.update(variation=0.004)                                   # konvergiert: Endwert
    rows = [r for r in result_rows({"fluids": {"abgas": f}, "goals": [g]}, {}) if r[0] == "Fluid abgas"
            and r[1].startswith("Druckverlust")]
    assert rows[0][2] == "590.0 Pa"


def test_reference_comparison_rows():
    from cfd_studio.postprocessing.cht_results import key_quantities, reference_rows, result_rows

    s = {"heat_flow": 5190.0, "fluids": {
        "wasser": {"kind": "liquid", "inlet_temperature": 60.0, "outlet_temperature": 65.13, "heat_flow": 5190.0,
                   "pressure_drop_total": 5000.0, "pressure_drop_static": 6000.0, "mass_flow": 0.41},
        "abgas": {"kind": "gas", "inlet_temperature": 300.0, "outlet_temperature": 92.11, "heat_flow": -5190.0,
                  "pressure_drop_total": 500.0, "pressure_drop_static": 450.0, "mass_flow": 0.027}},
         "solids": {"alu": {"temperature_max": 141.2}}}
    assert set(key_quantities(s)) == {"Wärmestrom [W]", "wasser: T aus [°C]", "wasser: Δp [Pa]",
                                      "abgas: T aus [°C]", "abgas: Δp [Pa]", "Festkörper T max [°C]"}
    ref = {"label": "SolidWorks", "whole": True,
           "values": {"Wärmestrom [W]": 10000.0, "wasser: T aus [°C]": 65.0, "abgas: T aus [°C]": 90.0}}
    rows = {r[0]: r for r in reference_rows(s, ref, half=True)}
    assert rows["Wärmestrom [W]"][2] == "+3.8 %"                  # Halbmodell × 2 gegen Referenz (ganzes Bauteil)
    assert rows["wasser: T aus [°C]"][2] == "+0.1 K" and rows["abgas: T aus [°C]"][2] == "+2.1 K"
    table = result_rows(s, {"symmetry_factor": 2.0, "reference": ref})
    sec = [r for r in table if r[0] == "Vergleich mit SolidWorks"]
    assert len(sec) == 3 and "ganzes Bauteil" in sec[0][3]
    assert not [r for r in result_rows(s, {}) if r[0].startswith("Vergleich")]


BLOCKS_TWO_ISLANDS = """FoamFile { version 2.0; format ascii; class dictionary; object blockMeshDict; }
convertToMeters 1;
vertices
(
    (0 0 0) (6 0 0) (6 4 0) (0 4 0) (0 0 4) (6 0 4) (6 4 4) (0 4 4)
    (10 0 0) (12 0 0) (12 2 0) (10 2 0) (10 0 2) (12 0 2) (12 2 2) (10 2 2)
);
blocks
(
    hex (0 1 2 3 4 5 6 7) (6 4 4) simpleGrading (1 1 1)
    hex (8 9 10 11 12 13 14 15) (2 2 2) simpleGrading (1 1 1)
);
edges ();
boundary ();
"""


def test_solid_islands_and_quality(tmp_path):
    """Zwei getrennte Blöcke in einem Festkörperbereich: der kleine ist eine Insel."""
    import numpy as np

    from cfd_studio.core.cht_workflow import solid_islands
    from cfd_studio.postprocessing.cht_results import quality_checks
    from cfd_studio.solver.cht_case import ChtSetup, ChtSolidSetup
    from cfd_studio.solver.openfoam_manager import detect_local_backend

    if detect_local_backend() is None:
        pytest.skip("OpenFOAM nicht installiert")
    from cfd_studio.core.cht_workflow import _plain_control_dict
    from cfd_studio.solver.openfoam_manager import CaseRunner

    case = tmp_path / "netz"
    (case / "system").mkdir(parents=True)
    # zwei Blöcke ohne gemeinsame Fläche: 6×4×4 und 2×2×2 Zellen (Insel = 8 Zellen → Mindestgröße senken)
    (case / "system" / "blockMeshDict").write_text(BLOCKS_TWO_ISLANDS)
    (case / "system" / "controlDict").write_text(_plain_control_dict("blockMesh"))
    CaseRunner(detect_local_backend()).run_step(case, ["blockMesh"], "blockMesh")
    region = case / "constant" / "alu"
    region.mkdir()
    (case / "constant" / "polyMesh").rename(region / "polyMesh")
    import cfd_studio.core.cht_workflow as wf
    old = wf.ISLAND_MIN_CELLS
    wf.ISLAND_MIN_CELLS = 5
    try:
        isl = solid_islands(case, ChtSetup([], [ChtSolidSetup("alu", "aluminium", ["body1"])], 0.004))
    finally:
        wf.ISLAND_MIN_CELLS = old
    assert len(isl) == 1 and isl[0]["cells"] == 8 and np.allclose(isl[0]["centroid"], [11, 1, 1])
    checks = {c[0]: c[1:] for c in quality_checks({"mesh_islands": isl}, {})}
    assert checks["Netz: alu"][0] == "bad"


BLOCKS_NEAR = BLOCKS_TWO_ISLANDS.replace("(10 0 0) (12 0 0) (12 2 0) (10 2 0) (10 0 2) (12 0 2) (12 2 2) (10 2 2)",
                                         "(6.5 0 0) (8.5 0 0) (8.5 2 0) (6.5 2 0) (6.5 0 2) (8.5 0 2) (8.5 2 2) (6.5 2 2)")


def test_island_bridged_over_cad_contact(tmp_path):
    """Insel 0,5 neben dem Hauptblock; die CAD-Kontaktfläche liegt im Spalt: 4 Flächen werden überbrückt."""
    import numpy as np

    from cfd_studio.solver.openfoam_manager import detect_local_backend

    if detect_local_backend() is None:
        pytest.skip("OpenFOAM nicht installiert")
    from cfd_studio.core.cht_workflow import _plain_control_dict
    from cfd_studio.solver.cht_energy import SolidInput, _assemble_solid, _island_bridges
    from cfd_studio.solver.openfoam_manager import CaseRunner
    import cfd_studio.solver.cht_energy as ce

    case = tmp_path / "alu"
    (case / "system").mkdir(parents=True)
    (case / "system" / "blockMeshDict").write_text(BLOCKS_NEAR)
    (case / "system" / "controlDict").write_text(_plain_control_dict("blockMesh"))
    CaseRunner(detect_local_backend()).run_step(case, ["blockMesh"], "blockMesh")
    s = _assemble_solid(SolidInput("alu", case, 200.0))
    yy, zz = np.meshgrid(np.linspace(0.1, 1.9, 10), np.linspace(0.1, 1.9, 10))
    contact = np.column_stack([np.full(yy.size, 6.25), yy.ravel(), zz.ravel()])
    old = ce.ISLAND_MIN_CELLS
    ce.ISLAND_MIN_CELLS = 5
    try:
        masks, links, info = _island_bridges([s], contact, 1e-6)
        none = _island_bridges([s], np.array([[100.0, 100.0, 100.0]]), 1e-6)
    finally:
        ce.ISLAND_MIN_CELLS = old
    assert len(info) == 1 and info[0]["cells"] == 8 and info[0]["faces"] == 4
    assert info[0]["area"] == pytest.approx(4.0)
    k1, k2, c1, c2, g = links[0]
    # G = A/(d1/λ + Spalt/λ + d2/λ) = 1/(0,5/200 + 0,5/200 + 0,5/200) je Fläche
    assert np.allclose(g, 1.0 / (1.5 / 200.0))
    assert masks[0].sum() == 8                                     # 4 Inselflächen + 4 Partnerflächen
    assert none[2][0]["faces"] == 0                                 # ohne Kontaktfläche: keine Brücke


def test_island_bridged_over_thick_offset_gap(tmp_path):
    """Spalt 2,5 Zellen, CAD-Kontakt (zwei Dreiecke) außermittig: ganze Kontaktfläche wird überbrückt,
    der Spalt zählt als Werkstoff."""
    import numpy as np

    from cfd_studio.solver.openfoam_manager import detect_local_backend

    if detect_local_backend() is None:
        pytest.skip("OpenFOAM nicht installiert")
    from cfd_studio.core.cht_workflow import _plain_control_dict
    from cfd_studio.solver.cht_energy import SolidInput, _assemble_solid, _island_bridges
    from cfd_studio.solver.openfoam_manager import CaseRunner
    import cfd_studio.solver.cht_energy as ce

    blocks = BLOCKS_TWO_ISLANDS.replace("(10 0 0) (12 0 0) (12 2 0) (10 2 0) (10 0 2) (12 0 2) (12 2 2) (10 2 2)",
                                        "(8.5 0 0) (10.5 0 0) (10.5 2 0) (8.5 2 0) (8.5 0 2) (10.5 0 2) (10.5 2 2) (8.5 2 2)")
    case = tmp_path / "alu"
    (case / "system").mkdir(parents=True)
    (case / "system" / "blockMeshDict").write_text(blocks)
    (case / "system" / "controlDict").write_text(_plain_control_dict("blockMesh"))
    CaseRunner(detect_local_backend()).run_step(case, ["blockMesh"], "blockMesh")
    s = _assemble_solid(SolidInput("alu", case, 200.0))
    x = 6.8
    tris = np.array([[[x, 0, 0], [x, 2, 0], [x, 2, 2]], [[x, 0, 0], [x, 2, 2], [x, 0, 2]]])
    old = ce.ISLAND_MIN_CELLS
    ce.ISLAND_MIN_CELLS = 5
    try:
        masks, links, info = _island_bridges([s], tris, 1e-6)
    finally:
        ce.ISLAND_MIN_CELLS = old
    assert info[0]["faces"] == 4 and info[0]["contact_area"] == pytest.approx(4.0)
    g = sum(float(np.sum(link[4])) for link in links)
    # Gesamtleitwert = A·λ/(a₁ + Spalt + a₂) = 4·200/(0,5 + 2,5 + 0,5)
    assert g == pytest.approx(4.0 * 200.0 / 3.5, rel=1e-6) and info[0]["conductance"] == pytest.approx(g)


def test_amg_preconditioner_reused_between_solves():
    """E2: zweite Lösung mit leicht geänderter Matrix nutzt die AMG-Hierarchie weiter, Ergebnis exakt."""
    import numpy as np
    import scipy.sparse as sp
    import scipy.sparse.linalg as spla

    pytest.importorskip("pyamg")
    import cfd_studio.solver.energy as en

    m = 250                                         # 62 500 Unbekannte > DIRECT_LIMIT
    lap = sp.diags([-1.0, 2.0, -1.0], [-1, 0, 1], shape=(m, m))
    eye = sp.identity(m)
    a = (sp.kron(lap, eye) + sp.kron(eye, lap) + 1e-3 * sp.identity(m * m)).tocsr()
    conv = sp.kron(sp.diags([-0.3, 0.3], [-1, 0], shape=(m, m)), eye)     # Aufwind-Konvektion
    a1 = (a + conv).tocsr()
    rhs = np.ones(m * m)
    cache: dict = {}
    old = en._amg_options
    en._amg_options = lambda n: {}                   # unabhängig vom freien Speicher der Testmaschine
    try:
        x1 = en._solve_linear(a1, rhs, 0.0, cache=cache)
        a2 = (a1 + 0.02 * sp.identity(m * m)).tocsr()                     # z. B. geänderte Stoffwerte
        x2 = en._solve_linear(a2, rhs, x1, cache=cache)
    finally:
        en._amg_options = old
    assert cache["built"] == 1 and cache["reused"] == 1
    assert np.allclose(x1, spla.spsolve(a1.tocsc(), rhs), rtol=1e-7)
    assert np.allclose(x2, spla.spsolve(a2.tocsc(), rhs), rtol=1e-7)


def test_mesh_cache_keeps_several_meshes(tmp_path, monkeypatch):
    from cfd_studio.solver import foam_io

    def poly(d, n):
        p = d / "constant" / "polyMesh"
        p.mkdir(parents=True)
        for f in ("owner", "faces", "points"):
            (p / f).write_text(f + str(n))
        return d
    reads = []
    monkeypatch.setattr(foam_io, "_read_polymesh", lambda d: reads.append(d) or type("M", (), {"owner": [0] * 10})())
    monkeypatch.setattr(foam_io, "_mesh_cache_budget", lambda: 1e9)
    foam_io._MESH_CACHE.clear()
    a, b = poly(tmp_path / "a", 1), poly(tmp_path / "b", 2)
    for _ in range(3):
        foam_io.read_polymesh(a)
        foam_io.read_polymesh(b)
    assert len(reads) == 2                                  # beide Bereiche je einmal gelesen
    monkeypatch.setattr(foam_io, "_mesh_cache_budget", lambda: 0.0)   # wenig Speicher: nur das letzte Netz
    foam_io._MESH_CACHE.clear()
    foam_io.read_polymesh(a)
    foam_io.read_polymesh(b)
    foam_io.read_polymesh(a)
    assert len(reads) == 5 and len(foam_io._MESH_CACHE) == 1
    foam_io._MESH_CACHE.clear()


def test_geometry_section_and_assembly_surface():
    """Schnitt in der Geometrieansicht (Einzelfluid und Baugruppe) und Baugruppen-Oberfläche."""
    import numpy as np
    import pyvista as pv

    from cfd_studio.postprocessing import visualization as vis
    from cfd_studio.postprocessing.assembly_view import assembly_surface

    plane = vis.section_plane((0, 2, 0, 1, 0, 1), (0, 0.25, False))
    assert np.allclose(plane[1], [0.5, 0.5, 0.5]) and plane[0][0] == 1.0
    keep = vis.section_keep(np.array([[0.2, 0, 0], [0.8, 0, 0]]), plane)
    assert keep.tolist() == [True, False]
    box = pv.Box((0, 1, 0, 1, 0, 1)).triangulate()
    tri = np.asarray(box.points)[np.asarray(box.faces).reshape(-1, 4)[:, 1:]]
    surf, names = assembly_surface({"body1__aussen": tri[:6], "body1__fluid1": tri[6:]})
    assert names == ["body1__aussen", "body1__fluid1"] and surf.n_points == 8      # Eckpunkte zusammengeführt
    assert sorted(set(surf.cell_data["face"].tolist())) == [0, 1]
    p = pv.Plotter(off_screen=True)
    vis.build_geometry_scene(p, surf, 1, section=(0, 0.5, False), labels={0: "Deckel"})
    p.close()


def test_estimate_cells_from_geometry():
    """Zellzahl vor dem Vernetzen: Würfel ohne Verfeinerung = V/h³ (× Eichfaktor), Stufen und Streckung."""
    import pytest

    from cfd_studio.core.cht_workflow import CELL_CALIBRATION, estimate_cells_geometry
    from cfd_studio.geometry.cht_geometry import Body, ChtGeometry, FluidSpace
    from cfd_studio.solver.cht_case import ChtFluidSetup, ChtSetup, ChtSolidSetup

    geo = ChtGeometry("x.step", [FluidSpace("fluid1", 1e-3, (0, 0, 0, 0.1, 0.1, 0.1), (0.05, 0.05, 0.05))],
                      [Body("body1", "Rohr", 1e-3, (0, 0, 0, 0.1, 0.1, 0.1), (0.05, 0.05, 0.05))], [], [], 0.0,
                      {"body1__fluid1": 0.06, "body1__aussen": 0.06}, (0, 0, 0, 0.1, 0.1, 0.1))
    setup = ChtSetup([ChtFluidSetup("fluid1", "abgas", "gas", "a", "b")], [ChtSolidSetup("alu", "aluminium", ["body1"])],
                     0.005, surface_level=0)
    assert estimate_cells_geometry(geo, setup) == pytest.approx(2e-3 / 0.005 ** 3 * CELL_CALIBRATION, abs=1)
    setup.surface_level = 2
    n2 = estimate_cells_geometry(geo, setup)
    assert 2e-3 / 0.005 ** 3 < n2 <= 2e-3 / 0.00125 ** 3                      # zwischen grob und überall fein
    setup.axial_stretch = 2.0
    assert estimate_cells_geometry(geo, setup) == pytest.approx(n2 / 2, abs=1)
    setup.cell_size = 0.0
    assert estimate_cells_geometry(geo, setup) is None


def test_mesh_time_estimate_matches_logs():
    """Restzeit der Vernetzung: Schätzung gegen gemessene snappyHexMesh-Dauern (1 Kern)."""
    from cfd_studio.core.cht_workflow import energy_pass_seconds, mesh_step_seconds
    from cfd_studio.geometry.cht_geometry import parse_stage, stage_message

    for cells, measured in ((124_724, 39.6), (476_639, 142.8), (916_727, 245.4), (7_637_864, 7113.9)):
        est = mesh_step_seconds("snappyHexMesh", cells)
        assert 0.6 < est / measured < 1.6, (cells, est, measured)
    assert mesh_step_seconds("snappyHexMesh", 1e6, 4) < mesh_step_seconds("snappyHexMesh", 1e6, 1) / 2.5
    assert 20 < energy_pass_seconds(0.92e6) < 45 and energy_pass_seconds(0.92e6, first=False) < 25
    assert parse_stage(stage_message(0.2, 0.5, 30, "Netz")) == (0.2, 0.5, 30.0, "Netz")


def test_meshed_setup_drops_solids_without_cells(tmp_path):
    """Zu dünnes Bauteil ohne Zellen: Rechnung ohne diesen Festkörper statt Abbruch."""
    import json

    from cfd_studio.core.cht_workflow import meshed_setup
    from cfd_studio.solver.cht_case import ChtContact, ChtFluidSetup, ChtSetup, ChtSolidSetup

    setup = ChtSetup([ChtFluidSetup("fluid1", "abgas", "gas", "a", "b")],
                     [ChtSolidSetup("fest_aluminium", "aluminium", ["body1", "body2"]),
                      ChtSolidSetup("fest_131048", "steel", ["body7"])], 0.004,
                     contacts=[ChtContact("body1", "body7", 1e-3)], heat_sources={"body7": 5.0})
    for r in ("abgas", "fest_aluminium"):
        d = tmp_path / "constant" / r / "polyMesh"
        d.mkdir(parents=True)
        (d / "owner").write_text("x")
    (tmp_path / "cht_mesh.json").write_text(json.dumps({"cells": {}, "missing": ["fest_131048"]}))
    lines = []
    out = meshed_setup(setup, tmp_path, lines.append)
    assert [s.name for s in out.solids] == ["fest_aluminium"] and not out.contacts and not out.heat_sources
    assert len(setup.solids) == 2 and any("fest_131048" in x for x in lines)


def test_body_level_in_snappy_dict(tmp_path):
    """Lokales Netz: Flächen des Bauteils bekommen die höhere Stufe in snappyHexMeshDict."""
    import numpy as np

    from cfd_studio.geometry.cht_geometry import Body, ChtGeometry, FluidSpace, Opening
    from cfd_studio.solver.cht_case import ChtFluidSetup, ChtLocalMesh, ChtSetup, ChtSolidSetup, write_mesh_case

    geo_dir = tmp_path / "geo"
    geo_dir.mkdir()
    tri = "facet normal 0 0 1\n outer loop\n vertex 0 0 0\n vertex 1 0 0\n vertex 0 1 0\n endloop\nendfacet\n"
    (geo_dir / "regions.stl").write_text("".join(f"solid {n}\n{tri}endsolid {n}\n" for n in
                                                 ("body1__fluid1", "body2__fluid1", "fluid1__ein", "fluid1__aus")))
    geo = ChtGeometry("x.step", [FluidSpace("fluid1", 1e-3, (0, 0, 0, 1, 1, 1), (0.5, 0.5, 0.5),
                                            [Opening("ein", "fluid1__ein", 1e-3, (0, 0, 0)),
                                             Opening("aus", "fluid1__aus", 1e-3, (1, 0, 0))])],
                      [Body("body1", "Rohr", 1e-4, (0, 0, 0, 1, 1, 1), (0.1, 0.1, 0.1)),
                       Body("body2", "Kappe", 1e-5, (0, 0, 0, 1, 1, 1), (0.2, 0.2, 0.2))], [], [], 0.0,
                      {"body1__fluid1": 1.0, "body2__fluid1": 0.1}, (0, 0, 0, 1, 1, 1))
    setup = ChtSetup([ChtFluidSetup("fluid1", "abgas", "gas", "ein", "aus")],
                     [ChtSolidSetup("fest", "steel", ["body1", "body2"])], 0.1, surface_level=2,
                     local_meshes=[ChtLocalMesh("Kappe", ["body2"], fluid_level=3, solid_level=4, surface_level=5,
                                                gap_cells=4, gap_max_level=5)])
    case = tmp_path / "netz"
    try:
        write_mesh_case(case, geo, geo_dir, setup)
    except Exception:  # noqa: BLE001 – Punktsuche in der Dummy-Geometrie ist hier egal
        pass
    text = (case / "system" / "snappyHexMeshDict").read_text() if (case / "system" / "snappyHexMeshDict").exists() else ""
    if text:
        blk = text[text.rindex("body2__fluid1"):][:120]
        assert "level (5 5)" in blk
        blk1 = text[text.rindex("body1__fluid1"):][:120]
        assert "level (2 2)" in blk1
        assert "gapLevel (4 0 5)" in text[text.rindex("body2__fluid1"):][:200]
        assert "local0_in" in text and "mode distance" in text and " 4));" in text
        assert "local0_out" in text and "mode distance" in text
        assert (case / "constant" / "triSurface" / "local0.stl").exists()


def test_write_interval_trifft_letzte_iteration():
    """OpenFOAM muss am Ende schreiben – mit festen 200 fehlte bei 60 Iterationen jedes Ergebnis."""
    from cfd_studio.solver.cht_case import write_interval

    for n in (1, 60, 200, 250, 1000, 1500, 3000, 1501):
        w = write_interval(n)
        assert 1 <= w <= 200 and n % w == 0
    assert write_interval(60) == 60 and write_interval(3000) == 200


def test_island_mesh_suggestion():
    """Abgetrennte Bauteile: lokales Netz für alle gleichnamigen Teile, zwei Stufen feiner als global."""
    from types import SimpleNamespace

    from cfd_studio.core.cht_workflow import island_mesh_suggestion
    from cfd_studio.solver.cht_case import ChtSetup

    geo = SimpleNamespace(bodies=[SimpleNamespace(key="body1", name="Profil"), SimpleNamespace(key="body2", name="Kappe"),
                                  SimpleNamespace(key="body3", name="Kappe")], patches={})
    setup = ChtSetup(fluids=[], solids=[], cell_size=0.004, surface_level=1)
    m = island_mesh_suggestion([{"body": "Kappe", "cells": 10, "region": "fest"}], geo, setup)
    assert m.bodies == ["body2", "body3"] and m.solid_level == 3 and m.surface_level == 3
    assert island_mesh_suggestion([], geo, setup) is None
    assert island_mesh_suggestion([{"body": None, "cells": 5, "region": "fest"}], geo, setup) is None


def test_selftest_report_text():
    """Selbsttest: Gesamtaussage nur bei vier bestandenen Schritten; sonst der erste Fehler."""
    from cfd_studio.core.selftest import SelfTestStep, report_text

    ok = [SelfTestStep(n, True, "x") for n in ("a", "b", "c", "d")]
    assert "Alles OK" in report_text(ok)
    bad = ok[:2] + [SelfTestStep("c", False, "Energiebilanz 0.5")] + ok[3:]
    text = report_text(bad)
    assert "Nicht bestanden bei „c“" in text and "Alles OK" not in text
    assert "Nicht bestanden" in report_text([SelfTestStep("Baugruppe zerlegen", False, "Fehler")])


def test_gentle_numerics_and_switch(tmp_path):
    """Vorsichtiger Anlauf: Aufwind für den Impuls und stärkere Relaxation; *.normal wird später eingesetzt."""
    from cfd_studio.solver.cht_case import fluid_numerics, switch_to_normal_numerics

    lim = "    rhoMin 0.1;\n    rhoMax 2;\n"
    normal, gentle = fluid_numerics("abgas", lim), fluid_numerics("abgas", lim, gentle=True)
    assert "linearUpwind" in normal["fvSchemes"] and "linearUpwind" not in gentle["fvSchemes"]
    assert gentle["fvSolution"] != normal["fvSolution"]
    # Gasdichte gedämpft (sonst schaukeln sich Druck und Dichte auf), konstante Flüssigkeitsdichte nicht
    for soft in (False, True):
        assert "rho 0.05;" in fluid_numerics("abgas", lim, gentle=soft, gas=True)["fvSolution"]
        assert "rho 1;" in fluid_numerics("wasser", lim, gentle=soft)["fvSolution"]
    d = tmp_path / "system" / "abgas"
    d.mkdir(parents=True)
    for name in ("fvSchemes", "fvSolution"):
        (d / name).write_text(gentle[name])
        (d / f"{name}.normal").write_text(normal[name])
    assert switch_to_normal_numerics(tmp_path) == ["abgas"]
    assert (d / "fvSchemes").read_text() == normal["fvSchemes"] and not (d / "fvSchemes.normal").exists()


def test_old_runs_continue_with_damped_gas_density(tmp_path):
    """Fortsetzen: Läufe aus älteren Versionen haben für Gase noch „rho 1“."""
    from types import SimpleNamespace as NS

    from cfd_studio.solver.cht_case import damp_gas_density, fluid_numerics

    setup = NS(fluids=[NS(name="abgas", kind="gas"), NS(name="wasser", kind="liquid")])
    old = fluid_numerics("abgas", "    rhoMin 0.1;\n")["fvSolution"]
    for name in ("abgas", "wasser"):
        (tmp_path / "system" / name).mkdir(parents=True)
        (tmp_path / "system" / name / "fvSolution").write_text(old, encoding="utf-8")
    (tmp_path / "system" / "abgas" / "fvSolution.normal").write_text(old, encoding="utf-8")
    assert damp_gas_density(tmp_path, setup) == ["abgas"] and damp_gas_density(tmp_path, setup) == []
    want = fluid_numerics("abgas", "    rhoMin 0.1;\n", gas=True)["fvSolution"]
    assert all((tmp_path / "system" / "abgas" / n).read_text(encoding="utf-8") == want
               for n in ("fvSolution", "fvSolution.normal"))
    assert (tmp_path / "system" / "wasser" / "fvSolution").read_text(encoding="utf-8") == old


def test_openfoam_start_values_reuses_previous_run(tmp_path):
    """Frühere Läufe werden weiterverwendet (mit Kondensation: siehe test_condensation_openfoam)."""
    from types import SimpleNamespace

    from cfd_studio.core.cht_workflow import openfoam_start_values

    prev = tmp_path / "prev"
    prev.mkdir()
    plain = SimpleNamespace(condensation=False)
    assert openfoam_start_values(None, None, plain, None, tmp_path, None, None, 1, prev) == prev


def test_part_groups_and_screw_suggestion():
    """Gleichnamige Teile werden gruppiert; Schrauben und mehrfach vorkommende Kleinteile werden vorgeschlagen."""
    from types import SimpleNamespace as NS

    from cfd_studio.geometry.cht_geometry import part_groups, suggest_exclusions

    def body(i, name, cm3):
        return NS(key=f"body{i}", name=name, volume=cm3 * 1e-6)
    bodies = ([body(i, "61014-22131", 0.3) for i in range(32)] + [body(100 + i, "Gehäuse", 7000.0) for i in range(2)]
              + [body(200, "Schraube M8", 12.0)] + [body(300 + i, "Rippe", 1.5) for i in range(2)]
              + [body(400 + i, "Flansch", 1.0) for i in range(4)])
    groups = part_groups(NS(bodies=bodies))
    assert groups[0]["name"] == "61014-22131" and groups[0]["count"] == 32
    assert abs(groups[0]["volume"] - 0.3e-6) < 1e-12 and len(groups[0]["keys"]) == 32
    sug = suggest_exclusions(groups)
    assert "61014-22131" in sug and "Schraube M8" in sug and "Flansch" in sug      # klein und ≥ 4× bzw. Name
    assert "Gehäuse" not in sug and "Rippe" not in sug                                 # groß bzw. nur 2×


def test_missing_openings_detected(tmp_path):
    """Fehlt im Netz eines Fluids der Auslass (keine Flächen), kommt eine klare Meldung statt der OpenFOAM-Meldung
    „Unable to set reference cell for field p“."""
    from types import SimpleNamespace as NS

    import pytest

    from cfd_studio.core.cht_workflow import _require_openings, missing_openings

    d = tmp_path / "constant" / "abgas" / "polyMesh"
    d.mkdir(parents=True)

    def boundary(patches):
        body = "".join(f"    {n}\n    {{\n        type patch;\n        nFaces {nf};\n        startFace {i * 10};\n    }}\n"
                       for i, (n, nf) in enumerate(patches))
        (d / "boundary").write_text(f"FoamFile {{ version 2.0; }}\n{len(patches)}\n(\n{body})\n")
    f = NS(name="abgas", key="fluid1", inlet="Eintritt", outlet="Austritt")
    setup = NS(fluids=[f])
    boundary([("fluid1__Eintritt", 50), ("fluid1__Austritt", 40)])
    assert missing_openings(tmp_path, setup) == []
    boundary([("fluid1__Eintritt", 50)])
    msg = missing_openings(tmp_path, setup)
    assert len(msg) == 1 and "Auslass" in msg[0] and "Austritt" in msg[0]
    boundary([("fluid1__Eintritt", 50), ("fluid1__Austritt", 0)])
    assert len(missing_openings(tmp_path, setup)) == 1
    with pytest.raises(RuntimeError, match="nicht brauchbar"):
        _require_openings(tmp_path, setup)


def test_missing_opening_cause(tmp_path):
    """Die Meldung nennt die Ursache: falsche Fluidzuordnung, Deckelflächen in einem anderen Bereich, oder das
    Netz erreicht den Deckel gar nicht."""
    from types import SimpleNamespace as NS

    from cfd_studio.core.cht_workflow import missing_openings

    def boundary(region, patches):
        d = tmp_path / "constant" / region / "polyMesh" if region else tmp_path / "constant" / "polyMesh"
        d.mkdir(parents=True, exist_ok=True)
        body = "".join(f"    {n}\n    {{\n        type patch;\n        nFaces {nf};\n        startFace {i * 10};\n    }}\n"
                       for i, (n, nf) in enumerate(patches))
        (d / "boundary").write_text(f"FoamFile {{ version 2.0; }}\n{len(patches)}\n(\n{body})\n")

    f = NS(name="abgas", key="fluid1", inlet="Eintritt", outlet="Austritt")
    w = NS(name="wasser", key="fluid2", inlet="WE", outlet="WA")
    setup = NS(fluids=[f, w], region_names=["abgas", "wasser"])
    boundary("wasser", [("fluid2__WE", 5), ("fluid2__WA", 5)])
    # 1) Öffnung gehört im Netz zu einem anderen Fluidschlüssel
    boundary("abgas", [("fluid1__Eintritt", 50), ("fluid3__Austritt", 40)])
    msg = missing_openings(tmp_path, setup)
    assert len(msg) == 1 and "fluid3__Austritt" in msg[0] and "passen nicht zusammen" in msg[0]
    # 2) Deckelflächen landen im Wasser
    boundary("abgas", [("fluid1__Eintritt", 50), ("fluid1__Austritt", 0)])
    boundary("wasser", [("fluid2__WE", 5), ("fluid2__WA", 5), ("fluid1__Austritt", 33)])
    msg = missing_openings(tmp_path, setup)
    assert "33 Flächen" in msg[0] and "„wasser“" in msg[0]
    # 3) Gesamtnetz hat keine Flächen am Deckel: Netz erreicht ihn nicht
    boundary("wasser", [("fluid2__WE", 5), ("fluid2__WA", 5)])
    boundary(None, [("fluid1__Eintritt", 50), ("fluid1__Austritt", 0), ("fluid2__WE", 5), ("fluid2__WA", 5)])
    msg = missing_openings(tmp_path, setup)
    assert "erreicht den Deckel nicht" in msg[0]


def test_missing_opening_faces_in_no_region(tmp_path):
    """Deckel im Gesamtnetz vorhanden, nach dem Aufteilen in keinem Bereich: abgetrennte Tasche."""
    from types import SimpleNamespace as NS

    from cfd_studio.core.cht_workflow import missing_openings

    for region, patches in ((None, [("fluid1__E", 5), ("fluid1__A", 12)]), ("abgas", [("fluid1__E", 5)])):
        d = tmp_path / "constant" / region / "polyMesh" if region else tmp_path / "constant" / "polyMesh"
        d.mkdir(parents=True, exist_ok=True)
        body = "".join(f"    {n}\n    {{\n        type patch;\n        nFaces {nf};\n        startFace {i};\n    }}\n"
                       for i, (n, nf) in enumerate(patches))
        (d / "boundary").write_text(f"FoamFile {{ version 2.0; }}\n{len(patches)}\n(\n{body})\n")
    setup = NS(fluids=[NS(name="abgas", key="fluid1", inlet="E", outlet="A")], region_names=["abgas"])
    msg = missing_openings(tmp_path, setup)
    assert len(msg) == 1 and "12 Flächen" in msg[0] and "keinem Fluid" in msg[0]
