"""Einstellungen nach einer neuen Zerlegung behalten.

Beim Zerlegen werden Bauteile und Strömungsräume neu nummeriert (``body<n>``, ``fluid<n>``). Kommt nur ein
Deckel dazu oder fällt ein Teil weg, sollen Fluide, Werkstoffe, Wände, Ziele und lokale Netze bleiben. Hier
werden die alten Nummern den neuen zugeordnet; was es nicht mehr gibt, entfällt und wird gemeldet.
"""

from __future__ import annotations

import math

import numpy as np

from cfd_studio.solver.cht_case import ChtSetup


def body_map(old_geo, new_geo) -> dict[str, str]:
    """Bauteilnummern alt → neu: gleicher Name, dann die nächstgelegene Mitte."""
    def centre(b):
        lo, hi = np.array(b.bounds[:3], dtype=float), np.array(b.bounds[3:], dtype=float)
        return (lo + hi) / 2

    size = float(np.linalg.norm(np.array(new_geo.bounds[3:], dtype=float) - np.array(new_geo.bounds[:3], dtype=float)))
    out, used = {}, set()
    pairs = sorted((float(np.linalg.norm(centre(a) - centre(b))), i, j) for i, a in enumerate(old_geo.bodies)
                   for j, b in enumerate(new_geo.bodies) if a.name == b.name)
    for d, i, j in pairs:
        key = old_geo.bodies[i].key
        if d > 0.05 * size or key in out or j in used:
            continue
        out[key] = new_geo.bodies[j].key
        used.add(j)
    return out


def fluid_map(old_geo, new_geo) -> dict[str, str]:
    """Strömungsräume alt → neu: gemeinsame Öffnungen zählen am meisten, sonst Lage und Volumen."""
    def score(a, b) -> float:
        common = {o.name for o in a.openings} & {o.name for o in b.openings}
        la, ha, lb, hb = (np.array(x, dtype=float) for x in (a.bounds[:3], a.bounds[3:], b.bounds[:3], b.bounds[3:]))
        inter = float(np.prod(np.maximum(np.minimum(ha, hb) - np.maximum(la, lb), 0.0)))
        union = float(np.prod(ha - la) + np.prod(hb - lb)) - inter
        volume = min(a.volume, b.volume) / max(a.volume, b.volume, 1e-300)
        return len(common) + (inter / union if union > 0 else 0.0) * volume

    out, used = {}, set()
    for s, i, j in sorted(((score(a, b), i, j) for i, a in enumerate(old_geo.fluids)
                           for j, b in enumerate(new_geo.fluids)), reverse=True):
        a, b = old_geo.fluids[i].key, new_geo.fluids[j].key
        if s >= 0.3 and a not in out and b not in used:
            out[a] = b
            used.add(b)
    return out


def face_map(old_geo, new_geo) -> dict[str, str]:
    """CAD-Flächen alt → neu. Die Nummern aus dem Zerlegen sind nicht dauerhaft; zugeordnet wird über Mitte,
    Flächeninhalt und Richtung. Was sich nicht eindeutig wiederfindet, entfällt."""
    size = float(np.linalg.norm(np.array(new_geo.bounds[3:], dtype=float) - np.array(new_geo.bounds[:3], dtype=float)))
    out = {}
    for a in getattr(old_geo, "cad_faces", None) or []:
        best = None
        for b in getattr(new_geo, "cad_faces", None) or []:
            d = float(np.linalg.norm(np.subtract(a["center"], b["center"])))
            if d > 1e-3 * size or abs(a["area"] - b["area"]) > 0.02 * max(a["area"], b["area"]):
                continue
            na, nb = np.array(a["normal"], dtype=float), np.array(b["normal"], dtype=float)
            if np.linalg.norm(na) > 0.5 and abs(float(na @ nb)) < 0.98:       # gewölbte Flächen: Mittel ≈ 0
                continue
            if best is None or d < best[0]:
                best = (d, b["id"])
        if best:
            out[a["id"]] = best[1]
    return out


