"""KI-Assistent und Ergebnisse an einem ECHT gerechneten Lauf (Rohr-in-Rohr, grobes Netz):
Kurzfassung, Laufwahl, Darstellungen und Diagramme in der Oberfläche, Vergleich, Gesprächsablauf mit einem
nachgebauten Sprachmodell. Braucht OpenFOAM und gmsh (ca. 10 min für Netz und Rechnung)."""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"
pytest.importorskip("gmsh")

from cfd_studio.core import assistant as asst  # noqa: E402
from cfd_studio.core.assistant import AiConfig, Assistant, AssistantError  # noqa: E402
from cfd_studio.solver.openfoam_manager import detect_local_backend  # noqa: E402
from cfd_studio.tests.test_assistant import FakeModel, call  # noqa: E402

pytestmark = pytest.mark.skipif(detect_local_backend() is None, reason="OpenFOAM nicht installiert")

SETUP = {"solids": [{"name": "fest_alu", "material": "aluminium", "bodies": ["body1"]},
                    {"name": "fest_stahl", "material": "steel", "bodies": ["body2"]}],
         "fluid_aenderung": {"fluid2": {"name": "abgas", "kind": "gas", "kg_h_gesamt": 10, "t_inlet": 300,
                                        "inlet": "DECKEL_ABGAS_EIN", "outlet": "DECKEL_ABGAS_AUS"},
                             "fluid1": {"name": "wasser", "kind": "liquid", "l_min_gesamt": 5, "t_inlet": 20,
                                        "inlet": "DECKEL_WASSER_EIN", "outlet": "DECKEL_WASSER_AUS"}},
         "zelle_mm": 4, "iterations": 300, "n_processes": 2}   # 4 mm: Innenrohr bekommt Zellen


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    """Projekt mit einem echten Lauf, über die Werkzeuge des Assistenten erzeugt (wie im Chat)."""
    from cfd_studio.geometry.test_models import write_cht_test_assembly

    root = tmp_path_factory.mktemp("ki")
    reuse = os.environ.get("CFDSTUDIO_KI_TESTPROJEKT")   # schon gerechnetes Projekt (spart ~10 min beim Entwickeln)
    if reuse:
        dst = root / Path(reuse).name
        shutil.copytree(reuse, dst)
        runs = sorted(d.name for d in (dst / "laeufe").iterdir() if (d / "cht_ergebnis.json").exists())
        return dst, runs[0]
    a = Assistant(AiConfig(), root=root / "projekte", on_output=lambda line: None)
    a.step_path = write_cht_test_assembly(root / "Rohr_in_Rohr.step")
    a.execute("neu", {"symmetrie": "none"})
    assert "Übernommen." in a.execute("setup", {"aenderung": SETUP})
    a.execute("netz", {})
    out = a.execute("rechnen", {"cfdstudio": True})     # schneller Löser; OpenFOAM ist Standard, braucht länger
    assert "Fehler" not in out[-300:], out[-2000:]
    assert "Energiebilanz: ok" in out, out[-2000:]                      # Wärme fließt wirklich
    runs = sorted(d.name for d in (a.project_dir / "laeufe").iterdir() if (d / "cht_ergebnis.json").exists())
    assert len(runs) == 1, out[-2000:]
    return a.project_dir, runs[0]


def _summary(folder: Path, run: str) -> dict:
    return json.loads((folder / "laeufe" / run / "cht_ergebnis.json").read_text(encoding="utf-8"))


def test_trajectories_and_flow_cut_in_every_fluid(project):
    """Strömungsbahnen in jedem Fluid (früher keine im Ringspalt) und Querschnitt mit dem ganzen Volumenstrom."""
    import numpy as np

    from cfd_studio.postprocessing import visualization as vis
    from cfd_studio.postprocessing.features import ResultFeature, _plane

    folder, run = project
    s = _summary(folder, run)
    for name, f in s["fluids"].items():
        d = vis.load_case_result(folder / "laeufe" / run / name, f["density"])
        assert d.generic, name                         # Bereich einer Baugruppe: freie Geometrie, keine Rohrachse
        lines = vis.streamlines(d, 40)
        assert lines.n_lines >= 20, name
        zs = np.asarray(lines.points)[:, 2]
        assert zs.max() - zs.min() > 0.6 * (d.internal.bounds[5] - d.internal.bounds[4]), name   # bis zum Auslass
        q_in = vis._flux(d.inlet, None)
        origin, normal = _plane(d, "flow", 0.5)
        q = vis._flux(d.internal.slice(normal=normal, origin=origin), origin, normal)
        assert abs(q / q_in - 1) < 0.1, (name, q, q_in, normal)
        assert ResultFeature("trajectories", "B").params["count"] > 0


