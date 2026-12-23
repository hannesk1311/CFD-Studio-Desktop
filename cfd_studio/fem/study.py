"""Festigkeitsrechnung nach einem CFD-Lauf, wie sie die Oberfläche startet.

Einstellungen (Netzgröße, Ausschnitt, Werkstoffe, Verbindungen) → Netz der Bauteile →
Temperaturen aus dem Lauf → CalculiX → Kennwerte und Bilder.

Ablage im Lauf: ``<Lauf>/festigkeit/<Name>/`` mit ``einstellungen.json``, ``netz.npz``,
``festigkeit.inp/.frd``, ``festigkeit.json`` (Kennwerte) und ``bilder/*.png``.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from cfd_studio.fem.deck import FemCase
from cfd_studio.fem.materials import HAZ_WIDTH_MM, MECH_MATERIALS
from cfd_studio.fem.mesh import FemMesh
from cfd_studio.fem.workflow import FitSpec, build_connections, run_fem

FEM_DIR = "festigkeit"
SETTINGS_FILE = "einstellungen.json"
MESH_FILE = "netz.npz"
SUMMARY_FILE = "festigkeit.json"

# Art der Verbindung zwischen zwei berührenden Bauteilen
JOINTS = {
    "bonded": "fest verbunden (geklebt, gelötet, eingepresst)",
    "welded": "geschweißt (Alu: Wärmeeinflusszone mit Rp0,2 ≈ 65 MPa)",
    "contact": "Kontakt mit Reibung (gesteckt, aufliegend)",
    "fit": "Passung mit Spiel",
}

# Werkstoffschlüssel der CFD-Rechnung → Werkstoff der Festigkeitsrechnung
CFD_TO_MECH = {"gasket_graphite": "gasket", "gasket_fiber": "gasket", "gasket_mica": "gasket",
               "ceramic_fiber": "gasket",
               "gasket_mineral_wool": "gasket", "stainless_4404": "stainless", "stainless_4571": "stainless",
               "heat_4828": "stainless", "heat_4841": "stainless"}


@dataclass
class FemJoint:
    a: str
    b: str
    kind: str = "bonded"             # Schlüssel aus JOINTS
    clearance: float = 0.2           # mm, nur „fit“
    friction: float = 0.3            # μ, nur „contact“/„fit“ (0 = reibungsfrei)


@dataclass
class FemSettings:
    run: str                                         # Name des CFD-Laufs
    size_mm: float = 8.0                             # Elementgröße
    materials: dict = field(default_factory=dict)    # Bauteil → Schlüssel aus MECH_MATERIALS
    joints: list = field(default_factory=list)       # FemJoint (nur Abweichungen von „fest“)
    clip: list | None = None                         # Ausschnitt [Achse 0…2, von mm, bis mm] oder None
    refine: list | None = None                       # feiner [Achse 0…2, von mm, bis mm, Elementgröße mm] oder None
    t_ref: float = 20.0                              # °C, spannungsfreier Zustand (Montage)
    increments: int = 5                              # Laststufen (Kontakt braucht mehrere)
    threads: int = 4

    def to_dict(self) -> dict:
        d = asdict(self)
        d["joints"] = [asdict(j) if isinstance(j, FemJoint) else dict(j) for j in self.joints]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "FemSettings":
        d = dict(d)
        d["joints"] = [FemJoint(**j) for j in d.get("joints", [])]
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def fits(self) -> list[FitSpec]:
        out = []
        for j in self.joints:
            if j.kind == "fit":
                out.append(FitSpec(j.a, j.b, float(j.clearance), float(j.friction) or None))
            elif j.kind == "contact":
                out.append(FitSpec(j.a, j.b, None, float(j.friction) or None))
        return out

    def welds(self) -> list[tuple[str, str]]:
        """Geschweißte Paare (im Netz wie „fest“, zusätzlich Wärmeeinflusszone bei der Bewertung)."""
        return [(j.a, j.b) for j in self.joints if j.kind == "welded"]

    def describe(self) -> str:
        parts = [f"Elemente {self.size_mm:g} mm"]
        if self.clip:
            parts.append(f"Ausschnitt {'xyz'[int(self.clip[0])]} = {self.clip[1]:g} … {self.clip[2]:g} mm")
        if self.refine:
            parts.append(f"{self.refine[3]:g} mm bei {'xyz'[int(self.refine[0])]} = "
                         f"{self.refine[1]:g} … {self.refine[2]:g} mm")
        n = {k: sum(1 for j in self.joints if j.kind == k) for k in ("welded", "contact", "fit")}
        if n["welded"]:
            parts.append(f"{n['welded']} Schweißnaht/-nähte")
        if n["contact"]:
            parts.append(f"{n['contact']} Kontakt(e)")
        if n["fit"]:
            parts.append(f"{n['fit']} Passung(en)")
        return ", ".join(parts)


def mech_key(cfd_material: str) -> str:
    key = CFD_TO_MECH.get(cfd_material, cfd_material)
    return key if key in MECH_MATERIALS else "steel"


def suggest_size(bounds_m, n_bodies: int = 1, clip: list | None = None) -> float:
    """Elementgröße (mm) als Vorschlag: rund 1/60 der größten Abmessung des gerechneten Bereichs,
    gerundet auf 0,5 mm, zwischen 1 und 20 mm."""
    b = np.asarray(bounds_m, dtype=float) * 1000.0
    ext = b[3:] - b[:3]
    if clip:
        ext[int(clip[0])] = min(ext[int(clip[0])], abs(clip[2] - clip[1]))
    h = float(ext.max()) / 60.0
    return float(min(max(round(h * 2) / 2, 1.0), 20.0))


def save_mesh(mesh: FemMesh, path: Path, names: dict[str, str]) -> None:
    arrays = {"nodes": mesh.nodes}
    for b, el in mesh.elements.items():
        arrays[f"el_{b}"] = el
    meta = {"bodies": list(mesh.elements), "first": mesh.first_element, "names": names,
            "symmetry": list(mesh.symmetry) if mesh.symmetry else None}
    np.savez_compressed(path, meta=np.array(json.dumps(meta, ensure_ascii=False)), **arrays)


def load_mesh(path: Path) -> tuple[FemMesh, dict[str, str]]:
    with np.load(path) as z:
        meta = json.loads(str(z["meta"]))
        mesh = FemMesh(nodes=z["nodes"].copy(), symmetry=tuple(meta["symmetry"]) if meta["symmetry"] else None)
        for b in meta["bodies"]:
            mesh.elements[b] = z[f"el_{b}"].copy()
            mesh.first_element[b] = int(meta["first"][b])
    return mesh, meta["names"]


def new_work_dir(run_dir: Path) -> Path:
    base = Path(run_dir) / FEM_DIR
    name = time.strftime("fem-%Y%m%d-%H%M%S")
    work = base / name
    k = 2
    while work.exists():
        work = base / f"{name}-{k}"
        k += 1
    return work


def list_studies(run_dir: Path) -> list[Path]:
    """Fertige Festigkeitsrechnungen eines Laufs, älteste zuerst."""
    base = Path(run_dir) / FEM_DIR
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir() if (p / SUMMARY_FILE).exists())


def load_summary(work: Path) -> dict:
    return json.loads((Path(work) / SUMMARY_FILE).read_text(encoding="utf-8"))


def slab(axis: int, lo_mm: float, hi_mm: float) -> tuple[tuple, tuple]:
    """Quader (m) zwischen zwei Ebenen senkrecht zu ``axis``; in den anderen Richtungen unbegrenzt."""
    a, b = np.full(3, -1e3), np.full(3, 1e3)
    a[int(axis)], b[int(axis)] = min(lo_mm, hi_mm) / 1000.0, max(lo_mm, hi_mm) / 1000.0
    return tuple(a), tuple(b)


def _mesh_worker(q, step, size, select, symmetry, threads, clip, out, refine=None):
    """Eigener Prozess: gmsh ist nicht für den Betrieb neben der Grafik in einem Nebenfaden gebaut
    (Absturz „corrupted size“), und ein abgebrochenes Vernetzen lässt sich so sofort beenden."""
    try:
        from cfd_studio.fem.mesh import mesh_step

        mesh, names = mesh_step(Path(step), size, select, tuple(symmetry) if symmetry else None, threads=threads,
                                say=lambda s: q.put(("line", str(s))), clip=clip, refine=refine)
        save_mesh(mesh, Path(out), names)
        q.put(("done", mesh.straightened))
    except BaseException as exc:  # noqa: BLE001 – Fehlermeldung an die Oberfläche
        q.put(("error", f"{type(exc).__name__}: {exc}"))


def mesh_in_process(step: Path, size: float, select: list[dict], symmetry, threads: int, clip, out: Path,
                    say=print, cancelled: Callable[[], bool] | None = None,
                    refine: list | None = None) -> tuple[FemMesh, dict]:
    """Netz in einem eigenen Python-Prozess erzeugen (``size`` in m); Ergebnis über ``out`` (netz.npz).
    ``refine``: feinere Bereiche, je ``(min_xyz, max_xyz, Elementgröße)`` in m."""
    import multiprocessing as mp
    import queue as _queue

    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    proc = ctx.Process(target=_mesh_worker, args=(q, str(step), size, select, list(symmetry) if symmetry else None,
                                                  threads, clip, str(out), refine), daemon=True)
    proc.start()
    straightened = 0
    try:
        while True:
            if cancelled is not None and cancelled():
                proc.terminate()
                proc.join(5)
                from cfd_studio.solver.openfoam_manager import Cancelled

                raise Cancelled("Vernetzung abgebrochen")
            try:
                kind, value = q.get(timeout=0.3)
            except _queue.Empty:
                if not proc.is_alive():
                    code = proc.exitcode
                    hint = " – vermutlich zu wenig Arbeitsspeicher: größere Elemente oder Ausschnitt wählen" \
                        if code in (-9, 137, 3221225477, 3221226505) else ""
                    raise RuntimeError(f"Vernetzung unerwartet beendet (Code {code}){hint}") from None
                continue
            if kind == "line":
                say(value)
            elif kind == "error":
                raise RuntimeError("Vernetzung: " + str(value))
            else:
                straightened = int(value)
                break
    finally:
        if proc.is_alive():
            proc.join(5)
    mesh, names = load_mesh(Path(out))
    mesh.straightened = straightened
    return mesh, names


def run_study(step: Path, select: list[dict], symmetry, settings: FemSettings, work: Path, runner,
              temperatures: Callable[[FemMesh], tuple[np.ndarray, dict]], say=print,
              images: bool = True, mesher: Callable | None = None) -> dict:
    """Ganze Festigkeitsrechnung. ``select``: Bauteile (key, name, bounds in m) der Zerlegung,
    ``temperatures(mesh)`` liefert die Knotentemperaturen (°C). Rückgabe: Kennwerte (``festigkeit.json``)."""
    from cfd_studio.fem.materials import mech
    from cfd_studio.geometry.cht_geometry import stage_message

    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    (work / SETTINGS_FILE).write_text(json.dumps(settings.to_dict(), indent=1, ensure_ascii=False), encoding="utf-8", newline="\n")
    clip = slab(*settings.clip[:3]) if settings.clip else None
    refine = None
    if settings.refine and float(settings.refine[3]) < settings.size_mm:
        refine = [(*slab(*settings.refine[:3]), float(settings.refine[3]) / 1000.0)]
    say(stage_message(0.0, 0.3, 60.0, "Netz der Bauteile wird erzeugt"))
    if mesher is None:
        cancelled = getattr(getattr(runner, "_cancelled", None), "is_set", None)
        mesh, names = mesh_in_process(Path(step), settings.size_mm / 1000.0, select, symmetry, settings.threads,
                                      clip, work / MESH_FILE, say=say, cancelled=cancelled, refine=refine)
    else:
        mesh, names = mesher(settings.size_mm / 1000.0, clip)
    if mesh.straightened:
        say(f"Hinweis: {mesh.straightened} Elemente an dünnen Stellen mit geraden Kanten (gültig für CalculiX).")
    names = {b: next((s["name"] for s in select if s["key"] == b), names.get(b, b)) for b in mesh.elements}
    save_mesh(mesh, work / MESH_FILE, names)
    say(stage_message(0.3, 0.35, 10.0, "Temperaturen werden aus dem CFD-Lauf übernommen"))
    t, tinfo = temperatures(mesh)
    for b, v in tinfo.items():
        say(f"  {names.get(b, b)}: {v['t_min']:.0f} … {v['t_max']:.0f} °C")
    conns = build_connections(mesh, settings.fits())
    for c in conns:
        say(f"  Verbindung {names.get(c.slave, c.slave)} – {names.get(c.master, c.master)}: "
            + ("fest" if c.kind == "bonded" else "Passung" if c.clearance is not None else "Kontakt"))
    materials = {b: mech(settings.materials.get(b, "steel")) for b in mesh.elements}
    case = FemCase(mesh, materials, t, t_ref=settings.t_ref, connections=conns,
                   increments=settings.increments if any(c.kind == "contact" for c in conns) else 1)
    haz = None
    if settings.welds():
        from cfd_studio.fem.workflow import haz_nodes

        haz = haz_nodes(mesh, settings.welds(), materials)
        if haz.any():
            say(f"  Wärmeeinflusszone der Schweißnähte: {int(haz.sum())} Knoten (je {HAZ_WIDTH_MM:g} mm neben der Naht)")
    seconds = 2e-3 * mesh.n_nodes * (6.0 if any(c.kind == "contact" for c in conns) else 1.0)
    say(stage_message(0.35, 0.92, seconds, "CalculiX rechnet"))
    summary = run_fem(case, work, runner, say=say, threads=settings.threads, body_names=names,
                      progress=(0.35, 0.92), haz=haz)
    result = load_summary(work)
    result.update(settings=settings.to_dict(), names=names, t_ref=settings.t_ref,
                  temperatures=tinfo, straightened=mesh.straightened)
    (work / SUMMARY_FILE).write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n")
    if images:
        say(stage_message(0.92, 1.0, 20.0, "Ergebnisbilder werden gespeichert"))
        from cfd_studio.fem.images import save_images

        try:
            for p in save_images(work):
                say(f"Bild gespeichert: {p.name}")
        except Exception as exc:  # noqa: BLE001 – Rechnung ist fertig, Bilder sind Beiwerk
            say(f"Hinweis: Bilder konnten nicht gespeichert werden ({exc}).")
    del summary
    return result
