"""Startdialog wie „Run“ in SolidWorks Flow: Auswahl, Sperren, Übergabe an die Startfunktionen."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CFDSTUDIO_3D"] = "static"

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("gmsh")

from cfd_studio.tests.test_command_manager import assembly  # noqa: E402, F401
from cfd_studio.tests.test_property_manager import app, window  # noqa: E402, F401
from cfd_studio.ui.run_dialog import RunDialog, RunOptions, RunState  # noqa: E402


@pytest.fixture
def dialog(app):  # noqa: F811
    made = []

    def make(last=None, **state):
        made.append(RunDialog(RunState(**state), last))
        return made[-1]

    yield make
    for d in made:
        d.deleteLater()


def test_missing_mesh_is_forced(dialog):
    d = dialog(mesh_ok=False, cells=1_200_000)
    assert d.mesh.isChecked() and not d.mesh.isEnabled() and "1.200.000" in d.mesh_note.text()
    o = d.options()
    assert o.mesh and o.solve and o.resume is None and o.map_previous is None


def test_current_mesh_is_kept_unless_asked(dialog):
    d = dialog(mesh_ok=True, cells=900)
    assert not d.mesh.isChecked() and d.mesh.isEnabled() and not d.options().mesh
    d.mesh.setChecked(True)
    assert d.options().mesh
    d.mesh.setChecked(False)
    d.solve.setChecked(False)
    assert not d.start_button.isEnabled()                 # nichts gewählt


def test_missing_conditions_allow_meshing_only(dialog):
    d = dialog(problems=["Abgas: Einlass fehlt"])
    assert not d.solve.isEnabled() and not d.problems.isHidden() and "Abgas: Einlass fehlt" in d.problems.text()
    o = d.options()
    assert o.mesh and not o.solve and d.start_button.isEnabled()


def test_start_values_need_an_earlier_run(dialog):
    d = dialog(mesh_ok=True, map_previous=True, has_runs=False)
    assert not d.map_previous.isEnabled() and d.options().map_previous        # Einstellung bleibt erhalten
    assert dialog(mesh_ok=True, map_previous=True).map_previous.isEnabled()


def test_continue_uses_the_existing_mesh(dialog):
    d = dialog(mesh_ok=True, runs=[("Lauf_002", "Lauf_002 (CFD Studio)"), ("Lauf_001", "Lauf_001")], map_previous=True)
    d.mesh.setChecked(True)
    d.resume.setChecked(True)
    d.extra.setValue(500)
    o = d.options()
    assert (o.resume, o.extra_iterations, o.mesh) == ("Lauf_002", 500, False)
    assert not d.map_previous.isEnabled() and not d.mesh.isEnabled()
    d.new.setChecked(True)
    assert d.mesh.isEnabled() and d.options().resume is None


def test_continue_openfoam_run_without_current_mesh(dialog):
    """Ein OpenFOAM-Lauf hat sein Netz im eigenen Ordner und rechnet auch nach geänderten Einstellungen weiter."""
    d = dialog(mesh_ok=False, runs=[("Lauf_001", "Lauf_001")])
    d.resume.setChecked(True)
    assert not d.options().mesh and d.options().resume == "Lauf_001" and d.start_button.isEnabled()


def test_continue_says_why_not(dialog):
    d = dialog(mesh_ok=True, resume_hint="Hier startet jede Rechnung neu.")
    assert not d.resume.isEnabled() and d.resume_note.text() == "Hier startet jede Rechnung neu."


def test_memory_warning_and_cores(dialog):
    d = dialog(mesh_ok=True, cells=20_000_000, cores=4, max_cores=8, memory_gb=16)
    assert "knapp" in d.memory.text() and d.cores.maximum() == 8 and d.options().cores == 4
    d = dialog(mesh_ok=True, cells=100_000, cores=4, max_cores=8, memory_gb=16)
    assert "knapp" not in d.memory.text() and "16 GB vorhanden" in d.memory.text()


def test_after_run_remembers_and_report_needs_results(dialog):
    d = dialog(RunOptions(load_results=False, close_monitor=True), mesh_ok=True)
    assert not d.load.isChecked() and d.close_monitor.isChecked()
    d.report.setChecked(True)
    assert d.load.isChecked() and not d.load.isEnabled()
    assert d.options().after() == {"load": True, "close_monitor": True, "report": True}


def test_looks_like_flow(dialog):
    """Fenster „Ausführen“ wie in SolidWorks Flow: Gruppen, Beschriftungen und Knöpfe."""
    d = dialog(mesh_ok=True, cells=900, cores=4, max_cores=8, map_previous=True)
    assert d.windowTitle() == "Ausführen"
    assert [b.title() for b in d.findChildren(QtWidgets.QGroupBox)] == [
        "Start", "Kern-Auslastung", "Ergebnisverarbeitung nach Abschluss der Berechnung"]
    assert (d.mesh.text(), d.solve.text(), d.new.text(), d.resume.text()) == (
        "Vernetzung", "Berechnung", "Neue Berechnung", "Berechnung fortsetzen")
    assert d.map_previous.text() == "Vorherige Ergebnisse heranziehen" and d.load.text() == "Ergebnisse laden"
    assert [b.text() for b in d.findChildren(QtWidgets.QPushButton)] == ["Ausführen", "Schließen", "Hilfe"]
    labels = [w.text() for w in d.findChildren(QtWidgets.QLabel)]
    assert "Ausführen auf:" in labels and "Verwende:" in labels and "Kern(e) von 8" in labels


def test_resuming_an_openfoam_run_keeps_its_process_count(dialog):
    """Ein zerlegter OpenFOAM-Lauf rechnet mit seiner Prozesszahl weiter: das Feld darf dann nichts versprechen."""
    d = dialog(mesh_ok=True, cores=4, max_cores=8, runs=[("Lauf_002", "Lauf_002 (OpenFOAM)"), ("Lauf_001", "Lauf_001")],
               run_cores={"Lauf_002": 6})
    assert d.cores.isEnabled()
    d.resume.setChecked(True)
    assert not d.cores.isEnabled() and "6" in d.cores_note.text() and not d.cores_note.isHidden()
    d.run.setCurrentIndex(1)                                  # Lauf des CFD-Studio-Lösers: Kerne wirken
    assert d.cores.isEnabled() and d.cores_note.isHidden()
    d.run.setCurrentIndex(0)
    d.new.setChecked(True)
    assert d.cores.isEnabled() and d.cores_note.isHidden() and d.options().cores == 4


def test_profile_names_the_number_of_processes(dialog):
    d = dialog(mesh_ok=True, cells=2_000_000, profiles=[("a", "Leise"), ("b", "Voll")], profile="a",
               profile_cores={"a": 2, "b": 8})
    assert d.cores is None and d.cores_note.text() == "ergibt 2 Kern(e)" and not d.cores_note.isHidden()
    d.profile.setCurrentIndex(1)
    assert d.cores_note.text() == "ergibt 8 Kern(e)" and d.options().profile == "b"


# ------------------------------------------------------------------------------------ Baugruppe
class Started:
    """Ersetzt den Start im Hintergrund: merkt sich den Auftrag und meldet auf Wunsch das Ende."""

    def __init__(self, monkeypatch, panel):
        self.calls = []
        for name in ("start_mesh", "start_run", "continue_run"):
            monkeypatch.setattr(panel, name, self.record(panel, name))

    def record(self, panel, name):
        def start(*args, **kw):
            self.calls.append((name, kw))
            panel.thread = object()

        return start


@pytest.fixture
def started(assembly, monkeypatch):  # noqa: F811
    s = Started(monkeypatch, assembly.cht)
    yield s
    assembly.cht.thread = None


def test_assembly_state_lists_problems(assembly):  # noqa: F811
    state = assembly.cht.run_state(assembly.hardware())
    assert not state.mesh_ok and state.cores == assembly.cht.processes.value() and state.map_previous is not None
    assert state.memory_gb > 0 and state.runs == []


def test_assembly_run_passes_choices(assembly, started):  # noqa: F811
    p = assembly.cht
    assert assembly.open_run_dialog(RunOptions(mesh=True, cores=1, map_previous=False, close_monitor=True))
    assert started.calls == [("start_run", {"remesh": True})]
    assert p.processes.value() == 1 and not p.map_previous.isChecked()
    assert p._after_run == {"load": True, "close_monitor": True, "report": False}
    p.thread = None
    assembly.open_run_dialog(RunOptions(mesh=True, solve=False))
    assert started.calls[-1] == ("start_mesh", {}) and p._after_run is None
    p.thread = None
    assembly.open_run_dialog(RunOptions(resume="Lauf_001", extra_iterations=300))
    assert started.calls[-1] == ("continue_run", {"name": "Lauf_001", "extra": 300})


def test_blocked_start_leaves_nothing_behind(assembly, monkeypatch):  # noqa: F811
    p = assembly.cht
    monkeypatch.setattr(p, "start_run", lambda **kw: None)
    assert not assembly.open_run_dialog(RunOptions(report=True))
    assert p._after_run is None


def test_after_run_actions(assembly, monkeypatch, app):  # noqa: F811
    p = assembly.cht
    shown, reports = [], []
    monkeypatch.setattr(p, "show_run", shown.append)
    monkeypatch.setattr(assembly, "create_report", lambda path, open_after=True: reports.append((path, open_after)))
    p._run_name = "Lauf_001"
    p._after_run = RunOptions(load_results=False, close_monitor=True).after()
    assembly.monitor_dock.show()
    p._run_finished()
    app.processEvents()
    assert shown == [] and assembly.monitor_dock.isHidden() and p._after_run is None
    p._after_run = RunOptions(report=True).after()
    p._run_finished()
    app.processEvents()
    assert shown == ["Lauf_001"] and len(reports) == 1 and reports[0][1]          # Bericht wird gleich geöffnet
    assert reports[0][0].parent == assembly.project.directory / "Berichte" and "Lauf_001" in reports[0][0].name
    p._run_finished()                                        # ohne Startdialog: wie immer Ergebnis zeigen
    app.processEvents()
    assert shown == ["Lauf_001"] * 2 and len(reports) == 1


def test_cancel_drops_wishes(assembly):  # noqa: F811
    p = assembly.cht
    p._after_run = {"load": False}
    p._end("Abgebrochen")
    assert p._after_run is None


def test_command_opens_dialog(assembly, monkeypatch):  # noqa: F811
    from cfd_studio.ui import run_dialog

    seen = []

    def fake_exec(self):
        seen.append(self.state)
        return 0

    monkeypatch.setattr(run_dialog.RunDialog, "exec", fake_exec)
    assembly.act_run.trigger()
    assembly.cht.run_requested.emit()
    assert len(seen) == 2 and seen[0].cores is not None and assembly.cht.thread is None


# --------------------------------------------------------------------------------- Einzelfluid
def test_single_fluid_state_and_start(window, monkeypatch):  # noqa: F811
    state = window.run_state()
    assert state.profiles and state.map_previous is None and "neu" in state.resume_hint and state.cells
    assert set(state.profile_cores) == {k for k, _t in state.profiles} and min(state.profile_cores.values()) >= 1
    calls = []

    def start(**kw):
        calls.append(kw)
        window.thread = object()

    monkeypatch.setattr(window, "start_run", start)
    other = next(k for k, _t in state.profiles if k != state.profile)
    assert window.open_run_dialog(RunOptions(mesh=True, profile=other, report=True))
    window.thread = None
    assert calls == [{"remesh": True}] and window.solver_panel.selected_profile().value == other
    assert window._take_after_run() == {"load": True, "close_monitor": False, "report": True}
    assert window._take_after_run()["report"] is False


def test_report_keeps_older_file(window, monkeypatch):  # noqa: F811
    paths = []
    monkeypatch.setattr(window, "create_report", lambda path, open_after=True: paths.append(path))
    window._on_run_done("Lauf_001", {"report": True})
    paths[0].write_text("alt")
    window._on_run_done("Lauf_001", {"report": True})
    assert paths[1] != paths[0] and paths[0].read_text() == "alt"


def diverged_summary():
    fluid = {"kind": "gas", "status": "openfoam", "inlet_temperature": 300.0, "outlet_temperature": 258.0, "heat_flow": -865.0}
    return {"solver": "chtMultiRegionSimpleFoam", "diverged": "abgas: dp_total = 1.12e+07 Pa", "goals_stopped": True,
            "fluids": {"abgas": fluid}, "solids": {}, "interfaces": [], "goals": []}


def test_diverged_run_is_never_called_converged():
    from cfd_studio.postprocessing.cht_results import quality_checks

    checks = quality_checks(diverged_summary())
    assert ("Divergenz", "bad") in [c[:2] for c in checks]
    assert not any(c[0].startswith("Konvergenz") and c[1] == "ok" for c in checks)


def test_unusable_run_is_reported(assembly, monkeypatch, app):  # noqa: F811
    """„Monitor schließen“ darf eine divergierte Rechnung nicht verstecken."""
    p = assembly.cht
    monkeypatch.setattr(p, "show_run", lambda name: None)
    monkeypatch.setattr(p, "_run_data", lambda name: (diverged_summary(), {}))
    p._run_name = "Lauf_001"
    p._after_run = RunOptions(close_monitor=True).after()
    assembly.messages.clear()
    assembly.set_output_open(False)
    assembly.monitor_dock.show()
    p._run_finished()
    app.processEvents()
    texts = [assembly.messages.item(i).text() for i in range(assembly.messages.count())]
    assert len(texts) == 1 and texts[0].startswith("Lauf_001: Rechnung divergiert") and "nicht verwenden" in texts[0]
    assert "1 Fehler" in assembly.bottom_tabs.tabText(0) and not assembly.monitor_dock.isHidden()
    p._after_run = RunOptions(close_monitor=True).after()                    # derselbe Lauf noch einmal: nicht doppelt
    p._run_finished()
    app.processEvents()
    assert assembly.messages.count() == 1


def test_caption_names_a_diverged_run(assembly):  # noqa: F811
    assert assembly.cht.run_title("Lauf_001", diverged_summary()) == "Lauf_001 – divergiert, Werte nicht verwenden"
    assert assembly.cht.run_title("Lauf_001", {"diverged": None}) == "Lauf_001"


def test_problems_name_the_criterion(assembly, monkeypatch):  # noqa: F811
    s = diverged_summary() | {"balance_error": 0.09}
    monkeypatch.setattr(assembly.cht, "_run_data", lambda name: (s, {}))
    assert len(assembly.cht.run_problems("Lauf_001")) == 1                    # Divergenz, nicht auch ihre Folgen
    s["diverged"] = None
    assert [t.split(":")[0] for t in assembly.cht.run_problems("Lauf_001")] == ["Energiebilanz"]
    monkeypatch.setattr(assembly.cht, "_run_data", lambda name: None)
    assert assembly.cht.run_problems("Lauf_001") == []