def test_color_scale_fields_and_paraview_export(project, tmp_path):
    """Min/Max der Farbskala unter „Ergebnis“: wirken auf die Skala, bleiben je Größe gemerkt;
    „Für ParaView speichern“ schreibt eine lesbare .vtm mit allen Bereichen."""
    import numpy as np
    import pyvista as pv
    from PySide6 import QtWidgets

    from cfd_studio.app.config import AppSettings
    from cfd_studio.ui.main_window import MainWindow

    folder, run = project
    work = tmp_path / folder.name
    shutil.copytree(folder, work)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    w = MainWindow(AppSettings(), settings_file=tmp_path / "s.json", backend_factory=lambda s: detect_local_backend())
    try:
        w.show()
        w._load_project_into_ui(w._open_legacy_cht(sorted(work.glob("*.cfdcht"))[0]))
        c = w.cht
        c.show_run(run)
        app.processEvents()
        ov = c.view3d.colorbar
        assert c.scale_min.isEnabled() and "Temperatur" in c.scale_label.text() and "°C" in c.scale_min.suffix()
        lo, hi = ov.shown_range()
        assert lo < 25 and hi > 290                                    # automatisch: Wasser 20 °C … Abgas 300 °C
        c.scale_min.setValue(20.0)
        c.scale_max.setValue(100.0)
        c.scale_max.editingFinished.emit()
        app.processEvents()
        assert ov.range_override == (20.0, 100.0) and c.scale_auto.isEnabled()
        c.field_combo.setCurrentIndex(c.field_combo.findData("U_mag"))
        c._show_run_view()
        app.processEvents()
        assert ov.range_override is None and "m/s" in c.scale_min.suffix()     # andere Größe: eigene Skala
        c.field_combo.setCurrentIndex(c.field_combo.findData("T"))
        c._show_run_view()
        app.processEvents()
        assert ov.range_override == (20.0, 100.0)                      # Temperatur: gemerkt
        c.scale_min.setValue(150.0)                                    # Min > Max: abgelehnt
        c.scale_min.editingFinished.emit()
        assert ov.range_override == (20.0, 100.0) and c.scale_min.value() == 20.0
        c.scale_auto.click()
        app.processEvents()
        assert ov.range_override is None and not c.scale_auto.isEnabled()

        vtm = c.export_paraview(open_folder=False)
        assert vtm == work / "laeufe" / run / "paraview" / f"{run}.vtm" and (vtm.parent / "LIESMICH.txt").exists()
        blocks = pv.read(str(vtm))
        names = [blocks.get_block_name(i) for i in range(len(blocks))]
        s = _summary(work, run)
        for f in s["fluids"]:
            assert f in names and f"{f} – Wände" in names
        assert sum(1 for n in names if n.split(" (")[0] in s["solids"]) == len(s["solids"])
        gas = blocks[names.index("abgas")]
        t = np.asarray(gas.cell_data["Temperatur [°C]"])
        assert 250 < t.max() <= 301 and "Geschwindigkeitsvektor [m/s]" in gas.cell_data   # °C, nicht Kelvin
        assert "Wandwärmestromdichte [W/m²]" in blocks[names.index("abgas – Wände")].cell_data
    finally:
        w.modified = False
        w.close()


def _second_run(folder: Path, run: str) -> str:
    """Zweiten Lauf als Kopie mit 10 % mehr Wärmestrom anlegen (Variante) und im Projekt eintragen."""
    from cfd_studio.core import cht_project as cp

    name = run + "-b"
    dst = folder / "laeufe" / name
    if not dst.exists():
        shutil.copytree(folder / "laeufe" / run, dst)
        s = _summary(folder, run)
        s["heat_flow"] *= 1.1
        (dst / "cht_ergebnis.json").write_text(json.dumps(s), encoding="utf-8")
        proj = cp.load(sorted(folder.glob("*.cfdcht"))[0])
        proj.runs.append(name)
        proj.save()
    return name


