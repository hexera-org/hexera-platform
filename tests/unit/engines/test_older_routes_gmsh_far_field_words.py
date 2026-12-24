# Responsibility: Verify a typed gmsh external flow build never sizes its far field from the user's words (cfd R2, R4).
# An external gmsh case is 3D, and every 3D flow run is Opus's (lead decision 9): the driver used to read
# request.txt with the domain-extent regexes and let a typed "N body lengths downstream" set the box, and then the
# extents the older intake captured from those words (far_field_request.json requested_extents). Now only the
# strategy sizes it, and with a side it leaves out nothing is built.
from __future__ import annotations

import json

import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engines.gmsh import driver as D  # noqa: E402


def test_the_request_words_do_not_size_the_far_field_box(tmp_path):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "flow_topology").write_text("external")
    (ws / "dimensionality").write_text("3D")
    (ws / "input_kind").write_text("body-surface")
    (ws / "port_declaration.json").write_text(json.dumps(
        [{"name": "car", "type": "wall"}, {"name": "outer", "type": "farfield"}]))
    # the extents captured from the words, and the words themselves
    (ws / "far_field_request.json").write_text(json.dumps(
        {"requested_extents": {"upstream": 2, "lateral": 2, "vertical": 2}, "flow_axis": "+x"}))
    (ws / "request.txt").write_text("External aero of a box. D_DOWNSTREAM = 3.")
    (ws / "gmsh_spec.json").write_text(json.dumps({"element_order": "1", "optimize": False,
                                                   "size": {"mode": "factor", "value": 0.08},
                                                   "domain_margin": {"up": 4, "down": 6, "side": 5, "vert": 5}}))
    w = STEPControl_Writer()
    w.Transfer(BRepPrimAPI_MakeBox(0.4, 0.2, 0.1).Shape(), STEPControl_AsIs)
    w.Write(str(ws / "geometry.step"))
    assert D.main(str(ws)) == 0
    q = json.loads((ws / "quality.json").read_text())
    (dmin, dmax), _ = q["domain_box"], q["body_bounds"]
    # the strategy's - never the 2 captured from the words, nor the 3 the words typed
    assert dmin[0] == pytest.approx(-4 * 0.4, abs=1e-6)
    assert dmax[0] == pytest.approx(0.4 + 6 * 0.4, abs=1e-6)
