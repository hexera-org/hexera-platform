"""Hex core stops where its layers, fill or join fail, and Opus fixes that spot (Areen, 22 Dec):
engines/bodyfit/spot_fill, engineer/routes/hexcore_spot."""
from __future__ import annotations

import json

import numpy as np
import pytest
from tests.unit.engineer.recorded import SAID

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer.routes import hexcore_spot as SC
from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
from meshpipeline.engines.bodyfit import hexcore as HX
from meshpipeline.engines.bodyfit import plan as P
from meshpipeline.engines.bodyfit import prism_layers as PL
from meshpipeline.engines.bodyfit import spot_fill as SF
from meshpipeline.sandbox import picture_jail

PLAN = {"wall_m": 0.004, "layers": 5, "first_m": 0.0002, "layer_growth": 1.2}


def _box(n: int = 12, side: float = 48.0):
    """A cube's wall as welded triangles facing out (mm)."""
    g = np.linspace(0, side, n + 1)
    tris = []
    for ax in range(3):
        u, v = [k for k in range(3) if k != ax]
        for at in (0.0, side):
            for i in range(n):
                for j in range(n):
                    q = np.zeros((4, 3))
                    q[:, ax] = at
                    q[:, u] = [g[i], g[i + 1], g[i + 1], g[i]]
                    q[:, v] = [g[j], g[j], g[j + 1], g[j + 1]]
                    for t in (q[[0, 1, 2]], q[[0, 2, 3]]):
                        want = -1.0 if at == 0 else 1.0
                        tris.append(t if np.cross(t[1] - t[0], t[2] - t[0])[ax] * want > 0 else t[::-1])
    tri = np.array(tris)
    V, inv = np.unique(tri.reshape(-1, 3).round(9), axis=0, return_inverse=True)
    return V, inv.reshape(-1, 3), tri


@pytest.fixture
def case(tmp_path):
    ws = tmp_path / "builds" / "b1" / "case"
    ws.mkdir(parents=True)
    BM._write_stl(ws / "bodyfit_surface.stl", _box()[2])
    P.write_spec(ws, PLAN)
    (ws.parent / "plan.json").write_text(json.dumps(PLAN))
    (ws.parent / "job.json").write_text(json.dumps({"controls": []}))
    (ws.parent / "result.json").write_text(json.dumps({"planned": True, "applied": [], "notes": []}))
    V, T, _tri = _box()
    scene = tmp_path / "scene.json"
    np.savez(tmp_path / "scene.npz", X=V, T=T, F=np.where(V[T][:, :, 2].max(axis=1) == 0, 1, 2))
    scene.write_text(json.dumps({"faces": [{"id": "F1", "parts": ["P1"]}, {"id": "F2", "parts": ["P1"]}]}))
    return tmp_path, ws, scene


def _spot(root, scene, at=((24.0, 24.0, 0.0),), kind="fill"):
    return SC.say(root / "builds" / "b1", {"kind": kind, "why": "HXT 3D mesh failed", "count": len(at),
                                           "at_mm": [list(p) for p in at], "kept": ["wall", "cubes"]}, scene)


def test_a_stop_says_the_faces_the_place_and_the_reason(case):
    root, _ws, scene = case
    got = _spot(root, scene, at=((24, 24, 0), (25, 24, 0), (24, 24, 48)))
    assert got["faces"] == ["F1", "F2"] and got["parts"] == ["P1"] and got["kept"] == ["wall", "cubes"]
    assert got["places"][0]["at_mm"] == [24, 24, 0] and got["places"][0]["off_the_face_mm"] == 0
    said = SC.words(got)
    assert "stopped at 2 spots" in said and "HXT 3D mesh failed" in said and "F1 near (24, 24, 0) mm" in said


def _stack(case, fixes):
    _root, ws, _scene = case
    rec: dict = {}
    return BM.layered_wall(ws, {**PLAN, "spot_fixes": fixes}, rec), rec


def test_the_layers_change_at_the_spot_and_nowhere_else(case):
    plain, _r = _stack(case, [])
    at = [24.0, 24.0, 0.0, 6.0, 0.0]
    bare, rec = _stack(case, [{"id": "C1", "how": "layers", "count": 0, "places": [at]}])
    far = np.linalg.norm(plain.V - at[:3], axis=1)
    assert (bare.s[far <= 6.0] == 0).all() and np.array_equal(bare.s[far > 36], plain.s[far > 36])
    assert rec["spot_layers"][0]["columns"] == int((far <= 6.0).sum()) and rec["spot_layers"][0]["bare_now"] > 0
    assert (bare.s <= plain.s).all() and rec["spot_layers"][0]["tapered"] == int((bare.s[far > 6.0] < plain.s[far > 6.0]).sum())
    half, _r = _stack(case, [{"id": "C1", "how": "layers", "count": 0, "places": [[*at[:4], 0.5]]}])
    assert np.allclose(half.s[far <= 6.0], 0.5) and (half.s > 0).sum() == (plain.s > 0).sum()


def test_a_stop_says_how_high_the_layers_stand_there(case):
    root, ws, scene = case
    st, _r = _stack(case, [{"id": "C1", "how": "layers", "count": 0, "places": [[24.0, 24.0, 0.0, 6.0, 0.25]]}])
    SF.note_heights(ws, st, PLAN)
    share = SF._heights_at(ws, [[24.0, 24.0, 0.0], [24.0, 24.0, 48.0]], 4.0)
    got = SC.say(root / "builds" / "b1", {"kind": "fill", "why": "x", "count": 2, "layer_share": share, "kept": [],
                                          "at_mm": [[24.0, 24.0, 0.0], [24.0, 24.0, 48.0]]}, scene)
    assert [p["layers_share_now"] for p in got["places"]] == [0.25, 1.0]
    row = {"id": "C1", "columns": 0, "lower_already": 3, "tapered": 0, "of": 9, "bare_now": 0}
    said = SC.fix_rows([{"id": "C1", "op": "fix_spot", "how": "layers"}], {"layer_shapes": [row]})[0]
    assert not said["done"] and "that low already" in said["note"]


