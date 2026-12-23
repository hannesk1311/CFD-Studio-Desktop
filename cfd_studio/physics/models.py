"""Physikalische Fallbeschreibung und Plausibilitätsprüfung.

Grundsatz aus dem Projektplan: Die Software verwendet keine physikalisch
ungeeigneten Einstellungen stillschweigend. :func:`check_pipe_setup` liefert
deshalb eine Liste von Hinweisen, die die Oberfläche anzeigen muss; Hinweise
der Stufe ``error`` blockieren den Rechenstart.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, replace
from enum import Enum
from typing import TYPE_CHECKING

from cfd_studio.physics.materials import Fluid

if TYPE_CHECKING:   # nur für Typangaben; zur Laufzeit zirkulärer Import
    from cfd_studio.physics.thermal import ThermalSettings
from cfd_studio.postprocessing import calculations as calc


class TurbulenceModel(str, Enum):
    AUTO = "auto"
    LAMINAR = "laminar"
    K_OMEGA_SST = "kOmegaSST"
    K_EPSILON = "realizableKE"

    @property
    def second_variable(self) -> str | None:
        """Zweite Transportgröße des Modells (omega bzw. epsilon)."""
        return {"kOmegaSST": "omega", "realizableKE": "epsilon"}.get(self.value)


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True)
class Issue:
    severity: Severity
    code: str
    message: str
    suggestion: float | None = None   # vorgeschlagener Wert (z. B. Fluidtemperatur), per Doppelklick übernehmbar


@dataclass(frozen=True)
class PipeMesh:
    """Strukturiertes O-Grid für ein gerades Kreisrohr (blockMesh).

    Attribute:
        n_core: Zellen entlang einer Kante des quadratischen Kernblocks
            (= Zellen je Viertelumfang).
        n_radial: Zellen zwischen Kernblock und Wand.
        n_axial: Zellen in Rohrachse.
        wall_grading: Verhältnis innerste/wandnächste Zellhöhe (> 1 verfeinert
            zur Wand hin).
        core_fraction: Halbe Kantenlänge des Kernblocks bezogen auf den Radius.
    """

    n_core: int = 10
    n_radial: int = 10
    n_axial: int = 150
    wall_grading: float = 4.0
    core_fraction: float = 0.5

    def refined(self, factor: float) -> "PipeMesh":
        """Alle Zellzahlen um ``factor`` skalieren (für Netzstudien)."""
        return replace(
            self,
            n_core=max(2, round(self.n_core * factor)),
            n_radial=max(2, round(self.n_radial * factor)),
            n_axial=max(2, round(self.n_axial * factor)),
        )

    @property
    def cell_count(self) -> int:
        return (self.n_core**2 + 4 * self.n_core * self.n_radial) * self.n_axial

    def wall_cell_height(self, radius: float) -> float:
        """Höhe der wandnächsten Zelle auf den Hauptachsen (größter Wert)."""
        span = radius * (1.0 - self.core_fraction)
        n, g = self.n_radial, self.wall_grading
        if n == 1 or g == 1.0:
            return span / n
        r = g ** (1.0 / (n - 1))
        return span * (r - 1.0) / (r**n - 1.0)


@dataclass(frozen=True)
class SolverControls:
    max_iterations: int = 2000
    residual_p: float = 1e-5
    residual_u: float = 1e-6
    residual_turbulence: float = 1e-6
    # Alle ``monitor_interval`` Iterationen werden Zwischenstände geschrieben (die
    # letzten drei bleiben erhalten); daraus wird die Stabilität der Zielgröße
    # Druckverlust bewertet (wie „Goals“ in SolidWorks Flow Simulation).
    monitor_interval: int = 100


@dataclass(frozen=True)
class PipeSetup:
    """Vollständige, reproduzierbare Beschreibung eines Rohrströmungsfalls.

    Genau eine der beiden Einlassgrößen muss gesetzt sein.
    """

    diameter: float
    length: float
    fluid: Fluid
    inlet_velocity: float | None = None
    volumetric_flow_rate: float | None = None
    turbulence: TurbulenceModel = TurbulenceModel.AUTO
    turbulence_intensity: float = 0.05
    mesh: PipeMesh = field(default_factory=PipeMesh)
    controls: SolverControls = field(default_factory=SolverControls)
    wall_roughness: float = 0.0           # äquivalente Sandrauheit k_s in m (0 = hydraulisch glatt)

    def __post_init__(self) -> None:
        if self.wall_roughness < 0:
            raise ValueError("Wandrauheit darf nicht negativ sein")
        if self.diameter <= 0 or self.length <= 0:
            raise ValueError("Durchmesser und Länge müssen positiv sein")
        given = [v is not None for v in (self.inlet_velocity, self.volumetric_flow_rate)]
        if sum(given) != 1:
            raise ValueError(
                "Genau eine Einlassgröße angeben: inlet_velocity oder volumetric_flow_rate"
            )
        value = self.inlet_velocity if self.inlet_velocity is not None else self.volumetric_flow_rate
        if value <= 0:
            raise ValueError("Einlassgröße muss positiv sein (Strömung in +z-Richtung)")

    @property
    def radius(self) -> float:
        return self.diameter / 2.0

    @property
    def mean_velocity(self) -> float:
        if self.inlet_velocity is not None:
            return self.inlet_velocity
        return calc.mean_velocity_from_flow_rate(self.volumetric_flow_rate, self.diameter)

    @property
    def flow_rate(self) -> float:
        return self.mean_velocity * calc.pipe_area(self.diameter)

    @property
    def reynolds(self) -> float:
        return calc.reynolds_number(
            self.mean_velocity, self.diameter, self.fluid.kinematic_viscosity
        )

    @property
    def resolved_turbulence(self) -> TurbulenceModel:
        """Bei AUTO: laminar unterhalb Re 2300, sonst k-ω SST."""
        if self.turbulence is not TurbulenceModel.AUTO:
            return self.turbulence
        return (
            TurbulenceModel.LAMINAR
            if self.reynolds < calc.LAMINAR_LIMIT
            else TurbulenceModel.K_OMEGA_SST
        )

    def to_dict(self) -> dict:
        data = asdict(self)
        data["fluid"] = self.fluid.to_dict()
        data["turbulence"] = self.turbulence.value
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "PipeSetup":
        return cls(
            diameter=float(data["diameter"]),
            length=float(data["length"]),
            fluid=Fluid.from_dict(data["fluid"]),
            inlet_velocity=data.get("inlet_velocity"),
            volumetric_flow_rate=data.get("volumetric_flow_rate"),
            turbulence=TurbulenceModel(data.get("turbulence", "auto")),
            turbulence_intensity=float(data.get("turbulence_intensity", 0.05)),
            mesh=PipeMesh(**data.get("mesh", {})),
            controls=SolverControls(**data.get("controls", {})),
            wall_roughness=float(data.get("wall_roughness", 0.0)),
        )


MACH_WARN, MACH_ERROR = 0.2, 0.3
KS_PLUS_ROUGH = 25   # ab hier (bis 90) stimmt die Wandfunktion mit Colebrook überein (geprüft: +0,6 % bei k_s⁺ ≈ 30)


def _mach_issues(setup: PipeSetup) -> list[Issue]:
    """Machzahl prüfen: inkompressibel nur bis Ma ≈ 0,3 zulässig.

    Bewertet wird die mittlere Einlassgeschwindigkeit; in Verengungen kann
    die örtliche Geschwindigkeit deutlich höher liegen, daher Warnung ab 0,2.
    """
    fluid = setup.fluid
    a = fluid.speed_of_sound
    if a is None:
        # unbekanntes Gas ohne Schallgeschwindigkeit: grobe Abschätzung über die Dichte
        if fluid.density < 10.0 and setup.mean_velocity > 100.0:
            return [Issue(Severity.ERROR, "compressible",
                          f"Gasströmung mit {setup.mean_velocity:.0f} m/s: Machzahl vermutlich > 0,3. "
                          "Die inkompressible Rechnung ist hier nicht zulässig.")]
        return []
    if not fluid.is_gas:
        return []
    ma = setup.mean_velocity / a
    if ma >= MACH_ERROR:
        return [Issue(Severity.ERROR, "compressible",
                      f"Machzahl am Einlass Ma = {ma:.2f} ≥ 0,3: Die Strömung ist kompressibel, die "
                      "inkompressible Rechnung ist nicht zulässig. Geschwindigkeit verringern.")]
    if ma >= MACH_WARN:
        return [Issue(Severity.WARNING, "compressible",
                      f"Machzahl am Einlass Ma = {ma:.2f}. In Engstellen kann Ma > 0,3 erreicht werden – "
                      "Ergebnis auf Kompressibilitätseffekte prüfen.")]
    return [Issue(Severity.INFO, "mach", f"Machzahl am Einlass Ma = {ma:.3f} (inkompressibel zulässig).")]


def _int_de(x: float) -> str:
    """Ganzzahl mit deutschem Tausenderpunkt (49.810)."""
    return f"{x:,.0f}".replace(",", ".")


def check_pipe_setup(setup: PipeSetup) -> list[Issue]:
    """Physikalische Plausibilität eines Rohrfalls prüfen."""
    issues: list[Issue] = []
    re = setup.reynolds
    regime = calc.flow_regime(re)
    model = setup.resolved_turbulence
    issues.append(
        Issue(Severity.INFO, "reynolds", f"Reynolds-Zahl Re = {_int_de(re)} ({regime}).")
    )

    if model is TurbulenceModel.LAMINAR and re >= calc.TURBULENT_LIMIT:
        issues.append(Issue(
            Severity.ERROR, "laminar_at_high_re",
            f"Laminares Modell bei Re = {_int_de(re)} ist physikalisch nicht sinnvoll. "
            "Bitte ein Turbulenzmodell wählen.",
        ))
    elif model is not TurbulenceModel.LAMINAR and re < calc.LAMINAR_LIMIT:
        issues.append(Issue(
            Severity.WARNING, "turbulent_at_low_re",
            f"Re = {_int_de(re)} liegt im laminaren Bereich. Turbulenzmodelle überschätzen hier "
            "in der Regel den Druckverlust; empfohlen ist das laminare Modell.",
        ))
    if regime == "transitional":
        issues.append(Issue(
            Severity.WARNING, "transitional",
            f"Re = {_int_de(re)} liegt im Übergangsbereich (2300–4000). Weder laminare "
            "Rechnung noch RANS-Modelle sind hier verlässlich; Ergebnisse nur als "
            "grobe Abschätzung verwenden.",
        ))

    le = calc.entrance_length(re, setup.diameter)
    needed = le + 5.0 * setup.diameter
    if setup.length < needed:
        issues.append(Issue(
            Severity.WARNING, "short_pipe",
            f"Einlauflänge ≈ {le:.3g} m ({le / setup.diameter:.0f} D). Für einen "
            f"Vergleich mit ausgebildeter Strömung wird L ≥ {needed:.3g} m benötigt "
            f"(aktuell {setup.length:.3g} m). Der berechnete Druckverlust enthält "
            "Einlaufeffekte.",
        ))

    if model is not TurbulenceModel.LAMINAR:
        f = calc.friction_factor_colebrook(re)
        h = setup.mesh.wall_cell_height(setup.radius)
        yplus = calc.yplus_of_first_cell(h, setup.mean_velocity, f, setup.fluid.kinematic_viscosity)
        issues.append(Issue(
            Severity.INFO, "yplus",
            f"Geschätztes y+ der wandnächsten Zelle ≈ {yplus:.1f} "
            "(Spalding-Wandfunktion, gültig für alle y+).",
        ))
        if 5.0 < yplus < 30.0:
            issues.append(Issue(
                Severity.WARNING, "yplus_buffer",
                f"y+ ≈ {yplus:.1f} liegt in der Pufferschicht. Für genaue Wandschubspannung "
                "y+ ≈ 1 (feiner) oder y+ > 30 (gröber) anstreben.",
            ))

    issues += _mach_issues(setup)

    if setup.mesh.n_axial * setup.diameter / setup.length < 2.0:
        issues.append(Issue(
            Severity.WARNING, "axial_resolution",
            "Weniger als 2 Zellen je Durchmesser in Achsrichtung. Axiale Auflösung erhöhen.",
        ))
    if not math.isfinite(re):
        issues.append(Issue(Severity.ERROR, "invalid", "Ungültige Eingabewerte."))
    return issues


def has_errors(issues: list[Issue]) -> bool:
    return any(i.severity is Severity.ERROR for i in issues)


# --------------------------------------------------------------------------
# Strömungseinstellungen für importierte Geometrien (STEP)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class FlowSettings:
    """Physik eines Falls unabhängig von der Geometrie.

    ``inlet_kind`` und Einheit von ``inlet_value``:

    * ``velocity`` – mittlere Geschwindigkeit in m/s
    * ``flow_rate`` – Volumenstrom in m³/s (Summe aller Einlässe)
    * ``mass_flow`` – Massenstrom in kg/s (Summe aller Einlässe)
    * ``pressure`` – Totaldruck am Einlass in Pa gegenüber dem Auslass
      (statisch 0 Pa); der Volumenstrom ergibt sich aus der Rechnung.
    """

    fluid: Fluid = field(default_factory=lambda: _default_fluid())
    inlet_kind: str = "velocity"
    inlet_value: float = 1.0
    turbulence: TurbulenceModel = TurbulenceModel.AUTO
    turbulence_intensity: float = 0.05
    controls: SolverControls = field(default_factory=SolverControls)
    thermal: "ThermalSettings | None" = None   # None = ohne Wärmeübertragung
    wall_roughness: float = 0.0                 # k_s in m (0 = hydraulisch glatt)

    def __post_init__(self) -> None:
        if self.inlet_kind not in INLET_KINDS:
            raise ValueError(f"Unbekannte Einlassvorgabe '{self.inlet_kind}'")
        if self.inlet_value <= 0:
            raise ValueError("Einlasswert muss positiv sein")

    @property
    def pressure_driven(self) -> bool:
        return self.inlet_kind == "pressure"

    def mean_velocity(self, inlet_area: float) -> float:
        """Mittlere Einlassgeschwindigkeit. Bei Druckvorgabe eine Schätzung
        (Bernoulli mit Gesamtverlust ζ ≈ 1: Δp = ρ·u²), nur für Reynolds-Zahl,
        Modellwahl und Startwerte."""
        if self.inlet_kind == "velocity":
            return self.inlet_value
        if self.inlet_kind == "flow_rate":
            return self.inlet_value / inlet_area
        if self.inlet_kind == "mass_flow":
            return self.inlet_value / (self.fluid.density * inlet_area)
        return math.sqrt(self.inlet_value / self.fluid.density)

    def to_setup(self, diameter: float, inlet_area: float, length: float) -> PipeSetup:
        """Für den Fallgenerator: Bezugsdurchmesser = Einlassdurchmesser.

        Ein Volumenstrom wird über die tatsächliche Einlassfläche in eine
        Geschwindigkeit umgerechnet (Randbedingung senkrecht zur Fläche).
        """
        return PipeSetup(
            diameter=diameter, length=length, fluid=self.fluid,
            inlet_velocity=self.mean_velocity(inlet_area),
            turbulence=self.turbulence, turbulence_intensity=self.turbulence_intensity,
            controls=self.controls, wall_roughness=self.wall_roughness,
        )

    def to_dict(self) -> dict:
        return {
            "fluid": self.fluid.to_dict(),
            "inlet_kind": self.inlet_kind,
            "inlet_value": self.inlet_value,
            "turbulence": self.turbulence.value,
            "turbulence_intensity": self.turbulence_intensity,
            "controls": asdict(self.controls),
            "thermal": self.thermal.to_dict() if self.thermal else None,
            "wall_roughness": self.wall_roughness,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "FlowSettings":
        from cfd_studio.physics.thermal import ThermalSettings

        return cls(
            fluid=Fluid.from_dict(data["fluid"]),
            inlet_kind=data.get("inlet_kind", "velocity"),
            inlet_value=float(data.get("inlet_value", 1.0)),
            turbulence=TurbulenceModel(data.get("turbulence", "auto")),
            turbulence_intensity=float(data.get("turbulence_intensity", 0.05)),
            controls=SolverControls(**data.get("controls", {})),
            thermal=ThermalSettings.from_dict(data["thermal"]) if data.get("thermal") else None,
            wall_roughness=float(data.get("wall_roughness", 0.0)),
        )


INLET_KINDS = ("velocity", "flow_rate", "mass_flow", "pressure")


def _default_fluid() -> Fluid:
    from cfd_studio.physics.materials import WATER_20C

    return WATER_20C


GENERAL_CHECKS = {"reynolds", "laminar_at_high_re", "turbulent_at_low_re", "transitional",
                  "compressible", "mach", "invalid"}


def check_flow(setup: PipeSetup, first_layer: float | None = None) -> list[Issue]:
    """Plausibilitätsprüfung für beliebige Geometrien.

    Rohrspezifische Prüfungen (Einlauflänge, O-Grid) entfallen. Mit der
    Dicke der wandnächsten Prismenschicht wird y+ abgeschätzt.
    """
    issues = [i for i in check_pipe_setup(setup) if i.code in GENERAL_CHECKS]
    if first_layer and setup.resolved_turbulence is not TurbulenceModel.LAMINAR:
        f = calc.friction_factor_colebrook(max(setup.reynolds, 4000.0))
        yplus = calc.yplus_of_first_cell(first_layer, setup.mean_velocity, f,
                                         setup.fluid.kinematic_viscosity)
        rough = setup.wall_roughness > 0
        issues.append(Issue(Severity.INFO, "yplus",
                            f"Geschätztes y+ an der Wand ≈ {yplus:.0f} "
                            + ("(Rauheits-Wandfunktion)." if rough else
                               "(Spalding-Wandfunktion, gültig für alle y+).")))
        if rough and first_layer < setup.wall_roughness:
            issues.append(Issue(Severity.WARNING, "roughness_layer",
                                f"Die wandnächste Zellschicht ({first_layer * 1000:.3g} mm) ist dünner als die "
                                f"Rauheit k_s = {setup.wall_roughness * 1000:.3g} mm. Die Rauheits-Wandfunktion "
                                "setzt Zellen größer als die Rauheitserhebungen voraus – weniger oder dickere "
                                "Grenzschichtlagen wählen."))
    issues += roughness_issues(setup)
    return issues


def roughness_issues(setup: PipeSetup) -> list[Issue]:
    """Hinweise zur Wandrauheit (gelten für Rohr und beliebige Geometrie)."""
    if setup.wall_roughness <= 0:
        return []
    rel = setup.wall_roughness / setup.diameter
    out = []
    if setup.resolved_turbulence is TurbulenceModel.LAMINAR:
        out.append(Issue(Severity.INFO, "roughness_laminar",
                         "Laminare Strömung: Die Wandrauheit hat keinen Einfluss auf den Druckverlust."))
    else:
        f_s, f_r = calc.friction_factor_colebrook(setup.reynolds), calc.friction_factor_colebrook(setup.reynolds, rel)
        out.append(Issue(Severity.INFO, "roughness",
                         f"Wandrauheit k_s = {setup.wall_roughness * 1000:.3g} mm (k/D = {rel:.2g}): "
                         f"Rohrreibung nach Colebrook {f_r / f_s - 1:+.0%} gegenüber glatt."))
        # dimensionslose Rauheit k_s+ = k_s·u_τ/ν mit u_τ aus Colebrook (rau)
        ks_plus = setup.wall_roughness * setup.mean_velocity * math.sqrt(f_r / 8) / setup.fluid.kinematic_viscosity
        if 2.25 < ks_plus < KS_PLUS_ROUGH:
            out.append(Issue(Severity.WARNING, "roughness_transitional",
                             f"Rauheit im Übergangsbereich (k_s⁺ ≈ {ks_plus:.0f}, voll rau ab ≈ {KS_PLUS_ROUGH}). "
                             "Die Rauheits-Wandfunktion folgt hier Nikuradse (Sandrauheit) und ergibt deutlich "
                             "weniger Reibung als Colebrook für technische Rohre – geprüft: k_s⁺ ≈ 5 → −20 %, "
                             "voll rau k_s⁺ ≈ 30 → +0,6 %. Druckverlust eher als Untergrenze verstehen."))
    if rel > 0.05:
        out.append(Issue(Severity.WARNING, "roughness_large",
                         f"Sehr große relative Rauheit k/D = {rel:.2g} (> 0,05): außerhalb des Gültigkeitsbereichs "
                         "von Colebrook und der Rauheits-Wandfunktion."))
    return out
