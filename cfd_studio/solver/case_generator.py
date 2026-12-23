"""Erzeugt OpenFOAM-Fallverzeichnisse aus einer :class:`PipeSetup`.

Die Oberfläche erzeugt nie selbst OpenFOAM-Dateien (Projektplan 3.3); sie
übergibt eine Fallbeschreibung an dieses Modul.

Unterstützte OpenFOAM-Linien (``Dialect``):

* ``ESI`` – openfoam.com (v1912 … v2506): ``simpleFoam``,
  ``transportProperties``, ``turbulenceProperties``.
* ``FOUNDATION`` – openfoam.org ab v11: ``foamRun -solver incompressibleFluid``,
  ``physicalProperties``, ``momentumTransport``.

Alle Unterschiede zwischen den Linien sind in diesem Modul gebündelt.
"""

from __future__ import annotations

import json
import math
from enum import Enum
from pathlib import Path

from cfd_studio.physics.models import PipeSetup, TurbulenceModel
from cfd_studio.postprocessing import calculations as calc

GENERATOR_VERSION = "0.1.0"
SETUP_FILE = "cfdstudio_setup.json"

PATCH_INLET = "inlet"
PATCH_OUTLET = "outlet"
PATCH_WALL = "wall"


class Dialect(str, Enum):
    ESI = "esi"
    FOUNDATION = "foundation"


def _header(cls: str, obj: str, location: str | None = None) -> str:
    loc = f'    location    "{location}";\n' if location else ""
    return (
        "/*--------------------------------*- C++ -*----------------------------------*\\\n"
        f"  Erzeugt von CFD Studio {GENERATOR_VERSION} – nicht manuell bearbeiten\n"
        "\\*---------------------------------------------------------------------------*/\n"
        "FoamFile\n{\n"
        "    version     2.0;\n"
        "    format      ascii;\n"
        f"    class       {cls};\n"
        f"{loc}"
        f"    object      {obj};\n"
        "}\n\n"
    )


def _fmt(x: float) -> str:
    return f"{x:.10g}"


# --------------------------------------------------------------------------
# Netz
# --------------------------------------------------------------------------

def block_mesh_dict(setup: PipeSetup) -> str:
    """O-Grid aus Kernquadrat und vier Ringblöcken; Rohrachse = z."""
    m = setup.mesh
    R, L = setup.radius, setup.length
    a = m.core_fraction * R
    c = R / math.sqrt(2.0)
    ring = [(-a, -a), (a, -a), (a, a), (-a, a), (-c, -c), (c, -c), (c, c), (-c, c)]
    verts = [(x, y, 0.0) for x, y in ring] + [(x, y, L) for x, y in ring]
    vtxt = "\n".join(f"    ({_fmt(x)} {_fmt(y)} {_fmt(z)})" for x, y, z in verts)

    n, nr, nz, g = m.n_core, m.n_radial, m.n_axial, m.wall_grading
    blocks = [
        f"    hex (0 1 2 3 8 9 10 11) ({n} {n} {nz}) simpleGrading (1 1 1)",
        f"    hex (4 5 1 0 12 13 9 8) ({n} {nr} {nz}) simpleGrading (1 {_fmt(g)} 1)",
        f"    hex (5 6 2 1 13 14 10 9) ({n} {nr} {nz}) simpleGrading (1 {_fmt(g)} 1)",
        f"    hex (6 7 3 2 14 15 11 10) ({n} {nr} {nz}) simpleGrading (1 {_fmt(g)} 1)",
        f"    hex (7 4 0 3 15 12 8 11) ({n} {nr} {nz}) simpleGrading (1 {_fmt(g)} 1)",
    ]
    arcs = []
    for z, off in ((0.0, 0), (L, 8)):
        for (i, j), (x, y) in zip(((4, 5), (5, 6), (6, 7), (7, 4)), ((0, -R), (R, 0), (0, R), (-R, 0))):
            arcs.append(f"    arc {i + off} {j + off} ({_fmt(x)} {_fmt(y)} {_fmt(z)})")

    inlet = ["(0 3 2 1)", "(0 1 5 4)", "(1 2 6 5)", "(2 3 7 6)", "(3 0 4 7)"]
    outlet = ["(8 9 10 11)", "(12 13 9 8)", "(13 14 10 9)", "(14 15 11 10)", "(15 12 8 11)"]
    wall = ["(4 5 13 12)", "(5 6 14 13)", "(6 7 15 14)", "(7 4 12 15)"]

    def patch(name: str, ptype: str, faces: list[str]) -> str:
        body = "\n".join(f"            {f}" for f in faces)
        return (
            f"    {name}\n    {{\n        type {ptype};\n        faces\n        (\n"
            f"{body}\n        );\n    }}"
        )

    return (
        _header("dictionary", "blockMeshDict", "system")
        + "convertToMeters 1;\n\n"
        + f"vertices\n(\n{vtxt}\n);\n\n"
        + "blocks\n(\n" + "\n".join(blocks) + "\n);\n\n"
        + "edges\n(\n" + "\n".join(arcs) + "\n);\n\n"
        + "boundary\n(\n"
        + "\n".join([
            patch(PATCH_INLET, "patch", inlet),
            patch(PATCH_OUTLET, "patch", outlet),
            patch(PATCH_WALL, "wall", wall),
        ])
        + "\n);\n"
    )


