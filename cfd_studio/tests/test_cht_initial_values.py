"""Anfangswerte je Fluidteilraum und Widerstandsbeiwerte poröser Medien (Solverkern)."""
import hashlib
import json
import re

import pytest

from cfd_studio.core import cht_workflow as cw
from cfd_studio.physics.materials import Fluid
from cfd_studio.solver import cht_case as cc
from cfd_studio.solver.case_generator import Dialect
from cfd_studio.solver.zones import porous_coefficients
from cfd_studio.tests.test_cht_openings import boundary, fluid

# Fingerabdrücke der Falldateien und der Projektdatei vor Einführung der Anfangswerte (Stand b68737b);
# CASE_HASH danach nur einmal geändert: Gasdichte gedämpft (fluid2/fvSolution „rho 1“ → „rho 0.05“)
CASE_HASH = "db716c388f494a7162e39757d57adc0d831aba0287f921a520ac13b8ccf2f1be"
DICT_HASH = "bef1a2c1d708e557f1a87689146c46b00c87d4f7f56efd7a6a6dd2ec45002412"


def _setup(**first):
    return cc.ChtSetup([fluid(**first), fluid(key="fluid2", name="fluid2", kind="gas", t_inlet=200.0)],
                       [cc.ChtSolidSetup("solid", "steel", ["body1"])], 0.002, n_processes=1)


def _write(case, setup):
    boundary(case, "fluid1")
    boundary(case, "fluid2", {"fluid2__ein": "patch", "fluid2__aus": "patch", "fluid2__aussen": "wall"})
    boundary(case, "solid", {"body1__aussen": "wall"})
    cc.write_region_cases(case, setup)
    h = hashlib.sha256()
    for p in sorted(case.rglob("*"), key=lambda p: p.relative_to(case).parts):
        if p.is_file():
            h.update(p.relative_to(case).as_posix().encode())
            h.update(p.read_bytes().replace(b"\r\n", b"\n"))    # unter Windows schreibt ``boundary`` CRLF
    return h.hexdigest()


def _internal(case, region, name):
    return re.search(r"internalField\s+(.*?);", (case / "0" / region / name).read_text(encoding="utf-8"),
                     re.S).group(1)


def test_without_initial_values_files_are_byte_identical(tmp_path):
    s = _setup()
    assert _write(tmp_path, s) == CASE_HASH
    assert hashlib.sha256(json.dumps(s.to_dict(), sort_keys=True).encode()).hexdigest() == DICT_HASH
    cw.apply_start_temperatures(tmp_path, s, lambda _m: None)
    assert _internal(tmp_path, "fluid1", "U") == "uniform (0 0 0)"


def test_initial_values_survive_saving():
    s = _setup(t_start=55.0, u_start=[0.5, 0.0, -1.0])
    d = s.to_dict()
    assert d["fluids"][0]["t_start"] == 55.0 and d["fluids"][0]["u_start"] == [0.5, 0.0, -1.0]
    assert "t_start" not in d["fluids"][1] and "u_start" not in d["fluids"][1]
    back = cc.ChtSetup.from_dict(json.loads(json.dumps(d)))
    assert back.fluids[0].t_start == 55.0 and back.fluids[0].u_start == [0.5, 0.0, -1.0]
    assert back.fluids[1].u_start is None


def test_openfoam_case_gets_values_per_subdomain(tmp_path):
    s = _setup(t_start=55.0, u_start=[0.5, 0.0, -1.0])
    s.t_start_fluid = 30.0                               # gilt nur noch für Fluide ohne eigenen Wert
    _write(tmp_path, s)
    before = _internal(tmp_path, "fluid2", "U")
    msg = []
    cw.apply_start_temperatures(tmp_path, s, msg.append)
    assert _internal(tmp_path, "fluid1", "T") == "uniform 328.15"
    assert _internal(tmp_path, "fluid2", "T") == "uniform 303.15"
    assert _internal(tmp_path, "fluid1", "U") == "uniform (0.5 0 -1)"
    assert _internal(tmp_path, "fluid2", "U") == before
    assert "fluid1" in "".join(msg)


