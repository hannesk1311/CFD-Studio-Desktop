"""Einstellungen für die automatische Vernetzung mit snappyHexMesh.

Aufbau angelehnt an SolidWorks Flow Simulation:

* **Globales Netz** – Netzstufe 1 … 7 (:data:`GLOBAL_LEVELS`) setzt
  Grundzellgröße, Wandverfeinerung und Grenzschichtlagen; alle Werte bleiben
  einzeln änderbar.
* **Engstellen** – enge Kanäle und Spalte werden so weit verfeinert, dass
  mindestens ``gap_cells`` Zellen über den Spalt liegen.
* **Lokale Netze** (:class:`LocalRefinement`) – zusätzliche Verfeinerung an
  ausgewählten Flächen oder in einem Bereich (Quader, Zylinder, Kugel).

Längen der Grundeinstellung sind relativ zum Bezugsdurchmesser D, damit sie
für DN15 und DN500 gleichermaßen passen; lokale Bereiche werden absolut in
Metern angegeben. Jede Verfeinerungsstufe halbiert die Zellkantenlänge.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, replace

Vec = tuple[float, float, float]
KINDS = ("faces", "box", "cylinder", "sphere")
KIND_LABELS = {"faces": "Flächen", "box": "Quader", "cylinder": "Zylinder", "sphere": "Kugel"}
MAX_LEVEL = 6


@dataclass(frozen=True)
class LocalRefinement:
    """Lokales Netz.

    * ``faces``: Zellen an den Flächen ``faces`` (Flächennummern der STEP-Datei)
      bis zur Stufe ``level`` verfeinern, in einem Band von ``distance_cells``
      Zellen (der Zielgröße) Dicke.
    * ``box``: Quader von ``point1`` (min) bis ``point2`` (max).
    * ``cylinder``: Achse von ``point1`` nach ``point2``, Radius ``radius``.
    * ``sphere``: Mittelpunkt ``point1``, Radius ``radius``.
    """

    kind: str
    level: int
    name: str = ""
    faces: tuple[int, ...] = ()
    distance_cells: float = 3.0
    point1: Vec = (0.0, 0.0, 0.0)
    point2: Vec = (0.0, 0.0, 0.0)
    radius: float = 0.0

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"Unbekannte Art des lokalen Netzes: {self.kind}")
        if not 1 <= self.level <= MAX_LEVEL:
            raise ValueError(f"Verfeinerungsstufe 1 … {MAX_LEVEL}")
        if self.kind == "faces":
            if not self.faces:
                raise ValueError("Mindestens eine Fläche auswählen")
            if self.distance_cells <= 0:
                raise ValueError("Dicke der verfeinerten Zone muss positiv sein")
        if self.kind == "box" and any(b <= a for a, b in zip(self.point1, self.point2)):
            raise ValueError("Quader: Maximum muss in allen Richtungen größer als das Minimum sein")
        if self.kind in ("cylinder", "sphere") and self.radius <= 0:
            raise ValueError("Radius muss positiv sein")
        if self.kind == "cylinder" and math.dist(self.point1, self.point2) <= 0:
            raise ValueError("Zylinder: Anfangs- und Endpunkt der Achse müssen verschieden sein")

    @property
    def label(self) -> str:
        return self.name or KIND_LABELS[self.kind]

    def volume(self) -> float:
        """Volumen des Bereichs in m³ (Flächen: 0)."""
        if self.kind == "box":
            return math.prod(b - a for a, b in zip(self.point1, self.point2))
        if self.kind == "cylinder":
            return math.pi * self.radius**2 * math.dist(self.point1, self.point2)
        if self.kind == "sphere":
            return 4.0 / 3.0 * math.pi * self.radius**3
        return 0.0

    def bounds(self) -> tuple[Vec, Vec]:
        """Achsparallele Hülle des Bereichs."""
        import numpy as np

        if self.kind == "box":
            return self.point1, self.point2
        if self.kind == "sphere":
            c = np.array(self.point1)
            return tuple(c - self.radius), tuple(c + self.radius)
        a, b = np.array(self.point1), np.array(self.point2)
        return tuple(np.minimum(a, b) - self.radius), tuple(np.maximum(a, b) + self.radius)

    def contains(self, points):
        """Welche Punkte (n, 3) liegen im Bereich? (Flächen: keine)"""
        import numpy as np

        pts = np.asarray(points, dtype=float)
        if self.kind == "box":
            return np.all((pts >= self.point1) & (pts <= self.point2), axis=1)
        if self.kind == "sphere":
            return np.linalg.norm(pts - np.array(self.point1), axis=1) <= self.radius
        if self.kind == "cylinder":
            a, b = np.array(self.point1), np.array(self.point2)
            axis = b - a
            length = np.linalg.norm(axis)
            s = (pts - a) @ axis / length
            radial = np.linalg.norm((pts - a) - np.outer(s / length, axis), axis=1)
            return (s >= 0) & (s <= length) & (radial <= self.radius)
        return np.zeros(len(pts), dtype=bool)

    def describe(self) -> str:
        """Kurzbeschreibung in mm für Tabellen."""
        mm = lambda v: "(" + ", ".join(f"{1000 * x:.4g}" for x in v) + ")"  # noqa: E731
        if self.kind == "faces":
            return "Flächen " + ", ".join(f"F{f}" for f in self.faces) + f", Zone {self.distance_cells:g} Zellen"
        if self.kind == "box":
            return f"{mm(self.point1)} … {mm(self.point2)} mm"
        if self.kind == "cylinder":
            return f"Achse {mm(self.point1)} → {mm(self.point2)} mm, R = {1000 * self.radius:.4g} mm"
        return f"Mittelpunkt {mm(self.point1)} mm, R = {1000 * self.radius:.4g} mm"

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("faces", "point1", "point2"):
            d[k] = list(d[k])
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "LocalRefinement":
        d = dict(data)
        d["faces"] = tuple(int(f) for f in d.get("faces", ()))
        for k in ("point1", "point2"):
            if k in d:
                d[k] = tuple(float(x) for x in d[k])
        return cls(**d)


@dataclass(frozen=True)
class SnappySettings:
    """
    Attribute:
        cells_per_diameter: Kantenlänge des Hintergrundnetzes = D / Wert.
        surface_level: Verfeinerungsstufe an der Wand.
        feature_level: Verfeinerungsstufe an Kanten (Ein-/Auslassränder).
        n_layers: Anzahl Grenzschichtlagen an der Wand (0 = keine).
        expansion_ratio: Wachstumsfaktor der Grenzschichtlagen.
        final_layer_thickness: Dicke der äußersten Lage relativ zur angrenzenden Zelle.
        min_thickness: Mindestdicke relativ; dünnere Lagen werden nicht erzeugt.
        max_non_ortho: Grenze der Nichtorthogonalität beim Vernetzen (Grad).
        global_level: gewählte Netzstufe 1 … 7 (None = benutzerdefiniert).
        gap_cells: Mindestzahl Zellen über Engstellen (0 = aus).
        gap_max_level: höchste Stufe für die Engstellenverfeinerung.
        refinements: lokale Netze.
    """

    cells_per_diameter: float = 8.0
    surface_level: int = 1
    feature_level: int = 1
    n_layers: int = 3
    expansion_ratio: float = 1.2
    final_layer_thickness: float = 0.4
    min_thickness: float = 0.1
    max_non_ortho: float = 65.0
    global_level: int | None = 3
    gap_cells: int = 0
    gap_max_level: int = 3
    refinements: tuple[LocalRefinement, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.cells_per_diameter < 4:
            raise ValueError("Mindestens 4 Zellen je Durchmesser")
        if not 0 <= self.surface_level <= 5 or not 0 <= self.feature_level <= 5:
            raise ValueError("Verfeinerungsstufen 0 … 5")
        if self.n_layers < 0 or self.n_layers > 20:
            raise ValueError("Grenzschichtlagen 0 … 20")
        if not 1.0 <= self.expansion_ratio <= 2.0:
            raise ValueError("Wachstumsfaktor 1,0 … 2,0")
        if self.global_level is not None and self.global_level not in GLOBAL_LEVELS:
            raise ValueError("Netzstufe 1 … 7")
        if self.gap_cells < 0 or not 1 <= self.gap_max_level <= MAX_LEVEL:
            raise ValueError("Engstellen: Zellzahl ≥ 0, Stufe 1 … 6")

    def base_cell_size(self, diameter: float) -> float:
        return diameter / self.cells_per_diameter

    def wall_cell_size(self, diameter: float) -> float:
        return self.base_cell_size(diameter) / 2**self.surface_level

    def cell_size_at(self, diameter: float, level: int) -> float:
        return self.base_cell_size(diameter) / 2**level

    def first_layer_thickness(self, diameter: float) -> float:
        """Dicke der wandnächsten Grenzschichtlage (Sollwert, absolut)."""
        if self.n_layers == 0:
            return self.wall_cell_size(diameter)
        final = self.final_layer_thickness * self.wall_cell_size(diameter)
        return final / self.expansion_ratio ** (self.n_layers - 1)

    def refined(self, factor: float) -> "SnappySettings":
        """Für Netzstudien: Grundzellgröße um ``factor`` feiner."""
        return replace(self, cells_per_diameter=self.cells_per_diameter * factor, global_level=None)

    def with_level(self, level: int) -> "SnappySettings":
        """Netzstufe anwenden; lokale Netze und Engstellen bleiben erhalten."""
        return replace(self, global_level=level, **GLOBAL_LEVELS[level])

    def to_dict(self) -> dict:
        d = asdict(self)
        d["refinements"] = [r.to_dict() for r in self.refinements]
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "SnappySettings":
        d = dict(data)
        d["refinements"] = tuple(LocalRefinement.from_dict(r) for r in d.get("refinements", ()))
        if "global_level" not in data:   # ältere Projekte: Werte waren frei eingestellt
            d["global_level"] = None
        return cls(**d)


# Netzstufen ähnlich „Level of initial mesh“ in SolidWorks Flow Simulation.
GLOBAL_LEVELS: dict[int, dict] = {
    1: dict(cells_per_diameter=5.0, surface_level=1, feature_level=1, n_layers=2),
    2: dict(cells_per_diameter=6.0, surface_level=1, feature_level=1, n_layers=3),
    3: dict(cells_per_diameter=8.0, surface_level=1, feature_level=1, n_layers=3),
    4: dict(cells_per_diameter=10.0, surface_level=1, feature_level=1, n_layers=3),
    5: dict(cells_per_diameter=12.0, surface_level=2, feature_level=2, n_layers=4),
    6: dict(cells_per_diameter=16.0, surface_level=2, feature_level=2, n_layers=5),
    7: dict(cells_per_diameter=20.0, surface_level=2, feature_level=2, n_layers=5),
}
LEVEL_HINTS = {
    1: "Vorabschätzung – konvergiert bei komplexer Strömung u. U. nicht",
    2: "grob", 3: "Standard", 4: "fein", 5: "sehr fein", 6: "Detailuntersuchung",
    7: "Referenz / Netzstudie",
}
