"""Ergänzungen im Menü „Einfügen“ wie in SolidWorks Flow: nur Einträge, hinter denen eine Funktion steht."""

from __future__ import annotations

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu


class InsertExtras:
    """Netz- und Zieldarstellung, Bericht, Animation, Export – je Betriebsart sichtbar und bedienbar."""

    def __init__(self, window, menu: QMenu):
        self.window = window

        def action(text, slot, parent=menu) -> QAction:
            a = parent.addAction(text)
            a.triggered.connect(lambda *_: slot())
            return a

        menu.addSeparator()
        self.mesh = action("&Netzdarstellung", self.show_mesh)
        self.goals = action("Zieldarstellung", lambda: window.cht._select_center_tab("Zielgrößen"))
        menu.addSeparator()
        menu.addAction(window.act_report)
        self.animation = menu.addMenu("Animation")
        action("Querschnitt durchfahren (GIF) …", lambda: window.cht.animate_cut(), self.animation)
        action("Rundumsicht (MP4 oder GIF) …", lambda: window.cht.animate_orbit(), self.animation)
        self.export = menu.addMenu("Ergebnisse exportieren")
        self.table = action("Tabelle (CSV) …", self.export_table, self.export)
        self.assembly_only = [
            action("Zielgrößen-Verläufe (CSV) …", lambda: window.cht.export_goals(), self.export),
            action("Für ParaView …", lambda: window.cht.export_paraview(), self.export)]
        menu.aboutToShow.connect(self.update)

    def show_mesh(self) -> None:
        w = self.window
        if w._assembly_mode():
            w.cht.show_mesh()
        else:
            w.view3d.show_mesh(w.project.mesh_dir())
            w.center.setCurrentWidget(w.view3d)

    def export_table(self) -> None:
        w = self.window
        if w._assembly_mode():
            w.cht.export_results()
        else:
            w.results.export_csv()

    def update(self) -> None:
        w = self.window
        assembly = w._assembly_mode() and w.cht is not None
        free = not w._busy()
        shown = assembly and w.cht.current_run is not None
        for a in (self.goals, self.animation.menuAction(), *self.assembly_only):
            a.setVisible(assembly)
        if assembly:
            self.mesh.setEnabled(free and w.cht._mesh_ready())
        else:
            self.mesh.setEnabled(free and w.project.path is not None and w.mesh_is_current())
        self.goals.setEnabled(bool(shown))
        self.animation.menuAction().setEnabled(bool(shown) and free)
        self.export.menuAction().setEnabled(bool(shown) if assembly else w.results.csv_btn.isEnabled())


__all__ = ["InsertExtras"]
