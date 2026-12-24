"""CAD-Modell des Beispiels „Rohrbündel-Wärmeübertrager“ als benannte Baugruppe (STEP, mm).

    python tools/beispiele/rohrbuendel.py cfd_studio/examples/rohrbuendel_waermetauscher.step

19 Stahlrohre 16 x 2 mm in Dreiecksteilung 22 mm, sechs Umlenkbleche, Mantel innen 110 mm. Rohrachse z,
Symmetrieebene x = 0. Abgas strömt in den Rohren (+z), Wasser im Mantel im Gegenstrom: unten bei z = 465 mm
ein, oben bei z = 45 mm aus."""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

RI, RA, PITCH = 6.0, 8.0, 22.0             # Rohr innen, außen, Teilung
SI, SA = 55.0, 58.0                        # Mantel innen, außen
TB, L = 10.0, 510.0                        # Dicke der Rohrböden, Länge der Rohre
NB, BT, CUT = 6, 4.0, 28.6                 # Umlenkbleche: Anzahl, Dicke, Kante des Fensters
NR, NW, H = 12.0, 4.0, 95.0                # Wasserstutzen: innen, Wand, Höhe über der Achse
HR, HW, HZ, HC, HP = 25.0, 3.0, 20.0, 70.0, 40.0   # Haube: Stutzen innen, Wand, Zylinder, Konus, Stutzen
Z_WASSER = (45.0, 465.0)                   # Austritt oben, Eintritt unten
Z_BLECH = [80.0 + 70.0 * k for k in range(NB)]


def tube_centers() -> list[tuple[float, float]]:
    rows = [(j, n) for j, n in zip(range(-2, 3), (3, 4, 5, 4, 3))]
    return [(PITCH * (i - (n - 1) / 2), PITCH * math.sqrt(3) / 2 * j) for j, n in rows for i in range(n)]


def write(path: Path) -> Path:
    import gmsh

    from cfd_studio.geometry.cad_import import _GMSH_LOCK
    from cfd_studio.geometry.gmsh_start import start_gmsh
    from cfd_studio.geometry.test_models import _rename_step_products

    path = Path(path)
    names: list[str] = []
    with _GMSH_LOCK:
        start_gmsh()
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
            gmsh.model.add("rohrbuendel")
            occ = gmsh.model.occ

            def cyl(r, z0, z1, x=0.0, y=0.0):
                return (3, occ.addCylinder(x, y, z0, 0, 0, z1 - z0, r))

            def stub(r, z, y0, y1):
                return (3, occ.addCylinder(0, y0, z, 0, y1 - y0, 0, r))

            def part(name, shape):
                assert len(shape) == 1, (name, shape)
                names.append(name)

            tubes = tube_centers()
            for i, (x, y) in enumerate(tubes, 1):
                part(f"Rohr_{i:02d}", occ.cut([cyl(RA, 0, L, x, y)], [cyl(RI, -1, L + 1, x, y)])[0])
            for i, z in enumerate((0.0, L - TB), 1):
                part(f"Rohrboden_{i}", occ.cut([cyl(SA, z, z + TB)],
                                               [cyl(RA, z - 1, z + TB + 1, x, y) for x, y in tubes])[0])
            for k, z in enumerate(Z_BLECH, 1):
                y0 = -SA - 40 if k % 2 else CUT          # ungerade: Fenster unten, sonst oben
                box = (3, occ.addBox(-80, y0, z - BT, 160, SA + 40 - CUT, 2 * BT))
                holes = [cyl(RA, z - BT, z + BT, x, y) for x, y in tubes]
                part(f"Umlenkblech_{k}", occ.cut([cyl(SI, z - BT / 2, z + BT / 2)], [box] + holes)[0])
            z_out, z_in = Z_WASSER
            shell = occ.fuse([cyl(SA, TB, L - TB)], [stub(NR + NW, z_out, 0, H), stub(NR + NW, z_in, 0, -H)])[0]
            part("Mantel", occ.cut(shell, [cyl(SI, TB, L - TB), stub(NR, z_out, 0, H), stub(NR, z_in, 0, -H)])[0])

            def body(s, z0, rk, rn):
                def z(v):
                    return z0 + s * v
                out = [cyl(rk, *sorted((z(0), z(HZ)))),
                       (3, occ.addCone(0, 0, z(HZ), 0, 0, s * HC, rk, rn)),
                       cyl(rn, *sorted((z(HZ + HC), z(HZ + HC + HP))))]
                return occ.fuse(out[:1], out[1:])[0]

            for i, (s, z0) in enumerate(((-1, 0.0), (1, L)), 1):
                part(f"Vorkammer_{i}", occ.cut(body(s, z0, SA, HR + HW), body(s, z0, SI, HR))[0])
            e = HZ + HC + HP
            part("DECKEL_ABGAS_EIN", [cyl(HR + HW, -e - 1, -e)])
            part("DECKEL_ABGAS_AUS", [cyl(HR + HW, L + e, L + e + 1)])
            part("DECKEL_WASSER_EIN", [stub(NR + NW, z_in, -H, -H - 1)])
            part("DECKEL_WASSER_AUS", [stub(NR + NW, z_out, H, H + 1)])
            occ.synchronize()
            vols = gmsh.model.getEntities(3)
            assert len(vols) == len(names), (len(vols), len(names))
            for (d, t), n in zip(vols, names):
                b = [round(v, 1) for v in gmsh.model.getBoundingBox(d, t)]
                print(f"{n:18s} V={occ.getMass(d, t):8.0f} mm3  {b}")
            gmsh.write(str(path))
        finally:
            gmsh.finalize()
    _rename_step_products(path, names)
    return path


if __name__ == "__main__":
    print(write(Path(sys.argv[1])))
