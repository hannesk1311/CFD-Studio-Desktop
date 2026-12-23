"""Gekoppelte Wärmeübertragung Fluid – Festkörper – Fluid auf einem gemeinsamen Netz.

Die Strömung jedes Fluids ist bereits gerechnet (simpleFoam, konstante
Stoffwerte). Hier wird die Energie aller Bereiche in **einem** linearen
Gleichungssystem gelöst:

* Fluid: Konvektion + (turbulente) Wärmeleitung wie in :mod:`energy`,
  an den Wänden der Wärmeübergang aus der thermischen Wandfunktion
  (Jayatilleke).
* Festkörper: Wärmeleitung mit der Wärmeleitfähigkeit des Werkstoffs.
* Grenzflächen sind konform (gemeinsames Netz aus snappyHexMesh mit
  ``locationsInMesh``): Fluid-Wandfläche und Festkörper-Randfläche haben
  denselben Mittelpunkt. Leitwert je Fläche

      Fluid–Festkörper:      G = A / (1/h_wf + d_s/λ_s)
      Festkörper–Festkörper: G = A / (d_1/λ_1 + d_2/λ_2)

  (d = Normalabstand Zellmittelpunkt–Fläche). Wärme fließt nur über
  zugeordnete Flächen; alle übrigen Ränder sind adiabat.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import scipy.sparse as sp
from scipy.spatial import cKDTree

from cfd_studio.solver import foam_io
from cfd_studio.solver.energy import EnergyResult, _assemble, _evaluate, _solve_linear, ho_correction
from cfd_studio.solver.heat_exchanger import RegionInput, _remove_wall_bc


@dataclass
class SolidInput:
    name: str
    case_dir: Path                 # Fall mit constant/polyMesh (für T-Ausgabe)
    conductivity: float            # W/(m·K)
    heat_power: float = 0.0        # W, gleichmäßig im Volumen verteilt
    heat_capacity: float = 0.0     # ρ·c_p in J/(m³·K) (nur instationär)
    props: object = None           # λ(T) in W/(m·K) je Zelle aus dem letzten Temperaturfeld; None = konstant


@dataclass
class SolidResult:
    temperature_min: float
    temperature_max: float
    temperature_mean: float
    n_cells: int


@dataclass
class InterfaceFlow:
    region_a: str
    region_b: str
    heat_flow: float               # W von b nach a
    area: float                    # m²
    temperature_mean: float | None = None   # mittlere Grenzflächentemperatur °C (flächengemittelt)
    htc_fluid: float | None = None          # mittlerer fluidseitiger Wärmeübergangskoeffizient W/(m²·K)
    contact_resistance: float = 0.0         # m²·K/W (nur Festkörper/Festkörper)
    temperature_jump: float | None = None   # K, mittlerer Temperatursprung über den Kontakt


@dataclass
class WallFlow:
    """Wärmestrom über eine Wandbedingung (Außenfläche)."""
    name: str
    kind: str
    heat_flow: float               # W, + = in das Modell (Verlust negativ)
    area: float                    # m²
    surface_temperature: float     # °C, flächengemittelte Außentemperatur (außen an Dämmung/Belag)
    body_temperature: float        # °C, flächengemittelte Temperatur der Körperoberfläche
    htc_outer: float | None = None  # W/(m²·K), mittlerer äußerer Wärmeübergang (Konvektion + Strahlung)


@dataclass
class ChtResult:
    fluids: dict[str, EnergyResult]
    solids: dict[str, SolidResult]
    interfaces: list[InterfaceFlow]
    heat_flow: float | None = None
    effectiveness: float | None = None
    ntu: float | None = None
    lmtd: float | None = None
    hot: str | None = None
    cold: str | None = None
    balance_error: float = 0.0
    unmatched_fluid_area: dict[str, float] = field(default_factory=dict)   # Wandfläche ohne Partner
    walls: list[WallFlow] = field(default_factory=list)
    property_iterations: int = 0      # Durchläufe mit temperaturabhängigen Stoffwerten (0 = konstant)
    condensation: dict = field(default_factory=dict)   # je Gas: Kondensat kg/h, Wärme W, Fläche m², …
    island_bridges: list = field(default_factory=list)  # über die CAD-Kontaktfläche angekoppelte Inseln

    def to_dict(self) -> dict:
        d = asdict(self)
        d["fluids"] = {k: v.to_dict() for k, v in self.fluids.items()}
        return d


@dataclass
class _Solid:
    spec: SolidInput
    mesh: foam_io.PolyMesh
    a: sp.csr_matrix
    n_cells: int
    bfaces: np.ndarray             # Randflächen (globale Flächennummern)
    bcells: np.ndarray
    bcentre: np.ndarray
    barea: np.ndarray
    bdist: np.ndarray              # Normalabstand Zellmittelpunkt–Fläche
    bpatch: np.ndarray             # Patchname je Randfläche
    centres: np.ndarray            # Zellmittelpunkte
    volumes: np.ndarray
    bnormal: np.ndarray | None = None   # äußere Einheitsnormale je Randfläche
    lam_b: np.ndarray | None = None     # λ je Randfläche (Wert der angrenzenden Zelle)


def _assemble_solid(spec: SolidInput, t_cells: np.ndarray | None = None) -> _Solid:
    """Wärmeleitungsmatrix eines Festkörpers. Mit ``spec.props`` und ``t_cells`` (°C je Zelle) hängt λ von der
    Temperatur ab: λ je Zelle, an den Innenflächen entfernungsgewichtet harmonisch gemittelt."""
    mesh = foam_io.read_polymesh(spec.case_dir)
    fc, fa = foam_io.face_geometry(mesh)
    centres, volumes = foam_io.cell_geometry(mesh, (fc, fa))
    n, n_int = len(volumes), len(mesh.neighbour)
    own, nei = mesh.owner, mesh.neighbour
    s = fa[:n_int]
    d = centres[nei] - centres[own[:n_int]]
    variable = spec.props is not None and t_cells is not None and len(t_cells) == n
    if variable:
        lam_c = np.maximum(np.asarray(spec.props(np.asarray(t_cells, dtype=float)), dtype=float), 1e-6)
        area_i = np.linalg.norm(s, axis=1)
        nrm = s / np.maximum(area_i, 1e-30)[:, None]
        d_o = np.abs(np.einsum("ij,ij->i", fc[:n_int] - centres[own[:n_int]], nrm))
        d_n = np.abs(np.einsum("ij,ij->i", fc[:n_int] - centres[nei], nrm))
        coef = area_i / np.maximum(d_o / lam_c[own[:n_int]] + d_n / lam_c[nei], 1e-30)
    else:
        lam_c = np.full(n, float(spec.conductivity))
        coef = spec.conductivity * np.einsum("ij,ij->i", s, s) / np.abs(np.einsum("ij,ij->i", s, d))
    diag = np.zeros(n)
    np.add.at(diag, own[:n_int], coef)
    np.add.at(diag, nei, coef)
    a = sp.csr_matrix((np.concatenate([-coef, -coef]),
                       (np.concatenate([own[:n_int], nei]), np.concatenate([nei, own[:n_int]]))),
                      shape=(n, n)) + sp.diags(diag)
    bf = np.arange(n_int, len(own))
    area = np.linalg.norm(fa[bf], axis=1)
    normal = fa[bf] / area[:, None]
    dist = np.abs(np.einsum("ij,ij->i", fc[bf] - centres[own[bf]], normal))
    bpatch = np.full(len(bf), "", dtype=object)
    for name, (start, count) in foam_io.read_boundary(spec.case_dir / "constant" / "polyMesh" / "boundary").items():
        bpatch[start - n_int:start - n_int + count] = name
    return _Solid(spec, mesh, a.tocsr(), n, bf, own[bf], fc[bf], area, np.maximum(dist, 1e-9), bpatch,
                  centres, volumes, normal, lam_c[own[bf]])


def _match(src: np.ndarray, dst: np.ndarray, tol: float) -> tuple[np.ndarray, np.ndarray]:
    """Indizes (i in src, j in dst) mit gleichem Flächenmittelpunkt."""
    if len(src) == 0 or len(dst) == 0:
        return np.zeros(0, int), np.zeros(0, int)
    dd, jj = cKDTree(dst).query(src)
    ok = dd <= tol
    return np.nonzero(ok)[0], jj[ok]


PROPERTY_ITERATIONS = 6       # höchstens so viele Durchläufe mit temperaturabhängigen Stoffwerten
PROPERTY_TOLERANCE = 0.002    # Abbruch, wenn sich der Wärmestrom um weniger als 0,2 % ändert


def vapour_pressure(t_celsius):
    """Sättigungsdampfdruck von Wasser in Pa (Antoine, 1 … 100 °C; darunter/darüber fortgesetzt)."""
    t = np.asarray(t_celsius, dtype=float)
    return 133.322 * 10.0 ** (8.07131 - 1730.63 / (233.426 + np.clip(t, -30.0, 150.0)))


def vapour_mass_fraction(t_celsius, p_abs: float, m_dry: float):
    """Massenanteil Wasserdampf bei Sättigung (Gemisch mit trockenem Gas der Molmasse ``m_dry`` g/mol)."""
    x = np.minimum(vapour_pressure(t_celsius) / p_abs, 1.0)
    return x * 18.015 / (x * 18.015 + (1.0 - x) * m_dry)


def latent_heat(t_celsius):
    """Verdampfungswärme von Wasser in J/kg (linear, 0 … 100 °C)."""
    return (2501.0 - 2.37 * np.asarray(t_celsius, dtype=float)) * 1000.0


LEWIS = 0.85                  # Lewis-Zahl Wasserdampf in Abgas/Luft (Chilton-Colburn-Analogie)


def solve_cht(fluids: list[RegionInput], solids: list[SolidInput], write: bool = True,
              walls: list | None = None, max_outer: int = 8,
              contacts: dict[tuple[str, str], float] | None = None,
              fouling: dict | None = None, on_line=None, contact_points: np.ndarray | None = None,
              stage: tuple[float, float] | None = None, n_cells: float | None = None) -> ChtResult:
    """Wie :func:`_solve_cht_once`. Iterativ (Picard), wenn

    * Fluide ``props`` haben (temperaturabhängige Stoffwerte je Zelle aus dem letzten Temperaturfeld),
    * Gase ``condensation`` haben: an Wänden unter dem Taupunkt kondensiert Wasserdampf; die
      Verdampfungswärme wird als Quelle an der Wand frei (Kondensatmenge aus der Wärme-Stoff-Analogie).

    Abbruch, wenn sich der Wärmestrom um weniger als 0,2 % ändert.

    ``stage``: Anteil (von, bis) am Gesamtfortschritt – dann werden je Durchlauf Stufenmeldungen
    (Fortschrittsbalken mit Restzeit) ausgegeben; ``n_cells``: Zellen aller Bereiche (Zeitschätzung)."""
    iterative = (any(getattr(r, "props", None) or getattr(r, "condensation", None) or getattr(r, "second_order", False)
                     for r in fluids) or any(getattr(s, "props", None) for s in solids))
    def progress(k: int, expected: int) -> None:
        if stage is None or on_line is None:
            return
        from cfd_studio.core.cht_workflow import energy_pass_seconds
        from cfd_studio.geometry.cht_geometry import stage_message

        a, b = stage
        if k < expected:                       # geplante Durchläufe gleichmäßig
            f0, f1 = a + (b - a) * k / expected, a + (b - a) * (k + 1) / expected
        else:                                  # zusätzliche Durchläufe: je die Hälfte des Rests
            f0 = b - (b - a) / expected * 0.5 ** (k - expected + 1) * 2
            f1 = b - (b - a) / expected * 0.5 ** (k - expected + 1)
        on_line("CFD Studio: " + stage_message(f0, f1, energy_pass_seconds(n_cells or 1e5, k == 0),
                                               f"Energierechnung, Durchlauf {k + 1}") + "\n")
    if not iterative:
        progress(0, 1)
        return _solve_cht_once(fluids, solids, write, walls, max_outer, contacts, fouling,
                               contact_points=contact_points)
    t_fields, t_sol, q_prev, out, src = None, None, None, None, None
    work: dict = {}                  # Warmstart und AMG-Vorkonditionierer über die Durchläufe
    n_iter = PROPERTY_ITERATIONS + (4 if any(getattr(r, "condensation", None) for r in fluids) else 0)
    for k in range(n_iter):
        progress(k, 3)
        out = _solve_cht_once(fluids, solids, write, walls, max_outer, contacts, fouling, t_fields, src,
                              contact_points=contact_points, work=work, t_solids=t_sol)
        if work.get("amg", {}).pop("clipped", None) and on_line and not work.get("warned"):
            work["warned"] = True
            on_line("Warnung: Temperaturen über/unter den Eintritts- und Randwerten wurden begrenzt – "
                    "Strömung noch nicht auskonvergiert oder stark verzerrte Zellen. Mehr Iterationen "
                    "rechnen bzw. Netz verbessern.\n")
        t_fields = out._fluid_temps
        t_sol = out._solid_temps
        if out._cond_next is not None:       # Kondensationswärme gedämpft nachführen
            src = (out._cond_next if src is None else
                   [0.5 * (a + b) for a, b in zip(src, out._cond_next)])
        q = max(abs(r.heat_flow) for r in out.fluids.values())
        change = abs(q - q_prev) / max(q, 1e-9) if q_prev is not None else None
        if on_line:
            lat = sum(c["latent_heat"] for c in out.condensation.values())
            on_line(f"Energie (Stoffwerte/Kondensation/2. Ordnung), Durchlauf {k + 1}: Wärmestrom {q:.1f} W"
                    + (f", davon Kondensation {lat:.1f} W" if out.condensation else "")
                    + (f" (Änderung {change * 100:.2f} %)" if change is not None else "") + "\n")
        if change is not None and change < PROPERTY_TOLERANCE and k >= (1 if not any(
                getattr(r, "condensation", None) for r in fluids) else 2):
            break
        q_prev = q
    out.property_iterations = k + 1
    out.cond_sources = src            # Kondensationswärme je Festkörperzelle (W), für OpenFOAM (None ohne Kondensation)
    return out


def _solve_cht_once(fluids: list[RegionInput], solids: list[SolidInput], write: bool = True,
                    walls: list | None = None, max_outer: int = 8,
                    contacts: dict[tuple[str, str], float] | None = None,
                    fouling: dict | None = None, t_fields: list | None = None,
                    cond_src: list | None = None, transient: dict | None = None,
                    contact_points: np.ndarray | None = None, work: dict | None = None,
                    t_solids: list | None = None) -> ChtResult:
    """Energie aller Fluide und Festkörper gekoppelt lösen.

    ``walls``: Wandbedingungen (``ChtWallCondition``) für Außenflächen; nicht zugewiesene
    Außenflächen sind adiabat. Bei Strahlung oder natürlicher Konvektion wird der äußere
    Wärmeübergang mit der Oberflächentemperatur nachgeführt (äußere Iteration).
    ``contacts``: Kontaktwiderstand R (m²·K/W) je Paar von Festkörperbereichen (Namen).
    ``work``: Zwischenspeicher über mehrere Aufrufe (Durchläufe, Zeitschritte): letztes Temperaturfeld als
    Startwert und AMG-Vorkonditionierer zum Weiterverwenden."""
    contacts = contacts or {}
    fouling = fouling or {}           # Belag R_f (m²·K/W) je Fluid oder je (Fluid, Festkörperbereich)
    cache = transient.get("cache") if transient is not None else None
    if cache is not None and "regs" in cache:      # instationär: Gleichungssysteme ändern sich nicht
        import copy

        regs, sols = copy.deepcopy(cache["regs"]), cache["sols"]
    else:
        regs = [_assemble(r.case_dir, r.fluid, r.settings, r.turbulent, r.diameter, r.inlet_face_temperature,
                          r.wall_face_tags, props=getattr(r, "props", None),
                          t_cells=t_fields[i] if t_fields is not None else None,
                          flow_scale=getattr(r, "flow_scale", 1.0)) for i, r in enumerate(fluids)]
        sols = [_assemble_solid(s, t_solids[k] if t_solids is not None else None) for k, s in enumerate(solids)]
        if t_fields is not None:           # Konvektion 2. Ordnung: verzögerte Korrektur aus dem letzten Feld
            for i, (r, g) in enumerate(zip(fluids, regs)):
                if getattr(r, "second_order", False) and g.conv is not None and len(t_fields[i]) == g.n_cells:
                    g.rhs = g.rhs + ho_correction(g, t_fields[i])
        if cache is not None:
            import copy

            cache["regs"], cache["sols"] = copy.deepcopy(regs), sols
    sizes = [g.n_cells for g in regs] + [s.n_cells for s in sols]
    offsets = np.cumsum([0] + sizes)
    n_f = len(regs)
    # Toleranz für gleiche Mittelpunkte: Bruchteil der typischen Flächengröße
    all_area = np.concatenate([g.area_w for g in regs] + [s.barea for s in sols])
    tol = 1e-3 * float(np.sqrt(np.median(all_area)))

    rows, cols, vals = [], [], []
    links = []        # (Bereich a, Bereich b, Zellen a, Zellen b, G, Flächen a (Fluid) oder None)
    masks = [np.zeros(len(g.area_w), dtype=bool) for g in regs]
    used = [np.zeros(len(s.bfaces), dtype=bool) for s in sols]
    # Inseln über die CAD-Kontaktfläche ankoppeln; dort keine Kopplung an den (künstlichen) Fluidspalt
    bridged, bridge_links, bridge_info = _island_bridges(sols, contact_points, tol)
    for i, g in enumerate(regs):
        for k, s in enumerate(sols):
            fi, sj = _match(g.centre_w, s.bcentre, tol)
            keep = ~masks[i][fi] & ~bridged[k][sj]
            fi, sj = fi[keep], sj[keep]
            if not len(fi):
                continue
            lam = s.lam_b[sj]
            area = g.area_w[fi]
            r_f = max(fouling.get((fluids[i].name, s.spec.name), fouling.get(fluids[i].name, 0.0)), 0.0)
            gval = area / (1.0 / g.h_w[fi] + r_f + s.bdist[sj] / lam)
            masks[i][fi] = True
            used[k][sj] = True
            links.append((i, n_f + k, g.p_w[fi], s.bcells[sj], gval, fi))
    for k, b in enumerate(bridged):            # überbrückte Flächen: keine weitere Kopplung/Randbedingung
        used[k] |= b
    for k1, k2, c1, c2, gval in bridge_links:
        links.append((n_f + k1, n_f + k2, c1, c2, gval, None))
    for k1 in range(len(sols)):
        for k2 in range(k1 + 1, len(sols)):
            s1, s2 = sols[k1], sols[k2]
            free1 = np.nonzero(~used[k1])[0]
            free2 = np.nonzero(~used[k2])[0]
            a_i, b_i = _match(s1.bcentre[free1], s2.bcentre[free2], tol)
            if not len(a_i):
                continue
            f1, f2 = free1[a_i], free2[b_i]
            r_c = contacts.get((s1.spec.name, s2.spec.name), contacts.get((s2.spec.name, s1.spec.name), 0.0))
            gval = s1.barea[f1] / (s1.bdist[f1] / s1.lam_b[f1] + s2.bdist[f2] / s2.lam_b[f2] + r_c)
            used[k1][f1] = True
            used[k2][f2] = True
            links.append((n_f + k1, n_f + k2, s1.bcells[f1], s2.bcells[f2], gval, None))
    if not any(a < n_f for a, *_ in links):
        raise ValueError("Keine Grenzfläche zwischen Fluid und Festkörper gefunden")
    # Außenflächen mit Wandbedingung: (Bereich, Zellen, Flächen, Fläche, Serienwiderstand, Bedingung, Fluid-Flächen)
    bcs = []
    for w in walls or []:
        for k, s in enumerate(sols):
            sel = np.nonzero(~used[k] & np.isin(s.bpatch, list(w.targets)))[0]
            if len(sel):
                used[k][sel] = True
                bcs.append((n_f + k, s.bcells[sel], s.barea[sel], s.bdist[sel] / s.lam_b[sel], w, None))
        for i, (g, spec) in enumerate(zip(regs, fluids)):
            if f"fluid:{spec.name}" not in w.targets:
                continue
            sel = np.nonzero(~masks[i])[0]
            if len(sel):
                masks[i][sel] = True
                bcs.append((i, g.p_w[sel], g.area_w[sel], 1.0 / g.h_w[sel] + max(fouling.get(spec.name, 0.0), 0.0),
                            w, sel))
    for g, m in zip(regs, masks):
        _remove_wall_bc(g, m)
    for a_reg, b_reg, ca, cb, gval, _ in links:
        ia, ib = offsets[a_reg] + ca, offsets[b_reg] + cb
        rows += [ia, ib, ia, ib]
        cols += [ia, ib, ib, ia]
        vals += [gval, gval, -gval, -gval]
    n = int(offsets[-1])
    a = sp.block_diag([g.a for g in regs] + [s.a for s in sols], format="csr")
    a = a + sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n))
    a = a.tocsr()
    rhs0 = np.concatenate([g.rhs for g in regs]
                          + [s.spec.heat_power * s.volumes / max(float(s.volumes.sum()), 1e-30)
                             + (cond_src[k] if cond_src is not None else 0.0) for k, s in enumerate(sols)])
    if transient is not None:          # implizites Euler-Verfahren: (C/Δt)·(T − T_alt)
        cap = np.concatenate([g.fluid.density * g.fluid.cp * g.volumes for g in regs]
                             + [s.volumes * s.spec.heat_capacity for s in sols])
        c_dt = cap / transient["dt"]
        a = (a + sp.diags(c_dt)).tocsr()
        rhs0 = rhs0 + c_dt * transient["t_old"]
    guess = float(np.mean(np.concatenate([g.t_in for g in regs])))
    t_all = np.concatenate([g.t_in for g in regs])
    lo, hi = float(t_all.min()), float(t_all.max())
    for _, _, _, _, w, _ in bcs:          # vorgegebene Temperaturen/Umgebung erweitern den Wertebereich
        if w.kind in ("temperature", "convection"):
            t_ref = w.temperature if w.kind == "temperature" else w.ambient
            lo, hi = min(lo, t_ref), max(hi, t_ref)
    bounds = (None if any(w.kind in ("heat_flux", "heat_flow") for *_, w, _ in bcs)
              or any(s.spec.heat_power for s in sols) or cond_src is not None or transient is not None
              else (lo, hi))
    # äußerer Wärmeübergang je Bedingung: Startwert bei der mittleren Bereichstemperatur
    t_mean = float(np.mean(np.concatenate([g.t_in for g in regs])))
    h_out = [w.outer_htc(np.full(len(ar), t_mean)) if w.kind == "convection" else None
             for _, _, ar, _, w, _ in bcs]
    n_outer = max_outer if any(w.iterative for *_, w, _ in bcs) else 1
    if work is None and transient is not None:
        work = transient.get("cache")
    prev = work.get("temp") if work is not None else None
    if prev is not None and len(prev) == n:          # Warmstart vom letzten Durchlauf/Zeitschritt
        guess = prev
    amg_cache = work.setdefault("amg", {}) if work is not None else None
    temp = None
    for it in range(n_outer):
        rows_b, diag_b = [], []
        rhs = rhs0.copy()
        gs, trefs = [], []
        for (reg_i, cells, ar, r_in, w, _), ho in zip(bcs, h_out):
            idx = offsets[reg_i] + cells
            g_bc, t_ref = _wall_coefficients(w, ar, r_in, ho)
            gs.append(g_bc)
            trefs.append(t_ref)
            if g_bc is not None:
                rows_b.append(idx)
                diag_b.append(g_bc)
                np.add.at(rhs, idx, g_bc * t_ref)
            else:                     # Wärmestrom vorgegeben
                np.add.at(rhs, idx, t_ref)
        a_it = a
        if rows_b:
            d = np.zeros(n)
            np.add.at(d, np.concatenate(rows_b), np.concatenate(diag_b))
            a_it = (a + sp.diags(d)).tocsr()
        t_prev = temp
        temp = _solve_linear(a_it, rhs, guess if temp is None else temp, bounds=bounds, cache=amg_cache)
        if n_outer == 1:
            break
        change = 0.0
        for j, ((reg_i, cells, ar, r_in, w, _), g_bc) in enumerate(zip(bcs, gs)):
            if not w.iterative:
                continue
            t_s = _outer_surface_temperature(w, temp[offsets[reg_i] + cells], ar, r_in, h_out[j], g_bc)
            new = w.outer_htc(t_s)
            change = max(change, float(np.max(np.abs(new - h_out[j]) / h_out[j])))
            h_out[j] = 0.5 * (h_out[j] + new)            # gedämpft
        if t_prev is not None and change < 0.01:     # 1 % Änderung von h_außen: Wärmestrom praktisch fest
            break
    if work is not None:
        work["temp"] = temp
    wall_flows = []
    wall_q = {}                        # (Bereich, Fluid-Flächen) → Wärmestrom je Fläche für die Bilanz
    for j, ((reg_i, cells, ar, r_in, w, fsel), g_bc, t_ref) in enumerate(zip(bcs, gs, trefs)):
        t_c = temp[offsets[reg_i] + cells]
        q = g_bc * (t_ref - t_c) if g_bc is not None else t_ref.copy()
        t_body = t_c + q * r_in                       # Körper- bzw. Wandoberfläche
        if w.kind == "convection":
            t_out = _outer_surface_temperature(w, t_c, ar, r_in, h_out[j], g_bc)
            h_mean = float(np.sum(h_out[j] * ar) / ar.sum())
        else:
            t_out, h_mean = t_body + q * max(w.contact_resistance, 0.0), None
        if fsel is not None:
            wall_q[(reg_i, j)] = (fsel, q)
        prev = next((x for x in wall_flows if x.name == w.name), None)
        a_sum, q_sum = float(ar.sum()), float(q.sum())
        if prev is None:
            wall_flows.append(WallFlow(w.name, w.kind, q_sum, a_sum, float(np.sum(t_out * ar) / a_sum),
                                       float(np.sum(t_body * ar) / a_sum), h_mean))
        else:                          # mehrere Bereiche einer Bedingung zusammenfassen
            tot = prev.area + a_sum
            prev.surface_temperature = (prev.surface_temperature * prev.area + float(np.sum(t_out * ar))) / tot
            prev.body_temperature = (prev.body_temperature * prev.area + float(np.sum(t_body * ar))) / tot
            if h_mean is not None and prev.htc_outer is not None:
                prev.htc_outer = (prev.htc_outer * prev.area + h_mean * a_sum) / tot
            prev.heat_flow += q_sum
            prev.area = tot

    q_wall = [np.zeros(len(g.area_w)) for g in regs]
    flows: dict[tuple[str, str], list[float]] = {}     # Q, A, Σ T_w·A, Σ h·A
    names = [r.name for r in fluids] + [s.name for s in solids]
    for a_reg, b_reg, ca, cb, gval, fi in links:
        q = gval * (temp[offsets[b_reg] + cb] - temp[offsets[a_reg] + ca])     # in a hinein
        if fi is not None:
            np.add.at(q_wall[a_reg], fi, q)
            g = regs[a_reg]
            a_f, h_f = g.area_w[fi], g.h_w[fi]
            area = float(a_f.sum())
            # Wandtemperatur auf der Fluidseite (bei Verschmutzung: Oberfläche des Belags)
            t_w = temp[offsets[a_reg] + ca] + q / (h_f * a_f)
            tw_a, h_a = float(np.sum(t_w * a_f)), float(np.sum(h_f * a_f))
        else:
            area = float(sols[a_reg - n_f].barea[np.isin(sols[a_reg - n_f].bcells, ca)].sum())
            t_w = 0.5 * (temp[offsets[a_reg] + ca] + temp[offsets[b_reg] + cb])
            tw_a, h_a = float(np.sum(t_w) / max(len(t_w), 1) * area), math.nan
        key = (names[a_reg], names[b_reg])
        flows.setdefault(key, [0.0, 0.0, 0.0, 0.0])
        flows[key][0] += float(q.sum())
        flows[key][1] += area
        flows[key][2] += tw_a
        flows[key][3] += h_a
    for (reg_i, _), (fsel, q) in wall_q.items():      # Fluidwände mit Bedingung: in die Wandbilanz
        np.add.at(q_wall[reg_i], fsel, q)
    results = {spec.name: _evaluate(g, temp[offsets[k]:offsets[k + 1]], q_wall[k], write)
               for k, (g, spec) in enumerate(zip(regs, fluids))}
    solid_res = {}
    for k, s in enumerate(sols):
        t = temp[offsets[n_f + k]:offsets[n_f + k + 1]]
        solid_res[s.spec.name] = SolidResult(float(t.min()), float(t.max()), float(t.mean()), s.n_cells)  # Zellmittel
        if write:
            _write_solid_temperature(s, t)
    ifl = []
    for (a, b), v in flows.items():
        r_c = contacts.get((a, b), contacts.get((b, a), 0.0))
        ifl.append(InterfaceFlow(a, b, v[0], v[1], v[2] / v[1] if v[1] > 0 else None,
                                 v[3] / v[1] if v[1] > 0 and math.isfinite(v[3]) else None, r_c,
                                 abs(v[0]) * r_c / v[1] if r_c > 0 and v[1] > 0 else None))
    out = ChtResult(results, solid_res, ifl,
                    balance_error=max(abs(r.balance_error) for r in results.values()),
                    unmatched_fluid_area={spec.name: float(g.area_w[~m].sum())
                                          for g, m, spec in zip(regs, masks, fluids)},
                    walls=wall_flows)
    out._fluid_temps = [temp[offsets[k]:offsets[k + 1]].copy() for k in range(n_f)]
    out._solid_temps = [temp[offsets[n_f + k]:offsets[n_f + k + 1]].copy() for k in range(len(sols))]
    out._temp_all, out._offsets = temp, offsets
    out.island_bridges = bridge_info
    out._cond_next, out.condensation = _condensation(fluids, regs, sols, links, temp, offsets, n_f, cond_src)
    out._latent = (float(sum(float(np.sum(c)) for c in cond_src)) if cond_src is not None else 0.0)
    # Gesamtbilanz: was die Fluide aufnehmen/abgeben, muss sich ausgleichen
    out._sources = sols                                 # Wärmequellen für die Bilanz
    if len(fluids) == 2:
        _metrics(out, regs, fluids)
    return out


ISLAND_MIN_CELLS = 50
BRIDGE_REACH_CELLS = 6.0      # Reichweite Kontaktfläche ↔ Netzrand in Zellgrößen der Insel
MAX_CONTACT_SAMPLES = 200_000


def _sample_contact(contact: np.ndarray, h: float) -> tuple[np.ndarray, np.ndarray | None]:
    """Kontaktfläche als Punkte mit Flächengewicht: Dreiecke (n, 3, 3) werden so unterteilt, dass die
    Teildreiecke etwa die Zellgröße ``h`` haben (Schwerpunkt, Fläche); einzelne Punkte (n, 3) haben
    kein Gewicht (``None``)."""
    if contact.ndim != 3:
        return contact, None
    a, b, c = contact[:, 0], contact[:, 1], contact[:, 2]
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    edge = np.max([np.linalg.norm(b - a, axis=1), np.linalg.norm(c - b, axis=1), np.linalg.norm(a - c, axis=1)], axis=0)
    levels = np.clip(np.ceil(edge / max(h, 1e-12)), 1, 64).astype(int)
    while int((levels ** 2).sum()) > MAX_CONTACT_SAMPLES and levels.max() > 1:
        levels = np.maximum(1, levels // 2)
    pts, w = [], []
    for n in np.unique(levels):
        sel = levels == n
        # Schwerpunkte der n² Teildreiecke in baryzentrischen Koordinaten
        bary = []
        for i in range(n):
            for j in range(n - i):
                bary.append(((i + 1 / 3) / n, (j + 1 / 3) / n))              # aufrecht
                if i + j < n - 1:
                    bary.append(((i + 2 / 3) / n, (j + 2 / 3) / n))          # umgekehrt
        u = np.array(bary)
        pa, pb, pc = a[sel], b[sel], c[sel]
        p = pa[:, None, :] + u[None, :, :1] * (pb - pa)[:, None, :] + u[None, :, 1:] * (pc - pa)[:, None, :]
        pts.append(p.reshape(-1, 3))
        w.append(np.repeat(area[sel] / n ** 2, len(u)))
    return np.concatenate(pts), np.concatenate(w)


def _island_bridges(sols, contact_points: np.ndarray, tol: float) -> tuple[list[np.ndarray], list, list[dict]]:
    """Festkörper-Inseln über die CAD-Kontaktfläche ankoppeln.

    Eine Insel ist ein Teil eines Festkörperbereichs ohne Zellverbindung zum Rest: Die Kontaktfläche
    zwischen zwei Bauteilen wurde im Netz als Fluidspalt aufgelöst (z. B. eine dünne Kappe auf feinen
    Netzen). Im realen Bauteil ist dort kein Spalt. Daher wird jede Stelle der CAD-Kontaktfläche
    (``contact_points``: Dreiecke (n, 3, 3) oder Punkte (n, 3)) in Reichweite der Insel mit der
    nächsten Inselrandfläche auf der einen und der nächsten Festkörper-Randfläche außerhalb der Insel
    auf der anderen Seite verbunden. Leitwert je Kontaktstück mit der Fläche A (bei Dreiecken die
    CAD-Fläche, bei Punkten die Randfläche anteilig):
    G = A / ((d₁ + a₁)/λ₁ + (d₂ + a₂)/λ₂), d Normalabstand Randfläche–Kontakt, a Abstand
    Zellmitte–Randfläche – der Spalt zählt also als Werkstoff.
    Liefert (Masken der überbrückten Randflächen je Festkörper, Verbindungen, Kennwerte)."""
    from scipy.sparse.csgraph import connected_components

    masks = [np.zeros(len(s.bfaces), dtype=bool) for s in sols]
    links, info = [], []
    if contact_points is None or len(contact_points) == 0 or not sols:
        return masks, links, info
    contact = np.asarray(contact_points, dtype=float)
    owners = np.concatenate([np.full(len(s.bfaces), k) for k, s in enumerate(sols)])
    index = np.concatenate([np.arange(len(s.bfaces)) for s in sols])
    centres = np.concatenate([s.bcentre for s in sols])
    normals = np.concatenate([s.bnormal for s in sols])
    for k, s in enumerate(sols):
        m = s.mesh
        n_int = len(m.neighbour)
        g = sp.coo_matrix((np.ones(n_int, dtype=np.int8), (m.owner[:n_int], m.neighbour)), shape=(s.n_cells, s.n_cells))
        nc, lab = connected_components(g, directed=False)
        if nc <= 1:
            continue
        sizes = np.bincount(lab)
        main = int(np.argmax(sizes))
        for comp in range(nc):
            if comp == main or sizes[comp] < ISLAND_MIN_CELLS:
                continue
            isl = np.nonzero(lab[s.bcells] == comp)[0]
            entry = {"region": s.spec.name, "cells": int(sizes[comp]), "faces": 0, "area": 0.0, "contact_area": 0.0,
                     "centroid": [float(x) for x in s.centres[lab == comp].mean(axis=0)]}
            info.append(entry)
            h = float(np.median(np.sqrt(s.barea[isl])))
            reach = BRIDGE_REACH_CELLS * h + tol
            # nur Kontaktstücke in der Nähe der Insel betrachten
            if contact.ndim == 3:
                lo, hi = s.bcentre[isl].min(axis=0) - reach, s.bcentre[isl].max(axis=0) + reach
                near_box = np.all((contact.max(axis=1) >= lo) & (contact.min(axis=1) <= hi), axis=1)
                pts, w = _sample_contact(contact[near_box], h)
            else:
                pts, w = _sample_contact(contact, h)
            if not len(pts):
                continue
            d1, j1 = cKDTree(s.bcentre[isl]).query(pts, distance_upper_bound=reach)
            ok = np.isfinite(d1)
            outside = ~((owners == k) & np.isin(index, isl))
            d2, j2 = cKDTree(centres[outside]).query(pts[ok], distance_upper_bound=reach)
            sel = np.nonzero(ok)[0]
            ok2 = np.isfinite(d2)
            sel, j2 = sel[ok2], j2[ok2]
            if not len(sel):
                continue
            f1 = isl[j1[sel]]
            p_out = np.nonzero(outside)[0][j2]
            k2, f2 = owners[p_out], index[p_out]
            p = pts[sel]
            v1, v2 = s.bcentre[f1] - p, centres[p_out] - p
            # Insel und Partner auf verschiedenen Seiten der Kontaktfläche, Flächen einander zugewandt
            facing = (np.einsum("ij,ij->i", v1, v2) < 0) & (np.einsum("ij,ij->i", s.bnormal[f1], normals[p_out]) <= -0.5)
            if not facing.any():
                continue
            p, f1, k2, f2, v1, v2 = p[facing], f1[facing], k2[facing], f2[facing], v1[facing], v2[facing]
            n1 = np.abs(np.einsum("ij,ij->i", v1, s.bnormal[f1]))
            n2 = np.abs(np.einsum("ij,ij->i", v2, normals[p_out][facing]))
            if w is None:          # Punkte: Randfläche anteilig auf ihre Punkte verteilen
                cnt = np.bincount(f1, minlength=len(s.bfaces))
                area = s.barea[f1] / cnt[f1]
            else:
                area = w[sel][facing]
            gtot = 0.0
            for kk in np.unique(k2):
                q = k2 == kk
                s2 = sols[int(kk)]
                lam1, lam2 = s.lam_b[f1[q]], s2.lam_b[f2[q]]
                res = (s.bdist[f1[q]] + n1[q]) / lam1 + (n2[q] + s2.bdist[f2[q]]) / lam2
                gq = area[q] / res
                # je Flächenpaar zusammenfassen
                pair, inv = np.unique(np.column_stack([f1[q], f2[q]]), axis=0, return_inverse=True)
                gsum = np.bincount(inv.ravel(), weights=gq, minlength=len(pair))
                gtot += float(gsum.sum())
                links.append((k, int(kk), s.bcells[pair[:, 0]], s2.bcells[pair[:, 1]], gsum))
                masks[k][pair[:, 0]] = True
                masks[int(kk)][pair[:, 1]] = True
            faces = np.unique(f1)
            entry.update(faces=int(len(faces)), area=float(s.barea[faces].sum()), contact_area=float(area.sum()),
                         conductance=gtot)
    return masks, links, info


def solve_cht_transient(fluids: list[RegionInput], solids: list[SolidInput], t_start: np.ndarray,
                        times: list[float], walls: list | None = None,
                        contacts: dict | None = None, fouling: dict | None = None, on_line=None,
                        cancelled=None, profile=None, snapshots: dict | None = None) -> tuple[dict, ChtResult]:
    """Instationäre Energie aller Bereiche (implizites Euler-Verfahren) ab ``t_start`` (alle Zellen,
    Reihenfolge Fluide, dann Festkörper) zu den Zeitpunkten ``times`` (s). Strömungen eingefroren;
    Fluide mit ``flow_scale = 0`` stehen (nur Wärmeleitung). Liefert (Verlauf, letztes Ergebnis);
    Verlauf: {"time": [...], Bereich: {"max": [...], "mean": [...], "min": [...]}}.

    ``profile(t)``: Lastprofil – liefert je Fluidname ``(Strömungsfaktor, Eintrittstemperatur °C)`` zur Zeit ``t``
    (Ende des Zeitschritts); ändert sich ein Wert, werden die Gleichungssysteme neu aufgebaut.
    ``snapshots``: wird gefüllt mit {Zeit: Temperaturen aller Zellen}, dazu ``"_sols"`` (Festkörper-Netze) und
    ``"_offsets"`` – damit lässt sich ein bestimmter Zeitpunkt später ausschreiben."""
    import dataclasses

    names = [r.name for r in fluids] + [s.name for s in solids]
    hist = {"time": [0.0]}
    cache: dict = {}
    t_old = np.asarray(t_start, dtype=float)
    out, t_prev = None, 0.0

    def record(temp, offsets):
        for k, n in enumerate(names):
            seg = temp[offsets[k]:offsets[k + 1]]
            h = hist.setdefault(n, {"max": [], "mean": [], "min": []})
            h["max"].append(float(seg.max()))
            h["mean"].append(float(seg.mean()))
            h["min"].append(float(seg.min()))
    for j, t in enumerate(times):
        if cancelled is not None and cancelled():
            break
        last = j == len(times) - 1
        if profile is not None:
            changed = False
            for r in fluids:
                scale, t_in = profile(t).get(r.name, (r.flow_scale, r.settings.inlet_temperature))
                if scale != r.flow_scale or t_in != r.settings.inlet_temperature:
                    r.flow_scale = float(scale)
                    r.settings = dataclasses.replace(r.settings, inlet_temperature=float(t_in))
                    changed = True
            if changed:
                cache.clear()
        out = _solve_cht_once(fluids, solids, last, walls, 1, contacts, fouling,
                              transient={"dt": t - t_prev, "t_old": t_old, "cache": cache})
        if j == 0:                                  # Anfangszustand zuerst eintragen
            record(t_old, out._offsets)
            if snapshots is not None:
                snapshots[0.0] = np.array(t_old, copy=True)
        t_old, t_prev = out._temp_all, t
        if snapshots is not None:
            snapshots[float(t)] = np.array(t_old, copy=True)
            snapshots["_sols"], snapshots["_offsets"] = cache.get("sols"), out._offsets
        hist["time"].append(float(t))
        record(t_old, out._offsets)
        if on_line:
            hot = max(names, key=lambda n: hist[n]["max"][-1])
            on_line(f"Instationär: t = {t:.0f} s, heißester Bereich {hot} {hist[hot]['max'][-1]:.1f} °C\n")
    return hist, out


def _condensation(fluids, regs, sols, links, temp, offsets, n_f, applied):
    """Kondensation an Fluid-Festkörper-Grenzflächen der Gase mit Wasserdampf.

    Je Wandfläche: Wandtemperatur T_w auf der Gasseite, Stoffübergang nach Chilton-Colburn
    g = α / (c_p·Le^(2/3)), Kondensatstrom ṁ'' = g·(Y_Kern − Y_sat(T_w)) für Y_Kern > Y_sat(T_w) mit
    Y_Kern = min(Y_ein, Y_sat(T_Zelle)). Die Verdampfungswärme r(T_w)·ṁ'' wird im angrenzenden
    Festkörper frei. Insgesamt höchstens der zuströmende Wasserdampf. Liefert (Quellen je
    Festkörperzelle für den nächsten Durchlauf, Kennwerte je Gas)."""
    if not any(getattr(f, "condensation", None) for f in fluids):
        return None, {}
    src = [np.zeros(s.n_cells) for s in sols]
    stats = {}
    for a_reg, b_reg, ca, cb, gval, fi in links:
        if fi is None or a_reg >= n_f:
            continue
        cond = getattr(fluids[a_reg], "condensation", None)
        if not cond:
            continue
        g = regs[a_reg]
        a_f, h_f = g.area_w[fi], g.h_w[fi]
        t_c = temp[offsets[a_reg] + ca]
        q = gval * (temp[offsets[b_reg] + cb] - t_c)        # ins Gas (negativ: Gas gibt ab)
        t_w = t_c + q / (h_f * a_f)
        cp = g.fluid.cp
        if g.props is not None:
            cp = np.asarray(g.props(t_c)[0], dtype=float)
        gm = h_f / (cp * LEWIS ** (2.0 / 3.0))
        p, m_dry, y_in = cond["p"], cond["m_dry"], cond["y_in"]
        y_w = vapour_mass_fraction(t_w, p, m_dry)
        y_b = np.minimum(y_in, vapour_mass_fraction(t_c, p, m_dry))
        mdot = np.maximum(gm * (y_b - y_w), 0.0) * a_f        # kg/s je Fläche
        st = stats.setdefault(fluids[a_reg].name, {"m": [], "q": [], "a": [], "k": [], "cb": [],
                                                   "inflow": cond["vapour_flow"]})
        st["m"].append(mdot)
        st["q"].append(mdot * latent_heat(t_w))
        st["a"].append(np.where(mdot > 0, a_f, 0.0))
        st["k"].append(b_reg - n_f)
        st["cb"].append(cb)
    out = {}
    for name, st in stats.items():
        m_tot = float(sum(float(m.sum()) for m in st["m"]))
        scale = min(1.0, st["inflow"] / m_tot) if m_tot > 0 else 1.0     # nicht mehr als zuströmt
        for qf, k, cb in zip(st["q"], st["k"], st["cb"]):
            np.add.at(src[k], cb, qf * scale)
        out[name] = {"condensate_kg_h": m_tot * scale * 3600.0,
                     "latent_heat": float(sum(float(x.sum()) for x in st["q"])) * scale,
                     "area": float(sum(float(x.sum()) for x in st["a"])),
                     "vapour_inflow_kg_h": st["inflow"] * 3600.0,
                     "share": m_tot * scale / st["inflow"] if st["inflow"] > 0 else 0.0,
                     "limited": scale < 1.0}
    return src, out


def _metrics(out: ChtResult, regs, specs) -> None:
    r = out.fluids
    caps = {s.name: float(np.sum(np.maximum(-g.f_in, 0.0))) for s, g in zip(specs, regs)}
    hot, cold = sorted(r, key=lambda n: r[n].inlet_temperature, reverse=True)
    th_in, th_out = r[hot].inlet_temperature, r[hot].outlet_temperature
    tc_in, tc_out = r[cold].inlet_temperature, r[cold].outlet_temperature
    q = r[cold].heat_flow
    c_min = min(caps.values())
    out.hot, out.cold, out.heat_flow = hot, cold, q
    if th_in - tc_in > 0 and c_min > 0:
        out.effectiveness = q / (c_min * (th_in - tc_in))
    d1, d2 = th_in - tc_out, th_out - tc_in
    if d1 > 0 and d2 > 0:
        out.lmtd = (d1 - d2) / math.log(d1 / d2) if abs(d1 - d2) > 1e-9 * max(d1, 1.0) else d1
        if c_min > 0:
            out.ntu = q / out.lmtd / c_min
    q_hot, q_cold = -r[hot].heat_flow, r[cold].heat_flow
    q_walls = sum(w.heat_flow for w in out.walls)       # über Außenflächen zugeführt (+) bzw. verloren (−)
    q_walls += sum(s.spec.heat_power for s in getattr(out, "_sources", []))   # Wärmequellen in Festkörpern
    q_walls += getattr(out, "_latent", 0.0)                                   # Kondensationswärme an den Wänden
    out.balance_error = max(out.balance_error, abs(q_hot - q_cold + q_walls) / max(abs(q_cold), 1e-9))


def _wall_coefficients(w, area: np.ndarray, r_in: np.ndarray, h_out: np.ndarray | None):
    """Leitwert G (W/K) je Fläche und Bezugstemperatur; bei vorgegebenem Wärmestrom (G = None)
    statt der Bezugstemperatur der Wärmestrom je Fläche (W, + = in das Modell)."""
    if w.kind == "temperature":
        return area / (r_in + max(w.contact_resistance, 0.0)), np.full(len(area), w.temperature)
    if w.kind == "convection":
        r = r_in + w.series_resistance() + 1.0 / (h_out * w.area_ratio())
        return area / r, np.full(len(area), w.ambient)
    if w.kind == "heat_flux":
        return None, w.heat_flux * area
    if w.kind == "heat_flow":
        return None, w.heat_flow * area / max(float(area.sum()), 1e-30)
    return area * 0.0, np.zeros(len(area))           # adiabat


def _outer_surface_temperature(w, t_cell, area, r_in, h_out, g_bc) -> np.ndarray:
    """Temperatur der äußersten Oberfläche (Dämmung außen) aus dem Wärmestrom durch die Schichten."""
    q_flux = g_bc / area * (w.ambient - t_cell)       # W/m², + = hinein
    return w.ambient - q_flux / (h_out * w.area_ratio())


def _write_solid_temperature(s: _Solid, t: np.ndarray) -> None:
    from cfd_studio.solver.energy import _write_scalar

    tdir = s.spec.case_dir / "0"
    tdir.mkdir(parents=True, exist_ok=True)
    _write_scalar(tdir, "T", "[0 0 0 1 0 0 0]", "Temperatur in °C", s.mesh, t, {})