def _cut_openings(old_geo, new_geo) -> set[str]:
    """Öffnungen, die die Symmetrieebene des Halbmodells geschnitten hat: Im ganzen Modell liegt ihre Mitte auf der
    Ebene. Das gilt auch, wenn die Öffnung im neuen Modell eine andere Größe hat."""
    axis = "xyz".index(old_geo.symmetry[0])
    old = {o.name: o for f in old_geo.fluids for o in f.openings}
    cut = set()
    for o in (o for f in new_geo.fluids for o in f.openings):
        size = math.sqrt(4 * o.area / math.pi)
        was = old.get(o.name)
        if was is not None and abs(o.centroid[axis]) <= 0.05 * size and (
                abs(was.centroid[axis]) <= 2 * math.sqrt(was.area / math.pi)):
            cut.add(o.name)
    return cut


def whole_flows(setup: ChtSetup, old_geo, new_geo) -> tuple[list[str], list[str]]:
    """Vom Halbmodell zum ganzen Modell: Massen- und Volumenströme (auch Lüfterkennlinien) an Öffnungen auf der
    Symmetrieebene verdoppeln. Liefert (verdoppelte, unverändert gelassene Öffnungen mit Durchsatz)."""
    cut = _cut_openings(old_geo, new_geo)
    doubled, kept = [], []
    for f in setup.fluids:
        if f.openings is not None:
            for o in f.openings:
                if o.kind not in ("mass_flow", "volume_flow", "fan"):
                    continue
                (doubled if o.name in cut else kept).append(o.name)
                if o.name in cut and o.kind == "fan":
                    o.curve = [[2.0 * q, dp] for q, dp in o.curve or []]
                elif o.name in cut:
                    o.value *= 2.0
            f.sync_main()
        elif f.inlet and f.flow_kind in ("mass_flow", "volume_flow"):
            (doubled if f.inlet in cut else kept).append(f.inlet)
            if f.inlet in cut:
                f.flow_value *= 2.0
    return doubled, kept


