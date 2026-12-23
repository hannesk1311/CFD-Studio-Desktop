import numpy as np
import pytest

from cfd_studio.solver import foam_io

HEADER = "FoamFile\n{{\n    version 2.0;\n    format ascii;\n    class {cls};\n    object {obj};\n}}\n"


def _write(path, cls, obj, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(HEADER.format(cls=cls, obj=obj) + "// Kommentar\n" + body)


def _two_cell_mesh(case):
    """Zwei Einheitswürfel nebeneinander in x (Quader 2×1×1)."""
    pts = [(x, y, z) for z in (0, 1) for y in (0, 1) for x in (0, 1, 2)]
    idx = {p: i for i, p in enumerate(pts)}
    P = lambda x, y, z: idx[(x, y, z)]  # noqa: E731
    faces = [
        # innere Fläche x=1 (Normale +x, Eigentümer Zelle 0)
        [P(1, 0, 0), P(1, 1, 0), P(1, 1, 1), P(1, 0, 1)],
        # Randflächen mit Außennormale
        [P(0, 0, 0), P(0, 0, 1), P(0, 1, 1), P(0, 1, 0)],  # x=0, Zelle 0
        [P(2, 0, 0), P(2, 1, 0), P(2, 1, 1), P(2, 0, 1)],  # x=2, Zelle 1
        [P(0, 0, 0), P(1, 0, 0), P(1, 0, 1), P(0, 0, 1)],  # y=0
        [P(1, 0, 0), P(2, 0, 0), P(2, 0, 1), P(1, 0, 1)],
        [P(0, 1, 0), P(0, 1, 1), P(1, 1, 1), P(1, 1, 0)],  # y=1
        [P(1, 1, 0), P(1, 1, 1), P(2, 1, 1), P(2, 1, 0)],
        [P(0, 0, 0), P(0, 1, 0), P(1, 1, 0), P(1, 0, 0)],  # z=0
        [P(1, 0, 0), P(1, 1, 0), P(2, 1, 0), P(2, 0, 0)],
        [P(0, 0, 1), P(1, 0, 1), P(1, 1, 1), P(0, 1, 1)],  # z=1
        [P(1, 0, 1), P(2, 0, 1), P(2, 1, 1), P(1, 1, 1)],
    ]
    owner = [0, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1]
    d = case / "constant" / "polyMesh"
    _write(d / "points", "vectorField", "points",
           f"{len(pts)}\n(\n" + "\n".join(f"({x} {y} {z})" for x, y, z in pts) + "\n)\n")
    _write(d / "faces", "faceList", "faces",
           f"{len(faces)}\n(\n" + "\n".join("4(" + " ".join(map(str, f)) + ")" for f in faces) + "\n)\n")
    _write(d / "owner", "labelList", "owner", f"{len(owner)}\n(\n" + "\n".join(map(str, owner)) + "\n)\n")
    _write(d / "neighbour", "labelList", "neighbour", "1\n(\n1\n)\n")
    _write(d / "boundary", "polyBoundaryMesh", "boundary",
           "2\n(\n    inlet\n    {\n        type patch;\n        nFaces 1;\n        startFace 1;\n    }\n"
           "    rest\n    {\n        type wall;\n        nFaces 9;\n        startFace 2;\n    }\n)\n")


def test_cell_geometry_two_cubes(tmp_path):
    _two_cell_mesh(tmp_path)
    mesh = foam_io.read_polymesh(tmp_path)
    assert mesh.n_cells == 2
    assert mesh.patches == {"inlet": (1, 1), "rest": (2, 9)}
    centres, volumes = foam_io.cell_geometry(mesh)
    np.testing.assert_allclose(volumes, [1.0, 1.0])
    np.testing.assert_allclose(centres, [[0.5, 0.5, 0.5], [1.5, 0.5, 0.5]])
    _, areas = foam_io.face_geometry(mesh)
    np.testing.assert_allclose(areas[0], [1, 0, 0])
    np.testing.assert_allclose(areas[1], [-1, 0, 0])


def test_read_scalar_and_vector_fields(tmp_path):
    _write(tmp_path / "p", "volScalarField", "p",
           "dimensions [0 2 -2 0 0 0 0];\ninternalField nonuniform List<scalar> \n3\n(\n1.5\n-2e-3\n3\n)\n;\n"
           "boundaryField\n{\n    inlet\n    {\n        type zeroGradient;\n    }\n"
           "    outlet\n    {\n        type fixedValue;\n        value uniform 0;\n    }\n"
           "    wall\n    {\n        type calculated;\n        value nonuniform List<scalar> 2(4 5);\n    }\n}\n")
    f = foam_io.read_field(tmp_path / "p")
    np.testing.assert_allclose(f.internal, [1.5, -2e-3, 3])
    assert f.patch_value("outlet") == 0.0
    np.testing.assert_allclose(f.patch_value("wall"), [4, 5])
    assert f.patch_type("inlet") == "zeroGradient"
    with pytest.raises(KeyError):
        f.patch_value("inlet")

    _write(tmp_path / "U", "volVectorField", "U",
           "internalField nonuniform List<vector> 2((1 0 0) (0 -2.5e-1 3));\nboundaryField\n{\n}\n")
    u = foam_io.read_field(tmp_path / "U").internal
    assert u.shape == (2, 3)
    np.testing.assert_allclose(u[1], [0, -0.25, 3])


def test_uniform_vector_field(tmp_path):
    _write(tmp_path / "U", "volVectorField", "U", "internalField uniform (0 0 1.5);\nboundaryField\n{\n}\n")
    assert foam_io.read_field(tmp_path / "U").internal == (0.0, 0.0, 1.5)


def test_latest_time_dir(tmp_path):
    for name in ("0", "100", "25.5", "constant"):
        (tmp_path / name).mkdir()
    assert foam_io.latest_time_dir(tmp_path).name == "100"
