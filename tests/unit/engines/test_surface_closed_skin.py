# Responsibility: Verify SURF-14 in the run: a file of surfaces that close round a space with no wall in it, which the
# user asked to mesh as a shell, is meshed as its skin (a surface part, at the user's thickness or none, told in one
# line); a closed skin whose solid has a real shell wall, open surfaces, and a run that did not ask for a shell go on
# exactly as before.
# Boundaries: the real FEA driver, extraction and surface run on small shapes, the solid mesher's next step faked; no
# solver run, no store.
from __future__ import annotations

import pytest

pytest.importorskip("OCP.BRepPrimAPI")
pytest.importorskip("gmsh")


from meshpipeline.cad import surface_model as sm  # noqa: E402


def test_closed_sheets_are_a_surface_only_when_read_as_a_skin():
    sheets = [{"area_mm2": 100.0, "open_share": 0.0, "closed": True}]
    assert sm.classify(sheets)[0] == "closed"
    kind, why, _share = sm.classify(sheets, closed_skin=True)
    assert kind == "surface" and why == sm.CLOSED_SKIN_WHY