def test_velocity_replaces_mapped_field(tmp_path):
    u = tmp_path / "U"
    u.write_text("dimensions [0 1 -1 0 0 0 0];\ninternalField   nonuniform List<vector> 2\n(\n(1 0 0)\n(2 0 0)\n);\n"
                 "boundaryField\n{\n}\n", encoding="utf-8")
    cw.set_initial_velocity(u, [0, 0, 2.5])
    text = u.read_text(encoding="utf-8")
    assert "internalField   uniform (0 0 2.5);\nboundaryField" in text


def test_temperature_limits_cover_initial_temperatures():
    lo, hi = cc.temperature_limits(_setup(t_start=900.0))
    assert hi >= 900 + 273.15
    assert cc.temperature_limits(_setup(t_start=-30.0))[0] <= 273.15 - 30


def test_flow_reuse_key_keeps_old_runs_reusable():
    f = fluid()
    old = cw.flow_reuse_key(f, 20.0, [0.002])
    assert "t_start" not in old and "u_start" not in old
    f.t_start = 80.0                                     # der CFD-Studio-Löser nutzt sie nicht
    assert cw.flow_reuse_key(f, 20.0, [0.002]) == old
    f.u_start = [1.0, 0.0, 0.0]
    assert cw.flow_reuse_key(f, 20.0, [0.002]) != old


def test_pre_run_ignores_initial_values():
    pre = cw._own_prerun_setup(_setup(t_start=55.0, u_start=[1, 0, 0]))
    assert pre.fluids[0].t_start is None and pre.fluids[0].u_start is None


# ------------------------------------------------------------ poröse Medien mit Beiwerten
class _Geo:
    porous = [{"name": "Filter", "bounds": (0.0, 0.0, 0.0, 0.1, 0.1, 0.002)}]


def test_coefficients_keep_the_pressure_drop_when_the_zone_is_widened():
    s = cc.ChtSetup([fluid()], [], 0.004, porous_media={"Filter": {"d": 1e7, "f": 50.0, "direction": "z"}})
    zone = cw.porous_zones(_Geo(), s)[0]
    assert zone["thickness"] == pytest.approx(0.01)      # auf 2,5 Zellen verbreitert
    d, f = porous_coefficients(zone, 1.2, 1.8e-5)
    assert d[2] * zone["thickness"] == pytest.approx(1e7 * 0.002)
    assert f[2] * zone["thickness"] == pytest.approx(50.0 * 0.002)
    assert f[0] == pytest.approx(1000 * f[2])


def test_ratio_and_curve_zones_are_unchanged():
    s = cc.ChtSetup([fluid()], [], 0.004, porous={"Filter": 0.4})
    assert "part_thickness" not in cw.porous_zones(_Geo(), s)[0]


def test_report_names_the_resistance_that_is_used():
    from cfd_studio.postprocessing.cht_results import porous_text

    base = {"open_ratio": 0.4, "zeta": 6.5}
    assert porous_text(base)[0] == "ζ = 6.50"
    assert "ζ" not in " ".join(porous_text({**base, "curve": [[1, 20], [2, 60]]}))
    assert porous_text({**base, "d": 1e7, "f": 0.0})[0].startswith("d = 1e+07")


# ------------------------------------------------------------ Anfangsgeschwindigkeit in beiden Lösern
class _Stop(Exception):
    pass


class _Runner:
    """Hält vor der ersten Rechnung an: die Falldateien sind dann geschrieben."""

    class backend:
        dialect = Dialect.ESI

    def run_case(self, *_a, **_kw):
        raise _Stop


@pytest.mark.parametrize("u", [None, [0.5, 0.0, -1.0]])
def test_own_solver_flow_case_starts_with_the_velocity(tmp_path, u):
    from cfd_studio.tests.test_simulations import _geo

    geo = _geo()
    f = cc.default_setup(geo).fluids[0]
    f.u_start = u
    boundary(tmp_path, ".", {"ein": "patch", "aus": "patch", "wand": "wall"})     # constant/polyMesh/boundary
    with pytest.raises(_Stop):
        cw._flow_case(tmp_path, f, Fluid("Wasser", 998.0, 1e-3), geo, _Runner(), lambda _m: None, 1)
    start = re.search(r"internalField\s+(.*?);", (tmp_path / "0" / "U").read_text(encoding="utf-8"), re.S).group(1)
    assert (start == "uniform (0.5 0 -1)") is (u is not None)


