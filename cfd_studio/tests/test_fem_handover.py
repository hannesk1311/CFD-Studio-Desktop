"""Übergabe CFD → FEM: Manifest, CSV, Qualitätsprüfung."""

from __future__ import annotations

import json

import numpy as np
import pytest

from cfd_studio.postprocessing import cht_results, fem_handover
from cfd_studio.solver.cht_case import ChtSetup


def _summary(**extra) -> dict:
    setup = {"cell_size": 0.004,
             "fluids": [{"key": "f1", "name": "abgas", "kind": "gas", "inlet": "EIN", "outlet": "AUS",
                         "flow_kind": "mass_flow", "flow_value": 0.02, "t_inlet": 300.0, "p_outlet": 101325.0}],
             "solids": [{"name": "fest_a", "material": "aluminium", "bodies": ["body1", "body2"]}]}
    out = {"setup": setup, "body_names": {"body1": "Rohr", "body2": "Deckel"}, "heat_flow": 377.0,
           "balance_error": 0.003,
           "fluids": {"abgas": {"status": "converged", "iterations": 100, "inlet_temperature": 300.0,
                                "outlet_temperature": 282.0, "heat_flow": -377.0}}}
    out.update(extra)
    return out


def _samples(summary: dict, t=None) -> list[dict]:
    s = ChtSetup.from_dict(summary["setup"]).solids[0]
    centres = np.array([[0.0, 0.0, 0.0], [0.0, 0.0, 0.01], [0.0, 0.0, 0.02], [0.05, 0.0, 0.0]])   # m
    return [{"solid": s, "centres": centres, "t": np.array([70.0, 72.0, 75.0, 60.0]) if t is None else t,
             "ids": np.array([0, 0, 0, 1]), "bodies": ["Rohr", "Deckel"]}]


@pytest.fixture
def patched(monkeypatch):
    def apply(summary, t=None, samples=None):
        monkeypatch.setattr(cht_results, "solid_temperature_samples",
                            lambda *a, **k: _samples(summary, t) if samples is None else samples)
    return apply


def test_manifest_lists_bodies_materials_and_boxes(tmp_path, patched):
    summary = _summary()
    patched(summary)
    step = tmp_path / "modell.step"
    step.write_bytes(b"ISO-10303-21;")
    m = fem_handover.export_handover(tmp_path / "lauf", summary, tmp_path / "out", step_file=step)

    assert (m["format"], m["version"]) == ("cfd-studio-uebergabe", 1)
    assert m["einheiten"] == {"laenge": "mm", "temperatur": "C"}
    assert m["geometrie"]["datei"] == "modell.step" and len(m["geometrie"]["sha256"]) == 64
    assert [b["name"] for b in m["koerper"]] == ["Rohr", "Deckel"]
    rohr = m["koerper"][0]
    assert rohr["werkstoff"] == "aluminium" and rohr["werkstoff_name"] == "Aluminium 6063"
    assert rohr["zellen"] == 3 and rohr["t_min"] == 70.0 and rohr["t_max"] == 75.0
    assert rohr["bbox_mm"] == [0.0, 0.0, 0.0, 0.0, 0.0, 20.0]
    assert m["bereiche"][0]["koerper"] == ["Rohr", "Deckel"]
    assert m["warnungen"] == []
    on_disk = json.loads((tmp_path / "out" / fem_handover.MANIFEST).read_text(encoding="utf-8"))
    assert on_disk["koerper"] == m["koerper"]


def test_csv_has_bom_units_and_body_column(tmp_path, patched):
    summary = _summary()
    patched(summary)
    fem_handover.export_handover(tmp_path / "lauf", summary, tmp_path / "out")
    raw = (tmp_path / "out" / "temperatur_fest_a.csv").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")                      # UTF-8 mit BOM (Excel)
    lines = raw.decode("utf-8-sig").splitlines()
    assert lines[0] == "x [mm];y [mm];z [mm];T [°C];Bauteil"
    assert lines[1].split(";")[-1] == "Rohr" and lines[-1].split(";")[-1] == "Deckel"
    assert lines[-1].startswith("50.000;0.000;0.000;60.000")      # Meter → Millimeter


def test_nan_temperature_aborts_without_writing(tmp_path, patched):
    summary = _summary()
    patched(summary, t=np.array([70.0, np.nan, 75.0, 60.0]))
    with pytest.raises(fem_handover.HandoverError, match="ungültige Temperaturen"):
        fem_handover.export_handover(tmp_path / "lauf", summary, tmp_path / "out")
    assert not (tmp_path / "out" / fem_handover.MANIFEST).exists()


def test_unreliable_run_needs_force(tmp_path, patched):
    summary = _summary(diverged="Druck")
    patched(summary)
    with pytest.raises(fem_handover.HandoverError, match="nicht belastbar"):
        fem_handover.export_handover(tmp_path / "lauf", summary, tmp_path / "out")
    m = fem_handover.export_handover(tmp_path / "lauf", summary, tmp_path / "out", force=True)
    assert any(w.startswith("NICHT BELASTBAR") for w in m["warnungen"])


def test_warnings_for_weak_run(tmp_path, patched):
    summary = _summary(balance_error=0.05)
    summary["fluids"]["abgas"]["status"] = "max_iterations"
    patched(summary)
    m = fem_handover.export_handover(tmp_path / "lauf", summary, tmp_path / "out")
    text = " | ".join(m["warnungen"])
    assert "Konvergenz abgas" in text and "Energiebilanz" in text
    assert m["lauf"]["energiebilanz_prozent"] == pytest.approx(5.0)


def test_no_solid_results_is_an_error(tmp_path, patched):
    summary = _summary()
    patched(summary, samples=[])
    with pytest.raises(fem_handover.HandoverError, match="keine Festkörpertemperaturen"):
        fem_handover.export_handover(tmp_path / "lauf", summary, tmp_path / "out")