# --------------------------------------------------------------------------
# system/
# --------------------------------------------------------------------------

def control_dict(setup: PipeSetup, dialect: Dialect) -> str:
    if dialect is Dialect.FOUNDATION:
        app = "application     foamRun;\n\nsolver          incompressibleFluid;\n"
    else:
        app = "application     simpleFoam;\n"
    n = setup.controls.max_iterations
    return (
        _header("dictionary", "controlDict", "system")
        + app
        + "\nstartFrom       startTime;\nstartTime       0;\n"
        + f"stopAt          endTime;\nendTime         {n};\n"
        + "deltaT          1;\n"
        + f"writeControl    timeStep;\nwriteInterval   {min(n, setup.controls.monitor_interval)};\n"
        + "purgeWrite      3;\n"
        + "writeFormat     ascii;\nwritePrecision  10;\nwriteCompression off;\n"
        + "timeFormat      general;\ntimePrecision   6;\nrunTimeModifiable true;\n"
    )


def fv_schemes(setup: PipeSetup) -> str:
    turbulent = setup.resolved_turbulence is not TurbulenceModel.LAMINAR
    second = setup.resolved_turbulence.second_variable
    # Turbulent: begrenzte Gradienten und Upwind für k/ω. Mit linearen
    # Gradienten und limitedLinear stagnieren die Residuen im O-Grid-Kern
    # (Grenzzyklus); Δp/L ändert sich dadurch um < 1 %.
    div_turb = (
        "    div(phi,k)      bounded Gauss upwind;\n"
        f"    div(phi,{second}) bounded Gauss upwind;\n"
        if turbulent else ""
    )
    grad_default = "cellLimited Gauss linear 1" if turbulent else "Gauss linear"
    return (
        _header("dictionary", "fvSchemes", "system")
        + "ddtSchemes\n{\n    default         steadyState;\n}\n\n"
        + f"gradSchemes\n{{\n    default         {grad_default};\n"
        + "    grad(U)         cellLimited Gauss linear 1;\n}\n\n"
        + "divSchemes\n{\n    default         none;\n"
        + "    div(phi,U)      bounded Gauss linearUpwind grad(U);\n"
        + div_turb
        + "    div((nuEff*dev2(T(grad(U))))) Gauss linear;\n}\n\n"
        + "laplacianSchemes\n{\n    default         Gauss linear corrected;\n}\n\n"
        + "interpolationSchemes\n{\n    default         linear;\n}\n\n"
        + "snGradSchemes\n{\n    default         corrected;\n}\n\n"
        + "wallDist\n{\n    method          meshWave;\n}\n"
    )