def test_summary_tool_on_a_real_run(project):
    folder, run = project
    a = Assistant(AiConfig(), root=folder.parent)
    a.project_dir = folder
    text = a.execute("zusammenfassung", {})
    s = _summary(folder, run)
    lines = text.splitlines()
    assert lines[0] == f"KURZFASSUNG {run}" and lines[1].startswith("Bewertung: ")
    assert lines[2].startswith("Kernaussage: abgas kühlt von 300.0 auf ")
    assert f"Wärmestrom: {abs(s['heat_flow']):.1f} W" in text or f"Wärmestrom: {abs(s['heat_flow']) / 1000:.2f} kW" in text
    t_out = s["fluids"]["abgas"]["outlet_temperature"]
    assert f"300.0 → {t_out:.1f} °C" in text
    assert "Handrechnung (Plausibilität):" in text and "Bilanz: abgegeben" in text
    assert "Prüfungen:" in text and "Nächster Schritt (Vorschlag):" in lines[-1]
    # Handrechnung und Löser stimmen am echten Lauf überein (Energiebilanz des Lösers)
    dev = float(text.split("Abweichung ")[1].split(" %")[0])
    assert abs(dev) < 5.0, text
    # deutlich kürzer als die lange Tabelle
    full = a.execute("ergebnis", {})
    assert len(text) < 0.6 * len(full) and "[Wärmedurchgang]" in full


def test_run_argument_is_checked(project):
    folder, run = project
    a = Assistant(AiConfig(), root=folder.parent)
    a.project_dir = folder
    with pytest.raises(AssistantError, match=f"Läufe: .*{run}"):
        a.execute("zusammenfassung", {"lauf": "gibtsnicht"})
    assert a.execute("ergebnis", {"lauf": run}).count(f"ERGEBNIS {run}") == 1
    other = _second_run(folder, run)
    text = a.execute("zusammenfassung", {})                    # Standard: letzter Lauf, mit Vergleich
    assert text.startswith(f"KURZFASSUNG {other}") and f"Gegenüber {run}: Wärmestrom +10.0 %" in text
    old = a.execute("zusammenfassung", {"lauf": run})
    assert old.startswith(f"KURZFASSUNG {run}") and "Gegenüber" not in old


def test_model_gets_summary_and_answers_in_the_format(project, tmp_path):
    """Gesprächsablauf: Nutzer fragt nach dem Ergebnis → Modell ruft zusammenfassung → Antwort mit Formatvorgabe."""
    folder, _run = project
    answer = ("**Bewertung:** mit Vorbehalt – Druckverlust nur grob\n**Ergebnis:** …\n**Vorschlag:** "
              "Mit OpenFOAM gegenrechnen?")
    fake = FakeModel([call("zusammenfassung", {}, 0), {"content": answer}])
    try:
        a = Assistant(AiConfig(kind="openai", base_url=fake.url + "/v1", model="test"), root=tmp_path)
        a.project_dir = folder
        changed = []
        a.on_changed = changed.append
        said = []
        assert a.send("Was ist bei der Rechnung herausgekommen?", said.append) == "done"
        assert said[-1] == answer and changed == ["zusammenfassung"]          # Oberfläche zeigt den Lauf
        tool = [m for m in a.history if m["role"] == "tool"][0]["content"]
        assert tool.startswith("KURZFASSUNG") and "Nächster Schritt" in tool
        _path, body, _h = fake.requests[0]
        names = {t["function"]["name"] for t in body["tools"]}
        assert {"zusammenfassung", "ergebnis", "darstellung"} <= names
        view = next(t for t in body["tools"] if t["function"]["name"] == "darstellung")["function"]
        assert {"temperaturverlauf", "zielgroessen", "vergleich"} <= set(view["parameters"]["properties"]["ansicht"]["enum"])
        assert "lauf" in view["parameters"]["properties"]
        system = body["messages"][0]["content"]
        assert "**Bewertung:**" in system and "zusammenfassung: Erste Wahl" in system
    finally:
        fake.close()


