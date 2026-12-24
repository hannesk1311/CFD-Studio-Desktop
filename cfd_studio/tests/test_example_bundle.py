"""Fertig gerechnetes Beispiel: verpacken, auspacken, über das Hilfe-Menü öffnen."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import numpy as np
import pytest

from cfd_studio.core import example_bundle as eb
from cfd_studio.tests.test_gui import app, window  # noqa: F401

HEAD = "FoamFile\n{{\n    version 2.0;\n    format ascii;\n    class {};\n}}\n\n"


def foam(cls: str, rows: list[str], front: str = "", tail: str = "") -> bytes:
    return (HEAD.format(cls) + front + f"{len(rows)}\n(\n" + "\n".join(rows) + "\n)\n" + tail).encode()


def numbers(b: bytes) -> np.ndarray:
    body = b.split(b"(\n", 1)[1].split(b"\n)")[0]
    return np.array(body.translate(bytes.maketrans(b"()", b"  ")).split(), float)


@pytest.fixture
def folder(tmp_path):
    from cfd_studio.core import cht_project as cp

    d = tmp_path / "Projekt"
    run = d / "laeufe" / "run-1"
    mesh = run / "constant" / "wasser" / "polyMesh"
    mesh.mkdir(parents=True)
    rng = np.random.default_rng(1)
    faces = [f"{n}({' '.join(map(str, rng.integers(0, 90_000, n)))})" for n in rng.integers(3, 9, 700)]
    (mesh / "faces").write_bytes(foam("faceList", faces))
    (mesh / "owner").write_bytes(foam("labelList", [str(i // 3) for i in range(700)]))
    (mesh / "points").write_bytes(foam("vectorField", ["(%.10g %.10g %.10g)" % tuple(p) for p in rng.random((500, 3)) - .5]))
    copy = run / "wasser" / "constant" / "polyMesh"
    copy.mkdir(parents=True)
    (copy / "faces").write_bytes((mesh / "faces").read_bytes())
    (run / "T").write_bytes(foam("volScalarField", ["%.9g" % v for v in 300 + 50 * rng.random(600)],
                                 "internalField nonuniform List<scalar>\n", ";\nboundaryField\n{\n    wand { type zeroGradient; }\n}\n"))
    (run / "log.solver").write_text("weg damit", encoding="utf-8")
    (run / "processor0").mkdir()
    (run / "processor0" / "U").write_text("weg", encoding="utf-8")
    cp.ChtProject("Rohrbündel", path=d / "baugruppe.cfdcht").save()
    (d / "geometrie").mkdir()
    (d / "geometrie" / "pfad.json").write_text(json.dumps({"step": str(d / "baugruppe" / "a.step")}), encoding="utf-8")
    return d


def test_round_trip(folder, tmp_path):
    f = tmp_path / "b.cfdbeispiel"
    eb.pack(folder, f)
    out = tmp_path / "Neu"
    seen = []
    eb.unpack(f, out, seen.append)
    assert seen[-1] == 1.0 and eb.size(f) > 0
    for rel in ("constant/wasser/polyMesh/faces", "constant/wasser/polyMesh/owner", "wasser/constant/polyMesh/faces"):
        assert (out / "laeufe/run-1" / rel).read_bytes() == (folder / "laeufe/run-1" / rel).read_bytes(), rel
    for rel in ("constant/wasser/polyMesh/points", "T"):
        a, b = ((d / "laeufe/run-1" / rel).read_bytes() for d in (folder, out))
        np.testing.assert_allclose(numbers(b), numbers(a), rtol=1e-6)
        assert a.split(b"(\n")[0] == b.split(b"(\n")[0] and a.split(b"\n)\n", 1)[1] == b.split(b"\n)\n", 1)[1]
    assert not (out / "laeufe/run-1/log.solver").exists() and not (out / "laeufe/run-1/processor0").exists()


def test_no_private_path_in_the_file(folder, tmp_path):
    """Der Ordner, in dem gerechnet wurde, steht nicht im Paket; nach dem Auspacken gilt der neue."""
    f = tmp_path / "b.cfdbeispiel"
    eb.pack(folder, f)
    with zipfile.ZipFile(f) as z:
        assert not any(b"Projekt\\\\baugruppe" in z.read(n) or str(folder).encode() in z.read(n) for n in z.namelist())
    eb.unpack(f, tmp_path / "Neu")
    step = json.loads((tmp_path / "Neu/geometrie/pfad.json").read_text(encoding="utf-8"))["step"]
    assert "Neu" in step and "@" not in step


def test_unpack_stays_in_the_folder(tmp_path):
    f = tmp_path / "boese.cfdbeispiel"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("d/0", b"x")
        z.writestr(eb.INDEX, json.dumps({"bytes": 1, "dateien": [{"pfad": "../raus.txt", "inhalt": "d/0"}]}))
    with pytest.raises(ValueError):
        eb.unpack(f, tmp_path / "Neu")
    assert not (tmp_path / "raus.txt").exists()


def test_open_from_the_menu(window, folder, tmp_path):  # noqa: F811
    f = tmp_path / "b.cfdbeispiel"
    eb.pack(folder, f)
    assert window.act_example_bundle in window.menuBar().actions()[-1].menu().actions()
    p = window.open_example_bundle(tmp_path / "ziel", f)
    assert p is not None and p.analysis == "assembly" and window.cht.project.name == "Rohrbündel"
    assert (p.directory / "laeufe/run-1/T").exists()
    assert window.open_example_bundle(tmp_path / "ziel", f).directory.name == "Beispiel_Rohrbuendel_2"


def test_broken_file_leaves_nothing_behind(window, tmp_path, monkeypatch):  # noqa: F811
    shown = []
    monkeypatch.setattr("cfd_studio.ui.main_window.QMessageBox.critical", lambda *a, **k: shown.append(a[2]))
    f = tmp_path / "kaputt.cfdbeispiel"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr(eb.INDEX, json.dumps({"bytes": 1, "dateien": [{"pfad": "a", "inhalt": "d/fehlt"}]}))
    assert window.open_example_bundle(tmp_path / "ziel", f) is None
    assert shown and not any((tmp_path / "ziel").iterdir())
    f.write_bytes(f.read_bytes()[:40])                                     # abgeschnitten
    assert window.open_example_bundle(tmp_path / "ziel", f) is None
    assert "beschädigt" in shown[-1] and not any((tmp_path / "ziel").iterdir())


def test_shipped_example_is_complete():
    """Das mitgelieferte Rohrbündel: klein genug für GitHub, mit Netz und einem in Ordnung bewerteten Lauf."""
    import cfd_studio

    f = Path(cfd_studio.__file__).parent / "examples" / "rohrbuendel_fertig.cfdbeispiel"
    assert f.stat().st_size < 100e6 and eb.size(f) > 5e8
    with zipfile.ZipFile(f) as z:
        content = {e["pfad"]: e["inhalt"] for e in json.loads(z.read(eb.INDEX))["dateien"]}
        project = json.loads(z.read(content["baugruppe.cfdcht"]))
        run, = project["runs"]
        result = json.loads(z.read(content[f"laeufe/{run}/cht_ergebnis.json"]))
    assert {"netz/constant/abgas/polyMesh/owner", f"laeufe/{run}/abgas/636/T"} <= set(content)
    assert project["mesh_signature"] and project["setup"]["condensation"] is False
    assert not result["diverged"] and result["balance_error"] < 0.02 and all(g["converged"] for g in result["goals"])
