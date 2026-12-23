"""Lagrange-Partikel im eingefrorenen Strömungsfeld (z. B. Ruß oder Staub im Abgas).

Die Partikel stören die Strömung nicht (Einwegkopplung, Beladung klein). Sie werden mit dem
OpenFOAM-Löser ``icoUncoupledKinematicParcelFoam`` im fertig gerechneten Strömungsfeld des Fluids
verfolgt: am Einlass eingebracht, vom Gas mitgerissen (Kugelwiderstand), an der Wand abgeschieden
(haften) oder zurückgeworfen. Ergebnis ist die Abscheidung je Größenklasse und der Ort der Ablagerung.

Grenzen: Die Partikel wirken nicht auf die Strömung zurück und die wachsende Schicht ändert weder
Geometrie noch Wärmewiderstand. Für turbulente Strömungen wird die turbulente Dispersion (zufällige
Schwankung nach k) berücksichtigt; ohne sie würden kleine Partikel zu wenig an die Wand getragen.
"""
from __future__ import annotations

import math
import os
import re
import shutil
from pathlib import Path

import numpy as np

CASE_DIR = "partikel"
RESULT_FILE = "partikel.json"
POINTS_FILE = "ablagerung.csv"
CLOUD = "kinematicCloud"

DEFAULTS = {
    "enabled": False,
    "diameters_um": [2.0, 10.0, 50.0],   # Größenklassen, je Klasse gleicher Massenanteil
    "density": 1800.0,                    # kg/m³ (Ruß/Staub)
    "loading": 100.0,                     # mg je m³ Gas am Einlass
    "parcels": 3000,                      # Rechenpakete insgesamt
    "wall": "stick",                      # stick = haftet, rebound = wird zurückgeworfen
    "restitution": 0.8,                   # Stoßzahl bei rebound
    "dispersion": True,                   # turbulente Dispersion bei RAS-Strömung
}
RESIDENCE_TIMES = 5.0                     # Rechenzeit in Verweilzeiten (1 Einbringen + Rest zum Austragen)
AXIAL_BINS = 10


def normalize(d: dict | None) -> dict | None:
    """Einstellungen mit Standardwerten ergänzen; None, wenn Partikel nicht aktiv oder ungültig."""
    if not d or not d.get("enabled"):
        return None
    out = {**DEFAULTS, **{k: v for k, v in d.items() if k in DEFAULTS}}
    out["diameters_um"] = sorted({float(x) for x in out["diameters_um"] if float(x) > 0})[:8]
    out["density"], out["loading"] = float(out["density"]), float(out["loading"])
    out["parcels"] = int(min(max(int(out["parcels"]), 100), 200000))
    out["restitution"] = min(max(float(out["restitution"]), 0.0), 1.0)
    if out["wall"] not in ("stick", "rebound"):
        out["wall"] = "stick"
    if not out["diameters_um"] or out["density"] <= 0 or out["loading"] <= 0:
        return None
    return out


def problems(d: dict | None) -> list[str]:
    """Fehlermeldungen zu den Partikel-Einstellungen (leer = in Ordnung)."""
    if not d or not d.get("enabled"):
        return []
    out = []
    try:
        ds = [float(x) for x in d.get("diameters_um", DEFAULTS["diameters_um"])]
    except (TypeError, ValueError):
        ds = []
    if not ds or any(x <= 0 for x in ds):
        out.append("Partikeldurchmesser müssen positiv sein (mindestens eine Größenklasse).")
    elif max(ds) > 1000:
        out.append("Partikeldurchmesser über 1000 µm sind für dieses Modell nicht sinnvoll (Sedimentation/Kollision).")
    if float(d.get("density", DEFAULTS["density"])) <= 0:
        out.append("Die Partikeldichte muss positiv sein.")
    if float(d.get("loading", DEFAULTS["loading"])) <= 0:
        out.append("Die Beladung (mg/m³) muss positiv sein.")
    return out


# --------------------------------------------------------------------------
# Falldateien
# --------------------------------------------------------------------------

