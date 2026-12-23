"""Externe Strömung: aus den Bauteilen einer STEP-Datei den umströmten Berechnungsraum erzeugen.

Um die Bauteile entsteht ein Quader, die Bauteile werden ausgeschnitten. Der Rest ist das Strömungsvolumen und
wird wie „Körper ist das Strömungsvolumen“ weiterverarbeitet. Ohne Wärmeleitung in den Bauteilen."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

DIRECTIONS = ("x+", "x-", "y+", "y-", "z+", "z-")
INLET, OUTLET = "Anstroemung", "Abstroemung"
SIDES = ("Seite_1", "Seite_2", "Seite_3", "Seite_4")


@dataclass
class Margins:
    """Abstände des Quaders zu den Bauteilen, als Vielfache der größten Bauteilabmessung."""

    upstream: float = 2.0
    downstream: float = 5.0
    side: float = 2.0


def domain_box(lo, hi, direction: str, margins: Margins) -> tuple[list[float], list[float]]:
    """Ecken (min, max) des Quaders um den Hüllquader ``lo``…``hi`` der Bauteile."""
    if direction not in DIRECTIONS:
        raise ValueError(f"Strömungsrichtung unbekannt: {direction}")
    if min(margins.upstream, margins.downstream, margins.side) <= 0:
        raise ValueError("Die Abstände des Berechnungsraums müssen größer als 0 sein.")
    axis, forward = "xyz".index(direction[0]), direction[1] == "+"
    size = max(h - l for l, h in zip(lo, hi))
    low = [l - margins.side * size for l in lo]
    high = [h + margins.side * size for h in hi]
    before, after = margins.upstream * size, margins.downstream * size
    low[axis] = lo[axis] - (before if forward else after)
    high[axis] = hi[axis] + (after if forward else before)
    return low, high


def write_external_step(source: Path, target: Path, direction: str = "x+", margins: Margins | None = None) -> float:
    """Strömungsvolumen um die Körper aus ``source`` als STEP (mm) schreiben. Liefert die größte
    Bauteilabmessung in m."""
    import gmsh

    started = not gmsh.isInitialized()
    if started:
        gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
        gmsh.clear()
        gmsh.model.add("aussen")
        occ = gmsh.model.occ
        occ.importShapes(str(source))
        occ.synchronize()
        solids = gmsh.model.getEntities(3)
        if not solids:
            raise ValueError("Die STEP-Datei enthält keinen Volumenkörper.")
        boxes = [occ.getBoundingBox(3, t) for _, t in solids]
        lo = [min(b[i] for b in boxes) for i in range(3)]
        hi = [max(b[i + 3] for b in boxes) for i in range(3)]
        size = max(h - l for l, h in zip(lo, hi))
        low, high = domain_box(lo, hi, direction, margins or Margins())
        box = occ.addBox(*low, *(h - l for l, h in zip(low, high)))
        pieces, _ = occ.cut([(3, box)], solids)
        occ.synchronize()
        volumes = [t for d, t in pieces if d == 3]
        outer = max(volumes, key=lambda t: occ.getMass(3, t))
        rest = [(3, t) for _, t in gmsh.model.getEntities(3) if t != outer]      # Hohlräume in den Bauteilen
        if rest:
            occ.remove(rest, recursive=True)
            occ.synchronize()
        gmsh.write(str(target))
        return size / 1000.0
    finally:
        gmsh.option.setString("Geometry.OCCTargetUnit", "")
        if started:
            gmsh.finalize()