def test_fewer_layers_are_counted_there(case):
    st, _r = _stack(case, [{"id": "C1", "how": "layers", "count": 2, "places": [[24.0, 24.0, 0.0, 6.0, 0.0]]}])
    far = np.linalg.norm(st.V - [24.0, 24.0, 0.0], axis=1)
    assert (st.counts()[far <= 6.0] == 2).all() and st.counts().max() == 5
    assert isinstance(st, PL.LayerStack)


def _run(ws, spec, entry, stage=None, core_ok=True, made=lambda: None):
    calls, cores = [], []

    def route(_ws, route, _spec, *, filler, **_k):
        calls.append((route, filler))
        (ws / f"bodyfit_{route}.json").write_text(json.dumps(stage or {}))
        made()
        return {"route": route, **entry}

    def prepare():
        cores.append(1)
        record["hexcore"] = {"ok": core_ok, **({} if core_ok else {"why": "stopped: the cut stayed pinched"})}
        if core_ok:
            spec[HX.SPEC_KEY] = record["hexcore"]
            (ws / HX.CORE_DIR / "core").mkdir(parents=True, exist_ok=True)
            (ws / HX.JOIN_FILE).write_bytes(b"x")
            (ws / "system").mkdir(exist_ok=True)
            (ws / "system" / "controlDict").write_text("writePrecision 6;\n")
    record: dict = {"routes": [], "surface": {"triangles": 1}}
    got = SF.run(ws, spec, record, route_fn=route, prepare=prepare, bashrc="", threads=1, log_lines=[])
    return got, record, calls, cores


def test_a_failed_fill_stops_there_with_nothing_tried_in_its_place(case):
    _root, ws, _scene = case
    got, rec, calls, _c = _run(ws, dict(PLAN), {"why": "gmsh stopped: HXT 3D mesh failed"},
                               {"fill_threads": 1, "fill_points_mm": [[1, 2, 3]]})
    assert got is None and calls == [("P", HX.CUBES)]
    assert rec["spot"]["kind"] == "fill" and rec["spot"]["at_mm"] == [[1, 2, 3]] and rec["spot"]["kept"] == ["wall", "cubes"]


@pytest.mark.parametrize("entry, stage, core_ok, kind", [
    ({"why": "gmsh stopped: ValueError"}, {}, True, "layers"),
    ({"why": "hex core: stitchMesh rc 1"}, {"fill_threads": 1}, True, "join"),
    ({"why": "stopped by the memory guard", "stopped": "memory"}, {}, True, "memory"),
    ({"mesh_ok": False, "fatal": ["open cells"]}, {"fill_threads": 1}, True, "cells"),
    ({}, {}, False, "cubes")])
def test_each_stage_is_named(case, entry, stage, core_ok, kind):
    _root, ws, _scene = case
    got, rec, calls, _c = _run(ws, dict(PLAN), entry, stage, core_ok)
    assert got is None and rec["spot"]["kind"] == kind and rec["spot"]["why"] and len(calls) == (1 if core_ok else 0)


def _silent(ws, spec, surface):
    """A route whose step was stopped for its silence, before its fill had started or in the middle of it."""
    record: dict = {"routes": [], "surface": {"triangles": 1}}

    def route(_ws, route, _spec, **_k):
        if surface is not None:
            SF.note_fill_surface(ws, *surface, {})
        return {"route": route, "why": "The cell fill made no progress for 5 minutes, so this route was stopped",
                "stopped": "stall"}

    def prepare():
        record["hexcore"] = {"ok": False, "why": HX.WHY_RULE}
    assert SF.run(ws, spec, record, route_fn=route, prepare=prepare, bashrc="", threads=1, log_lines=[]) is None
    return record["spot"]


def test_a_fill_that_went_silent_reaches_opus_as_a_fill_with_a_place(case):
    # 22 Dec, the live manifold: a filler that says nothing had no place and no kind of its own - only "quiet"
    root, ws, scene = case
    V, T, _tri = _box()
    near = V * 0.5 + [12.0, 12.0, 48.3]              # a second box, 0.3 mm over the first one's top
    far = (V - 24.0) * 6.0 + 24.0                    # and the box round the air
    spot = _silent(ws, dict(PLAN), (np.vstack([far, V, near]), np.vstack([T, T + len(V), T + 2 * len(V)])))
    assert spot["kind"] == "fill" and spot["suspected"] and "5 minutes" in spot["why"]
    at = np.asarray(spot["at_mm"])
    assert len(at) and (np.abs(at[:, 2] - 48.15) < 1.0).any()          # where the two walls all but touch
    told = SC.say(root / "builds" / "b1", spot, scene)
    assert told["places"] and not told["places_known"]                 # (a gap with no room for a cell, told as that)
    assert min(p["gap_mm"] for p in told["places"]) == pytest.approx(0.3, abs=0.01) and all(p["gap_mm"] < p["fill_cell_there_mm"] for p in told["places"])
    assert "no place is known" in SC.words(told) and "0.3 mm wide" in SC.words(told)
    # with room for its cells everywhere, nothing is named
    clear = _silent(ws, dict(PLAN), (np.vstack([far, V]), np.vstack([T, T + len(V)])))
    assert clear["kind"] == "fill" and not clear["at_mm"] and not clear.get("suspected")
    assert "where in it is not known" in SC.words(SC.say(root / "builds" / "b1", clear, scene))
    assert "at_mm|where|faces" in SC.ways(told)["layers"].needs                # a fix there says the place itself
    # a step that went silent before its fill is what it was: a quiet step, and no place is made up
    assert _silent(ws, dict(PLAN), None)["kind"] == "quiet"


