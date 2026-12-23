"""Externe Strömung: Berechnungsraum um die Bauteile und seine sechs Außenflächen."""

import pytest

from cfd_studio.geometry import external
from cfd_studio.tests.test_project_wizard import app, window  # noqa: F401 – Fixtures


def test_box_is_longer_downstream():
    lo, hi = external.domain_box([0, 0, 0], [1, 2, 1], "x-", external.Margins())
    assert lo == [-10, -4, -4] and hi == [5, 6, 5]
    with pytest.raises(ValueError):
        external.domain_box([0, 0, 0], [1, 1, 1], "w+", external.Margins())


def test_box_around_a_body_is_analysed(tmp_path):
    gmsh = pytest.importorskip("gmsh")
    from cfd_studio.geometry import cht_geometry as cg

    gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")     # andere Tests lassen „M“ stehen
    gmsh.model.add("wuerfel")
    gmsh.model.occ.addBox(0, 0, 0, 50, 50, 50)
    gmsh.model.occ.synchronize()
    gmsh.write(str(tmp_path / "wuerfel.step"))
    gmsh.finalize()

    step = tmp_path / "raum.step"
    assert external.write_external_step(tmp_path / "wuerfel.step", step, "x+") == pytest.approx(0.05)
    out = tmp_path / "geo"
    cg.set_flow_volume(out, step, external="x+")
    geo = cg.analyze_assembly(step, out)
    openings = {o.name: o for o in geo.fluids[0].openings}
    assert set(openings) == {external.INLET, external.OUTLET, *external.SIDES}
    assert openings[external.INLET].area == pytest.approx(0.25 ** 2)            # (2+1+2)·50 mm
    assert openings[external.INLET].centroid[0] == pytest.approx(-0.1)
    assert geo.fluids[0].volume == pytest.approx(0.4 * 0.25 ** 2 - 0.05 ** 3)


def test_wizard_creates_external_project(tmp_path, app, window):
    """Assistent mit „Extern“: Berechnungsraum, Anströmung, reibungsfreie Seiten und Kraftziele."""
    pytest.importorskip("gmsh")
    import time

    from cfd_studio.ui.project_wizard import ProjectWizard
    from cfd_studio.tests.test_project_wizard import STEP

    w = ProjectWizard(tmp_path)
    w.config.step.setText(str(STEP))
    w.config.name.setText("Umstroemt")
    w.config.body.setCurrentIndex(w.config.body.findData("component"))
    w.go("analysis")
    w.analysis.kind.setCurrentIndex(w.analysis.kind.findData("external"))
    w.analysis.velocity.setValue(15.0)
    assert not w.analysis.conduction.isEnabled()
    values = w.values()
    w.deleteLater()

    assert window.run_wizard(values) is not None
    end = time.time() + 200
    while time.time() < end and not window.cht.project.setup:
        app.processEvents()
        time.sleep(0.05)
    setup = window.cht.project.setup
    assert setup["fluids"][0]["inlet"] == "Anstroemung"
    inlet = next(o for o in setup["fluids"][0]["openings"] if o["name"] == "Anstroemung")
    assert (inlet["kind"], inlet["value"], setup["fluids"][0]["flow_kind"]) == ("velocity", 15.0, "volume_flow"), setup["fluids"][0]
    assert setup["walls"][0]["slip"] and {g["quantity"] for g in setup["goals"]} >= {"force_drag", "force_lift"}
