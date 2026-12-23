"""Energiegleichung auf einem synthetischen Kanal (N Würfelzellen in x).

Exakt prüfbar: adiabat → T = T_ein; Wärmestromvorgabe → T_aus = T_ein +
q·A/(ṁ·c_p); Wandtemperatur → Energiebilanz und monotone Annäherung.
"""

import math

import numpy as np
import pytest

from cfd_studio.physics.materials import Fluid, water
from cfd_studio.physics.models import FlowSettings, Severity
from cfd_studio.physics.thermal import ThermalSettings, check_thermal, richardson
from cfd_studio.solver import foam_io
from cfd_studio.solver.energy import jayatilleke_p, solve_energy, t_plus

HEADER = "FoamFile\n{{\n    version 2.0;\n    format ascii;\n    class {cls};\n    object {obj};\n}}\n"
N = 10


def _write(path, cls, obj, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(HEADER.format(cls=cls, obj=obj) + body)


def _channel(case, n=N, u=0.01):
    pts = [(x, y, z) for z in (0, 1) for y in (0, 1) for x in range(n + 1)]
    idx = {p: i for i, p in enumerate(pts)}
    arr = np.array(pts, dtype=float)

    def face(corners, normal):
        ids = [idx[c] for c in corners]
        p = arr[ids]
        nvec = np.cross(p[1] - p[0], p[2] - p[0])
        return ids if np.dot(nvec, normal) > 0 else ids[::-1]

    def xface(x):
        return [(x, 0, 0), (x, 1, 0), (x, 1, 1), (x, 0, 1)]

    faces, owner, neighbour = [], [], []
    for i in range(1, n):                       # innere Flächen
        faces.append(face(xface(i), (1, 0, 0)))
        owner.append(i - 1)
        neighbour.append(i)
    faces.append(face(xface(0), (-1, 0, 0)))    # Einlass
    owner.append(0)
    faces.append(face(xface(n), (1, 0, 0)))     # Auslass
    owner.append(n - 1)
    for i in range(n):                          # Wand: 4 Flächen je Zelle
        for c, nrm in (([(i, 0, 0), (i + 1, 0, 0), (i + 1, 0, 1), (i, 0, 1)], (0, -1, 0)),
                       ([(i, 1, 0), (i + 1, 1, 0), (i + 1, 1, 1), (i, 1, 1)], (0, 1, 0)),
                       ([(i, 0, 0), (i + 1, 0, 0), (i + 1, 1, 0), (i, 1, 0)], (0, 0, -1)),
                       ([(i, 0, 1), (i + 1, 0, 1), (i + 1, 1, 1), (i, 1, 1)], (0, 0, 1))):
            faces.append(face(c, nrm))
            owner.append(i)
    d = case / "constant" / "polyMesh"
    lst = lambda v: f"{len(v)}\n(\n" + "\n".join(map(str, v)) + "\n)\n"  # noqa: E731
    _write(d / "points", "vectorField", "points",
           f"{len(pts)}\n(\n" + "\n".join(f"({x} {y} {z})" for x, y, z in pts) + "\n)\n")
    _write(d / "faces", "faceList", "faces",
           f"{len(faces)}\n(\n" + "\n".join("4(" + " ".join(map(str, f)) + ")" for f in faces) + "\n)\n")
    _write(d / "owner", "labelList", "owner", lst(owner))
    _write(d / "neighbour", "labelList", "neighbour", lst(neighbour))
    _write(d / "boundary", "polyBoundaryMesh", "boundary",
           f"3\n(\n    inlet\n    {{\n        type patch;\n        nFaces 1;\n        startFace {n - 1};\n    }}\n"
           f"    outlet\n    {{\n        type patch;\n        nFaces 1;\n        startFace {n};\n    }}\n"
           f"    wall\n    {{\n        type wall;\n        nFaces {4 * n};\n        startFace {n + 1};\n    }}\n)\n")
    t = case / "100"
    _write(t / "phi", "surfaceScalarField", "phi",
           f"internalField nonuniform List<scalar> {n - 1}(" + " ".join([str(u)] * (n - 1)) + ");\n"
           f"boundaryField\n{{\n    inlet\n    {{\n        type calculated;\n        value nonuniform List<scalar> 1({-u});\n    }}\n"
           f"    outlet\n    {{\n        type calculated;\n        value nonuniform List<scalar> 1({u});\n    }}\n"
           f"    wall\n    {{\n        type calculated;\n        value nonuniform List<scalar> {4 * n}("
           + " ".join(["0"] * 4 * n) + ");\n    }\n}\n")
    _write(t / "U", "volVectorField", "U", f"internalField uniform ({u} 0 0);\nboundaryField\n{{\n}}\n")
    return case


@pytest.fixture
def channel(tmp_path):
    return _channel(tmp_path)


def test_adiabatic_keeps_inlet_temperature(channel):
    r = solve_energy(channel, water(20), ThermalSettings(inlet_temperature=35, wall_mode="adiabatic"), False, 1.0)
    assert r.outlet_temperature == pytest.approx(35, abs=1e-9)
    assert r.temperature_min == pytest.approx(35, abs=1e-9) and r.temperature_max == pytest.approx(35, abs=1e-9)
    assert r.heat_flow == 0.0


def test_heat_flux_gives_exact_outlet_temperature(channel):
    w, q, u = water(20), 50.0, 0.01
    r = solve_energy(channel, w, ThermalSettings(inlet_temperature=20, wall_mode="heat_flux", wall_heat_flux=q),
                     False, 1.0)
    area = 4 * N * 1.0
    expected = 20 + q * area / (w.density * u * 1.0 * w.cp)
    assert r.heat_flow == pytest.approx(q * area)
    # bis auf die (winzige) Wärmeleitung zurück über den Einlassrand
    assert r.outlet_temperature == pytest.approx(expected, rel=1e-7)
    assert abs(r.balance_error) < 1e-9
    # Kühlen: negative Wärmestromdichte senkt die Temperatur
    r2 = solve_energy(channel, w, ThermalSettings(inlet_temperature=20, wall_mode="heat_flux", wall_heat_flux=-q),
                      False, 1.0)
    assert r2.outlet_temperature == pytest.approx(40 - expected, rel=1e-7)


def test_wall_temperature_balance_and_monotonic(channel):
    r = solve_energy(channel, water(20), ThermalSettings(inlet_temperature=20, wall_temperature=60), False, 1.0)
    assert abs(r.balance_error) < 1e-9
    assert 20 < r.outlet_temperature < 60
    assert r.heat_transfer_coefficient > 0
    t = np.asarray(foam_io.read_field(channel / "100" / "T").internal)
    assert np.all(np.diff(t) > 0) and t.max() < 60
    q = foam_io.read_field(channel / "100" / "wallHeatFlux").patch_value("wall")
    assert np.all(np.asarray(q) > 0)


def test_missing_thermal_data_rejected(channel):
    with pytest.raises(ValueError):
        solve_energy(channel, Fluid("Öl", 900.0, 0.05), ThermalSettings(), False, 1.0)


def test_thermal_wall_function():
    # Jayatilleke: P(Pr = 7, Pr_t = 0,85) ≈ 9,24·(8,24^0,75 − 1)·(1 + 0,28·e^(−0,058)) ≈ 52
    assert jayatilleke_p(7.0, 0.85) == pytest.approx(9.24 * (8.235**0.75 - 1) * (1 + 0.28 * math.exp(-0.0576)),
                                                     rel=1e-3)
    tp = t_plus(np.array([0.5, 100.0]), 7.0, 0.85)
    assert tp[0] == pytest.approx(3.5)                     # viskose Unterschicht: Pr·y+
    assert tp[1] == pytest.approx(0.85 * (math.log(980) / 0.41 + jayatilleke_p(7.0, 0.85)))


def test_thermal_checks():
    w = water(20)
    errors = check_thermal(w, ThermalSettings(wall_temperature=105))
    assert any(i.code == "boiling" and i.severity is Severity.ERROR for i in errors)
    warn = check_thermal(w, ThermalSettings(inlet_temperature=20, wall_temperature=90))
    assert any(i.code == "property_temperature" for i in warn)
    assert not any(i.severity is Severity.ERROR for i in check_thermal(w, ThermalSettings()))
    no_data = check_thermal(Fluid("x", 900.0, 0.05), ThermalSettings())
    assert no_data[0].severity is Severity.ERROR
    # Auftrieb: langsame Strömung, große Temperaturdifferenz
    assert richardson(w, 40.0, 0.05, 0.01) > 1
    slow = check_thermal(w, ThermalSettings(wall_temperature=50), 0.05, 0.01)
    assert any(i.code == "buoyancy" for i in slow)


def test_flow_settings_roundtrip_with_thermal():
    th = ThermalSettings(inlet_temperature=15, wall_mode="heat_flux", wall_heat_flux=-2000)
    f = FlowSettings(thermal=th)
    g = FlowSettings.from_dict(f.to_dict())
    assert g.thermal == th and g.fluid.cp == pytest.approx(f.fluid.cp)
    assert FlowSettings.from_dict(FlowSettings().to_dict()).thermal is None


def test_per_face_inlet_temperature(channel):
    th = ThermalSettings(inlet_temperature=20, wall_mode="adiabatic")
    r = solve_energy(channel, water(20), th, False, 1.0, inlet_face_temperature=np.array([45.0]))
    assert r.outlet_temperature == pytest.approx(45.0) and r.inlet_temperature == pytest.approx(45.0)
    assert abs(r.balance_error) < 1e-9
    with pytest.raises(ValueError):
        solve_energy(channel, water(20), th, False, 1.0, inlet_face_temperature=np.array([45.0, 50.0]))


def test_inlet_temperatures_per_face_settings():
    th = ThermalSettings(inlet_temperature=20, wall_mode="adiabatic", inlet_temperatures=[(5, 60), (3, 20)])
    assert th.inlet_temperatures == ((3, 20.0), (5, 60.0))
    assert th.temperature_of(5) == 60.0 and th.temperature_of(9) == 20.0
    assert ThermalSettings.from_dict(th.to_dict()) == th
    assert "F5 60 °C" in th.describe()
    issues = check_thermal(water(40), th)
    assert any(i.code == "adiabatic" and "Mischung" in i.message for i in issues)
    # 105 °C an einem Einlass: Sieden
    hot = ThermalSettings(inlet_temperatures=[(3, 20), (5, 105)])
    assert any(i.code == "boiling" for i in check_thermal(water(40), hot))


def test_convection_to_ambient(channel):
    w = water(20)
    stiff = solve_energy(channel, w, ThermalSettings(inlet_temperature=60, wall_mode="convection",
                                                     ambient_temperature=10, external_htc=1e9), False, 1.0)
    fixed = solve_energy(channel, w, ThermalSettings(inlet_temperature=60, wall_temperature=10), False, 1.0)
    assert stiff.outlet_temperature == pytest.approx(fixed.outlet_temperature, rel=1e-6)   # U → ∞: Wand = Umgebung
    weak = solve_energy(channel, w, ThermalSettings(inlet_temperature=60, wall_mode="convection",
                                                    ambient_temperature=10, external_htc=5.0), False, 1.0)
    assert abs(weak.balance_error) < 1e-9 and weak.heat_flow < 0          # Kühlen
    assert fixed.outlet_temperature < weak.outlet_temperature < 60
    # Wärmestrom = Σ U_eff·A·(T_amb − T_P) mit U_eff ≤ U: höchstens U·A·(T_amb − T_min)
    assert abs(weak.heat_flow) <= 5.0 * 4 * N * (60 - 10) + 1e-9
    assert 10 < weak.wall_temperature_mean < 60
    with pytest.raises(ValueError):
        ThermalSettings(wall_mode="convection", external_htc=0.0)


def test_convection_checks():
    w = water(40)
    hot_air = ThermalSettings(inlet_temperature=40, wall_mode="convection", ambient_temperature=150)
    codes = {i.code: i.severity for i in check_thermal(w, hot_air)}
    assert "boiling" not in codes and codes["phase_change_possible"] is Severity.WARNING
    assert "F" not in ThermalSettings(wall_mode="convection").describe() and "U = 10" in ThermalSettings(
        wall_mode="convection").describe()


def test_wall_overrides_per_face(channel):
    w = water(20)
    tags = np.repeat(np.arange(N), 4)          # Wandflächen der Zelle i gehören zu „STEP-Fläche“ i
    # nur die erste Hälfte beheizt (60 °C), Rest adiabat
    th = ThermalSettings(inlet_temperature=20, wall_mode="adiabatic",
                         wall_overrides=[(i, "temperature", 60.0) for i in range(N // 2)])
    r = solve_energy(channel, w, th, False, 1.0, wall_face_tags=tags)
    t = np.asarray(foam_io.read_field(channel / "100" / "T").internal)
    assert np.all(np.diff(t[: N // 2]) > 0)                       # Aufheizen im beheizten Teil
    assert np.allclose(t[N // 2:], t[N // 2], atol=0.05)          # adiabat: kaum Änderung
    assert abs(r.balance_error) < 1e-9 and r.heat_flow > 0
    assert r.wall_area == pytest.approx(4 * (N // 2))             # nur Flächen mit Wärmeübergang
    q = np.asarray(foam_io.read_field(channel / "100" / "wallHeatFlux").patch_value("wall"))
    assert np.all(q[: 4 * (N // 2)] > 0) and np.all(q[4 * (N // 2):] == 0)
    # Wärmestromvorgabe nur auf einer Fläche: Bilanz exakt
    th2 = ThermalSettings(inlet_temperature=20, wall_mode="adiabatic", wall_overrides=[(3, "heat_flux", 100.0)])
    r2 = solve_energy(channel, w, th2, False, 1.0, wall_face_tags=tags)
    assert r2.heat_flow == pytest.approx(100.0 * 4) and abs(r2.balance_error) < 1e-9
    with pytest.raises(ValueError):
        solve_energy(channel, w, th2, False, 1.0)                 # Zuordnung fehlt
    with pytest.raises(ValueError):
        ThermalSettings(wall_overrides=[(1, "convection", 1.0)])


def test_iterative_path_matches_direct(channel, monkeypatch):
    import cfd_studio.solver.energy as en

    th = ThermalSettings(inlet_temperature=20, wall_temperature=60)
    direct = solve_energy(channel, water(20), th, False, 1.0, write=False)
    monkeypatch.setattr(en, "DIRECT_LIMIT", 0)            # iterativen Zweig erzwingen
    iterative = solve_energy(channel, water(20), th, False, 1.0, write=False)
    assert iterative.outlet_temperature == pytest.approx(direct.outlet_temperature, rel=1e-9)
    assert abs(iterative.balance_error) < 1e-8


def test_heat_flow_per_wall_face(channel):
    tags = np.repeat(np.arange(N), 4)
    r = solve_energy(channel, water(20), ThermalSettings(), False, 1.0, write=False, wall_face_tags=tags)
    assert len(r.wall_faces) == N
    assert sum(q for _, _, q, _ in r.wall_faces) == pytest.approx(r.heat_flow)
    assert r.wall_faces[0][2] > r.wall_faces[-1][2] > 0         # am Einlass größter Wärmestrom
    d = r.to_dict()
    assert d["wall_faces"][0]["face"] == 0 and d["wall_faces"][0]["area"] == pytest.approx(4.0)


def test_post_thermal_issues():
    from cfd_studio.core.step_workflow import post_thermal_issues
    from cfd_studio.physics.models import FlowSettings, PipeSetup
    from cfd_studio.solver.energy import EnergyResult

    flow = FlowSettings(fluid=water(20), thermal=ThermalSettings(inlet_temperature=20, wall_temperature=95))
    setup = PipeSetup(diameter=0.05, length=1.0, fluid=water(20), inlet_velocity=0.02)
    er = EnergyResult(20, 80, 1000, 1000, 0, 95, 95, 100, 10, 20, 95, 0.1, "x")
    codes = {i.code for i in post_thermal_issues(flow, setup, er)}
    assert {"property_temperature_result", "buoyancy_result"} <= codes


def test_gas_density_warning():
    from cfd_studio.physics.materials import air

    hot = check_thermal(air(20), ThermalSettings(inlet_temperature=20, wall_temperature=80))
    assert any(i.code == "gas_density_temperature" for i in hot)
    mild = check_thermal(air(20), ThermalSettings(inlet_temperature=20, wall_temperature=35))
    assert not any(i.code == "gas_density_temperature" for i in mild)
