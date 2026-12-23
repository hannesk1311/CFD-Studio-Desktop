"""Berichtsvorlage: Prüfung, Speichern, Kapitelfilter mit Neunummerierung, Dialog."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph

from cfd_studio.postprocessing import report_template as rt
from cfd_studio.postprocessing.report import _Sec, _apply_sections


def test_validate_and_roundtrip(tmp_path):
    t = rt.ReportTemplate(company="X", sections=["eingaben", "yplus"])
    p = rt.save_template(t, tmp_path / "v.json")
    assert rt.ReportTemplate.from_dict(__import__("json").loads(p.read_text(encoding="utf-8"))) == t
    with pytest.raises(ValueError):
        rt.ReportTemplate(accent="rot").validate()
    with pytest.raises(ValueError):
        rt.ReportTemplate(sections=["gibtsnicht"]).validate()
    with pytest.raises(ValueError):
        rt.ReportTemplate(logo=str(tmp_path / "fehlt.png")).validate()


def test_unknown_keys_in_file_are_ignored():
    t = rt.ReportTemplate.from_dict({"company": "A", "zukunft": 1})
    assert t.company == "A"


def test_sections_filter_and_renumber():
    h2 = ParagraphStyle("h2")
    story = [_Sec("eingaben"), Paragraph("1  Eingaben", h2), Paragraph("a", ParagraphStyle("x")),
             _Sec("ergebnisse"), Paragraph("2  Ergebnisse", h2), Paragraph("b", ParagraphStyle("x")),
             _Sec("yplus"), Paragraph("3  Wand y+", h2)]
    out = _apply_sections(story, rt.ReportTemplate(sections=["eingaben", "yplus"]))
    heads = [p.text for p in out if getattr(p.style, "name", "") == "h2"]
    assert heads == ["1 Eingaben", "2 Wand y+"]
    assert len(out) == 3
    # ohne Vorlage bleibt alles, nur die Marken verschwinden
    assert len(_apply_sections(story, None)) == 5


def test_dialog_builds_template(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from cfd_studio.ui.report_template_dialog import ReportTemplateDialog
    QApplication.instance() or QApplication([])
    d = ReportTemplateDialog(None, rt.ReportTemplate())
    d.company.setText("Muster")
    d.checks["yplus"].setChecked(False)
    t = d.template()
    assert t.company == "Muster" and "yplus" not in t.sections and "eingaben" in t.sections
