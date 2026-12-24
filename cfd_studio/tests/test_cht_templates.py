"""E6: Projektvorlagen für Baugruppen-Wärmetauscher."""

import pytest

from cfd_studio.core.cht_templates import (
    BUILTIN, apply_template, delete_template, list_templates, save_template, template_from_setup,
)
from cfd_studio.geometry.cht_geometry import Body, ChtGeometry, FluidSpace, Opening


def _geo(symmetry=None):
    def space(key, a, b):
        return FluidSpace(key, 1e-3, (0, 0, 0, 1, 1, 1), (0.5, 0.5, 0.5),
                          [Opening(a, f"{key}__{a}", 1e-3, (0, 0, 0)), Opening(b, f"{key}__{b}", 1e-3, (1, 0, 0))])
    bodies = [Body("body1", "inneres Profil", 1e-5, (0, 0, 0, 1, 1, 1), (0.5, 0.5, 0.5)),
              Body("body2", "Abgaseintritt Rohteil", 1e-5, (0, 0, 0, 1, 1, 1), (0.5, 0.5, 0.5)),
              Body("body3", "Kappe", 1e-5, (0, 0, 0, 1, 1, 1), (0.5, 0.5, 0.5))]
    return ChtGeometry("x.step", [space("fluid1", "Abgas_ein", "Abgas_aus"),
                                  space("fluid2", "Wasser_ein", "Wasser_aus")],
                       bodies, [], [], 0.0, {}, (0, 0, 0, 0.1, 0.1, 0.1), symmetry=symmetry)


def test_condensation_is_off_by_default():
    """Kondensation rechnet nur, wer sie einschaltet: neues Projekt, Assistent, Vorlagen, Beispiele."""
    import json
    from pathlib import Path

    import cfd_studio
    from cfd_studio.core.project_setup import ProjectSetup
    from cfd_studio.solver.cht_case import ChtSetup, default_setup

    assert default_setup(_geo()).condensation is False and ProjectSetup().condensation is False
    assert ChtSetup.from_dict({k: v for k, v in default_setup(_geo()).to_dict().items()
                               if k != "condensation"}).condensation is False
    assert not any(apply_template(t, _geo(), True).condensation for t in BUILTIN)
    examples = list((Path(cfd_studio.__file__).parent / "examples").glob("*.json"))
    assert examples
    for f in examples:
        d = json.loads(f.read_text(encoding="utf-8"))
        assert not d.get("condensation") and not (d.get("setup") or {}).get("condensation"), f.name


def test_builtin_template():
    s = apply_template(BUILTIN[0], _geo(("x", -1)), True)
    gas = next(f for f in s.fluids if f.kind == "gas")
    water = next(f for f in s.fluids if f.kind == "liquid")
    assert gas.name == "abgas" and gas.fuel == "natural_gas" and gas.air_ratio == 1.0 and gas.t_inlet == 300.0
    assert gas.flow_value == pytest.approx(100.0 / 3600)          # nicht halbiert
    assert water.inlet == "Wasser_ein" and water.flow_value == pytest.approx(1.2 / 3600) and water.p_outlet == 3e5
    regions = {x.name: (x.material, x.bodies) for x in s.solids}
    assert regions == {"fest_steel": ("steel", ["body2"]), "fest_aluminium": ("aluminium", ["body1", "body3"])}
    assert s.temperature_dependent and s.energy_second_order and not s.condensation


def test_own_template_round_trip_and_half_model(tmp_path):
    geo = _geo(("x", -1))
    base = apply_template(BUILTIN[0], geo, True)
    base.fluids[0].flow_value = 0.01                               # Halbmodell: 0,01 kg/s
    base.layers = 3
    tpl = template_from_setup("Meine Vorlage", base, geo, True, {"label": "Messung", "values": {"Wärmestrom [W]": 5.0}})
    assert tpl["gas"]["flow_value"] == pytest.approx(0.02)        # in der Vorlage: ganzes Bauteil
    path = save_template(tpl, tmp_path)
    found = [t for t in list_templates(tmp_path) if t["name"] == "Meine Vorlage"]
    assert found and found[0]["references"]["values"]["Wärmestrom [W]"] == 5.0
    again = apply_template(found[0], geo, True)
    assert again.fluids[0].flow_value == pytest.approx(0.01) and again.layers == 3
    assert {x.name: x.bodies for x in again.solids} == {x.name: x.bodies for x in base.solids}
    full = apply_template(found[0], _geo(None), False)            # ganzes Modell: voller Durchsatz
    assert full.fluids[0].flow_value == pytest.approx(0.02)
    assert delete_template(found[0]) and not path.exists()
    assert [t["name"] for t in list_templates(tmp_path)] == [t["name"] for t in BUILTIN]
