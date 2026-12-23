"""CalculiX-Eingabedatei (``.inp``) für thermische Spannungen.

Einheiten: mm, N, MPa, °C. Bezugstemperatur (spannungsfrei) ``t_ref`` – üblich 20 °C (Montage).

* Bauteile: C3D10, je Bauteil ein Werkstoff.
* Verbindungen: ``bonded`` (fest verbunden, ``*TIE``) oder ``contact`` (Kontakt ohne Reibung,
  Fläche-zu-Fläche mit Strafverfahren). Ein vorgegebenes Spiel wird ins Netz eingearbeitet
  (Knoten der Passfläche verschoben) – ``*CLEARANCE`` rechnete im Test falsch.
* Lagerung: Symmetrieebene beim Halbmodell, feste Knoten, und weiche Federn gegen Starrkörper-
  bewegung (frei gelagerte Teile, Teile nur über Kontakt gehalten). Die Federn sind so weich,
  dass sie die Spannungen nicht merklich verändern.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from cfd_studio.fem.materials import MechMaterial
from cfd_studio.fem.mesh import FemMesh


CONTACT_STIFFNESS = 5.0      # Kontakt-Federsteife in E je mm
CONTACT_RESIDUAL = 0.02      # zulässige Restkraft (Anteil) bei Kontaktrechnungen


@dataclass
class Connection:
    kind: str                       # "bonded" | "contact"
    slave: str                      # Bauteil (meist das kleinere / feiner vernetzte)
    master: str
    clearance: float | None = None  # mm, nur Kontakt: Spiel (> 0) bzw. Überdeckung (< 0); None = Geometrie
    tolerance: float = 0.5          # mm, Suchabstand für gegenüberliegende Flächen
    name: str = ""
    friction: float | None = None   # Reibwert μ (nur Kontakt); None = reibungsfrei


@dataclass
class Support:
    """Feste Lagerung von Knoten in einzelnen Richtungen (1 = x, 2 = y, 3 = z)."""
    nodes: np.ndarray
    dofs: tuple[int, ...] = (1, 2, 3)
    name: str = "LAGER"


@dataclass
class FemCase:
    mesh: FemMesh
    materials: dict[str, MechMaterial]                    # Bauteil → Werkstoff
    temperatures: np.ndarray | None = None               # (N,) °C je Knoten; None = t_ref
    t_ref: float = 20.0
    connections: list[Connection] = field(default_factory=list)
    supports: list[Support] = field(default_factory=list)
    soft_springs: bool = True
    increments: int = 10                                 # Laststufen (Kontakt braucht mehrere)


def facing_faces(mesh: FemMesh, a: str, b: str, tol: float) -> tuple[np.ndarray, np.ndarray]:
    """Außenflächen von ``a`` und ``b``, die sich bis auf ``tol`` (mm) gegenüberliegen
    (Abstand klein *und* Normalen entgegengesetzt – Stirnflächen neben der Passung zählen nicht)."""
    from scipy.spatial import cKDTree

    fa, fb = mesh.outer_faces(a), mesh.outer_faces(b)
    if len(fa) == 0 or len(fb) == 0:
        return fa[:0], fb[:0]
    ca, cb = mesh.face_centers(fa), mesh.face_centers(fb)
    na, nb = outward_normals(mesh, fa), outward_normals(mesh, fb)

    def keep(c_own, n_own, f_own, c_oth, n_oth):
        size = np.linalg.norm(mesh.nodes[f_own[:, 2] - 1] - mesh.nodes[f_own[:, 3] - 1], axis=1)
        tree = cKDTree(c_oth)
        k = min(4, len(c_oth))
        d, idx = tree.query(c_own, k=k)
        if k == 1:
            d, idx = d[:, None], idx[:, None]
        ok = np.zeros(len(c_own), dtype=bool)
        for j in range(k):
            gap = np.abs(np.einsum("ij,ij->i", c_own - c_oth[idx[:, j]], n_oth[idx[:, j]]))
            opposite = np.einsum("ij,ij->i", n_own, n_oth[idx[:, j]]) < -0.7
            ok |= opposite & (gap <= tol + 1e-6) & (d[:, j] <= tol + 1.5 * size)
        return ok

    return fa[keep(ca, na, fa, cb, nb)], fb[keep(cb, nb, fb, ca, na)]


# Mittelknoten (Index im C3D10) der Flächen S1..S4
FACE_MID = ((4, 5, 6), (7, 8, 4), (8, 9, 5), (9, 7, 6))


def face_nodes(mesh: FemMesh, faces: np.ndarray) -> np.ndarray:
    """Alle Knoten (Ecken und Mittelknoten) der Elementflächen ``faces``."""
    out = [faces[:, 2:]]
    el = np.vstack([mesh.elements[b] for b in mesh.elements])          # Elemente in Nummernfolge
    for f in range(1, 5):
        sel = faces[:, 1] == f
        if sel.any():
            out.append(el[faces[sel, 0] - 1][:, list(FACE_MID[f - 1])])
    return np.unique(np.concatenate([o.ravel() for o in out]))


def outward_normals(mesh: FemMesh, faces: np.ndarray) -> np.ndarray:
    """Nach außen zeigende Einheitsnormalen der Elementflächen."""
    el = np.vstack([mesh.elements[b] for b in mesh.elements])
    p = mesh.nodes[faces[:, 2:] - 1]
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    corners = el[faces[:, 0] - 1][:, :4]
    opposite = np.array([[c for c in row if c not in tri][0] for row, tri in zip(corners, faces[:, 2:])])
    inward = mesh.nodes[opposite - 1] - p[:, 0]
    n[np.einsum("ij,ij->i", n, inward) > 0] *= -1.0
    return n / np.linalg.norm(n, axis=1, keepdims=True)


def apply_clearance(mesh: FemMesh, nodes: np.ndarray, slave_faces: np.ndarray, master_faces: np.ndarray,
                    clearance: float, max_gap: float = 0.3) -> tuple[np.ndarray, float, float]:
    """Spiel ins Netz einarbeiten: Knoten der Slave-Passfläche entlang der Normalen der Gegenfläche
    so verschieben, dass der Spalt ``clearance`` (mm; < 0 = Überdeckung) beträgt.

    CalculiX' ``*CLEARANCE`` lieferte im Test (Ring im Rohr) Zugkräfte über den offenen Spalt –
    mit echtem Spalt im Netz stimmt die Pressung mit Lamé überein. Knoten, deren Spalt zur nächsten
    Gegenfläche größer als ``max_gap`` ist, liegen nicht auf der Passfläche (Rand, Kante neben der
    Passung) und bleiben, wo sie sind – sonst wurden sie um Millimeter verschoben und kippten Elemente.
    Kippt trotzdem ein Element, wird die Verschiebung seiner Knoten zurückgenommen. Rückgabe: neue Knotenkoordinaten, mittlerer Spalt vorher und größte Verschiebung (mm)."""
    from scipy.spatial import cKDTree

    sn = face_nodes(mesh, slave_faces)
    cm = mesh.face_centers(master_faces)
    nm = outward_normals(mesh, master_faces)
    _, k = cKDTree(cm).query(nodes[sn - 1])
    gap = np.einsum("ij,ij->i", nodes[sn - 1] - cm[k], nm[k])         # > 0: Knoten außerhalb der Gegenfläche
    on_fit = np.abs(gap) <= max_gap + abs(clearance)
    sn, gap, k = sn[on_fit], gap[on_fit], k[on_fit]
    if len(sn) == 0:
        return nodes, 0.0, 0.0
    shift = (clearance - gap)[:, None] * nm[k]
    new = nodes.copy()
    new[sn - 1] += shift
    kept = _revert_flipped(mesh, nodes, new, sn - 1)
    if not kept.any():
        return nodes, 0.0, 0.0
    return new, float(gap[kept].mean()), float(np.abs(clearance - gap[kept]).max())


def facet_error(mesh: FemMesh, nodes: np.ndarray, slave_faces: np.ndarray, master_faces: np.ndarray,
                max_gap: float = 0.3) -> float:
    """Wie weit die Knoten der Slave-Passfläche (95 %) von den ebenen Gegenflächen abstehen, obwohl
    beide im CAD aufeinander liegen: Fehler der eckigen Annäherung gekrümmter Flächen (mm).

    CalculiX misst den Kontakt an diesen Facetten. Ist der Fehler größer als das Spiel oder Übermaß,
    bestimmt das Netz die Pressung, nicht die Passung – dann muss das Netz an der Passung feiner sein."""
    from scipy.spatial import cKDTree

    sn = face_nodes(mesh, slave_faces)
    cm = mesh.face_centers(master_faces)
    nm = outward_normals(mesh, master_faces)
    _, k = cKDTree(cm).query(nodes[sn - 1])
    gap = np.abs(np.einsum("ij,ij->i", nodes[sn - 1] - cm[k], nm[k]))
    gap = gap[gap <= max_gap]
    return float(np.percentile(gap, 95)) if len(gap) else 0.0


def _revert_flipped(mesh: FemMesh, old: np.ndarray, new: np.ndarray, moved: np.ndarray,
                    rounds: int = 8) -> np.ndarray:
    """Verschobene Knoten zurücksetzen, wenn ein Element durch die Verschiebung kippt.

    Ändert ``new`` an Ort und Stelle; Rückgabe: Maske über ``moved``, welche Knoten verschoben bleiben.
    An Kanten der Passfläche (Fase, Übergang zur Stirnfläche) kann die Verschiebung ein flaches
    Randelement umklappen – dort bleibt der Knoten lieber im CAD-Maß."""
    from .mesh import invalid_elements

    kept = np.ones(len(moved), bool)
    for _ in range(rounds):
        active = moved[kept]
        flipped: list[np.ndarray] = []
        for el in mesh.elements.values():
            sel = el[np.isin(el - 1, active).any(axis=1)]
            if len(sel):
                bad = invalid_elements(new, sel) & ~invalid_elements(old, sel)
                if bad.any():
                    flipped.append(sel[bad].ravel() - 1)
        if not flipped:
            break
        back = np.intersect1d(np.concatenate(flipped), active)
        new[back] = old[back]
        kept &= ~np.isin(moved, back)
    return kept


def _lines(values, per_line: int = 8) -> list[str]:
    vals = [str(v) for v in values]
    return [", ".join(vals[i:i + per_line]) for i in range(0, len(vals), per_line)]


def _surface(name: str, faces: np.ndarray) -> list[str]:
    return [f"*SURFACE, NAME={name}, TYPE=ELEMENT"] + [f"{int(e)}, S{int(f)}" for e, f in faces[:, :2]]


def _mat_key(m: MechMaterial) -> str:
    return "M_" + "".join(c if c.isalnum() else "_" for c in m.name)[:70]


def write_deck(case: FemCase, path: Path) -> dict:
    """Eingabedatei schreiben. Rückgabe: Infos (Flächenzahlen je Verbindung) zur Kontrolle."""
    mesh = case.mesh
    info: dict = {"connections": []}
    # Verbindungen: gegenüberliegende Flächen suchen, Spiel ins Netz einarbeiten
    pairs = []
    nodes = mesh.nodes
    for k, c in enumerate(case.connections, 1):
        fs, fm = facing_faces(mesh, c.slave, c.master, c.tolerance + max(c.clearance or 0.0, 0.0))
        entry = {"name": c.name or f"V{k}", "kind": c.kind, "slave_faces": len(fs), "master_faces": len(fm)}
        if c.kind == "contact" and c.clearance is not None and len(fs) and len(fm):
            facet = facet_error(mesh, nodes, fs, fm)
            nodes, gap0, moved = apply_clearance(mesh, nodes, fs, fm, c.clearance)
            entry.update(gap_cad=gap0, clearance=c.clearance, node_shift_max=moved, facet_error=facet)
        info["connections"].append(entry)
        pairs.append((k, c, fs, fm))
    if nodes is not mesh.nodes:
        # verschobene Passflächen-Knoten können einzelne Elemente verzerren → Kanten begradigen
        from cfd_studio.fem.mesh import straighten_invalid

        moved_mesh = FemMesh(nodes=nodes.copy(), elements=mesh.elements, first_element=mesh.first_element)
        info["straightened_after_clearance"] = straighten_invalid(moved_mesh)
        nodes = moved_mesh.nodes
    out: list[str] = ["*HEADING", "CFD Studio - thermische Spannungen (mm, N, MPa, C)"]
    out.append("*NODE, NSET=NALL")
    out += [f"{i}, {x:.6f}, {y:.6f}, {z:.6f}" for i, (x, y, z) in enumerate(nodes, 1)]
    for body, el in mesh.elements.items():
        first = mesh.first_element[body]
        out.append(f"*ELEMENT, TYPE=C3D10, ELSET=E_{body}")
        for k, row in enumerate(el):
            out.append(f"{first + k}, " + ", ".join(str(int(n)) for n in row))
    # Werkstoffe
    done: set[str] = set()
    for body in mesh.elements:
        m = case.materials[body]
        key = _mat_key(m)
        if key not in done:
            out += [f"*MATERIAL, NAME={key}", "*ELASTIC", f"{m.youngs:g}, {m.poisson:g}",
                    f"*EXPANSION, ZERO={case.t_ref:g}", f"{m.expansion:g}"]
            done.add(key)
        out.append(f"*SOLID SECTION, ELSET=E_{body}, MATERIAL={key}")
    contact = False
    for k, c, fs, fm in pairs:
        if len(fs) == 0 or len(fm) == 0:
            continue
        s, mname = f"S{k}_SLAVE", f"S{k}_MASTER"
        out += _surface(s, fs) + _surface(mname, fm)
        if c.kind == "bonded":
            # ADJUST=NO: Slave-Knoten nicht auf die Gegenfläche schieben – an kleinen Elementen (Ring
            # mit 2-mm-Kanten) kippte dabei ein Element um („nonpositive jacobian“); die Kopplung bleibt gleich
            out += [f"*TIE, NAME=TIE{k}, POSITION TOLERANCE={c.tolerance + 0.5:g}, ADJUST=NO", f"{s}, {mname}"]
        else:
            contact = True
            e = min(case.materials[c.slave].youngs, case.materials[c.master].youngs)
            # Federsteife 5·E je mm (CalculiX empfiehlt 5…50·E): weicher konvergiert deutlich besser,
            # die Durchdringung bleibt bei 50 MPa Pressung unter 2e-4 mm.
            out += [f"*SURFACE INTERACTION, NAME=I{k}", "*SURFACE BEHAVIOR, PRESSURE-OVERCLOSURE=LINEAR",
                    f"{CONTACT_STIFFNESS * e:g}, 0."]
            if c.friction:
                # Haftsteifigkeit ≈ 1/50 der Normalsteifigkeit (CalculiX-Empfehlung)
                out += ["*FRICTION", f"{c.friction:g}, {CONTACT_STIFFNESS * e / 50.0:g}"]
            out += [f"*CONTACT PAIR, INTERACTION=I{k}, TYPE=SURFACE TO SURFACE", f"{s}, {mname}"]
    # Lagerung
    for k, sup in enumerate(case.supports, 1):
        name = f"N_{sup.name}_{k}"
        out.append(f"*NSET, NSET={name}")
        out += _lines(np.asarray(sup.nodes, dtype=int))
    if case.soft_springs:
        out += _springs(case)
    plane = np.zeros(0, dtype=int)
    if mesh.symmetry:
        axis = "xyz".index(mesh.symmetry[0])
        plane = np.where(np.abs(mesh.nodes[:, axis]) < 1e-3)[0] + 1
        if len(plane):
            out.append("*NSET, NSET=N_SYMMETRIE")
            out += _lines(plane)
    out.append("*BOUNDARY")
    for k, sup in enumerate(case.supports, 1):
        for d in sup.dofs:
            out.append(f"N_{sup.name}_{k}, {d}, {d}")
    if len(plane):
        axis = "xyz".index(mesh.symmetry[0]) + 1
        out.append(f"N_SYMMETRIE, {axis}, {axis}")
    out += ["*INITIAL CONDITIONS, TYPE=TEMPERATURE", f"NALL, {case.t_ref:g}"]
    inc = max(1, case.increments if contact else 1)
    out += [f"*STEP, INC={max(100, 20 * inc)}", "*STATIC", f"{1.0 / inc:g}, 1.0, 1e-9, {1.0 / inc:g}"]
    if contact:
        # Konvergenz bei 2 % Restkraft statt 0,5 % – für Spannungen und Pressungen genau genug,
        # spart bei vielen Kontaktflächen einen Großteil der Iterationen (Kontaktstatus pendelt sonst).
        out += ["*CONTROLS, PARAMETERS=FIELD", f"{CONTACT_RESIDUAL:g}, 0.05"]
    out.append("*TEMPERATURE")
    temps = case.temperatures if case.temperatures is not None else np.full(mesh.n_nodes, case.t_ref)
    out += [f"{i}, {t:.3f}" for i, t in enumerate(temps, 1)]
    out += ["*NODE FILE, FREQUENCY=1000", "U, NT", "*EL FILE, FREQUENCY=1000", "S"]
    if contact:
        out += ["*CONTACT FILE, FREQUENCY=1000", "CDIS, CSTR"]
    out.append("*END STEP")
    Path(path).write_text("\n".join(out) + "\n", encoding="ascii", errors="replace", newline="\n")
    info["contact"] = contact
    return info


def _springs(case: FemCase) -> list[str]:
    """Weiche Federn (SPRING1) an wenigen Knoten je Bauteil gegen Starrkörperbewegung."""
    mesh = case.mesh
    eid = mesh.n_elements + 1
    lines: list[str] = []
    for body in mesh.elements:
        nodes = mesh.body_nodes(body)
        pick = nodes[np.linspace(0, len(nodes) - 1, min(24, len(nodes))).astype(int)]
        m = case.materials[body]
        ext = np.ptp(mesh.nodes[nodes - 1], axis=0).max()
        k = 1e-7 * m.youngs * max(ext, 1.0) / len(pick)      # Summe ≈ 1e-7·E·L: vernachlässigbar steif
        for dof in (1, 2, 3):
            lines.append(f"*ELEMENT, TYPE=SPRING1, ELSET=EF_{body}_{dof}")
            for n in pick:
                lines.append(f"{eid}, {int(n)}")
                eid += 1
            lines += [f"*SPRING, ELSET=EF_{body}_{dof}", f"{dof}", f"{k:g}"]
    return lines
