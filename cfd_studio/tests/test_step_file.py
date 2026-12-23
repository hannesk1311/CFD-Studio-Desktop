"""STEP-Import auch aus Textdateien (*.txt) und mit Doppelendung (*.txt.STEP)."""
from pathlib import Path

import pytest

from cfd_studio.core import step_file as sf
from cfd_studio.core.cht_project import ChtProject
from cfd_studio.core.project_manager import ProjectError, create_project
from cfd_studio.geometry.test_models import write_double_pipe_steps


@pytest.fixture(scope="module")
def step_src(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("quelle")
    return write_double_pipe_steps(d)[0]


def _variants(src: Path, d: Path) -> dict[str, Path]:
    data = src.read_bytes()
    out = {"txt": d / "Flansch.txt", "doppel": d / "Modell eckig - Kopie.txt.STEP",
           "chat": d / "chat.txt", "step": d / "normal.step"}
    out["txt"].write_bytes(data)
    out["doppel"].write_bytes(data)
    out["chat"].write_bytes(b"Hier ist die Datei:\r\n```\r\n" + data + b"\r\n```\r\nViele Gruesse")
    out["step"].write_bytes(data)
    return out


def test_erkennung(step_src, tmp_path):
    v = _variants(step_src, tmp_path)
    assert all(sf.is_step_file(p) for p in v.values())
    (tmp_path / "Notiz.txt").write_text("Das ist keine STEP-Datei.")
    assert not sf.is_step_file(tmp_path / "Notiz.txt")
    assert not sf.is_step_file(tmp_path / "gibt_es_nicht.txt")


def test_step_stem():
    assert sf.step_stem(Path("Modell eckig - Kopie.txt.STEP")) == "Modell eckig - Kopie"
    assert sf.step_stem(Path("Flansch.txt")) == "Flansch"
    assert sf.step_stem(Path("a.b.step")) == "a.b"


def test_kopie_bytegleich_und_gesaeubert(step_src, tmp_path):
    v = _variants(step_src, tmp_path)
    t1 = sf.copy_as_step(v["txt"], tmp_path / "a" / "x.step")
    assert t1.read_bytes() == step_src.read_bytes()
    t2 = sf.copy_as_step(v["chat"], tmp_path / "b" / "y.step")      # Text davor/danach und Code-Zaun entfernt
    raw = t2.read_bytes()
    assert raw.startswith(b"ISO-10303-21") and raw.rstrip().endswith(b"END-ISO-10303-21;")
    assert b"Gruesse" not in raw and b"```" not in raw


def test_fehlermeldungen(tmp_path):
    kein = tmp_path / "k.txt"
    kein.write_text("hallo")
    with pytest.raises(sf.NotStepError, match="ISO-10303-21"):
        sf.copy_as_step(kein, tmp_path / "o.step")
    gekuerzt = tmp_path / "g.txt"
    gekuerzt.write_text("ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n#1 = CARTESIAN_POINT ( 'N', ( 0., 0., 0. ) ) ;\n")
    with pytest.raises(sf.NotStepError, match="unvollständig"):
        sf.copy_as_step(gekuerzt, tmp_path / "o2.step")
    falsch = tmp_path / "bild.png"
    falsch.write_bytes(b"ISO-10303-21;")
    with pytest.raises(sf.NotStepError, match="Bitte eine STEP-Datei"):
        sf.check_step(falsch)


def test_as_step_path(step_src, tmp_path):
    v = _variants(step_src, tmp_path)
    with sf.as_step_path(v["txt"]) as p:
        assert p.suffix == ".step" and p.read_bytes() == step_src.read_bytes()
        tmp = p
    assert not tmp.exists()
    with sf.as_step_path(v["step"]) as p:
        assert p == v["step"]


def test_projekt_import(step_src, tmp_path):
    v = _variants(step_src, tmp_path)
    p = create_project(tmp_path, "Test")
    target = p.import_step(v["doppel"])
    assert target.name == "Modell_eckig_-_Kopie.step" or target.suffix == ".step"
    assert target.read_bytes() == step_src.read_bytes()
    with pytest.raises(ProjectError, match="STEP"):
        (tmp_path / "x.txt").write_text("nichts")
        p.import_step(tmp_path / "x.txt")


def test_baugruppe_import(step_src, tmp_path):
    v = _variants(step_src, tmp_path)
    p = ChtProject(name="T", path=tmp_path / "cht")
    target = p.import_step(v["txt"])
    assert target.suffix == ".step" and target.parent.name == "baugruppe"
    with pytest.raises(ProjectError):
        (tmp_path / "x.txt").write_text("nichts")
        p.import_step(tmp_path / "x.txt")


def test_cad_kern_liest_txt(step_src, tmp_path):
    from cfd_studio.geometry.cad_import import _gmsh_session

    v = _variants(step_src, tmp_path)
    with _gmsh_session(v["txt"]) as gmsh:
        assert gmsh.model.getEntities(3)
