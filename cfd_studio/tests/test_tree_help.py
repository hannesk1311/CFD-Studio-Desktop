"""„?“-Knopf im Analysebaum führt zur passenden Hilfeseite."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from cfd_studio.tests.test_simulations import _geo  # noqa: E402
from cfd_studio.ui import help_window as hw  # noqa: E402
from cfd_studio.ui.tree_help import help_topic_for  # noqa: E402


def test_topics_exist_for_all_tree_labels():
    samples = [("Simulationen", None, ("simfolder", None)), ("Eingabedaten", "geometry", None),
               ("Fluid und Randbedingungen", "fluids", None), ("Einlass abgas: nicht gewählt", "fluids", None),
               ("Wand Mantel: adiabat", "walls", None), ("Netz", "mesh", None), ("Zielgrößen", "goals", None),
               ("Läufe", "results", None), ("Fallstudie x", "results", ("casestudy", "x")),
               ("Festigkeit y", "results", ("fem", "y")), ("Taupunkt / Kondensat", "results", ("view", "dew")),
               ("Stromlinien", "results", ("view", "streamlines")), ("Unbekannt", "solids", None)]
    for text, page, data in samples:
        topic = help_topic_for(text, page, data)
        assert hw.topic_path(topic).exists(), (text, topic)
    assert help_topic_for("Simulationen", None, ("simfolder", None)) == "simulationen"
    assert help_topic_for("Netz", "mesh", None) == "netz_baugruppe"


def test_question_mark_in_each_page_opens_matching_help(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QToolButton

    from cfd_studio.app.config import AppSettings
    from cfd_studio.core import cht_project as cp
    from cfd_studio.ui import cht_panel
    QApplication.instance() or QApplication([])
    p = cht_panel.ChtPanel(AppSettings(view3d="static"), lambda s: None)
    p.project = cp.create(tmp_path, "T")
    p.geo = _geo()
    p._load_into_ui()
    shown = []
    monkeypatch.setattr(hw, "show_help", lambda topic=None, parent=None: shown.append(topic))
    expect = {"geometry": "baugruppe_import", "fluids": "fluide_baugruppe", "solids": "festkoerper",
              "mesh": "netz_baugruppe", "results": "ergebnisse_baugruppe", "walls": "wandbedingungen",
              "goals": "zielgroessen", "solver": "rechensteuerung_baugruppe"}
    for key, topic in expect.items():
        p.select_page(key)
        page = p.pages.widget(p.page_index[key])
        btns = [b for b in page.findChildren(QToolButton) if b.objectName() == "helpButton"]
        assert len(btns) == 1, key
        shown.clear()
        btns[0].click()
        assert shown == [topic], (key, shown)
        assert hw.topic_path(topic).exists()
    # Baum zeigt keine ?-Knöpfe mehr
    assert p.tree.itemDelegate().__class__.__name__ == "QStyledItemDelegate"
    # mit gewähltem Baumeintrag kommt das genauere Thema
    p.tree.expandAll()
    it = next(i for i in _items(p.tree) if i.text(0) == "Zieldarstellungen")
    p.tree.setCurrentItem(it)
    shown.clear()
    p._page_help("goals")
    assert shown == ["zielgroessen"]
    p.close()


def _items(tree):
    from PySide6.QtWidgets import QTreeWidgetItemIterator
    it = QTreeWidgetItemIterator(tree)
    while it.value():
        yield it.value()
        it += 1
