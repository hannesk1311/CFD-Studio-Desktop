"""Wandbedingungen auf der Seite „Randbedingung“ (Typ „Wand“; Reale, Ideale und Außenwand wie in SolidWorks Flow).

Gespeichert wird in ``panel.walls`` – dieselben Bedingungen wie auf der Seite „Wandbedingungen“. Die Wandart wird
nicht gespeichert, sondern aus der Bedingung abgeleitet; geschrieben wird nur, was hier geändert wird.
"""

from __future__ import annotations

from cfd_studio.solver.cht_case import ChtWallCondition, patch_place, wall_messages, wall_targets
from cfd_studio.ui.wall_flow import face_label, face_overlays, nearest_face

WALL_TYPES = (("real", "Reale Wand"), ("ideal", "Ideale Wand"), ("outer", "Außenwand"))
NO_FACES = ("Diese Zerlegung kennt keine einzelnen Flächen – Geometrie neu prüfen. "
            "Ganze Bauteile lassen sich über die Liste wählen.")


def new_wall(wall_type: str) -> ChtWallCondition:
    """Vorgaben einer neuen Wandbedingung dieser Art, noch ohne Flächen."""
    if wall_type == "outer":
        return ChtWallCondition("", [], "convection")
    return ChtWallCondition("", [], "adiabatic", slip=wall_type == "ideal")


def set_wall_type(w: ChtWallCondition, wall_type: str) -> None:
    """Eine bestehende Bedingung auf eine andere Wandart umstellen."""
    if wall_type == "ideal":
        w.slip, w.roughness, w.velocity, w.kind = True, 0.0, None, "adiabatic"
        return
    w.slip = False
    if wall_type == "outer":
        w.roughness, w.velocity = 0.0, None
        if w.kind not in ("convection", "temperature"):
            w.kind = "convection"


def wall_type(geo, w: ChtWallCondition) -> str:
    """„ideal“ bei reibungsfreier Wand; „outer“ bei Wärmeabgabe nur über Außenflächen der Bauteile; sonst „real“."""
    if w.slip:
        return "ideal"
    if w.changes_flow() or w.kind not in ("convection", "temperature") or not w.targets:
        return "real"
    faces = {x["id"]: x["patch"] for x in getattr(geo, "cad_faces", None) or []}
    patches = [faces.get(t[5:], "") if t.startswith("face:") else t for t in w.targets]
    return "outer" if all(p.startswith("body") and p.endswith("__aussen") for p in patches) else "real"


def wall_target_text(geo, fluids: dict[str, str], target: str) -> str:
    """Anzeige eines Ziels: einzelne Fläche, Bauteil oder alle Wände eines Fluids."""
    if target.startswith("face:"):
        return face_label(geo, target[5:], fluids)
    if target.startswith("fluid:"):
        return f"{target[6:]}: alle Wände"
    return patch_place(geo, fluids, target)


def extra_text(w: ChtWallCondition) -> str:
    """Angaben, die nur auf der Seite „Wandbedingungen“ eingestellt werden."""
    parts = []
    if w.kind == "heat_flux":
        parts.append(f"Wärmestromdichte {w.heat_flux:.6g} W/m²")
    if w.kind == "heat_flow":
        parts.append(f"Wärmestrom {w.heat_flow:.6g} W")
    if w.kind == "convection":
        if w.natural:
            parts.append(f"charakteristische Länge {w.length * 1000:.6g} mm")
        if w.emissivity > 0:
            parts.append(f"Strahlung ε = {w.emissivity:g}")
        if w.ins_thickness > 0:
            pipe = f", Rohr Ø {w.ins_diameter * 1000:.6g} mm" if w.ins_diameter > 0 else ""
            parts.append(f"Dämmung {w.ins_thickness * 1000:.6g} mm (λ = {w.ins_conductivity:g} W/(m·K){pipe})")
    if w.kind != "adiabatic" and w.contact_resistance > 0:
        parts.append(f"Übergangswiderstand {w.contact_resistance:g} m²·K/W")
    return "Außerdem eingestellt: " + ", ".join(parts) if parts else ""