def test_layers_gmsh_grew_broken_are_built_by_columns_after_a_fix(case):
    _root, ws, _scene = case
    spec = {**PLAN, SF.RESUME: True,
            SF.FIXES: [{"id": "C1", "how": "layers", "count": 0, "places": [[0, 0, 0, 1.0, 0.5]]}]}
    (ws / SF.KEPT).write_text("{}")
    assert SF._collapse(ws, spec) == "A2"
    (ws / SF.KEPT).write_text(json.dumps({SF.GROWN_BROKEN: True}))
    assert SF._collapse(ws, spec) == "P"


def test_broken_cells_are_said_to_be_in_the_layers_or_in_the_fill():
    said = SC.words({"kind": "cells", "why": "the mesh has open cells", "in_the_layers": 52, "in_the_fill": 1,
                     "places": [], "spots": 13})
    assert "52 of them in the wall layers, 1 in the fill" in said


def test_the_next_build_goes_on_from_the_wall_and_the_cubes(case):
    root, ws, scene = case
    _run(ws, dict(PLAN), {"why": "gmsh stopped: HXT 3D mesh failed"}, {"fill_threads": 1})
    _spot(root, scene)
    fix = {"id": "C1", "op": "fix_spot", "base": "b1", "how": "layers", "count": 0, "reach_mm": 6.0}
    out = root / "builds" / "b2"
    out.mkdir()
    assert SC.go_on(root, out, [fix], {})
    assert SC.arm(root, out, [fix], resumed=True) == ""
    spec = P.read_spec(out / "case")
    assert spec["spot_fixes"][0]["places"] == [[24.0, 24.0, 0.0, 6.0, 0.0]] and SF.kept_wall(out / "case", spec)
    got, rec, calls, cores = _run(out / "case", spec, {"mesh_ok": True})
    assert got["mesh_ok"] and not cores and rec["kept"] == ["wall", "cubes"] and calls == [("P", HX.CUBES)]
    # finer cells there: the wall is kept and the cubes are cut again
    finer = {"id": "C1", "op": "fix_spot", "base": "b1", "how": "finer_cells", "size_mm": 1.0}
    assert SC.go_on(root, out, [finer], {}) and SC.arm(root, out, [finer], resumed=True) == ""
    spec = P.read_spec(out / "case")
    assert spec["regions"][0]["m"] == 0.001
    _g, rec, _c, cores = _run(out / "case", spec, {"mesh_ok": True})
    assert cores and rec["kept"] == []
    # another command since: another plan, so the case is made anew
    assert not SC.go_on(root, out, [{"id": "C0", "op": "size", "size_mm": 3}, fix], {})


def test_the_engineer_alone_leaves_the_cubes_or_changes_the_filler(case):
    _root, ws, _scene = case
    for fill, want in (("delaunay", ("P1", HX.CUBES)), ("tetrahedra", ("P", HX.TETS))):
        spec = {**PLAN, "spot_fixes": [{"id": "C1", "how": "fill_with", "fill": fill}]}
        _g, _r, calls, _c = _run(ws, spec, {"mesh_ok": True})
        assert calls == [want]


def test_a_fix_is_checked_and_the_same_stop_is_known():
    assert not SC.problems({"how": "layers", "count": 0}) and SC.problems({"how": "layers"})
    assert SC.problems({"how": "layers", "count": 1, "height": 0.5}) and SC.problems({"how": "finer_cells"})
    assert SC.problems({"how": "fill_with", "fill": "magic"}) and SC.problems({"how": "layers", "count": 0, "at_mm": [[1]]})
    a = {"kind": "fill", "faces": ["F1"], "count": 4}
    assert FX.same_stop(a, a) and not FX.same_stop(a, {**a, "count": 2})
    assert not FX.same_stop(a, {**a, "faces": ["F2"]})


@pytest.mark.skipif(not picture_jail.available()[0], reason="no jail on this machine")
def test_a_script_sets_the_heights_there(case):
    root, ws, scene = case
    spot = _spot(root, scene)
    spot["all_mm"] = spot["at_mm"]
    rows, why = SC.script_rows("HEIGHTS = [[*p, 5.0, 0.25] for p in SPOT['at_mm']] if len(NODES) else []", ws, spot)
    assert not why and rows == {"HEIGHTS": [[24.0, 24.0, 0.0, 5.0, 0.25]], "SIZES": []}
    rows, why = SC.script_rows("SIZES = [[*p, 5.0, 0.7] for p in SPOT['at_mm']]", ws, spot)
    assert not why and rows["SIZES"] == [[24.0, 24.0, 0.0, 5.0, 0.7]] and not rows["HEIGHTS"]
    assert SC.script_rows("pass", ws, spot)[1]
    assert SC.script_rows("HEIGHTS = [[0, 0, 0, 1, 7]]", ws, spot)[1]
    assert "stopped" in SC.script_rows("raise ValueError('no')", ws, spot)[1]


