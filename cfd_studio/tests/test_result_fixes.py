"""Ergebnisse, Bericht und Export: Fehler aus dem Funktionsdurchlauf Dezember 2026."""

from __future__ import annotations

import json
import os
import time

import pytest
from PIL import Image
from PySide6.QtWidgets import QFileDialog
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph

from cfd_studio.core import cht_project as cp
from cfd_studio.postprocessing.excel import _value
from cfd_studio.postprocessing.heat_links import heat_links
from cfd_studio.postprocessing.report import _cell_markup
from cfd_studio.tests.test_boundary_page import app  # noqa: F401
from cfd_studio.tests.test_wall_page import panel, parts  # noqa: F401
from cfd_studio.ui.batch_dialog import _new_result
from cfd_studio.ui.cht_panel import save_animation


def test_comparing_variants_opens_the_file_dialog(panel, monkeypatch):
    """Der Weg über das Menü brach mit „'PosixPath' object is not callable“ ab."""
    asked = []
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a, **k: asked.append(a[2]) or ([], ""))
    monkeypatch.setattr(type(panel.project), "runs_of", lambda self: ["run-1"])
    assert panel.compare_variants() is False and asked == [str(panel.project.directory.parent)]


def test_batch_reports_only_a_run_finished_after_its_start(tmp_path):
    project = cp.create(tmp_path, "T")
    path = project.path
    since = time.time()
    assert not _new_result(path, since)
    run = project.runs_dir() / "run-1"
    run.mkdir(parents=True)
    project.runs.append("run-1")
    project.save()
    result = run / "cht_ergebnis.json"
    result.write_text(json.dumps({}), encoding="utf-8")
    os.utime(result, (since - 3600, since - 3600))
    assert not _new_result(path, since)                  # alter Lauf von früher
    os.utime(result, None)
    assert _new_result(path, since)


def test_heat_links_have_no_loop_on_one_region():
    summary = {"interfaces": [{"region_a": "fest", "region_b": "fest", "heat_flow": 8.0},
                              {"region_a": "wasser", "region_b": "fest", "heat_flow": 250.0}]}
    assert heat_links(summary) == [("fest", "wasser", 250.0)]


def test_names_with_angle_brackets_do_not_break_the_report():
    style = getSampleStyleSheet()["BodyText"]
    for text in ("A<B", "Muster <GmbH> & Co", "a<b c"):
        assert Paragraph(_cell_markup(text), style).getPlainText() == text
    kept = "<b>Fluid</b> <font color='#b3261e'>⚠</font> Q<super>2</super>"
    assert _cell_markup(kept) == kept


@pytest.mark.parametrize("text, number", [("224.8", 224.8), ("224,8", 224.8), ("-3", -3.0), ("1e-05", 1e-5)])
def test_excel_stores_numbers_as_numbers(text, number):
    assert _value(text) == number
    assert _value("run-1") == "run-1"


def test_video_without_encoder_becomes_a_gif(tmp_path, monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "imageio_ffmpeg", None)
    frames = [Image.new("RGB", (8, 8), c) for c in ("red", "blue")]
    out = save_animation(frames, tmp_path / "film.mp4")
    assert out == tmp_path / "film.gif" and out.exists()


def test_hotspot_threshold_follows_the_materials_unless_typed(panel):
    panel._threshold_from_limits([{"limit": 450.0}, {"limit": None}, {"limit": 600.0}])
    assert panel.max_threshold.value() == 450.0
    panel._threshold_set = True
    panel._threshold_from_limits([{"limit": 300.0}])
    assert panel.max_threshold.value() == 450.0


def test_default_streamlines_stay_visible_on_a_long_thin_model():
    from types import SimpleNamespace

    from cfd_studio.postprocessing.features import line_radius

    thin = SimpleNamespace(radius=0.008, internal=SimpleNamespace(bounds=(0, 0.016, 0, 0.016, 0, 1.0)))
    short = SimpleNamespace(radius=0.05, internal=SimpleNamespace(bounds=(0, 0.1, 0, 0.1, 0, 0.2)))
    assert line_radius(thin) == pytest.approx(0.001, rel=0.01)          # 1 m langes Rohr: 1 mm statt 0,1 mm
    assert line_radius(short) == pytest.approx(0.0006)                  # kurzes Modell wie bisher


def test_reynolds_number_reaches_excel_unchanged():
    import inspect

    from cfd_studio.ui import results_panel

    assert _value(f"{65432.1:.0f}") == 65432
    assert "reynolds:,.0f" not in inspect.getsource(results_panel)      # „65.432“ würde in Excel zu 65,432