def _header(cls: str, obj: str, loc: str = "") -> str:
    return (f"FoamFile\n{{\n    version     2.0;\n    format      ascii;\n    class       {cls};\n"
            + (f'    location    "{loc}";\n' if loc else "") + f"    object      {obj};\n}}\n\n")


def _link_or_copy(src: Path, dst: Path) -> None:
    """Netz ohne Kopieraufwand bereitstellen (Hardlink, sonst Kopie)."""
    dst.mkdir(parents=True, exist_ok=True)
    for f in Path(src).iterdir():
        if f.is_file():
            try:
                os.link(f, dst / f.name)
            except OSError:
                shutil.copy2(f, dst / f.name)


def latest_time(flow_case: Path) -> Path | None:
    best, best_t = None, -1.0
    for d in Path(flow_case).iterdir():
        if d.is_dir():
            try:
                t = float(d.name)
            except ValueError:
                continue
            if t > 0 and (d / "U").exists() and t > best_t:
                best, best_t = d, t
    return best


def patch_mean_velocity(u_file: Path, patch: str) -> tuple[float, float, float]:
    """Mittlere Geschwindigkeit am Patch aus der Feldablage (Zellwerte der Randfläche), sonst (0,0,0)."""
    text = Path(u_file).read_text(encoding="utf-8", errors="replace")
    m = re.search(r"(?<![\w.])" + re.escape(patch) + r"\s*\{([^{}]*)\}", text, re.S)
    if not m:
        return (0.0, 0.0, 0.0)
    v = _vectors(m.group(1))
    if len(v) == 0:
        return (0.0, 0.0, 0.0)
    mean = v.mean(axis=0)
    return float(mean[0]), float(mean[1]), float(mean[2])


_VEC = re.compile(r"\(\s*([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)\s*\)")


def _vectors(text: str) -> np.ndarray:
    return np.array([[float(a), float(b), float(c)] for a, b, c in _VEC.findall(text)], dtype=float).reshape(-1, 3)


def interaction_patches(boundary: dict[str, tuple[str, int]], mode: str, restitution: float) -> list[tuple[str, str]]:
    """Wandverhalten je Patch: (Name, Eintrag). Wände haften bzw. prallen ab, Symmetrie spiegelt,
    Ein-/Auslässe tragen die Partikel hinaus."""
    out = []
    for name, (typ, _n) in boundary.items():
        if typ in ("cyclic", "cyclicAMI", "empty", "processor", "processorCyclic"):
            continue
        if typ == "wall":
            body = "type stick;" if mode == "stick" else f"type rebound; e {restitution:g}; mu 0;"
        elif typ in ("symmetry", "symmetryPlane"):
            body = "type rebound; e 1; mu 0;"
        else:
            body = "type escape;"
        out.append((name, body))
    return out


