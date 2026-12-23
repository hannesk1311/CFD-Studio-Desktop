"""B3: Hilfefenster mit Anleitung je Funktion."""

import re

import pytest

from cfd_studio.ui import help_window as hw


def test_all_topics_exist_with_title_and_valid_links():
    seen = set()
    for t in hw.all_topics():
        assert t not in seen
        seen.add(t)
        p = hw.topic_path(t)
        assert p.exists(), t
        assert hw.topic_text(t).startswith("# "), t
        for link in re.findall(r"\]\(([^)#]+\.md)\)", hw.topic_text(t)):
            assert (p.parent / link).resolve().exists(), (t, link)
    assert len(seen) >= 40
    # jede Seite des Analysebaums hat eine Anleitung
    for key, topic in hw.CONTEXT.items():
        assert topic in seen, key


def test_search_and_context():
    hits = [t for t, _ in hw.search("Halbmodell")]
    assert hits and "baugruppe_import" in hits
    assert hw.search("Taupunkt Kondensat")[0][0] == "kondensation"
    assert hw.search("xyzunbekannt") == []
    assert hw.context_topic("mesh", True) == "netz_baugruppe"
    assert hw.context_topic("mesh", False) == "netz"
    assert hw.context_topic(None, False) == "ueberblick"


def test_help_window(qtbot=None):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    w = hw.HelpWindow()
    assert w.current == "ueberblick" and "Programmoberfläche" in w.view.toPlainText()
    assert w.show_topic("varianten") and "Varianten" in w.view.toPlainText()
    w._on_link(hw.QUrl.fromLocalFile(str(hw.TOPICS / "glossar.md")))
    assert w.current == "glossar"
    w._step(-1)
    assert w.current == "varianten" and w.forward.isEnabled()
    w._on_link(hw.QUrl.fromLocalFile(str(hw.DOCS / "installation_windows.md")))
    assert w.current == "../installation_windows"
    w.search_edit.setText("Grenzschichtzellen")
    head = w.tree.topLevelItem(0)
    assert head.text(0).startswith("Suchergebnisse") and head.childCount() >= 2
    w.search_edit.setText("")
    assert w.tree.topLevelItemCount() == len(hw.CONTENTS)
    w.close()
    app.processEvents()


def test_ai_help_prompt_and_dialog():
    from cfd_studio.core import ai_help

    t = ai_help.template()
    assert "CFD Studio" in t and "wsl --install" in t and ai_help.PLACEHOLDER_PROBLEM in t
    p = ai_help.build_prompt("Fehler bei /home/xy", system="- Windows 11", checks="- [OK] WSL2",
                             log="Zeile 1\nFehler: blockMesh")
    assert "- Windows 11" in p and "Fehler: blockMesh" in p and ai_help.PLACEHOLDER_LOG not in p
    import getpass
    from pathlib import Path
    assert str(Path.home()) not in ai_help.anonymize(f"{Path.home()}/projekt") and \
        "<E-Mail>" in ai_help.anonymize("mail an max.mustermann@example.com")
    if len(getpass.getuser()) >= 3:
        assert getpass.getuser() not in ai_help.anonymize(f"Benutzer {getpass.getuser()}")

    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from cfd_studio.core.system_check import CheckItem
    from cfd_studio.ui.ai_help_dialog import AiHelpDialog

    d = AiHelpDialog(None, "Protokoll: snappyHexMesh abgebrochen")
    d.problem.setPlainText("Vernetzung bricht ab")
    text = d.build([CheckItem("WSL2", True, "installiert"), CheckItem("OpenFOAM-Umgebung", False, "fehlt", "apt …")])
    assert "Vernetzung bricht ab" in text and "[FEHLER] OpenFOAM-Umgebung" in text and "snappyHexMesh abgebrochen" in text
    d.copy()
    assert QApplication.clipboard().text() == text
    d.close()