@pytest.mark.parametrize("u, gentle", [(None, False), ([1.0, 0.0, 0.0], True)])
def test_own_velocity_starts_gently_even_from_a_previous_run(tmp_path, monkeypatch, u, gentle):
    from cfd_studio.tests.test_simulations import _geo

    geo = _geo()
    s = cc.default_setup(geo)
    s.fluids[0].u_start = u
    mesh = tmp_path / "netz"
    (mesh / "system").mkdir(parents=True)
    for name in ("fvSchemes", "fvSolution"):
        (mesh / "system" / name).write_text("", encoding="utf-8")
    for region in s.region_names:
        (mesh / "constant" / region / "polyMesh").mkdir(parents=True)
    seen = {}

    def write(_case, _setup, gentle=False):
        seen["gentle"] = gentle
        raise _Stop

    monkeypatch.setattr(cc, "write_region_cases", write)
    monkeypatch.setattr(cw, "meshed_setup", lambda setup, *_a: setup)
    monkeypatch.setattr(cw, "_require_openings", lambda *_a: None)
    monkeypatch.setattr(cw, "distribute_heat_flow", lambda _case, setup: setup)
    with pytest.raises(_Stop):
        cw.run_cht_openfoam(geo, s, mesh, tmp_path / "lauf", _Runner(), init_from=tmp_path / "vorher")
    assert seen["gentle"] is gentle


def test_openfoam_zones_find_a_control_dict(tmp_path, monkeypatch):
    """Ohne ``system/controlDict`` bricht topoSet ab: poröse Zonen fehlten dann in der Rechnung."""
    from cfd_studio.tests.test_simulations import _geo

    geo = _geo()
    s = cc.default_setup(geo)
    s.porous = {"Filter": 0.4}
    mesh = tmp_path / "netz"
    (mesh / "system").mkdir(parents=True)
    for name in ("fvSchemes", "fvSolution"):
        (mesh / "system" / name).write_text("", encoding="utf-8")
    for region in s.region_names:
        (mesh / "constant" / region / "polyMesh").mkdir(parents=True)

    def zones(case_dir, *_a):
        assert (case_dir / "system" / "controlDict").exists()
        raise _Stop

    monkeypatch.setattr(cw, "_apply_region_zones", zones)
    monkeypatch.setattr(cc, "write_region_cases", lambda *_a, **_kw: None)
    for name in ("apply_start_temperatures", "_require_openings"):
        monkeypatch.setattr(cw, name, lambda *_a: None)
    monkeypatch.setattr(cw, "meshed_setup", lambda setup, *_a: setup)
    monkeypatch.setattr(cw, "distribute_heat_flow", lambda _case, setup: setup)
    with pytest.raises(_Stop):
        cw.run_cht_openfoam(geo, s, mesh, tmp_path / "lauf", _Runner())


def test_coefficients_are_checked():
    def problems(spec):
        return " | ".join(cc.setup_problems(cc.ChtSetup([fluid()], [], 0.002, porous_media={"Filter": spec})))

    assert "Filter" in problems({"d": 0.0, "f": 0.0}) and "Filter" in problems({"d": -1.0, "f": 2.0})
    assert problems({"d": 0.0, "f": 2.0}) == ""


def test_carry_setup_keeps_devices():
    from cfd_studio.core.setup_carry import carry_setup
    from cfd_studio.tests.test_simulations import _geo

    geo = _geo()
    s = cc.default_setup(geo)
    s.porous_media = {"weg": {"d": 1.0, "f": 1.0}}
    s.internal_fans = [{"name": "L", "fluid": s.fluids[0].name, "axis": "x", "position": 0.0, "curve": [[0, 1], [1, 0]]},
                       {"name": "M", "fluid": "gibtsnicht", "axis": "x", "position": 0.0, "curve": [[0, 1], [1, 0]]}]
    s.fluids[0].t_start = 44.0
    out, lost = carry_setup(s, geo, geo, cc.default_setup(geo))
    assert [f["name"] for f in out.internal_fans] == ["L"] and out.porous_media == {}
    assert out.fluids[0].t_start == 44.0
    text = " ".join(lost)
    assert "M" in text and "weg" in text
