"""Erzeugte Textdateien (OpenFOAM-Dictionaries, STL, JSON) müssen auch unter
Windows LF-Zeilenenden haben – OpenFOAM in WSL liest die Dateien."""

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]


def test_all_write_text_calls_force_lf():
    missing = []
    for f in PACKAGE.rglob("*.py"):
        if "tests" in f.parts:
            continue
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "write_text"):
                kw = {k.arg: k.value for k in node.keywords}
                ok = "newline" in kw and isinstance(kw["newline"], ast.Constant) and kw["newline"].value == "\n"
                if not ok:
                    missing.append(f"{f.relative_to(PACKAGE)}:{node.lineno}")
    assert not missing, "write_text ohne newline='\\n': " + ", ".join(missing)
