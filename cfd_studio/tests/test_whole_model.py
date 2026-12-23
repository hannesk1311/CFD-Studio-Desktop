"""Halbmodell: Flächen, Ströme und Volumen der Ergebnisparameter für das ganze Modell."""
import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pv = pytest.importorskip("pyvista")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtWidgets import QApplication  # noqa: E402

from cfd_studio.postprocessing import parameters as par  # noqa: E402
from cfd_studio.postprocessing.features import ResultFeature  # noqa: E402
from cfd_studio.tests.test_trajectories_options import channel  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def context(factor: float) -> par.Context:
    d = channel()
    surf = d.wall.copy()
    surf.cell_data["face"] = np.zeros(surf.n_cells, int)
    areas = [par.Area("fluid_a__aussen", "Fluid: Außenfläche", 0, (0,))]
    return par.Context([par.Region("Fluid", d)], areas, surf, factor=factor)


def row(result, start: str) -> list:
    return next(r for r in result.rows if r[0].startswith(start))


def volume(**params) -> ResultFeature:
    return ResultFeature("volume", "V", params={"region": "", **params})


def test_volume_and_area_count_the_whole_model():
    half, whole = context(1.0), context(2.0)
    one = row(par.compute(volume(), half), "Volumen")[2]
    assert row(par.compute(volume(), whole), "Volumen")[2] == pytest.approx(2 * one)
    assert row(par.compute(volume(whole=False), whole), "Volumen")[2] == pytest.approx(one)
    assert row(par.compute(volume(), whole), "Temperatur")[2] == pytest.approx(row(par.compute(volume(), half),
                                                                                   "Temperatur")[2])
    area = ResultFeature("area", "A", params={"areas": ["fluid_a__aussen"]})
    a1 = row(par.compute(area, half), "Fläche")[2]
    result = par.compute(area, whole)
    assert row(result, "Fläche")[2] == pytest.approx(2 * a1) and "ganze Modell" in result.note
    assert "ganze Modell" not in par.compute(area, half).note


def test_symmetry_plane_is_not_doubled():
    half, whole = context(1.0), context(2.0)
    for ctx in (half, whole):
        ctx.surface.cell_data["face"][::2] = 1
        ctx.areas.append(par.Area("fluid_a__symmetrie", "Fluid: Symmetrieebene", 0, (1,)))

    def size(keys, ctx):
        return row(par.compute(ResultFeature("area", "A", params={"areas": keys}), ctx), "Fläche")[2]

    wall, plane = size(["fluid_a__aussen"], half), size(["fluid_a__symmetrie"], half)
    assert wall > 0 and plane > 0
    assert size(["fluid_a__symmetrie"], whole) == pytest.approx(plane)
    assert size(["fluid_a__aussen", "fluid_a__symmetrie"], whole) == pytest.approx(2 * wall + plane)


def test_editor_offers_whole_model_only_for_half_models(app):
    from cfd_studio.ui.parameter_editor import ParameterEditor

    ed = ParameterEditor()
    feat = volume()
    ed.context = lambda: context(2.0)
    ed.set_feature(feat)
    assert not ed.whole.isHidden() and ed.whole.isChecked()
    ed.whole.setChecked(False)
    assert feat.params["whole"] is False
    ed.context = lambda: context(1.0)
    ed.set_feature(volume())
    assert ed.whole.isHidden()