def fv_solution(setup: PipeSetup, robust: bool = False) -> str:
    """Lösereinstellungen.

    Standard: SIMPLEC (``consistent yes``) mit Relaxation 0,9 – schnell bei
    Geschwindigkeits- oder Volumenstromvorgabe. ``robust``: klassisches SIMPLE
    mit Druckrelaxation 0,3 und Geschwindigkeit 0,7 – für Druckvorgaben am
    Ein- und Auslass, bei denen SIMPLEC divergieren kann."""
    c = setup.controls
    turbulent = setup.resolved_turbulence is not TurbulenceModel.LAMINAR
    second = setup.resolved_turbulence.second_variable
    fields = f"(U|k|{second})" if turbulent else "U"
    # Bei turbulenten Fällen wird U nicht in residualControl geprüft:
    # OpenFOAM verwendet das größte Komponentenresiduum, und die normierten
    # Residuen der Querkomponenten (Mittelwert ≈ 0) stagnieren auf
    # Rauschniveau, obwohl p, k, ω und die Hauptströmung auskonvergiert sind.
    if turbulent:
        res_lines = (
            f"        p               {_fmt(c.residual_p)};\n"
            f'        "(k|{second})"     {_fmt(c.residual_turbulence)};\n'
        )
    else:
        res_lines = (
            f"        p               {_fmt(c.residual_p)};\n"
            f"        U               {_fmt(c.residual_u)};\n"
        )
    relax_turb = f'        "(k|{second})"     0.7;\n' if turbulent else ""
    return (
        _header("dictionary", "fvSolution", "system")
        + "solvers\n{\n"
        + "    p\n    {\n        solver          GAMG;\n        smoother        DICGaussSeidel;\n"
        + "        tolerance       1e-08;\n        relTol          0.1;\n    }\n\n"
        + f'    "{fields}"\n    {{\n        solver          smoothSolver;\n'
        + "        smoother        symGaussSeidel;\n        tolerance       1e-09;\n"
        + "        relTol          0.1;\n    }\n}\n\n"
        + "SIMPLE\n{\n    nNonOrthogonalCorrectors 0;\n"
        + f"    consistent      {'no' if robust else 'yes'};\n\n"
        + "    residualControl\n    {\n"
        + res_lines
        + "    }\n}\n\n"
        + "relaxationFactors\n{\n"
        + ("    fields\n    {\n        p               0.3;\n    }\n" if robust else "")
        + "    equations\n    {\n"
        + f"        U               {'0.7' if robust else '0.9'};\n"
        + relax_turb
        + "    }\n}\n"
    )


def decompose_par_dict(n_processes: int, method: str = "axial", axis: str = "z") -> str:
    """Gebietszerlegung für Parallelrechnung.

    ``axial``: Scheiben entlang ``axis`` (Standard z = Rohrachse). Für gerade Rohre optimal,
    weil die Trennflächen zwischen den Prozessen minimal sind, und ohne
    externe Bibliothek verfügbar. ``scotch``: allgemeine Geometrien (später
    für CAD-Netze); benötigt eine OpenFOAM-Installation mit Scotch.
    """
    if n_processes < 2:
        raise ValueError("Zerlegung erst ab 2 Prozessen sinnvoll")
    head = _header("dictionary", "decomposeParDict", "system") + f"numberOfSubdomains {n_processes};\n\n"
    if method == "axial":
        counts = " ".join(str(n_processes) if a == axis else "1" for a in "xyz")
        return head + (
            "method          simple;\n\n"
            f"simpleCoeffs\n{{\n    n               ({counts});\n    delta           0.001;\n}}\n"
        )
    if method == "scotch":
        return head + "method          scotch;\n"
    raise ValueError(f"Unbekannte Zerlegungsmethode '{method}'")


def write_decomposition(case_dir: Path, n_processes: int, method: str = "axial",
                        axis: str = "z") -> None:
    (Path(case_dir) / "system" / "decomposeParDict").write_text(
        decompose_par_dict(n_processes, method, axis), encoding="utf-8", newline="\n"
    )


# --------------------------------------------------------------------------
# constant/
# --------------------------------------------------------------------------

def transport_file(setup: PipeSetup, dialect: Dialect) -> tuple[str, str]:
    nu = _fmt(setup.fluid.kinematic_viscosity)
    if dialect is Dialect.FOUNDATION:
        body = f"viscosityModel  constant;\n\nnu              [0 2 -1 0 0 0 0] {nu};\n"
        return "physicalProperties", _header("dictionary", "physicalProperties", "constant") + body
    body = f"transportModel  Newtonian;\n\nnu              [0 2 -1 0 0 0 0] {nu};\n"
    return "transportProperties", _header("dictionary", "transportProperties", "constant") + body


def turbulence_file(setup: PipeSetup, dialect: Dialect) -> tuple[str, str]:
    name = "momentumTransport" if dialect is Dialect.FOUNDATION else "turbulenceProperties"
    if setup.resolved_turbulence is TurbulenceModel.LAMINAR:
        body = "simulationType  laminar;\n"
    else:
        key = "model" if dialect is Dialect.FOUNDATION else "RASModel"
        body = (
            "simulationType  RAS;\n\nRAS\n{\n"
            f"    {key:<15} {setup.resolved_turbulence.value};\n    turbulence      on;\n"
            "    printCoeffs     on;\n}\n"
        )
    return name, _header("dictionary", name, "constant") + body


