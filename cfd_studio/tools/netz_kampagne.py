"""Netz-Testkampagne: viele Netzvarianten eines Baugruppen-Projekts vernetzen und alles protokollieren.

Aufruf (Projekt muss zerlegt sein, Setup mit Fluiden gespeichert):

    python -m cfd_studio.tools.netz_kampagne PROJEKT.cfdcht VARIANTEN.json ARBEITSORDNER [--bericht BERICHT.md]

``VARIANTEN.json``: Liste von Einstellungen, z. B.
``{"name": "g8_L2", "cell_size": 0.008, "surface_level": 2, "axial_stretch": 3.0, "fluid_level": null,
"layers": 0, "local_meshes": [], "n_processes": 2}``. Lokale Netze wie in der Projektdatei
(``name, bodies, box, fluid_level, solid_level, surface_level, gap_cells, gap_max_level``).

Mehrere Varianten laufen gleichzeitig, solange der freie Arbeitsspeicher reicht (Schätzung aus der
Zellzahl). Ergebnisse stehen in ``ARBEITSORDNER/kampagne.json`` (fortsetzbar: erledigte Varianten werden
übersprungen) und als Markdown-Bericht. Je Variante: Status, Fehlermeldung samt Protokollende, Zellen je
Bereich, fehlende Öffnungen, Netzqualität, Zeit, Spitzenspeicher.
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

GB_PER_MILLION_CELLS = 1.8       # grobe Schätzung des Spitzenspeichers beim Vernetzen
GB_BASE = 1.5
RESERVE_GB = 2.0                 # so viel soll frei bleiben


def mem_available_gb() -> float:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1e6
    except OSError:
        pass
    return 4.0


def _setup_for(project, spec: dict):
    from cfd_studio.solver.cht_case import ChtLocalMesh, ChtSetup

    st = ChtSetup.from_dict(project.setup)
    st.cell_size = float(spec["cell_size"])
    st.surface_level = int(spec.get("surface_level", 1))
    st.axial_stretch = float(spec.get("axial_stretch", 1.0))
    st.fluid_level = spec.get("fluid_level")
    st.layers = int(spec.get("layers", 0))
    st.body_levels = dict(spec.get("body_levels") or {})
    st.local_meshes = [ChtLocalMesh(**m) for m in spec.get("local_meshes") or []]
    return st


def estimate_gb(project, geo, spec: dict) -> float:
    from cfd_studio.core.cht_workflow import estimate_cells_geometry

    cells = estimate_cells_geometry(geo, _setup_for(project, spec)) or 1e6
    return GB_BASE + GB_PER_MILLION_CELLS * cells / 1e6


def run_one(project_file: str, spec_file: str, out_file: str, work: str) -> None:
    """Eine Variante vernetzen (läuft in eigenem Prozess); schreibt ``out_file``."""
    import cfd_studio.geometry.cht_geometry as cg
    from cfd_studio.core import cht_project as cp
    from cfd_studio.core.cht_workflow import estimate_cells_geometry, missing_openings, mesh_info, run_mesh
    from cfd_studio.solver.openfoam_manager import CaseRunner, detect_local_backend

    spec = json.loads(Path(spec_file).read_text(encoding="utf-8"))
    res: dict = {"name": spec["name"], "spec": spec, "ok": False, "start": time.strftime("%Y-%m-%d %H:%M:%S")}
    t0 = time.time()
    mesh_dir = Path(work) / "netz" / spec["name"]
    warnings: list[str] = []
    try:
        p = cp.load(Path(project_file))
        geo = cg.ChtGeometry.load(p.geometry_dir())
        st = _setup_for(p, spec)
        res["geschaetzte_zellen"] = int(estimate_cells_geometry(geo, st) or 0)
        n = int(spec.get("n_processes", 2))
        cells = run_mesh(geo, p.geometry_dir(), st, mesh_dir, CaseRunner(detect_local_backend()),
                         lambda l: warnings.append(l.strip()[:300]) if "Warnung" in l else None, n_processes=n)
        res["zellen"] = cells
        res["summe"] = sum(cells.values())
        res["fehlende_oeffnungen"] = missing_openings(mesh_dir, st)
        info = mesh_info(mesh_dir) or {}
        res["qualitaet"] = info.get("quality")
        res["inseln"] = [{"bauteil": i.get("body"), "zellen": i.get("cells")} for i in info.get("islands") or []]
        res["fehlende_bereiche"] = info.get("missing") or []
        res["ok"] = not res["fehlende_oeffnungen"]
    except BaseException as exc:  # noqa: BLE001 – jeder Fehler gehört ins Protokoll
        res["fehler"] = f"{type(exc).__name__}: {str(exc)[:1500]}"
        res["traceback"] = traceback.format_exc()[-1800:]
        log = mesh_dir / "log.snappyHexMesh"
        if log.exists():
            res["snappy_ende"] = "\n".join(log.read_text(errors="replace").splitlines()[-25:])
    res["warnungen"] = warnings[-12:]
    res["minuten"] = round((time.time() - t0) / 60, 1)
    res["spitzenspeicher_gb"] = round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1e6, 1)
    res["ende"] = time.strftime("%Y-%m-%d %H:%M:%S")
    logs = Path(work) / "protokolle"
    logs.mkdir(parents=True, exist_ok=True)
    for name in ("log.snappyHexMesh", "log.splitMeshRegions"):          # Protokolle für die Fehlersuche behalten
        f = mesh_dir / name
        if f.exists():
            shutil.copy2(f, logs / f"{spec['name']}.{name.split('.', 1)[1]}.log")
    Path(out_file).write_text(json.dumps(res, indent=1, ensure_ascii=False, default=str), encoding="utf-8", newline="\n")
    shutil.rmtree(mesh_dir, ignore_errors=True)            # Netze sind groß: nur Protokolle und Ergebnis bleiben


def _fmt_quality(q) -> str:
    if not q:
        return ""
    out = []
    for reg, v in q.items():
        sk = v.get("max_skewness") if isinstance(v, dict) else None
        if sk is not None:
            out.append(f"{reg} Schiefe {sk:.1f}")
    return ", ".join(out)


def write_report(results: dict, queue_left: list[str], path: Path, titel: str) -> None:
    rows = sorted(results.values(), key=lambda r: r.get("start", ""))
    ok = [r for r in rows if r.get("ok")]
    lines = [f"# {titel}", "", f"Stand: {time.strftime('%Y-%m-%d %H:%M')} – {len(rows)} Varianten erledigt, "
             f"davon {len(ok)} ohne Fehler; noch offen: {len(queue_left)}.", "",
             "| Variante | Grundzelle / Stufe / Streckung | Ergebnis | Zellen (je Bereich) | Zeit | RAM | Hinweis |",
             "|---|---|---|---|---|---|---|"]
    for r in rows:
        s = r["spec"]
        cfg = (f"{float(s['cell_size']) * 1000:g} mm / {s.get('surface_level', 1)} / {s.get('axial_stretch', 1):g}"
               + (f" / Fluid {s['fluid_level']}" if s.get("fluid_level") else "")
               + (f" / {len(s['local_meshes'])} lok. Netz(e)" if s.get("local_meshes") else ""))
        if r.get("ok"):
            status = "OK"
        elif r.get("fehler"):
            status = "Fehler"
        else:
            status = "Öffnung fehlt"
        cells = ", ".join(f"{k} {v:,}".replace(",", ".") for k, v in (r.get("zellen") or {}).items())
        note = "; ".join(r.get("fehlende_oeffnungen") or []) or (r.get("fehler") or "")[:90]
        lines.append(f"| {r['name']} | {cfg} | {status} | {cells} | {r.get('minuten', '')} min | "
                     f"{r.get('spitzenspeicher_gb', '')} GB | {note[:140].replace('|', '/')} |")
    bad = [r for r in rows if not r.get("ok")]
    if bad:
        lines += ["", "## Fehler im Detail", ""]
        for r in bad:
            lines += [f"### {r['name']}", ""]
            for m in r.get("fehlende_oeffnungen") or []:
                lines.append(f"- {m}")
            if r.get("fehler"):
                lines += ["", "```", r["fehler"], "```"]
            if r.get("snappy_ende"):
                lines += ["", "Ende des snappyHexMesh-Protokolls:", "", "```", r["snappy_ende"], "```"]
            lines.append("")
    if queue_left:
        lines += ["", "## Noch offen", "", ", ".join(queue_left)]
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("projekt")
    ap.add_argument("varianten")
    ap.add_argument("arbeitsordner")
    ap.add_argument("--bericht", default=None)
    ap.add_argument("--titel", default="Netz-Testkampagne")
    ap.add_argument("--parallel", type=int, default=2, help="höchstens so viele Varianten gleichzeitig")
    ap.add_argument("--einzeln", nargs=3, metavar=("SPEC", "AUS", "ARBEIT"), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.einzeln:
        run_one(a.projekt, a.einzeln[0], a.einzeln[1], a.einzeln[2])
        return 0
    import cfd_studio.geometry.cht_geometry as cg
    from cfd_studio.core import cht_project as cp

    work = Path(a.arbeitsordner)
    (work / "spec").mkdir(parents=True, exist_ok=True)
    (work / "ergebnis").mkdir(exist_ok=True)
    variants = json.loads(Path(a.varianten).read_text(encoding="utf-8"))
    proj = cp.load(Path(a.projekt))
    geo = cg.ChtGeometry.load(proj.geometry_dir())
    results: dict = {}
    for f in (work / "ergebnis").glob("*.json"):
        r = json.loads(f.read_text(encoding="utf-8"))
        results[r["name"]] = r
    report = Path(a.bericht) if a.bericht else work / "bericht.md"
    queue = [v for v in variants if v["name"] not in results]
    running: dict[str, tuple[subprocess.Popen, float]] = {}
    print(f"{len(queue)} Varianten offen, {len(results)} schon erledigt", flush=True)
    while queue or running:
        for name in list(running):                       # fertige einsammeln
            proc, _ = running[name]
            if proc.poll() is not None:
                running.pop(name)
                f = work / "ergebnis" / f"{name}.json"
                if f.exists():
                    results[name] = json.loads(f.read_text(encoding="utf-8"))
                else:                                     # Prozess abgestürzt/beendet, ohne zu schreiben
                    results[name] = {"name": name, "spec": next(v for v in variants if v["name"] == name),
                                     "ok": False, "start": time.strftime("%Y-%m-%d %H:%M:%S"),
                                     "fehler": f"Prozess ohne Ergebnis beendet (Code {proc.returncode}) – "
                                               "vermutlich vom System wegen Speichermangel beendet"}
                    f.write_text(json.dumps(results[name], indent=1, ensure_ascii=False), encoding="utf-8", newline="\n")
                r = results[name]
                print(f"{time.strftime('%H:%M:%S')} {name}: {'OK' if r.get('ok') else 'FEHLER/offen'} "
                      f"({r.get('minuten', '?')} min)", flush=True)
                write_report(results, [v["name"] for v in queue], report, a.titel)
        # nächste Variante starten, wenn Platz und Speicher da sind
        if queue and len(running) < a.parallel:
            v = queue[0]
            need = estimate_gb(proj, geo, v)
            free = mem_available_gb() - RESERVE_GB
            others = sum(est for _, est in running.values())
            if need <= free - 0.0 or (not running and need <= mem_available_gb()):
                queue.pop(0)
                spec = work / "spec" / f"{v['name']}.json"
                spec.write_text(json.dumps(v, ensure_ascii=False), encoding="utf-8", newline="\n")
                out = work / "ergebnis" / f"{v['name']}.json"
                proc = subprocess.Popen([sys.executable, "-m", "cfd_studio.tools.netz_kampagne", a.projekt,
                                         "-", "-", "--einzeln", str(spec), str(out), str(work)],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                running[v["name"]] = (proc, need)
                print(f"{time.strftime('%H:%M:%S')} gestartet: {v['name']} (Schätzung {need:.1f} GB, frei {free:.1f} GB)",
                      flush=True)
                continue
            if not running and need > mem_available_gb():            # passt nie: protokollieren und überspringen
                queue.pop(0)
                r = {"name": v["name"], "spec": v, "ok": False, "start": time.strftime("%Y-%m-%d %H:%M:%S"),
                     "fehler": f"übersprungen: geschätzt {need:.1f} GB Arbeitsspeicher, verfügbar {mem_available_gb():.1f} GB"}
                results[v["name"]] = r
                (work / "ergebnis" / f"{v['name']}.json").write_text(
                    json.dumps(r, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n")
                write_report(results, [x["name"] for x in queue], report, a.titel)
                continue
        time.sleep(15)
    write_report(results, [], report, a.titel)
    print("Kampagne beendet", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
