"""Netzvorschau im Schnitt: an Flächen wird geviertelt, sonst bleibt die Grundzelle."""

import numpy as np
import pytest

from cfd_studio.meshing.mesh_preview import preview_cells


def test_cells_are_refined_only_along_the_surface():
    line = np.array([[[0.5, -1.0], [0.5, 5.0]]])        # senkrechte Wand mitten in der ersten Spalte
    cells = preview_cells((0, 0), (1, 1), (3, 2), line, 1)
    assert len(cells) == 2 * 4 + 4                      # erste Spalte geviertelt, die übrigen vier Zellen nicht
    assert cells[:, 2].min() == 0.5 and cells[:, 2].max() == 1.0
    assert cells[:, 2].dot(cells[:, 3]) == pytest.approx(6.0)
    assert len(preview_cells((0, 0), (1, 1), (3, 2), line, 0)) == 6
    with pytest.raises(ValueError):
        preview_cells((0, 0), (1, 1), (1000, 1000), line, 0)