def carry_setup(old: ChtSetup, old_geo, new_geo, base: ChtSetup) -> tuple[ChtSetup, list[str]]:
    """``old`` auf die neue Zerlegung übertragen. ``base`` (Vorschlag für die neue Zerlegung) füllt, was neu
    dazugekommen ist. Liefert (Einstellungen, Liste der entfallenen Angaben)."""
    s = ChtSetup.from_dict(old.to_dict())
    bodies, fluids = body_map(old_geo, new_geo), fluid_map(old_geo, new_geo)
    lost: list[str] = []

    kept = []
    for f in s.fluids:
        key = fluids.get(f.key)
        if key is None:
            lost.append(f"Fluid „{f.name}“")
            continue
        names = {o.name: o.area for x in new_geo.fluids if x.key == key for o in x.openings}
        if f.openings is not None:
            for o in f.openings:
                if o.name not in names:
                    lost.append(f"Randbedingung an „{o.name}“ von {f.name}")
                else:
                    o.area = names[o.name]
            f.openings = [o for o in f.openings if o.name in names]
            f.inlet = f.outlet = ""
            f.key = key
            f.sync_main()
            kept.append(f)
            continue
        for side, label in (("inlet", "Einlass"), ("outlet", "Auslass")):
            if getattr(f, side) and getattr(f, side) not in names:
                lost.append(f"{label} „{getattr(f, side)}“ von {f.name}")
                setattr(f, side, "")
        f.key = key
        f.inlet_area = names.get(f.inlet, 0.0) if f.inlet else 0.0
        kept.append(f)
    names = {f.name for f in kept}
    for f in base.fluids:
        if f.key not in {x.key for x in kept} and len(kept) < 2:
            stem, i = f.name, 2
            while f.name in names:
                f.name, i = f"{stem}{i}", i + 1
            names.add(f.name)
            kept.append(f)
    s.fluids = kept

    for z in s.solids:
        z.bodies = [bodies[b] for b in z.bodies if b in bodies]
    s.solids = [z for z in s.solids if z.bodies]
    # neue Bauteile bekommen den Werkstoff des Vorschlags; abgewählte („nicht rechnen“) bleiben abgewählt
    known = set(bodies.values())
    for z in base.solids:
        new = [b for b in z.bodies if b not in known]
        if not new:
            continue
        mine = next((x for x in s.solids if x.material == z.material), None)
        if mine is None:
            z.bodies = new
            zone, i = z.name, 2
            while z.name in {x.name for x in s.solids}:
                z.name, i = f"{zone}{i}", i + 1
            s.solids.append(z)
        else:
            mine.bodies += new

    faces = face_map(old_geo, new_geo)

    def target(t: str) -> str | None:
        if t.startswith("face:"):
            return f"face:{faces[t[5:]]}" if t[5:] in faces else None
        if t.startswith("fluid:"):
            return t if t[6:] in names else None
        head, sep, tail = t.partition("__")
        new = bodies.get(head) or fluids.get(head)
        return f"{new}{sep}{tail}" if new and (not sep or f"{new}{sep}{tail}" in new_geo.patches) else None

    walls = []
    for w in s.walls:
        gone = sum(1 for t in w.targets if t.startswith("face:") and t[5:] not in faces)
        w.targets = [n for n in (target(t) for t in w.targets) if n]
        if w.targets and gone:
            lost.append(f"{gone} Fläche(n) der Wandbedingung „{w.name}“")
        if w.targets:
            walls.append(w)
        else:
            lost.append(f"Wandbedingung „{w.name}“")
    s.walls = walls
    s.excluded_bodies = [bodies[b] for b in s.excluded_bodies if b in bodies]
    contacts = [c for c in s.contacts if c.body_a in bodies and c.body_b in bodies]
    if len(contacts) < len(s.contacts):
        lost.append(f"{len(s.contacts) - len(contacts)} Kontaktwiderstände")
    for c in contacts:
        c.body_a, c.body_b = bodies[c.body_a], bodies[c.body_b]
    s.contacts = contacts
    for field, label in (("heat_sources", "Wärmequellen"), ("fixed_temperatures", "Feste Temperaturen"), ("part_fouling", "Beläge"), ("body_levels", "Netzstufen")):
        old_values = getattr(s, field)
        new_values = {bodies[k]: v for k, v in old_values.items() if k in bodies}
        if len(new_values) < len(old_values):
            lost.append(f"{len(old_values) - len(new_values)} {label}")
        setattr(s, field, new_values)
    meshes = []
    for m in s.local_meshes:
        had = bool(m.bodies)
        m.bodies = [bodies[b] for b in m.bodies if b in bodies]
        if m.bodies or not had:
            meshes.append(m)
        else:
            lost.append(f"Lokales Netz „{m.name}“")
    s.local_meshes = meshes
    porous = {p.get("name") for p in getattr(new_geo, "porous", [])}
    s.porous = {**{k: v for k, v in base.porous.items() if k in porous},
                **{k: v for k, v in s.porous.items() if k in porous}}
    for name in [n for n in s.porous_media if n not in porous]:
        lost.append(f"Poröses Medium „{name}“")
        del s.porous_media[name]
    for fan in [x for x in s.internal_fans if x.get("fluid") not in names]:
        lost.append(f"Innenlüfter „{fan.get('name', '?')}“")
        s.internal_fans.remove(fan)
    goals = [g for g in s.goals if g.fluid in names]
    if len(goals) < len(s.goals):
        lost.append(f"{len(s.goals) - len(goals)} Ziele")
    s.goals = goals
    return s, lost


__all__ = ["carry_setup", "body_map", "fluid_map"]
