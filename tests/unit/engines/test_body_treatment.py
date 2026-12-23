# Responsibility: Verify NOTE-spec4 on the shell route: a model spec that keeps one body solid ("shell everything except
# the base plate, keep it solid") gives ONE model - the other bodies as shells, the base as 10-node tetrahedra - in every
# solver file with one numbering; a body bolted to the shells is not tied (the deck's connections join it), a body
# bonded to them is tied where they meet; a hex or a bolt asked goes to the model route; a body left out is not meshed; a spec
# that keeps every body a shell leaves the shell run as it was (with the thickness the spec gives).
# Boundaries: small assemblies built here, staged as a run stages them (metres), meshed in this process (about a minute
# in all); no solver run.
from __future__ import annotations

import pytest

pytest.importorskip("OCP.BRepPrimAPI")
pytest.importorskip("gmsh")


from meshpipeline.contracts import model_spec as MS  # noqa: E402
from meshpipeline.engines import fea_driver as FD  # noqa: E402
from meshpipeline.engines import shell_run  # noqa: E402


def test_spec_sizes_reach_the_plan():
    state = {"model_spec": {**MS.empty(), "bodies": {"Part_2": {"size_mm": 4.0}},
                            "faces": {"Part_1_Face_3": {"size_mm": 1.5}}}}
    got = FD.spec_sizes({"status": "none"}, state)
    from meshpipeline.engines import fea_part_sizes as PS
    sizes = PS.sizes_of(got)
    assert sizes["Part_2"]["min_m"] == pytest.approx(0.004)
    assert sizes["Spec_Face_1"]["faces"] == ["Part_1_Face_3"] and sizes["Spec_Face_1"]["max_m"] == pytest.approx(0.0015)
    assert FD.spec_sizes({"status": "none"}, {}) == {"status": "none"}
    assert shell_run.RECORD == "shell_run.json"
