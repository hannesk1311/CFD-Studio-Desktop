"""CAD-Daten der zerlegten Baugruppe als Tabellen: Bauteile (Maße, Volumen, Masse), Strömungsräume, Öffnungen.

Grundlage für das Werkzeug „cad“ des KI-Assistenten und den Geometrieteil des Berichts. Alle Zahlen stammen aus
der Zerlegung (``cht_geometry.json``); nichts wird geschätzt außer der Masse (Volumen × Dichte des Werkstoffs).
"""

from __future__ import annotations

from cfd_studio.solver.cht_case import ChtSetup, material_label


def _material_of(setup: ChtSetup | None) -> dict[str, tuple[str, str, float]]:
    """Bauteilschlüssel → (Festkörpername, Werkstoffname, Dichte kg/m³)."""
    out = {}
    for so in (setup.solids if setup else []):
        rho = so.props()[1]
        for k in so.bodies:
            out[k] = (so.name, material_label(so.material), float(rho))
    return out


def body_table(geo, setup: ChtSetup | None = None) -> tuple[list[str], list[list[str]]]:
    """Kopfzeile und Zeilen je Bauteil: Name, Maße [mm], Volumen [cm³], Werkstoff, Masse [g], Ø Innenkugel [mm]."""
    mat = _material_of(setup)
    header = ["Bauteil", "Name", "Maße x · y · z [mm]", "Volumen [cm³]", "Werkstoff", "Masse [g]",
              "Ø Innenkugel [mm]"]
    rows = []
    for b in geo.bodies:
        size = [(b.bounds[i + 3] - b.bounds[i]) * 1000 for i in range(3)]
        m = mat.get(b.key)
        rows.append([b.key, b.name, " · ".join(f"{v:.1f}" for v in size), f"{b.volume * 1e6:.1f}",
                     m[1] if m else "–", f"{b.volume * m[2] * 1000:.0f}" if m and m[2] else "–",
                     f"{2 * b.depth * 1000:.1f}" if b.depth else "–"])
    return header, rows


def fluid_table(geo) -> tuple[list[str], list[list[str]]]:
    """Strömungsräume: Volumen, Länge der größten Ausdehnung, Öffnungen mit Fläche und Durchmesser."""
    header = ["Strömungsraum", "Volumen [cm³]", "größte Ausdehnung [mm]", "Öffnungen (Fläche / Ø)"]
    rows = []
    for f in geo.fluids:
        ext = max((f.bounds[i + 3] - f.bounds[i]) * 1000 for i in range(3))
        ops = "; ".join(f"{o.name}: {o.area * 1e4:.2f} cm² / Ø {o.diameter * 1000:.1f} mm" for o in f.openings)
        rows.append([f.key, f"{f.volume * 1e6:.0f}", f"{ext:.0f}", ops or "KEINE"])
    return header, rows


def totals(geo, setup: ChtSetup | None = None) -> dict:
    """Kennzahlen des Gesamtmodells: Hüllmaße, Festkörpervolumen, Masse (nur Bauteile mit Werkstoff)."""
    mat = _material_of(setup)
    solid_v = sum(b.volume for b in geo.bodies)
    mass = sum(b.volume * mat[b.key][2] for b in geo.bodies if b.key in mat)
    return {"size_mm": [(geo.bounds[i + 3] - geo.bounds[i]) * 1000 for i in range(3)],
            "solid_volume_cm3": solid_v * 1e6, "fluid_volume_cm3": sum(f.volume for f in geo.fluids) * 1e6,
            "mass_kg": mass, "mass_complete": all(b.key in mat for b in geo.bodies) if mat else False,
            "bodies": len(geo.bodies), "fluids": len(geo.fluids)}


def cad_text(geo, setup: ChtSetup | None = None) -> str:
    """Alle CAD-Daten als Text fürs Modell."""
    t = totals(geo, setup)
    lines = [f"CAD-DATEN (aus der Zerlegung; Halbmodell-Symmetrie: {geo.symmetry or 'keine'})",
             f"Gesamtmaße {t['size_mm'][0]:.0f} × {t['size_mm'][1]:.0f} × {t['size_mm'][2]:.0f} mm | "
             f"{t['bodies']} Bauteile, Festkörpervolumen {t['solid_volume_cm3']:.0f} cm³ | "
             f"Fluidvolumen {t['fluid_volume_cm3']:.0f} cm³"
             + (f" | Masse {t['mass_kg']:.2f} kg" + ("" if t["mass_complete"] else " (nur Bauteile mit Werkstoff)")
                if t["mass_kg"] else " | Masse unbekannt (Werkstoffe fehlen)")]
    for title, (head, rows) in (("BAUTEILE", body_table(geo, setup)), ("STRÖMUNGSRÄUME", fluid_table(geo))):
        lines += ["", title + " – " + " | ".join(head)]
        lines += ["  " + " | ".join(r) for r in rows]
    thin = [b for b in geo.bodies if b.depth and b.depth * 2 < 0.004]
    if thin:
        lines += ["", "Dünne Teile (Ø größte Innenkugel < 4 mm ≈ Wandstärke): "
                  + ", ".join(f"{b.key} {b.name} {2 * b.depth * 1000:.1f} mm" for b in thin)]
    lines.append("\nHinweis: „Ø Innenkugel“ ist der Durchmesser der größten Kugel im Bauteil – bei dünnen Wänden, "
                 "Blechen und Rohren entspricht er der Wandstärke, bei massiven Teilen nicht.")
    return "\n".join(lines)
