"""Startwerte vom vorherigen Netz: Feldübertragung (mapFields) und Auswahl der Quelle."""

import json
from pathlib import Path

import numpy as np
import pytest

from cfd_studio.solver.field_map import (
    _placeholder, latest_field_time, n_cells, replace_internal, same_mesh,
)
from cfd_studio.solver.openfoam_manager import detect_local_backend

OWNER_HEAD = 'FoamFile\n{{\n    note "nPoints:8  nCells:{n}  nFaces:6  nInternalFaces:0";\n}}\n'


def _field(path: Path, cls: str = "volScalarField", value: str = "uniform 0") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"FoamFile\n{{\n    class {cls};\n}}\ndimensions [0 0 0 1 0 0 0];\n\ninternalField   {value};\n\n"
                    "boundaryField\n{\n    wall { type zeroGradient; }\n}\n", encoding="utf-8")
    return path


def _poly(d: Path, n: int, points: str = "(0 0 0)") -> Path:
    d.mkdir(parents=True, exist_ok=True)
    (d / "owner").write_text(OWNER_HEAD.format(n=n) + "0\n()\n", encoding="utf-8")
    (d / "points").write_text("FoamFile\n{\n    object points;\n}\n\n1\n(" + points + ")\n", encoding="utf-8")
    return d


def test_replace_internal_scalar_and_vector(tmp_path):
    from cfd_studio.solver import foam_io

    t = _field(tmp_path / "T")
    assert replace_internal(t, np.array([1.0, 2.5, 3.0]))
    assert list(foam_io.read_field(t).internal) == [1.0, 2.5, 3.0]
    assert "boundaryField" in t.read_text() and "zeroGradient" in t.read_text()     # Ränder bleiben
    assert not replace_internal(t, np.array([0.0, 0.0, 0.0]))                       # nur gleichförmige Felder
    u = _field(tmp_path / "U", "volVectorField", "uniform (0 0 0)")
    assert replace_internal(u, np.array([[1, 0, 0], [0, 2, 0]]))
    assert np.allclose(foam_io.read_field(u).internal, [[1, 0, 0], [0, 2, 0]])


def test_same_mesh_and_latest_time(tmp_path):
    a = _poly(tmp_path / "a" / "constant" / "polyMesh", 5, "(0 0 0)")
    b = _poly(tmp_path / "b" / "constant" / "polyMesh", 5, "(0 0 0)")
    c = _poly(tmp_path / "c" / "constant" / "polyMesh", 5, "(1 0 0)")
    d = _poly(tmp_path / "d" / "constant" / "polyMesh", 7, "(0 0 0)")
    (b / "points").write_text((b / "points").read_text().replace("object points", "object points; // anderer Kopf"))
    assert n_cells(a) == 5 and same_mesh(a, b)
    assert not same_mesh(a, c) and not same_mesh(a, d)
    case = tmp_path / "fall"
    _field(case / "100" / "U", "volVectorField", "uniform (0 0 0)")
    _field(case / "200" / "T")
    _field(case / "200" / "U", "volVectorField", "uniform (0 0 0)")
    _field(case / "300" / "T")
    assert latest_field_time(case, ["U", "T"]).name == "200"          # meiste Felder, dann spätester
    assert latest_field_time(case, ["k"]) is None


def test_placeholder_keeps_constraint_patches():
    text = _placeholder("U", {"wall": "wall", "symmetrie": "symmetry", "inlet": "patch"})
    assert "symmetrie { type symmetry; }" in text and "volVectorField" in text
    assert "wall { type calculated; value uniform (0 0 0); }" in text


def _run(d: Path, fluids=("abgas",), transient=False, with_u=True) -> Path:
    d.mkdir(parents=True)
    (d / "cht_ergebnis.json").write_text("{}", encoding="utf-8")
    if transient:
        (d / "stoerfall.txt").write_text("x", encoding="utf-8")
    for f in fluids:
        _poly(d / f / "constant" / "polyMesh", 4)
        if with_u:
            _field(d / f / "500" / "U", "volVectorField", "uniform (1 0 0)")
    return d


def test_mapping_source_selection(tmp_path):
    from cfd_studio.core.cht_workflow import mapping_source
    from cfd_studio.solver.cht_case import ChtFluidSetup, ChtSetup

    setup = ChtSetup([ChtFluidSetup("fluid1", "abgas", "gas", "a", "b", "mass_flow", 0.01, 300.0)], [], 0.004)
    runs = tmp_path / "laeufe"
    _run(runs / "run-1")
    _run(runs / "run-2", fluids=("luft",))                 # andere Bereiche
    _run(runs / "run-3", transient=True)                   # Störfall
    _run(runs / "run-4", with_u=False)                     # ohne Strömungsfeld
    names = ["run-1", "run-2", "run-3", "run-4"]
    assert mapping_source(runs, names, setup).name == "run-1"
    assert mapping_source(runs, names, setup, exclude=runs / "run-1") is None
    assert mapping_source(runs, [], setup) is None


