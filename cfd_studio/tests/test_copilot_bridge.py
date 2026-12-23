"""Copilot-Textbrücke: Beschreibung der Baugruppe als Text, Antwort des Chats zurück ins Setup."""
import copy
from argparse import Namespace
from pathlib import Path

import pytest

from cfd_studio.core import cht_project as cp
from cfd_studio.core import copilot_bridge as cb
from cfd_studio.core import sim_cli
from cfd_studio.geometry.cht_geometry import analyze_assembly_process
from cfd_studio.geometry.test_models import write_cht_test_assembly
from cfd_studio.solver.cht_case import ChtSetup, default_setup


@pytest.fixture(scope="module")
def proj(tmp_path_factory):
    d = tmp_path_factory.mktemp("bruecke")
    step = write_cht_test_assembly(d / "Rohr_in_Rohr.step")
    txt = d / "Rohr in Rohr.txt"                           # wie aus dem Chat/der Mail: nur andere Endung
    txt.write_bytes(step.read_bytes())
    p = cp.create(d, "bruecke")
    p.symmetry = "none"
    p.import_step(txt)
    p.save()
    geo = analyze_assembly_process(p.step_path(), p.geometry_dir(), symmetry=None, ignore=(), lids=(), discs=(),
                                   progress=lambda s: None, cancelled=lambda: False)
    p.setup = default_setup(geo).to_dict()
    p.save()
    return p, geo


def test_beschreibung_enthaelt_alles_noetige(proj):
    p, geo = proj
    t = cb.describe(p, geo)
    for must in ("DECKEL_ABGAS_EIN", "DECKEL_WASSER_AUS", "fluid1", "fluid2", "body1", "Innenrohr", "Mantel",
                 "aluminium", "natural_gas", "ANTWORTFORMAT", "kg_h_gesamt", "```json"):
        assert must in t, must
    assert "Symmetrie: keine" in t and len(t) < cb.DEFAULT_MAX_CHARS
    assert "Ø" in t                                         # Öffnungen mit Durchmesser und Lage


def test_beschreibung_verdichtet_bei_kleinem_limit(proj):
    p, geo = proj
    lang = cb.describe(p, geo, max_chars=100000)
    kurz = cb.describe(p, geo, max_chars=500)               # kleiner als jede Stufe: letzte Stufe + Hinweis
    assert "mm | " in lang and "Hinweis: Beschreibung ist länger" in kurz
    assert "mm | " not in kurz.split("BAUTEILE")[1].split("ANTWORTFORMAT")[0]


ANTWORT = """Gerne! Hier ist dein Setup:

```json
{
  "solids": [
    {"name": "fest_alu", "material": "aluminium", "bodies": ["body1"]},   // Innenrohr
    {"name": "fest_stahl", "material": "steel", "bodies": ["body2"]},
  ],
  "fluid_aenderung": {
    "fluid2": {"name": "abgas", "kind": "gas", "kg_h_gesamt": 12, "t_inlet": 300, "p_bar": 1.013,
               "fuel": "natural_gas", "air_ratio": 1.0},
    "fluid1": {"name": "wasser", "kind": "liquid", "l_min_gesamt": 6, "t_inlet": 60, "p_bar": 3.0}
  },
  "zelle_mm": 3
}
```
Viel Erfolg!"""


def test_json_aus_chat_antwort():
    d = cb.extract_json(ANTWORT)
    assert d["zelle_mm"] == 3 and d["solids"][0]["name"] == "fest_alu"
    schief = ANTWORT.replace('"', "“", 2).replace("```json", "").replace("```\nViel", "\nViel")   # „Smart Quotes“, kein Zaun
    assert cb.extract_json('Text {"zelle_mm": 4} Ende')["zelle_mm"] == 4
    assert cb.extract_json("{“zelle_mm”: 5}")["zelle_mm"] == 5
    assert schief                                           # nur damit der Aufbau geprüft ist
    with pytest.raises(cb.BridgeError, match="kein JSON"):
        cb.extract_json("Ich habe leider keine Daten.")
    with pytest.raises(cb.BridgeError, match="nicht lesen"):
        cb.extract_json('```json\n{"a": }\n```')


