"""Gleichungsziele („Equation Goals“ wie in SolidWorks Flow): eine Formel aus vorhandenen Zielen.

Ziele stehen in geschweiften Klammern, zum Beispiel ``{Δp_t abgas} / {Δp_t wasser}``. Erlaubt sind Zahlen (auch mit
Dezimalkomma), ``+ - * / ^``, Klammern, die Konstanten ``pi`` und ``e`` und die Funktionen aus :data:`FUNCTIONS`.
Mehrere Werte einer Funktion trennt ein Semikolon: ``max(1,5; 2)``.

Die Formel wird nicht als Programm ausgeführt, sondern Knoten für Knoten gegen eine feste Liste geprüft. Gerechnet
wird aus den Verläufen der Ziele. Das geht während der Rechnung, danach und auch für ältere Läufe. Für die
Konvergenz zählen Gleichungsziele nicht."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass

import numpy as np

FUNCTIONS = {"sin": (np.sin, 1, 1), "cos": (np.cos, 1, 1), "tan": (np.tan, 1, 1), "exp": (np.exp, 1, 1),
             "ln": (np.log, 1, 1), "log": (np.log10, 1, 1), "sqrt": (np.sqrt, 1, 1), "abs": (np.abs, 1, 1),
             "min": (lambda *a: np.minimum.reduce(np.broadcast_arrays(*a)), 2, 20),
             "max": (lambda *a: np.maximum.reduce(np.broadcast_arrays(*a)), 2, 20)}
CONSTANTS = {"pi": np.pi, "e": np.e}
OPERATORS = {ast.Add: np.add, ast.Sub: np.subtract, ast.Mult: np.multiply, ast.Div: np.divide, ast.Pow: np.power}
MAX_LENGTH = 2000
_REF = re.compile(r"\{([^{}]*)\}")


class EquationError(ValueError):
    """Formel lässt sich nicht auswerten; der Text ist für die Oberfläche bestimmt."""


@dataclass
class EquationGoal:
    name: str
    expression: str
    unit: str = ""


def names(expression: str) -> list[str]:
    """Namen der verwendeten Ziele in der Reihenfolge ihres Auftretens."""
    return list(dict.fromkeys(m.strip() for m in _REF.findall(expression)))


def reference(name: str) -> str:
    """Schreibweise eines Ziels in der Formel. Geschweifte Klammern im Namen werden zu runden."""
    return "{" + name.replace("{", "(").replace("}", ")") + "}"


def rename(equations: list[EquationGoal], old: str, new: str) -> None:
    """Ziel umbenannt: alle Formeln nachziehen."""
    for e in equations:
        e.expression = e.expression.replace(reference(old), reference(new))


def _parse(expression: str) -> tuple[ast.expr, list[str]]:
    text = expression.strip()
    if not text:
        raise EquationError("Bitte eine Formel eingeben.")
    if len(text) > MAX_LENGTH:
        raise EquationError(f"Die Formel ist zu lang (höchstens {MAX_LENGTH} Zeichen).")
    refs = names(text)
    code = _REF.sub(lambda m: f" _z{refs.index(m.group(1).strip())} ", text)
    if "{" in code or "}" in code:
        raise EquationError("Eine geschweifte Klammer fehlt: Ziele stehen in { }.")
    code = re.sub(r"(?<=\d),(?=\d)", ".", code).replace(";", ",").replace("^", "**")
    try:
        return ast.parse(code.strip(), mode="eval").body, refs
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise EquationError("Die Formel ist unvollständig oder enthält einen Schreibfehler.") from None


def _calculate(node: ast.expr, values: list):
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        try:
            return float(node.value)
        except OverflowError:
            raise EquationError("Eine Zahl in der Formel ist zu groß.") from None
    if isinstance(node, ast.Name):
        m = re.fullmatch(r"_z(\d+)", node.id)
        if m and int(m.group(1)) < len(values):
            return values[int(m.group(1))]
        if node.id in CONSTANTS:
            return CONSTANTS[node.id]
        raise EquationError(f"„{node.id}“ ist unbekannt. Ziele stehen in geschweiften Klammern.")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        v = _calculate(node.operand, values)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
        return OPERATORS[type(node.op)](_calculate(node.left, values), _calculate(node.right, values))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        if node.func.id not in FUNCTIONS:
            raise EquationError(f"Die Funktion „{node.func.id}“ gibt es nicht. Möglich: {', '.join(FUNCTIONS)}.")
        fn, lo, hi = FUNCTIONS[node.func.id]
        if not lo <= len(node.args) <= hi:
            raise EquationError(f"„{node.func.id}“ braucht " + ("genau einen Wert." if hi == 1 else
                                                                "mehrere Werte, getrennt durch Semikolon."))
        return fn(*(_calculate(a, values) for a in node.args))
    raise EquationError("Die Formel enthält etwas, das hier nicht erlaubt ist.")


def _evaluate(expression: str, lookup: dict, one=False):
    """Formel mit ``lookup`` (Zielname → Zahl oder Feld) auswerten."""
    tree, refs = _parse(expression)
    missing = [r for r in refs if r not in lookup]
    if missing:
        raise EquationError("Ziel nicht vorhanden: " + ", ".join(f"„{m}“" for m in missing) + ".")
    try:
        with np.errstate(all="ignore"):
            out = _calculate(tree, [np.asarray(lookup[r], dtype=float) for r in refs])
    except RecursionError:
        raise EquationError("Die Formel ist zu tief verschachtelt.") from None
    if one and not np.all(np.isfinite(out)):
        if np.any(np.isinf(out)) and not _divides(tree):
            raise EquationError("Das Ergebnis ist zu groß.")
        raise EquationError("Kein gültiger Wert: Es wird durch null geteilt oder eine Funktion ist hier nicht "
                            "definiert.")
    return out


def _divides(tree: ast.expr) -> bool:
    return any(isinstance(n, ast.Div) for n in ast.walk(tree))


def _by_name(goals: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for g in goals:
        out.setdefault(reference(g["name"])[1:-1], g)
    return out


def check(expression: str, goals: list) -> str:
    """Fehlertext oder "". ``goals``: Ziele als dict, Objekt oder Name. Fehlende Werte (vor der ersten Rechnung)
    sind kein Fehler."""
    known = {reference(g if isinstance(g, str) else g["name"] if isinstance(g, dict) else g.name)[1:-1]
             for g in goals}
    try:
        out = _evaluate(expression, {k: 1.0 for k in known})
        if np.any(np.isinf(out)) and not _divides(_parse(expression)[0]):
            return "Das Ergebnis ist zu groß."
    except EquationError as exc:
        return str(exc)
    return ""


def _history(expression: str, used: list[tuple[str, dict]]):
    """Verlauf der Formel oder ``None``. Fluide rechnen unterschiedlich lange: Nach dem Ende gilt der letzte Wert."""
    if not used or any(not (g.get("history") and len(g["history"][0])) for _n, g in used):
        return None
    its = sorted({float(i) for _n, g in used for i in g["history"][0]})
    start = max(float(g["history"][0][0]) for _n, g in used)
    its = np.array([i for i in its if i >= start])
    vals = np.broadcast_to(_evaluate(expression, {n: np.interp(its, *map(np.asarray, g["history"])) for n, g in used}),
                           its.shape)
    ok = np.isfinite(vals)
    return (its[ok], np.array(vals[ok])) if ok.any() else None


def results(equations: list[EquationGoal], goals: list[dict]) -> list[dict]:
    """Gleichungsziele im Format der Zielzusammenfassung (``goals.summarize``), dazu ``equation`` und ``error``.
    Ein Gleichungsziel darf andere verwenden, die vor ihm stehen."""
    from cfd_studio.solver.goals import analysis_window, decimate, variation

    known, out = _by_name(goals), []
    for e in equations:
        r = {"name": e.name, "fluid": "", "quantity": "equation", "label": "Gleichungsziel", "unit": e.unit,
             "equation": e.expression, "error": "", "convergence": False, "tolerance": 0.01, "iterative": False,
             "value": None, "mean": None, "min": None, "max": None, "window": None, "variation": None,
             "converged": None, "mean_variation": None, "criterion": None, "history": None}
        try:
            _parse(e.expression)
            used = [(n, known[n]) for n in names(e.expression) if n in known]
            empty = [n for n, g in used if g.get("value") is None]
            if empty:
                raise EquationError("Noch kein Wert für " + ", ".join(f"„{n}“" for n in empty) + ".")
            r["value"] = float(_evaluate(e.expression, {n: g["value"] for n, g in used}, one=True))
            h = _history(e.expression, used)
            if h is not None:
                w = max((g.get("fixed_window") or 0 for _n, g in used), default=0) or analysis_window(h[0][-1])
                sel = h[1][h[0] >= h[0][-1] - w]
                var = variation(h[1], h[0], w)
                r.update(history=list(decimate(*h)), iterative=True, window=w, mean=float(np.mean(sel)),
                         min=float(sel.min()), max=float(sel.max()), variation=var if np.isfinite(var) else None)
        except EquationError as exc:
            r["error"] = str(exc)
        out.append(r)
        known.setdefault(reference(e.name)[1:-1], r)
    return out


def with_equations(goals: list[dict] | None, equations: list[EquationGoal]) -> list[dict]:
    """Ziele eines Laufs mit den jetzigen Gleichungszielen. Mit dem Lauf gespeicherte werden ersetzt, so gilt eine
    geänderte Formel sofort für alle Läufe."""
    plain = [g for g in goals or [] if not g.get("equation")]
    return plain + (results(equations, plain) if plain else [])


__all__ = ["EquationGoal", "EquationError", "FUNCTIONS", "names", "reference", "rename", "check", "results",
           "with_equations"]
