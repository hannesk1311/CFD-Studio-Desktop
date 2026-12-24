"""Testfälle rechnen (chtMultiRegionSimpleFoam). Startet NUR mit ``--freigabe``.

Aufruf (nach ``faelle.py``):
    python tools/kondensation_test/starten.py                      # zeigt nur die Randbedingungen
    python tools/kondensation_test/starten.py --freigabe           # alle Fälle rechnen
    python tools/kondensation_test/starten.py --freigabe t2a t2r   # einzelne
Danach: python tools/kondensation_test/auswerten.py
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import faelle  # noqa: E402


def main(argv: list[str] | None = None, runner=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("faelle", nargs="*", help="Namen; ohne Angabe alle")
    ap.add_argument("--ziel", type=Path, default=HERE / "faelle")
    ap.add_argument("--freigabe", action="store_true", help="Simulation wirklich starten")
    a = ap.parse_args(argv)
    names = a.faelle or list(faelle.CASES)
    if unknown := [n for n in names if n not in faelle.CASES]:
        ap.error(f"unbekannt: {', '.join(unknown)}")
    for n in names:
        print(f"{n} ({faelle.cells(faelle.CASES[n])} Zellen): {faelle.describe(faelle.CASES[n])}")
    if not a.freigabe:
        print("\nNichts gestartet. Zum Rechnen mit --freigabe aufrufen.")
        return 2
    runner = runner or faelle.default_runner()
    for n in names:
        case = a.ziel / n
        if not (case / "fall.json").exists():
            print(f"{n}: Fall fehlt, zuerst faelle.py aufrufen")
            return 1
        if (case / "postProcessing").exists():
            print(f"{n}: schon gerechnet – mit faelle.py neu aufbauen, wenn neu gerechnet werden soll")
            continue
        print(f"--- {n} …", flush=True)
        runner.run_step(case, ["chtMultiRegionSimpleFoam"], "chtMultiRegionSimpleFoam")
        print(f"    fertig (Protokoll: {case / 'log.chtMultiRegionSimpleFoam'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