def test_views_and_diagrams_in_the_gui(project, tmp_path):
    """Darstellung über den Assistenten in der echten Oberfläche: 3D mit echten Feldern, jeder Diagramm-Reiter,
    Diagramm als Berichtsbild, Laufwahl, Vergleich, Fehlermeldungen."""
    from PySide6 import QtWidgets

    from cfd_studio.app.config import AppSettings
    from cfd_studio.postprocessing import report_images as ri
    from cfd_studio.ui.main_window import MainWindow

    folder, run = project
    other = _second_run(folder, run)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    s = AppSettings()
    s.ai_kind, s.ai_base_url, s.ai_model = "openai", "http://127.0.0.1:9/v1", "test"
    w = MainWindow(s, settings_file=tmp_path / "settings.json", backend_factory=lambda st: detect_local_backend())
    try:
        p = w.show_assistant()
        w._load_project_into_ui(w._open_legacy_cht(sorted(folder.glob("*.cfdcht"))[0]))
        app.processEvents()
        p.assistant.project_dir = folder
        cht = w.cht
        result = {}

        def view(**args):
            result.clear()

            def work():
                try:
                    result["r"] = p.assistant.execute("darstellung", args)
                except Exception as e:  # noqa: BLE001
                    result["r"] = e
            t = threading.Thread(target=work)
            t.start()
            end = time.time() + 60
            while t.is_alive() and time.time() < end:
                app.processEvents()
                time.sleep(0.02)
            assert not t.is_alive()
            return result["r"]

        out = view(ansicht="laengsschnitt", groesse="temperatur", lauf=run)
        assert isinstance(out, str) and "Temperatur" in out, out
        assert cht.current_run == run and cht.view3d.data is not None
        assert cht.view3d.data.internal.n_cells > 1000 and "T" in cht.view3d.data.internal.cell_data
        tabs = {"temperaturverlauf": "Temperaturverlauf", "zielgroessen": "Zielgrößen", "konvergenz": "Konvergenz",
                "maximaltemperaturen": "Maximaltemperaturen", "ergebnistabelle": "Ergebnisse", "flaechen": "Flächen"}
        for key, tab in tabs.items():
            out = view(ansicht=key)
            assert isinstance(out, str) and f"Reiter „{tab}“ ({run})" in out, (key, out)
            assert cht.center.tabText(cht.center.currentIndex()) == tab and cht.center.bar_visible()
        assert cht.goal_list.count() >= 1                      # Zielgrößen des echten Laufs
        n0 = len(ri.list_images(folder / "laeufe" / run))
        out = view(ansicht="temperaturverlauf", bild=True)
        assert "als Bild für den Bericht festgehalten" in out, out
        imgs = ri.list_images(folder / "laeufe" / run)
        assert len(imgs) == n0 + 1 and imgs[-1]["caption"].endswith("Temperaturverlauf")
        assert "nur für Diagramme" in view(ansicht="maximaltemperaturen", bild=True)
        out = view(ansicht="vergleich")
        assert "Vergleichstabelle aller 2 Läufe" in out and cht.center.currentWidget() is cht.compare
        assert cht.compare.columnCount() >= 3
        out = view(ansicht="laengsschnitt", lauf=other)
        assert cht.current_run == other and isinstance(out, str)
        bad = view(ansicht="laengsschnitt", lauf="gibtsnicht")                      # Meldung ans Modell
        assert isinstance(bad, AssistantError) and f"Läufe: {run}, {other}" in str(bad)
        assert cht.current_run == other                                            # Ansicht unverändert
        assert isinstance(view(ansicht="regenbogen"), AssistantError)
        assert isinstance(view(ansicht="laengsschnitt", lauf=3), AssistantError)
    finally:
        w.modified = False
        w.close()
        w.deleteLater()
        app.processEvents()


def test_views_need_the_gui_and_check_arguments(tmp_path):
    a = Assistant(AiConfig(), root=tmp_path)
    a.project_dir = tmp_path
    with pytest.raises(AssistantError, match="nur die Oberfläche"):
        a.execute("darstellung", {"ansicht": "temperaturverlauf"})
    with pytest.raises(AssistantError, match="lauf"):
        asst.Assistant._check_view({"ansicht": "zielgroessen", "lauf": ["x"]})
    asst.Assistant._check_view({"ansicht": "vergleich"})
    assert set(asst.VIEWS) >= {"temperaturverlauf", "zielgroessen", "konvergenz", "maximaltemperaturen",
                               "ergebnistabelle", "flaechen", "vergleich"}
    a.project_dir = None
    with pytest.raises(AssistantError, match="noch kein Projekt"):
        a.execute("zusammenfassung", {})