# --------------------------------------------------------------------------
# 0/ – Randbedingungen
# --------------------------------------------------------------------------

def _field(cls: str, name: str, dims: str, internal: str, patches: dict[str, str]) -> str:
    bf = "\n".join(
        f"    {p}\n    {{\n" + "".join(f"        {line}\n" for line in body.strip().split("\n")) + "    }"
        for p, body in patches.items()
    )
    return (
        _header(cls, name, "0")
        + f"dimensions      {dims};\n\ninternalField   {internal};\n\n"
        + f"boundaryField\n{{\n{bf}\n}}\n"
    )


def inlet_turbulence(setup: PipeSetup) -> tuple[float, float, float]:
    """Startwerte (k, ω, Mischungslänge) aus Turbulenzgrad und Durchmesser."""
    u = setup.mean_velocity
    k = 1.5 * (setup.turbulence_intensity * u) ** 2
    mixing_length = 0.07 * setup.diameter
    omega = math.sqrt(k) / (0.09**0.25 * mixing_length)
    return k, omega, mixing_length


def field_files(
    setup: PipeSetup, axial: bool = True, extra_patches: tuple[str, ...] = (),
    inlet_total_pressure: float | None = None,
    inlet_flow_rate: float | None = None,
) -> dict[str, str]:
    """Anfangs- und Randbedingungen.

    ``axial=True``: gerades Rohr in z-Richtung (Startwert U = Ū·e_z).
    ``axial=False``: beliebige Geometrie; der Einlass wird senkrecht zur
    Einlassfläche angeströmt (``surfaceNormalFixedValue``), Startwert U = 0.
    ``extra_patches``: weitere, leere Patches (z. B. Hintergrundnetz von
    snappyHexMesh), die eine Randbedingung brauchen.
    ``inlet_total_pressure``: Druckvorgabe am Einlass (Totaldruck in Pa
    gegenüber dem Auslass); der Volumenstrom ergibt sich dann aus der Rechnung.
    ``inlet_flow_rate``: Volumenstrom in m³/s, exakt über die vernetzte
    Einlassfläche eingehalten (auch bei Massenstromvorgabe, Q = ṁ/ρ).
    """
    u = setup.mean_velocity
    u_internal = f"uniform (0 0 {_fmt(u)})" if axial else "uniform (0 0 0)"
    if setup.inlet_velocity is not None and axial:
        u_inlet = f"type            fixedValue;\nvalue           uniform (0 0 {_fmt(u)});"
    elif setup.inlet_velocity is not None:
        # Normale zeigt nach außen → negativer Wert strömt ein
        u_inlet = (
            "type            surfaceNormalFixedValue;\n"
            f"refValue        uniform {_fmt(-u)};\n"
            "value           uniform (0 0 0);"
        )
    else:
        u_inlet = (
            "type            flowRateInletVelocity;\n"
            f"volumetricFlowRate constant {_fmt(setup.volumetric_flow_rate)};\n"
            "value           uniform (0 0 0);"
        )
    p_inlet = "type            zeroGradient;"
    if inlet_flow_rate is not None:
        u_inlet = (
            "type            flowRateInletVelocity;\n"
            f"volumetricFlowRate constant {_fmt(inlet_flow_rate)};\n"
            "value           uniform (0 0 0);"
        )
    if inlet_total_pressure is not None:
        p0 = _fmt(inlet_total_pressure / setup.fluid.density)   # kinematisch
        u_inlet = "type            pressureInletOutletVelocity;\nvalue           uniform (0 0 0);"
        p_inlet = f"type            totalPressure;\np0              uniform {p0};\nvalue           uniform {p0};"
    files = {
        "U": _field("volVectorField", "U", "[0 1 -1 0 0 0 0]", u_internal, {
            PATCH_INLET: u_inlet,
            # Ausströmen frei, Rückströmung unterbunden: verhindert Grenzzyklen, wenn
            # sich an Auslässen Rezirkulation ausbildet (z. B. kurze Abzweige)
            PATCH_OUTLET: ("type            inletOutlet;\ninletValue      uniform (0 0 0);\n"
                           "value           uniform (0 0 0);"),
            PATCH_WALL: "type            noSlip;",
        }),
        "p": _field("volScalarField", "p", "[0 2 -2 0 0 0 0]", "uniform 0", {
            PATCH_INLET: p_inlet,
            PATCH_OUTLET: "type            fixedValue;\nvalue           uniform 0;",
            PATCH_WALL: "type            zeroGradient;",
        }),
    }
    if setup.resolved_turbulence is TurbulenceModel.LAMINAR:
        return _add_extra_patches(files, extra_patches)

    k, omega, lm = inlet_turbulence(setup)
    files["k"] = _field("volScalarField", "k", "[0 2 -2 0 0 0 0]", f"uniform {_fmt(k)}", {
        PATCH_INLET: (
            "type            turbulentIntensityKineticEnergyInlet;\n"
            f"intensity       {_fmt(setup.turbulence_intensity)};\n"
            f"value           uniform {_fmt(k)};"
        ),
        PATCH_OUTLET: f"type            inletOutlet;\ninletValue      uniform {_fmt(k)};\nvalue           uniform {_fmt(k)};",
        PATCH_WALL: f"type            kqRWallFunction;\nvalue           uniform {_fmt(k)};",
    })
    if setup.resolved_turbulence is TurbulenceModel.K_EPSILON:
        eps = 0.09**0.75 * k**1.5 / lm
        files["epsilon"] = _field("volScalarField", "epsilon", "[0 2 -3 0 0 0 0]", f"uniform {_fmt(eps)}", {
            PATCH_INLET: (
                "type            turbulentMixingLengthDissipationRateInlet;\n"
                f"mixingLength    {_fmt(lm)};\n"
                f"value           uniform {_fmt(eps)};"
            ),
            PATCH_OUTLET: f"type            inletOutlet;\ninletValue      uniform {_fmt(eps)};\nvalue           uniform {_fmt(eps)};",
            PATCH_WALL: f"type            epsilonWallFunction;\nvalue           uniform {_fmt(eps)};",
        })
    else:
        files["omega"] = _field("volScalarField", "omega", "[0 0 -1 0 0 0 0]", f"uniform {_fmt(omega)}", {
            PATCH_INLET: (
                "type            turbulentMixingLengthFrequencyInlet;\n"
                f"mixingLength    {_fmt(lm)};\n"
                f"value           uniform {_fmt(omega)};"
            ),
            PATCH_OUTLET: f"type            inletOutlet;\ninletValue      uniform {_fmt(omega)};\nvalue           uniform {_fmt(omega)};",
            PATCH_WALL: f"type            omegaWallFunction;\nvalue           uniform {_fmt(omega)};",
        })
    files["nut"] = _field("volScalarField", "nut", "[0 2 -1 0 0 0 0]", "uniform 0", {
        PATCH_INLET: "type            calculated;\nvalue           uniform 0;",
        PATCH_OUTLET: "type            calculated;\nvalue           uniform 0;",
        PATCH_WALL: (
            # rau: Wandfunktion mit Sandrauheit (Cebeci/Bradshaw); glatt: Spalding (alle y+)
            f"type            nutkRoughWallFunction;\nKs              uniform {_fmt(setup.wall_roughness)};\n"
            "Cs              uniform 0.5;\nvalue           uniform 0;"
            if setup.wall_roughness > 0 else
            "type            nutUSpaldingWallFunction;\nvalue           uniform 0;"),
    })
    return _add_extra_patches(files, extra_patches)