@pytest.mark.skipif(not picture_jail.available()[0], reason="no jail on this machine")
def test_a_layer_script_has_the_part_the_machines_memory_and_no_clock(case, tmp_path, monkeypatch):
    """It had the 3 GB, 40 s and 60 s of a picture, and no part for the inside() its writer reads of."""
    root, ws, scene = case
    spot = _spot(root, scene)
    spot["all_mm"] = spot["at_mm"]
    part = tmp_path / "block.stl"
    X = np.array([[x, y, z] for x in (0, 0.01) for y in (0, 0.01) for z in (0, 0.01)])
    quads = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))
    part.write_text("solid b\n" + "".join(
        "facet normal 0 0 0\nouter loop\n" + "".join("vertex " + " ".join(map(str, X[i])) + "\n" for i in t) + "endloop\nendfacet\n"
        for a, b, c, d in quads for t in ((a, b, c), (a, c, d))) + "endsolid b\n")
    seen = {}
    real = picture_jail.run

    def run(code, data, **kw):
        seen.update(kw)
        return real(code, data, **kw)
    monkeypatch.setattr(picture_jail, "run", run)
    asks = "HEIGHTS = [[*p, 5.0, 0.25] for p in ([5.0, 5.0, 5.0], [50.0, 5.0, 5.0]) if inside([p])[0]]"
    rows, why = SC.script_rows(asks, ws, spot, cad=part, to_mm=1000.0)
    assert not why and rows["HEIGHTS"] == [[5.0, 5.0, 5.0, 5.0, 0.25]]
    assert seen["limits"].wall_s is None and seen["limits"].cpu_s is None and seen["limits"].memory_bytes >= 8 * 1024 ** 3
    assert "no file of it" in SC.script_rows(asks, ws, spot)[1]


@pytest.mark.skipif(not picture_jail.available()[0], reason="no jail on this machine")
def test_a_script_that_ended_says_whether_it_was_memory_or_silence(monkeypatch):
    import dataclasses
    import signal
    box = dataclasses.replace(picture_jail.Limits(), cpu_s=None, wall_s=None)
    got = picture_jail.run("import numpy as np\nnp.ones(10 ** 10)", {}, limits=box)
    assert "out of memory: it may hold up to 3 GiB here" in got.error, got.error
    got = picture_jail.run("import time\ntime.sleep(60)", {}, limits=box, silent_s=2.0)
    assert "said nothing for" in got.error and "memory" not in got.error, got.error
    assert "no memory left" in picture_jail._signal_words(-signal.SIGKILL) and "time" not in picture_jail._signal_words(-signal.SIGKILL)


def test_only_an_exact_repeat_of_a_fix_is_refused(case):
    """The session's fix_spot, on a bare session: refused with no stop, or as the very same fix on the very same
    state; any other way goes on."""
    from types import SimpleNamespace

    from meshpipeline.engineer.routes.hexcore import HexCore
    from meshpipeline.engineer.session import EngineerSession
    root, _ws, scene = case
    s = EngineerSession.__new__(EngineerSession)
    s.dir, s.t = root, {"warnings": []}
    s.routes = {"bodyfit": SimpleNamespace(fixer=HexCore.fixer)}
    s.s = {"engine": "bodyfit", "builds": {}, "controls": [], "next_control": 1}
    s._checker = lambda: SimpleNamespace(review=lambda c: (SC.problems(c), []))
    ask = {**SAID, "how": "layers", "count": 0, "why": "two stacks meet there"}
    assert "no build has stopped or left a mesh yet" in s._t_fix_spot(ask, None)["refused"]
    s.s["builds"]["b1"] = {"ok": False}
    _spot(root, scene)
    got = s._t_fix_spot(ask, None)
    assert got["next"] == "build" and s.t["spot_next"] and s.s["controls"][0]["base"] == "b1"
    assert s.s["controls"][0]["count"] == 0
    assert s._t_fix_spot({"how": "layers", "why": "x"}, None)["refused"]

    def stop(k):
        s.s["builds"][f"b{k}"] = {"ok": False}
        (root / "builds" / f"b{k}").mkdir()
        (root / "builds" / f"b{k}" / "spot.json").write_text((root / "builds" / "b1" / "spot.json").read_text())
    stop(2)
    assert "b2 did exactly this" in s._t_fix_spot({**ask, "why": "in other words"}, None)["refused"]
    # a way not tried yet is never refused, however many left the same faces failing the same way
    for k in range(3, 15):
        assert s._t_fix_spot({**ask, "count": k}, None).get("next") == "build", k
        stop(k)
    assert "b14 did exactly this" in s._t_fix_spot({**ask, "count": 14}, None)["refused"]


def _built(case):
    """The case with its columns noted, as a stopped build leaves them: the wall's nodes, all at the full height."""
    root, ws, scene = case
    V, T, _tri = _box()
    SF.note_columns(ws, PLAN, V, T, np.ones(len(V)), np.r_[0.0, 0.2 * (1.2 ** np.arange(1, 6) - 1) / 0.2])
    (root / "scene").mkdir()
    for f in ("scene.json", "scene.npz"):
        (root / "scene" / f).write_bytes((scene.parent / f).read_bytes())
    return root, ws, V


def test_a_fix_is_made_where_opus_says_by_place_by_face_or_by_box(case):
    root, ws, V = _built(case)
    ways = SC.ways({"kind": "layers", "layers": 5, "at_mm": [[0, 0, 0]]})
    assert {"where", "faces", "at_mm"} <= set(ways["layers"].uses())

    def heights_after(**where):
        a = {"how": "layers", "height": 0.5, "why": "the roots", **where}
        assert FX.wrong(a, ways) == ""
        c = {"id": "C1", "base": "b1", **SC.own(a, {})}
        assert SC.problems(c) == [] and FX.lost(a, c) == ""
        P.write_spec(ws, PLAN)
        assert SC.arm(root, ws.parent, [c], resumed=True) == ""
        stack = PL.build(V, _box()[1], first=0.2, growth=1.2, n=5)
        SF.shape(ws, stack, P.read_spec(ws), {})
        return stack.s
    # a box round the lower half: every column in it, and none far above it
    s = heights_after(where=[{"box": [-1, -1, -1, 49, 49, 20]}])
    assert s[V[:, 2] <= 20].max() <= 0.5 and s[V[:, 2] > 40].max() == pytest.approx(1.0)
    # a face by its name
    s = heights_after(faces=["F1"])
    assert s[V[:, 2] == 0].max() <= 0.5 and s[V[:, 2] > 20].max() == pytest.approx(1.0)
    # nothing stands in the box: said before a build, not passed over
    c = SC.own({"how": "layers", "height": 0.5, "why": "x", "where": [{"box": [900, 900, 900, 901, 901, 901]}]}, {})
    assert "there is no wall in the box" in SC.before(c, ws.parent, root / "scene" / "scene.npz")[0]


