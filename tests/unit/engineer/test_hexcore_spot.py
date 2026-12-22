"""Hex core stops where its layers, fill or join fail, and Opus fixes that spot (Areen, 22 Dec):
engines/bodyfit/spot_fill, engineer/routes/hexcore_spot."""
from __future__ import annotations

import json

import numpy as np
import pytest

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer.routes import hexcore_spot as SC
from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
from meshpipeline.engines.bodyfit import hexcore as HX
from meshpipeline.engines.bodyfit import plan as P
from meshpipeline.engines.bodyfit import prism_layers as PL
from meshpipeline.engines.bodyfit import spot_fill as SF
from meshpipeline.sandbox import picture_jail

PLAN = {"wall_m": 0.004, "layers": 5, "first_m": 0.0002, "layer_growth": 1.2, "spots": True}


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
    assert got["places"][0]["at_mm"] == [24.5, 24, 0] and got["places"][0]["off_the_face_mm"] == 0
    said = SC.words(got)
    assert "stopped at 2 spots" in said and "HXT 3D mesh failed" in said and "F1 near (24.5, 24, 0) mm" in said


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


def _run(ws, spec, entry, stage=None, core_ok=True):
    calls, cores = [], []

    def route(_ws, route, _spec, *, filler, **_k):
        calls.append((route, filler))
        (ws / f"bodyfit_{route}.json").write_text(json.dumps(stage or {}))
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
    assert SC.say(root / "builds" / "b1", spot, scene)["places_known"]
    # a step that went silent before its fill is what it was: a quiet step, and no place is made up
    assert _silent(ws, dict(PLAN), None)["kind"] == "quiet"


def test_layers_gmsh_grew_broken_are_built_by_columns_after_a_fix(case):
    _root, ws, _scene = case
    spec = {**PLAN, SF.DRIVEN: True, SF.RESUME: True,
            SF.FIXES: [{"id": "C1", "how": "layers", "count": 0, "places": [[0, 0, 0, 1.0, 0.5]]}]}
    (ws / SF.KEPT).write_text("{}")
    assert SF._collapse(ws, spec) == "A2"
    (ws / SF.KEPT).write_text(json.dumps({SF.GROWN_BROKEN: True}))
    assert SF._collapse(ws, spec) == "P"


def test_broken_cells_are_said_to_be_in_the_layers_or_in_the_fill():
    said = SC.words({"kind": "cells", "why": "the mesh has open cells", "in_the_layers": 52, "in_the_fill": 1,
                     "places": [], "spots": 13})
    assert "52 of the broken ones in the wall layers, which no other filler changes, 1 in the fill" in said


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
    ask = {"how": "layers", "count": 0, "why": "two stacks meet there"}
    assert "did not stop at a spot" in s._t_fix_spot(ask, None)["refused"]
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
    SF.note_columns(ws, V, T, np.ones(len(V)))
    (root / "scene").mkdir()
    for f in ("scene.json", "scene.npz"):
        (root / "scene" / f).write_bytes((scene.parent / f).read_bytes())
    return root, ws, V


def test_a_fix_is_made_where_opus_says_by_place_by_face_or_by_box(case):
    root, ws, V = _built(case)
    ways = SC.ways({"kind": "layers", "layers": 5, "at_mm": [[0, 0, 0]]})
    assert "box_mm" in ways["layers"].says and "faces" in ways["layers"].says

    def heights_after(**where):
        a = {"how": "layers", "height": 0.5, "why": "the roots", **where}
        assert FX.wrong(a, ways) == ""
        c = {"id": "C1", "base": "b1", **SC.own(a, {})}
        assert SC.problems(c) == []
        P.write_spec(ws, PLAN)
        assert SC.arm(root, ws.parent, [c], resumed=True) == ""
        rows = P.read_spec(ws)[SF.FIXES]
        rec: dict = {}
        stack = PL.build(V, _box()[1], first=0.2, growth=1.2, n=5)
        SF.shape(stack, P.read_spec(ws), rec)
        return stack.s, rows
    # a box round the lower half: every column in it, and none far above it
    s, rows = heights_after(more={"box_mm": [[-1, -1, -1], [49, 49, 20]]})
    assert len(rows[0]["places"]) == int((V[:, 2] <= 20).sum())
    assert s[V[:, 2] <= 20].max() <= 0.5 and s[V[:, 2] > 40].max() == pytest.approx(1.0)
    # a face by its name
    s, _rows = heights_after(faces=["F1"])
    assert s[V[:, 2] == 0].max() <= 0.5 and s[V[:, 2] > 20].max() == pytest.approx(1.0)
    # nothing stands in the box: said, not passed over
    a = SC.own({"how": "layers", "height": 0.5, "why": "x", "more": {"box_mm": [[900, 900, 900], [901, 901, 901]]}}, {})
    assert "no layer column stands there" in SC.arm(root, ws.parent, [{"id": "C2", "base": "b1", **a}], resumed=True)