def _add_extra_patches(files: dict[str, str], names: tuple[str, ...]) -> dict[str, str]:
    if not names:
        return files
    out = {}
    for field, text in files.items():
        body = "calculated;\n        value           uniform 0;" if field == "nut" else "zeroGradient;"
        entries = "".join(f"    {n}\n    {{\n        type            {body}\n    }}\n" for n in names)
        idx = text.rindex("}")
        out[field] = text[:idx] + entries + text[idx:]
    return out


# --------------------------------------------------------------------------
# Gesamtfall
# --------------------------------------------------------------------------

def write_case(setup: PipeSetup, case_dir: Path, dialect: Dialect = Dialect.ESI) -> Path:
    """Fallverzeichnis schreiben. Vorhandene, nicht von CFD Studio erzeugte
    Verzeichnisse werden nicht überschrieben."""
    case_dir = Path(case_dir)
    if case_dir.exists() and any(case_dir.iterdir()) and not (case_dir / SETUP_FILE).exists():
        raise FileExistsError(
            f"{case_dir} ist nicht leer und kein CFD-Studio-Fall – wird nicht überschrieben"
        )
    for sub in ("0", "constant", "system"):
        (case_dir / sub).mkdir(parents=True, exist_ok=True)

    (case_dir / "system" / "blockMeshDict").write_text(block_mesh_dict(setup), encoding="utf-8", newline="\n")
    (case_dir / "system" / "controlDict").write_text(control_dict(setup, dialect), encoding="utf-8", newline="\n")
    (case_dir / "system" / "fvSchemes").write_text(fv_schemes(setup), encoding="utf-8", newline="\n")
    (case_dir / "system" / "fvSolution").write_text(fv_solution(setup), encoding="utf-8", newline="\n")
    for name, text in (transport_file(setup, dialect), turbulence_file(setup, dialect)):
        (case_dir / "constant" / name).write_text(text, encoding="utf-8", newline="\n")

    for old in (case_dir / "0").iterdir():
        old.unlink()
    for name, text in field_files(setup).items():
        (case_dir / "0" / name).write_text(text, encoding="utf-8", newline="\n")

    meta = {
        "generator": "CFD Studio",
        "generator_version": GENERATOR_VERSION,
        "dialect": dialect.value,
        "case_type": "pipe",
        "resolved_turbulence": setup.resolved_turbulence.value,
        "reynolds": setup.reynolds,
        "cell_count": setup.mesh.cell_count,
        "reference_friction_factor": calc.friction_factor(setup.reynolds),
        "setup": setup.to_dict(),
    }
    (case_dir / SETUP_FILE).write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    (case_dir / "case.foam").touch()  # für ParaView/PyVista-Reader
    return case_dir


