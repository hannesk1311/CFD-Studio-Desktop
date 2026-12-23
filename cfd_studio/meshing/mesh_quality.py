"""Netzqualität aus ``checkMesh``- und ``snappyHexMesh``-Protokollen bewerten.

Grenzwerte (für stationäre, inkompressible Rechnungen üblich):

=========================  =============  ============
Kennzahl                   Warnung ab     Fehler ab
=========================  =============  ============
Nichtorthogonalität max.   65°            80°
Schiefe (skewness) max.    4              8
Prismenabdeckung Wand      < 90 %         –
checkMesh-Fehler           –              jeder
=========================  =============  ============
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from cfd_studio.physics.models import Issue, Severity

NON_ORTHO_WARN, NON_ORTHO_ERROR = 65.0, 80.0
SKEW_WARN, SKEW_ERROR = 4.0, 8.0
LAYER_COVERAGE_WARN = 90.0


@dataclass
class MeshQuality:
    cells: int = 0
    hexahedra: int = 0
    prisms: int = 0
    polyhedra: int = 0
    max_non_ortho: float = 0.0
    avg_non_ortho: float = 0.0
    max_skewness: float = 0.0
    max_aspect_ratio: float = 0.0
    failed_checks: int = 0
    check_messages: list[str] = field(default_factory=list)
    layer_coverage: float | None = None   # Prozent der Wandflächen mit Prismen
    mesh_ok: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _num(pattern: str, text: str, cast=float, default=0):
    m = re.search(pattern, text)
    return cast(m.group(1)) if m else default


def parse_check_mesh(text: str) -> MeshQuality:
    q = MeshQuality()
    q.cells = _num(r"\n\s*cells:\s+(\d+)", text, int)
    q.hexahedra = _num(r"hexahedra:\s+(\d+)", text, int)
    q.prisms = _num(r"prisms:\s+(\d+)", text, int)
    q.polyhedra = _num(r"polyhedra:\s+(\d+)", text, int)
    q.max_non_ortho = _num(r"non-orthogonality Max:\s+([\d.eE+-]+)", text)
    q.avg_non_ortho = _num(r"non-orthogonality Max:\s+[\d.eE+-]+\s+average:\s+([\d.eE+-]+)", text)
    q.max_skewness = _num(r"Max skewness = ([\d.eE+-]+)", text)
    q.max_aspect_ratio = _num(r"Max aspect ratio = ([\d.eE+-]+)", text)
    q.failed_checks = _num(r"Failed (\d+) mesh checks", text, int)
    q.check_messages = [line.strip() for line in text.splitlines() if line.strip().startswith("***")]
    # checkMesh zählt hohe Schiefe, Nichtorthogonalität und Seitenverhältnisse als
    # Fehler; für die Rechnung gelten dafür die eigenen Grenzwerte oben
    # (Warnung/Fehler). Echte Netzfehler (negative Volumen, offene Zellen …) bleiben Fehler.
    q.mesh_ok = "Mesh OK" in text or (q.failed_checks > 0 and not hard_failures(q))
    return q


SOFT_CHECKS = ("skewness", "skew faces", "aspect ratio", "non-orthogonal", "non-orthogonality")


def hard_failures(q: MeshQuality) -> list[str]:
    """checkMesh-Meldungen, die echte Netzfehler sind (nicht nur Qualitätskennzahlen)."""
    hard = [m for m in q.check_messages if not any(k in m.lower() for k in SOFT_CHECKS)]
    if q.failed_checks and not q.check_messages:
        hard.append(f"{q.failed_checks} fehlgeschlagene Prüfungen")
    return hard


def parse_layer_coverage(snappy_log: str) -> float | None:
    """Anteil der Wandflächen mit Prismenschichten (letzte Angabe im Protokoll)."""
    hits = re.findall(r"Extruding \d+ out of \d+ faces \(([\d.]+)%\)", snappy_log)
    return float(hits[-1]) if hits else None


def _de(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def assess(q: MeshQuality) -> list[Issue]:
    issues = [Issue(
        Severity.INFO, "mesh_summary",
        f"Netz: {_de(q.cells)} Zellen"
        + f" (Hexaeder {_de(q.hexahedra)}, Prismen {_de(q.prisms)}, Polyeder {_de(q.polyhedra)})"
        + f", Nichtorthogonalität max. {q.max_non_ortho:.1f}° (Mittel {q.avg_non_ortho:.1f}°),"
        + f" Schiefe max. {q.max_skewness:.2f}"
        + (f", Prismenabdeckung {q.layer_coverage:.0f} %" if q.layer_coverage is not None else "")
        + ".",
    )]
    if not q.mesh_ok:
        detail = "; ".join(hard_failures(q)[:3]) or "siehe log.checkMesh"
        issues.append(Issue(Severity.ERROR, "mesh_failed",
                            f"checkMesh meldet Netzfehler: {detail}"))
    if q.max_non_ortho >= NON_ORTHO_ERROR:
        issues.append(Issue(Severity.ERROR, "non_ortho",
                            f"Nichtorthogonalität {q.max_non_ortho:.0f}° ist zu hoch (≥ {NON_ORTHO_ERROR:.0f}°)."))
    elif q.max_non_ortho >= NON_ORTHO_WARN:
        issues.append(Issue(Severity.WARNING, "non_ortho",
                            f"Nichtorthogonalität {q.max_non_ortho:.0f}° ist hoch – Konvergenz kann leiden."))
    if q.max_skewness >= SKEW_ERROR:
        issues.append(Issue(Severity.ERROR, "skewness", f"Schiefe {q.max_skewness:.1f} ist zu hoch."))
    elif q.max_skewness >= SKEW_WARN:
        issues.append(Issue(Severity.WARNING, "skewness",
                            f"Schiefe {q.max_skewness:.1f} ist hoch (einzelne verzerrte Zellen) – die Rechnung "
                            "läuft, an diesen Stellen ist sie ungenauer. Abhilfe: feinere Netzstufe oder "
                            "lokales Netz an engen Stellen."))
    if q.layer_coverage is not None and q.layer_coverage < LAYER_COVERAGE_WARN:
        issues.append(Issue(Severity.WARNING, "layers",
                            f"Nur {q.layer_coverage:.0f} % der Wand haben Grenzschichtprismen. "
                            "Wandnahe Größen (Wandschubspannung, Druckverlust) sind ungenauer."))
    return issues