@pytest.mark.parametrize("a, said", [
    ({"how": "layers", "height": 0.5, "more": {"where": {"box_mm": [[0, 0, 0], [1, 1, 1]]}}}, "does not use more.where"),
    ({"how": "layers", "height": 0.5, "at_mm": [[0, 0, 0]], "more": {"radius_mm": 3}}, "does not use more.radius_mm"),
    ({"how": "layers", "height": 0.5, "box_mm": [[0, 0, 0], [1, 1, 1]]}, "does not use box_mm"),
    ({"how": "layers", "height": 0.5, "faces": ["F1"], "reach_mm": 3}, "reach_mm is how far round a place"),
    ({"how": "layers", "height": 0.5, "where": [{"box": [1, 2, 3]}]}, "where"),
    ({"how": "again", "by": "delaunay", "size_mm": 3}, "does not use size_mm")])
def test_a_word_no_fix_uses_is_refused_by_name_never_dropped(a, said):
    a = {"why": "x", **a}
    got = FX.wrong(a, SC.ways({"kind": "layers", "layers": 5, "at_mm": [[0, 0, 0]]})) or "; ".join(SC.problems(SC.own(a, {})))
    assert said in got


def test_opus_is_told_how_many_of_the_places_it_fixed_are_cured(case):
    root, _ws, scene = case
    _spot(root, scene, at=((24, 24, 0), (30, 24, 0), (24, 24, 48)), kind="cells")
    b2 = root / "builds" / "b2"
    b2.mkdir()
    (b2 / "plan.json").write_text(json.dumps(PLAN))
    (b2 / "job.json").write_text(json.dumps({"controls": [
        {"id": "C1", "op": "fix_spot", "how": "layers", "height": 0.5, "base": "b1"}]}))
    stop = {"kind": "cells", "why": "open cells", "count": 2, "at_mm": [[24, 24, 0], [30, 24, 0]], "kept": ["wall", "cubes"],
            "every_fault": True}
    got = SC.say(b2, stop, scene)
    assert got["of_the_places_fixed"] == {"build": "b1", "were": 3, "still": 2, "cured": 1}
    assert "of the 3 places the last fix was made at, 2 are still bad and 1 are cured" in SC.words(got)
    # a step that ends at the first fault it meets never shows that a place is good
    got = SC.say(b2, {**stop, "every_fault": False}, scene)
    assert got["of_the_places_fixed"] == {"build": "b1", "were": 3, "still": 2, "not_named_this_time": 1}
    assert "1 are not named this time; this step stops at the first fault it meets" in SC.words(got) and "cured" not in SC.words(got)
    assert "stops at the first fault" in FX.told(got, SC.step(got), SC.ways(got))["places_are"]


LOG = """Checking geometry...
 ***High aspect ratio cells found, Max aspect ratio: 43056.2, number of cells 1
  <<Writing 1 cells with high aspect ratio to set highAspectRatioCells
   *Number of severely non-orthogonal (> 70 degrees) faces: 3.
  <<Writing 3 non-orthogonal faces to set nonOrthoFaces
 ***Max skewness = 6.1, 2 highly skew faces detected which may impair the quality of the results
  <<Writing 2 skew faces to set skewFaces
Failed 2 mesh checks.
"""


def _made(ws, log, sets, tmp=None):
    """A mesh on disk with these cells and faces in checkMesh's sets, and its log."""
    from tests.unit.engines.test_local_rework import _hex_grid
    if not (ws / "constant" / "polyMesh").exists():
        _hex_grid(ws, n=4)
    d = ws / "constant" / "polyMesh" / "sets"
    d.mkdir(exist_ok=True)
    for name, (kind, labels) in sets.items():
        head = f"FoamFile\n{{\n    version 2.0;\n    format ascii;\n    class {kind};\n    object {name};\n}}\n"
        (d / name).write_text(head + f"\n{len(labels)}\n(\n" + "\n".join(map(str, labels)) + "\n)\n")
    (ws / "log.checkMesh").write_text(log)


SETS = {"highAspectRatioCells": ("cellSet", [21]), "nonOrthoFaces": ("faceSet", [1, 2, 3]), "skewFaces": ("faceSet", [5, 9])}


def test_a_whole_mesh_that_misses_a_check_is_made_with_the_stop_beside_it(case):
    """A mesh that stands and misses a check is a finished one, and comes to Opus with a stop beside it: every cell and face that misses it, its place and how
    bad it is; what is only a remark of checkMesh's, or a thin layer's long cells, is not among them; the mesh stays, and
    nothing is made in its place."""
    root, ws, scene = case
    got, rec, calls, _c = _run(ws, dict(PLAN), {"mesh_ok": False, "cells": 64}, {"fill_threads": 1}, made=lambda: _made(ws, LOG, SETS))
    assert got["cells"] == 64 and calls == [("P", HX.CUBES)]
    s = rec["spot"]
    assert s["kind"] == "cells" and s["count"] == 2 and FX.stands(s) and s["kept"] == ["wall", "cubes"] and s["checks"] == {"skewFaces": 2}
    assert [m[0] for m in s["misses"]] == ["skewFaces", "skewFaces"] and s["misses"][0][1] is not None
    assert "Max skewness" in s["why"] and "aspect ratio" not in s["why"].lower() and "non-orthogonal" not in s["why"]
    assert (ws / "constant" / "polyMesh" / "owner").exists()
    told = SC.say(root / "builds" / "b1", s, scene)
    assert told["mesh_stands"] and [p.get("misses") for p in told["places"]] != [None]
    assert "2 skewFaces" in SC.words(told) or "skew" in SC.words(told)


