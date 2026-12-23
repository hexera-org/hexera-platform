# Responsibility: Verify that the Netgen CFD engine (#399) and the CFD wrap rung (#386, LAD-cfd-5) read the user's requirements through the one seam (engines/cfd_requirements, CFDREQ-1..7): each field applied, the nearest, or not applied and told; nothing said = the plan exactly as the rules make it. Netgen's own reading of the notes (netgen_inputs) went 20 Dec: Netgen is Opus's, and Opus commands its plan.
# Boundaries: pure over plain data and temporary workspaces; no model, no mesher is run.
from __future__ import annotations

import json

import numpy as np
import pytest

from meshpipeline.engines import cfd_requirements as CR
from meshpipeline.engines import mesh_requirements as MR
from meshpipeline.engines.netgen import plan as P


def _answer(**fields) -> str:
    base = {"stated_unit": "none", "sizes": [], "counts": [], "layers": [], "local": [], "physics": [],
            "element_kind": [], "limits": [], "other": []}
    base.update(fields)
    return json.dumps(base)


def _read(notes: str, **fields):
    req, _d, _x = MR.check(_answer(**fields), notes, route="flow")
    return req


def _tube(r: float = 0.01, n: int = 400):
    th = np.linspace(0, 2 * np.pi, 20, endpoint=False)
    z = np.linspace(0, 0.2, n // 20)
    pts = np.array([[r * np.cos(a), r * np.sin(a), zz] for zz in z for a in th])
    faces = []
    for i in range(len(z) - 1):
        for j in range(20):
            a, b = i * 20 + j, i * 20 + (j + 1) % 20
            faces += [[a, b, a + 20], [b, b + 20, a + 20]]
    return pts, np.array(faces), np.full(len(pts), r)


def _plan(**kw):
    pts, faces, rad = _tube()
    p = P.make_plan(wall_points=pts, wall_faces=faces, radius=rad, port_diameters=[0.02], volume=6.3e-5,
                    wall_area=1.26e-2, walls=["wall"], cell_limit=8_000_000, **{"layers": 5, **kw})
    p["sizes"] = p["sizes"].tolist()
    return p


def test_nothing_asked_the_netgen_plan_is_exactly_the_rules_own():
    assert _plan() == _plan(size=None, soft_budget=None, user_budget=False, target_cells=None,
                            first_layer=None, layer_stack=None, growth=P.GROWTH)


def test_one_size_everywhere_is_handed_to_netgen_as_it_is():
    # (lab, 22 Dec: 2.29 mm asked on the whole wall was handed over 1.35 times smaller and built 1.73 mm)
    p = _plan(size=0.00229)
    assert set(p["sizes"]) == {0.00229} and {r["maxh"] for r in p["rungs"]} == {0.00229} and p["edge_per_h"] == 1.0
    assert max(_plan()["sizes"]) == pytest.approx(0.02 / (P.CELLS_ACROSS * P.EDGE_PER_H), rel=0.05) and _plan()["edge_per_h"] == P.EDGE_PER_H


def test_the_record_is_what_the_engine_did(tmp_path):
    req = _read("cells 2 mm", sizes=[{"what": "global", "value": 2, "unit": "mm", "quote": "cells 2 mm"}])
    ask = CR.Ask(req, "snappy")
    ask.done("global", "base cells of 2 mm")
    ask.write(tmp_path)
    assert json.loads((tmp_path / CR.PLAN_FILE).read_text())["rows"] == {
        ask.rid("global"): {"status": "applied", "built": "base cells of 2 mm"}}
