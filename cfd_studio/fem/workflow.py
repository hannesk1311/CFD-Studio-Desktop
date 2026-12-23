"""Festigkeitsrechnung nach der CFD: Netz → Temperaturen übernehmen → CalculiX → Auswertung.

``ccx`` läuft über dasselbe Backend wie OpenFOAM (unter Windows in WSL), Installation dort mit
``sudo apt-get install -y calculix-ccx``.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from cfd_studio.fem.deck import Connection, FemCase, write_deck
from cfd_studio.fem.materials import HAZ_WIDTH_MM, haz_material, mech, yield_at
from cfd_studio.fem.mesh import FemMesh
from cfd_studio.fem.results import body_results, read_frd, von_mises
from cfd_studio.fem.thermal import map_to_nodes, mirror_for_full_model, read_solid_field

CCX_INSTALL = "sudo apt-get install -y calculix-ccx"
JOB = "festigkeit"
HAZ_FILE = "wez.npy"                 # Knoten (0-basiert) in der Wärmeeinflusszone von Schweißnähten


class FemError(RuntimeError):
    pass


@dataclass
class FitSpec:
    """Passung zwischen zwei Bauteilen: Kontakt mit Spiel (mm, > 0) statt fester Verbindung."""
    a: str
    b: str
    clearance: float | None = None        # None = Spiel aus der Geometrie
    friction: float | None = None         # Reibwert μ; None = reibungsfrei


def touching_pairs(mesh: FemMesh, tol: float = 0.3) -> list[tuple[str, str, int]]:
    """Bauteilpaare mit gegenüberliegenden Flächen (Abstand ≤ ``tol`` mm): (a, b, Flächenzahl)."""
    from scipy.spatial import cKDTree

    bodies = list(mesh.elements)
    faces = {b: mesh.outer_faces(b) for b in bodies}
    centres = {b: mesh.face_centers(f) for b, f in faces.items()}
    trees = {b: cKDTree(mesh.nodes[mesh.body_nodes(b) - 1]) for b in bodies}
    boxes = {b: (mesh.nodes[mesh.body_nodes(b) - 1].min(0) - tol, mesh.nodes[mesh.body_nodes(b) - 1].max(0) + tol)
             for b in bodies}
    out = []
    for i, a in enumerate(bodies):
        for b in bodies[i + 1:]:
            lo = np.maximum(boxes[a][0], boxes[b][0])
            hi = np.minimum(boxes[a][1], boxes[b][1])
            if (lo > hi).any():
                continue
            small, big = (a, b) if len(faces[a]) <= len(faces[b]) else (b, a)
            d, _ = trees[big].query(centres[small], distance_upper_bound=tol + 5.0)
            edge = np.linalg.norm(mesh.nodes[faces[small][:, 2] - 1] - mesh.nodes[faces[small][:, 3] - 1], axis=1)
            n = int((d <= tol + 0.5 * edge).sum())
            if n:
                out.append((small, big, n))
    return out


def build_connections(mesh: FemMesh, fits: list[FitSpec], tol: float = 0.3) -> list[Connection]:
    """Berührende Teile fest verbinden; Paare aus ``fits`` als Kontakt mit Spiel."""
    fit_of = {frozenset((f.a, f.b)): f for f in fits}
    out = []
    for small, big, n in touching_pairs(mesh, tol + max([f.clearance or 0.0 for f in fits] or [0.0])):
        f = fit_of.get(frozenset((small, big)))
        if f is not None:
            out.append(Connection("contact", small, big, f.clearance, tol, f"Passung {small}–{big}", f.friction))
        else:
            out.append(Connection("bonded", small, big, None, tol, f"fest {small}–{big}"))
    return out


def haz_nodes(mesh: FemMesh, welds: list[tuple[str, str]], materials: dict, width: float = HAZ_WIDTH_MM,
               tol: float = 0.3) -> np.ndarray:
    """Knoten in der Wärmeeinflusszone geschweißter Verbindungen (bool je Knoten): alle Knoten
    beider Bauteile bis ``width`` (mm) von der Fügefläche – nur bei Werkstoffen, die dort
    Festigkeit verlieren (aushärtbares Aluminium)."""
    from scipy.spatial import cKDTree

    from cfd_studio.fem.deck import face_nodes, facing_faces

    mask = np.zeros(mesh.n_nodes, dtype=bool)
    for a, b in welds:
        if a not in mesh.elements or b not in mesh.elements:
            continue
        fa, fb = facing_faces(mesh, a, b, tol)
        if len(fa) == 0:
            continue
        seam = mesh.nodes[np.concatenate([face_nodes(mesh, fa), face_nodes(mesh, fb)]) - 1]
        tree = cKDTree(seam)
        for body in (a, b):
            if haz_material(materials[body]) is None:
                continue
            nodes = mesh.body_nodes(body)
            d, _ = tree.query(mesh.nodes[nodes - 1], distance_upper_bound=width)
            mask[nodes[np.isfinite(d)] - 1] = True
    return mask


def node_yield(mesh: FemMesh, materials: dict, temperatures: np.ndarray, haz: np.ndarray | None = None
               ) -> np.ndarray:
    """Dehngrenze je Knoten (MPa) bei der Knotentemperatur; in der Wärmeeinflusszone mit deren Werkstoff."""
    ry = np.zeros(mesh.n_nodes)
    for body in mesh.elements:
        nodes = mesh.body_nodes(body) - 1
        for m, sel in ((materials[body], np.ones(len(nodes), dtype=bool)),
                       (haz_material(materials[body]), haz[nodes] if haz is not None else None)):
            if m is None or sel is None or not sel.any():
                continue
            t = temperatures[nodes[sel]]
            grid = np.linspace(t.min(), t.max() + 1e-6, 64)
            ry[nodes[sel]] = np.interp(t, grid, [yield_at(m, x) for x in grid])
    return ry


def node_temperatures(mesh: FemMesh, run_dir: Path, body_region: dict[str, str],
                      cfd_symmetry=None, say=print) -> tuple[np.ndarray, dict]:
    """Temperaturen je Knoten aus dem CFD-Lauf; je Bauteil aus seinem Festkörperbereich."""
    t = np.full(mesh.n_nodes, np.nan)
    info = {}
    fields = {}
    for body in mesh.elements:
        region = body_region.get(body)
        if region is None:
            raise FemError(f"Bauteil {body} gehört zu keinem Festkörperbereich der CFD-Rechnung.")
        if region not in fields:
            f = read_solid_field(run_dir, region)
            if cfd_symmetry and not mesh.symmetry:
                f = mirror_for_full_model(f, cfd_symmetry)
            fields[region] = f
            say(f"Temperaturen {region} ({f.source}): {f.temperature.min():.1f} … {f.temperature.max():.1f} °C")
        nodes = mesh.body_nodes(body) - 1
        tb, dist = map_to_nodes(fields[region], mesh.nodes[nodes])
        t[nodes] = tb
        info[body] = {"region": region, "t_min": float(tb.min()), "t_max": float(tb.max()),
                      "max_distance_mm": float(dist.max())}
    if np.isnan(t).any():
        raise FemError("Nicht alle Knoten haben eine Temperatur bekommen.")
    return t, info


def ccx_error(log: str, returncode: int | None = None) -> str:
    errs = [ln.strip() for ln in log.splitlines() if "*ERROR" in ln]
    if not errs:
        if returncode in (-9, 137) or "Killed" in log:
            return ("CalculiX wurde vom Betriebssystem beendet – vermutlich reicht der Arbeitsspeicher nicht. "
                    "Abhilfe: gröberes Netz, kleineren Ausschnitt, weniger Kerne oder andere Programme "
                    "(auch eine zweite Rechnung) vorher schließen.")
        return "CalculiX hat ohne Ergebnis geendet (Rückgabewert %s)." % returncode
    msg = errs[-1]
    if "increment size smaller than minimum" in msg:
        return ("Die Kontaktrechnung konvergiert nicht (Laststufe zu klein). Abhilfe: Spiel prüfen, "
                "Netz feiner an der Passung oder mehr Laststufen.")
    if "nonpositive jacobian" in msg.lower():
        return "Netzfehler (verzerrte Elemente). Abhilfe: andere Elementgröße wählen."
    return "CalculiX-Fehler: " + msg.replace("*ERROR", "").strip()


@dataclass
class FemSummary:
    bodies: dict = field(default_factory=dict)       # Bauteil → Kennwerte
    fits: list = field(default_factory=list)         # Passungen: Spalt/Pressung
    n_nodes: int = 0
    n_elements: int = 0
    run: str = ""


class LoadProgress:
    """Liest die Ausgabe von CalculiX mit: zeigt Laststufen und Fehler an und meldet bei mehreren
    Laststufen (Kontakt) den erreichten Lastanteil samt geschätzter Restzeit als Stufenmeldung
    (``progress`` = Anteil von/bis des Fortschrittsbalkens; None = keine Stufenmeldungen)."""

    def __init__(self, progress: tuple[float, float] | None, say):
        import time

        self.progress, self.say, self.clock = progress, say, time.monotonic
        self.t0 = self.clock()
        self.done = 0.0              # bereits konvergierter Lastanteil

    def __call__(self, line: str) -> None:
        low = line.lower()
        if "*ERROR" in line or "divergence" in low or "attempt" in low:
            self.say(line.rstrip())
        if "sum of previous increments=" in low:
            done = _num(line)
            if done > self.done:
                self.done = done
                self.report()

    def report(self) -> None:
        from cfd_studio.geometry.cht_geometry import stage_message

        frac = min(max(self.done, 0.0), 1.0)
        elapsed = self.clock() - self.t0
        rest = elapsed / frac * (1.0 - frac) if frac > 0 else 0.0
        text = f"CalculiX rechnet – {frac * 100:.0f} % der Last aufgebracht"
        if rest > 0:
            text += f", noch etwa {_duration(rest)}"
        if self.progress:
            f0, f1 = self.progress
            self.say(stage_message(f0 + (f1 - f0) * frac, f1, max(rest, 1.0), text))
        else:
            self.say(text)


def _num(line: str) -> float:
    try:
        return float(line.split("=")[-1].strip())
    except ValueError:
        return 0.0


def _duration(seconds: float) -> str:
    m = int(round(seconds / 60.0))
    if m < 1:
        return "1 Minute"
    if m < 90:
        return f"{m} Minuten"
    return f"{m / 60:.1f} Stunden".replace(".", ",")


def coarse_fit(conn_info: dict) -> bool:
    """Passung, deren Netzfacetten stärker vom CAD-Maß abweichen als die Hälfte des Spiels/Übermaßes."""
    facet, c = conn_info.get("facet_error"), conn_info.get("clearance")
    return facet is not None and c is not None and facet > max(0.5 * abs(c), 0.005)


def run_fem(case: FemCase, work: Path, runner, say=print, threads: int = 4,
            body_names: dict[str, str] | None = None,
            progress: tuple[float, float] | None = None, haz: np.ndarray | None = None) -> FemSummary:
    """Eingabedatei schreiben, CalculiX starten, Ergebnis auswerten (``work``: Arbeitsordner)."""
    problem = getattr(getattr(runner, "backend", None), "ccx_problem", None)
    if problem is not None:                      # OpenFOAM direkt unter Windows: dort gibt es kein CalculiX
        raise FemError(problem())
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    info = write_deck(case, work / f"{JOB}.inp")
    for c in info["connections"]:
        if c["slave_faces"] == 0 or c["master_faces"] == 0:
            say(f"Hinweis: {c['name']}: keine gegenüberliegenden Flächen gefunden – Verbindung entfällt.")
        elif coarse_fit(c):
            say(f"Hinweis: {c['name']}: Netz an der Passung zu grob – die Netzflächen weichen um bis zu "
                f"{c['facet_error']:.3f} mm vom runden CAD-Maß ab, Spiel/Übermaß ist nur {abs(c['clearance']):.3f} mm. "
                "Die Pressung wäre vom Netz bestimmt: Netz an der Passung verfeinern (Netzverfeinerung).")
    say(f"CalculiX startet ({case.mesh.n_nodes} Knoten, {case.mesh.n_elements} Elemente, "
        f"{len(case.connections)} Verbindungen) …")
    frd = work / f"{JOB}.frd"
    frd.unlink(missing_ok=True)
    watch = LoadProgress(progress, say)
    res = runner.run_step(work, ["env", f"OMP_NUM_THREADS={threads}", "ccx", "-i", JOB], "ccx",
                          on_line=watch, check=False)
    log = res.log_path.read_text(encoding="utf-8", errors="replace") if res.log_path.exists() else ""
    if res.returncode == 127 or "ccx: command not found" in log or "No such file" in log and "ccx" in log:
        raise FemError(f"CalculiX (ccx) ist nicht installiert. In WSL/Linux installieren mit: {CCX_INSTALL}")
    if "Job finished" not in log or not frd.exists():
        raise FemError(ccx_error(log, res.returncode))
    result = read_frd(frd)
    mesh = case.mesh
    per_body = body_results(mesh, result, case.temperatures)
    summary = FemSummary(n_nodes=mesh.n_nodes, n_elements=mesh.n_elements, run=str(work))
    temps = case.temperatures if case.temperatures is not None else np.full(mesh.n_nodes, case.t_ref)
    if haz is not None and haz.any():
        np.save(work / HAZ_FILE, np.flatnonzero(haz))
    else:
        (work / HAZ_FILE).unlink(missing_ok=True)
    ry_nodes = node_yield(mesh, case.materials, temps, haz)
    vm = np.zeros(mesh.n_nodes)
    s = result.field("STRESS")
    if s is not None:
        vm[s.nodes - 1] = von_mises(s.values[:, :6])
    for b, r in per_body.items():
        m = case.materials[b]
        nodes = mesh.body_nodes(b) - 1
        # kleinste Sicherheit über alle Knoten (Dehngrenze bei der Temperatur dort ÷ Spannung dort) –
        # nicht nur an der Spannungsspitze: wärmere Stellen bzw. die Schweißzone können ungünstiger sein
        sf = ry_nodes[nodes] / np.maximum(vm[nodes], 1e-9)
        k = int(np.argmin(sf))
        d = asdict(r)
        d.update(name=(body_names or {}).get(b, b), material=m.name, yield_at_peak=yield_at(m, r.t_at_sigma_max),
                 safety=float(sf[k]) if vm[nodes].max() > 0 else float("inf"),
                 safety_at=[float(x) for x in mesh.nodes[nodes[k]]],
                 sigma_at_safety=float(vm[nodes[k]]), yield_at_safety=float(ry_nodes[nodes[k]]),
                 safety_in_haz=bool(haz is not None and haz[nodes[k]]),
                 haz_nodes=int(haz[nodes].sum()) if haz is not None else 0)
        summary.bodies[b] = d
    for c in case.connections:
        if c.kind == "contact":
            summary.fits.append(fit_pressure(case.mesh, result, c, work / f"{JOB}.inp"))
    (work / "festigkeit.json").write_text(json.dumps(asdict(summary), indent=1, ensure_ascii=False),
                                          encoding="utf-8", newline="\n")
    return summary


def fit_pressure(mesh: FemMesh, frd, conn: Connection, inp: Path | None = None) -> dict:
    """Fugenpressung an einer Passung aus den Spannungen der Slave-Seite: p = −n·σ·n an den
    Knoten der Passfläche (die Kontaktausgabe CPRESS von CalculiX ist bei Fläche-zu-Fläche-Kontakt
    mit quadratischen Tetraedern nicht verlässlich)."""
    from cfd_studio.fem.deck import FACE_MID, facing_faces, outward_normals

    from scipy.spatial import cKDTree

    fs, fm = facing_faces(mesh, conn.slave, conn.master, conn.tolerance + max(conn.clearance or 0.0, 0.0))
    out = {"name": conn.name, "slave": conn.slave, "master": conn.master, "clearance": conn.clearance,
           "closed": False, "pressure_mean": 0.0, "pressure_max": 0.0, "share_closed": 0.0,
           "gap_mean": None, "gap_min": None}
    s, u = frd.field("STRESS"), frd.field("DISP")
    if s is None or len(fs) == 0:
        return out
    # Spalt nach der Verformung je Slave-Fläche (zur nächsten Master-Fläche, entlang deren Normale):
    # nur wo er zu ist, ist die Normalspannung eine Fugenpressung – sonst stammt sie von anderen
    # Verbindungen des Bauteils.
    disp = np.zeros((mesh.n_nodes, 3))
    if u is not None:
        disp[u.nodes - 1] = u.values[:, :3]
    cs, cm = mesh.nodes[fs[:, 2:] - 1].mean(axis=1), mesh.nodes[fm[:, 2:] - 1].mean(axis=1)
    _, j = cKDTree(cm).query(cs)
    nm = outward_normals(mesh, fm)[j]
    # Das Spiel steckt nur in der Eingabedatei (verschobene Knoten), ``mesh`` hat die CAD-Lage:
    # Restspalt = Spiel + Relativverschiebung entlang der Master-Normale
    gap0 = conn.clearance if conn.clearance is not None else np.maximum(((cs - cm[j]) * nm).sum(axis=1), 0.0)
    rel = disp[fs[:, 2:] - 1].mean(axis=1) - disp[fm[j][:, 2:] - 1].mean(axis=1)
    gap = gap0 + (rel * nm).sum(axis=1)
    out.update(gap_mean=float(np.median(gap)), gap_min=float(gap.min()))
    stress = np.zeros((mesh.n_nodes, 6))
    stress[s.nodes - 1] = s.values[:, :6]
    nrm = outward_normals(mesh, fs)
    el = np.vstack([mesh.elements[b] for b in mesh.elements])
    mid_idx = np.array(FACE_MID)[fs[:, 1] - 1]                  # (faces, 3) Index der Mittelknoten
    mids = np.take_along_axis(el[fs[:, 0] - 1], mid_idx, axis=1)
    nodes = np.hstack([fs[:, 2:], mids]) - 1                     # je Fläche 3 Ecken + 3 Mittelknoten
    n = np.repeat(nrm[:, None, :], nodes.shape[1], axis=1)
    st = stress[nodes]                                       # (faces, k, 6)
    sn = (st[..., 0] * n[..., 0] ** 2 + st[..., 1] * n[..., 1] ** 2 + st[..., 2] * n[..., 2] ** 2
          + 2 * (st[..., 3] * n[..., 0] * n[..., 1] + st[..., 4] * n[..., 1] * n[..., 2]
                 + st[..., 5] * n[..., 2] * n[..., 0]))
    p_face = (-sn).mean(axis=1)                              # mittlere Pressung je Fläche
    area = 0.5 * np.linalg.norm(np.cross(mesh.nodes[fs[:, 3] - 1] - mesh.nodes[fs[:, 2] - 1],
                                         mesh.nodes[fs[:, 4] - 1] - mesh.nodes[fs[:, 2] - 1]), axis=1)
    closed = (p_face > 0.5) & (gap < 0.01)                   # MPa, mm
    p_face = np.where(closed, p_face, 0.0)
    share = float(area[closed].sum() / area.sum())
    out.update(closed=share > 0.1, share_closed=share,
               pressure_mean=float((p_face * area).sum() / area.sum()) if share > 0.1 else 0.0,
               pressure_max=float(np.percentile(p_face, 98)))
    return out


def materials_for(mesh: FemMesh, body_material: dict[str, str]) -> dict:
    return {b: mech(body_material.get(b, "steel")) for b in mesh.elements}
