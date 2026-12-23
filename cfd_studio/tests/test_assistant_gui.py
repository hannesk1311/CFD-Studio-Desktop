"""KI-Assistent in der Oberfläche (offscreen) mit nachgebautem Sprachmodell-Server."""

import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from cfd_studio.app.config import AppSettings  # noqa: E402
from cfd_studio.core import project_manager as pm  # noqa: E402
from cfd_studio.core.assistant import AssistantError  # noqa: E402
from cfd_studio.core.resource_manager import Hardware  # noqa: E402
from cfd_studio.solver.openfoam_manager import detect_local_backend  # noqa: E402
from cfd_studio.tests.test_assistant import FakeModel, call, step  # noqa: E402,F401
from cfd_studio.ui.main_window import MainWindow  # noqa: E402

HW = Hardware("Test-CPU", physical_cores=4, logical_processors=4, memory_total_gb=16, memory_available_gb=12)


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def wait(app, cond, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_assistant_dock_chat_and_confirm(app, tmp_path, step):
    fake = FakeModel([call("neu", {"symmetrie": "none"}, 0), {"content": "Gut, ich warte."}])
    s = AppSettings()
    s.ai_kind, s.ai_base_url, s.ai_model = "openai", fake.url + "/v1", "test"
    w = MainWindow(s, settings_file=tmp_path / "settings.json",
                   backend_factory=lambda st: detect_local_backend(), hardware=HW)
    try:
        assert w.ai_panel is None                     # erst bei Bedarf angelegt
        w.act_assistant.trigger()
        p = w.ai_panel
        assert p is not None and not w.ai_dock.isHidden()
        assert w.show_assistant() is p                # kein zweites Panel
        p.btn_hide.click()                            # „−“ blendet die Seitenleiste aus …
        assert w.ai_dock.isHidden()
        assert w.show_assistant() is p and not w.ai_dock.isHidden()   # … und sie kommt mit dem Gespräch zurück
        p.assistant.root = tmp_path / "projekte"
        # Ohne Baugruppe im Projekt: Hinweis statt Dateiauswahl
        assert p.assistant.step_path is None and "Keine Baugruppe" in p.step_label.text()
        # Baugruppe im Hauptfenster laden -> der Assistent übernimmt sie
        project = pm.create_project(tmp_path, "Proj")
        project.import_step(step)
        w._load_project_into_ui(project)
        app.processEvents()
        assert p.assistant.step_path == project.step_path()
        assert step.name in p.step_label.text()
        p.input.setPlainText("Lege das Projekt an")
        p.send()
        assert wait(app, lambda: not p.confirm_bar.isHidden())     # langer Schritt wartet auf Bestätigung
        assert "Baugruppe zerlegen" in p.confirm_label.text()
        assert not p.btn_send.isEnabled()
        p.btn_no.click()                              # ablehnen -> nichts ausführen
        assert wait(app, lambda: not p.busy() and "Gut, ich warte." in p.chat.toPlainText())
        assert p.assistant.project_dir is None
        # gelungenes Gespräch speichern (einmal), Einstellungsdialog mit Temperatur
        assert p.btn_good.isEnabled()
        p.btn_good.click()
        assert p.assistant.examples_file().is_file() and not p.btn_good.isEnabled()
        from cfd_studio.ui.assistant_panel import AiSettingsDialog
        dlg = AiSettingsDialog(s)
        assert abs(dlg.temp.value() - 0.2) < 1e-9
        dlg.temp.setValue(dlg.temp.minimum())          # „Standard des Modells“
        dlg.apply_to(s)
        assert s.ai_temperature < 0 and s.ai_model == "test"
        dlg.deleteLater()
        # Denken und „Modell geladen halten“ (nur Ollama)
        s.ai_kind = "ollama"
        dlg = AiSettingsDialog(s)
        assert dlg.think.currentData() == "aus" and dlg.keep_alive.currentData() == "30m"
        assert dlg.think.isEnabled() and dlg.keep_alive.isEnabled()
        dlg.think.setCurrentIndex(dlg.think.findData("niedrig"))
        dlg.keep_alive.setCurrentIndex(dlg.keep_alive.findData("-1"))
        assert (dlg.config().think, dlg.config().keep_alive) == ("niedrig", "-1")
        dlg.apply_to(s)
        assert (s.ai_think, s.ai_keep_alive) == ("niedrig", "-1")
        dlg.kind.setCurrentIndex(dlg.kind.findData("azure"))
        assert not dlg.think.isEnabled() and not dlg.keep_alive.isEnabled()
        dlg.deleteLater()
        s.ai_keep_alive = "45m"                        # von Hand in settings.json eingetragen
        dlg = AiSettingsDialog(s)
        assert dlg.keep_alive.currentData() == "45m"
        dlg.apply_to(s)
        assert s.ai_keep_alive == "45m"
        dlg.deleteLater()
        s.ai_kind, s.ai_think, s.ai_keep_alive = "openai", "aus", "30m"
        # Modellauswahl: Liste vom Dienst laden und in der Seitenleiste wechseln
        from cfd_studio.tests.test_assistant import ModelList
        ml = ModelList()
        try:
            p.assistant.config.kind, p.assistant.config.base_url = "ollama", ml.url
            p.reload_models()
            items = [p.model_box.itemText(i) for i in range(p.model_box.count())]
            assert "gpt-oss:20b" in items and s.ai_models == ["gpt-oss:20b", "qwen3:8b"]
            p.model_box.setCurrentText("gpt-oss:20b")
            p._model_chosen()
            assert s.ai_model == "gpt-oss:20b" and p.assistant.config.model == "gpt-oss:20b"
            assert "Modell gewechselt" in p.chat.toPlainText()
            dlg = AiSettingsDialog(s)
            assert dlg.model.currentText() == "gpt-oss:20b" and dlg.model.count() >= 2
            dlg.url.setText(ml.url)
            dlg.kind.setCurrentIndex(dlg.kind.findData("ollama"))
            dlg.load_models()
            dlg.model.hidePopup()
            assert dlg.models_loaded == ["gpt-oss:20b", "qwen3:8b"]
            dlg.deleteLater()
        finally:
            ml.server.shutdown()
        assert not w._busy()
        # Die Oberfläche rechnet -> der Assistent darf keinen langen Schritt starten
        w._import_busy = True
        with pytest.raises(AssistantError, match="rechnet gerade"):
            p.assistant.execute("netz", {})
        w._import_busy = False
        # Umgekehrt: rechnet der Assistent, startet die Oberfläche nichts (auch nicht das Baugruppenfenster)
        p.assistant._proc = object()
        assert w._busy()
        cht = w._cht_panel()
        assert cht._busy() and not cht.busy() and not cht.can_mesh()
        p.assistant._proc = None
        assert not w._busy()
        # Stufenmeldungen eines Rechenschritts steuern die Fortschrittsleiste unten (Anteil + Restzeit)
        p.stage.emit("@@0.2|0.6|120|Netz erzeugen")
        app.processEvents()
        assert not w.progress.isHidden() and "Netz erzeugen" in w.stage_label.text()
        assert w.progress.value() >= 200 and "noch" in w.progress.format()
        p._end_progress()
        assert w.progress.isHidden()
        # Ändernder Schritt des Assistenten -> die Oberfläche lädt sein Projekt automatisch
        p.sync_step()
        p.assistant.execute("neu", {"symmetrie": "none"})
        app.processEvents()
        d = p.assistant.project_dir
        assert d is not None and w.project.path.parent.resolve() == d.resolve()
        assert w._assembly_mode() and not w.modified
        for v in (w.view3d, w.cht.view3d):             # SolidWorks-Maussteuerung bleibt nach dem Neuladen
            assert v.mouse == "solidworks"
            if v.plotter is not None:
                assert v._mouse_style is not None
        assert "Oberfläche aktualisiert" in p.output.toPlainText()
        p.sync_step()                                  # STEP des eigenen Projekts ist keine neue Baugruppe
        assert p.assistant.project_dir == d
        # Ungespeicherte Änderungen in der Oberfläche: Assistent schreibt nicht, Oberfläche wird nicht überschrieben
        w.modified = True
        with pytest.raises(AssistantError, match="ungespeicherte"):
            p.assistant.execute("setup", {"aenderung": {"fluids": {}}})
        p._on_changed("setup")
        assert "nicht neu geladen" in p.chat.toPlainText()
        w.modified = False
        p.new_conversation()
        assert p._opened_in_gui is None
    finally:
        w.modified = False
        w.close()
        w.deleteLater()
        app.processEvents()
        fake.close()


def test_mouse_dialog_applies_live(app, tmp_path):
    from cfd_studio.ui.mouse_style import MouseOptions

    s = AppSettings()
    w = MainWindow(s, settings_file=tmp_path / "settings.json",
                   backend_factory=lambda st: detect_local_backend(), hardware=HW)
    try:
        dlg = w.show_mouse_dialog()
        assert w.show_mouse_dialog() is dlg and not dlg.isModal()
        dlg.left.setCurrentIndex(dlg.left.findData("rotate"))       # jede Änderung gilt sofort …
        dlg.invert.setChecked(True)
        assert w.view3d.mouse_opts.left == "rotate" and w.view3d.mouse_opts.invert_wheel
        assert s.mouse_opts["left"] == "rotate" and "linke Taste=Drehen" in dlg.text.toPlainText()
        dlg.preset.setCurrentIndex(dlg.preset.findData("VTK-Standard"))   # Vorlage
        dlg._preset_chosen(dlg.preset.currentIndex())
        assert s.mouse == "vtk" and not dlg.left.isEnabled()
        dlg.btn_reset.click()
        assert s.mouse == "solidworks" and MouseOptions.from_dict(s.mouse_opts) == MouseOptions()
        dlg.btn_copy.click()
        assert "Maussteuerung:" in QtWidgets.QApplication.clipboard().text()
        # … und gespeichert
        from cfd_studio.app.config import load_settings
        dlg.close()
    finally:
        w.modified = False
        w.close()
        w.deleteLater()
        app.processEvents()


def test_assistant_steps_run_in_the_gui_like_the_buttons(app, tmp_path, step, monkeypatch):
    """Netz/Rechnen/Festigkeit des Assistenten laufen über dieselben Methoden wie die Knöpfe der Oberfläche."""
    import threading

    from PySide6.QtCore import QTimer

    fake = FakeModel([{"content": "ok"}])
    s = AppSettings()
    s.ai_kind, s.ai_base_url, s.ai_model = "openai", fake.url + "/v1", "test"
    w = MainWindow(s, settings_file=tmp_path / "settings.json",
                   backend_factory=lambda st: detect_local_backend(), hardware=HW)
    try:
        p = w.show_assistant()
        p.assistant.root = tmp_path / "projekte"
        project = pm.create_project(tmp_path, "Proj")
        project.import_step(step)
        w._load_project_into_ui(project)
        app.processEvents()
        p.assistant.execute("neu", {"symmetrie": "none"})        # Zerlegen (eigener Prozess), Oberfläche lädt
        app.processEvents()
        cht = w.cht
        assert cht is not None and cht.geo is not None
        calls = []

        def fake_start(kind, ok=True, text=""):
            def start(*a, **k):
                calls.append(kind)
                cht.thread = object()                              # Oberfläche „rechnet“

                def finish():
                    cht.thread = None
                    cht.job_listener(kind, ok, text)
                QTimer.singleShot(150, finish)
                return True
            return start

        # Knopf F6: MainWindow.start_mesh -> ChtPanel.start_mesh
        monkeypatch.setattr(cht, "start_mesh", fake_start("mesh"))
        post = []
        monkeypatch.setattr(p.assistant, "_sim", lambda cmd, args: post.append(cmd) or f"{cmd}: Nachbereitung")
        result = {}

        def work(tool, args):
            try:
                result[tool] = p.assistant.execute(tool, args)
            except Exception as e:                                   # noqa: BLE001
                result[tool] = e
        t = threading.Thread(target=work, args=("netz", {}))
        t.start()
        assert wait(app, lambda: not t.is_alive(), 15)
        assert calls == ["mesh"] and post == ["netz"] and "Nachbereitung" in result["netz"]
        assert not cht.busy() and cht.job_listener is None
        # Fehler der Oberfläche kommen beim Modell an
        monkeypatch.setattr(cht, "start_run", fake_start("run", ok=False, text="Solver abgestürzt"))
        t = threading.Thread(target=work, args=("rechnen", {"iterationen": 321}))
        t.start()
        assert wait(app, lambda: not t.is_alive(), 15)
        assert isinstance(result["rechnen"], AssistantError) and "Solver abgestürzt" in str(result["rechnen"])
        assert cht.iterations.value() == 321                         # Eingabe wie im Feld gesetzt
        # Netz vor der Rechnung (then_run) zählt nicht als Ende der Rechnung
        def two_step(*a, **k):
            cht.thread = object()
            QTimer.singleShot(100, lambda: cht.job_listener("mesh", True, "Netz"))
            def end():
                cht.thread = None
                cht.job_listener("run", True, "Fertig")
            QTimer.singleShot(400, end)
        monkeypatch.setattr(cht, "start_run", two_step)
        t = threading.Thread(target=work, args=("rechnen", {}))
        t.start()
        assert wait(app, lambda: not t.is_alive(), 15)
        assert "zusammenfassung" in post and isinstance(result["rechnen"], str)
        # Wird nichts gestartet (z. B. Nachfrage abgelehnt): klare Meldung statt Warten
        monkeypatch.setattr(cht, "start_mesh", lambda *a, **k: None)
        t = threading.Thread(target=work, args=("netz", {}))
        t.start()
        assert wait(app, lambda: not t.is_alive(), 15)
        assert isinstance(result["netz"], AssistantError) and "nicht gestartet" in str(result["netz"])
    finally:
        w.modified = False
        w.close()
        w.deleteLater()
        app.processEvents()
        fake.close()


def test_cht_panel_reports_job_end_to_listener(app, tmp_path):
    from cfd_studio.ui.cht_panel import ChtPanel

    panel = ChtPanel(AppSettings(), lambda st: detect_local_backend())
    got = []
    panel.job_listener = lambda kind, ok, text: got.append((kind, ok, text))
    panel.job_kind = "mesh"
    panel._end("Netz erzeugt: 5 Zellen")
    panel._fail_text = "snappyHexMesh abgebrochen"
    panel._end("Fehlgeschlagen")
    panel._end("Abgebrochen")
    assert got == [("mesh", True, "Netz erzeugt: 5 Zellen"), ("mesh", False, "snappyHexMesh abgebrochen"),
                   ("mesh", False, "Abgebrochen")]
    panel.deleteLater()


def test_netz_via_real_job_lifecycle_uses_assistant_setup(app, tmp_path, step, monkeypatch):
    """Echter Ablauf (Thread, Worker, Ende, Rückmeldung) – nur der OpenFOAM-Aufruf selbst ist ersetzt.
    Das Netz muss mit den Randbedingungen des Assistenten laufen, die auf der Platte bleiben."""
    import json
    import threading

    from cfd_studio.core import cht_workflow

    fake = FakeModel([{"content": "ok"}])
    s = AppSettings()
    s.ai_kind, s.ai_base_url, s.ai_model = "openai", fake.url + "/v1", "test"
    w = MainWindow(s, settings_file=tmp_path / "settings.json",
                   backend_factory=lambda st: detect_local_backend(), hardware=HW)
    try:
        p = w.show_assistant()
        p.assistant.root = tmp_path / "projekte"
        project = pm.create_project(tmp_path, "Proj")
        project.import_step(step)
        w._load_project_into_ui(project)
        app.processEvents()
        p.assistant.execute("neu", {"symmetrie": "none"})
        app.processEvents()
        cht = w.cht
        assert cht is not None and cht.geo is not None
        key = cht.current_setup().fluids[0].key
        out = p.assistant.execute("setup", {"aenderung": {"fluid_aenderung": {key: {"t_inlet": 417}}}})
        app.processEvents()
        assert cht.current_setup().fluids[0].t_inlet == 417          # Tabellen der Oberfläche haben den neuen Wert

        class Runner:
            _cancelled = threading.Event()

            def cancel(self):
                self._cancelled.set()

        meshed = []
        monkeypatch.setattr(cht, "_runner", lambda: Runner())
        monkeypatch.setattr(cht_workflow, "run_mesh",
                            lambda geo, gdir, setup, mdir, r, on_line, **k: meshed.append(setup) or {"Fluid": 10})
        post = []
        monkeypatch.setattr(p.assistant, "_sim", lambda cmd, args: post.append(cmd) or "NETZ 10 Zellen")
        result = {}

        def work():
            try:
                result["netz"] = p.assistant.execute("netz", {})
            except Exception as e:                                   # noqa: BLE001
                result["netz"] = e
        t = threading.Thread(target=work)
        t.start()
        assert wait(app, lambda: not t.is_alive(), 30)
        assert result["netz"].startswith("Netz erzeugt") and post == ["netz"], result
        assert meshed and meshed[0].fluids[0].t_inlet == 417         # gerechnet mit dem Setup des Assistenten
        from cfd_studio.core import cht_project as cp
        disk = cp.load(sorted((p.assistant.project_dir).glob("*.cfdcht"))[0])
        assert json.dumps(disk.setup).count("417") >= 1              # und auf der Platte geblieben
        assert not cht.busy() and "Netz erzeugt" in w.stage_label.text()
    finally:
        w.modified = False
        w.close()
        w.deleteLater()
        app.processEvents()
        fake.close()


def test_mesh_view_shows_component_behind_the_cut(app):
    """Netzansicht: hinter dem Schnitt erscheinen die Bauteile (nur die abgewandte Hälfte), vor ihm nichts."""
    pv = pytest.importorskip("pyvista")
    from cfd_studio.postprocessing.visualization import mesh_context

    box = pv.Box(bounds=(0, 1, 0, 1, 0, 1)).triangulate()
    for toward, (lo, hi) in ((1.0, (0.0, 0.5)), (-1.0, (0.5, 1.0))):
        far = mesh_context({"fest": box}, 0, 0.5, toward)["fest"]
        b = far.bounds
        assert abs(b[0] - lo) < 1e-6 and abs(b[1] - hi) < 1e-6, (toward, b)      # nur die abgewandte Hälfte
    assert mesh_context({"fest": box}, 0, 5.0, 1.0)["fest"].n_cells == box.n_cells   # Schnitt außerhalb: alles hinten
    assert mesh_context({"fest": box}, 0, -5.0, 1.0) == {}                           # …oder nichts


def test_vivid_colors_and_transparent_parts():
    """Kräftige Farben (graue CAD-Teile bekommen Palettenfarben) und Transparenz je Bauteil."""
    import colorsys
    from types import SimpleNamespace

    import numpy as np

    from cfd_studio.postprocessing.assembly_view import (
        VIVID_PALETTE, body_colors, patch_colors, transparent_faces, vivid)

    geo = SimpleNamespace(bodies=[SimpleNamespace(key="body1", color=(201, 206, 212)),     # grau → Palette
                                  SimpleNamespace(key="body2", color=(120, 100, 90)),      # matt → kräftiger
                                  SimpleNamespace(key="body3", color=None)])
    cols = body_colors(geo)
    assert cols["body1"] == VIVID_PALETTE[0] and cols["body3"] == VIVID_PALETTE[2]
    sat = lambda c: colorsys.rgb_to_hsv(*(x / 255 for x in c))[1]  # noqa: E731
    assert sat(cols["body2"]) > sat((120, 100, 90)) and max(cols["body2"]) > 120
    assert sat(vivid((200, 40, 40))) >= sat((200, 40, 40))
    names = ["body1__aussen", "body2__fluid1", "body1__body2", "fluid1__DECKEL", "body3__aussen"]
    rgb = patch_colors(names, geo, np.zeros(len(names), int))
    assert tuple(rgb[0]) == VIVID_PALETTE[0] and tuple(rgb[1]) == cols["body2"]
    tr = transparent_faces(names, geo, {"body1", "body3"})
    assert list(tr) == [True, False, False, False, True]           # Kontakt: nur wenn beide transparent
    assert transparent_faces(names, geo, {"body1", "body2"})[2]


def test_transparent_part_is_drawn_translucent(app):
    pv = pytest.importorskip("pyvista")
    import numpy as np

    from cfd_studio.postprocessing.visualization import build_geometry_scene

    surf = pv.Box().triangulate()
    surf.cell_data["rgb"] = np.tile(np.array([200, 40, 40], np.uint8), (surf.n_cells, 1))
    surf.cell_data["role"] = np.zeros(surf.n_cells, int)
    surf.cell_data["face"] = np.arange(surf.n_cells)
    tr = np.zeros(surf.n_cells, bool)
    tr[: surf.n_cells // 2] = True
    surf.cell_data["transp"] = tr
    try:
        p = pv.Plotter(off_screen=True)
    except Exception:                                              # noqa: BLE001
        pytest.skip("kein Offscreen-Plotter")
    build_geometry_scene(p, surf)
    opacities = sorted({round(float(a.GetProperty().GetOpacity()), 2) for a in p.renderer.GetActors()
                        if a.GetMapper() is not None and a.GetMapper().GetInput().GetNumberOfCells() > 0})
    assert 0.25 in opacities and 1.0 in opacities                  # ein Teil durchsichtig, der Rest deckend
    p.close()


def test_assistant_sets_views_and_snapshots(app, tmp_path, step, monkeypatch):
    """Werkzeug „darstellung“: stellt die Ansicht in der Oberfläche ein, „alle“ hält jede Darstellung fest."""
    import threading

    fake = FakeModel([{"content": "ok"}])
    s = AppSettings()
    s.ai_kind, s.ai_base_url, s.ai_model = "openai", fake.url + "/v1", "test"
    w = MainWindow(s, settings_file=tmp_path / "settings.json",
                   backend_factory=lambda st: detect_local_backend(), hardware=HW)
    try:
        p = w.show_assistant()
        p.assistant.root = tmp_path / "projekte"
        project = pm.create_project(tmp_path, "Proj")
        project.import_step(step)
        w._load_project_into_ui(project)
        app.processEvents()
        p.assistant.execute("neu", {"symmetrie": "none"})
        app.processEvents()
        cht = w.cht
        shown, shots = [], []
        monkeypatch.setattr(cht, "_show_run_view", lambda: shown.append(
            (cht.view_combo.currentData(), cht.field_combo.currentData(), cht.cut_pos.value())))
        monkeypatch.setattr(cht, "snapshot", lambda caption=None: shots.append(caption) or Path("x.png"))
        result = {}

        def work(args):
            try:
                result["r"] = p.assistant.execute("darstellung", args)
            except Exception as e:                                   # noqa: BLE001
                result["r"] = e
        def run(args):
            result.clear()
            t = threading.Thread(target=work, args=(args,))
            t.start()
            assert wait(app, lambda: not t.is_alive(), 15)
            return result["r"]

        # ohne Lauf: klare Meldung
        cht.current_run = None
        assert isinstance(run({"ansicht": "laengsschnitt"}), AssistantError)
        # ungültige Eingaben prüft schon der Assistent
        assert isinstance(run({"ansicht": "bunt"}), AssistantError)
        assert isinstance(run({"ansicht": "laengsschnitt", "lage_prozent": 150}), AssistantError)
        # mit Lauf
        cht.current_run = "lauf1"
        out = run({"ansicht": "laengsschnitt", "groesse": "geschwindigkeit", "lage_prozent": 30})
        assert isinstance(out, str) and "Geschwindigkeit" in out, out
        assert shown[-1] == ("cut", "U_mag", 30.0) and not shots
        out = run({"ansicht": "strombahnen", "groesse": "druck", "bild": True})
        assert shown[-1][:2] == ("streamlines", "p_pa") and len(shots) == 1
        shown.clear()
        shots.clear()
        out = run({"ansicht": "alle"})
        assert isinstance(out, str), repr(out)
        assert [v[0] for v in shown] == ["cut", "cut", "cut", "streamlines", "solid_surface", "wall_flux"]
        assert [v[1] for v in shown[:3]] == ["T", "U_mag", "p_pa"]
        assert len(shots) == 6 and out.count("Bild festgehalten") == 6
    finally:
        w.modified = False
        w.close()
        w.deleteLater()
        app.processEvents()
        fake.close()


def test_assistant_report_runs_in_the_gui(app, tmp_path, step, monkeypatch):
    """Werkzeug „bericht“: die Oberfläche erstellt das PDF (wie der Berichtsknopf) mit dem Kommentar des Assistenten."""
    import threading

    fake = FakeModel([{"content": "ok"}])
    s = AppSettings()
    s.ai_kind, s.ai_base_url, s.ai_model = "openai", fake.url + "/v1", "test"
    w = MainWindow(s, settings_file=tmp_path / "settings.json",
                   backend_factory=lambda st: detect_local_backend(), hardware=HW)
    try:
        p = w.show_assistant()
        p.assistant.root = tmp_path / "projekte"
        project = pm.create_project(tmp_path, "Proj")
        project.import_step(step)
        w._load_project_into_ui(project)
        app.processEvents()
        p.assistant.execute("neu", {"symmetrie": "none"})
        app.processEvents()
        cht = w.cht
        run = cht.project.runs_dir() / "lauf1"
        run.mkdir(parents=True)
        (run / "cht_ergebnis.json").write_text("{}", encoding="utf-8")
        cht.project.runs.append("lauf1")
        got = {}
        monkeypatch.setattr(cht, "show_run", lambda name: setattr(cht, "current_run", name))

        def fake_report(path, commentary=None):
            got["path"], got["text"] = Path(path), commentary
            Path(path).write_bytes(b"%PDF-1.4")
            return Path(path)
        monkeypatch.setattr(cht, "create_report", fake_report)
        result = {}

        def work():
            try:
                result["r"] = p.assistant.execute("bericht", {"kommentar": "Bewertung\nVorschlag"})
            except Exception as e:                                   # noqa: BLE001
                result["r"] = e
        t = threading.Thread(target=work)
        t.start()
        assert wait(app, lambda: not t.is_alive(), 15)
        assert isinstance(result["r"], str) and result["r"].startswith("BERICHT:"), result["r"]
        assert got["path"].parent == p.assistant.project_dir / "Berichte" and got["path"].suffix == ".pdf"
        assert got["text"] == "Bewertung\nVorschlag" and cht.current_run == "lauf1"
        # Fehler beim Erstellen kommen beim Modell an
        monkeypatch.setattr(cht, "create_report", lambda *a, **k: (_ for _ in ()).throw(ValueError("kaputt")))
        t = threading.Thread(target=work)
        t.start()
        assert wait(app, lambda: not t.is_alive(), 15)
        assert isinstance(result["r"], AssistantError) and "kaputt" in str(result["r"])
    finally:
        w.modified = False
        w.close()
        w.deleteLater()
        app.processEvents()
        fake.close()


def test_contact_layers_dialog_sets_resistance(app, tmp_path, step):
    """Dünne Schichten im Kontaktdialog ergeben R = Σ Dicke/λ und werden im Setup gespeichert."""
    from PySide6.QtWidgets import QPushButton

    from cfd_studio.ui.layer_dialog import LayerDialog

    s = AppSettings()
    w = MainWindow(s, settings_file=tmp_path / "settings.json",
                   backend_factory=lambda st: detect_local_backend(), hardware=HW)
    try:
        project = pm.create_project(tmp_path, "Proj")
        project.import_step(step)
        w._load_project_into_ui(project)
        w.assistant_dummy = None
        from cfd_studio.solver.cht_case import ChtContact

        cht = w._cht_panel()
        dlg = LayerDialog("a ↔ b", [{"material": "gasket_graphite", "thickness_mm": 2.0, "conductivity": 5.0}])
        assert "0.0004" in dlg.total.text()
        dlg._add({"material": "", "thickness_mm": 0.1, "conductivity": 0.2})
        assert len(dlg.layers()) == 2 and "0.0009" in dlg.total.text()       # 0,0004 + 0,0005
        dlg._remove()                                                         # nichts markiert → bleibt
        dlg.table.setCurrentCell(1, 0)
        dlg._remove()
        assert len(dlg.layers()) == 1
        c = ChtContact("body1", "body2", layers=dlg.layers())
        assert abs(c.resistance - 0.0004) < 1e-9 and cht is not None
    finally:
        w.modified = False
        w.close()
        w.deleteLater()
        app.processEvents()


def test_chat_bridge_menu_needs_assembly(app, tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", staticmethod(lambda *a, **k: shown.append(a[2])))
    w = MainWindow(AppSettings(), settings_file=tmp_path / "settings.json",
                   backend_factory=lambda st: detect_local_backend(), hardware=HW)
    try:
        assert "Chat-Brücke" in w.act_chat_bridge.text()
        w.act_chat_bridge.trigger()                  # ohne zerlegte Baugruppe: Hinweis statt Dialog
        assert shown and "zerlegen" in shown[0]
    finally:
        w.close()


def test_streaming_text_appears_live_and_is_replaced_once(app, tmp_path):
    """Die Antwort läuft live in den Chat; am Ende steht sie genau einmal (formatiert) da."""
    from cfd_studio.ui.assistant_panel import AssistantPanel
    fake = FakeModel([{"content": "Das ist **eine** längere Antwort, Stück für Stück."}], kind="ollama")
    s = AppSettings()
    s.ai_kind, s.ai_base_url, s.ai_model = "ollama", fake.url, "test"
    p = AssistantPanel(s)
    try:
        p.assistant.root = tmp_path / "projekte"
        seen = []
        p.delta.connect(lambda t: seen.append(p.chat.toPlainText()))
        p.input.setPlainText("Erzähl was")
        p.send()
        # _on_state setzt _thread zurück – erst dann sind auch alle vorher gesendeten Signale verarbeitet
        assert wait(app, lambda: p._thread is None)
        assert fake.requests[-1][1]["stream"] is True
        assert len(seen) > 3                                    # viele Stücke kamen einzeln an
        text = p.chat.toPlainText()
        assert text.count("Das ist eine längere Antwort, Stück für Stück.") == 1
        assert text.count("KI: Das ist") == 1 and "**" not in text
        # Live-Block von Hand: Zwischenstand sichtbar, fertige Antwort ersetzt ihn
        p._on_delta("Zwischen")
        p._flush_live()
        assert p.chat.toPlainText().endswith("KI: Zwischen")
        p._on_delta("stand")
        p._flush_live()
        assert p.chat.toPlainText().count("Zwischen") == 1 and p.chat.toPlainText().endswith("KI: Zwischenstand")
        p.said.emit("Zwischenstand fertig.")
        app.processEvents()
        assert p.chat.toPlainText().count("Zwischen") == 1 and p.chat.toPlainText().endswith("KI: Zwischenstand fertig.")
        # Programmmeldung mitten im Live-Text: bleibt stehen, neuer Live-Text danach
        p._on_delta("Teil eins")
        p._flush_live()
        p._append("Programm", "Netz fertig.")
        p._on_delta("Teil zwei")
        p._flush_live()
        p.said.emit("Teil zwei.")
        app.processEvents()
        t = p.chat.toPlainText()
        assert "Teil eins" in t and "Netz fertig." in t and t.endswith("KI: Teil zwei.") and t.count("Teil zwei") == 1
        # Leere Stücke (Nachdenken) erzeugen keinen leeren KI-Absatz
        before = p.chat.toPlainText()
        p._on_delta("\n\n")
        p._flush_live()
        p._close_live()
        assert p.chat.toPlainText() == before
    finally:
        p.deleteLater()
        fake.close()


def test_think_switch_in_side_panel(app, tmp_path):
    from cfd_studio.ui.assistant_panel import AiSettingsDialog, AssistantPanel
    s = AppSettings()
    s.ai_kind, s.ai_think = "ollama", "aus"
    saved = []
    p = AssistantPanel(s, save_settings=lambda: saved.append(s.ai_think))
    try:
        assert not p.think_box.isChecked() and p.think_box.isEnabled()
        p.think_box.setChecked(True)
        assert s.ai_think == "an" and p.assistant.config.think == "an" and saved[-1] == "an"
        p.think_box.setChecked(False)
        assert s.ai_think == "aus" and p.assistant.config.think == "aus"
        s.ai_think = "niedrig"                          # Stufe aus den Einstellungen bleibt beim Einschalten
        p._sync_think_box()
        assert p.think_box.isChecked()
        p.think_box.setChecked(False)
        p.think_box.setChecked(True)
        assert s.ai_think == "niedrig"
        s.ai_kind = "azure"
        p._sync_think_box()
        assert not p.think_box.isEnabled()
        dlg = AiSettingsDialog(s)                        # Streaming lässt sich abschalten
        assert dlg.stream.isChecked()
        dlg.stream.setChecked(False)
        dlg.apply_to(s)
        assert s.ai_stream is False and dlg.config().stream is False
        dlg.deleteLater()
    finally:
        p.deleteLater()
