"""Wärmeströme zwischen den Bereichen eines Laufs, als Kanten eines Wärmeflussdiagramms."""

from __future__ import annotations

SURROUNDINGS = "Umgebung"
SMALL = 1e-3      # W


def heat_links(summary: dict) -> list[tuple[str, str, float]]:
    """(von, nach, Wärmestrom in W > 0). Eigener Löser: Grenzflächen und Wandbedingungen; OpenFOAM:
    ``wallHeatFlux`` je Wandfläche (jede Grenzfläche einmal)."""
    raw: list[tuple[str, str, float]] = []
    for i in summary.get("interfaces") or []:
        raw.append((i["region_b"], i["region_a"], i["heat_flow"]))          # W von b nach a
    for w in summary.get("walls") or []:
        raw.append((SURROUNDINGS, w["name"], w["heat_flow"]))
    if not raw:
        seen = set()
        for region, patches in (summary.get("wall_heat_flows") or {}).items():
            for patch, q in patches.items():
                other = patch.split("_to_")[1] if "_to_" in patch else SURROUNDINGS
                if other != SURROUNDINGS:
                    pair = frozenset((region, other))
                    if pair in seen:
                        continue
                    seen.add(pair)
                raw.append((other, region, q))
    total: dict[tuple[str, str], float] = {}
    for a, b, q in raw:
        if q != q or a == b:  # NaN bzw. Grenzfläche innerhalb desselben Bereichs
            continue
        key, sign = ((a, b), 1.0) if a <= b else ((b, a), -1.0)
        total[key] = total.get(key, 0.0) + sign * q
    return [(a, b, q) if q > 0 else (b, a, -q) for (a, b), q in total.items() if abs(q) > SMALL]


def columns(links: list[tuple[str, str, float]]) -> dict[str, int]:
    """Spalte je Bereich: 0 gibt nur ab (links), 2 nimmt nur auf (rechts), 1 leitet weiter (Mitte)."""
    gives = {a for a, _, _ in links}
    takes = {b for _, b, _ in links}
    return {n: 1 if n in gives and n in takes else 0 if n in gives else 2 for n in sorted(gives | takes)}
