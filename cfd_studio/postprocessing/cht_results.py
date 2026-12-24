"""Auswertung gekoppelter Wärmetauscher-Rechnungen (Baugruppe mit Fluiden und Festkörpern).

Ergänzt die Zusammenfassung ``cht_ergebnis.json`` um abgeleitete Kennwerte, die
sich auch nachträglich aus den geschriebenen Feldern bestimmen lassen:

* Festkörper: volumengemittelte Temperatur, Minimum/Maximum mit Ort (Hotspot),
  Volumen und Masse.
* Wärmedurchgang: kA = Q / ΔT_log, Wärmedurchgangskoeffizient k bezogen auf die
  Wärmeübertragungsfläche jedes Fluids, Aufteilung der Widerstände
  (fluidseitige Wärmeübergänge und Rest = Wand/Rippen).
* Wärmekapazitätsströme, ε, NTU, Grädigkeiten (Temperaturabstände an den Enden).
* Hinweise: Siedegefahr an der Wand der Flüssigkeit, Bilanzfehler, nicht
  gekoppelte (adiabate) Flächen.
* Halbmodell: Werte für das ganze Bauteil (Wärmestrom und Massenströme × 2).

``result_rows`` liefert daraus Tabellenzeilen (Abschnitt, Größe, Wert, Bemerkung)
für die Oberfläche und den CSV-Export; ``compare_rows`` stellt mehrere Läufe
nebeneinander.
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np

from cfd_studio.solver import foam_io

KELVIN = 273.15


def _ok(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def porous_text(z: dict) -> tuple[str, str]:
    """(Wert, Vorgabe) eines porösen Teils für die Auswertung. Bei Messkurve oder d/f rechnet der Löser nicht
    mit dem Öffnungsverhältnis, ein ζ daraus wäre falsch."""
    if z.get("curve"):
        return "Messkurve Δp(v)", "Widerstand aus der Messkurve"
    if "d" in z or "f" in z:
        return f"d = {z.get('d', 0.0):g} 1/m², f = {z.get('f', 0.0):g} 1/m", "Darcy-Forchheimer-Beiwerte"
    return f"ζ = {z['zeta']:.2f}", f"Öffnungsverhältnis {z['open_ratio'] * 100:.0f} % (Lochplatte nach Idelchik)"


def saturation_temperature(p_abs: float) -> float:
    """Siedetemperatur von Wasser in °C bei ``p_abs`` Pa (Antoine, 1…374 °C, ±0,5 K)."""
    p_mmhg = max(p_abs, 650.0) / 133.322
    a, b, c = (8.07131, 1730.63, 233.426) if p_mmhg < 760.0 else (8.14019, 1810.94, 244.485)
    return b / (a - math.log10(p_mmhg)) - c


def lmtd(th_in: float, th_out: float, tc_in: float, tc_out: float) -> float | None:
    """Mittlere logarithmische Temperaturdifferenz für Gegenstrom."""
    d1, d2 = th_in - tc_out, th_out - tc_in
    if d1 <= 0 or d2 <= 0:
        return None
    return d1 if abs(d1 - d2) < 1e-9 * max(d1, 1.0) else (d1 - d2) / math.log(d1 / d2)


# --------------------------------------------------------------------------
# Festkörper aus den Feldern
# --------------------------------------------------------------------------

def _solid_paths(run_dir: Path, name: str, openfoam: bool) -> tuple[Path, Path] | None:
    """(polyMesh-Ordner, T-Datei) eines Festkörpers; None, wenn nicht vorhanden."""
    if openfoam:
        times = [t for t in foam_io.time_directories(run_dir) if t[0] > 0 and (t[1] / name / "T").exists()]
        if not times:
            return None
        return run_dir / "constant" / name / "polyMesh", times[-1][1] / name / "T"
    t = run_dir / name / "0" / "T"
    return (run_dir / name / "constant" / "polyMesh", t) if t.exists() else None


def solid_statistics(run_dir: Path, name: str, density: float | None = None,
                     openfoam: bool = False) -> dict | None:
    """Volumengemittelte Temperatur, Extremwerte mit Ort, Volumen (und Masse) eines Festkörpers."""
    paths = _solid_paths(Path(run_dir), name, openfoam)
    if paths is None:
        return None
    mesh_dir, t_file = paths
    try:
        mesh = foam_io._read_polymesh(mesh_dir)
        centres, volumes = foam_io.cell_geometry(mesh)
        t = np.asarray(foam_io.read_field(t_file).internal, dtype=float)
    except (OSError, ValueError, IndexError):
        return None
    if t.ndim == 0:
        t = np.full(len(volumes), float(t))
    if len(t) != len(volumes):
        return None
    if openfoam:
        t = t - KELVIN
    vol = float(volumes.sum())
    i_max, i_min = int(np.argmax(t)), int(np.argmin(t))
    out = {
        "volume": vol,
        "temperature_mean_volume": float(np.sum(t * volumes) / vol) if vol > 0 else float(t.mean()),
        "temperature_min": float(t[i_min]), "temperature_max": float(t[i_max]),
        "location_min": [float(x) for x in centres[i_min]], "location_max": [float(x) for x in centres[i_max]],
        # Streuung der Temperatur im Körper (volumengewichtete Standardabweichung)
        "temperature_std": float(np.sqrt(np.sum(volumes * (t - np.sum(t * volumes) / vol) ** 2) / vol)) if vol > 0
        else 0.0,
        "n_cells": int(len(t)),
    }
    if density:
        out["mass"] = density * vol
    return out


def body_cells(run_dir: Path, solid: str, bodies: list[str], centres: np.ndarray, geometry_dir: Path | None,
               geo=None) -> np.ndarray | None:
    """Bauteil (Index in ``bodies``) je Zelle eines Festkörperbereichs mit mehreren Bauteilen.

    Über die geschlossenen Bauteiloberflächen der Zerlegung (alle Patches „bodyN__…“);
    nicht eindeutig getroffene Zellen erhalten das Bauteil der nächsten zugeordneten Zelle.
    Ergebnis wird im Laufordner zwischengespeichert."""
    cache = Path(run_dir) / solid / "bauteile.npy"
    if cache.exists():
        ids = np.load(cache)
        if len(ids) == len(centres):
            return ids
    if geometry_dir is None or geo is None:
        return None
    try:
        import pyvista as pv
        from scipy.spatial import cKDTree

        from cfd_studio.geometry.cht_geometry import read_surface

        regions = read_surface(Path(geometry_dir) / geo.surface)
    except (ImportError, OSError):
        return None
    ids = np.full(len(centres), -1)
    for k, key in enumerate(bodies):
        tri = [t for n, t in regions.items() if key in n.split("__") and len(t)]
        if not tri:
            continue
        tri = np.concatenate(tri)
        pts = tri.reshape(-1, 3)
        faces = np.hstack([np.full((len(tri), 1), 3), np.arange(len(pts)).reshape(-1, 3)])
        surf = pv.PolyData(pts, faces).clean()
        lo, hi = pts.min(axis=0), pts.max(axis=0)
        cand = np.nonzero(np.all((centres >= lo) & (centres <= hi), axis=1) & (ids < 0))[0]
        if not len(cand):
            continue
        try:
            import warnings

            with warnings.catch_warnings():        # in neueren PyVista-Versionen „deprecated“, Ergebnis gleich
                warnings.simplefilter("ignore")
                sel = pv.PolyData(centres[cand]).select_enclosed_points(surf, tolerance=1e-6, check_surface=False)
            inside = np.asarray(sel.point_data["SelectedPoints"], dtype=bool)
        except Exception:  # noqa: BLE001 – Oberfläche nicht auswertbar: über die nächste Zuordnung
            continue
        ids[cand[inside]] = k
    known = ids >= 0
    if not known.any():
        return None
    if (~known).any():
        _, j = cKDTree(centres[known]).query(centres[~known])
        ids[~known] = ids[known][j]
    try:
        np.save(cache, ids)
    except OSError:
        pass
    return ids


def part_temperatures(run_dir: Path, summary: dict, geometry_dir: Path | None = None, geo=None) -> list[dict]:
    """Höchst-, Mittel- und Mindesttemperatur je einzelnem Bauteil mit Ort und Werkstoffgrenze."""
    from cfd_studio.solver.cht_case import MAX_SERVICE_TEMPERATURE, ChtSetup, material_label

    run_dir = Path(run_dir)
    openfoam = summary.get("solver") == "chtMultiRegionSimpleFoam"
    try:
        setup = ChtSetup.from_dict(summary["setup"])
    except (KeyError, TypeError, ValueError):
        return []
    names = summary.get("body_names") or ({b.key: b.name for b in geo.bodies} if geo is not None else {})
    out = []
    for s in setup.solids:
        r = _region_fields(run_dir, s.name, openfoam, ("T",))
        if r is None or "T" not in r[2]:
            continue
        centres, volumes, f = r
        t = f["T"]
        ids = np.zeros(len(t), dtype=int)
        if len(s.bodies) > 1:
            got = body_cells(run_dir, s.name, s.bodies, centres, geometry_dir, geo)
            if got is None:            # ohne Zuordnung: ganze Gruppe als ein Eintrag
                ids = None
            else:
                ids = got
        limit, why = MAX_SERVICE_TEMPERATURE.get(s.material, (None, ""))
        groups = ([(", ".join(names.get(b, b) for b in s.bodies), np.ones(len(t), bool))] if ids is None else
                  [(names.get(b, b), ids == k) for k, b in enumerate(s.bodies)])
        for name, m in groups:
            if not m.any():
                continue
            tt, vv, cc = t[m], volumes[m], centres[m]
            i = int(np.argmax(tt))
            out.append({"part": name, "region": s.name, "material": material_label(s.material),
                        "t_max": float(tt[i]), "t_mean": float(np.sum(tt * vv) / max(vv.sum(), 1e-30)),
                        "t_min": float(tt.min()), "location": [float(x) for x in cc[i]],
                        "limit": limit, "limit_note": why, "volume": float(vv.sum())})
    return sorted(out, key=lambda d: -d["t_max"])


def solid_temperature_samples(run_dir: Path, summary: dict, geometry_dir: Path | None = None, geo=None) -> list[dict]:
    """Temperaturen der Festkörper als Punktwolke: je Bereich Zellmittelpunkte (m), T (°C), Bauteil je Zelle.

    Jeder Eintrag: ``solid`` (Setup-Festkörper), ``centres`` (n×3, m), ``t`` (n), ``ids`` (n, Index in
    ``bodies``) und ``bodies`` (Bauteilnamen). Bereiche ohne Ergebnis fehlen in der Liste."""
    from cfd_studio.solver.cht_case import ChtSetup

    run_dir = Path(run_dir)
    openfoam = summary.get("solver") == "chtMultiRegionSimpleFoam"
    setup = ChtSetup.from_dict(summary["setup"])
    names = summary.get("body_names") or ({b.key: b.name for b in geo.bodies} if geo is not None else {})
    out = []
    for s in setup.solids:
        r = _region_fields(run_dir, s.name, openfoam, ("T",))
        if r is None or "T" not in r[2]:
            continue
        centres, _vol, f = r
        t = np.asarray(f["T"], dtype=float)
        ids = np.zeros(len(t), dtype=int)
        if len(s.bodies) > 1:
            got = body_cells(run_dir, s.name, s.bodies, centres, geometry_dir, geo)
            if got is not None:
                ids = got
        out.append({"solid": s, "centres": np.asarray(centres, dtype=float), "t": t, "ids": ids,
                    "bodies": [names.get(b, b) for b in s.bodies]})
    return out


def export_temperature_field(run_dir: Path, summary: dict, out_dir: Path, geometry_dir: Path | None = None,
                             geo=None, samples: list[dict] | None = None) -> list[Path]:
    """Festkörpertemperaturen für FEM-Programme (Wärmespannungen) exportieren.

    Je Festkörperbereich eine CSV-Punktwolke (Zellmittelpunkte x/y/z in mm, T in °C, Bauteil),
    wie sie z. B. ANSYS „External Data“ einschreibt, und eine VTU-Datei (ParaView, viele FEM-Präprozessoren).
    Koordinaten im Koordinatensystem der STEP-Datei. ``samples``: schon gelesene Punktwolken
    (``solid_temperature_samples``), sonst werden sie gelesen."""
    import csv

    run_dir, out_dir = Path(run_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    openfoam = summary.get("solver") == "chtMultiRegionSimpleFoam"
    if samples is None:
        samples = solid_temperature_samples(run_dir, summary, geometry_dir, geo)
    written = []
    for smp in samples:
        s, centres, t, ids, bodies = smp["solid"], smp["centres"], smp["t"], smp["ids"], smp["bodies"]
        path = out_dir / f"temperatur_{s.name}.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh, delimiter=";")
            w.writerow(["x [mm]", "y [mm]", "z [mm]", "T [°C]", "Bauteil"])
            for (x, y, z), tt, k in zip(centres * 1000.0, t, ids):
                w.writerow([f"{x:.3f}", f"{y:.3f}", f"{z:.3f}", f"{tt:.3f}", bodies[k]])
        written.append(path)
        if not openfoam:
            try:
                from cfd_studio.postprocessing import visualization as vis

                data = vis.load_solid_result(run_dir / s.name)
                grid = data.internal.copy()
                grid.cell_data["Bauteil"] = ids if len(ids) == grid.n_cells else np.zeros(grid.n_cells, int)
                grid.points = grid.points * 1000.0          # mm wie die CSV
                vtu = out_dir / f"temperatur_{s.name}.vtu"
                grid.save(str(vtu))
                written.append(vtu)
            except Exception:  # noqa: BLE001 – CSV reicht für den Export
                pass
    return written


def surface_parameters(run_dir: Path, summary: dict, geometry_dir: Path | None = None, geo=None) -> list[dict]:
    """Oberflächenparameter je Bauteil und Nachbar (Fluid, anderes Bauteil, Umgebung): Fläche, mittlere und
    höchste Wandtemperatur, Wärmestrom und Wärmestromdichte.

    Grundlage sind die Randflächen der Festkörperbereiche; an Fluid-Grenzflächen werden
    Wandtemperatur und Wärmestromdichte der nächstgelegenen Fluid-Wandfläche übernommen
    (Felder ``T`` und ``wallHeatFlux`` der Energierechnung, + = ins Fluid)."""
    from scipy.spatial import cKDTree

    from cfd_studio.solver.cht_case import ChtSetup

    run_dir = Path(run_dir)
    if summary.get("solver") == "chtMultiRegionSimpleFoam":
        return []
    setup = ChtSetup.from_dict(summary["setup"])
    names = summary.get("body_names") or ({b.key: b.name for b in geo.bodies} if geo is not None else {})
    fluid_names = [f.name for f in setup.fluids]
    # Fluid-Wandflächen: Mittelpunkte, Wandtemperatur, Wärmestromdichte
    fluid_walls = {}
    for fname in fluid_names:
        sub = run_dir / fname
        times = [t for t in foam_io.time_directories(sub) if (t[1] / "wallHeatFlux").exists()]
        if not times:
            continue
        try:
            mesh = foam_io._read_polymesh(sub / "constant" / "polyMesh")
            fc, fa = foam_io.face_geometry(mesh)
            start, n = foam_io.read_boundary(sub / "constant" / "polyMesh" / "boundary")["wall"]
            tdir = times[-1][1]
            tw = np.asarray(foam_io.read_field(tdir / "T").patch_value("wall"), dtype=float)
            qw = np.asarray(foam_io.read_field(tdir / "wallHeatFlux").patch_value("wall"), dtype=float)
        except (OSError, ValueError, KeyError, IndexError):
            continue
        if tw.ndim == 0:
            tw = np.full(n, float(tw))
        if qw.ndim == 0:
            qw = np.full(n, float(qw))
        c = fc[start:start + n]
        fluid_walls[fname] = (cKDTree(c), tw, qw)
    groups: dict[tuple[str, str], dict] = {}
    for s in setup.solids:
        sdir = run_dir / s.name
        t_file = sdir / "0" / "T"
        if not t_file.exists():
            continue
        try:
            mesh = foam_io._read_polymesh(sdir / "constant" / "polyMesh")
            fc, fa = foam_io.face_geometry(mesh)
            centres, _vol = foam_io.cell_geometry(mesh, (fc, fa))
            t = np.asarray(foam_io.read_field(t_file).internal, dtype=float)
            bnd = foam_io.read_boundary(sdir / "constant" / "polyMesh" / "boundary")
        except (OSError, ValueError, KeyError, IndexError):
            continue
        ids = np.zeros(len(t), dtype=int)
        if len(s.bodies) > 1:
            got = body_cells(run_dir, s.name, s.bodies, centres, geometry_dir, geo)
            if got is not None:
                ids = got
        for patch, (start, n) in bnd.items():
            if n == 0 or "symmetr" in patch.lower():
                continue
            sl = slice(start, start + n)
            area = np.linalg.norm(fa[sl], axis=1)
            own = mesh.owner[sl]
            t_face = t[own]
            q_face = np.zeros(n)
            if "_to_" in patch:
                partner = patch.split("_to_", 1)[1]
                if partner in fluid_walls:
                    tree, tw, qw = fluid_walls[partner]
                    d, j = tree.query(fc[sl])
                    t_face, q_face = tw[j], qw[j]            # Wandtemperatur fluidseitig, + ins Fluid
            elif patch.endswith("__aussen"):
                partner = "Umgebung (außen)"
            else:
                partner = patch.split("__")[-1] if "__" in patch else patch
            for k in np.unique(ids[own]):
                m = ids[own] == k
                key = (names.get(s.bodies[k], s.bodies[k]), partner)
                g = groups.setdefault(key, {"area": 0.0, "tA": 0.0, "t_max": -np.inf, "q": 0.0})
                a = area[m]
                g["area"] += float(a.sum())
                g["tA"] += float(np.sum(t_face[m] * a))
                g["t_max"] = max(g["t_max"], float(np.max(t_face[m])))
                g["q"] += float(np.sum(q_face[m] * a))
    key_name = {f.key: f.name for f in setup.fluids}
    out = []
    merged: dict[tuple[str, str], dict] = {}
    for (part, partner), g in groups.items():          # Bezeichnungen vereinheitlichen
        if partner in key_name:
            partner = f"{key_name[partner]} (Rand, ungekoppelt)"
        elif partner.startswith("fest_") or partner in {s.name for s in setup.solids}:
            partner = f"Festkörper {partner.removeprefix('fest_')}"
        elif partner not in fluid_walls and partner != "Umgebung (außen)" and not partner.startswith("Festkörper"):
            partner = f"Öffnung {partner}"
        m = merged.setdefault((part, partner), {"area": 0.0, "tA": 0.0, "t_max": -np.inf, "q": 0.0})
        m["area"] += g["area"]
        m["tA"] += g["tA"]
        m["t_max"] = max(m["t_max"], g["t_max"])
        m["q"] += g["q"]
    for (part, partner), g in merged.items():
        if g["area"] < 1e-4:                              # Kantenreste unter 1 cm² weglassen
            continue
        out.append({"part": part, "partner": partner, "area": g["area"], "t_mean": g["tA"] / g["area"],
                    "t_max": g["t_max"], "heat_flow": g["q"] if partner in fluid_walls else None,
                    "heat_flux": g["q"] / g["area"] if partner in fluid_walls else None})
    return sorted(out, key=lambda r: (r["part"], -(abs(r["heat_flow"]) if r["heat_flow"] is not None else 0)))


def fluid_extremes(run_dir: Path, summary: dict) -> list[dict]:
    """Höchste Temperatur je Fluid (Zelle) und an der fluidseitigen Wand mit Ort."""
    run_dir = Path(run_dir)
    openfoam = summary.get("solver") == "chtMultiRegionSimpleFoam"
    out = []
    for name, f in summary.get("fluids", {}).items():
        r = _region_fields(run_dir, name, openfoam, ("T",))
        if r is None or "T" not in r[2]:
            continue
        c, _, fl = r
        i = int(np.argmax(fl["T"]))
        out.append({"fluid": name, "kind": f.get("kind"), "t_max": float(fl["T"][i]), "location": [float(x) for x in c[i]],
                    "wall_max": f.get("wall_temperature_max"), "t_out": f.get("outlet_temperature")})
    return out


def wall_temperatures(run_dir: Path, name: str, openfoam: bool = False):
    """(Flächen m², Wandtemperaturen °C, Mittelpunkte) aller Wandflächen eines Fluids."""
    run_dir = Path(run_dir)
    if openfoam:
        mesh_dir = run_dir / "constant" / name / "polyMesh"
        times = [t for t in foam_io.time_directories(run_dir) if t[0] > 0 and (t[1] / name / "T").exists()]
        tfile = times[-1][1] / name / "T" if times else None
    else:
        mesh_dir = run_dir / name / "constant" / "polyMesh"
        times = [t for t in foam_io.time_directories(run_dir / name) if (t[1] / "T").exists()]
        tfile = times[-1][1] / "T" if times else None
    if tfile is None:
        return None
    try:
        mesh = foam_io._read_polymesh(mesh_dir)
        fc, fa = foam_io.face_geometry(mesh)
        bnd = foam_io.read_boundary(mesh_dir / "boundary")
        field = foam_io.read_field(tfile)
    except (OSError, ValueError, IndexError, KeyError):
        return None
    areas, temps, centres = [], [], []
    for patch, (start, n) in bnd.items():
        low = patch.lower()
        if n == 0 or "inlet" in low or "outlet" in low or "symmetr" in low:
            continue
        try:
            v = field.patch_value(patch)
        except (ValueError, KeyError, IndexError):
            continue
        v = np.asarray(v, dtype=float)
        if v.ndim == 0:
            v = np.full(n, float(v))
        if len(v) != n:
            continue
        areas.append(np.linalg.norm(fa[start:start + n], axis=1))
        temps.append(v - KELVIN if openfoam else v)
        centres.append(fc[start:start + n])
    if not areas:
        return None
    return np.concatenate(areas), np.concatenate(temps), np.concatenate(centres)


def transient_text(tr: dict) -> str:
    """Kurzbeschreibung eines Störfalls (HTML)."""
    if tr.get("profile"):
        crit = tr.get("critical") or {}
        parts = [f"<b>Lastprofil</b> ab {tr['source']} für {', '.join(tr['profile'])}, Dauer {tr['duration']:.0f} s."]
        if crit:
            parts.append(f"Größte Temperaturspreizung im Bauteil: {crit['spread']:.1f} K bei t = {crit['time']:.0f} s "
                         f"({crit['t_min']:.1f} … {crit['t_max']:.1f} °C); höchste Temperatur bei "
                         f"t = {crit['peak_time']:.0f} s. Dieser Zustand liegt als Festkörperergebnis im Lauf – "
                         "Festigkeitsrechnung (FEM) mit diesem Lauf nutzt ihn.")
        return "<br>".join(parts)
    parts = [f"<b>Störfall</b> ab {tr['source']}: {', '.join(tr['stopped'])} steht, Dauer {tr['duration']:.0f} s."]
    for name, b in (tr.get("boiling") or {}).items():
        if b["time"] is not None:
            parts.append(f"<font color='#b3261e'><b>{name} siedet nach {b['time']:.0f} s</b></font> "
                         f"(Siedetemperatur {b['t_sat']:.0f} °C beim Auslassdruck).")
        else:
            parts.append(f"{name}: kein Sieden in {tr['duration']:.0f} s – höchstens {b['t_max_end']:.1f} °C "
                         f"(Siedetemperatur {b['t_sat']:.0f} °C).")
    parts.append("Näherung: stehendes Fluid nur mit Wärmeleitung (ohne Auftrieb), übrige Strömungen unverändert.")
    return "<br>".join(parts)


def plot_transient(tr: dict, fig) -> None:
    """Höchste (durchgezogen) und mittlere (gestrichelt) Temperatur je Bereich über der Zeit."""
    hist = tr["history"]
    t = hist["time"]
    fig.clear()
    ax = fig.add_subplot(1, 1, 1)
    for k, (name, h) in enumerate((n, v) for n, v in hist.items() if n != "time"):
        line, = ax.plot(t, h["max"], "-", label=f"{name} max")
        ax.plot(t, h["mean"], "--", color=line.get_color(), alpha=0.7, label=f"{name} Mittel")
    for name, b in (tr.get("boiling") or {}).items():
        ax.axhline(b["t_sat"], color="#b3261e", ls=":", lw=1)
        ax.text(t[-1], b["t_sat"], f" Sieden {name}", color="#b3261e", va="bottom", ha="right", fontsize=8)
        if b["time"] is not None:
            ax.axvline(b["time"], color="#b3261e", ls=":", lw=1)
    ax.set_xlabel("Zeit [s]")
    ax.set_ylabel("Temperatur [°C]")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=7, ncol=2)
    fig.tight_layout()


YPLUS_BANDS = ((0.0, 1.0, "< 1"), (1.0, 5.0, "1 … 5"), (5.0, 30.0, "5 … 30"), (30.0, 300.0, "30 … 300"),
               (300.0, float("inf"), "> 300"))


def _of_wall_field(run_dir: Path, name: str, field: str):
    """Wandwerte eines von OpenFOAM geschriebenen Feldes (``yPlus``, ``wallHeatFlux``) je Wandfläche des
    Bereichs ``name`` im letzten Zeitordner: (Flächen m², Werte, Flächenmittelpunkte, Patchname je Fläche)
    oder None. Einlass/Auslass/Symmetrie und Patches ohne Wert (nur Nullen) bleiben außen vor."""
    rdir = Path(run_dir)
    mesh_dir = rdir / "constant" / name / "polyMesh"
    if not mesh_dir.exists():
        return None
    times = [t for t in foam_io.time_directories(rdir) if (t[1] / name / field).exists() and t[0] > 0]
    if not times:
        return None
    try:
        mesh = foam_io._read_polymesh(mesh_dir)
        fc, fa = foam_io.face_geometry(mesh)
        bnd = foam_io.read_boundary(mesh_dir / "boundary")
        fld = foam_io.read_field(times[-1][1] / name / field)
    except (OSError, ValueError, IndexError, KeyError):
        return None
    areas, vals, cs, names = [], [], [], []
    for patch, (start, n) in bnd.items():
        low = patch.lower()
        if n == 0 or "inlet" in low or "outlet" in low or "symmetr" in low:
            continue
        try:
            v = np.asarray(fld.patch_value(patch), dtype=float)
        except (ValueError, KeyError, IndexError):
            continue
        v = np.full(n, float(v)) if v.ndim == 0 else v
        if len(v) != n or not np.any(v):
            continue
        faces = np.arange(start, start + n)
        areas.append(np.linalg.norm(fa[faces], axis=1))
        vals.append(v)
        cs.append(fc[faces])
        names += [patch] * n
    if not areas:
        return None
    return np.concatenate(areas), np.concatenate(vals), np.concatenate(cs), np.array(names)


def of_wall_heat_flows(run_dir: Path, regions: list[str]) -> dict[str, dict[str, float]]:
    """Wärmestrom über die Wandflächen je Bereich und Patch [W] aus ``wallHeatFlux`` (Fläche × Dichte, + = ins
    Gebiet hinein, wie OpenFOAM es schreibt)."""
    out = {}
    for r in regions:
        data = _of_wall_field(run_dir, r, "wallHeatFlux")
        if data is None:
            continue
        area, q, _c, names = data
        out[r] = {str(p): float((area[names == p] * q[names == p]).sum()) for p in dict.fromkeys(names.tolist())}
    return out


def wall_yplus(run_dir: Path, name: str):
    """Dimensionsloser Wandabstand y⁺ = u_τ·y/ν je Wandfläche eines Fluids (eigener Löser).

    u_τ aus der Wandschubspannung der Strömungslösung: τ_w/ρ = (ν + ν_t,Wand)·|u_∥|/y
    (Spalding-Wandfunktion liefert ν_t,Wand für jeden y⁺-Bereich). Liefert
    (Flächen m², y⁺, Mittelpunkte, Patchname je Fläche) oder None."""
    import json

    of = _of_wall_field(run_dir, name, "yPlus")
    if of is not None:                                  # OpenFOAM-Lauf: y⁺ direkt aus dem Function Object
        return of
    fdir = Path(run_dir) / name
    try:
        setup = json.loads((fdir / "cfdstudio_setup.json").read_text(encoding="utf-8"))["setup"]
        fl = setup["fluid"]
        nu = float(fl["dynamic_viscosity"]) / float(fl["density"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    times = [t for t in foam_io.time_directories(fdir) if (t[1] / "U").exists() and t[0] > 0]
    if not times:
        return None
    tdir = times[-1][1]
    mesh_dir = fdir / "constant" / "polyMesh"
    try:
        mesh = foam_io._read_polymesh(mesh_dir)
        fc, fa = foam_io.face_geometry(mesh)
        centres, _ = foam_io.cell_geometry(mesh, (fc, fa))
        bnd = foam_io.read_boundary(mesh_dir / "boundary")
        u = np.asarray(foam_io.read_field(tdir / "U").internal, dtype=float)
        nut_f = foam_io.read_field(tdir / "nut") if (tdir / "nut").exists() else None
    except (OSError, ValueError, IndexError, KeyError):
        return None
    if u.ndim == 1:
        u = np.tile(u, (len(centres), 1))
    areas, yp, cs, names = [], [], [], []
    for patch, (start, n) in bnd.items():
        low = patch.lower()
        if n == 0 or "inlet" in low or "outlet" in low or "symmetr" in low:
            continue
        faces = np.arange(start, start + n)
        own = mesh.owner[faces]
        area = np.linalg.norm(fa[faces], axis=1)
        nrm = fa[faces] / np.maximum(area, 1e-300)[:, None]
        y = np.abs(np.einsum("ij,ij->i", centres[own] - fc[faces], nrm))
        up = u[own]
        upar = np.linalg.norm(up - np.einsum("ij,ij->i", up, nrm)[:, None] * nrm, axis=1)
        nut_w = np.zeros(n)
        if nut_f is not None:
            try:
                v = np.asarray(nut_f.patch_value(patch), dtype=float)
                nut_w = np.full(n, float(v)) if v.ndim == 0 else (v if len(v) == n else nut_w)
            except (ValueError, KeyError, IndexError):
                pass
        u_tau = np.sqrt(np.maximum((nu + nut_w) * upar / np.maximum(y, 1e-30), 0.0))
        areas.append(area)
        yp.append(u_tau * y / nu)
        cs.append(fc[faces])
        names += [patch] * n
    if not areas:
        return None
    return np.concatenate(areas), np.concatenate(yp), np.concatenate(cs), np.array(names)


def yplus_statistics(run_dir: Path, summary: dict) -> list[dict]:
    """y⁺-Kennwerte je Fluid: Minimum, flächengemittelt, Maximum, Flächenanteile je Bereich und
    eine Bewertung für den Wärmeübergang."""
    out = []
    for name in summary.get("fluids", {}):
        data = wall_yplus(run_dir, name)
        if data is None:
            continue
        area, yp, _c, _n = data
        tot = float(area.sum())
        if tot <= 0:
            continue
        shares = {label: float(area[(yp >= lo) & (yp < hi)].sum() / tot) for lo, hi, label in YPLUS_BANDS}
        mean = float((area * yp).sum() / tot)
        fine = shares["< 1"] + shares["1 … 5"]
        coarse = shares["30 … 300"] + shares["> 300"]
        if fine >= 0.7:
            rating = "aufgelöste Grenzschicht (y⁺ ≲ 5) – Wärmeübergang direkt berechnet"
        elif coarse >= 0.7:
            rating = "Wandfunktion (y⁺ ≳ 30) – Wärmeübergang über das Wandgesetz"
        else:
            rating = "Übergangsbereich 5 … 30 – mit Spalding-Wandfunktion zulässig, Grenzschichtzellen verbessern die Genauigkeit"
        out.append({"fluid": name, "min": float(yp.min()), "mean": mean, "max": float(yp.max()),
                    "area": tot, "shares": shares, "rating": rating})
    return out


def yplus_rows(stats: list[dict]) -> list[tuple[str, ...]]:
    """Tabellenzeilen: Fluid, min, Mittel, max, Anteile der y⁺-Bereiche, Bewertung."""
    rows = []
    for s in stats:
        rows.append((s["fluid"], f"{s['min']:.3g}", f"{s['mean']:.3g}", f"{s['max']:.3g}",
                     *(f"{s['shares'][label] * 100:.0f} %" for _lo, _hi, label in YPLUS_BANDS), s["rating"]))
    return rows


YPLUS_HEADER = ("Fluid", "y⁺ min", "y⁺ Mittel", "y⁺ max", *(f"Anteil {b[2]}" for b in YPLUS_BANDS), "Bewertung")


def dew_point_check(run_dir: Path, summary: dict) -> dict:
    """Taupunkt je Gas mit Brennstoffangabe und Wandfläche darunter (Kondensat)."""
    from cfd_studio.physics.combustion import flue_gas
    from cfd_studio.solver.cht_case import ChtSetup

    try:
        setup = ChtSetup.from_dict(summary["setup"])
    except (KeyError, TypeError, ValueError):
        return {}
    openfoam = summary.get("solver") == "chtMultiRegionSimpleFoam"
    out = {}
    for f in setup.fluids:
        if f.kind != "gas" or not f.fuel:
            continue
        try:
            g = flue_gas(f.fuel, f.air_ratio, f.p_outlet, f.water_fraction)
        except KeyError:
            continue
        d = {"fuel": f.fuel, "air_ratio": f.air_ratio, "x_h2o": g.x_h2o, "x_co2": g.x_co2, "x_o2": g.x_o2,
             "dew_point": g.dew_point, "acid_note": g.acid_dew_point_note}
        w = wall_temperatures(run_dir, f.name, openfoam)
        if w is not None:
            a, t, c = w
            below = t < g.dew_point
            d.update(wall_area=float(a.sum()), area_below=float(a[below].sum()),
                     fraction_below=float(a[below].sum() / max(a.sum(), 1e-30)), t_wall_min=float(t.min()),
                     location_min=[float(x) for x in c[int(np.argmin(t))]])
        fl = summary.get("fluids", {}).get(f.name, {})
        d["t_out"] = fl.get("outlet_temperature")
        out[f.name] = d
    return out


def _fluid_patch_area(run_dir: Path, name: str, openfoam: bool) -> float | None:
    """Fläche aller Wände eines Fluids (ohne Ein-, Auslass und Symmetrie)."""
    d = (run_dir / "constant" / name / "polyMesh") if openfoam else (run_dir / name / "constant" / "polyMesh")
    try:
        mesh = foam_io._read_polymesh(d)
        _, fa = foam_io.face_geometry(mesh)
        bnd = foam_io.read_boundary(d / "boundary")
    except (OSError, ValueError, IndexError, KeyError):
        return None
    area = 0.0
    for patch, (start, n) in bnd.items():
        low = patch.lower()
        if "inlet" in low or "outlet" in low or "symmetr" in low:
            continue
        area += float(np.linalg.norm(fa[start:start + n], axis=1).sum())
    return area


# --------------------------------------------------------------------------
# Kennwerte
# --------------------------------------------------------------------------

def evaluate(run_dir: Path, summary: dict, symmetry: bool = False) -> dict:
    """Abgeleitete Kennwerte eines Laufs (siehe Modulbeschreibung)."""
    from cfd_studio.solver.cht_case import ChtSetup, material_label

    run_dir = Path(run_dir)
    openfoam = summary.get("solver") == "chtMultiRegionSimpleFoam"
    setup = None
    try:
        setup = ChtSetup.from_dict(summary["setup"]) if summary.get("setup") else None
    except (KeyError, TypeError, ValueError):
        setup = None
    fluids = summary.get("fluids", {})
    factor = 2.0 if symmetry else 1.0
    out: dict = {"symmetry_factor": factor, "solids": {}, "fluids": {}, "notes": []}

    # Festkörper
    solid_names = list(summary.get("solids", {}))
    if setup is not None:
        solid_names = [s.name for s in setup.solids] or solid_names
    for name in solid_names:
        rho = None
        if setup is not None:
            for s in setup.solids:
                if s.name == name:
                    rho = s.props()[1]
        st = solid_statistics(run_dir, name, rho, openfoam)
        if st is None:
            st = dict(summary.get("solids", {}).get(name, {}))
        if st:
            st["material"] = summary.get("materials", {}).get(name, "")
            if setup is not None:
                for s in setup.solids:
                    if s.name == name:
                        st["conductivity"] = s.props()[0]
                        st["material"] = st["material"] or material_label(s.material)
            out["solids"][name] = st

    # Wärmeübertragungsfläche je Fluid: gekoppelte Grenzflächen, sonst alle Wände
    ifaces = summary.get("interfaces", [])
    for name, f in fluids.items():
        area = sum(i["area"] for i in ifaces if i["region_a"] == name and i["region_b"] not in fluids)
        if area <= 0:
            area = _fluid_patch_area(run_dir, name, openfoam) or 0.0
        cap = None
        dt = f.get("outlet_temperature", math.nan) - f.get("inlet_temperature", math.nan)
        if _ok(f.get("heat_flow")) and _ok(dt) and abs(dt) > 1e-9:
            cap = abs(f["heat_flow"] / dt)
        fo = {"area": area, "capacity_rate": cap}
        h = f.get("heat_transfer_coefficient")
        if _ok(h) and h > 0:
            fo["htc"] = h
        hs = [(i["htc_fluid"], i["area"]) for i in ifaces
              if i["region_a"] == name and _ok(i.get("htc_fluid"))]
        if hs:            # Wandfunktion: flächengemittelter Wärmeübergangskoeffizient
            fo["htc_wall_function"] = sum(h * a for h, a in hs) / max(sum(a for _, a in hs), 1e-30)
        if area > 0 and _ok(f.get("heat_flow")):
            fo["heat_flux_mean"] = abs(f["heat_flow"]) / area
        out["fluids"][name] = fo
        if f.get("kind") == "liquid" and _ok(f.get("wall_temperature_max")):
            p = P_ABS_DEFAULT
            if setup is not None:
                p = next((x.p_outlet for x in setup.fluids if x.name == name), p)
            t_sat = saturation_temperature(p)
            fo["saturation_temperature"] = t_sat
            if f["wall_temperature_max"] > t_sat - 5.0:
                out["notes"].append(
                    f"{name}: Wandtemperatur bis {f['wall_temperature_max']:.0f} °C – Siedetemperatur bei "
                    f"{p / 1e5:.2f} bar ist {t_sat:.0f} °C. Lokales Sieden möglich (wird nicht berechnet).")

    # Zwei Fluide: Wärmedurchgang
    hot, cold = summary.get("hot"), summary.get("cold")
    if (not hot or not cold) and len(fluids) == 2:
        hot, cold = sorted(fluids, key=lambda n: fluids[n]["inlet_temperature"], reverse=True)
    q = summary.get("heat_flow")
    if hot in fluids and cold in fluids and _ok(q):
        fh, fc = fluids[hot], fluids[cold]
        th_in, th_out = fh["inlet_temperature"], fh["outlet_temperature"]
        tc_in, tc_out = fc["inlet_temperature"], fc["outlet_temperature"]
        dtm = summary.get("lmtd") if _ok(summary.get("lmtd")) else lmtd(th_in, th_out, tc_in, tc_out)
        x = {"hot": hot, "cold": cold, "heat_flow": q, "heat_flow_full": q * factor,
             "approach_hot_end": th_in - tc_out, "approach_cold_end": th_out - tc_in,
             "max_temperature_difference": th_in - tc_in}
        caps = {n: out["fluids"][n]["capacity_rate"] for n in (hot, cold)}
        if all(_ok(c) for c in caps.values()):
            c_min, c_max = min(caps.values()), max(caps.values())
            x.update(c_min=c_min, c_max=c_max, capacity_ratio=c_min / c_max,
                     effectiveness=q / (c_min * (th_in - tc_in)) if th_in > tc_in else None,
                     q_max=c_min * (th_in - tc_in))
        if _ok(dtm) and dtm > 0:
            ka = q / dtm
            x.update(lmtd=dtm, kA=ka, kA_full=ka * factor)
            if _ok(x.get("c_min")):
                x["ntu"] = ka / x["c_min"]
            for side, n in (("hot", hot), ("cold", cold)):
                a = out["fluids"][n]["area"]
                if a > 0:
                    x[f"k_{side}"] = ka / a
            # Widerstände: 1/kA = 1/(h_h·A_h) + R_Wand + 1/(h_k·A_k)
            hh, hc = out["fluids"][hot].get("htc"), out["fluids"][cold].get("htc")
            ah, ac = out["fluids"][hot]["area"], out["fluids"][cold]["area"]
            if _ok(hh) and _ok(hc) and ah > 0 and ac > 0:
                r_tot = 1.0 / ka
                r_h, r_c = 1.0 / (hh * ah), 1.0 / (hc * ac)
                rf_h = (fh.get("fouling") or 0.0) / ah
                rf_c = (fc.get("fouling") or 0.0) / ac
                r_w = r_tot - r_h - r_c - rf_h - rf_c
                approx = r_w < 0
                if approx:     # Rippen: α aus mittlerer Wandtemperatur unterschätzt → Anteile auf die Summe skalieren
                    f = r_tot / (r_h + r_c + rf_h + rf_c)
                    r_h, r_c, rf_h, rf_c, r_w = r_h * f, r_c * f, rf_h * f, rf_c * f, 0.0
                x["resistances"] = {"hot": r_h, "cold": r_c, "wall": max(r_w, 0.0), "total": r_tot,
                                    "fouling_hot": rf_h, "fouling_cold": rf_c, "approx": approx}
        out["exchanger"] = x
    try:
        out["dew"] = dew_point_check(run_dir, summary)
    except Exception:  # noqa: BLE001 – Auswertung soll nie die Ergebnisanzeige verhindern
        out["dew"] = {}
    for name, dd in out["dew"].items():
        if dd.get("area_below", 0.0) > 0:
            out["notes"].append(
                f"{name}: {dd['fraction_below'] * 100:.0f} % der Wandfläche ({dd['area_below'] * 1e4:.0f} cm²) liegen "
                f"unter dem Taupunkt {dd['dew_point']:.0f} °C – dort bildet sich Kondensat (Korrosion, Ablauf "
                "vorsehen). "
                + ("Kondensationswärme und -menge sind gerechnet (Abschnitt „Kondensation“)."
                   if name in (summary.get("condensation") or {}) else
                   "Die Kondensationswärme ist nicht gerechnet: die tatsächliche Leistung ist höher – unter "
                   "„Rechensteuerung“ „Kondensation rechnen“ einschalten."))
        if _ok(dd.get("t_out")) and dd["t_out"] < dd["dew_point"]:
            out["notes"].append(f"{name}: Austrittstemperatur {dd['t_out']:.0f} °C unter dem Taupunkt – "
                                "Kondensat auch im Gasstrom.")
        if dd.get("acid_note"):
            out["notes"].append(f"{name}: {dd['acid_note']}")
    for fd in (summary.get("setup") or {}).get("fluids", []):          # Stofftabelle: Temperaturbereich
        tab, fl = fd.get("table"), (summary.get("fluids") or {}).get(fd.get("name"), {})
        if not tab:
            continue
        lo, hi = float(tab[0][0]), float(tab[-1][0])
        temps = [fl.get("inlet_temperature"), fl.get("outlet_temperature"), fl.get("wall_temperature_max")]
        bad = [t for t in temps if _ok(t) and not lo <= t <= hi]
        if bad:
            out["notes"].append(
                f"{fd['name']}: Temperatur {min(bad):.0f} … {max(bad):.0f} °C außerhalb der Stofftabelle "
                f"({lo:.0f} … {hi:.0f} °C) – dort gelten die Randwerte der Tabelle, die Stoffwerte sind nicht belastbar.")
    if _ok(summary.get("balance_error")) and summary["balance_error"] > 0.02:
        out["notes"].append(f"Energiebilanz nur auf {summary['balance_error'] * 100:.1f} % geschlossen – "
                            "feineres Netz oder mehr Iterationen.")
    with_bc = {t[6:] for w in (summary.get("setup") or {}).get("walls", []) for t in w.get("targets", [])
               if t.startswith("fluid:")}
    for name, a in (summary.get("unmatched_fluid_area") or {}).items():
        if name in with_bc:
            continue
        total = out["fluids"].get(name, {}).get("area", 0.0) + a
        if a > 0 and total > 0 and a / total > 0.02:
            out["notes"].append(f"{name}: {a * 1e4:.0f} cm² Wand ({a / total * 100:.0f} %) ohne Festkörper dahinter – "
                                "dort adiabat (kein Wärmeverlust nach außen).")
    for name, f in fluids.items():
        st = f.get("status")
        if st in ("diverged", "failed"):
            out["notes"].append(f"{name}: Strömungsrechnung {'divergiert' if st == 'diverged' else 'fehlgeschlagen'} – "
                                "Ergebnisse nur eingeschränkt verwertbar (Netz verfeinern oder Iterationen erhöhen).")
        elif st == "user_stopped":
            out["notes"].append(f"{name}: Rechnung vom Anwender beendet – Zwischenstand, Ergebnisse vorläufig. "
                                "Mit „Berechnung fortsetzen“ weiterrechnen.")
        elif st == "max_iterations":
            gv = (f.get("flow") or {}).get("goal_variation")
            out["notes"].append(
                f"{name}: Strömung nicht konvergiert – Iterationsgrenze erreicht"
                + (f", Druckverlust schwankt noch um {gv * 100:.1f} %" if _ok(gv) else "")
                + ". Abhilfe: Ergebnis → „Berechnung fortsetzen“.")
        if (f.get("flow") or {}).get("stabilized"):
            out["notes"].append(f"{name}: Die Strömung divergierte und wurde mit stabileren Einstellungen "
                                "(1. Ordnung) neu gerechnet – Druckverlust und Wärmeübergang etwas ungenauer.")
        # Gas mit großer Temperaturänderung: der CFD-Studio-Löser rechnet die Strömung mit konstanter Dichte
        ratio = density_ratio(f)
        if summary.get("solver") != "chtMultiRegionSimpleFoam" and ratio is not None and ratio > DENSITY_RATIO_NOTE:
            out["notes"].append(
                f"{name}: Die Dichte ändert sich zwischen Ein- und Austritt um den Faktor {ratio:.2f}. Der "
                "CFD-Studio-Löser rechnet die Strömung mit konstanter Dichte. Der Druckverlust wird deshalb mit "
                "dem Temperaturfeld nachkorrigiert (Zeile „Druckverlust mit ρ(T)“: Reibung je Zelle mit ρ₀/ρ, "
                "Druckrückgewinn durch das langsamer werdende Gas). "
                "Wärmestrom und Temperaturen sind davon kaum betroffen. Für einen "
                "verbindlichen Druckverlust unter „Rechensteuerung“ den OpenFOAM-Löser wählen.")
    return out


DENSITY_RATIO_NOTE = 1.25        # ab dieser Dichteänderung (ideales Gas: T_ein/T_aus in K) Hinweis zum Druckverlust


def density_ratio(f: dict) -> float | None:
    """Dichteverhältnis Aus-/Eintritt eines Gases (ideales Gas, gleicher Druck) bzw. umgekehrt beim Erwärmen;
    None bei Flüssigkeiten oder fehlenden Temperaturen."""
    if f.get("kind") != "gas" or not (_ok(f.get("inlet_temperature")) and _ok(f.get("outlet_temperature"))):
        return None
    a, b = f["inlet_temperature"] + 273.15, f["outlet_temperature"] + 273.15
    if a <= 0 or b <= 0:
        return None
    return max(a, b) / min(a, b)


P_ABS_DEFAULT = 101325.0


# --------------------------------------------------------------------------
# Tabellen
# --------------------------------------------------------------------------

def _w(q: float) -> str:
    return f"{q / 1000:.2f} kW" if abs(q) >= 10_000 else f"{q:.1f} W"


def _loc(p) -> str:
    return "bei x/y/z = " + " / ".join(f"{v * 1000:.0f}" for v in p) + " mm" if p else ""


def key_quantities(summary: dict) -> dict[str, float]:
    """Kenngrößen eines Laufs für Vergleiche (Netzstudie, Referenzwerte): Wärmestrom, T aus und Δp je
    Fluid, höchste Festkörpertemperatur."""
    q = {}
    if _ok(summary.get("heat_flow")):
        q["Wärmestrom [W]"] = abs(summary["heat_flow"])
    for n, f in summary.get("fluids", {}).items():
        if _ok(f.get("outlet_temperature")):
            q[f"{n}: T aus [°C]"] = float(f["outlet_temperature"])
        dp = f.get("pressure_drop_total")
        dp = dp if _ok(dp) else f.get("pressure_drop_static")
        vd = f.get("variable_density") or {}
        if _ok(vd.get("pressure_drop_static")):       # Gas mit ρ(T): statisch, vergleichbar mit OpenFOAM
            dp = vd["pressure_drop_static"]
        if _ok(dp):
            q[f"{n}: Δp [Pa]"] = float(dp)
    t_max = [s.get("temperature_max") for s in summary.get("solids", {}).values() if _ok(s.get("temperature_max"))]
    if t_max:
        q["Festkörper T max [°C]"] = float(max(t_max))
    return q


EXTENSIVE = ("Wärmestrom",)              # beim Halbmodell zu verdoppeln, wenn die Referenz das ganze Bauteil meint


def reference_rows(summary: dict, reference: dict, half: bool) -> list[tuple[str, str, str]]:
    """(Größe, „Rechnung / Referenz“, Abweichung) für alle Größen mit Referenzwert. Temperaturen werden
    als Differenz in K bewertet, sonst relativ."""
    vals = key_quantities(summary)
    out = []
    for name, ref in (reference.get("values") or {}).items():
        if name not in vals or not _ok(ref):
            continue
        v = vals[name] * (2.0 if half and reference.get("whole") and name.startswith(EXTENSIVE) else 1.0)
        if "°C" in name:
            dev = f"{v - ref:+.1f} K"
        else:
            dev = f"{(v - ref) / abs(ref) * 100:+.1f} %" if ref else "–"
        out.append((name, f"{v:.4g} / {ref:.4g}", dev))
    return out


def _norm(text: str) -> str:
    import re

    t = text.lower().replace("δ", "d").replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    return re.sub(r"[^a-z0-9]+", "", t)


def match_quantity(label: str, names: list[str]) -> str | None:
    """Messgrößen-Bezeichnung (frei geschrieben) einer Größe aus ``key_quantities`` zuordnen, z. B.
    „Q“, „Wärmeleistung“ → „Wärmestrom [W]“; „dp abgas“ → „abgas: Δp [Pa]“; „T aus wasser“ → „wasser: T aus [°C]“;
    „Tmax“ → „Festkörper T max [°C]“. Eindeutig oder None."""
    n = _norm(label)
    if not n:
        return None
    exact = [x for x in names if _norm(x) == n or _norm(x.split(" [")[0]) == n]
    if len(exact) == 1:
        return exact[0]
    fluids = sorted({x.split(":")[0] for x in names if ": " in x}, key=len, reverse=True)
    fl = next((f for f in fluids if _norm(f) and _norm(f) in n), None)
    if fl is not None:
        want = None
        if any(k in n for k in ("dp", "druckverlust", "druckabfall", "differenzdruck")):
            want = f"{fl}: Δp [Pa]"
        elif any(k in n for k in ("taus", "tout", "austritt", "ausgang")):
            want = f"{fl}: T aus [°C]"
        if want in names:
            return want
    if fl is None:
        if n in ("q", "qdot", "phi") or any(k in n for k in ("waermestrom", "waermeleistung", "leistung", "heatflow")):
            return "Wärmestrom [W]" if "Wärmestrom [W]" in names else None
        if any(k in n for k in ("tmax", "bauteiltemperatur", "festkoerper", "hotspot", "wandtemperatur")):
            return "Festkörper T max [°C]" if "Festkörper T max [°C]" in names else None
    return None


def parse_measurements(text: str, names: list[str]) -> tuple[dict, dict, list[str]]:
    """Messwert-CSV (``Größe;Wert[;Unsicherheit]`` je Zeile, ``;`` oder ``,``/Tab als Trenner, Dezimalkomma
    erlaubt, ``#`` = Kommentar, erste Zeile mit Text statt Zahl = Kopf) → (Werte, Unsicherheiten, nicht
    zuordenbare Zeilen). Unsicherheit in Einheiten der Größe (absolut)."""
    import re

    values, tol, unknown = {}, {}, []
    for line in text.splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        parts = [x.strip() for x in (re.split(r"[;\t]", line) if re.search(r"[;\t]", line) else line.split(",", 2))]
        if len(parts) < 2:
            unknown.append(line)
            continue
        try:
            v = float(parts[1].replace(",", "."))
        except ValueError:
            continue                                    # Kopfzeile
        key = match_quantity(parts[0], names)
        if key is None:
            unknown.append(parts[0])
            continue
        values[key] = v
        if len(parts) > 2 and parts[2]:
            try:
                tol[key] = abs(float(parts[2].replace(",", ".")))
            except ValueError:
                pass
    return values, tol, unknown


TOLERANCE_REL, TOLERANCE_TEMP_K = 0.10, 5.0


def validation_rows(summary: dict, reference: dict, half: bool = False) -> list[dict]:
    """Rechnung gegen Messung: je Größe ``{name, measured, computed, deviation, unit_dev, tolerance, verdict}``.
    Temperaturen: absolute Abweichung in K, sonst relativ. Toleranz = Messunsicherheit (falls angegeben), sonst
    5 K bzw. 10 %. Urteil „passt“ innerhalb der Toleranz, sonst „weicht ab“."""
    vals = key_quantities(summary)
    tols = reference.get("tolerances") or {}
    out = []
    for name, ref in (reference.get("values") or {}).items():
        if name not in vals or not _ok(ref):
            continue
        v = vals[name] * (2.0 if half and reference.get("whole") and name.startswith(EXTENSIVE) else 1.0)
        temp = "°C" in name
        dev = v - ref if temp else ((v - ref) / abs(ref) if ref else math.nan)
        tol = tols.get(name)
        if tol is not None:
            lim = tol if temp else (tol / abs(ref) if ref else math.nan)
        else:
            lim = TOLERANCE_TEMP_K if temp else TOLERANCE_REL
        ok = _ok(dev) and _ok(lim) and abs(dev) <= lim
        out.append({"name": name, "measured": ref, "computed": v, "deviation": dev, "unit_dev": "K" if temp else "%",
                    "tolerance": lim, "verdict": "passt" if ok else "weicht ab"})
    return out


QUALITY_LABELS = {"ok": "in Ordnung", "warn": "prüfen", "bad": "nicht belastbar"}


def quality_checks(summary: dict, derived: dict | None = None) -> list[tuple[str, str, str]]:
    """Ergebnisqualität auf einen Blick: [(Kriterium, Stufe ok/warn/bad, Erläuterung)].

    Geprüft: Konvergenz jeder Strömung (Zielgrößen), Energiebilanz, ungekoppelte Wandflächen,
    Dichteänderung bei Gasen (Druckverlust des CFD-Studio-Lösers), stabilisierte Rechnungen."""
    out = []
    of = summary.get("solver") == "chtMultiRegionSimpleFoam"
    if summary.get("diverged"):
        out.append(("Divergenz", "bad", f"Rechnung divergiert ({summary['diverged']}) und wurde abgebrochen – "
                                         "Ergebnisse nicht verwenden; Netz feiner oder Massenstrom kleiner"))
    for name, f in summary.get("fluids", {}).items():
        flow = f.get("flow") or {}
        st = flow.get("status") or f.get("status")
        if of and summary.get("diverged"):
            pass                         # abgebrochen: „Zielgrößen stabil“ wäre irreführend, siehe „Divergenz“
        elif of:
            mine = [g for g in summary.get("goals") or [] if g.get("fluid") == name and g.get("convergence")
                    and g.get("variation") is not None]            # nur Zielgrößen mit Verlauf
            stable = mine and all(g.get("converged") or (g.get("variation") is not None
                                                         and g["variation"] <= g.get("tolerance", 0.01))
                                  for g in mine)
            if summary.get("goals_stopped") or stable:
                out.append((f"Konvergenz {name}", "ok", "Zielgrößen stabil"))
            else:
                var = max((g.get("variation") or 0.0 for g in mine), default=None)
                level = "warn" if var is None or var < 0.10 else "bad"
                out.append((f"Konvergenz {name}", level, "Iterationsgrenze erreicht"
                            + (f", Zielgrößen schwanken um ±{var / 2 * 100:.1f} % – Mittelwert verwenden"
                               if var is not None else " – Zielgrößen-Verlauf prüfen")))
        elif st in ("converged", "goal_converged"):
            out.append((f"Konvergenz {name}", "ok", f"Zielgrößen stabil nach {flow.get('iterations', f.get('iterations', '?'))} Iterationen"))
        elif st == "max_iterations":
            gv = flow.get("goal_variation")
            level = "warn" if not _ok(gv) or gv < 0.05 else "bad"
            out.append((f"Konvergenz {name}", level, "Iterationsgrenze erreicht"
                        + (f", Druckverlust schwankt um {gv * 100:.1f} %" if _ok(gv) else "")
                        + " – „Berechnung fortsetzen“"))
        elif st in ("diverged", "failed"):
            out.append((f"Konvergenz {name}", "bad", "Strömung divergiert/fehlgeschlagen"))
        elif st == "user_stopped":
            out.append((f"Konvergenz {name}", "warn", "vom Anwender beendet – Zwischenstand"))
        if flow.get("stabilized"):
            out.append((f"Verfahren {name}", "warn", "mit stabilen Einstellungen (1. Ordnung) gerechnet"))
        pr = f.get("particles") or {}
        if pr and _ok(pr.get("mass_in")) and pr["mass_in"] > 0:
            left = pr.get("in_domain", 0.0) / pr["mass_in"]
            if left > 0.05:
                out.append((f"Partikel {name}", "warn",
                            f"{left * 100:.0f} % der Masse noch im Gebiet (Rückströmzonen) – Abscheidung unvollständig, "
                            "Rechenzeit der Partikel verlängern"))
            else:
                out.append((f"Partikel {name}", "ok", "Masse ausgetragen oder abgeschieden; Einwegkopplung "
                            "(Partikel wirken nicht auf Gas und Wärmeübergang zurück, Schicht wächst nicht)"))
        ratio = density_ratio(f)
        if not of and ratio is not None and ratio > DENSITY_RATIO_NOTE:
            if f.get("variable_density"):
                out.append((f"Druckverlust {name}", "warn",
                            f"Dichte ändert sich um Faktor {ratio:.2f} – Druckverlust mit ρ(T) korrigiert "
                            "(Näherung); verbindlich: OpenFOAM-Löser"))
            else:
                out.append((f"Druckverlust {name}", "warn",
                            f"Dichte ändert sich um Faktor {ratio:.2f} – Druckverlust nur grob (OpenFOAM-Löser nehmen)"))
    for isl in summary.get("mesh_islands") or []:
        name = isl.get("body") or isl.get("region")
        if isl.get("bridged_faces"):
            out.append((f"Netz: {name}", "warn",
                        f"{isl['cells']} Zellen ohne Festkörperverbindung im Netz – über die CAD-Kontaktfläche "
                        f"angekoppelt ({isl['bridged_area'] * 1e4:.1f} cm²"
                        + (f", Leitwert {isl['bridge_conductance']:.2g} W/K" if isl.get("bridge_conductance") else "")
                        + "). Temperatur plausibel, Netz an dieser Stelle dennoch prüfen (dünne Wände mit "
                        "mindestens 2 Zellen auflösen)"))
        else:
            out.append((f"Netz: {name}", "bad",
                        f"{isl['cells']} Zellen ohne Festkörperverbindung (Kontakt im Netz verloren) – Temperatur "
                        "dieses Bauteils nicht belastbar. Meist ist eine dünne Wand (unter 2 Zellen) weggefallen: feiner "
                        "vernetzen, Bauteile im Bereich prüfen oder Ankopplung (Rechensteuerung) einschalten"))
    be = summary.get("balance_error")
    if _ok(be):
        level = "ok" if be <= 0.02 else "warn" if be <= 0.05 else "bad"
        out.append(("Energiebilanz", level, f"auf {be * 100:.2f} % geschlossen (Grenze 2 %)"))
    for name, a in (summary.get("unmatched_fluid_area") or {}).items():
        coupled = ((derived or {}).get("fluids", {}).get(name, {}) or {}).get("area")
        if not coupled:                    # ohne gekoppelte Fläche keine Aussage möglich
            continue
        total = coupled + a
        if a > 0 and a / total > 0.02:
            out.append((f"Kopplung {name}", "warn", f"{a / total * 100:.0f} % der Wand ohne Festkörper (adiabat)"))
    return out


def goal_rows(goals: list[dict]) -> list[tuple]:
    """Zielgrößen und Gleichungsziele als Zeilen der Ergebnistabelle."""
    rows: list[tuple] = []
    add = rows.append
    for g in goals:
        v = g.get("value")
        if g.get("error"):
            add(("Zielgrößen", g["name"], "–", f"Gleichungsziel {g['equation']}: {g['error']}"))
            continue
        if not _ok(v):
            continue
        kind = f"Gleichungsziel {g['equation']}" if g.get("equation") else g["label"]
        prec = 4 if abs(v) < 1000 else 6
        val = f"{v:.{prec}g} {g['unit']}"
        if g["iterative"]:
            var = g.get("variation")
            if _ok(g.get("mean")):         # Mittel im Analysefenster (wie „gemittelter Wert“ in SolidWorks)
                val = f"{g['mean']:.{prec}g} {g['unit']}"
                note0 = (f"Mittel über {g.get('window', 0):.0f} Iterationen (min {g['min']:.{prec}g}, "
                         f"max {g['max']:.{prec}g}, letzter Wert {v:.{prec}g}); ")
            else:
                note0 = ""
            note = note0 + (f"Schwankung {var * 100:.2f} %"
                            + ("" if g.get("equation") else f" (Toleranz {g['tolerance'] * 100:.1f} %)") if _ok(var)
                            else "Analysefenster noch nicht erreicht")
            if _ok(var) and g.get("criterion") == "Mittelwert" and _ok(g.get("mean_variation")):
                note += f", Mittelwert stabil auf {g['mean_variation'] * 100:.2f} %"
            if g.get("convergence"):
                note += " – " + ("konvergiert ✔" if g.get("converged") else "nicht konvergiert ✘")
            else:
                note += " – nur beobachtet"
        else:
            note = "Endwert" if g.get("equation") else "Endwert nach der Energierechnung"
        add(("Zielgrößen", g["name"], val, f"{kind}; {note}"))
    return rows


def result_rows(summary: dict, derived: dict) -> list[tuple[str, str, str, str]]:
    """Tabellenzeilen (Abschnitt, Größe, Wert, Bemerkung)."""
    rows: list[tuple[str, str, str, str]] = []
    half = derived.get("symmetry_factor", 1.0) > 1.0
    add = rows.append
    checks = quality_checks(summary, derived)
    if checks:
        worst = "bad" if any(c[1] == "bad" for c in checks) else "warn" if any(c[1] == "warn" for c in checks) else "ok"
        add(("Ergebnisqualität", "Gesamt", QUALITY_LABELS[worst],
             "alle Prüfungen bestanden" if worst == "ok" else "Einzelheiten unten bzw. Hinweise am Ende"))
        for crit, level, text in checks:
            add(("Ergebnisqualität", crit, QUALITY_LABELS[level], text))
    ref = derived.get("reference") or {}
    if ref.get("values"):
        vrows = {r["name"]: r for r in validation_rows(summary, ref, half)}
        for name, both, dev in reference_rows(summary, ref, half):
            v = vrows.get(name)
            verdict = ""
            if v is not None:
                lim = f"{v['tolerance']:.1f} K" if v["unit_dev"] == "K" else f"{v['tolerance'] * 100:.0f} %"
                verdict = f" – {v['verdict']} (Toleranz ±{lim})"
            add((f"Vergleich mit {ref.get('label') or 'Referenz'}", name, both,
                 f"Abweichung {dev}{verdict}" + (" (Referenz: ganzes Bauteil)" if half and ref.get("whole")
                                                  and name.startswith(EXTENSIVE) else "")))
    fl = summary.get("fluids", {})
    df = derived.get("fluids", {})
    for name, f in fl.items():
        sec = f"Fluid {name}"
        add((sec, "Eintritt / Austritt", f"{f['inlet_temperature']:.1f} / {f['outlet_temperature']:.1f} °C",
             "massenstromgemittelt"))
        add((sec, "Wärmestrom", f"{f['heat_flow']:+.1f} W", "+ = aufgenommen"))
        g_dp = next((g for g in summary.get("goals") or [] if g.get("fluid") == name
                     and g.get("quantity") == "dp_total" and _ok(g.get("mean")) and _ok(g.get("variation"))
                     and g["variation"] > g.get("tolerance", 0.01)), None)
        if _ok(f.get("pressure_drop_total")) and g_dp is not None:
            # schwankende (instationäre) Strömung: Mittel im Analysefenster statt zufälligem Endwert
            add((sec, "Druckverlust (Totaldruck)", f"{g_dp['mean']:.1f} Pa",
                 f"Mittel über {g_dp.get('window', 0):.0f} Iterationen, Schwankung ±{g_dp['variation'] / 2 * 100:.1f} % "
                 f"(min {g_dp['min']:.1f}, max {g_dp['max']:.1f} Pa); letzter Wert {f['pressure_drop_total']:.1f} Pa"))
        elif _ok(f.get("pressure_drop_total")):
            add((sec, "Druckverlust (Totaldruck)", f"{f['pressure_drop_total']:.1f} Pa",
                 f"statisch {f['pressure_drop_static']:.1f} Pa"))
        elif _ok(f.get("pressure_drop_static")):
            add((sec, "Druckdifferenz (statisch)", f"{f['pressure_drop_static']:.1f} Pa", ""))
        vd = f.get("variable_density") or {}
        if _ok(vd.get("factor")) and _ok(f.get("pressure_drop_total")) and _ok(f.get("pressure_drop_static")):
            dp0 = g_dp["mean"] if g_dp is not None else f["pressure_drop_total"]
            dp_t = dp0 * vd["factor"]
            dp_s = f["pressure_drop_static"] + (dp0 - f["pressure_drop_total"]) + (dp_t - dp0) + vd.get("momentum", 0.0)
            add((sec, "Druckverlust mit ρ(T)", f"{dp_s:.1f} Pa statisch",
                 f"Totaldruck {dp_t:.1f} Pa; Reibung ×{vd['factor']:.3f}, Verzögerung des Gases "
                 f"{vd.get('momentum', 0.0):+.1f} Pa (Näherung, siehe Ergebnisqualität)"))
        pr = f.get("particles") or {}
        if pr and _ok(pr.get("deposited_fraction")):
            q = float(pr.get("scale_to_component", 1.0))
            rate = pr["deposited_fraction"] * pr["m_dot"] * q * 3600 * 1000          # g/h, ganzes Bauteil
            note = f"{rate:.2f} g/h bei {pr['loading']:g} mg/m³ Beladung"
            if _ok(pr.get("wall_area")) and pr["wall_area"] > 0:
                note += f", mittel {pr['deposited_fraction'] * pr['m_dot'] * 3600 * 1000 / pr['wall_area']:.2f} g/(m²·h)"
            add((sec, "Partikelabscheidung (Lagrange)", f"{pr['deposited_fraction'] * 100:.1f} % der Masse", note))
            for c in pr.get("classes", []):
                if _ok(c.get("fraction")):
                    add((sec, f"  Partikel {c['diameter_um']:g} µm", f"{c['fraction'] * 100:.1f} % abgeschieden", ""))
            prof = pr.get("profile") or []
            if prof:
                top = max(prof, key=lambda x: x["share"])
                add((sec, "  Schwerpunkt der Ablagerung",
                     f"{top['from'] * 1000:.0f} … {top['to'] * 1000:.0f} mm ({pr.get('axis', 'z')})",
                     f"{top['share'] * 100:.0f} % der abgeschiedenen Masse; Orte: {pr.get('points_file') or '–'}"))
        m_note = f"ganzes Bauteil {f['mass_flow'] * 3600 * 2:.3f} kg/h" if half else ""
        if _ok(f.get("reynolds")):
            m_note = (m_note + ", " if m_note else "") + f"Re = {f['reynolds']:.0f}"
        add((sec, "Massenstrom", f"{f['mass_flow'] * 3600:.3f} kg/h", m_note))
        if _ok(f.get("max_velocity")):
            add((sec, "Max. Geschwindigkeit", f"{f['max_velocity']:.2f} m/s", ""))
        for z in f.get("porous") or []:
            value, given = porous_text(z)
            add((sec, f"Poröses Teil {z['name']}", value,
                 f"{given}, Zone {z['thickness'] * 1000:.1f} mm, {z['cells']} Zellen"))
        d = df.get(name, {})
        if _ok(d.get("capacity_rate")):
            add((sec, "Wärmekapazitätsstrom ṁ·c_p", f"{d['capacity_rate']:.1f} W/K", ""))
        if _ok(f.get("wall_temperature_mean")):
            add((sec, "Wandtemperatur mittel / max", f"{f['wall_temperature_mean']:.1f} / "
                 f"{f['wall_temperature_max']:.1f} °C", "fluidseitige Wandoberfläche"))
        if d.get("area"):
            add((sec, "Wärmeübertragungsfläche", f"{d['area'] * 1e4:.0f} cm²",
                 f"mittl. Wärmestromdichte {d['heat_flux_mean'] / 1000:.2f} kW/m²" if _ok(d.get("heat_flux_mean"))
                 else ""))
        if _ok(d.get("htc")):
            note = "Bezug: mittl. Wand- gegen mittl. Fluidtemperatur"
            if _ok(f.get("nusselt")) and f["nusselt"] > 0:
                note += f", Nu = {f['nusselt']:.1f}"
            add((sec, "Wärmeübergangskoeffizient α", f"{d['htc']:.1f} W/(m²·K)", note))
        if _ok(f.get("fouling")) and f["fouling"] > 0:
            add((sec, "Verschmutzungswiderstand R_f", f"{f['fouling']:.2g} m²·K/W",
                 "Wandtemperatur = Oberfläche des Belags"))
        if _ok(d.get("saturation_temperature")):
            add((sec, "Siedetemperatur (Auslassdruck)", f"{d['saturation_temperature']:.1f} °C",
                 "Wandtemperatur sollte darunter bleiben"))

    x = derived.get("exchanger")
    if x:
        sec = "Wärmeübertragung"
        add((sec, "Übertragener Wärmestrom", _w(x["heat_flow"]),
             f"ganzes Bauteil {_w(x['heat_flow_full'])}" if half else ""))
        if _ok(x.get("q_max")):
            add((sec, "Max. möglicher Wärmestrom", _w(x["q_max"]), "C_min·(T_warm,ein − T_kalt,ein)"))
        if _ok(x.get("effectiveness")):
            add((sec, "Wirkungsgrad ε", f"{x['effectiveness']:.3f}", "Q / Q_max"))
        if _ok(x.get("ntu")):
            add((sec, "NTU", f"{x['ntu']:.3f}", "kA / C_min"))
        if _ok(x.get("capacity_ratio")):
            add((sec, "Kapazitätsstromverhältnis C_min/C_max", f"{x['capacity_ratio']:.3f}", ""))
        add((sec, "Grädigkeit warmes Ende", f"{x['approach_hot_end']:.1f} K", f"{x['hot']} ein − {x['cold']} aus"))
        add((sec, "Grädigkeit kaltes Ende", f"{x['approach_cold_end']:.1f} K", f"{x['hot']} aus − {x['cold']} ein"))
        for reg, q in (summary.get("heat_sources") or {}).items():
            add((sec, f"Wärmequelle {reg}", f"{q:+.1f} W", "im Festkörper erzeugt"))
        walls = summary.get("walls") or []
        if walls:
            q_in = sum(w["heat_flow"] for w in walls)
            released = -fl[x["hot"]]["heat_flow"]
            add((sec, "Wärmestrom über Außenflächen", f"{q_in:+.1f} W",
                 ("Verlust " + f"{-q_in / released * 100:.1f} % der vom warmen Fluid abgegebenen Wärme"
                  if q_in < 0 and released > 0 else "+ = zugeführt")
                 + (f"; ganzes Bauteil {q_in * 2:+.1f} W" if half else "")))
        sec = "Wärmedurchgang"
        if _ok(x.get("lmtd")):
            add((sec, "Mittl. log. Temperaturdifferenz ΔT_log", f"{x['lmtd']:.1f} K", "Gegenstrom"))
        if _ok(x.get("kA")):
            add((sec, "Wärmedurchgangsvermögen kA", f"{x['kA']:.2f} W/K",
                 f"ganzes Bauteil {x['kA_full']:.2f} W/K" if half else "Q / ΔT_log"))
        for side in ("hot", "cold"):
            if _ok(x.get(f"k_{side}")):
                n = x[side]
                add((sec, f"Wärmedurchgangskoeffizient k ({n}seitig)", f"{x[f'k_{side}']:.1f} W/(m²·K)",
                     f"bezogen auf {df[n]['area'] * 1e4:.0f} cm² Fläche {n}"))
        r = x.get("resistances")
        if r:
            tot = r["total"]
            parts = [("hot", f"Wärmeübergang {x['hot']}"), ("fouling_hot", f"Verschmutzung {x['hot']}"),
                     ("wall", "Wand und Rippen (Rest)"), ("fouling_cold", f"Verschmutzung {x['cold']}"),
                     ("cold", f"Wärmeübergang {x['cold']}")]
            parts = [(k, lab) for k, lab in parts if not k.startswith("fouling") or r.get(k, 0.0) > 0]
            if r.get("approx"):
                parts = [(k, lab) for k, lab in parts if k != "wall"]
            biggest = max(r[k] for k, _ in parts)
            for key, label in parts:
                add((sec, f"Anteil Widerstand: {label}", f"{r[key] / tot * 100:.0f} %",
                     f"{r[key]:.3g} K/W" + (" – größter Hebel" if r[key] == biggest else "")
                     + (" (Näherung, Rippen inkl. Wand)" if r.get("approx") else "")))

    for name, st in derived.get("solids", {}).items():
        sec = f"Festkörper {name}"
        add((sec, "Werkstoff", st.get("material", ""),
             f"λ = {st['conductivity']:.0f} W/(m·K)" if _ok(st.get("conductivity")) else ""))
        if _ok(st.get("temperature_mean_volume")):
            add((sec, "Mittlere Temperatur", f"{st['temperature_mean_volume']:.1f} °C",
                 f"volumengemittelt, Streuung ±{st.get('temperature_std', 0):.1f} K"))
        elif _ok(st.get("temperature_mean")):
            add((sec, "Mittlere Temperatur", f"{st['temperature_mean']:.1f} °C", "Zellmittel"))
        add((sec, "Max. Temperatur (Hotspot)", f"{st['temperature_max']:.1f} °C", _loc(st.get("location_max"))))
        add((sec, "Min. Temperatur", f"{st['temperature_min']:.1f} °C", _loc(st.get("location_min"))))
        if _ok(st.get("volume")):
            add((sec, "Volumen / Masse", f"{st['volume'] * 1e6:.0f} cm³"
                 + (f" / {st['mass']:.2f} kg" if _ok(st.get("mass")) else ""),
                 "Halbmodell" if half else ""))

    from cfd_studio.physics.combustion import FUELS

    for name, dd in (derived.get("dew") or {}).items():
        sec = f"Taupunkt {name}"
        fuel = FUELS.get(dd["fuel"], ("Wasserdampfanteil vorgegeben",))[0]
        add((sec, "Brennstoff / Luftzahl", fuel + (f", λ = {dd['air_ratio']:.2f}" if dd["fuel"] != "custom" else ""),
             f"CO₂ {dd['x_co2'] * 100:.1f} %, O₂ {dd['x_o2'] * 100:.1f} % (feucht)" if dd["x_co2"] > 0 else ""))
        add((sec, "Wasserdampfanteil", f"{dd['x_h2o'] * 100:.1f} %", "Stoffmengenanteil im Abgas"))
        add((sec, "Taupunkt (Wasserdampf)", f"{dd['dew_point']:.1f} °C", "bei Auslassdruck"))
        if _ok(dd.get("t_wall_min")):
            add((sec, "Niedrigste Wandtemperatur", f"{dd['t_wall_min']:.1f} °C", _loc(dd.get("location_min"))))
            frac = dd["fraction_below"]
            add((sec, "Wandfläche unter dem Taupunkt", f"{dd['area_below'] * 1e4:.0f} cm²",
                 f"{frac * 100:.0f} % der Wand – " + ("Kondensat!" if frac > 0 else "kein Kondensat")))

    for name, c in (summary.get("condensation") or {}).items():
        sec = f"Kondensation {name}"
        fac = 2 if half else 1
        add((sec, "Kondensatmenge", f"{c['condensate_kg_h']:.3f} kg/h",
             (f"ganzes Bauteil {c['condensate_kg_h'] * fac:.3f} kg/h, " if half else "")
             + f"{c['share'] * 100:.1f} % des Wasserdampfs ({c['vapour_inflow_kg_h']:.3f} kg/h)"
             + (" – begrenzt auf den zuströmenden Dampf" if c.get("limited") else "")))
        add((sec, "Kondensationswärme", f"{c['latent_heat']:.1f} W",
             "zusätzlich an die Wand abgegeben (Brennwertnutzen)"
             + (f", ganzes Bauteil {c['latent_heat'] * fac:.1f} W" if half else "")))
        add((sec, "Kondensierende Wandfläche", f"{c['area'] * 1e4:.0f} cm²", "Wand unter dem Taupunkt"))
        if "vapour_outflow_kg_h" in c:                          # OpenFOAM: Bilanzen der Bibliothek
            add((sec, "Wasserdampf am Austritt", f"{c['vapour_outflow_kg_h']:.3f} kg/h",
                 f"Zustrom − Kondensat; Bilanzfehler {abs(c['water_balance_error']) * 100:.2f} %"))
            if c["energy_balance_error"] >= 0:                  # -1: mit Strahlung nicht bestimmt
                add((sec, "Fehler der Energiebilanz", f"{c['energy_balance_error'] * 100:.2f} %", ""))
            add((sec, "Eingeschwungen", "ja" if c["converged"] else "NEIN",
                 "" if c["converged"] else "Werte nicht belastbar – mehr Iterationen rechnen"))
    if summary.get("condensation_note"):
        add(("Kondensation", "Hinweis", summary["condensation_note"], ""))
    if summary.get("property_iterations"):
        add(("Berechnung", "Gekoppelte Durchläufe", str(summary["property_iterations"]),
             ", ".join(x for x, on in (("temperaturabhängige Stoffwerte",
                                         (summary.get("setup") or {}).get("temperature_dependent")),
                                        ("Kondensation", (summary.get("setup") or {}).get("condensation"))) if on)))

    for w in summary.get("walls") or []:
        sec = f"Wand-Randbedingung {w['name']}"
        kind = {"adiabatic": "adiabat", "temperature": "feste Temperatur", "heat_flux": "Wärmestromdichte",
                "heat_flow": "Wärmestrom", "convection": "Wärmeübergang an Umgebung"}.get(w["kind"], w["kind"])
        a = w["area"]
        add((sec, "Wärmestrom", f"{w['heat_flow']:+.1f} W",
             f"{kind}; − = Verlust" + (f", ganzes Bauteil {w['heat_flow'] * 2:+.1f} W" if half else "")))
        add((sec, "Fläche / Wärmestromdichte", f"{a * 1e4:.0f} cm²", f"{w['heat_flow'] / max(a, 1e-30):+.0f} W/m²"))
        add((sec, "Temperatur Bauteiloberfläche", f"{w['body_temperature']:.1f} °C", "flächengemittelt"))
        if abs(w["surface_temperature"] - w["body_temperature"]) > 0.05:
            add((sec, "Temperatur außen (Dämmung/Belag)", f"{w['surface_temperature']:.1f} °C",
                 "Berührschutz: über ca. 60 °C Verbrennungsgefahr" if w["surface_temperature"] > 60 else ""))
        if _ok(w.get("htc_outer")):
            add((sec, "Äußerer Wärmeübergang h", f"{w['htc_outer']:.1f} W/(m²·K)", "Konvektion + Strahlung, Mittel"))

    ifaces = summary.get("interfaces", [])
    for i in ifaces:
        sec = "Grenzflächen"
        q, a = i["heat_flow"], i["area"]
        note = f"{a * 1e4:.0f} cm², {abs(q) / max(a, 1e-30) / 1000:.2f} kW/m²"
        if _ok(i.get("temperature_mean")):
            note += f", T_Wand {i['temperature_mean']:.1f} °C"
        if _ok(i.get("htc_fluid")):
            note += f", α {i['htc_fluid']:.0f} W/(m²·K)"
        if _ok(i.get("contact_resistance")) and i["contact_resistance"] > 0:
            note += f", Kontaktwiderstand {i['contact_resistance']:.2g} m²·K/W"
            if _ok(i.get("temperature_jump")):
                note += f" → Temperatursprung {i['temperature_jump']:.1f} K"
        add((sec, f"{i['region_b']} → {i['region_a']}", f"{q:+.1f} W", note))

    if _ok(summary.get("balance_error")):
        add(("Kontrolle", "Energiebilanzfehler", f"{summary['balance_error'] * 100:.2f} %",
             "größter Wert: je Fluid (Wand gegen ṁ·c_p·ΔT) und warm gegen kalt"))
    rows += goal_rows(summary.get("goals") or [])

    status_text = {"converged": "konvergiert (Residuen)", "goal_converged": "konvergiert (Druckverlust stabil)",
                   "max_iterations": "Iterationsgrenze erreicht", "diverged": "divergiert", "failed": "fehlgeschlagen",
                   "user_stopped": "vom Anwender beendet (Zwischenstand)",
                   "openfoam": "OpenFOAM"}
    for name, f in fl.items():
        flow = f.get("flow") or {}
        note = f"{f.get('iterations', '–')} Iterationen"
        gst = flow.get("goal_state") or {}
        if gst:
            n_ok = sum(1 for v in gst.values() if v.get("converged"))
            note += f", Zielgrößen {n_ok}/{len(gst)} konvergiert"
        elif _ok(flow.get("goal_variation")):
            note += f", Δp-Schwankung {flow['goal_variation'] * 100:.2f} %"
        if flow.get("stabilized"):
            note += ", stabile Einstellungen"
        add(("Kontrolle", f"Konvergenz {name}", status_text.get(f.get("status"), str(f.get("status"))), note))
    if _ok(summary.get("wall_time_s")):
        add(("Kontrolle", "Rechenzeit", f"{summary['wall_time_s'] / 60:.1f} min", summary.get("solver") or "CFD Studio"))
    for n in derived.get("notes", []):
        add(("Hinweise", "⚠", n, ""))
    return rows


# Kennwerte für den Vergleich mehrerer Läufe: (Bezeichnung, Funktion (summary, derived) → Text)
def _cmp_fluid(key, fmt):
    def get(name):
        def f(s, d):
            v = s.get("fluids", {}).get(name, {}).get(key)
            return fmt(v) if _ok(v) else "–"
        return f
    return get


COMPARE_PARTS = {"setup": "Netz und Vorgaben", "results": "Ergebnisübersicht", "goals": "Zielgrößen"}


def compare_rows(runs: list[tuple[str, dict, dict]], parts: set[str] | None = None) -> tuple[list[str], list[list[str]]]:
    """Läufe nebeneinander: (Kopfzeile, Zeilen [Größe, Wert je Lauf…]). ``parts``: nur diese Teile aus
    :data:`COMPARE_PARTS`, ohne Angabe alle."""
    names = sorted({n for _, s, _ in runs for n in s.get("fluids", {})})

    def setup_val(fn):
        def f(s, d):
            try:
                return fn(s["setup"])
            except (KeyError, TypeError, IndexError, StopIteration):
                return "–"
        return f

    spec = [("Netz: Grundzelle / Stufe", setup_val(lambda u: f"{u['cell_size'] * 1000:g} mm / {u['surface_level']}")),
            ("Löser", lambda s, d: s.get("solver") or "CFD Studio")]
    for n in names:
        spec.append((f"{n}: Vorgabe", setup_val(
            lambda u, n=n: (lambda f: f"{f['flow_value'] * 3600:g} {'kg/h' if f['flow_kind'] == 'mass_flow' else 'm³/h'}"
                            f", {f['t_inlet']:g} °C")(next(f for f in u["fluids"] if f["name"] == n)))))
    spec.append(("Werkstoffe", lambda s, d: ", ".join(f"{k}: {v}" for k, v in s.get("materials", {}).items()) or "–"))
    n_setup = len(spec)
    for n in names:
        spec += [(f"{n}: Austritt", _cmp_fluid("outlet_temperature", lambda v: f"{v:.1f} °C")(n)),
                 (f"{n}: Wärmestrom", _cmp_fluid("heat_flow", lambda v: f"{v:+.0f} W")(n)),
                 (f"{n}: Druckverlust", _cmp_fluid("pressure_drop_total", lambda v: f"{v:.0f} Pa")(n))]

    def ex(key, fmt):
        return lambda s, d: fmt(d.get("exchanger", {}).get(key)) if _ok(d.get("exchanger", {}).get(key)) else "–"

    spec += [("Wärmestrom", ex("heat_flow", _w)),
             ("Außenflächen (− = Verlust)",
              lambda s, d: f"{sum(w['heat_flow'] for w in s['walls']):+.1f} W" if s.get("walls") else "adiabat"),
             ("ε", ex("effectiveness", lambda v: f"{v:.3f}")),
             ("kA", ex("kA", lambda v: f"{v:.2f} W/K")),
             ("Max. Festkörpertemperatur",
              lambda s, d: (f"{max(v['temperature_max'] for v in d['solids'].values()):.1f} °C"
                            if d.get("solids") else "–")),
             ("Rechenzeit", lambda s, d: f"{s.get('wall_time_s', 0) / 60:.1f} min")]
    def goal(key):
        def value(s, d):
            g = next((g for g in s.get("goals") or [] if (g.get("name"), g.get("fluid")) == key), None)
            v = None if g is None else g.get("mean") if g.get("mean") is not None else g.get("value")
            return "–" if v is None else f"{v:.4g} {g.get('unit', '')}".strip()
        return value

    goals = list(dict.fromkeys((g.get("name"), g.get("fluid")) for _, s, _ in runs for g in s.get("goals") or []))
    groups = {"setup": spec[:n_setup], "results": spec[n_setup:],
              "goals": [(f"Zielgröße {name}", goal((name, fluid))) for name, fluid in goals]}
    spec = [row for part, group in groups.items() if parts is None or part in parts for row in group]
    header = ["Größe"] + [r[0] for r in runs]
    rows = [[label] + [fn(s, d) for _, s, d in runs] for label, fn in spec]
    return header, rows


# --------------------------------------------------------------------------
# Temperaturverlauf entlang des Wärmetauschers
# --------------------------------------------------------------------------

def _region_fields(run_dir: Path, name: str, openfoam: bool, fields: tuple[str, ...]):
    """(Zellmittelpunkte, Volumina, {Feld: Werte}) eines Bereichs; Temperaturen in °C."""
    if openfoam:
        mesh_dir = run_dir / "constant" / name / "polyMesh"
        times = [t for t in foam_io.time_directories(run_dir) if t[0] > 0 and (t[1] / name / "T").exists()]
        if not times:
            return None
        tdir = times[-1][1] / name
    else:
        mesh_dir = run_dir / name / "constant" / "polyMesh"
        times = [t for t in foam_io.time_directories(run_dir / name) if (t[1] / "T").exists()]
        if not times:
            return None
        tdir = times[-1][1]
    try:
        mesh = foam_io._read_polymesh(mesh_dir)
        centres, volumes = foam_io.cell_geometry(mesh)
    except (OSError, ValueError, IndexError):
        return None
    out = {}
    for f in fields:
        path = tdir / f
        if not path.exists():
            continue
        v = np.asarray(foam_io.read_field(path).internal, dtype=float)
        if v.ndim == 0:
            v = np.full(len(volumes), float(v)) if f != "U" else np.zeros((len(volumes), 3))
        if f == "T" and openfoam:
            v = v - KELVIN
        out[f] = v
    return centres, volumes, out


def temperature_profile(run_dir: Path, summary: dict, n_bins: int = 60, axis: int | None = None) -> dict | None:
    """Temperaturen in Scheiben entlang der Hauptachse (längste Ausdehnung der Fluide).

    Fluide: Mischtemperatur je Scheibe, gewichtet mit |u_Achse|·V (≈ Massenstrom durch die
    Scheibe). Festkörper: volumengemittelte und höchste Temperatur je Scheibe."""
    run_dir = Path(run_dir)
    openfoam = summary.get("solver") == "chtMultiRegionSimpleFoam"
    regions = []
    for name in summary.get("fluids", {}):
        r = _region_fields(run_dir, name, openfoam, ("T", "U"))
        if r is not None and "T" in r[2]:
            regions.append((name, "fluid", *r))
    for name in summary.get("solids", {}):
        r = _region_fields(run_dir, name, openfoam, ("T",))
        if r is not None and "T" in r[2]:
            regions.append((name, "solid", *r))
    if not any(k == "fluid" for _, k, *_ in regions):
        return None
    pts = np.concatenate([c for _, k, c, _, _ in regions if k == "fluid"])
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    ax = int(np.argmax(hi - lo)) if axis is None else int(axis)
    edges = np.linspace(lo[ax], hi[ax], n_bins + 1)
    mid = 0.5 * (edges[1:] + edges[:-1])
    series = []
    for name, kind, c, v, f in regions:
        idx = np.clip(np.searchsorted(edges, c[:, ax], side="right") - 1, 0, n_bins - 1)
        t = f["T"]
        if kind == "fluid":
            u = f.get("U")
            w = v * (np.abs(u[:, ax]) if u is not None and u.ndim == 2 else 1.0)
            sw = np.bincount(idx, w, n_bins)
            bulk = np.where(sw > 0, np.bincount(idx, w * t, n_bins) / np.where(sw > 0, sw, 1), np.nan)
            series.append({"label": f"{name} (Mischtemperatur)", "kind": "fluid", "values": bulk})
        else:
            sv = np.bincount(idx, v, n_bins)
            mean = np.where(sv > 0, np.bincount(idx, v * t, n_bins) / np.where(sv > 0, sv, 1), np.nan)
            tmax = np.full(n_bins, -np.inf)
            np.maximum.at(tmax, idx, t)
            tmax[~np.isfinite(tmax)] = np.nan
            series.append({"label": f"{name} (Mittel)", "kind": "solid", "values": mean})
            series.append({"label": f"{name} (Maximum)", "kind": "solid_max", "values": tmax})
    return {"axis": "xyz"[ax], "position": mid, "series": series}


def plot_profile(profile: dict, fig) -> None:
    """Temperaturverlauf in eine Matplotlib-Figur zeichnen."""
    from cfd_studio.core.units import current

    fig.clear()
    ax = fig.add_subplot(111)
    x = profile["position"] * 1000
    t_off, t_unit = (273.15, "K") if current().temperature == "K" else (0.0, "°C")
    colors = ["#d84315", "#1f77b4", "#2ca02c", "#9467bd", "#8c564b", "#e377c2", "#7f7f7f"]
    ci = 0
    for s in profile["series"]:
        style = {"fluid": "-", "solid": "--", "solid_max": ":"}[s["kind"]]
        color = colors[ci % len(colors)]
        ax.plot(x, np.asarray(s["values"]) + t_off, style, color=color, lw=2.0 if s["kind"] == "fluid" else 1.4, label=s["label"])
        if s["kind"] != "solid":
            ci += 1
    ax.set_xlabel(f"Position {profile['axis']} [mm]")
    ax.set_ylabel(f"Temperatur [{t_unit}]")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=8, loc="best")
    ax.set_title("Temperaturverlauf entlang des Wärmetauschers", fontsize=10)
    fig.tight_layout()


_CHT_LOG_CACHE: dict = {}


def cht_log_residuals(path: Path) -> dict[str, dict[str, list[float]]]:
    """Anfangsresiduen je Bereich und Größe aus ``log.chtMultiRegionSimpleFoam`` (erster Wert je Iteration).
    Liest beim nächsten Aufruf nur den neu angehängten Teil (laufende Rechnung)."""
    import re

    path = Path(path)
    key = str(path)
    try:
        size = path.stat().st_size
    except OSError:
        return {}
    off, res, seen, region = _CHT_LOG_CACHE.get(key, (0, {}, set(), None))
    if size < off:                                  # Datei neu angelegt
        off, res, seen, region = 0, {}, set(), None
    pat = re.compile(r"Solving for (\w+), Initial residual = ([-+0-9.eE]+)")
    with open(path, encoding="utf-8", errors="replace") as fh:
        fh.seek(off)
        while True:
            pos = fh.tell()
            line = fh.readline()
            if not line:
                break
            if not line.endswith("\n"):            # halbe Zeile: beim nächsten Mal
                fh.seek(pos)
                break
            off = fh.tell()
            if line.startswith("Time = "):
                seen = set()
                continue
            if line.startswith("Solving for ") and " region " in line:
                region = line.split()[-1]
                continue
            m = pat.search(line)
            if m and region is not None and (region, m.group(1)) not in seen:
                seen.add((region, m.group(1)))
                res.setdefault(region, {}).setdefault(m.group(1), []).append(float(m.group(2)))
    _CHT_LOG_CACHE[key] = (off, res, seen, region)
    return {r: {k: list(v) for k, v in d.items()} for r, d in res.items()}


def convergence_history(run_dir: Path, summary: dict) -> dict:
    """Residuen je Fluid über alle Iterationen (auch über Fortsetzungen) und Δp-Verlauf."""
    from cfd_studio.solver.log_parser import SolverLog

    out = {}
    cht_log = Path(run_dir) / "log.chtMultiRegionSimpleFoam"
    if cht_log.exists():                         # OpenFOAM-Mehrbereichslauf: Residuen je Fluidbereich
        res = cht_log_residuals(cht_log)
        goals = {g.get("fluid"): g.get("history") for g in summary.get("goals") or []
                 if g.get("quantity") == "dp_total" and g.get("history")}
        for name in summary.get("fluids", {}):
            h = goals.get(name) or [[], []]
            out[name] = {"residuals": res.get(name, {}), "goal_iterations": list(h[0]), "goal_dp": list(h[1])}
        return out
    for name, f in summary.get("fluids", {}).items():
        sub = Path(run_dir) / name
        logs = sorted(sub.glob("log.solver.*"), key=lambda p: int(p.suffix[1:]) if p.suffix[1:].isdigit() else 0)
        logs += [sub / "log.solver"] if (sub / "log.solver").exists() else []
        res: dict[str, list[float]] = {}
        for path in logs:
            log = SolverLog()
            with open(path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    log.feed(line)
            for k, v in log.residuals.items():
                res.setdefault(k, []).extend(v)
        goal = (f.get("flow") or {}).get("goal_history") or [[], []]
        out[name] = {"residuals": res, "goal_iterations": goal[0], "goal_dp": goal[1]}
    return out


def plot_convergence(history: dict, fig) -> None:
    """Je Fluid: Residuen (log) und Totaldruckverlust an den Zwischenständen."""
    fig.clear()
    n = max(len(history), 1)
    ax, first = None, None
    for i, (name, h) in enumerate(history.items()):
        ax = fig.add_subplot(n, 1, i + 1, sharex=first)
        first = first or ax
        if i < n - 1:                            # gemeinsame Iterationsachse: Zahlen nur unten (sonst überlappt der Titel)
            ax.tick_params(labelbottom=False)
        for k, v in sorted(h["residuals"].items()):
            if v:
                ax.semilogy(range(1, len(v) + 1), v, lw=1.0, label=k)
        ax.set_ylabel("Residuum")
        from matplotlib.ticker import NullFormatter

        ax.yaxis.set_minor_formatter(NullFormatter())   # enger Bereich: sonst überlappende Zwischenbeschriftungen
        ax.set_title(f"{name}", fontsize=9, loc="left")
        ax.grid(True, alpha=0.3, which="both")
        if ax.get_legend_handles_labels()[0]:    # live: Log eines Fluids kann noch leer sein
            ax.legend(fontsize=7, loc="upper left", bbox_to_anchor=(1.07, 1.0), borderaxespad=0.0, ncol=2)   # neben dem Diagramm
        if h["goal_iterations"]:
            ax2 = ax.twinx()
            ms = 4 if len(h["goal_iterations"]) <= 30 else 0   # Verlauf je Iteration: nur Linie
            ax2.plot(h["goal_iterations"], h["goal_dp"], "ko-", ms=ms, lw=1.2, label="Δp_t")
            ax2.set_ylabel("Δp_t [Pa]")
            dp = np.asarray(h["goal_dp"], dtype=float)
            if len(dp) > 10:                    # Anlauf ausblenden (wie bei den Zielgrößen)
                dp = dp[len(dp) // 3:]
            mean = float(np.mean(dp))
            span = max(float(np.ptp(dp)), 0.05 * abs(mean), 1e-9)   # kleine Schwankungen nicht aufblähen
            ax2.set_ylim(mean - span, mean + span)
            ax2.ticklabel_format(axis="y", useOffset=False)
    if ax is not None:
        ax.set_xlabel("Iteration")
    fig.tight_layout()


def sample_line(datasets: list, p0, p1, n: int = 400, keys: tuple = ("T", "U_mag", "p_pa")) -> dict:
    """Werte entlang der Strecke p0→p1 (m) durch alle Bereiche (Fluide und Festkörper).

    Liefert Lauflänge (m) und je Größe aus ``keys`` ein Feld mit NaN außerhalb der Bereiche;
    dazu je Punkt den Bereichsindex (−1 = außerhalb)."""
    import pyvista as pv

    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    pts = p0 + np.linspace(0.0, 1.0, n)[:, None] * (p1 - p0)
    s = np.linalg.norm(pts - p0, axis=1)
    out = {"s": s, "region": np.full(n, -1)}
    for key in keys:
        out[key] = np.full(n, np.nan)
    probe = pv.PolyData(pts)
    for i, d in enumerate(datasets):
        res = probe.sample(d.internal)
        ok = np.asarray(res["vtkValidPointMask"], dtype=bool)
        free = ok & (out["region"] < 0)
        out["region"][free] = i
        for key in keys:
            if key in res.point_data:
                vals = np.asarray(res.point_data[key], dtype=float)
                out[key][free] = vals[free]
    return out


def plot_line(sample: dict, names: list[str], fig) -> None:
    """Temperatur (und Geschwindigkeit) entlang einer Linie; Bereiche farbig hinterlegt."""
    from cfd_studio.core.units import current

    fig.clear()
    ax = fig.add_subplot(111)
    s = sample["s"] * 1000
    t_off, t_unit = (273.15, "K") if current().temperature == "K" else (0.0, "°C")
    ax.plot(s, sample["T"] + t_off, color="#d84315", lw=2, label="Temperatur")
    ax.set_xlabel("Lauflänge [mm]")
    ax.set_ylabel(f"Temperatur [{t_unit}]")
    ax.grid(True, alpha=0.3)
    reg = sample["region"]
    colors = ["#fde0d9", "#dbeafd", "#e6e6e6", "#efe3f7", "#e3f5e1", "#fff3cd"]
    start = 0
    for i in range(1, len(reg) + 1):
        if i == len(reg) or reg[i] != reg[start]:
            if reg[start] >= 0:
                ax.axvspan(s[start], s[i - 1], color=colors[reg[start] % len(colors)], alpha=0.6, lw=0)
                mid = 0.5 * (s[start] + s[i - 1])
                ax.text(mid, 1.01, names[reg[start]], transform=ax.get_xaxis_transform(), ha="center",
                        va="bottom", fontsize=7, rotation=0)
            start = i
    if np.isfinite(sample["U_mag"]).any():
        ax2 = ax.twinx()
        ax2.plot(s, sample["U_mag"], color="#1f77b4", lw=1.2, ls="--", label="Geschwindigkeit")
        ax2.set_ylabel("Geschwindigkeit [m/s]", color="#1f77b4")
    fig.tight_layout()


def plot_goals(goals: list[dict], fig, selected: list[str] | None = None) -> None:
    """Verläufe der gewählten Zielgrößen über den Iterationen (je Zielgröße ein Diagramm)."""
    shown = [g for g in goals if g.get("history") and (selected is None or g["name"] in selected)]
    fig.clear()
    if not shown:
        ax = fig.add_subplot(111)
        ax.text(0.5, 0.5, "Keine Verläufe – Zielgrößen auswählen oder Lauf mit Zielgrößen rechnen",
                ha="center", va="center", fontsize=9, transform=ax.transAxes)
        ax.set_axis_off()
        return
    n = len(shown)
    cols = 1 if n == 1 else 2
    rows = (n + cols - 1) // cols
    for k, g in enumerate(shown):
        ax = fig.add_subplot(rows, cols, k + 1)
        its, vals = g["history"]
        ax.plot(its, vals, lw=1.3, color="#1f4e79")
        v = g.get("value")
        if _ok(v) and g.get("tolerance"):
            band = abs(v) * g["tolerance"] / 2
            ax.axhspan(v - band, v + band, color="#2ca02c" if g.get("converged") else "#d62728", alpha=0.12, lw=0)
        if _ok(g.get("mean")) and g.get("window"):
            ax.axvspan(its[-1] - g["window"], its[-1], color="#999999", alpha=0.10, lw=0)
            ax.axhline(g["mean"], color="#444444", ls="--", lw=0.9)
        mark = "" if not g.get("convergence") else (" ✔" if g.get("converged") else " ✘")
        name = g["name"] if len(g["name"]) <= 26 else g["name"][:25] + "…"
        ax.set_title(f"{name} [{g['unit']}]{mark}", fontsize=8, loc="left")
        ax.grid(True, alpha=0.3)
        ax.tick_params(labelsize=7)
        ax.ticklabel_format(axis="y", useOffset=False)
        if len(vals) > 10:                      # Anlauf ausblenden: Achse auf die zweite Hälfte skalieren
            tail = np.asarray(vals[len(vals) // 3:], dtype=float)
            lo, hi = float(tail.min()), float(tail.max())
            pad = max(hi - lo, abs(v or hi) * 0.02, 1e-9)
            ax.set_ylim(lo - pad, hi + pad)
    fig.tight_layout()


def profile_rows(profile: dict) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    """Verlauf als Tabelle (Kopf, Zeilen) für den CSV-Export."""
    header = (f"Position {profile['axis']} [mm]",) + tuple(f"{s['label']} [°C]" for s in profile["series"])
    rows = []
    for i, x in enumerate(profile["position"]):
        rows.append((f"{x * 1000:.2f}",) + tuple("" if not np.isfinite(s["values"][i]) else f"{s['values'][i]:.2f}"
                                               for s in profile["series"]))
    return header, rows


def export_csv(path: Path, rows: list[tuple[str, ...]], header: tuple[str, ...] = ("Abschnitt", "Größe", "Wert",
                                                                                   "Bemerkung")) -> Path:
    """Tabelle als CSV (Semikolon, UTF-8 mit BOM – öffnet direkt in Excel)."""
    path = Path(path)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(header)
        w.writerows(rows)
    return path


__all__ = ["plot_goals", "convergence_history", "plot_convergence", "evaluate", "result_rows", "temperature_profile", "plot_profile", "profile_rows", "compare_rows", "export_csv", "solid_statistics", "saturation_temperature",
           "lmtd"]
