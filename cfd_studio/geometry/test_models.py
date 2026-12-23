"""Parametrische Testgeometrien als geschlossene Oberflächen (STL).

Die Oberfläche begrenzt direkt das Fluidvolumen und ist in die Bereiche
``inlet``, ``outlet`` und ``wall`` aufgeteilt. Das entspricht dem, was später
der CAD-Import (Phase 4) liefern muss: eine wasserdichte Hülle des
Strömungsraums mit benannten Flächen.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class BendGeometry:
    """Rohrbogen mit gerader Zu- und Ablaufstrecke.

    Lage: Zulauf entlang +x und endet im Ursprung; der Bogen dreht in der
    x-y-Ebene nach +y (Krümmungsmittelpunkt bei (0, R_c, 0)); der Ablauf
    verläuft entlang der Richtung am Bogenende.
    """

    diameter: float
    bend_radius: float          # Krümmungsradius der Rohrachse R_c
    inlet_length: float
    outlet_length: float
    angle_deg: float = 90.0

    def __post_init__(self) -> None:
        if self.diameter <= 0 or self.inlet_length <= 0 or self.outlet_length <= 0:
            raise ValueError("Abmessungen müssen positiv sein")
        if self.bend_radius <= 0.5 * self.diameter:
            raise ValueError("Krümmungsradius muss größer als der Rohrradius sein")
        if not 0 < self.angle_deg <= 180:
            raise ValueError("Bogenwinkel muss zwischen 0° und 180° liegen")

    @property
    def radius(self) -> float:
        return self.diameter / 2.0

    @property
    def bend_length(self) -> float:
        return self.bend_radius * math.radians(self.angle_deg)

    @property
    def centerline_length(self) -> float:
        return self.inlet_length + self.bend_length + self.outlet_length

    def centerline(self, s: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Punkte und Tangenten der Rohrachse für Bogenlängen ``s``."""
        s = np.asarray(s, dtype=float)
        a = math.radians(self.angle_deg)
        rc = self.bend_radius
        pts = np.zeros((len(s), 3))
        tan = np.zeros((len(s), 3))
        s0 = s - self.inlet_length
        straight_in = s0 <= 0
        bend = (s0 > 0) & (s0 < self.bend_length)
        straight_out = s0 >= self.bend_length

        pts[straight_in, 0] = s0[straight_in]
        tan[straight_in] = (1, 0, 0)

        phi = s0[bend] / rc
        pts[bend, 0] = rc * np.sin(phi)
        pts[bend, 1] = rc * (1 - np.cos(phi))
        tan[bend, 0] = np.cos(phi)
        tan[bend, 1] = np.sin(phi)

        end = np.array([rc * math.sin(a), rc * (1 - math.cos(a)), 0.0])
        t_end = np.array([math.cos(a), math.sin(a), 0.0])
        d = (s0[straight_out] - self.bend_length)[:, None]
        pts[straight_out] = end + d * t_end
        tan[straight_out] = t_end
        return pts, tan

    @property
    def inlet_centre(self) -> np.ndarray:
        return self.centerline(np.array([0.0]))[0][0]

    @property
    def outlet_centre(self) -> np.ndarray:
        return self.centerline(np.array([self.centerline_length]))[0][0]

    @property
    def outlet_direction(self) -> np.ndarray:
        return self.centerline(np.array([self.centerline_length]))[1][0]

    def location_in_mesh(self) -> np.ndarray:
        """Punkt sicher im Fluid: auf der Achse im Zulauf, leicht versetzt,
        damit er nicht auf einer Zellfläche des Hintergrundnetzes liegt."""
        p = self.centerline(np.array([0.5 * self.inlet_length]))[0][0]
        return p + np.array([0.0123, 0.0137, 0.0071]) * self.radius

    def bounds(self, margin: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
        s = np.linspace(0, self.centerline_length, 400)
        pts, _ = self.centerline(s)
        lo = pts.min(axis=0) - self.radius - margin
        hi = pts.max(axis=0) + self.radius + margin
        return lo, hi

    # ------------------------------------------------------------------
    def surface(self, n_theta: int = 72, max_segment: float | None = None):
        """Dreiecke je Bereich: {'inlet': (n,3,3), 'outlet': …, 'wall': …}."""
        r = self.radius
        max_segment = max_segment or 0.5 * r
        # Stützstellen entlang der Achse: Bogen fein, gerade Stücke grob
        s_parts = [
            np.linspace(0, self.inlet_length, max(2, math.ceil(self.inlet_length / max_segment) + 1)),
            self.inlet_length + np.linspace(
                0, self.bend_length, max(8, math.ceil(math.radians(self.angle_deg) / math.radians(3)) + 1)
            ),
            self.inlet_length + self.bend_length + np.linspace(
                0, self.outlet_length, max(2, math.ceil(self.outlet_length / max_segment) + 1)
            ),
        ]
        s = np.unique(np.concatenate(s_parts))
        pts, tan = self.centerline(s)
        z = np.array([0.0, 0.0, 1.0])
        normal = np.cross(z, tan)  # in der Bogenebene, senkrecht zur Achse
        theta = np.linspace(0, 2 * np.pi, n_theta, endpoint=False)
        ring = (pts[:, None, :]
                + r * np.cos(theta)[None, :, None] * normal[:, None, :]
                + r * np.sin(theta)[None, :, None] * z[None, None, :])

        wall = []
        for i in range(len(s) - 1):
            a, b = ring[i], ring[i + 1]
            a1, b1 = np.roll(a, -1, axis=0), np.roll(b, -1, axis=0)
            # Normale nach außen
            wall.append(np.stack([a, a1, b1], axis=1))
            wall.append(np.stack([a, b1, b], axis=1))
        wall = np.concatenate(wall)

        def cap(ring_pts, centre, outward):
            nxt = np.roll(ring_pts, -1, axis=0)
            c = np.repeat(centre[None, :], len(ring_pts), axis=0)
            tris = np.stack([c, ring_pts, nxt], axis=1)
            n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
            if np.dot(n.sum(axis=0), outward) < 0:
                tris = tris[:, [0, 2, 1]]
            return tris

        inlet = cap(ring[0], pts[0], -tan[0])
        outlet = cap(ring[-1], pts[-1], tan[-1])
        if np.dot(np.cross(wall[0, 1] - wall[0, 0], wall[0, 2] - wall[0, 0]),
                  wall[0, 0] - pts[0]) < 0:
            wall = wall[:, [0, 2, 1]]
        return {"inlet": inlet, "outlet": outlet, "wall": wall}

    def write_stl(self, path: Path, **kwargs) -> Path:
        """ASCII-STL mit je einem ``solid`` pro Bereich (Namen = Patchnamen)."""
        return write_regions_stl(path, self.surface(**kwargs))


def write_regions_stl(path: Path, regions: dict[str, np.ndarray]) -> Path:
    """Dreiecke je Bereich als ASCII-STL mit einem ``solid`` pro Bereich."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for name, tris in regions.items():
        if len(tris) == 0:
            continue
        normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        normals /= np.maximum(np.linalg.norm(normals, axis=1), 1e-300)[:, None]
        lines.append(f"solid {name}")
        for tri, n in zip(tris, normals):
            lines.append(f"  facet normal {n[0]:.6e} {n[1]:.6e} {n[2]:.6e}")
            lines.append("    outer loop")
            for v in tri:
                lines.append(f"      vertex {v[0]:.9e} {v[1]:.9e} {v[2]:.9e}")
            lines.append("    endloop")
            lines.append("  endfacet")
        lines.append(f"endsolid {name}")
    path.write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")
    return path


def standard_bend(diameter: float = 0.05) -> BendGeometry:
    """Testmodell: 90°-Bogen, R_c = 1,5 D, 5 D Zulauf, 10 D Nachlauf."""
    return BendGeometry(
        diameter=diameter, bend_radius=1.5 * diameter,
        inlet_length=5 * diameter, outlet_length=10 * diameter,
    )


def write_double_pipe_steps(directory: Path, r_inner: float = 0.010, wall: float = 0.001,
                            r_outer: float = 0.020, length: float = 0.5) -> tuple[Path, Path]:
    """Doppelrohr-Wärmetauscher als zwei Fluidvolumen (STEP, Maße in mm):

    * ``rohr.step`` – Innenrohr-Fluid, Zylinder r_inner × length
    * ``mantel.step`` – Ringspalt-Fluid zwischen r_inner + wall und r_outer

    Die Rohrwand (Dicke ``wall``) ist nicht modelliert; sie trennt die beiden
    Bereiche und wird bei der Wärmeübertragung als Wärmewiderstand t/λ berücksichtigt.
    """
    import gmsh

    from cfd_studio.geometry.cad_import import _GMSH_LOCK
    from cfd_studio.geometry.gmsh_start import start_gmsh

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    out = []
    with _GMSH_LOCK:
        for name, build in (
            ("rohr.step", lambda occ: occ.addCylinder(0, 0, 0, 0, 0, length * 1000, r_inner * 1000)),
            ("mantel.step", lambda occ: occ.cut(
                [(3, occ.addCylinder(0, 0, 0, 0, 0, length * 1000, r_outer * 1000))],
                [(3, occ.addCylinder(0, 0, 0, 0, 0, length * 1000, (r_inner + wall) * 1000))])),
        ):
            start_gmsh()
            try:
                gmsh.option.setNumber("General.Terminal", 0)
                gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
                gmsh.model.add(name)
                build(gmsh.model.occ)
                gmsh.model.occ.synchronize()
                path = directory / name
                gmsh.write(str(path))
                out.append(path)
            finally:
                gmsh.finalize()
    return out[0], out[1]


def _rename_step_products(path: Path, names: list[str]) -> None:
    """Bauteilnamen in eine von gmsh geschriebene STEP-Datei eintragen (gmsh schreibt
    nur „Open CASCADE STEP translator … 1.<n>“); Reihenfolge = Volumenreihenfolge."""
    import re

    text = path.read_text(encoding="utf-8", errors="replace")
    # gmsh/OpenCASCADE zählt die Baugruppennummer je Prozess hoch („… 1.3“, „… 2.3“ …)
    found = sorted({(int(m.group(2)), m.group(0)) for m in
                    re.finditer(r"'Open CASCADE STEP translator [\d.]+ (\d+)\.(\d+)'", text)})
    for (_, label), name in zip(found, names):
        text = text.replace(label, f"'{name}'")
    path.write_text(text, encoding="utf-8", newline="\n")


def write_cht_test_assembly(path: Path, length: float = 0.3, r_tube: float = 10.0, wall: float = 2.0,
                            r_shell: float = 22.0, plate: bool = False) -> Path:
    """Kleiner Rohr-in-Rohr-Wärmetauscher als Baugruppe (STEP, mm) wie aus SolidWorks:

    * ``Innenrohr`` (Alu): r 10/12 mm über die ganze Länge – innen strömt Abgas
    * ``Mantel`` (Stahl): r 22/24 mm mit Stirnböden und zwei Wasserstutzen (r 4/5 mm)
      – zwischen Innenrohr und Mantel strömt Wasser
    * vier Deckel (``DECKEL_ABGAS_EIN`` … ``DECKEL_WASSER_AUS``) schließen die Öffnungen
    * ``plate``: zusätzlich ein ``Lochblech`` (Scheibe 2 mm) quer im Innenrohr bei 30 % der Länge
    """
    import gmsh

    from cfd_studio.geometry.cad_import import _GMSH_LOCK
    from cfd_studio.geometry.gmsh_start import start_gmsh

    L = length * 1000
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _GMSH_LOCK:
        start_gmsh()
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
            gmsh.model.add("wt")
            occ = gmsh.model.occ
            ro, rs, rso = r_tube + wall, r_shell, r_shell + wall
            occ.cut([(3, occ.addCylinder(0, 0, 0, 0, 0, L, ro))],
                    [(3, occ.addCylinder(0, 0, -1, 0, 0, L + 2, r_tube))])
            z0, z1 = 0.1 * L, 0.9 * L
            shell = occ.cut([(3, occ.addCylinder(0, 0, z0 - wall, 0, 0, z1 - z0 + 2 * wall, rso))],
                            [(3, occ.addCylinder(0, 0, z0, 0, 0, z1 - z0, rs)),
                             (3, occ.addCylinder(0, 0, z0 - 3 * wall, 0, 0, z1 - z0 + 6 * wall, ro))])[0]
            rp = 0.4 * (rs - ro) + 2.0             # Stutzen-Innenradius
            zs = (z0 + rp + 2 * wall, z1 - rp - 2 * wall)
            stub_len = rso + 4 * rp
            stubs = [(3, occ.addCylinder(0, rs - 1, z, 0, stub_len - rs + 1, 0, rp + wall)) for z in zs]
            shell = occ.fuse(shell, stubs)[0]
            shell = occ.cut(shell, [(3, occ.addCylinder(0, rs - 6, z, 0, stub_len - rs + 8, 0, rp)) for z in zs])[0]
            [occ.addCylinder(0, 0, -1, 0, 0, 1, ro), occ.addCylinder(0, 0, L, 0, 0, 1, ro),
             occ.addCylinder(0, stub_len, zs[0], 0, 1, 0, rp + wall),
             occ.addCylinder(0, stub_len, zs[1], 0, 1, 0, rp + wall)]
            if plate:
                occ.addCylinder(0, 0, 0.3 * L, 0, 0, 2.0, r_tube)
            occ.synchronize()
            gmsh.write(str(path))
        finally:
            gmsh.finalize()
    _rename_step_products(path, ["Innenrohr", "Mantel", "DECKEL_ABGAS_EIN", "DECKEL_ABGAS_AUS",
                                 "DECKEL_WASSER_EIN", "DECKEL_WASSER_AUS"] + (["Lochblech"] if plate else []))
    return path