def test_a_fix_at_such_a_mesh_goes_on_from_its_wall_and_cubes(case):
    _root, ws, _scene = case
    spec = {**PLAN}
    _run(ws, spec, {"mesh_ok": False, "cells": 64}, {"fill_threads": 1}, made=lambda: _made(ws, LOG, SETS))
    (ws / SF.KEPT).write_text(json.dumps({**json.loads((ws / SF.KEPT).read_text()), "surface": {"ok": True}}))
    fix = {**spec, SF.RESUME: True, SF.FIXES: [{"id": "C1", "how": "layers", "count": 0, "places": [[0, 0, 0, 1.0, 0.0]]}]}
    got, rec, calls, cores = _run(ws, fix, {"mesh_ok": True})
    assert got["mesh_ok"] and calls and not cores and rec["kept"] == ["wall", "cubes"] and not rec.get("spot")


def test_a_broken_cell_is_the_stop_and_a_leaning_face_is_not(case):
    _root, ws, _scene = case
    log = LOG.replace(" ***Max skewness = 6.1, 2 highly", " ***Error in face pyramids: 2 faces are incorrectly oriented.\n  <<Writing 2 faces with incorrect "
                      "orientation to set wrongOrientedFaces\n ***Max skewness = 6.1, 2 highly")
    sets = {**SETS, "wrongOrientedFaces": ("faceSet", [7, 8])}
    got, rec, _calls, _c = _run(ws, dict(PLAN), {"mesh_ok": False, "fatal": ["2 wrongly oriented faces"]}, {"fill_threads": 1},
                                made=lambda: _made(ws, log, sets))
    s = rec["spot"]
    assert got is None
    assert {m[0] for m in s["misses"]} == {"wrongOrientedFaces"} and s["count"] == 2 and not FX.stands(s)


# ---------------------------------------------------------------- where a filler stopped: its skin measured first (22 Dec)
def _boxes(missing: bool):
    """A box in a box (mm), as a filler is given them; `missing`: one triangle of the inner one is not there."""
    V, T, _tri = _box()
    k = int(np.linalg.norm(V[T].mean(axis=1) - [24.0, 24.0, 48.0], axis=1).argmin())
    return V, T, (np.delete(T, k, axis=0) if missing else T), k


def test_a_filler_that_fails_has_its_skin_measured_and_the_missing_triangle_is_the_place(case):
    """A real gmsh fill on a wall with one triangle missing: the stop is there, with what is wrong and what it lies on; no
    narrow gap elsewhere is named in its place."""
    gmsh = pytest.importorskip("gmsh")
    from meshpipeline.engines.bodyfit import fill_skin as FS
    root, ws, scene = case
    V, T, holed, k = _boxes(True)
    BM._write_stl(ws / "bodyfit_surface.stl", V[T])
    BM._start(gmsh, 1)
    rec: dict = {}
    try:
        gmsh.model.add("t")
        far = BM.add_bodies(gmsh, np.vstack([V, (V - 24.0) * 3 + 24.0]), np.vstack([holed, T + len(V)]))
        gmsh.model.geo.addVolume([gmsh.model.geo.addSurfaceLoop([s]) for s in reversed(far)])
        gmsh.model.geo.synchronize()
        gmsh.option.setNumber("Mesh.Algorithm3D", 10)
        try:
            BM._generate_named(gmsh, rec)
        except Exception:  # noqa: BLE001 - what the test is about
            pass
        SF.name_a_place(ws, dict(PLAN), rec, *BM._wall_mesh(gmsh, None), FS.of(gmsh))
    finally:
        gmsh.finalize()
    assert [f[0] for f in rec["skin_faults"]][:3] == [FS.OPEN] * 3 and {f[1] for f in rec["skin_faults"][:3]} == {FS.WALL}
    at = np.asarray(rec["fill_points_mm"])[:3]
    assert np.linalg.norm(at - V[T[k]].mean(axis=0), axis=1).max() < 4.0 and rec["fill_place"]["found_by"] == SF.MEASURED
    said = SC.say(root / "builds" / "b1", {"kind": "fill", "why": "HXT 3D mesh failed", "count": len(rec["fill_points_mm"]),
                                         "at_mm": rec["fill_points_mm"], "skin_faults": rec["skin_faults"]}, scene)
    assert said["places"][0]["measured"][0] == {"what": FS.OPEN, "how_many": 3, "on": FS.WALL}
    assert f"3 x {FS.OPEN}, on {FS.WALL}" in SC.words(said) and "F2 near" in SC.words(said)


def test_the_skin_of_the_fill_is_measured_apart_from_the_layers_gmsh_grows():
    from meshpipeline.engines.bodyfit import fill_skin as FS
    V, T, holed, _k = _boxes(True)
    none = np.zeros((0, 4), np.int64)
    at, what, _c = FS.faults(V, T, {"T": T, "Q": none}, {})
    assert not len(at) and not what
    assert FS.faults(V, holed, None, {})[1] == []                       # surfaces of more than the fill: their edges are not judged
    twice = np.vstack([T, [[*T[0][:2], T[40][2]]]])
    assert FS.MANY in FS.faults(V, twice, {"T": twice, "Q": none}, {})[1]
    # squares close a skin as triangles do
    q = np.array([[0, 1, 2, 3], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]])
    assert [len(e) for e in FS.edges(np.zeros((0, 3), np.int64), q)] == [0, 0]
    assert [len(e) for e in FS.edges(np.zeros((0, 3), np.int64), q[1:])] == [4, 0]


