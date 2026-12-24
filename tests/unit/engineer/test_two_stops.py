"""One tool for every stop of a CFD build: at its wall and after it, each held to what works at that step."""
from __future__ import annotations

import json

from tests.unit.engineer.recorded import SAID

from meshpipeline.engineer.routes.hexcore import HexCore
from meshpipeline.engineer.session import EngineerSession as S


def _session(tmp_path, spot):
    d = tmp_path / "builds" / "b1"
    d.mkdir(parents=True)
    (d / "spot.json").write_text(json.dumps(spot))
    s = S.__new__(S)
    s.dir, s.t, s.routes = tmp_path, {}, {"bodyfit": HexCore("x.step")}
    s.s = {"engine": "bodyfit", "builds": {"b1": {"ok": False}}, "controls": []}
    kept = []
    s._add = lambda c: (kept.append(c), {"set": c["op"]})[1]
    return s, kept


def test_a_wall_stop_takes_the_walls_ways_and_no_layers(tmp_path):
    s, kept = _session(tmp_path, {"stage": "wall surface", "kind": "open", "why": "w", "faces": ["F1"]})
    assert "here one of size, again" in s._t_fix_spot({**SAID, "how": "layers", "count": 0, "why": "x"}, [])["refused"]
    assert s._t_fix_spot({**SAID, "how": "again", "by": "meshadapt", "why": "x"}, []).get("next") == "build"
    assert kept[0]["op"] == "fix_wall" and kept[0]["base"] == "b1" and kept[0]["faces"] == ["F1"]


def test_a_stop_after_the_wall_takes_its_own(tmp_path):
    s, kept = _session(tmp_path, {"kind": "layers", "why": "w", "faces": ["F1"], "count": 1, "places": [], "at_mm": [[0, 0, 0]],
                                  "layers": 5})
    assert "refused" in s._t_fix_spot({**SAID, "how": "again", "by": "meshadapt", "why": "x"}, [])      # (a face mesher's)
    assert "refused" in s._t_fix_spot({**SAID, "how": "snap", "more": {"tolerance": 2}, "why": "x"}, [])          # (Snappy's)
    assert s._t_fix_spot({**SAID, "how": "layers", "count": 0, "why": "x"}, []).get("next") == "build" and kept[0]["op"] == "fix_spot"
