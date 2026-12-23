"""Verteilung und Drall an Strömungseinlässen (wie „fully developed“ ersetzt durch Formel/Tabelle, „Swirl“)."""
import numpy as np
import pytest

from cfd_studio.solver.cht_case import ChtOpening, setup_problems, write_region_cases
from cfd_studio.solver.inlet_profile import check, factor, velocities
from cfd_studio.tests.test_cht_openings import bc, setup_of

# 2×2 Flächen je 1 cm × 1 cm in der Ebene x = 0, Normale nach außen (-x)
CENTRES = np.array([[0, 0.005, 0.005], [0, 0.015, 0.005], [0, 0.005, 0.015], [0, 0.015, 0.015]], float)
AREAS = np.tile([-1e-4, 0.0, 0.0], (4, 1))


def test_uniform_formula_and_table():
    r = np.array([0.0, 0.5, 1.0])
    xyz = np.zeros((3, 3))
    assert np.allclose(factor("", xyz, r, 1.0), 1.0)
    assert np.allclose(factor("1 - (r/R)^2", xyz, r, 1.0), [1.0, 0.75, 0.0])
    assert np.allclose(factor("0:2; 1:0", xyz, r, 1.0), [2.0, 1.0, 0.0])
    assert np.allclose(factor("0:1,5; 1:0,5", xyz, r, 1.0), [1.5, 1.0, 0.5])
    assert np.allclose(factor("exp(x) + e - e", xyz, r, 1.0), 1.0)


def test_wrong_input_is_named():
    for bad in ("1 - q", "r/R:1", "-1", "0:1; 1:-2", "import os"):
        with pytest.raises(ValueError):
            check(bad)
    check("1 - (r/R)^2")
    check("")


def test_velocities_keep_the_flow_and_turn_around_the_axis():
    u = velocities(CENTRES + [0, 0, 0], AREAS, 2e-4, "y", 0.0)        # 0,2 l/s, linear in y
    flux = -(u * AREAS).sum()
    assert flux == pytest.approx(2e-4)
    assert u[1, 0] / u[0, 0] == pytest.approx(3.0)                    # y = 15 mm gegen 5 mm
    s = velocities(CENTRES, AREAS, 2e-4, "", 10.0)
    assert np.allclose(s[:, 0], 0.5)                                  # axial: Q/A
    radial = CENTRES - CENTRES.mean(axis=0)
    assert np.allclose((s[:, 1:] * radial[:, 1:]).sum(axis=1), 0.0)   # Drall ist tangential
    assert np.allclose(np.linalg.norm(s[:, 1:], axis=1), 10.0 * np.linalg.norm(radial[:, 1:], axis=1))
    assert np.cross(radial[0], s[0])[0] > 0                           # rechtsdrehend um die Einströmrichtung +x


def mesh(case, patches):
    """Netz mit je vier Randflächen je Öffnung, sonst nur die Datei boundary."""
    d = case / "constant" / "fluid1" / "polyMesh"
    d.mkdir(parents=True, exist_ok=True)
    head = "FoamFile\n{{\n    version 2.0;\n    format ascii;\n    class {0};\n    object {1};\n}}\n"
    pts = [(0, 0.01 * j, 0.01 * k) for k in range(3) for j in range(3)]
    quads = [(j + 3 * k, j + 3 * k + 3, j + 3 * k + 4, j + 3 * k + 1) for k in range(2) for j in range(2)]
    faces = quads * len(patches)
    (d / "points").write_text(head.format("vectorField", "points") + f"{len(pts)}\n(\n"
                              + "".join(f"({p[0]} {p[1]} {p[2]})\n" for p in pts) + ")\n")
    (d / "faces").write_text(head.format("faceList", "faces") + f"{len(faces)}\n(\n"
                             + "".join(f"4({' '.join(map(str, f))})\n" for f in faces) + ")\n")
    (d / "owner").write_text(head.format("labelList", "owner") + f"{len(faces)}\n(\n" + "0\n" * len(faces) + ")\n")
    (d / "neighbour").write_text(head.format("labelList", "neighbour") + "0\n(\n)\n")
    body = "".join(f"    {n}\n    {{\n        type {t};\n        nFaces 4;\n        startFace {4 * i};\n    }}\n"
                   for i, (n, t) in enumerate(patches.items()))
    (d / "boundary").write_text(head.format("polyBoundaryMesh", "boundary") + f"{len(patches)}\n(\n{body})\n")


def test_case_gets_one_velocity_per_face(tmp_path):
    s = setup_of(ChtOpening("ein", "mass_flow", 0.1996, "in", area=4e-4, profile="y", swirl=5.0),
                 ChtOpening("aus", "pressure", 1e5, area=4e-4))
    mesh(tmp_path, {"fluid1__ein": "patch", "fluid1__aus": "patch"})
    write_region_cases(tmp_path, s)
    u = bc({"0/fluid1/U": (tmp_path / "0" / "fluid1" / "U").read_text()}, "U", "fluid1__ein")
    assert "fixedValue" in u and "nonuniform List<vector> 4" in u
    rows = np.array([[float(x) for x in ln.strip("() ").split()] for ln in u.splitlines() if ln.startswith("(")
                     and ln.rstrip().endswith(")") and len(ln.split()) == 3])
    assert rows[:, 0].sum() * 1e-4 * 998 == pytest.approx(0.1996, rel=1e-6)


def test_profile_only_at_flow_inlets_and_valid():
    def problems(*ops):
        return " | ".join(setup_problems(setup_of(*ops)))

    ein = ChtOpening("ein", "mass_flow", 0.2, "in", area=4e-4)
    assert "Strömungseinlass" in problems(ein, ChtOpening("aus", "pressure", 1e5, profile="y"))
    assert "Strömungseinlass" in problems(ein, ChtOpening("aus", "pressure", 1e5),
                                          ChtOpening("aus2", "mass_flow", 0.1, "out", swirl=1.0))
    assert "Profil" in problems(ChtOpening("ein", "mass_flow", 0.2, "in", profile="q + 1"),
                                ChtOpening("aus", "pressure", 1e5))