class WallBoundaryMixin:
    """Wandmodus der Seite „Randbedingung“ (Typ „Wand“, keine Öffnung gewählt). Teil von ``BoundaryMixin``."""

    def _init_wall_boundary(self) -> None:
        page = self.boundary_page
        self._wall_reset()
        self._wall_writing = False
        page.selection.added.connect(lambda t: self._wall_change_target(t, True))
        page.selection.removed.connect(lambda t: self._wall_change_target(t, False))
        page.wall_params.changed.connect(self._wall_edited)
        page.wall_params.more.clicked.connect(self._wall_more)
        page.wall_type_chosen.connect(self._wall_type_chosen)

    # ---------------------------------------------------------- Stand
    def _wall_reset(self, type_: str = "real") -> None:
        self._wall_obj: ChtWallCondition | None = None        # gezeigte Bedingung aus ``self.walls``
        self._wall_draft = new_wall(type_)                    # Eingaben, solange noch keine Fläche gewählt ist
        self._wall_type = type_
        self._wall_at = self._wall_count = 0

    def _wall_mode(self) -> bool:
        return self.boundary_page.ptype() == "wall" and self._bc is None

    def _wall_current(self) -> ChtWallCondition:
        return self._wall_obj if self._wall_obj is not None else self._wall_draft

    def _wall_index(self) -> int | None:
        return next((i for i, x in enumerate(self.walls) if x is self._wall_obj), None)

    def _wall_show(self, index: int) -> None:
        """Bestehende Bedingung auf der Seite bearbeiten."""
        self._wall_obj = self.walls[index]
        self._wall_type = wall_type(self.geo, self._wall_obj)
        self._wall_fill()

    def _wall_show_entry(self, index: int) -> None:
        """Eintrag „Wand …“ im Baum: Seite „Randbedingung“ mit dieser Bedingung."""
        if self.geo is None or not self.fluid_table.columnCount() or not 0 <= index < len(self.walls):
            return
        self.select_page("boundary")
        self._boundary_show(self._bc_fluid or self._fluid_key(0), None, "wall")
        self._wall_show(index)
        self.wall_list.setCurrentRow(index)
        self._mark_wall(index)

    def _wall_fill(self) -> None:
        """Seite aus der gezeigten Bedingung füllen."""
        if self.geo is None:
            return
        page, w = self.boundary_page, self._wall_current()
        index = self._wall_index()
        if index is not None:
            self._wall_at, self._wall_count = index, len(self.walls)
        setup = self.current_setup()
        fluids = {f.key: f.name for f in setup.fluids}
        choices = [(t, label) for t, label, _area in wall_targets(self.geo, setup)]
        known = {t for t, _label in choices}
        choices += [(f"fluid:{f.name}", f"{f.name}: alle Wände (nur Strömung)") for f in setup.fluids
                    if f"fluid:{f.name}" not in known]
        labels = dict(choices)
        items = [(t, labels.get(t) or wall_target_text(self.geo, fluids, t)) for t in w.targets]
        page.show_wall(self._wall_type)
        page.wall_params.load(w, self._wall_type, extra_text(w))
        page.selection.load(items, [c for c in choices if c[0] not in w.targets],
                            self._wall_note(w, fluids) if w.targets else "Noch keine Fläche gewählt.")
        page.set_messages(wall_messages(self.geo, setup, w) if w.targets else [])
        if self.sidebar.properties_visible() and self.pages.currentIndex() == self.page_index["boundary"]:
            self.sidebar.title.setText(w.name)

    def _wall_note(self, w: ChtWallCondition, fluids: dict[str, str]) -> str:
        """Vorrang gegenüber anderen Bedingungen: Fläche vor Bauteil bzw. Fluid, sonst die spätere."""
        faces = {x["id"]: x["patch"] for x in getattr(self.geo, "cad_faces", None) or []}
        position = next((i for i, x in enumerate(self.walls) if x is w), len(self.walls))
        lines = []
        for target in w.targets:
            patch = faces.get(target[5:], "") if target.startswith("face:") else ""
            name = f"Fläche {target[5:]}" if target.startswith("face:") else wall_target_text(self.geo, fluids, target)
            for i, other in enumerate(self.walls):
                if other is w:
                    continue
                if target in other.targets:
                    lines.append(f"{name}: " + (f"„{other.name}“ hat Vorrang (steht weiter unten)." if i > position
                                                else f"gilt vor „{other.name}“."))
                elif patch and (patch in other.targets
                                or any(f"fluid:{fluids.get(p)}" in other.targets for p in patch.split("__"))):
                    lines.append(f"{name}: gilt vor „{other.name}“.")
        return "\n".join(dict.fromkeys(lines))

    # ---------------------------------------------------------- Eingaben
    def _wall_store(self) -> None:
        """Nach einer Eingabe: bei der ersten Fläche anlegen, dann alle Ansichten nachführen."""
        w = self._wall_current()
        if self._wall_obj is None:
            if not w.targets:                                 # noch nichts anzulegen
                self._wall_fill()
                return
            names = {x.name for x in self.walls}
            n = len(self.walls) + 1
            while f"Wand {n}" in names:
                n += 1
            w.name = f"Wand {n}"
            self.walls.append(w)
            self._wall_obj, self._wall_draft = w, new_wall(self._wall_type)
        self._wall_writing = True
        try:
            self._refresh_wall_list(self._wall_index())
        finally:
            self._wall_writing = False
        self._wall_fill()
        self._refresh_tree_keep()
        self._wall_highlight(w)

    def _wall_highlight(self, w: ChtWallCondition) -> None:
        from cfd_studio.postprocessing.assembly_view import wall_target_patches

        patches = wall_target_patches([t for t in w.targets if not t.startswith("face:")], self.current_setup())
        self._selection = ("patches", tuple(sorted(patches))) if patches else None
        if self.view3d.mode == "geometry":
            self._show_geometry(keep=True)

    def _wall_change_target(self, target: str, on: bool) -> None:
        if self.boundary_page.ptype() != "wall":
            return
        if self._bc is not None:                              # von der Öffnung zur Wandbedingung wechseln
            self._boundary_show(self._bc_fluid, None, "wall")
        w = self._wall_current()
        if on and self._wall_obj is None and not w.targets:   # hat die Fläche schon eine: diese bearbeiten
            found = next((i for i in range(len(self.walls) - 1, -1, -1) if target in self.walls[i].targets), None)
            if found is not None:
                self._wall_show(found)
                self.wall_list.setCurrentRow(found)
                self._wall_highlight(self.walls[found])
                return
        if on and target not in w.targets:
            w.targets.append(target)
        elif not on and target in w.targets:
            w.targets.remove(target)
        else:
            return
        self._wall_store()

    def _wall_edited(self, field: str) -> None:
        if not self._wall_mode() or self.geo is None:
            return
        w, p = self._wall_current(), self.boundary_page.wall_params
        if field == "tw_on":
            w.kind = "temperature" if p.tw_on.isChecked() else "adiabatic"
        elif field == "alpha_on":
            w.kind = "convection" if p.alpha_on.isChecked() else "adiabatic"
        elif field == "tw":
            w.temperature = p.tw.value()
        elif field == "alpha":
            w.htc = p.alpha.value()
        elif field == "natural":
            w.natural = p.natural.isChecked()
        elif field == "ambient":
            w.ambient = p.ambient.value()
        elif field == "rough":
            w.roughness = p.rough.value()
        elif field == "motion":
            w.velocity = [s.value() for s in p.velocity] if p.moving.isChecked() else None
        self._wall_store()

    def _wall_type_chosen(self, type_: str) -> None:
        if not self._wall_mode() or self.geo is None:
            return
        self._wall_type = type_
        if self._wall_obj is None:
            self._wall_draft = new_wall(type_)
        else:
            set_wall_type(self._wall_obj, type_)
        self._wall_store()

    def _wall_more(self) -> None:
        """Dieselbe Bedingung auf der Seite „Wandbedingungen“; ✗ verwirft weiterhin alles seit dem Öffnen."""
        index = self._wall_index()
        restore = getattr(self.sidebar, "_restore", None) or self._snapshot("walls")
        self.select_page("walls")
        if index is not None:
            self.wall_list.setCurrentRow(index)
        self.open_page(self.walls[index].name if index is not None else "", self._icon("wall"), restore)

    # ---------------------------------------------------------- Grafik
    def _wall_pick(self, info: dict) -> None:
        """Klick auf eine Wandfläche: genau diese CAD-Fläche aufnehmen oder wieder herausnehmen."""
        page = self.boundary_page
        if info["kind"] == "symmetry":
            page.selection.set_note("Auf der Symmetrieebene gibt es keine Wandbedingung.")
            return
        if self._bc is not None:
            self._boundary_show(self._bc_fluid, None, "wall")
        triangles = self._face_triangles()
        own = {x["id"]: triangles[x["id"]] for x in getattr(self.geo, "cad_faces", None) or []
               if x["patch"] == info["name"] and x["id"] in triangles}
        point = getattr(self.view3d, "last_pick", None)
        face = nearest_face(own, point) if point is not None else None
        if face is None:
            page.selection.set_note(NO_FACES)
            return
        target = f"face:{face}"
        self._wall_change_target(target, target not in self._wall_current().targets)

    def _wall_boundary_overlays(self) -> list[dict]:
        if (self._wall_obj is None or not self.sidebar.properties_visible()
                or self.pages.currentIndex() != self.page_index["boundary"] or not self._wall_mode()):
            return []
        return face_overlays(self._face_triangles(), self._wall_obj.targets)

    # ---------------------------------------------------------- Seite „Wandbedingungen“
    def _wall_page_sync(self) -> None:
        """Nach Änderungen auf der Seite „Wandbedingungen“: dort die Meldungen und hier die Felder nachführen."""
        if getattr(self, "boundary_page", None) is None or self.geo is None:
            return
        row = self.wall_list.currentRow()
        w = self.walls[row] if 0 <= row < len(self.walls) else None
        found = (wall_messages(self.geo, self.current_setup(), w)
                 if w is not None and w.targets and self.fluid_table.columnCount() else [])
        if w is not None and not w.targets:
            found = ["Noch keine Fläche angehakt: Die Bedingung wirkt nicht und wird nicht gespeichert."]
        self.w_problems.setText("\n".join(f"• {m}" for m in found))
        self.w_problems.setVisible(bool(found))
        if self._wall_writing or self._wall_obj is None:
            return
        if self._wall_index() is None:          # ersetzt (Vorlage, ✗) oder gelöscht
            if len(self.walls) == self._wall_count and self._wall_at < len(self.walls):
                self._wall_obj = self.walls[self._wall_at]
            else:
                self._wall_reset()
        if self._wall_mode():
            if self._wall_obj is not None:
                self._wall_type = wall_type(self.geo, self._wall_obj)
            self._wall_fill()