def test_diverged_runs_are_no_starting_point(tmp_path):
    """Felder einer divergierten Rechnung würden den nächsten Lauf gleich wieder abstürzen lassen."""
    from cfd_studio.core.cht_workflow import mapping_source, of_resume_state
    from cfd_studio.solver.cht_case import ChtFluidSetup, ChtSetup

    setup = ChtSetup([ChtFluidSetup("fluid1", "abgas", "gas", "a", "b", "mass_flow", 0.01, 300.0)], [], 0.004)
    runs = tmp_path / "laeufe"
    _run(runs / "run-1")
    openfoam = _run(runs / "run-2")
    (openfoam / "cht_ergebnis.json").write_text('{"diverged": "Druck unplausibel"}', encoding="utf-8")
    own = _run(runs / "run-3")
    (own / "cht_ergebnis.json").write_text('{"fluids": {"abgas": {"status": "diverged"}}}', encoding="utf-8")
    assert mapping_source(runs, ["run-1", "run-2", "run-3"], setup).name == "run-1"
    (openfoam / "processor0" / "400").mkdir(parents=True)          # Zwischenstand ist da, aber unbrauchbar
    assert of_resume_state(openfoam) is None
    (openfoam / "cht_ergebnis.json").write_text('{"diverged": null}', encoding="utf-8")
    assert of_resume_state(openfoam) == (1, 400.0)


def test_initialize_from_run_falls_back(tmp_path):
    from cfd_studio.core.cht_workflow import initialize_from_run
    from cfd_studio.solver.cht_case import ChtFluidSetup, ChtSetup

    setup = ChtSetup([ChtFluidSetup("fluid1", "abgas", "gas", "a", "b", "mass_flow", 0.01, 300.0)], [], 0.004)
    lines = []
    src = tmp_path / "quelle"
    src.mkdir()
    assert initialize_from_run(tmp_path / "fall", setup, src, lines.append) == []
    assert any("gleichförmige Startwerte" in x and "abgas" in x for x in lines)


@pytest.mark.skipif(detect_local_backend() is None, reason="OpenFOAM nicht installiert")
def test_map_fields_between_block_meshes(tmp_path):
    """Lineares Temperaturfeld auf grobem Netz → feines Netz: Werte bleiben (bis auf Interpolation) linear."""
    from cfd_studio.core.cht_workflow import _plain_control_dict
    from cfd_studio.meshing.snappy import background_block_mesh_dict
    from cfd_studio.solver import foam_io
    from cfd_studio.solver.field_map import map_fields
    from cfd_studio.solver.openfoam_manager import CaseRunner

    runner = CaseRunner(detect_local_backend())

    def block(case: Path, cell: float, size: float = 0.1) -> Path:
        (case / "system").mkdir(parents=True)
        (case / "system" / "blockMeshDict").write_text(
            background_block_mesh_dict(np.zeros(3), np.ones(3) * size, cell), encoding="utf-8")
        (case / "system" / "controlDict").write_text(_plain_control_dict("blockMesh"), encoding="utf-8")
        runner.run_step(case, ["blockMesh"], "blockMesh")
        return case / "constant" / "polyMesh"

    src_poly = block(tmp_path / "grob", 0.025)
    dst_poly = block(tmp_path / "fein", 0.0125)
    mesh = foam_io.read_polymesh(tmp_path / "grob")
    centres, _ = foam_io.cell_geometry(mesh)
    t = 20.0 + 1000.0 * centres[:, 0]                           # 20 … 120 °C entlang x
    (tmp_path / "grob" / "100").mkdir()
    from cfd_studio.solver.energy import _write_scalar

    _write_scalar(tmp_path / "grob" / "100", "T", "[0 0 0 1 0 0 0]", "T", mesh, t, {})
    out = map_fields(runner, tmp_path / "grob", dst_poly, ["T"], tmp_path / "work")
    fine = foam_io.read_polymesh(tmp_path / "fein")
    fc, _ = foam_io.cell_geometry(fine)
    assert len(out["T"]) == n_cells(dst_poly) == 512
    assert np.allclose(out["T"], 20.0 + 1000.0 * fc[:, 0], atol=13.0)     # höchstens eine grobe Zellbreite
    assert abs(float(np.mean(out["T"])) - 70.0) < 1.0
    # Zielnetz größer als das alte: Zellen außerhalb bekommen den Wert der nächsten übertragenen Zelle
    big_poly = block(tmp_path / "gross", 0.0125, 0.125)
    lines = []
    out2 = map_fields(runner, tmp_path / "grob", big_poly, ["T"], tmp_path / "work2", lines.append)
    assert len(out2["T"]) == 1000 and float(out2["T"].min()) > 15.0 and float(out2["T"].max()) < 125.0
    assert any("außerhalb des alten Netzes" in x for x in lines)


def test_reuse_candidate_includes_aborted_runs(tmp_path):
    from cfd_studio.core.cht_workflow import reuse_candidate
    from cfd_studio.solver.cht_case import ChtFluidSetup, ChtSetup

    setup = ChtSetup([ChtFluidSetup("fluid1", "abgas", "gas", "a", "b", "mass_flow", 0.01, 300.0)], [], 0.004)
    runs = tmp_path / "laeufe"
    ok = runs / "run-1"
    ok.mkdir(parents=True)
    (ok / "cht_ergebnis.json").write_text("{}")
    aborted = runs / "run-2" / "abgas"                    # Energie abgebrochen: nur Strömungsfall
    aborted.mkdir(parents=True)
    (aborted / "log.solver").write_text("x")
    (runs / "run-3").mkdir()                               # leer (z. B. vor dem Start abgebrochen)
    transient = runs / "run-4"
    transient.mkdir()
    (transient / "cht_ergebnis.json").write_text("{}")
    (transient / "stoerfall.txt").write_text("x")
    names = ["run-1", "run-2", "run-3", "run-4"]
    assert reuse_candidate(runs, names, setup).name == "run-2"
    assert reuse_candidate(runs, ["run-1", "run-3"], setup).name == "run-1"
