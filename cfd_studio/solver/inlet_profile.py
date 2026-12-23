"""Verteilung der Geschwindigkeit über einen Strömungseinlass (Formel oder Tabelle) und Drall.

Die Verteilung gibt nur die Form vor: Der Durchfluss der Öffnung bleibt genau der vorgegebene.
Formel in x, y, z (m), r (Abstand zur Öffnungsmitte, m) und R (Ersatzradius √(A/π), m), Rechenzeichen wie bei
den Gleichungszielen. Tabelle „r/R:Faktor; r/R:Faktor; …“, dazwischen linear."""

from __future__ import annotations

import math
import re

import numpy as np

from cfd_studio.solver.equation_goals import EquationError, _evaluate

_VARIABLES = re.compile(r"(?<![A-Za-z0-9_])(x|y|z|r|R)(?![A-Za-z0-9_])")


def factor(profile: str, xyz: np.ndarray, r: np.ndarray, radius: float) -> np.ndarray:
    """Formfaktor je Fläche (≥ 0, nicht überall 0)."""
    text = (profile or "").strip()
    if not text:
        return np.ones(len(r))
    if ":" in text:
        out = _table(text, r / radius)
    else:
        if "{" in text or "}" in text:
            raise ValueError("Profil: keine geschweiften Klammern, Variablen sind x, y, z, r, R")
        lookup = {"x": xyz[:, 0], "y": xyz[:, 1], "z": xyz[:, 2], "r": r, "R": np.full(len(r), radius)}
        try:
            out = np.broadcast_to(_evaluate(_VARIABLES.sub(r"{\1}", text), lookup), r.shape).astype(float)
        except EquationError as exc:
            # die Meldungen der Gleichungsziele nennen { } – im Profil gibt es keine Klammern
            text_ = str(exc).replace("Ziele stehen in geschweiften Klammern.", "Variablen sind x, y, z, r, R.")
            raise ValueError(f"Profil: {text_}") from None
    if not np.all(np.isfinite(out)) or np.any(out < 0) or not np.any(out > 0):
        raise ValueError("Profil: der Faktor muss überall eine Zahl ab null sein und irgendwo größer als null")
    return out


def _table(text: str, x: np.ndarray) -> np.ndarray:
    try:
        rows = [tuple(float(v.strip().replace(",", ".")) for v in part.split(":"))
                for part in text.split(";") if part.strip()]
        r, f = zip(*rows)
    except ValueError:
        raise ValueError("Profil: Tabelle als „r/R:Faktor; r/R:Faktor; …“ eingeben") from None
    if len(rows) < 2 or any(b <= a for a, b in zip(r, r[1:])) or min(f) < 0 or max(f) <= 0:
        raise ValueError("Profil: mindestens zwei Zeilen mit steigendem r/R und Faktoren ab null")
    return np.interp(x, r, f)


def check(profile: str) -> None:
    """Eingabe ohne Netz prüfen; ``ValueError`` mit verständlichem Text."""
    r = np.linspace(0.0, 1.0, 11)
    factor(profile, np.column_stack([r, r, r]), r, 1.0)


def velocities(centres: np.ndarray, areas: np.ndarray, flow: float, profile: str = "",
               swirl: float = 0.0) -> np.ndarray:
    """Geschwindigkeit je Fläche (n×3). ``areas``: Flächennormalen aus dem Gebiet hinaus (Betrag = Fläche),
    ``flow``: Volumenstrom hinein (m³/s), ``swirl``: rad/s, rechtsdrehend um die Einströmrichtung."""
    centres, areas = np.asarray(centres, float), np.asarray(areas, float)
    size = np.linalg.norm(areas, axis=1)
    inward = -areas / size[:, None]
    axis = -areas.sum(axis=0)
    axis /= np.linalg.norm(axis)
    offset = centres - (size[:, None] * centres).sum(axis=0) / size.sum()
    offset -= np.outer(offset @ axis, axis)
    r = np.linalg.norm(offset, axis=1)
    shape = factor(profile, centres, r, math.sqrt(size.sum() / math.pi))
    speed = flow * shape / (shape * size).sum()
    return speed[:, None] * inward + swirl * np.cross(axis, offset)
