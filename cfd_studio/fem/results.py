"""Ergebnisse aus der CalculiX-Datei ``.frd`` (ASCII) lesen und auswerten."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np


@dataclass
class FrdBlock:
    name: str
    components: list[str]
    nodes: np.ndarray           # Knotennummern
    values: np.ndarray          # (n, k)


@dataclass
class FrdResult:
    blocks: dict[str, FrdBlock] = field(default_factory=dict)

    def field(self, key: str) -> FrdBlock | None:
        return self.blocks.get(key)


def _floats(s: str, n: int) -> list[float]:
    return [float(s[i * 12:(i + 1) * 12]) for i in range(n) if s[i * 12:(i + 1) * 12].strip()]


def read_frd(path: Path) -> FrdResult:
    """Ergebnisblöcke der letzten Laststufe. Schlüssel: Blockname (DISP, STRESS, NDTEMP …) und
    zusätzlich der erste Komponentenname (z. B. COPEN, CPRESS – beide Kontaktblöcke heißen „CONTACT“)."""
    res = FrdResult()
    lines = Path(path).read_text(encoding="ascii", errors="replace").splitlines()
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        if line.startswith(" -4"):
            parts = line.split()
            name, ncomp = parts[1], int(parts[2])
            comps: list[str] = []
            i += 1
            while i < n and lines[i].startswith(" -5"):
                comps.append(lines[i].split()[1])
                i += 1
            ncomp = len([c for c in comps if c != "ALL"]) or ncomp
            ids, vals = [], []
            while i < n and not lines[i].startswith(" -3"):
                ln = lines[i]
                if ln.startswith(" -1"):
                    ids.append(int(ln[3:13]))
                    vals.append(_floats(ln[13:], 6))
                elif ln.startswith(" -2") and vals:
                    vals[-1] += _floats(ln[13:], 6)
                i += 1
            width = min(len(v) for v in vals) if vals else 0
            arr = np.array([v[:width] for v in vals]) if vals else np.zeros((0, 0))
            block = FrdBlock(name, [c for c in comps if c != "ALL"], np.array(ids, dtype=int), arr)
            res.blocks[name] = block                     # spätere Laststufen überschreiben frühere
            if block.components:
                res.blocks[block.components[0]] = block  # z. B. COPEN, CPRESS (beide Blöcke „CONTACT“)
        i += 1
    return res


def von_mises(s: np.ndarray) -> np.ndarray:
    """Vergleichsspannung aus (n, 6) = SXX SYY SZZ SXY SYZ SZX."""
    sx, sy, sz, txy, tyz, tzx = (s[:, k] for k in range(6))
    return np.sqrt(0.5 * ((sx - sy) ** 2 + (sy - sz) ** 2 + (sz - sx) ** 2) + 3.0 * (txy ** 2 + tyz ** 2 + tzx ** 2))


@dataclass
class BodyResult:
    body: str
    sigma_max: float            # MPa, max. Vergleichsspannung (von Mises, Knotenwerte)
    sigma_p95: float            # MPa, 95-%-Wert (weniger empfindlich für Spitzen an Kanten)
    disp_max: float             # mm
    t_min: float
    t_max: float
    t_at_sigma_max: float       # °C am Ort der höchsten Spannung
    where: tuple[float, float, float]   # mm, Ort der höchsten Spannung


def body_results(mesh, frd: FrdResult, temperatures: np.ndarray | None = None) -> dict[str, BodyResult]:
    s, u = frd.field("STRESS"), frd.field("DISP")
    if s is None or u is None:
        raise RuntimeError("Keine Spannungen/Verschiebungen in der Ergebnisdatei – ist CalculiX durchgelaufen?")
    vm = np.zeros(mesh.n_nodes)
    vm[s.nodes - 1] = von_mises(s.values[:, :6])
    um = np.zeros(mesh.n_nodes)
    um[u.nodes - 1] = np.linalg.norm(u.values[:, :3], axis=1)
    t = temperatures if temperatures is not None else np.zeros(mesh.n_nodes)
    out = {}
    for body in mesh.elements:
        nodes = mesh.body_nodes(body) - 1
        k = nodes[int(np.argmax(vm[nodes]))]
        out[body] = BodyResult(body, float(vm[nodes].max()), float(np.percentile(vm[nodes], 95)),
                               float(um[nodes].max()), float(t[nodes].min()), float(t[nodes].max()),
                               float(t[k]), tuple(float(v) for v in mesh.nodes[k]))
    return out


def contact_values(frd: FrdResult, comp: str) -> tuple[np.ndarray, np.ndarray]:
    """Kontaktgröße (z. B. ``COPEN`` Spaltweite, ``CPRESS`` Pressung) – Knoten und Werte."""
    for b in (frd.field(comp), frd.field("CONTACT")):
        if b is not None and comp in b.components and len(b.values):
            return b.nodes, b.values[:, b.components.index(comp)]
    return np.zeros(0, dtype=int), np.zeros(0)