def read_case_setup(case_dir: Path) -> tuple[PipeSetup, Dialect]:
    meta = json.loads((Path(case_dir) / SETUP_FILE).read_text(encoding="utf-8"))
    return PipeSetup.from_dict(meta["setup"]), Dialect(meta["dialect"])


# --------------------------------------------------------------------------
# Beliebige Geometrie (Oberfläche → snappyHexMesh)
# --------------------------------------------------------------------------

def write_snappy_case(setup: PipeSetup, geometry, mesh_settings, case_dir: Path,
                      dialect: Dialect = Dialect.ESI) -> list[list[str]]:
    """Fall für eine Oberflächengeometrie schreiben (z. B. Rohrbogen).

    ``setup`` liefert Fluid, Einlass, Turbulenzmodell und Solvereinstellungen;
    ``setup.diameter`` ist der Bezugsdurchmesser. Liefert die
    Vernetzungsschritte für :meth:`CaseRunner.run_case`.
    """
    from cfd_studio.meshing.snappy import BACKGROUND_PATCH, write_mesh_files

    case_dir = Path(case_dir)
    if case_dir.exists() and any(case_dir.iterdir()) and not (case_dir / SETUP_FILE).exists():
        raise FileExistsError(
            f"{case_dir} ist nicht leer und kein CFD-Studio-Fall – wird nicht überschrieben"
        )
    for sub in ("0", "constant", "system"):
        (case_dir / sub).mkdir(parents=True, exist_ok=True)
    (case_dir / "system" / "controlDict").write_text(control_dict(setup, dialect), encoding="utf-8", newline="\n")
    (case_dir / "system" / "fvSchemes").write_text(fv_schemes(setup), encoding="utf-8", newline="\n")
    (case_dir / "system" / "fvSolution").write_text(fv_solution(setup), encoding="utf-8", newline="\n")
    for name, text in (transport_file(setup, dialect), turbulence_file(setup, dialect)):
        (case_dir / "constant" / name).write_text(text, encoding="utf-8", newline="\n")
    for old in (case_dir / "0").iterdir():
        old.unlink()
    for name, text in field_files(setup, axial=False, extra_patches=(BACKGROUND_PATCH,)).items():
        (case_dir / "0" / name).write_text(text, encoding="utf-8", newline="\n")
    steps = write_mesh_files(case_dir, geometry, mesh_settings)

    meta = {
        "generator": "CFD Studio",
        "generator_version": GENERATOR_VERSION,
        "dialect": dialect.value,
        "case_type": type(geometry).__name__,
        "resolved_turbulence": setup.resolved_turbulence.value,
        "reynolds": setup.reynolds,
        "geometry": {k: getattr(geometry, k) for k in geometry.__dataclass_fields__},
        "mesh_settings": mesh_settings.to_dict(),
        "setup": setup.to_dict(),
    }
    (case_dir / SETUP_FILE).write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    (case_dir / "case.foam").touch()
    return steps
