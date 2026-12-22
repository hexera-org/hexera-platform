"""A CFD build's stop at its wall is fix_wall's and one after the wall fix_spot's: each refuses the other's."""
from __future__ import annotations

import json
from types import SimpleNamespace

from meshpipeline.engineer.routes import hexcore_spot as HCS
from meshpipeline.engineer.session import EngineerSession as S


def _session(tmp_path, spot):
    d = tmp_path / "builds" / "b1"
    d.mkdir(parents=True)
    (d / "spot.json").write_text(json.dumps(spot))
    s = S.__new__(S)
    s.dir, s.t, s.routes = tmp_path, {}, {"bodyfit": SimpleNamespace(fixer=HCS)}
    s.s = {"engine": "bodyfit", "builds": {"b1": {"ok": False}}, "controls": []}
    kept = []
    s._add = lambda c: (kept.append(c), {"set": c["op"]})[1]
    return s, kept


def test_a_wall_stop_is_fix_walls(tmp_path):
    s, kept = _session(tmp_path, {"stage": "wall surface", "kind": "open", "why": "w", "ways": ["remesh", "wrap"], "faces": ["F1"]})
    assert "fix_wall" in s._t_fix_spot({"how": "layers", "count": 0, "why": "x"}, [])["refused"]
    assert s._t_fix_wall({"how": "remesh", "faces": ["F1"], "why": "x"}, []).get("next") == "build" and kept[0]["base"] == "b1"


def test_a_stop_after_the_wall_is_fix_spots(tmp_path):
    s, kept = _session(tmp_path, {"kind": "layers", "why": "w", "faces": ["F1"], "count": 1, "places": []})
    assert "refused" in s._t_fix_wall({"how": "remesh", "faces": ["F1"], "why": "x"}, [])
    assert "refused" in s._t_fix_spot({"how": "snap", "tolerance": 2, "why": "x"}, [])          # (Snappy's)
    assert s._t_fix_spot({"how": "layers", "count": 0, "why": "x"}, []).get("next") == "build" and kept[0]["op"] == "fix_spot"
