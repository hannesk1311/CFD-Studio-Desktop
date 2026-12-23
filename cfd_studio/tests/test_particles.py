"""Lagrange-Partikel: Einstellungen, Falldateien, Auswertung und eine Rechnung mit bekannter Lösung."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from cfd_studio.solver import particles as pt
from cfd_studio.solver.cht_case import ChtFluidSetup, ChtSetup
from cfd_studio.solver.openfoam_manager import CaseRunner, detect_local_backend

needs_foam = pytest.mark.skipif(detect_local_backend() is None, reason="OpenFOAM nicht installiert")

BOUNDARY = {"inlet": ("patch", 10), "outlet": ("patch", 10), "wall": ("wall", 100), "symmetrie": ("symmetry", 20),
            "per_a": ("cyclic", 5)}


def test_normalize_and_problems():
    assert pt.normalize(None) is None and pt.normalize({"enabled": False}) is None
    ps = pt.normalize({"enabled": True, "diameters_um": [10, 2, 10], "parcels": 5, "wall": "bogus"})
    assert ps["diameters_um"] == [2.0, 10.0] and ps["parcels"] == 100 and ps["wall"] == "stick"
    assert pt.problems({"enabled": True, "diameters_um": [0]})
    assert pt.problems({"enabled": True, "diameters_um": [5000]})
    assert pt.problems({"enabled": True, "loading": -1})
    assert not pt.problems({"enabled": True}) and not pt.problems(None)
    assert pt.normalize({"enabled": True, "diameters_um": []}) is None


def test_setup_roundtrip_keeps_particles():
    f = ChtFluidSetup("fluid1", "abgas", "gas", "a", "b", particles={"enabled": True, "diameters_um": [5.0]})
    s = ChtSetup.from_dict(ChtSetup([f], [], cell_size=0.005).to_dict())
    assert s.fluids[0].particles["diameters_um"] == [5.0]
    from cfd_studio.core.cht_templates import FLUID_KEYS
    assert "particles" in FLUID_KEYS


def test_cloud_properties_text():
    ps = pt.normalize({"enabled": True, "diameters_um": [2, 10], "wall": "stick", "parcels": 1000})
    txt = pt.cloud_properties(ps, 0.6, "inlet", (0.0, 0.0, 5.0), 0.2, 1e-6, BOUNDARY, turbulent=True)
    assert txt.count("type patchInjection;") == 2 and "value 2e-06;" in txt and "value 1e-05;" in txt
    assert "massTotal 1e-07;" in txt                           # 1e-6 kg/s · 0,2 s / 2 Klassen
    assert "wall { type stick; }" in txt and "outlet { type escape; }" in txt
    assert "symmetrie { type rebound; e 1; mu 0; }" in txt
    assert "per_a" not in txt                                   # periodische Patches werden nicht aufgeführt
    assert "dispersionModel stochasticDispersionRAS;" in txt
    laminar = pt.cloud_properties(ps, 0.6, "inlet", (0, 0, 1), 0.2, 1e-6, BOUNDARY, turbulent=False)
    assert "dispersionModel none;" in laminar
    reb = pt.cloud_properties(pt.normalize({"enabled": True, "wall": "rebound", "restitution": 0.5}), 0.6, "inlet",
                              (0, 0, 1), 0.2, 1e-6, BOUNDARY, turbulent=False)
    assert "wall { type rebound; e 0.5; mu 0; }" in reb


def _cloud_file(path: Path, cls: str, body: str):
    path.write_text("FoamFile\n{\n    version 2.0;\n    format ascii;\n    class " + cls + ";\n    object x;\n}\n"
                    "// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //\n\n"
                    + body + "\n\n// ***\n", encoding="utf-8")


def test_evaluate_synthetic_cloud(tmp_path):
    """Drei Pakete: zwei haften (5 µm und 20 µm), eins fliegt noch; Masse aus ρ·π/6·d³·n."""
    c = tmp_path / "1" / "lagrangian" / pt.CLOUD
    c.mkdir(parents=True)
    _cloud_file(c / "positions", "Cloud<x>", "3\n(\n(0 0 0.01) 1\n(0 0 0.09) 2\n(0 0 0.05) 3\n)")
    _cloud_file(c / "d", "scalarField", "3\n(\n5e-06\n2e-05\n2e-05\n)")
    _cloud_file(c / "nParticle", "scalarField", "3{1e6}")
    _cloud_file(c / "active", "labelField", "3\n(\n0\n0\n1\n)")
    ps = pt.normalize({"enabled": True, "diameters_um": [5, 20], "density": 2000})
    m5 = 2000 * math.pi / 6 * (5e-6) ** 3 * 1e6
    m20 = 2000 * math.pi / 6 * (20e-6) ** 3 * 1e6
    r = pt.evaluate(tmp_path, ps, introduced=4 * m20, axis=2, bounds=(0.0, 0.1))
    cls = {x["diameter_um"]: x for x in r["classes"]}
    assert cls[5.0]["deposited"] == pytest.approx(m5)
    assert cls[20.0]["deposited"] == pytest.approx(m20) and cls[20.0]["in_domain"] == pytest.approx(m20)
    assert r["deposited"] == pytest.approx(m5 + m20) and r["parcels_deposited"] == 2
    assert r["deposited_fraction"] == pytest.approx((m5 + m20) / (4 * m20))
    assert r["escaped"] == pytest.approx(4 * m20 - m5 - 2 * m20)
    assert abs(sum(p["share"] for p in r["profile"]) - 1.0) < 1e-9
    assert r["points"].shape == (2, 5)
    assert pt.save_points(tmp_path, r) == f"{pt.CASE_DIR}/{pt.POINTS_FILE}" and (tmp_path / pt.POINTS_FILE).exists()


def test_evaluate_without_cloud_means_all_escaped(tmp_path):
    ps = pt.normalize({"enabled": True, "diameters_um": [5]})
    r = pt.evaluate(tmp_path, ps, introduced=1e-9)
    assert r["deposited_fraction"] == 0.0 and r["escaped"] == pytest.approx(1e-9) and r["parcels_in_domain"] == 0


def test_introduced_mass_from_log():
    log = ("Cloud: a\n  - mass introduced = 1e-06\n\nCloud: kinematicCloud\n   - mass introduced = 2e-07\n"
           "   - mass introduced = 3e-07\n   Surface film:\n")
    assert pt.last_introduced_mass(log) == pytest.approx(5e-7)
    assert math.isnan(pt.last_introduced_mass("kein Cloud"))


def test_result_rows_show_particles():
    from cfd_studio.postprocessing import cht_results as cr
    summary = {"fluids": {"abgas": {
        "kind": "gas", "mass_flow": 0.01, "inlet_temperature": 300.0, "outlet_temperature": 250.0, "heat_flow": -100.0,
        "pressure_drop_total": 100.0, "pressure_drop_static": 90.0, "wall_area": 0.5,
        "particles": {"deposited_fraction": 0.1, "in_domain": 0.0, "mass_in": 1e-9, "m_dot": 1e-6, "loading": 100.0,
                      "scale_to_component": 2.0, "wall_area": 0.5, "points_file": "partikel/ablagerung.csv",
                      "classes": [{"diameter_um": 5.0, "fraction": 0.04}, {"diameter_um": 20.0, "fraction": 0.16}],
                      "profile": [{"from": 0.0, "to": 0.1, "share": 0.7}, {"from": 0.1, "to": 0.2, "share": 0.3}],
                      "axis": "z"}}},
               "solids": {}, "setup": {"fluids": [], "solids": []}}
    rows = cr.result_rows(summary, {})
    names = [r[1] for r in rows]
    assert "Partikelabscheidung (Lagrange)" in names and any("20 µm" in n for n in names)
    text = " ".join(str(r[2]) + str(r[3]) for r in rows if "Partikel" in r[1] or "Ablagerung" in r[1])
    assert "10.0 %" in text and "0.72 g/h" in text            # 0,1 · 1e-6 kg/s · 2 · 3600 · 1000 = 0,72 g/h


BLOCK_MESH = """FoamFile { version 2.0; format ascii; class dictionary; object blockMeshDict; }
convertToMeters 1;
vertices ( (0 0 0) (0.02 0 0) (0.02 0.02 0) (0 0.02 0) (0 0 0.1) (0.02 0 0.1) (0.02 0.02 0.1) (0 0.02 0.1) );
blocks ( hex (0 1 2 3 4 5 6 7) (8 8 40) simpleGrading (1 1 1) );
boundary (
  inlet { type patch; faces ((0 3 2 1)); }
  outlet { type patch; faces ((4 5 6 7)); }
  wall { type wall; faces ((0 4 7 3) (1 2 6 5) (0 1 5 4) (3 7 6 2)); }
);
"""

U_FILE = """FoamFile {{ version 2.0; format ascii; class volVectorField; object U; }}
dimensions [0 1 -1 0 0 0 0];
internalField uniform (0 {vy} {vz});
boundaryField
{{
    inlet {{ type fixedValue; value uniform (0 {vy} {vz}); }}
    outlet {{ type zeroGradient; }}
    wall {{ type fixedValue; value uniform (0 {vy} {vz}); }}
}}
"""


@needs_foam
@pytest.mark.parametrize("vy,expected", [(0.05, 0.25), (0.02, 0.10)])
def test_particles_drift_to_wall_matches_geometry(tmp_path, vy, expected):
    """Gleichmäßige Querdrift v_y in einem Kasten H = 20 mm, L = 100 mm, Axialgeschwindigkeit 1 m/s: Folgende
    Partikel erreichen die Wand, wenn ihr Abstand kleiner als v_y·L/u ist → Abscheidegrad v_y·L/(u·H).
    (Die Wandgeschwindigkeit ist hier gleich der Strömung gesetzt: bei Haftbedingung geht die Normalgeschwindigkeit
    an der Wand gegen 0, und nicht trägheitsbehaftete Partikel ohne Dispersion erreichen sie nie.)"""
    case = tmp_path / "gas"
    (case / "system").mkdir(parents=True)
    (case / "system" / "blockMeshDict").write_text(BLOCK_MESH, encoding="utf-8")
    (case / "system" / "controlDict").write_text(
        "FoamFile { version 2.0; format ascii; class dictionary; object controlDict; }\n"
        "application simpleFoam; startFrom startTime; startTime 0; stopAt endTime; endTime 1; deltaT 1;\n"
        "writeControl timeStep; writeInterval 1;\n", encoding="utf-8")
    runner = CaseRunner(detect_local_backend())
    runner.run_step(case, ["blockMesh"], "blockMesh")
    (case / "1").mkdir()
    (case / "1" / "U").write_text(U_FILE.format(vy=vy, vz=1.0), encoding="utf-8")
    from cfd_studio.core.cht_workflow import read_boundary_dir

    ps = pt.normalize({"enabled": True, "diameters_um": [1.0], "density": 1000, "loading": 100, "parcels": 4000,
                       "dispersion": False})
    meta = pt.write_case(case, "gas", ps, rho=1.0, mu=2e-5, q_vol=1.0 * 0.02 * 0.02, inlet="inlet", length=0.1,
                         turbulent=False, boundary=read_boundary_dir(case / "constant" / "polyMesh"))
    assert meta["u_in"] == pytest.approx(math.hypot(vy, 1.0), rel=1e-6)
    step = runner.run_step(meta["case"], ["icoUncoupledKinematicParcelFoam"], "partikel")
    introduced = pt.last_introduced_mass(step.log_path.read_text(encoding="utf-8", errors="replace")[-20000:])
    assert introduced == pytest.approx(meta["m_dot"] * meta["duration"], rel=0.03)
    res = pt.evaluate(meta["case"], ps, introduced=introduced, axis=2, bounds=(0.0, 0.1))
    assert res["deposited_fraction"] == pytest.approx(expected, abs=0.03)
    # Masse stimmt mit der Bilanz des Lösers überein (abgeschieden = „stick“ am Patch wall)
    log = step.log_path.read_text(encoding="utf-8", errors="replace")
    stuck_log = float(__import__("re").findall(r"patch wall.*?\n.*?\n\s*- stick\s*=\s*\d+, ([-+0-9.eE]+)", log)[-1])
    assert res["deposited"] == pytest.approx(stuck_log, rel=1e-3)
    assert res["in_domain"] / introduced < 0.01


def test_particle_dialog_roundtrip(monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox

    from cfd_studio.ui.particle_dialog import ParticleDialog, summary_text

    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[-1]))
    app = QApplication.instance() or QApplication([])           # noqa: F841 – Referenz hält die Anwendung am Leben
    assert summary_text(None) == "aus" and summary_text({"enabled": False}) == "aus"
    dlg = ParticleDialog(None, {"enabled": True, "diameters_um": [3.0, 30.0], "loading": 250.0, "wall": "rebound"}, "abgas")
    s = dlg.result_settings()
    assert s["enabled"] and s["diameters_um"] == [3.0, 30.0] and s["loading"] == 250.0 and s["wall"] == "rebound"
    assert summary_text(s) == "an: 2 Größe(n), 250 mg/m³"
    assert dlg.restitution.isEnabled()
    dlg.sizes.setText("2, 10,  50")
    assert dlg.result_settings()["diameters_um"] == [2.0, 10.0, 50.0]
    dlg.sizes.setText("zwei")
    dlg._accept()
    assert warned and "Zahlen" in warned[-1]
    dlg.sizes.setText("0, 5")
    dlg._accept()
    assert "positiv" in warned[-1]
    dlg.sizes.setText("5")
    dlg._accept()
    assert dlg.result() == 1                                       # QDialog.Accepted
    dlg.deleteLater()