def cloud_properties(ps: dict, rho_gas: float, inlet: str, u0: tuple[float, float, float], duration: float,
                     m_dot: float, boundary: dict[str, tuple[str, int]], turbulent: bool) -> str:
    """kinematicCloudProperties: Einbringen am Einlass, Kugelwiderstand, Wandverhalten."""
    ds = ps["diameters_um"]
    per_class = max(ps["parcels"] // len(ds), 20)
    inj = ""
    for i, d_um in enumerate(ds, 1):
        inj += (
            f"        class{i}\n        {{\n            type patchInjection;\n            patch {inlet};\n"
            f"            SOI 0;\n            duration {duration:.6g};\n"
            f"            massTotal {m_dot * duration / len(ds):.6g};\n            parcelBasisType mass;\n"
            f"            parcelsPerSecond {per_class / duration:.6g};\n"
            f"            U0 ({u0[0]:.6g} {u0[1]:.6g} {u0[2]:.6g});\n            flowRateProfile constant 1;\n"
            f"            sizeDistribution\n            {{\n                type fixedValue;\n"
            f"                fixedValueDistribution {{ value {d_um * 1e-6:.6g}; }}\n            }}\n        }}\n")
    patches = "\n".join(f"            {n} {{ {b} }}" for n, b in
                        interaction_patches(boundary, ps["wall"], ps["restitution"]))
    dispersion = "stochasticDispersionRAS" if (turbulent and ps.get("dispersion")) else "none"
    return (
        _header("dictionary", "kinematicCloudProperties", "constant")
        + "solution\n{\n    active true;\n    coupled false;\n    transient yes;\n    cellValueSourceCorrection off;\n"
          "    maxCo 0.3;\n    sourceTerms { schemes {} }\n"
          "    interpolationSchemes { rho cell; U cellPoint; mu cell; }\n"
          "    integrationSchemes { U Euler; }\n}\n\n"
        f"constantProperties\n{{\n    rho0 {ps['density']:g};\n}}\n\n"
        "subModels\n{\n    particleForces\n    {\n        sphereDrag;\n    }\n\n"
        f"    injectionModels\n    {{\n{inj}    }}\n\n"
        f"    dispersionModel {dispersion};\n"
        "    patchInteractionModel localInteraction;\n"
        f"    localInteractionCoeffs\n    {{\n        patches\n        (\n{patches}\n        );\n    }}\n"
        "    surfaceFilmModel none;\n    stochasticCollisionModel none;\n    collisionModel none;\n}\n\n"
        "cloudFunctions\n{\n}\n")


def write_case(flow_case: Path, f_name: str, ps: dict, *, rho: float, mu: float, q_vol: float, inlet: str,
               length: float, turbulent: bool, boundary: dict[str, tuple[str, int]]) -> dict:
    """Partikelfall neben dem Strömungsfall schreiben: Netz, Geschwindigkeitsfeld, Cloud-Einstellungen.
    Liefert die Zeitangaben (Verweilzeit, Dauer des Einbringens, Endzeit) und den Partikelmassenstrom."""
    flow_case = Path(flow_case)
    src = latest_time(flow_case)
    if src is None:
        raise ValueError("Kein Strömungsergebnis im Fluidfall – zuerst die Strömung rechnen.")
    pdir = flow_case / CASE_DIR
    shutil.rmtree(pdir, ignore_errors=True)
    for d in ("0", "constant", "system"):
        (pdir / d).mkdir(parents=True)
    _link_or_copy(flow_case / "constant" / "polyMesh", pdir / "constant" / "polyMesh")
    shutil.copy2(src / "U", pdir / "0" / "U")
    u0 = patch_mean_velocity(src / "U", inlet)
    u_in = math.sqrt(sum(c * c for c in u0)) or 1e-3
    t_res = max(length, 1e-6) / u_in
    duration, t_end = t_res, RESIDENCE_TIMES * t_res
    m_dot = ps["loading"] * 1e-6 * q_vol                    # kg/s Partikel am Einlass (dieses Modell)
    # Turbulenz: Felder für die Dispersion aus dem Strömungsfall
    if turbulent:
        for name in ("k", "omega", "epsilon", "nut", "nuTilda", "v2", "f"):
            if (src / name).exists():
                shutil.copy2(src / name, pdir / "0" / name)
        for name in ("momentumTransport", "turbulenceProperties"):
            if (flow_case / "constant" / name).exists():
                shutil.copy2(flow_case / "constant" / name, pdir / "constant" / name)
        shutil.copy2(flow_case / "system" / "fvSolution", pdir / "system" / "fvSolution")
        schemes = (flow_case / "system" / "fvSchemes").read_text(encoding="utf-8", errors="replace")
        schemes = re.sub(r"(ddtSchemes\s*\{\s*default\s+)\w+", r"\1Euler", schemes)    # Partikel laufen instationär
        (pdir / "system" / "fvSchemes").write_text(schemes, encoding="utf-8", newline="\n")
    else:
        for name in ("turbulenceProperties", "momentumTransport"):       # je nach OpenFOAM-Version
            (pdir / "constant" / name).write_text(
                _header("dictionary", name, "constant") + "simulationType laminar;\n", encoding="utf-8", newline="\n")
        for name, body in (("fvSchemes", "ddtSchemes { default Euler; }\ngradSchemes { default Gauss linear; }\n"
                                         "divSchemes { default none; }\nlaplacianSchemes { default Gauss linear corrected; }\n"
                                         "interpolationSchemes { default linear; }\nsnGradSchemes { default corrected; }\n"),
                           ("fvSolution", "solvers\n{\n}\n")):
            (pdir / "system" / name).write_text(_header("dictionary", name, "system") + body,
                                                encoding="utf-8", newline="\n")
    (pdir / "constant" / "transportProperties").write_text(
        _header("dictionary", "transportProperties", "constant")
        + f"transportModel Newtonian;\nnu {mu / rho:.8g};\nrhoInf {rho:.8g};\n", encoding="utf-8", newline="\n")
    (pdir / "constant" / "g").write_text(
        _header("uniformDimensionedVectorField", "g", "constant")
        + "dimensions [0 1 -2 0 0 0 0];\nvalue (0 0 0);\n", encoding="utf-8", newline="\n")
    (pdir / "constant" / "kinematicCloudProperties").write_text(
        cloud_properties(ps, rho, inlet, u0, duration, m_dot, boundary, turbulent),
        encoding="utf-8", newline="\n")
    (pdir / "system" / "controlDict").write_text(
        _header("dictionary", "controlDict", "system")
        + "application icoUncoupledKinematicParcelFoam;\nstartFrom startTime;\nstartTime 0;\nstopAt endTime;\n"
          f"endTime {t_end:.6g};\ndeltaT {t_res / 100:.6g};\nwriteControl runTime;\nwriteInterval {t_end:.6g};\n"
          "writeFormat ascii;\nwritePrecision 8;\ntimeFormat general;\ntimePrecision 6;\nrunTimeModifiable no;\n",
        encoding="utf-8", newline="\n")
    (pdir / "case.foam").touch()
    return {"t_res": t_res, "duration": duration, "t_end": t_end, "m_dot": m_dot, "u_in": u_in, "case": pdir}


# --------------------------------------------------------------------------
# Auswertung
# --------------------------------------------------------------------------

def _scalars(path: Path) -> np.ndarray:
    """Skalarfeld einer Cloud-Datei (Liste oder gleichförmig ``N{wert}``)."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    body = text.split("// * * *", 2)[-1] if "// * * *" in text else text
    body = body.split("\n// ***")[0]
    m = re.search(r"(\d+)\s*\{\s*([-+0-9.eE]+)\s*\}", body)
    if m:
        return np.full(int(m.group(1)), float(m.group(2)))
    nums = re.findall(r"^\s*([-+0-9.eE]+)\s*$", body.split("(", 1)[-1], re.M)
    return np.array([float(x) for x in nums], dtype=float)


def _cloud_vectors(path: Path) -> np.ndarray:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    body = text.split("// * * *", 2)[-1]
    m = re.search(r"(\d+)\s*\{\s*(\([^)]*\))\s*\}", body)
    if m:
        return np.tile(_vectors(m.group(2)), (int(m.group(1)), 1))
    return _vectors(body)


def read_cloud(case: Path) -> dict | None:
    """Letzter Zeitschritt der Wolke: Position, Durchmesser, Partikel je Paket, aktiv (False = haftet)."""
    best, best_t = None, -1.0
    for d in Path(case).iterdir():
        try:
            t = float(d.name)
        except ValueError:
            continue
        if (d / "lagrangian" / CLOUD / "positions").exists() and t > best_t:
            best, best_t = d / "lagrangian" / CLOUD, t
    if best is None:
        return None
    pos = _cloud_vectors(best / "positions")
    n = len(pos)
    return {
        "time": best_t, "pos": pos, "d": _scalars(best / "d")[:n], "n_particle": _scalars(best / "nParticle")[:n],
        "active": _scalars(best / "active")[:n] > 0.5 if (best / "active").exists() else np.ones(n, bool),
    }


def last_introduced_mass(log_text: str) -> float:
    """Eingebrachte Partikelmasse (kg) laut Protokoll: Summe der Einbringer im letzten Cloud-Block."""
    blocks = log_text.rsplit("Cloud: ", 1)
    if len(blocks) < 2:
        return float("nan")
    return float(sum(float(x) for x in re.findall(r"mass introduced\s*=\s*([-+0-9.eE]+)", blocks[1])))


def evaluate(case: Path, ps: dict, *, rho_particle: float | None = None, introduced: float | None = None,
             axis: int = 2, bounds: tuple[float, float] | None = None, wall_area: float | None = None,
             q_scale: float = 1.0) -> dict:
    """Abscheidung je Größenklasse, Ort der Ablagerung und Bilanz aus der fertigen Partikelrechnung.

    ``introduced``: eingebrachte Masse (kg) aus dem Protokoll. ``q_scale``: Faktor Modell → ganzes Bauteil
    (2 bei Halbmodell). ``bounds``: Bereich der Strömungsachse für das Längsprofil."""
    cloud = read_cloud(case)
    rho_p = float(rho_particle or ps["density"])
    ds = list(ps["diameters_um"])
    if cloud is None:
        pos = np.zeros((0, 3))
        d = n_p = np.zeros(0)
        active = np.zeros(0, bool)
        t_last = float("nan")
    else:
        pos, d, n_p, active, t_last = cloud["pos"], cloud["d"], cloud["n_particle"], cloud["active"], cloud["time"]
    mass = rho_p * math.pi / 6.0 * d ** 3 * n_p                 # kg je Paket
    stuck = ~active
    mass_in = float(introduced) if introduced is not None and math.isfinite(introduced) else float("nan")
    per_in = mass_in / len(ds) if math.isfinite(mass_in) else float("nan")
    classes = []
    d_um = d * 1e6
    for dc in ds:
        sel = np.abs(d_um - dc) <= 1e-6 * max(dc, 1.0) + 1e-9
        dep = float(mass[sel & stuck].sum())
        moving = float(mass[sel & ~stuck].sum())
        classes.append({
            "diameter_um": dc, "mass_in": per_in, "deposited": dep, "in_domain": moving,
            "fraction": dep / per_in if per_in and math.isfinite(per_in) and per_in > 0 else float("nan"),
        })
    dep_all = float(mass[stuck].sum())
    moving_all = float(mass[~stuck].sum())
    out = {
        "diameters_um": ds, "classes": classes, "mass_in": mass_in, "deposited": dep_all, "in_domain": moving_all,
        "escaped": mass_in - dep_all - moving_all if math.isfinite(mass_in) else float("nan"),
        "deposited_fraction": dep_all / mass_in if math.isfinite(mass_in) and mass_in > 0 else float("nan"),
        "parcels_deposited": int(stuck.sum()), "parcels_in_domain": int((~stuck).sum()),
        "end_time": t_last, "wall": ps["wall"], "density": rho_p,
    }
    if wall_area and out["deposited_fraction"] == out["deposited_fraction"]:
        out["wall_area"] = float(wall_area)
    # Längsprofil der Ablagerung (Massenanteil je Abschnitt entlang der Strömungsachse)
    if stuck.any():
        x = pos[stuck, axis]
        lo, hi = bounds if bounds else (float(x.min()), float(x.max()))
        hi = hi if hi > lo else lo + 1e-9
        hist, edges = np.histogram(x, bins=AXIAL_BINS, range=(lo, hi), weights=mass[stuck])
        tot = hist.sum() or 1.0
        out["profile"] = [{"from": float(edges[i]), "to": float(edges[i + 1]), "share": float(hist[i] / tot)}
                          for i in range(AXIAL_BINS)]
        out["axis"] = "xyz"[axis]
    out["scale_to_component"] = q_scale
    out["points"] = np.column_stack([pos[stuck], d_um[stuck], mass[stuck]]) if stuck.any() else np.zeros((0, 5))
    return out


def save_points(case: Path, res: dict) -> str | None:
    """Ablagerungsorte als CSV (x, y, z in m, Durchmesser in µm, Masse in kg); Pfad relativ zum Fluidfall."""
    pts = res.get("points")
    if pts is None or len(pts) == 0:
        return None
    path = Path(case) / POINTS_FILE
    np.savetxt(path, pts, delimiter=";", header="x[m];y[m];z[m];d[um];masse[kg]", comments="", fmt="%.8g")
    return f"{CASE_DIR}/{POINTS_FILE}"
