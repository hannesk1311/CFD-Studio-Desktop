"""Befehle und Auswahlmenüs wie in SolidWorks Flow Simulation – eine Stelle für die Befehlsleiste und für
„Extras ▸ Flow Simulation“.

Nichts wird hier neu gebaut: jeder Eintrag ruft eine vorhandene Funktion des Hauptfensters oder der Baugruppe.
Was es in der Betriebsart (Baugruppe oder ein Fluid) nicht gibt, fehlt; was gerade nicht geht (keine
Geometrie, noch kein Lauf), ist grau."""

from __future__ import annotations

from typing import Callable

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu

from cfd_studio.ui.command_manager import Item, empty_menu
from cfd_studio.ui.icons import icon
from cfd_studio.ui.project_menu import fill_goal_menu


def _entry(menu: QMenu, text: str, slot: Callable, symbol: str = "", enabled: bool = True,
           checked: bool | None = None) -> QAction:
    action = menu.addAction(text)
    if symbol:
        action.setIcon(icon(symbol))
    if checked is not None:
        action.setCheckable(True)
        action.setChecked(checked)
    action.setEnabled(enabled)
    action.triggered.connect(lambda *_: slot())
    return action


class FlowCommands:
    def __init__(self, window):
        self.window = window
        self.legend_hidden = False
        self._legend_fields: dict = {}                  # je 3D-Ansicht: Größen der ausgeblendeten Legende
        w = window

        def command(text: str, symbol: str, slot: Callable, tip: str = "") -> QAction:
            a = w._action(text, None, lambda *_: slot())
            a.setIcon(icon(symbol))
            if tip:
                a.setToolTip(tip)
            return a

        self.components = command("Komponenten&steuerung …", "components",
                                  lambda: w.cht.exclude_from_simulation(),
                                  "Bauteile von der Simulation ausschließen (zurückholen: Geometrie prüfen)")
        self.domain = command("&Berechnungsraum …", "domain", self.open_domain,
                              "Quader des Rechengebiets ansehen")
        self.global_mesh = command("&Globales Netz …", "mesh", self.open_global_mesh,
                                   "Grundzelle und Verfeinerung für das ganze Modell")
        self.units = command("&Einheiten …", "units", lambda: w.edit_settings(units=True),
                             "Einheiten der Ergebnisse in den Einstellungen wählen")
        self.rebuild = command("Modell&neuaufbau", "rebuild", lambda: w.cht.start_analysis(),
                               "Die CAD-Datei neu einlesen und zerlegen")
        self.callouts = w._action("Alle &Beschreibungen anzeigen", None, lambda on=False: self.show_callouts(on))
        self.callouts.setCheckable(True)
        self.callouts.setIcon(icon("callout"))
        self.save_image = command("Bild speichern …", "image", lambda: self.view.save_image(),
                                  "Die gezeigte Ansicht als Bilddatei speichern")
        self.export_fem = command("Ergebnisse für &Simulation exportieren …", "export",
                                  lambda: w.cht.export_temperature_field(),
                                  "Temperaturfeld und Lasten für eine Festigkeitsrechnung speichern")
        self.options = command("&Optionen …", "options", lambda: w.edit_settings())
        self.menus: dict[str, QMenu] = {}
        self.watch_view(w.view3d)

    # ------------------------------------------------------------------ Betriebsart und Zustand
    @property
    def assembly(self) -> bool:
        return self.window._assembly_mode() and self.window.cht is not None

    @property
    def panel(self):
        """Baugruppe oder Hauptfenster: wem die gezeigte 3D-Ansicht gehört."""
        return self.window.cht if self.assembly else self.window

    @property
    def view(self):
        return self.panel.view3d

    @property
    def has_input(self) -> bool:
        w = self.window
        return w.cht.geo is not None if self.assembly else w.step_model is not None

    @property
    def free(self) -> bool:
        return not self.window._busy()

    @property
    def run(self) -> str | None:
        """Angezeigter Lauf."""
        return self.window.cht.current_run if self.assembly else self.window.shown_run

    # ------------------------------------------------------------------ Befehle
    def open_domain(self) -> None:
        if self.assembly:
            self.window.cht.open_input("domain", "domain")
        else:
            self.window._cmd_open_page("domain")

    def open_global_mesh(self) -> None:
        if self.assembly:
            self.window.cht.open_input("mesh", "mesh")
        else:
            self.window._cmd_open_page("mesh")

    def surface_source(self) -> None:
        """Wärmestrom durch eine Fläche: eine Wandbedingung dieser Art."""
        cht = self.window.cht
        cht.insert_wall()
        cht.w_kind.setCurrentIndex(cht.w_kind.findData("heat_flow"))

    def volume_source(self) -> None:
        """Wärmeleistung in einem Bauteil: Spalte „Wärmequelle“ der Bauteiltabelle."""
        cht = self.window.cht
        cht.select_page("solids")
        cht.open_page("Wärmequellen", icon("heat"))
        table = cht.solid_table
        if table.rowCount():
            row = max(table.currentRow(), 0)
            table.setCurrentCell(row, 3)
            if table.cellWidget(row, 3) is not None:
                table.cellWidget(row, 3).setFocus()

    def particle_study(self) -> None:
        if self.assembly:
            self.window.cht.open_particle_study()
        else:
            self.window._on_tree_action("particles")

    def show_callouts(self, on: bool) -> None:
        panel = self.panel
        view = panel.view3d
        if on and view.mode != "geometry" and self.has_input:      # Fahnen stehen nur an der Geometrie
            panel._show_geometry()
            panel.center.setCurrentWidget(view)
        if view.callouts_btn.isChecked() != on:
            view.callouts_btn.click()

    def watch_view(self, view) -> None:
        """Eine ausgeblendete Farblegende bleibt auch nach dem nächsten Zeichnen aus."""
        view.scale_shown.connect(lambda v=view: self._apply_legend(v))
        # Sonde und Min/Max lesen die gezeigten Größen an den Farbskalen ab: bei ausgeblendeter Legende
        # gelten weiter die zuletzt gezeigten
        probe, keys = view.probe, view.probe.keys

        def shown_keys() -> list[str]:
            if self.legend_hidden and self._legend_fields.get(view):
                return self._legend_fields[view]
            return keys()

        probe.keys = shown_keys

    def _apply_legend(self, view) -> None:
        if not self.legend_hidden:
            return
        fields = list(dict.fromkeys(bar.field for bar in view.colorbars if not bar.isHidden() and bar.field))
        if fields:
            self._legend_fields[view] = fields
        for bar in view.colorbars:
            bar.hide()

    def toggle_legend(self) -> None:
        self.legend_hidden = not self.legend_hidden
        view = self.view
        if self.legend_hidden:
            self._apply_legend(view)
        else:
            view._keep_camera = True
            view.render()

    # ------------------------------------------------------------------ Auswahlmenüs
    def dynamic(self, key: str, fill: Callable[[QMenu], None], title: str = "", symbol: str = "") -> QMenu:
        """Menü, das sich beim Öffnen nach dem jetzigen Stand füllt."""
        menu = QMenu(title, self.window)
        menu.setToolTipsVisible(False)
        if symbol:
            menu.setIcon(icon(symbol))
        menu.aboutToShow.connect(lambda m=menu: self.refill(m, fill))
        self.menus[key] = menu
        return menu

    def refill(self, menu: QMenu, fill: Callable[[QMenu], None]) -> None:
        empty_menu(menu)
        self.update()
        fill(menu)

    def fill_project(self, menu: QMenu) -> None:
        w = self.window
        for a in (self.units, self.rebuild, self.callouts, None, w.act_template, w.act_delete_project,
                  w.act_open_folder):
            menu.addSeparator() if a is None else menu.addAction(a)

    def fill_project_full(self, menu: QMenu) -> None:
        w = self.window
        _entry(menu, "Neu …", w.act_new_template.trigger, "new_project", w.act_new_template.isEnabled())
        _entry(menu, "Assistent …", w.act_new.trigger, "wizard", w.act_new.isEnabled())
        menu.addSeparator()
        for a in (self.rebuild, self.callouts, w.act_base_mesh, w.act_clone, w.act_template, w.act_delete_project,
                  w.act_open_folder):
            menu.addAction(a)

    def fill_conditions(self, menu: QMenu) -> None:
        w = self.window
        if not self.assembly:
            for key in ("boundary", "region", "material"):
                menu.addAction(w.act_input[key])
            return
        ok = self.has_input and self.free
        for text, symbol, slot in w.cht.boundary_choices():
            _entry(menu, text, slot, symbol, ok)
        menu.addSeparator()
        for text, symbol, slot in w.cht.device_choices():
            if symbol != "heat":
                _entry(menu, text, slot, symbol, ok)
        menu.addSeparator()
        _entry(menu, "Werkstoffe der Bauteile …", w._cmd_material, "material", ok)

    def fill_sources(self, menu: QMenu) -> None:
        if not self.assembly:
            return
        ok = self.has_input and self.free
        _entry(menu, "Oberflächenquelle (Wärmestrom) …", self.surface_source, "wall", ok)
        _entry(menu, "Volumenquelle (Wärmequelle im Bauteil) …", self.volume_source, "heat", ok)
        for text, symbol, slot in self.window.cht.device_choices():
            if symbol == "heat":
                _entry(menu, text, slot, symbol, ok)

    def fill_goals(self, menu: QMenu) -> None:
        if self.assembly:
            fill_goal_menu(self.window.cht, menu, True)

    def fill_mesh(self, menu: QMenu) -> None:
        w = self.window
        menu.addAction(self.global_mesh)
        if self.assembly:
            menu.addAction(w.act_input["local_mesh"])
        else:
            from cfd_studio.meshing.mesh_settings import KIND_LABELS

            ok = w.geometry is not None and self.free
            for kind, label in KIND_LABELS.items():
                _entry(menu, f"{label} …", lambda k=kind: w._on_input_insert("mesh", k), "refine", ok)
        menu.addSeparator()
        menu.addAction(w.act_base_mesh)
        _entry(menu, "Netzvorschau im Schnitt …", lambda: w.cht.show_mesh_preview(), "mesh", self.assembly)

    def fill_solve(self, menu: QMenu) -> None:
        w = self.window
        w._sync_view_actions()
        for a in (w.act_mesh, w.act_run, w.act_cancel, None, w.act_calc_options, w.act_view_monitor, None,
                  w.act_study):
            menu.addSeparator() if a is None else menu.addAction(a)
        if not self.assembly:
            menu.addAction(w.act_curve)
            return
        cht = w.cht
        menu.addAction(w.act_param)
        _entry(menu, "Fallstudie (mehrere Parameter, Optimierung) …", lambda: cht.start_case_study(), "study",
               cht.can_run())
        menu.addAction(w.act_fem)
        menu.addSeparator()
        ready = self.free and self.run is not None
        _entry(menu, "Berechnung fortsetzen …", lambda: cht.continue_run(), "run", ready)
        resumable = self.free and cht.project is not None and bool(cht.resumable_openfoam_runs(limit=1))
        _entry(menu, "Abgebrochene OpenFOAM-Rechnung fortsetzen …", lambda: cht.resume_openfoam(), "run", resumable)
        _entry(menu, "Lastprofil (Anfahren/Last/Abfahren) …", lambda: cht.start_load_profile(), "values", ready)
        _entry(menu, "Störfall: Pumpe/Gebläse aus …", lambda: cht.start_transient(), "fan", ready)

    def fill_results(self, menu: QMenu) -> None:
        w = self.window
        if self.assembly:
            cht = w.cht
            runs = cht.project.runs_of() if cht.project is not None else []
            show = cht.show_run
        else:
            runs = [r.name for r in w.project.runs]
            show = w._on_run_selected
        for name in reversed(runs):
            _entry(menu, f"Lauf „{name}“ anzeigen", lambda n=name: show(n), "results", checked=name == self.run)
        if not runs:
            _entry(menu, "Noch kein Lauf – zuerst „Ausführen“", lambda: None, enabled=False)
        menu.addSeparator()
        if not self.assembly:
            w._sync_view_actions()
            menu.addAction(w.act_view_results)
            menu.addAction(w.act_view_monitor)
            return
        shown = self.run is not None
        for tab, text in (("Ergebnisse", "Ergebnistabelle"), ("Temperaturverlauf", "Temperaturverlauf"),
                          ("Maximaltemperaturen", "Maximaltemperaturen"), ("Konvergenz", "Konvergenz")):
            _entry(menu, text, lambda t=tab: cht._select_center_tab(t), "values", shown)
        _entry(menu, "Wärmeflussdiagramm …", lambda: cht.show_heat_flow_diagram(), "values", shown)
        menu.addAction(w.act_view_tabs)
        menu.addSeparator()
        _entry(menu, "Läufe vergleichen", lambda: cht.compare_runs(), "results", len(runs) > 1)
        _entry(menu, "Simulationen vergleichen …", lambda: cht.compare_simulations(), "results",
               cht.project is not None and len(cht.project.sim_names()) > 1)
        _entry(menu, "Varianten vergleichen (andere Projekte) …", lambda: cht.compare_variants(), "results",
               bool(runs))
        _entry(menu, "Messwerte importieren …", lambda: cht.import_measurements(), "import", shown)

    def fill_insert(self, menu: QMenu) -> None:
        """Reihenfolge wie im Menü „Einfügen“ von Flow."""
        w, extras = self.window, self.window.insert_extras
        extras.update()
        menu.addAction(extras.mesh)
        for kind in ("cut", "surface", "iso", "trajectories"):
            menu.addAction(w.act_insert[kind])
        data = self.run is not None if self.assembly else w.view3d.data is not None
        _entry(menu, "Partikelstudie …", self.particle_study, "trajectories", data and self.free)
        for kind in ("point", "area", "volume", "xy"):
            menu.addAction(w.act_insert[kind])
        menu.addAction(extras.goals)
        menu.addAction(w.act_report)
        menu.addAction(extras.animation.menuAction())
        if self.assembly:
            _entry(menu, "Referenzwerte (SolidWorks, Messung) …", lambda: w.cht.edit_references(), "values",
                   self.run is not None)
        menu.addAction(extras.export.menuAction())

    def fill_display(self, menu: QMenu) -> None:
        view = self.view
        mode = view.mode
        result, geometry = mode == "result", mode == "geometry"
        model = view.model_btn
        _entry(menu, "Modellgeometrie", model.click, "geometry", result and not model.isHidden(),
               checked=model.isChecked())
        scale = self.legend_hidden or any(not bar.isHidden() for bar in view.colorbars)
        _entry(menu, "Farblegende", self.toggle_legend, "legend", mode in ("result", "mesh") and scale,
               checked=not self.legend_hidden)
        minmax = view.probe.minmax_btn
        _entry(menu, "Globale Minimal-/Maximalwerte", minmax.click, "minmax", result,
               checked=minmax.isChecked())
        if self.assembly and geometry:
            cht = self.window.cht
            clear = cht.geo is not None and {b.key for b in cht.geo.bodies} <= set(cht.transparent_bodies)
            _entry(menu, "Transparenz", lambda: cht.set_all_transparent(not clear), "transparency",
                   cht.geo is not None, checked=clear)
        else:
            alpha = view.probe.alpha_btn
            _entry(menu, "Transparenz", alpha.click, "transparency", result, checked=alpha.isChecked())
        menu.addSeparator()
        callouts = view.callouts_btn
        _entry(menu, "Beschriftungen am Modell", callouts.click, "callout", geometry, checked=callouts.isChecked())

    def fill_probes(self, menu: QMenu) -> None:
        view = self.view
        probe = view.probe
        _entry(menu, "Sonde (Werte am Modell ablesen)", probe.probe_btn.click, "probe", view.mode == "result",
               checked=probe.probe_btn.isChecked())
        _entry(menu, "Angeheftete Werte löschen", probe.clear_pins, "fail", bool(probe.pins))
        menu.addSeparator()
        menu.addAction(self.window.act_insert["point"])

    def fill_image(self, menu: QMenu) -> None:
        w = self.window
        menu.addAction(self.save_image)
        shown = self.run is not None
        if self.assembly:
            keep, manage = lambda: w.cht.snapshot(), lambda: w.cht.manage_images()
        else:
            keep, manage = w.snapshot_for_report, w.manage_report_images
        _entry(menu, "Für Bericht festhalten", keep, "report", shown)
        _entry(menu, "Bilder für den Bericht …", manage, "image", shown)

    def fill_tools(self, menu: QMenu) -> None:
        w = self.window
        if self.assembly:
            for a in (w.act_lids, w.act_leak, None, self.export_fem, None):
                menu.addSeparator() if a is None else menu.addAction(a)
        menu.addAction(self.options)

    # ------------------------------------------------------------------ Leiste und Menü
    def ribbon_groups(self) -> list:
        w = self.window

        def drop(key: str, label: str, symbol: str, fill, compact: str = "") -> Item:
            return Item(key, menu=self.dynamic(key, fill), label=label, icon=symbol, compact=compact)

        return [
            [[Item("assistant", w.act_new, label="Assistent"),
              Item("new", w.act_new_template, label="Neu"),
              Item("clone", w.act_clone, label="Projekt klonen")],
             Item("general", w.act_general, label="Allgemeine\nEinstellungen"),
             [Item("components", self.components, label="Komponentensteuerung"),
              Item("domain", self.domain, label="Berechnungsraum"),
              drop("project", "Projekt", "project", self.fill_project)]],
            [drop("conditions", "Bedingungen", "conditions", self.fill_conditions, "Bedin-\ngungen"),
             drop("sources", "Quellen", "sources", self.fill_sources),
             drop("goals", "Ziele", "goal", self.fill_goals)],
            [drop("mesh", "Netzeinstellungen", "netset", self.fill_mesh, "Netzein-\nstellungen")],
            [Item("run", w.act_run, label="Ausführen"),
             Item("cancel", w.act_cancel, label="Abbrechen", when=lambda: w._busy()),
             Item("batch", w.act_batch, label="Stapelausführung", compact="Stapel-\nausführung"),
             drop("solve", "Lösen", "solver", self.fill_solve)],
            [drop("results", "Ergebnisse", "results", self.fill_results),
             drop("insert", "Einfügen", "insert", self.fill_insert),
             drop("display", "Anzeige", "display", self.fill_display),
             drop("probes", "Messpunkte", "probe", self.fill_probes, "Mess-\npunkte"),
             Item("image", self.save_image, menu=self.dynamic("image", self.fill_image), label="Bild\nspeichern")],
            [[Item("check", w.act_geo_check, label="Geometrie prüfen"),
              Item("database", w.act_material_db, label="Technische Datenbank"),
              drop("tools", "Werkzeuge", "tools", self.fill_tools)]],
        ]

    def flow_menu(self) -> QMenu:
        """„Extras ▸ Flow Simulation“, gegliedert wie in SolidWorks."""
        w = self.window
        menu = QMenu("&Flow Simulation", w)
        menu.addMenu(self.dynamic("extras_project", self.fill_project_full, "&Projekt"))
        menu.addSeparator()
        menu.addMenu(self.dynamic("extras_insert", self.fill_insert_all, "&Einfügen"))
        menu.addSeparator()
        for a in (w.act_general, self.units, self.domain, self.global_mesh, self.components, w.act_calc_options):
            menu.addAction(a)
        menu.addSeparator()
        menu.addMenu(self.dynamic("extras_solve", self.fill_solve_all, "&Berechnung"))
        menu.addSeparator()
        menu.addMenu(self.dynamic("extras_results", self.fill_results_all, "E&rgebnisse"))
        menu.addSeparator()
        menu.addMenu(self.dynamic("extras_tools", self.fill_tools_all, "&Werkzeuge"))
        menu.aboutToShow.connect(self.update)
        self.menus["extras"] = menu
        return menu

    def _sub(self, menu: QMenu, title: str, symbol: str, fill: Callable[[QMenu], None]) -> None:
        fill(menu.addMenu(icon(symbol), title))

    def fill_insert_all(self, menu: QMenu) -> None:
        self._sub(menu, "Bedingungen", "conditions", self.fill_conditions)
        if self.assembly:
            self._sub(menu, "Quellen", "sources", self.fill_sources)
            self._sub(menu, "Ziele", "goal", self.fill_goals)
        self._sub(menu, "Netz", "netset", self.fill_mesh)
        menu.addSeparator()
        self.fill_insert(menu)

    def fill_solve_all(self, menu: QMenu) -> None:
        menu.addAction(self.window.act_batch)
        menu.addSeparator()
        self.fill_solve(menu)

    def fill_results_all(self, menu: QMenu) -> None:
        self.fill_results(menu)
        menu.addSeparator()
        self._sub(menu, "Anzeige", "display", self.fill_display)
        self._sub(menu, "Messpunkte", "probe", self.fill_probes)
        self._sub(menu, "Bild", "image", self.fill_image)

    def fill_tools_all(self, menu: QMenu) -> None:
        w = self.window
        if self.assembly:
            menu.addAction(w.act_geo_check)
        menu.addAction(w.act_material_db)
        self.fill_tools(menu)

    # ------------------------------------------------------------------ Zustand
    def update(self) -> None:
        """Nach jedem Zustandswechsel: was zur Betriebsart gehört und was gerade geht."""
        w = self.window
        assembly, free, has_input = self.assembly, self.free, self.has_input
        for a in (self.components, self.rebuild, self.export_fem):
            a.setVisible(assembly)
        self.components.setEnabled(has_input and free)
        self.domain.setEnabled(has_input and free)
        self.global_mesh.setEnabled(has_input and free)
        self.rebuild.setEnabled(bool(assembly and free and w.cht.project is not None and w.cht.project.step_file))
        self.callouts.setEnabled(has_input)
        self.callouts.setChecked(has_input and self.view.callouts_btn.isChecked())
        self.save_image.setEnabled(has_input)
        self.export_fem.setEnabled(assembly and free and self.run is not None)
        w.act_view_results.setVisible(not assembly)        # in der Baugruppe liegen die Kennwerte unter der Grafik
        commands = getattr(w, "commands", None)
        if commands is None:
            return
        ribbon = commands.ribbon
        for key in ("sources", "goals"):
            ribbon.buttons[key].command.setVisible(assembly)
        for key in ("conditions", "sources", "goals", "mesh"):
            ribbon.buttons[key].command.setEnabled(has_input and free)
        for key in ("insert", "display", "probes"):      # Ergebnisse ansehen geht auch während einer Rechnung
            ribbon.buttons[key].command.setEnabled(has_input)
        ribbon.buttons["results"].command.setEnabled(has_input)
        ribbon.buttons["solve"].command.setEnabled(has_input or not free)
        ribbon.relayout()


__all__ = ["FlowCommands"]
