# Responsibility: Verify OPUS'S OPENINGS TOOLS (engineer/ws_tools/openings, engineer/opening_pictures, engines/openings_set;
#   Areen 22 Dec): the pictures show every candidate under its number, a run's openings are corrected only when the fluid
#   stands at the new ones, and the run reads them after.
# Boundaries: a tube made here, the real staging; no store, no model, no mesh.
from __future__ import annotations

import asyncio
import json
import math
from types import SimpleNamespace

import numpy as np
import pytest

from meshpipeline.cad.stl_io import write_stl_binary
from meshpipeline.engineer import opening_pictures as OP
from meshpipeline.engineer import ws_registry as REG
from meshpipeline.engineer.ws_tools import openings as O
from meshpipeline.engineer.ws_tools import stage_inputs as SI
from meshpipeline.engines import openings_set as SET


def _tube(length=0.4, r=0.05, wall=0.006, n=48, rows=8):
    """A pipe with a wall: the outside, the bore and the two cut ends, facing out of the metal."""
    a = np.linspace(0, 2 * math.pi, n, endpoint=False)

    def ring(x, r):
        return np.stack([np.full(n, x), r * np.cos(a), r * np.sin(a)], axis=1)

    def band(p, q):
        p1, q1 = np.roll(p, -1, axis=0), np.roll(q, -1, axis=0)
        return np.concatenate([np.stack([p, q, q1], axis=1), np.stack([p, q1, p1], axis=1)])
    xs, R = np.linspace(0, length, rows + 1), r + wall
    out = [band(ring(0, R), ring(0, r)), band(ring(length, r), ring(length, R))]
    for x, y in zip(xs[:-1], xs[1:], strict=True):
        out += [band(ring(y, R), ring(x, R)), band(ring(x, r), ring(y, r))]
    return np.concatenate(out)


def _port(name, role, x, d=100.0):
    return {"name": name, "type": role, "near_mm": [x, 0.0, 0.0], "diameter_mm": d}


@pytest.fixture
def run(tmp_path, monkeypatch):
    write_stl_binary(tmp_path / "input.stl", _tube())
    patches = [_port("in", "inlet", 0.0), _port("out", "outlet", 900.0), {"name": "wall", "type": "wall"}]
    route = SimpleNamespace(base=str(tmp_path), state={"intake_patches": patches, "engine": "snappy"}, job_id="t",
                            staged_record="")
    # (the run's folder as its staging writes it, the names it is to have included)
    from meshpipeline.agents.builder.workspace import _write_workspace_context_files
    _write_workspace_context_files(workspace=tmp_path, source_path="", request_txt="x", intake_patches=patches,
                                   flow_topology="internal")
    s = SimpleNamespace(session_id="s", t={"mode": "build"}, _route=lambda: route, _look_id=lambda *a: "L1")
    hole = {"centroid_mm": [400.0, 0.0, 0.0], "normal": [1, 0, 0], "diameter_mm": 100.0, "shape": "circle"}
    monkeypatch.setattr(SI, "_stage", lambda sid: ({"flow": "internal", "openings": [], "holes": [hole]}, ""))
    return s, route, tmp_path


def _fix(s, **a):
    got = asyncio.run(O.fix_openings(s, a))
    return got if isinstance(got, tuple) else (got, [])


def test_a_wrong_opening_is_moved_and_the_run_goes_on_from_the_new_fluid(run):
    s, route, ws = run
    got, _ = _fix(s, change=[{"name": "out", "at_mm": [400, 0, 0]}], why="the outlet is the far end")
    assert got["ok"], got
    assert {o["name"]: o["role"] for o in got["fluid"]["openings"]} == {"in": "inlet", "out": "outlet"}
    assert SET.read(ws) == route.state["intake_patches"]
    assert next(p for p in SET.read(ws) if p["name"] == "out")["near_mm"] == [400.0, 0.0, 0.0]
    assert "far end" in (ws / "user_notes_remarks.json").read_text()


def test_openings_that_do_not_stand_leave_the_run_as_it_was(run):
    s, route, ws = run
    before = {p.name: p.read_bytes() for p in ws.iterdir() if p.is_file()}
    got, _ = _fix(s, change=[{"name": "out", "at_mm": [200, 700, 0]}], why="a guess")
    assert not got["ok"] and got["why"]
    assert {p.name: p.read_bytes() for p in ws.iterdir() if p.is_file()} == before and SET.read(ws) is None
    assert route.state["intake_patches"][1]["near_mm"][0] == 900.0
    again, _ = _fix(s, change=[{"name": "out", "at_mm": [200, 700, 0]}], why="the same guess")
    assert "tried and failed" in again["refused"]


def test_a_hole_by_its_number_becomes_an_opening_and_a_wrong_one_goes(run):
    s, _route, _ws = run
    got, _ = _fix(s, change=[{"name": "out", "remove": True}], add=[{"hole": "H0", "role": "outlet", "name": "exit"}],
                  why="the far end is the outlet")
    assert got["ok"] and {o["name"] for o in got["fluid"]["openings"]} == {"in", "exit"}
    # the check before the mesh holds the case to the openings the run is on now, on whatever mesher
    from meshpipeline.engines.case_contract import CaseBoundary, compare
    from meshpipeline.engines.workspace_facts import contract_patches
    names = {p["name"]: p["type"] for p in contract_patches(_ws)}
    assert names == {"in": "inlet", "exit": "outlet", "wall": "wall"}
    assert compare(contract_patches(_ws), CaseBoundary(patches=names, kind="roles")) == []