def test_a_guess_is_never_told_as_a_place_on_a_face(case):
    root, _ws, scene = case
    said = SC.say(root / "builds" / "b1", {"kind": "fill", "why": "HXT 3D mesh failed", "count": 1, "at_mm": [[24, 24, 0]],
                                         "suspected": True, "found_by": SF.SUSPECT, "gaps_mm": [[0.2, 1.5]]}, scene)
    w = SC.words(said)
    assert "no place is known" in w and "(0.2 mm wide, a cell there 1.5 mm)" in w and " near (" not in w and "F1" not in w


@pytest.mark.parametrize("how", ["killed", "wrote nothing"])
def test_a_filler_that_dies_or_writes_nothing_is_a_stop_at_the_fill(case, how):
    """The filler's own process killed (no record of its own; the one before it is never read as its word), or ended with no
    cells: a stop at the fill with its skin measured, and nothing run in its place."""
    from meshpipeline.engines.bodyfit import fill_skin as FS
    _root, ws, _scene = case
    V, T, holed, _k = _boxes(True)
    BM._write_stl(ws / "bodyfit_surface.stl", V[T])
    (ws / "bodyfit_P.json").write_text(json.dumps({"why": "the build before this one", "fill_threads": 1, "fill_points_mm": [[9, 9, 9]]}))
    record: dict = {"routes": [], "surface": {"triangles": 1}}
    calls = []

    def route(_ws, name, _spec, **_k):
        calls.append(name)
        SF.note_fill_surface(ws, V, holed, {}, {"T": holed, "Q": np.zeros((0, 4), np.int64)})
        if how == "killed":
            return {"route": name, "why": "the P step stopped (exit -11)"}
        rec = {"fill_threads": 4, "why": "gmsh stopped: RuntimeError: the filler ended with no cells in 1 of the 1 volumes"}
        SF.name_a_place(ws, dict(PLAN), rec, V, holed, {"T": holed, "Q": np.zeros((0, 4), np.int64)})
        (ws / "bodyfit_P.json").write_text(json.dumps(rec))
        return {"route": name, "why": rec["why"]}
    got = SF.run(ws, dict(PLAN), record, route_fn=route, prepare=lambda: record.update(hexcore={"ok": False, "why": HX.WHY_RULE}),
                 bashrc="", threads=1, log_lines=[])
    s = record["spot"]
    assert got is None and len(calls) == 1 and s["kind"] == "fill" and [f[0] for f in s["skin_faults"]] == [FS.OPEN] * 3
    assert ("its program ended on signal SIGSEGV (Segmentation fault)" if how == "killed" else "no cells") in s["why"]
    assert not s.get("suspected")


class _Gmsh:
    """The one thing the filler's name is written beside: gmsh's option."""
    class option:
        @staticmethod
        def setNumber(_k, _v):
            pass


def _dies_in_the_fill(ws, *, holed: bool = False):
    """A step that wrote which filler it starts, and was ended in it: no record of its own."""
    V, T, with_a_hole, _k = _boxes(True)
    BM._write_stl(ws / "bodyfit_surface.stl", V[T])
    T = with_a_hole if holed else T

    def route(_ws, name, spec, **_k):
        SF.note_fill_surface(ws, V, T, {}, {"T": T, "Q": np.zeros((0, 4), np.int64)})
        SF.fill_by(_Gmsh, ws, {}, SF.filler(spec))
        return {"route": name, "why": "the P step stopped (exit -6); the last it wrote: what(): the filler's own words"}
    return route


@pytest.mark.parametrize(("chosen", "ran", "other"), [("", "hxt", "delaunay"), ("hxt", "hxt", "delaunay"), ("delaunay", "delaunay", "hxt")])
def test_a_filler_that_took_the_program_down_is_named_and_not_offered_as_another(case, chosen, ran, other):
    """The one the plan runs by itself has a name too: chosen by nobody it died, and was then asked for by that name as "the
    other one", and died again."""
    root, ws, scene = case
    spec = {**PLAN, **({SF.FIXES: [{"id": "C9", "how": "fill_with", "fill": chosen}]} if chosen else {})}
    (ws / SF.FILL_BY).write_text("the build before's")
    record: dict = {"routes": [], "surface": {"triangles": 1}}
    assert SF.run(ws, spec, record, route_fn=_dies_in_the_fill(ws), prepare=lambda: record.update(hexcore={"ok": True}),
                  bashrc="", threads=1, log_lines=[]) is None
    s = record["spot"]
    assert (s["kind"], s["filled_with"], s["at_mm"]) == ("fill", ran, [])
    assert "signal SIGABRT" in s["why"] and "the filler's own words" in s["why"]
    assert "Made before it: the wall, the cubes, the layers. Only the fill ended" in s["why"]
    assert "closed and none of its triangles cross" in s["why"]
    (ws.parent / "job.json").write_text(json.dumps({"controls": []}))
    got = SC.say(ws.parent, s, scene)
    assert f"(the filler was {ran})" in SC.words(got) and f"This build's filler was {ran}" in SC.ways(got)["again"].says
    npz = root / "scene.npz"
    refused, _r = SC.before({"how": "fill_with", "fill": ran}, ws.parent, npz)
    assert f"{ran} is the filler that stopped" in refused
    why, reach = SC.before({"how": "fill_with", "fill": other}, ws.parent, npz)
    assert not why and reach["filled_when_it_stopped"] == ran


