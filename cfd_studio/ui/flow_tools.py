"""Bedienung wie in SolidWorks Flow Simulation, Teil von ``ChtPanel``: Rechengebiet, Gleichungsziele, Startdialog."""

from __future__ import annotations

import copy

from PySide6.QtCore import QTimer

from cfd_studio.solver import equation_goals as eg
from cfd_studio.solver.cht_case import ChtSetup
from cfd_studio.ui.domain_page import DomainPage
from cfd_studio.ui.equation_page import EquationPage
from cfd_studio.ui.run_dialog import RunOptions, RunState

SOLVERS = {"openfoam": "OpenFOAM", "own": "CFD Studio"}


class FlowMixin:
    """Signale ``run_requested``, ``run_done`` und ``domain_box_changed`` stehen in ``ChtPanel`` (QObject)."""

    def _init_flow_tools(self) -> None:
        self.equations: list[eg.EquationGoal] = []
        self._after_run: dict | None = None        # Wünsche aus dem Startdialog für den laufenden Lauf

    # ------------------------------------------------------------- Rechengebiet
    def _build_domain_page(self) -> DomainPage:
        self.domain_page = DomainPage(self._hh("Berechnungsraum", "domain"))
        self.domain_page.box_toggled.connect(self.domain_box_changed)
        self.domain_page.symmetry_requested.connect(self.open_check)
        return self.domain_page

    def domain_bounds(self) -> tuple | None:
        """Hüllquader der Zerlegung, davor der des CAD-Modells (m)."""
        if self.project is None:
            return None
        if self.geo is not None:
            surf = self._assembly_surface()[0]
            if surf is not None:
                return tuple(float(x) for x in surf.bounds)
        if self.preview is not None and len(self.preview.triangles):
            p = self.preview.triangles.reshape(-1, 3)
            return tuple(float(x) for lo, hi in zip(p.min(axis=0), p.max(axis=0)) for x in (lo, hi))
        return None

    def update_domain(self) -> None:
        """Seite und Quader an Geometrie und Einstellung anpassen."""
        bounds, on = self.domain_bounds(), bool(getattr(self.settings, "domain_box", True))
        sym = self.geo.symmetry if self.geo is not None else ""
        self.domain_page.set_domain(bounds, on, "Halbmodell: gerechnet wird eine Hälfte, die Schnittfläche ist "
                                    "Symmetrieebene. Durchsätze gelten für das halbe Modell." if sym else
                                    "Ganzes Modell, keine Symmetrieebene.")
        self.view3d.set_domain_box(bounds if on else None)

    # ------------------------------------------------------- Ergebnisparameter
    def parameter_context(self):
        """Bereiche des gezeigten Laufs und Flächen der Baugruppe für Punkt-, Flächen-, Volumenparameter."""
        from cfd_studio.postprocessing.parameters import Context, Region, assembly_areas

        names = getattr(self, "_loaded_names", None)
        if not names or self.view3d.data is None or self.geo is None:
            return None
        surf, patches = self._assembly_surface()
        # Zuordnung Bauteil → Bereich aus dem Lauf: nach einem Werkstoffwechsel heißen die Bereiche heute anders
        saved = getattr(self, "_loaded_setup", None)
        setup = ChtSetup.from_dict(saved) if saved else self.current_setup()
        areas = assembly_areas(patches, self.geo, setup, names) if surf is not None else []
        return Context([Region(n, d) for n, d in zip(names, [self.view3d.data] + list(self.view3d.extra_data))],
                       areas, surf, factor=2.0 if self.geo.symmetry else 1.0)

    def _editor_context(self):
        """Wie :meth:`parameter_context`; zeigt die Grafik gerade eine Schnellansicht, wird der Lauf erst geladen."""
        if not getattr(self, "_loaded_names", None):
            self._show_user_features()
        return self.parameter_context()

    def parameter_rows(self) -> list[list[str]]:
        """Ergebnisparameter des angezeigten Laufs für den Bericht (lädt dafür alle Bereiche des Laufs)."""
        from cfd_studio.postprocessing.features import PARAMETER_KINDS
        from cfd_studio.postprocessing.parameters import report_rows

        if not any(f.kind in PARAMETER_KINDS for f in self.features()) or not self._show_user_features():
            return []
        return report_rows(self.features(), self.parameter_context())

    def take_point(self, point) -> bool:
        """Doppelklick im Ergebnis: Stelle oder Fläche für das offene Objekt."""
        return self.feature_open() and self.feature_editor.take_point(point)

    def feature_open(self) -> bool:
        """Ist die Eigenschaftenseite einer Darstellung oder eines Ergebnisparameters offen?"""
        return self.sidebar.is_open() and self.pages.currentIndex() == self.page_index["feature"]

    # ----------------------------------------------------------- Gleichungsziele
    def _build_equation_page(self) -> EquationPage:
        self.equation_page = EquationPage(self._hh("Gleichungsziel", "equation"))
        self.equation_page.changed.connect(self._equations_changed)
        self.equation_page.renamed.connect(self._equation_renamed)
        return self.equation_page

    def _available_goals(self, index: int) -> list:
        """Ziele für die Formel ``index``: alle Ziele und die Gleichungsziele davor, mit Wert aus dem gezeigten Lauf."""
        plain = [g for g in self._run_goals() if not g.get("equation")] if self.current_run else []
        values = {g["name"]: g for g in plain}
        out = [values.get(g.name, g.name) for g in self.goals]
        before = self.equations[:index]
        return out + (eg.results(before, plain) if plain else [e.name for e in before])

    def edit_equation(self, index: int) -> None:
        if 0 <= index < len(self.equations):
            self.equation_page.set_goal(self.equations[index], self._available_goals(index))

    def insert_equation(self) -> bool:
        """Gleichungsziel einfügen und gleich bearbeiten; ✗ nimmt es wieder heraus."""
        if self.geo is None or not self.goals:
            return False
        self.select_page("equation")
        undo = self._snapshot("equation")
        names = {e.name for e in self.equations} | {g.name for g in self.goals}
        n = 1
        while f"Gleichungsziel {n}" in names:
            n += 1
        self.equations.append(eg.EquationGoal(f"Gleichungsziel {n}", ""))
        self.edit_equation(len(self.equations) - 1)
        self._refresh_tree_keep()
        self.open_page(f"Gleichungsziel {n}", self._icon("equation"), undo)
        return True

    def _equations_changed(self) -> None:
        """Formel geändert: Baum und gezeigter Lauf rechnen sofort mit der neuen."""
        self._tree_timer.start()
        if self.current_run and self._live_goals is None:
            self.show_goals()

    def _equation_renamed(self, old: str, new: str) -> None:
        eg.rename(self.equations, old, new)
        self._equations_changed()

    def _equation_problem(self, index: int) -> str:
        known = [g.name for g in self.goals] + [e.name for e in self.equations[:index]]
        return eg.check(self.equations[index].expression, known)

    # -------------------------------------------------------------- Startdialog
    def run_state(self, hardware=None) -> RunState:
        """Was der Startdialog anbietet."""
        setup = self.current_setup()
        mesh_ok = (self.project.mesh_signature == self._mesh_signature(setup) and self.project.mesh_dir().exists())
        cells = self._mesh_info_cells() if mesh_ok else self.estimated_cells()
        openfoam = {n: (p, it) for n, p, it in self.resumable_openfoam_runs()}
        runs = []
        for name in reversed(self.project.runs_of()):
            if name in openfoam:
                runs.append((name, f"{name}, bis Iteration {openfoam[name][1]:g} (OpenFOAM)"))
            elif mesh_ok:
                data = self._run_data(name)
                if data is not None and not data[0].get("solver"):
                    runs.append((name, f"{name} (CFD Studio)"))
        solver = SOLVERS.get(setup.solver, setup.solver)
        return RunState(
            run_cores={n: p for n, (p, _it) in openfoam.items()},
            mesh_ok=mesh_ok, cells=sum(cells.values()) if isinstance(cells, dict) else cells,
            problems=self.boundary_problems(setup), runs=runs,
            resume_hint="" if mesh_ok or not self.project.runs_of() else
            "Das Netz passt nicht mehr zu den Einstellungen, deshalb lässt sich kein Lauf fortsetzen.",
            map_previous=self.map_previous.isChecked(), has_runs=bool(self.project.runs), cores=self.processes.value(),
            max_cores=self.processes.maximum(), computer=f"Dieser Computer, Löser {solver}",
            memory_gb=float(hardware.memory_total_gb) if hardware is not None else 0.0)

    def run_with(self, options: RunOptions) -> bool:
        """Mit den Angaben des Startdialogs vernetzen, rechnen oder fortsetzen."""
        if self.geo is None or self._busy():
            return False
        if options.cores:
            self.processes.setValue(options.cores)
        if options.map_previous is not None:
            self.map_previous.setChecked(options.map_previous)
        self._after_run = options.after() if options.solve else None
        if options.resume:
            self.continue_run(name=options.resume, extra=options.extra_iterations)
        elif options.solve:
            self.start_run(remesh=options.mesh)
        else:
            self.start_mesh()
        if self.thread is None:                    # nicht gestartet (Meldung kam schon): nichts vormerken
            self._after_run = None
        return self.thread is not None

    def _run_finished(self) -> None:
        """Rechnung fertig: Ergebnis zeigen und melden, was danach gewünscht war."""
        after, self._after_run = self._after_run or RunOptions().after(), None
        if after["load"]:
            self.show_run(self._run_name)
        else:
            self.log.appendPlainText(f"{self._run_name} ist fertig. Das Ergebnis steht im Baum unter „Läufe“.")
        QTimer.singleShot(0, self, lambda: self.run_done.emit(self._run_name, after))

    def run_problems(self, name: str) -> list[str]:
        """Warum die Werte eines Laufs nicht verwendbar sind (Qualitätsprüfung „schlecht“); leer = verwendbar."""
        from cfd_studio.postprocessing.cht_results import quality_checks

        data = self._run_data(name)
        bad = [c for c in quality_checks(*data) if c[1] == "bad"] if data else []
        if any(what == "Divergenz" for what, _level, _text in bad):          # alles Weitere ist nur eine Folge davon
            return [text for what, _level, text in bad if what == "Divergenz"]
        return [f"{what}: {text}" for what, _level, text in bad]

    @staticmethod
    def run_title(name: str, summary: dict) -> str:
        """Name des Laufs für die Titelzeile der Grafik; eine divergierte Rechnung steht dort immer dabei."""
        return f"{name} – divergiert, Werte nicht verwenden" if summary.get("diverged") else name

    def copy_equations(self, setup: ChtSetup) -> None:
        self.equations = copy.deepcopy(list(setup.equation_goals))


__all__ = ["FlowMixin"]