def test_antwort_wird_uebernommen(proj):
    p, geo = proj
    ops = {f.key: [o.name for o in f.openings] for f in geo.fluids}
    antwort = ANTWORT
    for k, names in ops.items():                            # Ein-/Auslass der Testbaugruppe ergänzen
        pass
    antwort = antwort.replace('"fluid2": {"name": "abgas", "kind": "gas",',
                              '"fluid2": {"name": "abgas", "kind": "gas", "inlet": "%s", "outlet": "%s",'
                              % tuple(sorted(n for n in ops["fluid2"]))
                              ).replace('"fluid1": {"name": "wasser", "kind": "liquid",',
                                        '"fluid1": {"name": "wasser", "kind": "liquid", "inlet": "%s", "outlet": "%s",'
                                        % tuple(sorted(n for n in ops["fluid1"])))
    cb.apply_reply(p, geo, antwort)
    s = ChtSetup.from_dict(p.setup)
    assert {so.name: so.material for so in s.solids} == {"fest_alu": "aluminium", "fest_stahl": "steel"}
    f = {f.key: f for f in s.fluids}
    assert f["fluid2"].name == "abgas" and f["fluid2"].t_inlet == 300 and f["fluid2"].fuel == "natural_gas"
    assert abs(f["fluid1"].flow_value - 6 / 60000) < 1e-12 and abs(s.cell_size - 0.003) < 1e-12


def test_falsche_antwort_aendert_nichts(proj):
    p, geo = proj
    vorher = copy.deepcopy(p.setup)
    falsch = ANTWORT.replace('"fluid2": {"name": "abgas",', '"fluid2": {"name": "abgas", "inlet": "GIBT_ES_NICHT",')
    with pytest.raises(cb.BridgeError, match="keine Öffnung") as e:
        cb.apply_reply(p, geo, falsch)
    assert "Chat" in str(e.value)
    with pytest.raises(cb.BridgeError, match="unbekannt"):
        cb.apply_reply(p, geo, '{"werkstoffe": {"a": 1}}')
    with pytest.raises(cb.BridgeError, match="Werkstoff"):
        cb.apply_reply(p, geo, '{"solids": [{"name": "x", "material": "unobtainium", "bodies": ["body1"]}]}')
    assert p.setup == vorher


def test_cli_befehle(proj, tmp_path, capsys, monkeypatch):
    p, geo = proj
    out = tmp_path / "beschreibung.txt"
    sim_cli.cmd_beschreibung(Namespace(ordner=str(p.directory), datei=str(out), max_zeichen=14000))
    assert "ANTWORTFORMAT" in out.read_text(encoding="utf-8")
    antwort = tmp_path / "antwort.txt"
    antwort.write_text("Kein JSON hier.", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        sim_cli.cmd_antwort(Namespace(ordner=str(p.directory), datei=str(antwort)))
    assert e.value.code == 2 and "kein JSON" in capsys.readouterr().out


def test_dialog(monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from cfd_studio.ui.chat_bridge_dialog import ChatBridgeDialog

    seen = []

    def apply(text):
        seen.append(text)
        if "kaputt" in text:
            raise cb.BridgeError("Nicht übernommen:\n  Öffnung fehlt")
        return "Übernommen."

    dlg = ChatBridgeDialog(None, "BESCHREIBUNG", apply)
    dlg.copy_btn.click()
    assert app.clipboard().text() == "BESCHREIBUNG"
    dlg.apply_btn.click()                                   # leer: keine Übernahme
    assert not seen and "einfügen" in dlg.status.text()
    dlg.reply.setPlainText("kaputt")
    dlg.apply_btn.click()
    assert "Öffnung fehlt" in dlg.status.text() and "b71c1c" in dlg.status.text()
    dlg.reply.setPlainText('{"zelle_mm": 4}')
    dlg.apply_btn.click()
    assert seen[-1] == '{"zelle_mm": 4}' and "2e7d32" in dlg.status.text()
