"""Einrichtung von OpenFOAM für Windows: Ordnerwahl, Prüfsumme, Schutz fremder Ordner (ohne Download)."""

import json
from pathlib import Path

import pytest

from cfd_studio.tools import openfoam_windows as ow


@pytest.mark.parametrize("local, own", [("C:/Users/Max/AppData/Local", True), ("C:/Users/Max M/AppData/Local", False),
                                        ("C:/Users/Jürgen/AppData/Local", False)])
def test_target_folder_without_spaces_and_umlauts(monkeypatch, local, own):
    monkeypatch.setenv("LOCALAPPDATA", local)
    monkeypatch.setenv("SystemDrive", "C:")
    t = str(ow.target_folder())
    assert t.endswith(ow.FOLDER) and " " not in t and ("Users" in t) == own


def test_changed_package_is_rejected_and_nothing_remains(tmp_path):
    pkg = tmp_path / "paket.exe"
    pkg.write_bytes(b"falsch")
    with pytest.raises(ow.SetupError, match="Prüfsumme"):
        ow.install(tmp_path / "ziel", pkg, lambda s: None)
    assert not (tmp_path / "ziel").exists()


def test_foreign_folder_is_never_deleted(tmp_path):
    (tmp_path / "ziel").mkdir()
    (tmp_path / "ziel" / "wichtig.txt").write_text("x", encoding="utf-8", newline="\n")
    with pytest.raises(ow.SetupError, match="belegt"):
        ow.install(tmp_path / "ziel", tmp_path / "egal.exe", lambda s: None)
    assert (tmp_path / "ziel" / "wichtig.txt").exists()


def test_own_incomplete_folder_is_replaced(tmp_path, monkeypatch):
    ziel = tmp_path / "ziel"
    ziel.mkdir()
    (ziel / ow.MARKER).write_text("{}", encoding="utf-8", newline="\n")
    (ziel / "rest").mkdir()
    for name in ("verify", "extract_openfoam", "extract_msmpi", "check"):
        monkeypatch.setattr(ow, name, lambda *a: None)
    ow.install(ziel, tmp_path / "egal.exe", lambda s: None)
    assert [p.name for p in ziel.iterdir()] == [ow.MARKER]
    assert json.loads((ziel / ow.MARKER).read_text(encoding="utf-8"))["fertig"] is True


def test_space_and_low_disk_are_reported(tmp_path, monkeypatch):
    with pytest.raises(ow.SetupError, match="Leerzeichen"):
        ow.install(tmp_path / "mit leer", say=lambda s: None)
    monkeypatch.setattr(ow, "NEED_GB", 1e9)
    with pytest.raises(ow.SetupError, match="Speicherplatz"):
        ow.install(tmp_path / "ziel", say=lambda s: None)
    assert not (tmp_path / "ziel").exists()


def test_download_error_is_understandable(tmp_path):
    with pytest.raises(ow.SetupError, match="Internetverbindung"):
        ow.download(tmp_path / "x", lambda s: None, url=Path(tmp_path / "fehlt").as_uri())