def test_the_changes_that_cannot_be_are_refused_in_words(run):
    s, _route, _ws = run
    assert "in, out" in _fix(s, change=[{"name": "nope"}], why="x")[0]["refused"]
    assert "at least one inlet" in _fix(s, change=[{"name": "in", "remove": True}], why="x")[0]["refused"]
    assert "no hole" in _fix(s, add=[{"hole": "H9", "role": "outlet"}], why="x")[0]["refused"]
    assert "nothing to change" in _fix(s, why="x")[0]["refused"]
    assert "why" in _fix(s, add=[{"hole": "H0", "role": "outlet"}])[0]["refused"]


def test_every_candidate_is_seen_under_its_number(run):
    s, _route, _ws = run
    got, urls = asyncio.run(O.look_openings(s, {}))
    assert {c["number"]: c["is"] for c in got["candidates"]} == {"1": "inlet", "2": "outlet", "H0": "hole"}
    assert got["pictures"][-1]["view"] == "cut open" and {"1", "H0"} <= set(got["pictures"][-1]["shows"])
    assert len(urls) == len(got["pictures"]) and all(u.startswith("data:image/png") for u in urls)


def test_the_test_says_the_opening_that_is_not_there(run):
    s, _route, _ws = run
    got, _urls = asyncio.run(O.test_openings(s, {}))
    assert not got["ok"] and got["problem"] == "an opening is not on the part"


def test_the_cut_runs_along_the_passage_and_keeps_one_side():
    marks = [{"label": "1", "kind": "inlet", "at_mm": [0, 0, 0], "normal": [-1, 0, 0], "diameter_mm": 100},
             {"label": "2", "kind": "outlet", "at_mm": [400, 0, 0], "normal": [1, 0, 0], "diameter_mm": 100},
             *({"label": f"H{i}", "kind": "hole", "at_mm": [200, 60, 10 * i], "normal": [0, 1, 0], "diameter_mm": 5}
               for i in range(9))]
    at, n = OP.best_cut(marks, [0, -50, -50, 400, 50, 50])
    assert abs(n[0]) < 1e-9 and abs(np.dot(at, n)) < 1e-6
    T = _tube() * 1000.0
    half = OP.clip(T, at, n)
    area = lambda t: np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1).sum() / 2  # noqa: E731
    assert ((half - at) @ n).max() < 1e-6 and abs(area(half) / area(T) - 0.5) < 1e-6


def test_no_opening_and_no_words_of_it_reach_a_run_without_them(tmp_path):
    assert SET.read(tmp_path) is None
    (tmp_path / SET.OPENINGS_SET).write_text("not json")
    assert SET.read(tmp_path) is None
    (tmp_path / SET.OPENINGS_SET).write_text(json.dumps({"patches": [{"name": "a"}]}))
    assert SET.read(tmp_path) == [{"name": "a"}]


def test_the_tools_are_opuss():
    import importlib
    if REG.registered("fix_openings") is None:      # (another test cleared the registry)
        importlib.reload(O)
    lists = {n: REG.registered(n).lists for n in ("look_openings", "test_openings", "repair_first", "fix_openings")}
    assert all("talk" in lists[n] for n in ("look_openings", "test_openings", "repair_first"))
    assert "act" in lists["fix_openings"] and "talk" not in lists["fix_openings"]


def test_a_hole_that_is_the_cads_goes_on_the_card_as_repair_first(monkeypatch):
    from meshpipeline.application import card_rule as CR
    asked = []
    monkeypatch.setattr(CR, "set_repair", lambda sid, a, b, choice, **kw: (asked.append((sid, choice, kw)), (CR.OK, {}))[1])
    s = SimpleNamespace(session_id="s", t={"mode": "talk"})
    assert O.repair_first(s, {"at_mm": [1, 2, 3.5], "why": "a gap beside the inlet"})["set"] == "repair"
    assert asked == [("s", CR.REPAIR, {"why": "a gap beside the inlet (at 1.0, 2.0, 3.5 mm)", "by": "opus"})]
    monkeypatch.setattr(CR, "set_repair", lambda *a, **kw: (CR.NONE, None))
    assert "plan card" in O.repair_first(s, {"at_mm": [1, 2, 3], "why": "a gap"})["refused"]
    assert "refused" in O.repair_first(s, {"why": "a gap"})


def test_the_runs_judge_reads_the_openings_opus_put_it_on(tmp_path, monkeypatch):
    from meshpipeline.pipeline import executor as EX
    read = []

    async def judge(state):
        read.append(state["intake_patches"])
        return {"judged": True}
    monkeypatch.setattr(EX, "_judge", judge)
    state = {"openfoam_workspace": str(tmp_path), "intake_patches": [{"name": "old"}]}
    assert "intake_patches" not in asyncio.run(EX.node_executor(state))
    (tmp_path / SET.OPENINGS_SET).write_text(json.dumps({"patches": [{"name": "new"}]}))
    assert asyncio.run(EX.node_executor(state)) == {"intake_patches": [{"name": "new"}], "judged": True}
    assert read == [[{"name": "old"}], [{"name": "new"}]]
