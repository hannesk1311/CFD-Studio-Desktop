"""Wärmeübertragung: Energiegleichung auf dem berechneten Strömungsfeld.

Ablauf: OpenFOAM rechnet die Strömung (simpleFoam); anschließend löst CFD
Studio die stationäre Energiegleichung

    ∇·(ρ c_p u T) − ∇·((λ + ρ c_p ν_t/Pr_t) ∇T) = 0

mit der Finite-Volumen-Methode auf demselben Netz (Flüsse ``phi`` und
turbulente Viskosität ``nut`` aus dem Ergebnis). Konvektion: Upwind;
Diffusion: Zentraldifferenz mit orthogonalem Anteil. Das Gleichungssystem
ist linear und wird direkt bzw. mit BiCGStab gelöst.

Wand: bei Turbulenz thermische Wandfunktion nach Jayatilleke (1969) mit der
Schubspannungsgeschwindigkeit aus der Strömungslösung; laminar λ/y.

Gültigkeit: erzwungene Konvektion mit konstanten Stoffwerten (Einweg-
kopplung). Auftrieb und temperaturabhängige Stoffwerte werden nicht
berücksichtigt – bei großen Temperaturdifferenzen (Gase, ΔT ≳ 30 K) oder
Naturkonvektion ist das Ergebnis nur eine Näherung.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from cfd_studio.physics.materials import Fluid
from cfd_studio.physics.thermal import ThermalSettings
from cfd_studio.solver import foam_io
from cfd_studio.solver.case_generator import PATCH_INLET, PATCH_OUTLET, PATCH_WALL

KAPPA, E_WALL = 0.41, 9.8
C_MU = 0.09
_MODE_CODE = {"temperature": 0, "heat_flux": 1, "convection": 2, "adiabatic": 3}


@dataclass(frozen=True)
class EnergyResult:
    inlet_temperature: float          # °C
    outlet_temperature: float         # °C, massenstromgewichtet
    heat_flow: float                  # W, von der Wand ins Fluid
    heat_flow_balance: float          # W, ṁ·c_p·(T_aus − T_ein)
    balance_error: float              # relativ
    wall_temperature_mean: float      # °C, flächengemittelt
    wall_temperature_max: float       # °C
    heat_transfer_coefficient: float  # W/(m²·K), mittlerer Wert
    nusselt: float                    # mit Bezugsdurchmesser
    temperature_min: float            # °C im Fluid
    temperature_max: float
    wall_area: float                  # m²
    method: str                       # Bezugstemperaturdifferenz
    # je STEP-Wandfläche (nur mit Zuordnung): Fläche, Fläche m², Wärmestrom W, mittlere Wandtemperatur °C
    wall_faces: tuple = ()

    def to_dict(self) -> dict:
        d = asdict(self)
        d["wall_faces"] = [dict(face=f, area=a, heat_flow=q, wall_temperature=tw) for f, a, q, tw in self.wall_faces]
        return d


def jayatilleke_p(pr: float, prt: float) -> float:
    """P-Funktion der thermischen Wandfunktion (Jayatilleke 1969)."""
    ratio = pr / prt
    return 9.24 * (ratio**0.75 - 1.0) * (1.0 + 0.28 * math.exp(-0.007 * ratio))


def t_plus(yplus: np.ndarray, pr: float, prt: float) -> np.ndarray:
    """Dimensionslose Temperatur: linear (Pr·y+) in der Unterschicht, log. darüber;
    Umschaltung am Schnittpunkt beider Gesetze."""
    yplus = np.maximum(yplus, 1e-6)
    lam = pr * yplus
    log = prt * (np.log(E_WALL * yplus) / KAPPA + jayatilleke_p(pr, prt))
    # Schnittpunkt numerisch (y+ zwischen 1 und 200)
    ys = np.logspace(0, 2.3, 400)
    diff = pr * ys - prt * (np.log(E_WALL * ys) / KAPPA + jayatilleke_p(pr, prt))
    cross = ys[np.argmax(diff > 0)] if np.any(diff > 0) else ys[-1]
    return np.where(yplus < cross, lam, log)


def t_plus_cells(yplus: np.ndarray, pr: np.ndarray, prt: float) -> np.ndarray:
    """:func:`t_plus` mit einer Prandtl-Zahl je Fläche (temperaturabhängige Stoffwerte);
    die Prandtl-Zahlen werden auf drei Stellen gerundet und gruppenweise ausgewertet."""
    pr = np.asarray(pr, dtype=float)
    yplus = np.asarray(yplus, dtype=float)
    out = np.empty(len(yplus))
    keys = np.round(pr, 3)
    for k in np.unique(keys):
        sel = keys == k
        out[sel] = t_plus(yplus[sel], float(max(k, 1e-3)), prt)
    return out


SECOND_ORDER_DEFAULT = True     # Konvektion der Energie 2. Ordnung (begrenzt) statt Aufwind
SECOND_ORDER_PASSES = 6         # höchstens so viele Korrekturdurchläufe (Einzelfluid)

DIRECT_LIMIT = 20_000   # Zellen: darüber iterativ (AMG). Gemessen am Doppelrohr-Wärmetauscher (54 000 Zellen): direkt
                        # (SuperLU) 11,5 s je Lösung, AMG 0,8 s (erste Lösung 2,8 s), gleiche Temperaturen auf 1 mK


AMG_SMOOTHED_BYTES = 1100      # je Unbekannte, geglättete Aggregation (gemessen ≈ 1,04 kB)


def _amg_options(n: int) -> dict:
    """AMG-Einstellungen nach verfügbarem Arbeitsspeicher.

    * Standard: geglättete Aggregation – konvergiert auch auf schwierigen Systemen (große
      Wärmeleitfähigkeitssprünge Alu/Gas, längs gestreckte Zellen) zuverlässig, braucht aber viel Speicher.
    * Wenn sie nicht mit Reserve in den freien Speicher passt: reine Aggregation mit je zwei
      symmetrischen Gauß-Seidel-Schritten (3× weniger Speicher; auf dem Test-Wärmetauscher sogar
      schneller, auf einer Baugruppe mit 7,6 Mio. Zellen aber deutlich langsamer konvergierend).

    Gemessen am Test-Wärmetauscher (0,92 Mio. Unbekannte, BiCGStab bis 1e-11):

    =============================  ========  ======  ===========
    Variante                       Speicher  Zeit    Iterationen
    =============================  ========  ======  ===========
    geglättete Aggregation          956 MB    92 s    68
    reine Aggregation               316 MB    78 s   152
    reine Aggregation, 2× GS sym.   316 MB    52 s    81
    =============================  ========  ======  ===========
    """
    from cfd_studio.core.resource_manager import available_memory_gb

    avail = available_memory_gb()
    if avail is None or n * AMG_SMOOTHED_BYTES / 1e9 < 0.7 * avail:
        return {}
    smoother = ("gauss_seidel", {"sweep": "symmetric", "iterations": 2})
    return {"smooth": None, "presmoother": smoother, "postsmoother": smoother}


REUSE_ITER_FACTOR = 2.0       # Vorkonditionierer neu aufbauen, wenn er > 2× so viele Iterationen braucht


def _solve_linear(a: sp.spmatrix, rhs: np.ndarray, guess: float | np.ndarray,
                  bounds: tuple[float, float] | None = None, cache: dict | None = None) -> np.ndarray:
    """Direkt (SuperLU) für kleine Netze, sonst BiCGStab mit algebraischem Mehrgitter
    (pyamg) als Vorkonditionierer, ersatzweise ILU.

    ``bounds``: physikalisch mögliche Temperaturen (ohne Wärmequellen: zwischen den
    Eintrittstemperaturen). Liegt eine Lösung deutlich außerhalb, wird das nächste
    Verfahren versucht, zuletzt ein Fehler gemeldet – statt unsinnige Werte zu schreiben.
    Gemessen (Abgaswärmetauscher, 826 000 Zellen): AMG 77 s, ILU 460 s; Jacobi allein
    konvergierte nicht.

    ``cache``: Wiederholte Lösungen mit fast gleicher Matrix (Durchläufe für Stoffwerte, 2. Ordnung,
    Kondensation, Außenwärmeübergang) verwenden die AMG-Hierarchie des ersten Aufbaus weiter – sie ist
    nur Vorkonditionierer, das Ergebnis ändert sich dadurch nicht. Braucht BiCGStab damit mehr als
    ``REUSE_ITER_FACTOR``-mal so viele Iterationen wie nach dem Aufbau, wird neu aufgebaut."""
    n = a.shape[0]

    def plausible(x: np.ndarray) -> bool:
        if not np.all(np.isfinite(x)):
            return False
        if bounds is None:
            return True
        tol = 1.0 + 0.02 * (bounds[1] - bounds[0])
        return bool(x.min() >= bounds[0] - tol and x.max() <= bounds[1] + tol)

    if n <= DIRECT_LIMIT:
        x = spla.spsolve(a.tocsc(), rhs)
        if not plausible(x):
            raise RuntimeError("Energiegleichung: unplausible Temperaturen (direkter Löser)")
        return x
    # Zeilen auf die Hauptdiagonale skalieren: Fluidzellen haben riesige Koeffizienten (ṁ·c_p),
    # Festkörperzellen kleine Leitwerte – ohne Skalierung misst die Abbruchgrenze nur die Fluide,
    # und in Festkörpern blieben Fehler von mehreren Kelvin stehen
    a = a.tocsr()
    d_inv = 1.0 / a.diagonal()
    a = (sp.diags(d_inv) @ a).tocsr()
    rhs = rhs * d_inv
    x0 = np.array(guess, dtype=float) if np.ndim(guess) else np.full(n, float(guess))   # Feld = Warmstart

    def bicg(m, maxiter):
        count = [0]

        def cb(_x):
            count[0] += 1
        x, info = spla.bicgstab(a, rhs, x0=x0, rtol=1e-11, maxiter=maxiter, M=m, callback=cb)
        return x, info, count[0]

    def amg():
        import pyamg

        if cache is not None and cache.get("n") == n and cache.get("ml") is not None:
            x, info, its = bicg(cache["ml"].aspreconditioner(), 2_000)
            cache["reused"] = cache.get("reused", 0) + 1
            if info == 0 and plausible(x) and its <= REUSE_ITER_FACTOR * cache.get("iters", its) + 10:
                cache["last_iters"] = its
                return x, info
            cache["ml"] = None                     # zu langsam/fehlgeschlagen: neu aufbauen
        opts = _amg_options(n)
        ml = pyamg.smoothed_aggregation_solver(a, symmetry="nonsymmetric", max_coarse=500, **opts)
        x, info, its = bicg(ml.aspreconditioner(), 2_000)
        if cache is not None and not opts:     # nur behalten, wenn reichlich Speicher frei ist
            cache.update(ml=ml, n=n, iters=its, last_iters=its, built=cache.get("built", 0) + 1)
        return x, info

    def ilu():
        fac = spla.spilu(a.tocsc(), drop_tol=1e-4, fill_factor=4)
        return spla.bicgstab(a, rhs, x0=x0, rtol=1e-11, maxiter=5_000,
                             M=spla.LinearOperator(a.shape, fac.solve))

    problems = []
    fallback = None                        # konvergiert, aber leicht außerhalb der Temperaturgrenzen
    for name, method in (("AMG", amg), ("ILU", ilu)):
        try:
            x, info = method()
        except ImportError:
            continue                       # pyamg nicht installiert
        except (RuntimeError, MemoryError) as exc:
            problems.append(f"{name}: {exc}")
            continue
        if info == 0 and plausible(x):
            return x
        if info == 0 and fallback is None and np.all(np.isfinite(x)) and bounds is not None:
            fallback = x
        problems.append(f"{name}: info={info}, T {np.nanmin(x):.4g} … {np.nanmax(x):.4g}")
    if fallback is not None:
        # Gleichungssystem gelöst, aber Über-/Unterschwinger (unkonvergierte Strömung mit Massen-
        # fehlern, verzerrte Zellen): begrenzen und melden statt die ganze Rechnung abzubrechen,
        # solange die Abweichung höchstens die halbe Temperaturspanne beträgt
        span = bounds[1] - bounds[0]
        over = max(bounds[0] - float(fallback.min()), float(fallback.max()) - bounds[1])
        if over <= 0.5 * span + 1.0:
            if cache is not None:
                cache["clipped"] = (float(fallback.min()), float(fallback.max()))
            return np.clip(fallback, bounds[0], bounds[1])
    raise RuntimeError("Energiegleichung nicht gelöst (" + "; ".join(problems) + "). Netz prüfen "
                       "(Massenbilanz der Strömung, sehr verzerrte Zellen).")


def _per_face(tags, area: np.ndarray, q: np.ndarray, t_wall: np.ndarray) -> tuple:
    """Summen je STEP-Wandfläche (falls die Zuordnung bekannt ist)."""
    if tags is None or len(tags) != len(area):
        return ()
    tags = np.asarray(tags)
    out = []
    for tag in np.unique(tags):
        sel = tags == tag
        a = float(area[sel].sum())
        out.append((int(tag), a, float(q[sel].sum()), float(np.sum(t_wall[sel] * area[sel]) / a)))
    return tuple(out)


def _patch_faces(mesh: foam_io.PolyMesh, name: str) -> np.ndarray:
    start, n = mesh.patches.get(name, (0, 0))
    return np.arange(start, start + n)


def _patch_values(field: foam_io.FoamField, name: str, n: int, fallback: np.ndarray) -> np.ndarray:
    try:
        v = field.patch_value(name)
    except KeyError:
        return fallback
    if isinstance(v, np.ndarray):
        return v
    return np.full(n, float(v)) if not isinstance(v, tuple) else np.tile(np.array(v), (n, 1))


@dataclass
class _Region:
    """Aufgebautes Gleichungssystem eines Fluidbereichs (vor dem Lösen)."""

    case_dir: Path
    tdir: Path
    mesh: foam_io.PolyMesh
    fluid: Fluid
    settings: ThermalSettings
    diameter: float
    wall_face_tags: np.ndarray | None
    a: sp.csr_matrix
    rhs: np.ndarray
    t_in: np.ndarray
    p_in: np.ndarray
    f_in: np.ndarray
    d_in: np.ndarray
    p_out: np.ndarray
    phi_out: np.ndarray
    wall: np.ndarray
    p_w: np.ndarray
    area_w: np.ndarray
    centre_w: np.ndarray
    normal_w: np.ndarray
    h_w: np.ndarray
    h_eff: np.ndarray
    code: np.ndarray
    tw_f: np.ndarray
    qw_f: np.ndarray
    inlet: np.ndarray
    n_cells: int
    props: object = None            # Stoffwerte(T) → (c_p, λ, μ) je Zelle; None = konstant
    volumes: np.ndarray | None = None   # Zellvolumina m³ (Wärmekapazität für instationäre Rechnungen)
    conv: tuple | None = None       # Daten der Konvektion für die Korrektur 2. Ordnung (siehe ho_correction)


CODE_COUPLED = 4     # Wandfläche an einer Trennwand zu einem anderen Fluidbereich


def solve_energy(case_dir: Path, fluid: Fluid, settings: ThermalSettings, turbulent: bool,
                 diameter: float, write: bool = True,
                 inlet_face_temperature: np.ndarray | None = None,
                 wall_face_tags: np.ndarray | None = None, second_order: bool = SECOND_ORDER_DEFAULT) -> EnergyResult:
    """Energiegleichung lösen; schreibt das Temperaturfeld ``T`` (°C) in den
    letzten Zeitschritt und liefert die Kennwerte.

    ``inlet_face_temperature``: Temperatur je Fläche des Einlass-Patches
    (mehrere Einlässe mit unterschiedlicher Temperatur); sonst überall
    ``settings.inlet_temperature``. ``inlet_temperature`` im Ergebnis ist
    dann die massenstromgemittelte Mischtemperatur der Einlässe.

    ``wall_face_tags``: STEP-Fläche je Fläche des Wand-Patches; nötig für
    ``settings.wall_overrides`` (abweichende Bedingung je Wandfläche)."""
    reg = _assemble(case_dir, fluid, settings, turbulent, diameter, inlet_face_temperature, wall_face_tags)
    temp = _solve_linear(reg.a, reg.rhs, float(np.mean(reg.t_in)))
    if second_order:                    # Konvektion 2. Ordnung: verzögerte Korrektur, wenige Durchläufe
        for _ in range(SECOND_ORDER_PASSES):
            new = _solve_linear(reg.a, reg.rhs + ho_correction(reg, temp), temp)
            change = float(np.max(np.abs(new - temp)))
            temp = new
            if change < 1e-3:
                break
    return _evaluate(reg, temp, None, write)


def _assemble(case_dir: Path, fluid: Fluid, settings: ThermalSettings, turbulent: bool, diameter: float,
              inlet_face_temperature: np.ndarray | None = None, wall_face_tags: np.ndarray | None = None,
              coupled: np.ndarray | None = None, props=None, t_cells: np.ndarray | None = None,
              flow_scale: float = 1.0) -> _Region:
    """Gleichungssystem eines Bereichs. ``coupled``: Maske der Wandflächen an
    einer Trennwand – sie erhalten hier keine Randbedingung (Kopplung separat).

    ``props(T) → (c_p, λ, μ)`` mit ``t_cells`` (°C je Zelle): temperaturabhängige Stoffwerte je
    Zelle (Temperaturform der Energiegleichung ρ·c_p·u·∇T = ∇·(λ_eff ∇T); Massenstrom und
    Strömungsfeld bleiben die der Strömungsrechnung).

    ``flow_scale``: Strömung skaliert (0 = Fluid steht, z. B. Pumpe aus: nur Wärmeleitung)."""
    if not fluid.has_thermal_data:
        raise ValueError(f"{fluid.name}: für die Wärmeübertragung werden c_p und λ benötigt")
    case_dir = Path(case_dir)
    tdir = foam_io.latest_time_dir(case_dir)
    mesh = foam_io.read_polymesh(case_dir)
    fc, fa = foam_io.face_geometry(mesh)
    centres, volumes = foam_io.cell_geometry(mesh, (fc, fa))
    n_cells, n_int = len(volumes), len(mesh.neighbour)
    own, nei = mesh.owner, mesh.neighbour

    rho, cp, lam = fluid.density, fluid.cp, fluid.conductivity
    nu, pr, prt = fluid.kinematic_viscosity, fluid.prandtl, settings.prandtl_turbulent
    variable = props is not None and t_cells is not None and len(t_cells) == n_cells
    if variable:
        cp_c, lam_c, mu_c = (np.asarray(v, dtype=float) for v in props(np.asarray(t_cells, dtype=float)))
        pr_c = cp_c * mu_c / lam_c
    else:
        cp_c, lam_c = np.full(n_cells, cp), np.full(n_cells, lam)
        pr_c = np.full(n_cells, pr)
    phi_f = foam_io.read_field(tdir / "phi")
    phi_int = np.asarray(phi_f.internal, dtype=float)
    u = np.asarray(foam_io.read_field(tdir / "U").internal, dtype=float)
    if u.ndim == 1:
        u = np.tile(u, (n_cells, 1))
    nut = np.zeros(n_cells)
    nut_field = None
    if flow_scale != 1.0:
        phi_int = phi_int * flow_scale
        u = u * flow_scale
        if flow_scale == 0.0:
            turbulent = False                 # stehendes Fluid: reine Wärmeleitung
    if turbulent and (tdir / "nut").exists():
        nut_field = foam_io.read_field(tdir / "nut")
        v = nut_field.internal
        nut = (np.asarray(v, dtype=float) if isinstance(v, np.ndarray) else np.full(n_cells, float(v))) * flow_scale

    rows, cols, vals = [], [], []
    diag = np.zeros(n_cells)
    rhs = np.zeros(n_cells)

    # ------------------------------------------------------- innere Flächen
    s_int = fa[:n_int]
    own_i = own[:n_int]
    d = centres[nei] - centres[own_i]
    gamma = (0.5 * (lam_c[own_i] + lam_c[nei])
             + rho * 0.5 * (cp_c[own_i] + cp_c[nei]) * 0.5 * (nut[own_i] + nut[nei]) / prt)
    dcoef = gamma * np.einsum("ij,ij->i", s_int, s_int) / np.abs(np.einsum("ij,ij->i", s_int, d))
    mflux = rho * phi_int
    # Temperaturform: der Zufluss wird mit c_p der aufnehmenden Zelle bewertet
    out_p = np.maximum(mflux, 0.0) * cp_c[nei]      # verlässt P (Eigentümer), tritt in N ein
    in_p = np.maximum(-mflux, 0.0) * cp_c[own_i]    # tritt in P ein
    # „bounded“-Form (wie OpenFOAM: div(φ,T) − T·div(φ)): auf der Diagonalen stehen die
    # Zuflüsse statt der Abflüsse. Bei divergenzfreiem φ identisch; bei kleinen
    # Kontinuitätsfehlern bleibt die Matrix diagonaldominant (Maximumprinzip, keine
    # Temperaturen außerhalb der Randwerte)
    np.add.at(diag, own_i, dcoef + in_p)
    np.add.at(diag, nei, dcoef + out_p)
    rows += [own_i, nei]
    cols += [nei, own_i]
    vals += [-(dcoef + in_p), -(dcoef + out_p)]

    # ---------------------------------------------------------------- Ränder
    inlet = _patch_faces(mesh, PATCH_INLET)
    t_in = (np.full(len(inlet), settings.inlet_temperature) if inlet_face_temperature is None
            else np.asarray(inlet_face_temperature, dtype=float))
    if len(t_in) != len(inlet):
        raise ValueError("Einlasstemperaturen passen nicht zur Zahl der Einlassflächen")
    phi_in = np.asarray(phi_f.patch_value(PATCH_INLET), dtype=float) * flow_scale
    p_in = own[inlet]
    cp_in = np.asarray(props(t_in)[0], dtype=float) if variable else cp      # c_p des zuströmenden Fluids
    f_in = rho * cp_in * phi_in
    dn_in = np.abs(np.einsum("ij,ij->i", fc[inlet] - centres[p_in], fa[inlet])) / np.linalg.norm(fa[inlet], axis=1)
    d_in = ((lam_c[p_in] + rho * cp_c[p_in] * nut[p_in] / prt) * np.linalg.norm(fa[inlet], axis=1)
            / np.maximum(dn_in, 1e-30))
    np.add.at(diag, p_in, np.maximum(-f_in, 0.0) + d_in)      # bounded-Form: Zufluss auf die Diagonale
    np.add.at(rhs, p_in, np.maximum(-f_in, 0.0) * t_in + d_in * t_in)

    outlet = _patch_faces(mesh, PATCH_OUTLET)
    phi_out = np.asarray(phi_f.patch_value(PATCH_OUTLET), dtype=float) * flow_scale
    p_out = own[outlet]                # Abfluss: Aufwind = Zellwert, kein Beitrag in der bounded-Form

    wall = _patch_faces(mesh, PATCH_WALL)
    p_w = own[wall]
    area_w = np.linalg.norm(fa[wall], axis=1)
    n_w = fa[wall] / area_w[:, None]
    y = np.abs(np.einsum("ij,ij->i", centres[p_w] - fc[wall], n_w))
    if turbulent:
        u_p = u[p_w]
        u_par = np.linalg.norm(u_p - np.einsum("ij,ij->i", u_p, n_w)[:, None] * n_w, axis=1)
        nut_w = np.zeros(len(wall))
        if nut_field is not None:
            nut_w = np.asarray(_patch_values(nut_field, PATCH_WALL, len(wall), np.zeros(len(wall))), dtype=float)
        u_tau = np.sqrt(np.maximum((nu + nut_w) * u_par / np.maximum(y, 1e-30), 0.0))
        k_file = tdir / "k"
        if k_file.exists():
            # Geschwindigkeitsmaß: das größere aus u_τ (Wandschubspannung) und u* = C_μ^¼·√k (Launder-
            # Spalding, wie alphatJayatillekeWallFunction in OpenFOAM). u_τ verschwindet in Staupunkten und
            # Wiederanlegegebieten, wo der Wärmeübergang am höchsten ist; u* bleibt dort groß. In anliegenden
            # Grenzschichten (Rohr) ist u_τ etwas größer und näher an Gnielinski
            k_v = foam_io.read_field(k_file).internal
            k_c = (np.asarray(k_v, dtype=float) if isinstance(k_v, np.ndarray) else np.full(n_cells, float(k_v)))
            u_tau = np.maximum(u_tau, C_MU ** 0.25 * np.sqrt(np.maximum(k_c[p_w] * flow_scale ** 2, 0.0)))
        yplus = u_tau * y / nu
        tp = t_plus_cells(yplus, pr_c[p_w], prt) if variable else t_plus(yplus, pr, prt)
        h_w = np.where(u_tau > 1e-12, rho * cp_c[p_w] * u_tau / tp, lam_c[p_w] / np.maximum(y, 1e-30))
    else:
        h_w = lam_c[p_w] / np.maximum(y, 1e-30)
    # Bedingung je Wandfläche: 0 Temperatur, 1 Wärmestromdichte, 2 Umgebung, 3 adiabat, 4 Trennwand
    code = np.full(len(wall), _MODE_CODE[settings.wall_mode])
    tw_f = np.full(len(wall), settings.wall_temperature)
    qw_f = np.full(len(wall), settings.wall_heat_flux)
    if settings.wall_overrides:
        if wall_face_tags is None or len(wall_face_tags) != len(wall):
            raise ValueError("Für Bedingungen je Wandfläche fehlt die Zuordnung der Netzflächen")
        for tag, mode, value in settings.wall_overrides:
            sel = np.asarray(wall_face_tags) == tag
            code[sel] = _MODE_CODE[mode]
            if mode == "temperature":
                tw_f[sel] = value
            elif mode == "heat_flux":
                qw_f[sel] = value
    if coupled is not None:
        code[np.asarray(coupled, dtype=bool)] = CODE_COUPLED
    # Reihenschaltung innen/außen für den Wärmeübergang an die Umgebung
    h_eff = 1.0 / (1.0 / h_w + 1.0 / settings.external_htc)
    is_t, is_q, is_c = code == 0, code == 1, code == 2
    np.add.at(diag, p_w[is_t], (h_w * area_w)[is_t])
    np.add.at(rhs, p_w[is_t], (h_w * area_w * tw_f)[is_t])
    np.add.at(diag, p_w[is_c], (h_eff * area_w)[is_c])
    np.add.at(rhs, p_w[is_c], (h_eff * area_w)[is_c] * settings.ambient_temperature)
    np.add.at(rhs, p_w[is_q], (qw_f * area_w)[is_q])

    a = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                      shape=(n_cells, n_cells)) + sp.diags(diag)
    return _Region(case_dir, tdir, mesh, fluid, settings, diameter,
                   None if wall_face_tags is None else np.asarray(wall_face_tags), a.tocsr(), rhs, t_in, p_in, f_in,
                   d_in, p_out, phi_out, wall, p_w, area_w, fc[wall], n_w, h_w, h_eff, code, tw_f, qw_f, inlet,
                   n_cells, props if variable else None, volumes,
                   (own_i, nei, out_p, in_p, fc[:n_int], centres, fa, mesh.owner, n_int))


def ho_correction(reg: _Region, temp: np.ndarray) -> np.ndarray:
    """Korrektur 2. Ordnung der Konvektion (verzögerte Korrektur, „deferred correction“) als rechte Seite.

    Der Flächenwert ist T_f = T_U + δ mit δ = ∇T_U·(x_f − x_U) (Gauß-Gradient der stromaufliegenden
    Zelle), begrenzt auf den Bereich zwischen T_U und T_D (TVD-artig, keine neuen Extrema). Die
    aufnehmende Zelle erhält ṁ·c_p·δ zusätzlich, die stromaufliegende gibt es ab (konservativ, die
    Energiebilanz bleibt geschlossen); die Matrix bleibt die robuste Aufwind-Matrix."""
    own_i, nei, out_p, in_p, xf, xc, fa, owner, n_int = reg.conv
    t = np.asarray(temp, dtype=float)
    n = len(t)
    grad = np.zeros((n, 3))
    s_int = fa[:n_int]
    tf = 0.5 * (t[own_i] + t[nei])
    np.add.at(grad, own_i, tf[:, None] * s_int)
    np.add.at(grad, nei, -tf[:, None] * s_int)
    own_b = owner[n_int:]
    np.add.at(grad, own_b, t[own_b][:, None] * fa[n_int:])       # Ränder: Zellwert (Nullgradient)
    vol = reg.volumes if reg.volumes is not None else np.ones(n)
    grad /= np.maximum(vol, 1e-300)[:, None]
    rhs = np.zeros(n)
    dt = t[nei] - t[own_i]
    sel = out_p > 0                                                # P → N: stromauf ist der Eigentümer
    if sel.any():
        d = np.einsum("ij,ij->i", grad[own_i[sel]], xf[sel] - xc[own_i[sel]])
        d = np.clip(d, np.minimum(0.0, dt[sel]), np.maximum(0.0, dt[sel]))
        np.add.at(rhs, nei[sel], out_p[sel] * d)
        np.add.at(rhs, own_i[sel], -out_p[sel] * d)          # konservativ: stromauf gibt es ab
    sel = in_p > 0                                                 # N → P: stromauf ist der Nachbar
    if sel.any():
        d = np.einsum("ij,ij->i", grad[nei[sel]], xf[sel] - xc[nei[sel]])
        d = np.clip(d, np.minimum(0.0, -dt[sel]), np.maximum(0.0, -dt[sel]))
        np.add.at(rhs, own_i[sel], in_p[sel] * d)
        np.add.at(rhs, nei[sel], -in_p[sel] * d)
    return rhs


def _evaluate(reg: _Region, temp: np.ndarray, q_coupled: np.ndarray | None, write: bool) -> EnergyResult:
    """Kennwerte eines Bereichs; ``q_coupled``: Wärmestrom je Wandfläche über die Trennwand (W)."""
    fluid, settings = reg.fluid, reg.settings
    rho, cp, lam = fluid.density, fluid.cp, fluid.conductivity
    area_w, h_w, h_eff, code, tw_f, qw_f = reg.area_w, reg.h_w, reg.h_eff, reg.code, reg.tw_f, reg.qw_f
    t_in, f_in = reg.t_in, reg.f_in
    phi_out, p_out = reg.phi_out, reg.p_out
    # Netto über den Auslass: Rückströmung (phi < 0) bringt Fluid mit der Zelltemperatur zurück
    # (Nullgradient) – sie zählt mit negativem Vorzeichen, sonst wäre die Bilanz bei Wirbeln im
    # Auslass scheinbar verletzt
    mcp_f = rho * cp * phi_out
    mcp_out = float(np.sum(mcp_f))
    if mcp_out <= 0:
        mcp_out = float(np.sum(np.maximum(mcp_f, 0.0)))
        mcp_f = np.maximum(mcp_f, 0.0)
    t_out = float(np.sum(mcp_f * temp[p_out]) / max(mcp_out, 1e-300))
    mcp_in_f = np.maximum(-f_in, 0.0)
    mcp_in = float(mcp_in_f.sum())
    t_mix = float(np.sum(mcp_in_f * t_in) / mcp_in) if mcp_in > 0 else float(np.mean(t_in))
    if reg.props is not None:
        # temperaturabhängiges c_p: Enthalpiedifferenz mit dem mittleren c_p zwischen Ein- und Austritt
        # (Simpson-Regel); Einlass und Auslass auf denselben Wert, damit die Bilanz konsistent ist
        cps = np.asarray(reg.props(np.array([t_mix, 0.5 * (t_mix + t_out), t_out]))[0], dtype=float)
        cp_eff = float((cps[0] + 4.0 * cps[1] + cps[2]) / 6.0)
        mcp_f = mcp_f * (cp_eff / cp)
        mcp_out = mcp_out * (cp_eff / cp)
        m_in = np.maximum(-f_in, 0.0) / np.maximum(np.asarray(reg.props(t_in)[0], dtype=float), 1e-30)
        mcp_in_f = m_in * cp_eff
        mcp_in = float(mcp_in_f.sum())
    t_p = temp[reg.p_w]
    is_t, is_q, is_c, is_k = code == 0, code == 1, code == 2, code == CODE_COUPLED
    q_k = q_coupled if q_coupled is not None else np.zeros(len(area_w))
    q_faces = np.select([is_t, is_c, is_q, is_k],
                        [h_w * area_w * (tw_f - t_p), h_eff * area_w * (settings.ambient_temperature - t_p),
                         qw_f * area_w, q_k], 0.0)
    t_wall = np.select([is_t, is_c | is_q | is_k], [tw_f, t_p + q_faces / (h_w * area_w)], t_p)   # Innenwand
    q_wall = float(q_faces.sum())
    active = code != 3                      # Flächen mit Wärmeübergang
    all_adiabatic = not active.any()
    q_cond_in = float(np.sum(reg.d_in * (t_in - temp[reg.p_in])))   # Wärmeleitung über den Einlassrand
    # Enthalpiebilanz bezogen auf die Mischtemperatur am Einlass: kleine Massenbilanzfehler des
    # Strömungsfelds gehen dann nur mit der Temperaturänderung ein, nicht mit dem Temperaturniveau
    q_bal = mcp_out * (t_out - t_mix) - float(np.sum(mcp_in_f * (t_in - t_mix))) - q_cond_in
    if not all_adiabatic:
        err = (q_bal - q_wall) / max(abs(q_wall), 1e-9 * max(mcp_out, 1.0))
    else:   # reine Mischung: Bezug ist der Enthalpieaustausch zwischen den Einlassströmen (mind. 1 K)
        ref = max(float(np.sum(mcp_in_f * np.abs(t_in - t_mix))), mcp_in * 1.0, 1e-30)
        err = q_bal / ref
    act = active if active.any() else np.ones(len(area_w), dtype=bool)
    a_wall = float(area_w[act].sum())
    tw_mean = float(np.sum(t_wall[act] * area_w[act]) / a_wall)
    uniform_t = bool(np.all(is_t)) and np.ptp(tw_f) == 0.0

    if uniform_t:   # überall dieselbe Wandtemperatur: klassisch über die LMTD
        dt_in, dt_out = settings.wall_temperature - t_mix, settings.wall_temperature - t_out
        if abs(dt_in - dt_out) > 1e-9 * max(abs(dt_in), 1.0) and dt_in * dt_out > 0:
            dt_ref = (dt_in - dt_out) / math.log(dt_in / dt_out)
            method = "mittlere logarithmische Temperaturdifferenz"
        else:
            dt_ref = dt_in
            method = "Temperaturdifferenz am Einlass"
    else:           # Innenwand gegen mittlere Fluidtemperatur (nur Flächen mit Wärmeübergang)
        dt_ref = tw_mean - 0.5 * (t_mix + t_out)
        method = "mittlere Innenwandtemperatur − mittlere Fluidtemperatur"
    htc = q_wall / (a_wall * dt_ref) if abs(dt_ref) > 1e-12 and not all_adiabatic else 0.0
    result = EnergyResult(
        inlet_temperature=t_mix, outlet_temperature=t_out, heat_flow=q_wall, heat_flow_balance=q_bal,
        balance_error=err, wall_temperature_mean=tw_mean, wall_temperature_max=float(t_wall.max()),
        heat_transfer_coefficient=htc, nusselt=htc * reg.diameter / lam,
        temperature_min=float(temp.min()), temperature_max=float(temp.max()), wall_area=a_wall, method=method,
        wall_faces=_per_face(reg.wall_face_tags, area_w, q_faces, t_wall),
    )
    if write:
        mesh = reg.mesh
        _write_scalar(reg.tdir, "T", "[0 0 0 1 0 0 0]", "Temperatur in °C", mesh, temp,
                      {PATCH_INLET: t_in, PATCH_OUTLET: temp[p_out], PATCH_WALL: t_wall})
        _write_scalar(reg.tdir, "wallHeatFlux", "[1 0 -3 0 0 0 0]", "Wandwärmestromdichte in W/m² (+ = ins Fluid)",
                      mesh, np.zeros(reg.n_cells), {PATCH_WALL: q_faces / area_w}, default=0.0)
    return result


def _write_scalar(tdir: Path, name: str, dims: str, comment: str, mesh: foam_io.PolyMesh,
                  internal: np.ndarray, patch_values: dict[str, np.ndarray], default: float | None = None) -> None:
    """Skalarfeld als OpenFOAM-Datei schreiben (für die 3D-Ansicht). Patches
    ohne Vorgabe erhalten ``default`` bzw. den Wert der Nachbarzelle."""
    def lst(v):
        return f"nonuniform List<scalar>\n{len(v)}\n(\n" + "\n".join(f"{x:.8g}" for x in v) + "\n)\n"

    entries = []
    for patch, (start, n) in mesh.patches.items():
        if n == 0:
            entries.append(f"    {patch}\n    {{\n        type calculated;\n        value uniform 0;\n    }}\n")
            continue
        if patch in patch_values:
            v = patch_values[patch]
        elif default is not None:
            v = np.full(n, default)
        else:
            v = internal[mesh.owner[start:start + n]]
        entries.append(f"    {patch}\n    {{\n        type calculated;\n        value {lst(v)};\n    }}\n")
    text = (
        f"FoamFile\n{{\n    version 2.0;\n    format ascii;\n    class volScalarField;\n    object {name};\n}}\n"
        f"// {comment}, berechnet von CFD Studio (Energiegleichung auf dem Strömungsfeld)\n"
        f"dimensions {dims};\n\ninternalField {lst(internal)};\n\nboundaryField\n{{\n"
        + "".join(entries) + "}\n"
    )
    (Path(tdir) / name).write_text(text, encoding="utf-8", newline="\n")
