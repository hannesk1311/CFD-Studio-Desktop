import pytest

from cfd_studio.postprocessing.features import KINDS, PARAMETER_KINDS, ResultFeature, default_features, new_feature


def test_feature_defaults_and_names():
    feats = default_features()
    assert feats[0].kind == "cut" and feats[0].params["orientation"] == "long"
    f2 = new_feature("cut", feats)
    assert f2.name == "Schnittdarstellung 2"
    iso = new_feature("iso", feats)
    assert iso.params["value"] is None and iso.name == "Isofläche 1"
    assert ResultFeature.from_dict(iso.to_dict()) == iso
    with pytest.raises(ValueError):
        ResultFeature("unbekannt", "x")
    assert set(KINDS) - set(PARAMETER_KINDS) == {"cut", "surface", "iso", "trajectories"}


def test_describe():
    pytest.importorskip("pyvista")
    f = ResultFeature("cut", "S", params={"orientation": "flow", "display": "both", "field": "T"})
    assert "Quer zur Strömung" in f.describe() and "Temperatur" in f.describe()


def test_fixed_scale_and_levels():
    from cfd_studio.postprocessing.features import field_ranges

    class D:      # minimale Ergebnis-Attrappe
        import numpy as _np
        wall = None
        class internal:
            cell_data = {"U_mag": [0.0, 2.0]}
            point_data = {}

    fixed = ResultFeature("cut", "A", params={"field": "U_mag", "clim": [0.5, 1.5], "levels": 8})
    auto = ResultFeature("cut", "B", params={"field": "U_mag"})
    assert field_ranges(D(), [auto, fixed])["U_mag"] == (0.5, 1.5)       # feste Skala hat Vorrang
    assert field_ranges(D(), [auto])["U_mag"] == (0.0, 2.0)
    assert ResultFeature.from_dict(fixed.to_dict()).params["levels"] == 8
