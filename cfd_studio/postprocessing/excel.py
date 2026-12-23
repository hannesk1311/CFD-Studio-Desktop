"""Tabellen als Excel-Arbeitsmappe (.xlsx) mit einem Blatt je Tabelle. Braucht ``openpyxl``."""

from __future__ import annotations

import re
from pathlib import Path

NUMBER = re.compile(r"^\s*-?\d+(?:[.,]\d+)?(?:[eE][+-]?\d+)?\s*$")
FORBIDDEN = str.maketrans({c: "-" for c in r"[]:*?/\\"})


def available() -> bool:
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        return False
    return True


def _value(x):
    """Reine Zahlen als Zahl (Komma oder Punkt als Dezimalzeichen), alles andere als Text."""
    if isinstance(x, str) and NUMBER.match(x):
        return float(x.replace(",", "."))
    return x


def write_workbook(path: Path, sheets: list[tuple[str, list, list]]) -> Path:
    """``sheets``: (Blattname, Kopfzeile, Zeilen). Leere Tabellen bekommen nur die Kopfzeile."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, header, rows in sheets:
        ws = wb.create_sheet(str(name).translate(FORBIDDEN)[:31] or "Tabelle")
        ws.append([str(h) for h in header])
        for row in rows:
            ws.append([_value(x) for x in row])
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill("solid", fgColor="E3EAF2")
        ws.freeze_panes = "A2"
        for i, column in enumerate(ws.iter_cols(), start=1):
            longest = max((len(f"{c.value:.6g}" if isinstance(c.value, float) else str(c.value or "")) for c in column),
                          default=0)
            ws.column_dimensions[get_column_letter(i)].width = min(60, max(7, longest + 2))
    path = Path(path)
    wb.save(path)
    return path
