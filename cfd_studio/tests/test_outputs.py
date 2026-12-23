"""Berichte, Bilder und Animationen: geordnet im Projektordner ablegen."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6.QtGui", exc_type=ImportError)

from cfd_studio.ui import outputs  # noqa: E402


@pytest.fixture(autouse=True)
def reset():
    yield
    outputs.set_target(None)


def test_without_project_the_ui_asks():
    outputs.set_target(None)
    assert outputs.auto_path(outputs.IMAGES, "Ansicht", ".png") is None
    outputs.set_target(lambda: None)
    assert outputs.auto_path(outputs.IMAGES, "Ansicht", ".png") is None


def test_folders_by_kind_and_run(tmp_path):
    outputs.set_target(lambda: (tmp_path, "Lauf_01"))
    image = outputs.auto_path(outputs.IMAGES, "Ergebnis – Temperatur [°C]", ".png")
    assert image.parent == tmp_path / "Bilder" / "Lauf_01" and image.parent.is_dir()
    assert image.name.startswith("Ergebnis_Temperatur_[°C]_") and image.suffix == ".png"
    report = outputs.auto_path(outputs.REPORTS, "Bericht_Rohr", ".pdf")
    assert report.parent == tmp_path / "Berichte" and report.name.startswith("Bericht_Rohr_Lauf_01_")
    film = outputs.auto_path(outputs.ANIMATIONS, "Querschnitt", ".gif")
    assert film.parent == tmp_path / "Animationen" / "Lauf_01"


def test_nothing_is_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(outputs.time, "strftime", lambda _f: "2026-01-01_10-00-00")
    first = outputs.new_path(tmp_path, outputs.IMAGES, 'a<b>:"c"', ".png")
    first.write_text("x")
    second = outputs.new_path(tmp_path, outputs.IMAGES, 'a<b>:"c"', ".png")
    assert second != first and second.name.endswith("_2.png")
    assert not set('<>:"') & set(first.name)
