"""Gekoppelte Wärmeübertragung zwischen mehreren Fluidbereichen (Wärmetauscher).

Jeder Fluidbereich hat sein eigenes, unabhängig berechnetes Strömungsfeld.
Die Energiegleichungen aller Bereiche werden in **einem** Gleichungssystem
gelöst. Wandflächen zweier Bereiche, die sich gegenüberliegen (Abstand
höchstens ``max_gap``, Normalen entgegengesetzt), bilden eine Trennwand.
Über jede Netzfläche f der Trennwand fließt

    Q_f = G_f · (T_B − T_A),
    1/G_f = 1/(h_A·A_f) + t_f/(λ_W·A_m) + 1/(h_B·A_f·r)

mit den Wärmeübergangszahlen beider Seiten (Wandfunktion bzw. λ/y), der
Wanddicke t_f = Abstand der gegenüberliegenden Flächen, dem Flächenverhältnis
r = A_B/A_A der Trennwand (gekrümmte Wände, z. B. Rohr innen/außen) und
A_m = A_f·(1 + r)/2. Derselbe Wärmestrom geht auf der anderen Seite ab –
die Kopplung ist exakt energieerhaltend.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import numpy as np
import scipy.sparse as sp

from cfd_studio.solver.energy import CODE_COUPLED, EnergyResult, _assemble, _evaluate, _solve_linear

WALL_MATERIALS = {          # Wärmeleitfähigkeit λ in W/(m·K), Richtwerte bei 20 °C
    "Kupfer": 380.0,
    "Aluminium": 200.0,
    "Stahl": 50.0,
    "Edelstahl": 15.0,
    "Titan": 20.0,
    "Kunststoff (PE/PP)": 0.3,
}


@dataclass
class RegionInput:
    name: str
    case_dir: object
    fluid: object
    settings: object                 # ThermalSettings des Bereichs (Einlasstemperatur, äußere Wände)
    turbulent: bool
    diameter: float
    inlet_face_temperature: np.ndarray | None = None
    wall_face_tags: np.ndarray | None = None
    props: object = None             # Stoffwerte(T) → (c_p, λ, μ) je Zelle; None = konstant
    condensation: dict | None = None  # Gas mit Wasserdampf: {"p", "m_dry", "y_in", "vapour_flow" (kg/s)}
    flow_scale: float = 1.0           # 0 = Fluid steht (Pumpe/Gebläse aus, nur instationär sinnvoll)
    second_order: bool = False        # Konvektion 2. Ordnung (verzögerte Korrektur, iterativ)


@dataclass
class Interface:
    region_a: str
    region_b: str
    heat_flow: float          # W von B nach A (positiv: A wird erwärmt)
    area_a: float             # m², Trennwandfläche auf Seite A
    area_b: float
    thickness: float          # m, flächengemittelte Wanddicke
    ua: float                 # W/K, Wärmedurchgang der Trennwand (Summe G_f)


@dataclass
class ExchangerResult:
    regions: dict[str, EnergyResult]
    interfaces: list[Interface]
    wall_conductivity: float
    heat_flow: float | None = None          # W, vom warmen zum kalten Bereich (zwei Bereiche)
    effectiveness: float | None = None      # ε = Q / (C_min·ΔT_max)
    ntu: float | None = None                # UA / C_min (UA aus Gegenstrom-LMTD)
    lmtd: float | None = None               # K, Gegenstrom
    hot: str | None = None
    cold: str | None = None
    balance_error: float = 0.0              # größter relativer Bilanzfehler der Bereiche

    def to_dict(self) -> dict:
        d = asdict(self)
        d["regions"] = {k: v.to_dict() for k, v in self.regions.items()}
        return d


def _interface_masks(reg_a, reg_b, max_gap: float):
    """Wandflächen beider Bereiche an der gemeinsamen Trennwand und Zuordnung A → B."""
    from scipy.spatial import cKDTree

    tree_b = cKDTree(reg_b.centre_w)
    d_ab, k_ab = tree_b.query(reg_a.centre_w)
    facing_ab = np.einsum("ij,ij->i", reg_a.normal_w, reg_b.normal_w[k_ab]) < -0.5
    mask_a = (d_ab <= max_gap) & facing_ab
    tree_a = cKDTree(reg_a.centre_w)
    d_ba, k_ba = tree_a.query(reg_b.centre_w)
    facing_ba = np.einsum("ij,ij->i", reg_b.normal_w, reg_a.normal_w[k_ba]) < -0.5
    mask_b = (d_ba <= max_gap) & facing_ba
    return mask_a, mask_b, k_ab, d_ab, k_ba, d_ba


def _remove_wall_bc(reg, mask: np.ndarray) -> None:
    """Randbedingung der Trennwandflächen aus dem Bereichssystem herausnehmen."""
    if not mask.any():
        return
    n = reg.n_cells
    diag = np.zeros(n)
    rhs = np.zeros(n)
    sel_t = mask & (reg.code == 0)
    sel_c = mask & (reg.code == 2)
    sel_q = mask & (reg.code == 1)
    np.add.at(diag, reg.p_w[sel_t], (reg.h_w * reg.area_w)[sel_t])
    np.add.at(rhs, reg.p_w[sel_t], (reg.h_w * reg.area_w * reg.tw_f)[sel_t])
    np.add.at(diag, reg.p_w[sel_c], (reg.h_eff * reg.area_w)[sel_c])
    np.add.at(rhs, reg.p_w[sel_c], (reg.h_eff * reg.area_w)[sel_c] * reg.settings.ambient_temperature)
    np.add.at(rhs, reg.p_w[sel_q], (reg.qw_f * reg.area_w)[sel_q])
    reg.a = (reg.a - sp.diags(diag)).tocsr()
    reg.rhs = reg.rhs - rhs
    reg.code = reg.code.copy()
    reg.code[mask] = CODE_COUPLED


def solve_exchanger(regions: list[RegionInput], wall_conductivity: float, max_gap: float = 0.01,
                    write: bool = True) -> ExchangerResult:
    """Energiegleichungen aller Bereiche gekoppelt lösen."""
    if len(regions) < 2:
        raise ValueError("Für einen Wärmetauscher werden mindestens zwei Fluidbereiche benötigt")
    if wall_conductivity <= 0:
        raise ValueError("Wärmeleitfähigkeit der Trennwand muss positiv sein")
    regs = [_assemble(r.case_dir, r.fluid, r.settings, r.turbulent, r.diameter, r.inlet_face_temperature,
                      r.wall_face_tags) for r in regions]
    offsets = np.cumsum([0] + [g.n_cells for g in regs])
    rows, cols, vals = [], [], []
    couplings = []        # (i, j, Flächen von i, Ziel-Flächen in j, G, Wanddicke)
    masks = [np.zeros(len(g.area_w), dtype=bool) for g in regs]
    for ii in range(len(regs)):
        for jj in range(ii + 1, len(regs)):
            mask_a, mask_b, k_ab, d_ab, k_ba, d_ba = _interface_masks(regs[ii], regs[jj], max_gap)
            if not mask_a.any() or not mask_b.any():
                continue
            masks[ii] |= mask_a
            masks[jj] |= mask_b
            # von der feiner vernetzten Seite (i) aus zuordnen: jede feine Wandzelle erhält ihren
            # Anteil, jede grobe Zelle mehrere – sonst bleiben feine Zellen ohne Wärmezufuhr
            if mask_b.sum() > mask_a.sum():
                i, j, mask_i, mask_j, k_ij, d_ij = jj, ii, mask_b, mask_a, k_ba, d_ba
            else:
                i, j, mask_i, mask_j, k_ij, d_ij = ii, jj, mask_a, mask_b, k_ab, d_ab
            fi = np.nonzero(mask_i)[0]
            fj = k_ij[fi]
            a_i = regs[i].area_w[fi]
            ratio = float(regs[j].area_w[mask_j].sum() / regs[i].area_w[mask_i].sum())
            thick = np.maximum(d_ij[fi], 1e-5)
            r_tot = (1.0 / (regs[i].h_w[fi] * a_i) + thick / (wall_conductivity * a_i * 0.5 * (1.0 + ratio))
                     + 1.0 / (regs[j].h_w[fj] * a_i * ratio))
            g = 1.0 / r_tot
            ci = offsets[i] + regs[i].p_w[fi]
            cj = offsets[j] + regs[j].p_w[fj]
            rows += [ci, cj, ci, cj]
            cols += [ci, cj, cj, ci]
            vals += [g, g, -g, -g]
            couplings.append((i, j, fi, fj, g, thick, mask_i, mask_j))
    if not couplings:
        raise ValueError(f"Keine gemeinsame Trennwand gefunden (Abstand der Wände > {max_gap * 1000:g} mm?)")
    for g_reg, m in zip(regs, masks):
        _remove_wall_bc(g_reg, m)
    n = int(offsets[-1])
    a = sp.block_diag([g.a for g in regs], format="csr")
    a = a + sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n))
    rhs = np.concatenate([g.rhs for g in regs])
    guess = float(np.mean(np.concatenate([g.t_in for g in regs])))
    temp = _solve_linear(a.tocsr(), rhs, guess)

    q_wall = [np.zeros(len(g.area_w)) for g in regs]
    interfaces = []
    for i, j, fi, fj, g, thick, mask_i, mask_j in couplings:
        ti = temp[offsets[i] + regs[i].p_w[fi]]
        tj = temp[offsets[j] + regs[j].p_w[fj]]
        q = g * (tj - ti)                          # in Bereich i hinein
        np.add.at(q_wall[i], fi, q)
        np.add.at(q_wall[j], fj, -q)
        a_i = float(regs[i].area_w[mask_i].sum())
        interfaces.append(Interface(regions[i].name, regions[j].name, float(q.sum()), a_i,
                                    float(regs[j].area_w[mask_j].sum()),
                                    float(np.sum(thick * regs[i].area_w[fi]) / max(regs[i].area_w[fi].sum(), 1e-30)),
                                    float(g.sum())))
    results = {}
    for k, (g_reg, spec) in enumerate(zip(regs, regions)):
        results[spec.name] = _evaluate(g_reg, temp[offsets[k]:offsets[k + 1]], q_wall[k], write)
    out = ExchangerResult(results, interfaces, wall_conductivity,
                          balance_error=max(abs(r.balance_error) for r in results.values()))
    if len(regions) == 2:
        _exchanger_metrics(out, regs, regions)
    return out


def _exchanger_metrics(out: ExchangerResult, regs, specs) -> None:
    """ε, NTU und LMTD für zwei Bereiche (warm/kalt nach Einlasstemperatur)."""
    r = out.regions
    names = [s.name for s in specs]
    caps = {s.name: float(np.sum(np.maximum(-g.f_in, 0.0))) for s, g in zip(specs, regs)}   # ṁ·c_p in W/K
    hot, cold = sorted(names, key=lambda n: r[n].inlet_temperature, reverse=True)
    th_in, th_out = r[hot].inlet_temperature, r[hot].outlet_temperature
    tc_in, tc_out = r[cold].inlet_temperature, r[cold].outlet_temperature
    q = r[cold].heat_flow
    c_min = min(caps.values())
    dt_max = th_in - tc_in
    out.hot, out.cold, out.heat_flow = hot, cold, q
    if dt_max > 0 and c_min > 0:
        out.effectiveness = q / (c_min * dt_max)
    d1, d2 = th_in - tc_out, th_out - tc_in            # Gegenstrom
    if d1 > 0 and d2 > 0:
        out.lmtd = (d1 - d2) / math.log(d1 / d2) if abs(d1 - d2) > 1e-9 * max(d1, 1.0) else d1
        if c_min > 0:
            out.ntu = q / out.lmtd / c_min


def effectiveness_counterflow(ntu: float, c_ratio: float) -> float:
    """ε-NTU-Beziehung für reinen Gegenstrom (Referenz)."""
    if abs(1.0 - c_ratio) < 1e-9:
        return ntu / (1.0 + ntu)
    e = math.exp(-ntu * (1.0 - c_ratio))
    return (1.0 - e) / (1.0 - c_ratio * e)