@pytest.mark.parametrize("a, said", [
    ({"how": "layers", "height": 0.5, "more": {"where": {"box_mm": [[0, 0, 0], [1, 1, 1]]}}}, "where: layers does not use it"),
    ({"how": "layers", "height": 0.5, "at_mm": [[0, 0, 0]], "more": {"radius_mm": 3}}, "radius_mm: layers does not use it"),
    ({"how": "layers", "height": 0.5, "at_mm": [[0, 0, 0]], "faces": ["F1"]}, "say where one way"),
    ({"how": "layers", "height": 0.5, "faces": ["F1"], "reach_mm": 3}, "reach_mm: it goes with at_mm"),
    ({"how": "layers", "height": 0.5, "more": {"box_mm": [1, 2, 3]}}, "box_mm: its two corners"),
    ({"how": "again", "by": "delaunay", "size_mm": 3}, "size_mm: again does not use it")])
def test_a_word_no_fix_uses_is_refused_by_name_never_dropped(a, said):
    with pytest.raises(ValueError, match=said):
        SC.own({"why": "x", **a}, {})


def test_an_answer_with_a_field_the_tool_does_not_have_is_refused():
    ways = SC.ways({"kind": "layers", "layers": 5, "at_mm": [[0, 0, 0]]})
    said = FX.wrong({"how": "layers", "height": 0.5, "at_mm": [[0, 0, 0]], "why": "x", "where": {"box_mm": []}}, ways)
    assert said.startswith("where: not part of a fix, so nothing was set")


def test_opus_is_told_how_many_of_the_places_it_fixed_are_cured(case):
    root, _ws, scene = case
    _spot(root, scene, at=((24, 24, 0), (30, 24, 0), (24, 24, 48)), kind="cells")
    b2 = root / "builds" / "b2"
    b2.mkdir()
    (b2 / "plan.json").write_text(json.dumps(PLAN))
    (b2 / "job.json").write_text(json.dumps({"controls": [
        {"id": "C1", "op": "fix_spot", "how": "layers", "height": 0.5, "base": "b1"}]}))
    stop = {"kind": "cells", "why": "open cells", "count": 2, "at_mm": [[24, 24, 0], [30, 24, 0]], "kept": ["wall", "cubes"]}
    got = SC.say(b2, stop, scene)
    assert got["of_the_places_fixed"] == {"build": "b1", "were": 3, "still": 2, "cured": 1}
    assert "of the 3 places the last fix was made at, 1 are cured and 2 are still bad" in SC.words(got)


def test_a_stop_for_broken_cells_names_them_and_not_every_leaning_face(tmp_path, monkeypatch):
    from meshpipeline.engines.bodyfit import bad_cells as BC
    sets = tmp_path / "constant" / "polyMesh" / "sets"
    sets.mkdir(parents=True)
    for name in ("wrongOrientedFaces", "nonOrthoFaces"):
        (sets / name).write_text("x")
    labels = {"wrongOrientedFaces": np.array([1]), "nonOrthoFaces": np.array([2, 3, 4])}
    monkeypatch.setattr(BC, "_labels", lambda p: (labels[p.name], "faceSet"))
    monkeypatch.setattr(BC, "_points", lambda _pm: None)
    monkeypatch.setattr(BC, "_face_centres", lambda _pm, f, _pts: np.repeat(f[:, None], 3, axis=1).astype(float))
    every, counts = BC.bad_places(tmp_path, most=None)
    broken, same = BC.bad_places(tmp_path, most=None, broken=True)
    assert len(every) == 4 and broken[:, 0].tolist() == [1.0] and counts == same == {"wrongOrientedFaces": 1, "nonOrthoFaces": 3}
    (sets / "wrongOrientedFaces").unlink()                              # (nothing broken: the leaning ones are the places)
    assert len(BC.bad_places(tmp_path, most=None, broken=True)[0]) == 3