def test_the_filler_the_band_really_set_is_known_when_its_program_is_gone(case):
    """The outside band's own fill, ended as it starts, and no record left of the step."""
    from meshpipeline.engines.bodyfit import hexcore_band as HB
    gmsh = pytest.importorskip("gmsh")
    _root, ws, _scene = case
    V, T, _tri = _box(3, 12.0)
    np.savez(ws / HX.JOIN_FILE, points=V * 3.0 - 12.0, tris=T, cube_min_mm=4.0, band_max_mm=4.0)
    BM._write_stl(ws / "bodyfit_surface.stl", V[T])

    def route(_ws, name, _spec, **_k):
        def ends():
            raise KeyboardInterrupt
        gmsh.initialize(["-v", "0"], interruptible=False)
        try:
            gmsh.model.add("band")
            base = [(2, t) for t in BM.add_bodies(gmsh, V, T)]
            with pytest.raises(KeyboardInterrupt):
                HB.close_on_join(gmsh, ws, {**PLAN, "min_m": 0.004, "growth_rate": 0.2, "wall_name": "wall"}, name, {}, base=base,
                                 inner=[t for _d, t in base], layer_vols=[], generate=ends)
        finally:
            gmsh.finalize()
        return {"route": name, "why": "the P step stopped (exit -6)"}
    record: dict = {"routes": [], "surface": {"triangles": 1}}
    SF.run(ws, dict(PLAN), record, route_fn=route, prepare=lambda: record.update(hexcore={"ok": True}), bashrc="", threads=1, log_lines=[])
    assert record["spot"]["filled_with"] == "hxt"


def test_a_step_that_died_before_its_fill_names_no_filler(case):
    _root, ws, _scene = case
    (ws / SF.FILL_BY).write_text("hxt")                    # (the build before's)
    record: dict = {"routes": [], "surface": {"triangles": 1}}
    assert SF.run(ws, dict(PLAN), record, route_fn=lambda _ws, name, _s, **_k: {"route": name, "why": "the P step stopped (exit -11)"},
                  prepare=lambda: record.update(hexcore={"ok": True}), bashrc="", threads=1, log_lines=[]) is None
    assert record["spot"]["filled_with"] == "" and "Only the fill ended" not in record["spot"]["why"]


def test_a_surface_with_a_fault_is_not_called_sound_after_a_fill_that_died(case):
    _root, ws, _scene = case
    record: dict = {"routes": [], "surface": {"triangles": 1}}
    SF.run(ws, dict(PLAN), record, route_fn=_dies_in_the_fill(ws, holed=True), prepare=lambda: record.update(hexcore={"ok": True}),
           bashrc="", threads=1, log_lines=[])
    s = record["spot"]
    assert s["skin_faults"] and s["filled_with"] == "hxt" and "Only the fill ended" in s["why"] and "is closed" not in s["why"]


def test_a_finishing_pass_that_kills_the_step_is_told_as_that_and_no_place_is_guessed(case):
    _root, ws, _scene = case
    V, T, _holed, _k = _boxes(False)
    record: dict = {"routes": [], "surface": {"triangles": 1}}

    def route(_ws, name, _spec, **_k):
        SF.note_fill_surface(ws, V, T, {}, {"T": T, "Q": np.zeros((0, 4), np.int64)})
        SF.note_made(ws, 1234567, "gmsh's own optimiser")
        return {"route": name, "why": "the P step stopped (exit -11)"}
    assert SF.run(ws, dict(PLAN), record, route_fn=route, prepare=lambda: record.update(hexcore={"ok": False, "why": HX.WHY_RULE}),
                  bashrc="", threads=1, log_lines=[]) is None
    s = record["spot"]
    assert s["kind"] == "fill" and "the fill was made (1,234,567 cells), and gmsh's own optimiser" in s["why"] and "exit -11" in s["why"]
    assert not s["at_mm"] and not s.get("suspected")


@pytest.mark.parametrize(("inside", "stage"), [(False, "P"), (True, "iP")])
@pytest.mark.parametrize(("code", "says"), [
    ("import os; os.kill(os.getpid(), 9)", ["stopped (exit -9)"]),
    ("pass", ["ended as if done (exit 0) and wrote no mesh", "constant/polyMesh/points", "the hex core's own, with gmsh running inside it"])])
def test_a_step_that_ends_with_no_word_is_told_by_the_name_the_user_reads(tmp_path, monkeypatch, inside, stage, code, says):
    """A real process killed, and one that ends well and writes nothing: the step's name on the run's line, the exit, the files."""
    import subprocess
    import sys

    from meshpipeline.contracts.narration import STAGES
    from meshpipeline.engines import watched_step
    from meshpipeline.engines.bodyfit import internal_run as IR
    from meshpipeline.engines.bodyfit import runner as R
    from meshpipeline.engines.mesher_stage import note

    def run(_cmd, _kind, *, cwd, **_k):
        note(cwd, "cells", stage)
        return subprocess.run([sys.executable, "-c", code], cwd=cwd)
    monkeypatch.setattr(watched_step, "run_step", run)
    note(tmp_path, "cubes")
    spec = {"layers": 3, **({"flow": "internal"} if inside else {})}
    why = (IR if inside else R)._route_once(tmp_path, stage, spec, bashrc="", threads=1, filler="tetrahedra")["why"]
    assert why.startswith(f'the step "{STAGES["cells"][1]}" ') and stage not in why.split() and all(s in why for s in says), why
    # stopped before it noted a step of its own: its first one, never the cubes' before it
    monkeypatch.setattr(watched_step, "run_step", lambda _cmd, _kind, *, cwd, **_k: subprocess.run([sys.executable, "-c", code], cwd=cwd))
    why = (IR if inside else R)._route_once(tmp_path, stage, spec, bashrc="", threads=1, filler="tetrahedra")["why"]
    assert why.startswith(f'the step "{STAGES["layers"][1]}" '), why
