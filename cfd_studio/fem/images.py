"""Darstellung der Festigkeitsergebnisse (pyvista): Spannung, Sicherheit, Verformung, Temperatur,
Querschnitt – für die Grafik der Oberfläche und als gespeicherte Bilder im Ergebnisordner."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from cfd_studio.fem.materials import mech
from cfd_studio.postprocessing import colormaps  # noqa: F401  – meldet die Farbskala „solidworks“ an
from cfd_studio.postprocessing.views import look_along
from cfd_studio.fem.workflow import HAZ_FILE, node_yield
from cfd_studio.fem.results import read_frd, von_mises

STRESS = "Vergleichsspannung [MPa]"
SAFETY = "Sicherheit gegen Fließen [-]"
DISP = "Verschiebung [mm]"
TEMP = "Temperatur [°C]"

# Schlüssel → (Feld, Farbskala, Text)
QUANTITIES = {
    "stress": (STRESS, "solidworks", "Vergleichsspannung (von Mises)"),
    "safety": (SAFETY, "RdYlGn", "Sicherheit gegen Fließen (Dehngrenze bei der Temperatur dort ÷ Spannung)"),
    "disp": (DISP, "solidworks", "Verformung (überhöht dargestellt)"),
    "temp": (TEMP, "solidworks", "Temperatur aus der CFD-Rechnung"),
}
SAFETY_MAX = 5.0


class FemView:
    """Ergebnis einer Festigkeitsrechnung als pyvista-Gitter je Bauteil."""

    def __init__(self, work: Path):
        import pyvista as pv

        from cfd_studio.fem.study import SUMMARY_FILE, load_mesh

        self.work = Path(work)
        mesh, names = load_mesh(self.work / "netz.npz")
        self.names = names
        self.summary = json.loads((self.work / SUMMARY_FILE).read_text(encoding="utf-8"))
        mats = (self.summary.get("settings") or {}).get("materials", {})
        frd = read_frd(self.work / "festigkeit.frd")
        n = mesh.n_nodes
        u = np.zeros((n, 3))
        vm = np.zeros(n)
        t = np.full(n, float(self.summary.get("t_ref", 20.0)))
        f = frd.field("DISP")
        if f is not None:
            u[f.nodes - 1] = f.values[:, :3]
        f = frd.field("STRESS")
        if f is not None:
            vm[f.nodes - 1] = von_mises(f.values[:, :6])
        f = frd.field("NDTEMP")
        if f is not None:
            t[f.nodes - 1] = f.values[:, 0]
        self.symmetry = mesh.symmetry
        # Dehngrenze je Knoten wie in der Auswertung (Wärmeeinflusszone der Schweißnähte eingeschlossen)
        self.haz = np.zeros(n, dtype=bool)
        if (self.work / HAZ_FILE).exists():
            self.haz[np.load(self.work / HAZ_FILE)] = True
        ry_all = node_yield(mesh, {b: mech(mats.get(b, "steel")) for b in mesh.elements}, t, self.haz)
        self.grids: dict[str, pv.UnstructuredGrid] = {}
        self.peaks: dict[str, tuple[np.ndarray, float]] = {}
        self.min_safety: dict[str, tuple[np.ndarray, float]] = {}
        for b, el in mesh.elements.items():
            used, inv = np.unique(el - 1, return_inverse=True)
            cells = np.hstack([np.full((len(el), 1), 10), inv.reshape(el.shape)]).ravel()
            g = pv.UnstructuredGrid(cells, np.full(len(el), pv.CellType.QUADRATIC_TETRA), mesh.nodes[used])
            ry = ry_all[used]                                                     # Dehngrenze je Knoten
            s = vm[used]
            g[STRESS] = s
            g[TEMP] = t[used]
            g[DISP] = np.linalg.norm(u[used], axis=1)
            g["U"] = u[used]
            g[SAFETY] = np.minimum(ry / np.maximum(s, 1e-9), SAFETY_MAX)
            self.grids[b] = g
            k = int(np.argmax(s))
            self.peaks[b] = (g.points[k].copy(), float(s[k]))
            k = int(np.argmin(g[SAFETY]))
            self.min_safety[b] = (g.points[k].copy(), float(g[SAFETY][k]))
        pts = mesh.nodes
        self.lo, self.hi = pts.min(axis=0), pts.max(axis=0)
        self.size = float(np.linalg.norm(self.hi - self.lo))
        clip = (self.summary.get("settings") or {}).get("clip")
        # Längsachse: beim Ausschnitt dessen Richtung (der Ausschnitt ist kürzer als das Bauteil lang ist)
        self.long_axis = int(clip[0]) if clip else int(np.argmax(self.hi - self.lo))
        self.u_max = float(max((g[DISP].max() for g in self.grids.values()), default=0.0))

    def name(self, body: str) -> str:
        return self.names.get(body, body)

    def clim(self, key: str) -> tuple[float, float]:
        field = QUANTITIES[key][0]
        if key == "safety":
            return 0.0, 3.0
        vals = np.concatenate([g[field] for g in self.grids.values()])
        if key == "stress":
            return 0.0, float(np.ceil(np.percentile(vals, 99.5) / 10.0) * 10.0) or 1.0
        if key == "disp":
            return 0.0, float(vals.max()) or 1e-3
        lo, hi = float(np.floor(vals.min())), float(np.ceil(vals.max()))
        return lo, hi if hi > lo else lo + 1.0

    def warp_factor(self) -> float:
        return 0.03 * self.size / self.u_max if self.u_max > 0 else 1.0

    def scene(self, key: str = "stress", labels: bool = True, section: tuple[int, float] | None = None,
              mirror: bool = False):
        """Funktion ``scene(plotter)`` für die Grafik. ``section``: (Achse, Lage mm) – Schnitt statt Oberfläche."""
        import pyvista as pv

        field, cmap, text = QUANTITIES[key]
        clim = self.clim(key)
        factor = self.warp_factor() if key == "disp" and section is None else 0.0

        def meshes():
            for b, g in self.grids.items():
                m = g.warp_by_vector("U", factor=factor) if factor else g
                if section is not None:
                    origin = [0.0, 0.0, 0.0]
                    origin[section[0]] = section[1]
                    m = m.slice(normal="xyz"[section[0]], origin=origin)
                    if m.n_points == 0:
                        continue
                if mirror and self.symmetry:
                    c = m.copy()
                    c.points[:, "xyz".index(self.symmetry[0])] *= -1.0
                    m = pv.merge([m, c])
                yield b, m

        sb = dict(title=field, title_font_size=16, label_font_size=14, n_labels=6, fmt="%.3f" if key == "disp" else
                  ("%.1f" if key == "safety" else "%.0f"), color="black", vertical=True, width=0.06,
                  height=0.7, position_x=0.9, position_y=0.15, above_label="darüber")

        def draw(p):
            p.clear()                       # sonst liegen Netze, Titel und Spitzenwerte der alten Ansicht darunter
            p.set_background("white")
            first = True
            shown = []
            for b, m in meshes():
                p.add_mesh(m, scalars=field, cmap=cmap, clim=clim, show_scalar_bar=first, scalar_bar_args=sb,
                           above_color="magenta" if key == "stress" else None, smooth_shading=False)
                first = False
                shown.append(b)
            if labels and section is None and key in ("stress", "safety"):
                src = self.peaks if key == "stress" else self.min_safety
                pts, txt = [], []
                for b in shown:
                    q, v = src[b]
                    pts.append(q)
                    txt.append(f"{self.name(b)}: " + (f"{v:.0f} MPa" if key == "stress" else f"S = {v:.2f}"))
                if pts:
                    p.add_point_labels(np.array(pts), txt, font_size=13, point_size=10, point_color="black",
                                       text_color="black", shape_color="white", shape_opacity=0.85,
                                       always_visible=True, render_points_as_spheres=True)
            head = text + (f", {factor:.0f}-fach überhöht" if factor else "")
            if section is not None:
                head += f" – Schnitt {'xyz'[section[0]]} = {section[1]:.0f} mm"
            p.add_text(head, position="upper_left", font_size=11, color="black")
            if section is not None:
                look_along(p, section[0])
            else:
                p.view_isometric()
            p.reset_camera()

        return draw

    def peak_section(self) -> tuple[int, float]:
        """Querschnitt senkrecht zur Längsachse durch die höchste Spannung."""
        b = max(self.peaks, key=lambda k: self.peaks[k][1])
        pos = float(self.peaks[b][0][self.long_axis])
        span = self.hi[self.long_axis] - self.lo[self.long_axis]
        pos = min(max(pos, self.lo[self.long_axis] + 0.02 * span), self.hi[self.long_axis] - 0.02 * span)
        return self.long_axis, pos


def save_images(work: Path, size=(1600, 1000)) -> list[Path]:
    """Standardbilder in ``<work>/bilder``."""
    import pyvista as pv

    v = FemView(work)
    out = Path(work) / "bilder"
    out.mkdir(exist_ok=True)
    jobs = [("1_spannung", v.scene("stress")), ("2_sicherheit", v.scene("safety")),
            ("3_verformung", v.scene("disp", labels=False)), ("4_temperatur", v.scene("temp", labels=False)),
            ("5_schnitt_spannung", v.scene("stress", section=v.peak_section(), mirror=True))]
    paths = []
    for name, draw in jobs:
        p = pv.Plotter(off_screen=True, window_size=size)
        try:
            draw(p)
            path = out / f"{name}.png"
            p.screenshot(str(path))
            paths.append(path)
        finally:
            p.close()
    return paths


def result_rows(summary: dict) -> list[list[str]]:
    """Tabelle je Bauteil: Name, Werkstoff, Spitze, 95 %, Temperatur, Sicherheit, Bewertung."""
    rows = []
    for b, d in summary.get("bodies", {}).items():
        s = d.get("safety", float("inf"))
        verdict = ("hält" if s >= 1.5 else "knapp – genauer prüfen" if s >= 1.0
                   else "fließt örtlich – prüfen (Spitze, Netz, Dauerfestigkeit)")
        rows.append([d.get("name", b), d.get("material", ""), f"{d['sigma_max']:.0f}",
                     f"{d.get('sigma_p95', 0):.0f}", f"{d['t_min']:.0f} … {d['t_max']:.0f}",
                     f"{d['disp_max']:.3f}", "∞" if s == float("inf") else f"{s:.2f}", verdict])
    return rows


RESULT_HEADER = ["Bauteil", "Werkstoff", "Spitze [MPa]", "95 % unter [MPa]", "Temperatur [°C]",
                 "Verschiebung max [mm]", "Sicherheit", "Bewertung"]


def fit_rows(summary: dict, names: dict | None = None) -> list[str]:
    names = names or summary.get("names", {})
    out = []
    for f in summary.get("fits", []):
        pair = f"{names.get(f['slave'], f['slave'])} – {names.get(f['master'], f['master'])}"
        if f.get("closed"):
            out.append(f"{pair}: liegt an, Pressung im Mittel {f['pressure_mean']:.1f} MPa "
                       f"(max. {f['pressure_max']:.1f} MPa)")
        elif f.get("gap_mean") is not None:
            out.append(f"{pair}: Spalt bleibt offen, Restspalt ca. {f['gap_mean']:.2f} mm")
        else:
            out.append(f"{pair}: keine gegenüberliegenden Flächen gefunden")
    return out
